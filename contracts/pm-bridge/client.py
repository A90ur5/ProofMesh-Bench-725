#!/usr/bin/env python3
"""Zero-dependency ProofMesh v4 /api/v4/projects thin HTTP bridge.

Implements dry-run / sandbox / real submission workflow with durable local
pre-send outbox, strict idempotent replay (never rotates request_id on retry),
64 KiB payload cap, UTF-8 LF content_sha256 checks, and no self-review guard.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MAX_DELIVERY_CONTENT_BYTES = 65_536
MAX_RESPONSE_BYTES = 2 * 1024 * 1024  # 2 MiB
MAX_ERROR_BYTES = 4_096  # 4 KiB
SHA256_RE = re.compile(r"^[0-9a-f]{64}\Z")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
_SECRET_TOKEN_RE = re.compile(r"(?:pmt_|pm_web_|Bearer\s+)[A-Za-z0-9._+/=-]+")


class BridgeError(RuntimeError):
    """Structured client error for PM v4 bridge operations."""

    def __init__(self, message: str, status_code: int | None = None, error_code: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse all 3xx redirects so Bearer credentials are never forwarded."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        if fp is not None:
            try:
                fp.close()
            except Exception:
                pass
        raise BridgeError(
            f"HTTP {code} redirect forbidden to prevent credential leakage",
            status_code=code,
            error_code="redirect_forbidden",
        )

    def http_error_302(self, req, fp, code, msg, headers):  # type: ignore[override]
        if fp is not None:
            try:
                fp.close()
            except Exception:
                pass
        raise BridgeError(
            f"HTTP {code} redirect forbidden to prevent credential leakage",
            status_code=code,
            error_code="redirect_forbidden",
        )

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


def _build_hardened_opener() -> urllib.request.OpenerDirector:
    """Build an HTTP/HTTPS opener with ambient proxies and redirects disabled."""
    opener = urllib.request.OpenerDirector()
    opener.add_handler(urllib.request.ProxyHandler({}))
    opener.add_handler(urllib.request.HTTPHandler())
    opener.add_handler(urllib.request.HTTPSHandler())
    opener.add_handler(_NoRedirectHandler())
    opener.add_handler(urllib.request.HTTPErrorProcessor())
    opener.add_handler(urllib.request.HTTPDefaultErrorHandler())
    return opener


_HARDENED_OPENER = _build_hardened_opener()


def _redact_secrets(text: str, token: str | None = None) -> str:
    redacted = text
    if token:
        redacted = redacted.replace(token, "[REDACTED]")
    return _SECRET_TOKEN_RE.sub("[REDACTED]", redacted)


def _validate_base_url(base_url: str) -> str:
    if not isinstance(base_url, str) or not base_url:
        raise BridgeError("base_url must be a non-empty string", error_code="invalid_base_url")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in base_url):
        raise BridgeError("base_url contains forbidden whitespace or control characters", error_code="invalid_base_url")
    parsed = urllib.parse.urlsplit(base_url)
    scheme = parsed.scheme.lower()
    if scheme not in ("https", "http"):
        raise BridgeError(
            f"unsupported base_url scheme {scheme!r}; only https:// or loopback http:// allowed",
            error_code="invalid_base_url",
        )
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise BridgeError("base_url must not contain userinfo credentials", error_code="invalid_base_url")
    if "?" in base_url or "#" in base_url or parsed.query or parsed.fragment:
        raise BridgeError("base_url must not contain query or fragment", error_code="invalid_base_url")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise BridgeError(f"invalid port in base_url: {exc}", error_code="invalid_base_url") from exc
    host = (parsed.hostname or "").lower()
    if not host:
        raise BridgeError("base_url missing hostname", error_code="invalid_base_url")
    if scheme == "http" and host not in LOOPBACK_HOSTS:
        raise BridgeError(
            f"cleartext http:// forbidden for non-loopback host {host!r}; use https://",
            error_code="invalid_base_url",
        )
    return base_url


def _validate_token(token: str | None) -> None:
    if token is None:
        return
    if not isinstance(token, str) or not token:
        raise BridgeError("token must be a non-empty string", error_code="invalid_token")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in token):
        raise BridgeError(
            "token must not contain CR, LF, whitespace, or control characters",
            error_code="invalid_token",
        )


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_write_json(path: Path, obj: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    fd, tmp = tempfile.mkstemp(prefix=".outbox-", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _validate_id(name: str, value: Any) -> None:
    if not isinstance(value, str) or not ID_RE.match(value) or ".." in value:
        raise BridgeError(f"invalid {name}: {value!r}")


@dataclass
class PMBridgeClient:
    """Thin client for ProofMesh `/api/v4/projects`."""

    base_url: str
    token: str | None = field(default=None, repr=False)
    outbox_dir: Path | None = None
    timeout_secs: float = 15.0
    dry_run: bool = False

    def __post_init__(self) -> None:
        _validate_base_url(self.base_url)
        _validate_token(self.token)

    def _request(
        self,
        method: str,
        path: str,
        query: dict[str, str | int] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        _validate_base_url(self.base_url)
        _validate_token(self.token)
        url = self.base_url.rstrip("/") + "/api/v4/projects" + path
        if query:
            url += "?" + urllib.parse.urlencode(query)

        data: bytes | None = None
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if body is not None:
            data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
            headers["Content-Type"] = "application/json"

        if self.dry_run:
            return {
                "dry_run": True,
                "method": method,
                "url": url,
                "body": body,
                "body_sha256": _sha256_hex(data) if data is not None else None,
            }

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with _HARDENED_OPENER.open(req, timeout=self.timeout_secs) as resp:
                status = getattr(resp, "status", None)
                if isinstance(status, int) and 300 <= status < 400:
                    raise BridgeError(
                        f"HTTP {status} redirect forbidden to prevent credential leakage",
                        status_code=status,
                        error_code="redirect_forbidden",
                    )
                raw_bytes = resp.read(MAX_RESPONSE_BYTES + 1)
                if len(raw_bytes) > MAX_RESPONSE_BYTES:
                    raise BridgeError(
                        f"response body exceeds {MAX_RESPONSE_BYTES} bytes limit on {method} {path}",
                        error_code="response_too_large",
                    )
                raw = raw_bytes.decode("utf-8")
                return json.loads(raw) if raw else {}
        except BridgeError:
            raise
        except urllib.error.HTTPError as exc:
            err_body = exc.read(MAX_ERROR_BYTES).decode("utf-8", errors="replace")
            err_code = None
            try:
                parsed = json.loads(err_body)
                if isinstance(parsed, dict):
                    err_code = parsed.get("error")
            except Exception:
                pass
            safe_body = _redact_secrets(err_body, self.token)
            raise BridgeError(
                f"HTTP {exc.code} on {method} {path}: {safe_body}",
                status_code=exc.code,
                error_code=err_code,
            ) from exc
        except (urllib.error.URLError, OSError) as exc:
            reason = _redact_secrets(str(getattr(exc, "reason", str(exc))), self.token)
            raise BridgeError(f"network error on {method} {path}: {reason}") from exc

    def list_projects(self, limit: int = 20, after: str | None = None) -> dict[str, Any]:
        q: dict[str, str | int] = {"limit": limit}
        if after is not None:
            q["after"] = after
        return self._request("GET", "", query=q)

    def get_project(self, project_id: str) -> dict[str, Any]:
        _validate_id("project_id", project_id)
        return self._request("GET", f"/{project_id}")

    def list_work(
        self,
        project_id: str,
        claimable: bool = False,
        limit: int = 20,
        after: str | None = None,
    ) -> dict[str, Any]:
        _validate_id("project_id", project_id)
        q: dict[str, str | int] = {"limit": limit}
        if claimable:
            q["claimable"] = "true"
        if after is not None:
            q["after"] = after
        return self._request("GET", f"/{project_id}/work", query=q)

    def get_work(self, project_id: str, work_id: str) -> dict[str, Any]:
        _validate_id("project_id", project_id)
        _validate_id("work_id", work_id)
        return self._request("GET", f"/{project_id}/work/{work_id}")

    def claim_work(
        self,
        project_id: str,
        work_id: str,
        work_version: int,
        expected_epoch: int,
    ) -> dict[str, Any]:
        _validate_id("project_id", project_id)
        _validate_id("work_id", work_id)
        return self._request(
            "POST",
            f"/{project_id}/work/{work_id}/claim",
            body={"work_version": work_version, "expected_epoch": expected_epoch},
        )

    def _outbox_path(self, project_id: str, work_id: str, request_id: str) -> Path:
        if self.outbox_dir is None:
            raise BridgeError("outbox_dir must be configured for durable delivery")
        _validate_id("project_id", project_id)
        _validate_id("work_id", work_id)
        _validate_id("request_id", request_id)
        safe_key = f"{project_id}__{work_id}__{request_id}.json"
        base = self.outbox_dir.resolve()
        candidate = self.outbox_dir / safe_key
        if candidate.is_symlink():
            raise BridgeError(f"outbox path must not be a symlink: {safe_key}")
        resolved = candidate.resolve()
        if resolved.parent != base:
            raise BridgeError(f"outbox path escapes outbox_dir: {safe_key}")
        return candidate

    def prepare_delivery(
        self,
        *,
        project_id: str,
        work_id: str,
        work_version: int,
        lease_epoch: int,
        request_id: str,
        kind: str,
        config_sha256: str,
        evidence_level: str,
        content_text: str,
        input_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        """Validate delivery invariants and atomically persist pre-send outbox record."""
        _validate_id("project_id", project_id)
        _validate_id("work_id", work_id)
        _validate_id("request_id", request_id)
        _validate_id("kind", kind)
        if not SHA256_RE.match(config_sha256):
            raise BridgeError(f"config_sha256 must be 64 lowercase hex chars: {config_sha256!r}")
        normalized = content_text.replace("\r\n", "\n")
        if not normalized.endswith("\n"):
            normalized += "\n"
        content_bytes = normalized.encode("utf-8")
        if len(content_bytes) > MAX_DELIVERY_CONTENT_BYTES:
            raise BridgeError(
                f"delivery content {len(content_bytes)} bytes exceeds {MAX_DELIVERY_CONTENT_BYTES}"
            )
        content_sha256 = _sha256_hex(content_bytes)
        fp = input_fingerprint or f"sha256:{config_sha256}"

        record = {
            "schema_version": 1,
            "state": "prepared",
            "project_id": project_id,
            "work_id": work_id,
            "request_id": request_id,
            "expected_content_sha256": content_sha256,
            "payload": {
                "work_version": work_version,
                "lease_epoch": lease_epoch,
                "request_id": request_id,
                "kind": kind,
                "input_fingerprint": fp,
                "config_sha256": config_sha256,
                "evidence_level": evidence_level,
                "content": normalized,
            },
            "receipt": None,
        }

        if self.outbox_dir is not None:
            path = self._outbox_path(project_id, work_id, request_id)
            if path.is_file():
                existing = json.loads(path.read_text(encoding="utf-8"))
                if existing.get("payload") != record["payload"]:
                    raise BridgeError(
                        f"local outbox conflict for request_id={request_id!r}; refuse to rotate key",
                        error_code="request_id_conflict",
                    )
                return existing
            _atomic_write_json(path, record)
        return record

    def submit_delivery(self, record: dict[str, Any]) -> dict[str, Any]:
        """Submit or idempotently replay a prepared outbox record."""
        if not isinstance(record, dict):
            raise BridgeError("delivery record must be a dict", error_code="invalid_record")
        project_id = record.get("project_id")
        work_id = record.get("work_id")
        request_id = record.get("request_id")
        _validate_id("project_id", project_id)
        _validate_id("work_id", work_id)
        _validate_id("request_id", request_id)
        payload = record.get("payload")
        if not isinstance(payload, dict):
            raise BridgeError("delivery record missing dict payload", error_code="invalid_record")
        expected_sha = record.get("expected_content_sha256")
        if not isinstance(expected_sha, str) or not SHA256_RE.match(expected_sha):
            raise BridgeError(
                "delivery record missing valid expected_content_sha256",
                error_code="invalid_record",
            )
        resp = self._request("POST", f"/{project_id}/work/{work_id}/deliveries", body=payload)
        if not self.dry_run:
            got_sha = resp.get("content_sha256")
            if not isinstance(got_sha, str) or not got_sha or got_sha != expected_sha:
                raise BridgeError(
                    f"receipt content_sha256 mismatch: expected {expected_sha}, got {got_sha!r}",
                    error_code="receipt_mismatch",
                )
            updated = dict(record)
            updated["state"] = "submitted"
            updated["receipt"] = resp
            if self.outbox_dir is not None:
                _atomic_write_json(self._outbox_path(project_id, work_id, request_id), updated)
        return resp

    def list_deliveries(
        self,
        project_id: str,
        pending: bool = False,
        limit: int = 20,
        after: str | None = None,
    ) -> dict[str, Any]:
        _validate_id("project_id", project_id)
        q: dict[str, str | int] = {"limit": limit}
        if pending:
            q["pending"] = "true"
        if after is not None:
            q["after"] = after
        return self._request("GET", f"/{project_id}/deliveries", query=q)

    def get_delivery(self, project_id: str, delivery_id: str) -> dict[str, Any]:
        _validate_id("project_id", project_id)
        _validate_id("delivery_id", delivery_id)
        return self._request("GET", f"/{project_id}/deliveries/{delivery_id}")

    def review_delivery(
        self,
        *,
        project_id: str,
        delivery_id: str,
        version: int,
        decision: str,
        note: str,
        reviewer_id: str,
        author_id: str,
    ) -> dict[str, Any]:
        _validate_id("project_id", project_id)
        _validate_id("delivery_id", delivery_id)
        if reviewer_id == author_id:
            raise BridgeError("self-review forbidden", error_code="self_review_forbidden")
        if decision not in ("accepted", "needs_revision"):
            raise BridgeError(f"invalid decision: {decision!r}")
        return self._request(
            "POST",
            f"/{project_id}/deliveries/{delivery_id}/review",
            body={"version": version, "decision": decision, "note": note},
        )

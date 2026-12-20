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
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_DELIVERY_CONTENT_BYTES = 65_536
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")


class BridgeError(RuntimeError):
    """Structured client error for PM v4 bridge operations."""

    def __init__(self, message: str, status_code: int | None = None, error_code: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code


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


def _validate_id(name: str, value: str) -> None:
    if not isinstance(value, str) or not ID_RE.match(value):
        raise BridgeError(f"invalid {name}: {value!r}")


@dataclass
class PMBridgeClient:
    """Thin client for ProofMesh `/api/v4/projects`."""

    base_url: str
    token: str | None = None
    outbox_dir: Path | None = None
    timeout_secs: float = 15.0
    dry_run: bool = False

    def _request(
        self,
        method: str,
        path: str,
        query: dict[str, str | int] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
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
            with urllib.request.urlopen(req, timeout=self.timeout_secs) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            err_code = None
            try:
                parsed = json.loads(err_body)
                if isinstance(parsed, dict):
                    err_code = parsed.get("error")
            except Exception:
                pass
            raise BridgeError(
                f"HTTP {exc.code} on {method} {path}: {err_body}",
                status_code=exc.code,
                error_code=err_code,
            ) from exc
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, "reason", str(exc))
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
        safe_key = f"{project_id}__{work_id}__{request_id}.json"
        return self.outbox_dir / safe_key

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
        project_id = record["project_id"]
        work_id = record["work_id"]
        request_id = record["request_id"]
        payload = record["payload"]
        resp = self._request("POST", f"/{project_id}/work/{work_id}/deliveries", body=payload)
        if not self.dry_run:
            expected_sha = record["expected_content_sha256"]
            got_sha = resp.get("content_sha256")
            if got_sha is not None and got_sha != expected_sha:
                raise BridgeError(
                    f"receipt content_sha256 mismatch: expected {expected_sha}, got {got_sha}",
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

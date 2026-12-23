#!/usr/bin/env python3
"""Offline, append-only lifecycle contract for proof attempts.

No network is used here.  The HTTP client remains an opt-in integration edge;
this file defines locally verifiable state and replay rules.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

SCHEMA = "proofmesh/local-contract/v1"
AXIOMS = ("propext", "Classical.choice", "Quot.sound")

def canonical(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()

def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

class ContractError(ValueError): pass

class Ledger:
    """JSONL event ledger; duplicate event ids are idempotent only for same bytes."""
    def __init__(self, path: str | Path): self.path = Path(path)
    def events(self) -> list[dict[str, Any]]:
        if not self.path.exists(): return []
        events = [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line]
        seen: dict[str, dict[str, Any]] = {}
        for event in events:
            if not isinstance(event, dict) or not isinstance(event.get("event_id"), str):
                raise ContractError("malformed ledger event")
            unsigned = dict(event)
            recorded = unsigned.pop("event_sha256", None)
            if recorded != digest(canonical(unsigned)):
                raise ContractError("ledger event digest mismatch")
            event_id = event["event_id"]
            if event_id in seen:
                raise ContractError("duplicate ledger event id")
            seen[event_id] = event
        return events
    def append(self, event_id: str, kind: str, binding: dict[str, str], data: dict[str, Any] | None = None) -> dict[str, Any]:
        event = {"schema": SCHEMA, "event_id": event_id, "kind": kind, "binding": binding, "data": data or {}}
        event["event_sha256"] = digest(canonical(event))
        for old in self.events():
            if old["event_id"] == event_id:
                if old != event: raise ContractError("event id replay payload mismatch")
                return {"replayed": True, **old}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("ab") as f:
            f.write(canonical(event) + b"\n"); f.flush(); os.fsync(f.fileno())
        return {"replayed": False, **event}

def binding(task: str, attempt: str, source_version: str, artifact: bytes, author: str) -> dict[str, str]:
    return {"task_id": task, "attempt_id": attempt, "source_version": source_version,
            "artifact_sha256": digest(artifact), "author_id": author}

def record_review(ledger: Ledger, *, event_id: str, bound: dict[str, str], reviewer: str, accepted: bool, receipt: dict[str, str], now: int | None = None) -> dict[str, Any]:
    if type(accepted) is not bool: raise ContractError("accepted must be boolean")
    t = int(time.time()) if now is None else now
    events = ledger.events()
    claims = [e for e in events if e["kind"] == "claim" and e["binding"] == bound]
    submissions = [e for e in events if e["kind"] == "submission"
                   and e["binding"].get("task_id") == bound["task_id"]
                   and e["binding"].get("attempt_id") == bound["attempt_id"]]
    if not claims or not submissions: raise ContractError("review requires matching claim and submission")
    if len(submissions) != 1:
        raise ContractError("review requires exactly one submission for task/attempt")
    submitter = submissions[0]["data"].get("submitter_id")
    if submissions[0]["binding"] != bound:
        raise ContractError("submission binding mismatch")
    if reviewer in (bound["author_id"], submitter):
        raise ContractError("author or submitter cannot review own attempt")
    payload = {"reviewer_id": reviewer, "accepted": accepted, "receipt": receipt,
               "submission_event_id": submissions[0]["event_id"], "submitter_id": submitter}
    prior = [e for e in events if e["kind"] == "review" and e["binding"] == bound]
    if prior:
        # Ledger.append accepts an exact same-event replay, while any altered
        # payload or second review event remains rejected.
        if len(prior) == 1 and prior[0]["event_id"] == event_id:
            return ledger.append(event_id, "review", bound, payload)
        raise ContractError("attempt already reviewed; duplicate accounting refused")
    validate_receipt(bound, receipt, now=t)
    if receipt.get("author_id") != bound["author_id"]: raise ContractError("receipt author mismatch")
    if receipt.get("reviewer_id") != reviewer: raise ContractError("reviewer identity mismatch")
    if not any(c["data"].get("worker_id") == submitter
               and int(c["data"].get("expires_at", 0)) > t for c in claims):
        raise ContractError("submitter claim lease expired or missing")
    return ledger.append(event_id, "review", bound, payload)

def claim(ledger: Ledger, *, event_id: str, bound: dict[str, str], worker: str, expires_at: int, now: int | None = None) -> dict[str, Any]:
    if not any(e["kind"] == "dispatch" and e["binding"] == bound for e in ledger.events()): raise ContractError("claim requires prior dispatch")
    if expires_at <= (int(time.time()) if now is None else now): raise ContractError("claim is expired")
    return ledger.append(event_id, "claim", bound, {"worker_id": worker, "expires_at": expires_at})

def submission(ledger: Ledger, *, event_id: str, bound: dict[str, str], submitter: str, request_id: str, content_sha256: str, receipt: dict[str, Any], now: int | None = None) -> dict[str, Any]:
    t = int(time.time()) if now is None else now
    events = ledger.events()
    claims = [e for e in events if e["kind"] == "claim" and e["binding"] == bound and int(e["data"].get("expires_at", 0)) > t]
    if not claims: raise ContractError("submission requires active claim")
    if submitter != claims[-1]["data"].get("worker_id"): raise ContractError("submission identity mismatch")
    prior = [e for e in events if e["kind"] == "submission"
             and e["binding"].get("task_id") == bound["task_id"]
             and e["binding"].get("attempt_id") == bound["attempt_id"]]
    if prior and not (len(prior) == 1 and prior[0]["event_id"] == event_id):
        raise ContractError("task/attempt already has a submission")
    return ledger.append(event_id, "submission", bound, {"submitter_id":submitter,"request_id":request_id,"content_sha256":content_sha256,"receipt":receipt})

def readback(ledger: Ledger, *, event_id: str, bound: dict[str, str], request_id: str, content_sha256: str, receipt: dict[str, Any]) -> dict[str, Any]:
    submissions = [e for e in ledger.events() if e["event_id"] == event_id]
    if len(submissions) != 1:
        raise ContractError("readback submission event missing or duplicated")
    event = submissions[0]
    if event["kind"] != "submission" or event["binding"] != bound:
        raise ContractError("readback target binding mismatch")
    data = event["data"]
    if data.get("request_id") != request_id:
        raise ContractError("readback request_id mismatch")
    if data.get("content_sha256") != content_sha256:
        raise ContractError("readback content digest mismatch")
    if data.get("receipt") != receipt:
        raise ContractError("readback receipt mismatch")
    return ledger.append(f"readback-{event_id}", "readback", bound,
                         {"request_id": request_id, "content_sha256": content_sha256,
                          "receipt": receipt, "matched": True})

def validate_receipt(bound: dict[str, str], receipt: dict[str, str], *, now: int | None = None) -> None:
    for key in ("task_id", "attempt_id", "source_version", "artifact_sha256"):
        if receipt.get(key) != bound.get(key): raise ContractError(f"receipt {key} mismatch")
    if "expires_at" not in receipt: raise ContractError("receipt expiry missing")
    if int(receipt["expires_at"]) <= (int(time.time()) if now is None else now):
        raise ContractError("receipt expired")

def lean_check(source: str, *, declaration: str = "smoke_true", command: list[str] | None = None, timeout: float = 20.0) -> dict[str, Any]:
    """Run fixed supplied Lean text in a fresh Lean process; timeout is unverified."""
    if re.search(r"\b(sorry|admit)\b", source): return {"status": "rejected", "reason": "placeholder_proof_forbidden", "duration_ms": 0}
    start = time.monotonic()
    try:
        proc = subprocess.run(command or ["lean", "--stdin"], input=source + f"\n#print axioms {declaration}\n", text=True, capture_output=True, timeout=timeout)
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return {"status": "unverified", "reason": "lean_missing" if isinstance(exc, FileNotFoundError) else "timeout", "duration_ms": int((time.monotonic()-start)*1000)}
    declaration_line = next((line.strip() for line in proc.stdout.splitlines()
                             if line.strip().startswith(f"'{declaration}' ")), None)
    axioms = None
    if declaration_line:
        no_axioms = re.fullmatch(
            rf"'{re.escape(declaration)}' does not depend on any axioms", declaration_line
        )
        listed = re.fullmatch(
            rf"'{re.escape(declaration)}' depends on axioms: \[(.*?)\]", declaration_line
        )
        if no_axioms:
            axioms = []
        elif listed:
            body = listed.group(1).strip()
            parsed = [] if not body else [item.strip() for item in body.split(",")]
            if all(parsed) and len(set(parsed)) == len(parsed):
                axioms = parsed
    status = "rejected" if proc.returncode else ("kernel_checked" if axioms is not None else "unverified")
    if axioms is not None and any(a not in AXIOMS for a in axioms): status = "rejected"
    return {"status": status, "exit_code": proc.returncode, "axioms": axioms,
            "stdout": proc.stdout[-2000:], "stderr": proc.stderr[-4000:], "duration_ms": int((time.monotonic()-start)*1000)}

def stages(*, exploration: str, accepted: bool | None, kernel: dict[str, Any], axioms: list[str] | None) -> dict[str, Any]:
    if accepted is not None and type(accepted) is not bool: raise ContractError("accepted must be boolean or null")
    kernel_axioms = kernel.get("axioms")
    if (kernel.get("status") != "kernel_checked" or axioms is None
            or not isinstance(kernel_axioms, list)
            or any(a not in AXIOMS for a in kernel_axioms)):
        axiom_state = "unverified"
    else:
        axiom_state = "checked" if sorted(axioms) == sorted(kernel_axioms) else "rejected"
    return {"exploration_report": exploration, "human_acceptance": accepted,
            "lean_kernel": kernel.get("status", "unverified"),
            "axiom_check": axiom_state,
            "axioms": axioms if axioms is not None else []}

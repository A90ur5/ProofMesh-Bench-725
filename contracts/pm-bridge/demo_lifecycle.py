#!/usr/bin/env python3
"""One-command, offline two-path lifecycle demonstration (fixed Lean inputs only)."""
from __future__ import annotations
import argparse, hashlib, json, os, shlex, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from client import PMBridgeClient
import local_contract as lc

def run(lean_command: list[str]) -> dict:
    t0 = time.monotonic()
    config = hashlib.sha256(b"fixed demo config v1").hexdigest()
    client = PMBridgeClient(base_url="http://127.0.0.1:0", dry_run=True)
    with tempfile.TemporaryDirectory(prefix="pm-local-demo-") as td:
        root = Path(td); ledger = lc.Ledger(root / "events.jsonl")
        runs = {}
        for name, source, decl in (
            ("good", "theorem smoke_true : True := True.intro\n", "smoke_true"),
            ("bad", "theorem smoke_false : False := by exact True.intro\n", "smoke_false"),
        ):
            artifact = source.encode("utf-8")
            bound = lc.binding("demo-task", f"attempt-{name}", "source-v1", artifact, "author-demo")
            ledger.append(f"{name}-dispatch", "dispatch", bound, {"runner_kind":"lean_fixed_sample"})
            claim = lc.claim(ledger, event_id=f"{name}-claim", bound=bound, worker="local-node", expires_at=int(time.time())+600)
            delivery = client.prepare_delivery(project_id="demo", work_id="demo-task", work_version=1,
                lease_epoch=1, request_id=f"req-{name}", kind="lean_result", config_sha256=config,
                evidence_level="kernel_candidate", content_text=json.dumps({"attempt_id":bound["attempt_id"],"artifact_sha256":bound["artifact_sha256"]}, sort_keys=True))
            response = client.submit_delivery(delivery)
            receipt = dict(bound, delivery_id=f"delivery-{name}", reviewer_id="reviewer-demo", author_id="author-demo", expires_at=int(time.time())+300)
            dry_receipt = {"dry_run": response.get("dry_run"), "body_sha256": response.get("body_sha256")}
            sub = lc.submission(ledger, event_id=f"{name}-submission", bound=bound, submitter="local-node", request_id=delivery["request_id"], content_sha256=delivery["expected_content_sha256"], receipt=dry_receipt)
            check = lc.lean_check(source, declaration=decl, command=lean_command, timeout=30)
            rb = lc.readback(ledger, event_id=f"{name}-submission", bound=bound,
                             request_id=delivery["request_id"], content_sha256=delivery["expected_content_sha256"],
                             receipt=dry_receipt)
            readback_ok = rb["data"]["matched"] and bound["artifact_sha256"] == hashlib.sha256(artifact).hexdigest()
            if name == "good":
                review = lc.record_review(ledger, event_id="good-review", bound=bound, reviewer="reviewer-demo", accepted=True, receipt=receipt)
                ledger.append("good-return", "result_return", bound, {"verification_status":check["status"], "review_event":review["event_id"]})
                state = lc.stages(exploration="fixed-sample", accepted=review["data"]["accepted"], kernel=check, axioms=check.get("axioms"))
                promoted = state["lean_kernel"] == "kernel_checked" and state["axiom_check"] == "checked" and state["human_acceptance"] is True and readback_ok
            else:
                # A failed kernel result is recorded and returned, never reviewed or promoted.
                ledger.append("bad-return", "result_return", bound, {"verification_status":check["status"]})
                promoted = False
            runs[name] = {"binding":bound,"dispatch":"recorded","claim":"recorded","submission":{"dry_run":response["dry_run"],"content_sha256":delivery["expected_content_sha256"]},"review":"accepted_by_non_author" if name=="good" else "not_promoted", "readback":"matched" if readback_ok else "mismatch","result_return":check,"promoted":promoted}
        result = {"mode":"offline_dry_run","runs":runs,"event_count":len(ledger.events()),"total_duration_ms":int((time.monotonic()-t0)*1000),"cleanup":{"temporary_files_removed":True,"credentials_used":False,"network_used":False}}
    if result["runs"]["bad"]["promoted"]:
        raise RuntimeError("failed proof was promoted")
    if result["runs"]["good"]["result_return"]["status"] != "kernel_checked" and result["runs"]["good"]["promoted"]:
        raise RuntimeError("unverified proof was promoted")
    return result

def main():
    p=argparse.ArgumentParser(); p.add_argument("--lean-command", default=os.environ.get("LEAN_COMMAND", "lean --stdin")); args=p.parse_args()
    print(json.dumps(run(shlex.split(args.lean_command)),ensure_ascii=False,indent=2))
if __name__=="__main__": main()

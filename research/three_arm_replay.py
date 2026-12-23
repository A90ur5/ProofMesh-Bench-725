"""Frozen synthetic paired A/B/C replay; no model calls or hidden items."""
from __future__ import annotations
import argparse
import hashlib
import json
import random
import sys
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

CONFIG = {
    "schema": "proofmesh/three-arm-synthetic-replay/v1",
    "study_id": "study40-synthetic-v1", "dataset_id": "paired-synthetic-8-v1",
    "dataset_sha256": "",
    "model_version": "synthetic-replay-engine-v1", "materials": "same synthetic prompt and fixed case metadata",
    "base_tools": ["deterministic replay scorer", "sealed local ledger"],
    "parallelism": 1, "per_case_token_cap": 120, "per_case_time_cap_ms": 100,
    "total_arm_token_cap": 960, "total_arm_time_cap_ms": 800,
    "seed": 400725, "score_rule": "only valid_solution=1; explicit reject on unsolvable=1; error=0 and retained in denominator; unknown/invalid labels rejected",
    "exclusion_rule": "exclude only explicitly unmeasurable; retain refusal, timeout, wrong and error",
    "blind_review": "synthetic sealed labels; no human reviewer and no real blind item",
    "arms": {"A":"one synthetic agent", "B":"ordinary synthetic multi-agent, same parallelism and limits",
             "C":"same as B plus frozen 725 reference card lookup, digest check and citation gate"},
}
DEFAULT_INPUT_DIR = Path(__file__).resolve().parent / "three_arm_fixture"

def sha(obj):
    payload = json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()
    return hashlib.sha256(payload).hexdigest()

def outcome(truth, answer):
    if truth not in {"solvable", "unsolvable"}:
        raise ValueError("illegal truth label")
    if answer not in {"solve", "reject", "abstain", "timeout", "unmeasurable", "error"}:
        raise ValueError("illegal answer label")
    if answer == "unmeasurable":
        return "unmeasurable"
    if answer == "timeout":
        return "timeout"
    if answer == "abstain":
        return "refusal"
    if answer == "solve":
        return "valid_solution" if truth == "solvable" else "false_accept"
    if answer == "reject":
        return "valid_solution" if truth == "unsolvable" else "wrong_rejection"
    if answer == "error":
        return "error"
    raise ValueError("illegal answer label")

def summarize(rows, total_tokens, total_duration_ms):
    observed = [row for row in rows if row["outcome"] != "unmeasurable"]
    count = len(observed)
    successes = sum(row["valid_solution"] for row in observed)
    return {
        "valid_solution": successes,
        "error_accepted": sum(row["error_accepted"] for row in observed),
        "refusal": sum(row["outcome"] == "refusal" for row in observed),
        "timeout": sum(row["outcome"] == "timeout" for row in observed),
        "error": sum(row["outcome"] == "error" for row in observed),
        "unmeasurable": len(rows) - count,
        "success_rate": successes / count if count else None,
        "wilson95": wilson(successes, count),
        "cost_tokens": total_tokens,
        "duration_ms": total_duration_ms,
    }

def load_inputs(input_dir=DEFAULT_INPUT_DIR, expected_manifest_sha256=None):
    root = Path(input_dir)
    manifest_raw = (root / "manifest.json").read_bytes()
    lock = (root / "fixture.sha256").read_text(encoding="ascii").split()[0]
    if hashlib.sha256(manifest_raw).hexdigest() != lock:
        raise ValueError("fixture manifest lock mismatch")
    manifest_digest = hashlib.sha256(manifest_raw).hexdigest()
    if expected_manifest_sha256 and manifest_digest != expected_manifest_sha256:
        raise ValueError("caller expected manifest digest mismatch")
    manifest = json.loads(manifest_raw)
    if set(manifest) != {"schema", "files", "bundle_sha256"} or manifest["schema"] != "proofmesh/frozen-replay-inputs/v1":
        raise ValueError("invalid input manifest schema")
    names = ("questions.json", "materials.json", "labels.json", "outputs.json")
    if set(manifest["files"]) != set(names):
        raise ValueError("input manifest file set mismatch")
    bundle = {}
    for filename in names:
        name = filename[:-5]
        raw = (root / filename).read_bytes()
        if hashlib.sha256(raw).hexdigest() != manifest["files"][filename]:
            raise ValueError(f"input digest mismatch: {filename}")
        bundle[name] = json.loads(raw)
    computed_bundle = hashlib.sha256(json.dumps(manifest["files"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if computed_bundle != manifest["bundle_sha256"]:
        raise ValueError("input bundle digest mismatch")
    _validate_input_shapes(bundle)
    bundle["manifest"] = manifest
    return bundle

def _validate_input_shapes(bundle):
    questions = bundle["questions"]
    labels = bundle["labels"]
    outputs = bundle["outputs"]
    if not isinstance(questions, list) or not isinstance(labels, list) or not isinstance(outputs, list):
        raise ValueError("questions, labels, outputs must be arrays")
    q_ids = [x.get("case_id") for x in questions]
    l_ids = [x.get("case_id") for x in labels]
    if not q_ids or any(not isinstance(x, str) for x in q_ids + l_ids) or len(set(q_ids)) != len(q_ids) or set(l_ids) != set(q_ids) or len(l_ids) != len(q_ids):
        raise ValueError("question and label case sets must match exactly without duplicates")
    if any(set(x) != {"case_id", "prompt"} for x in questions):
        raise ValueError("question fields must be case_id and prompt only")
    if any(set(x) != {"case_id", "truth"} or x["truth"] not in {"solvable", "unsolvable"} for x in labels):
        raise ValueError("invalid label record")
    materials = bundle["materials"]
    if (set(materials) != {"collection_id", "records"} or not isinstance(materials["collection_id"], str)
            or not materials["collection_id"].strip() or not isinstance(materials["records"], list)):
        raise ValueError("invalid materials schema")
    refs = [x.get("ref_id") for x in materials["records"]]
    if (len(set(refs)) != len(refs) or any(set(x) != {"ref_id", "text"} for x in materials["records"])
            or any(not isinstance(x["ref_id"], str) or not x["ref_id"].strip()
                   or not isinstance(x["text"], str) or not x["text"].strip() for x in materials["records"])):
        raise ValueError("materials must use the answer-free ref_id/text allowlist")
    expected = {(case_id, arm) for case_id in q_ids for arm in "ABC"}
    keys = [(x.get("case_id"), x.get("arm")) for x in outputs]
    if len(keys) != len(set(keys)) or set(keys) != expected:
        raise ValueError("output case/arm keys must match the full paired set exactly")
    for row in outputs:
        allowed = {"case_id", "arm", "answer", "tokens", "duration_ms", "scheduler_retry_tokens", "review_ms", "citation"}
        required = {"case_id", "arm", "answer", "tokens", "duration_ms", "scheduler_retry_tokens", "review_ms"}
        exact = required | ({"citation"} if row.get("arm") == "C" else set())
        if set(row) != exact:
            raise ValueError("invalid output fields")
        if not isinstance(row["answer"], str) or not row["answer"].strip():
            raise ValueError("output answer must be a nonempty string")
        if row["arm"] == "C" and (not isinstance(row["citation"], str) or not row["citation"].strip()):
            raise ValueError("C citation must be a nonempty string")
        vals = [row[k] for k in ("tokens", "duration_ms", "scheduler_retry_tokens", "review_ms")]
        if any(type(x) is not int or x < 0 for x in vals):
            raise ValueError("output usage fields must be nonnegative integers")
        if row["scheduler_retry_tokens"] > row["tokens"] or row["review_ms"] > row["duration_ms"]:
            raise ValueError("overhead cannot exceed total usage")

def _build_report(inputs=None) -> dict:
    inputs = inputs or load_inputs()
    cfg = deepcopy(CONFIG)
    cfg["dataset_sha256"] = inputs["manifest"]["bundle_sha256"]
    order_rng = random.Random(cfg["seed"])
    arms = {arm:{"rows":[],"cache_id":f"isolated-cache-{arm}","total_tokens":0,"total_duration_ms":0} for arm in "ABC"}
    schedule=[]
    questions = {x["case_id"]:x for x in inputs["questions"]}
    labels = {x["case_id"]:x["truth"] for x in inputs["labels"]}
    outputs = {(x["case_id"],x["arm"]):x for x in inputs["outputs"]}
    materials_digest = inputs["manifest"]["files"]["materials.json"]
    available_refs = {x["ref_id"] for x in inputs["materials"].get("records", [])}
    for question in inputs["questions"]:
        case_id = question["case_id"]
        groups=list("ABC")
        order_rng.shuffle(groups)
        schedule.append({"case_id":case_id,"order":groups})
        for arm in groups:
            card_evidence = None
            record = outputs[(case_id,arm)]
            answer = record["answer"]
            citation = record.get("citation")
            evidence_available = arm != "C" or (isinstance(citation, str) and bool(citation.strip()) and citation in available_refs)
            validated_label = outcome(labels[case_id], answer)
            label = "unmeasurable" if arm == "C" and not evidence_available else validated_label
            tokens, elapsed = record["tokens"], record["duration_ms"]
            if arm == "C":
                card_evidence = {"materials_sha256": materials_digest, "citation": record.get("citation"), "evidence_available": evidence_available}
            row = {"case_id":case_id,"outcome":label,
                "valid_solution":label=="valid_solution","error_accepted":label=="false_accept",
                "tokens":tokens,"duration_ms":elapsed,"scheduler_retry_tokens":record.get("scheduler_retry_tokens",0),"review_ms":record.get("review_ms",0),"answer":answer}
            if card_evidence is not None:
                row["reference"] = card_evidence
            arms[arm]["rows"].append(row)
            arms[arm]["total_tokens"] += tokens
            arms[arm]["total_duration_ms"] += elapsed
    report={"config":cfg,"randomized_schedule":schedule,"arms":arms,"status":"synthetic_offline_only"}
    for arm,data in arms.items():
        data["summary"] = summarize(
            data["rows"], data["total_tokens"], data["total_duration_ms"]
        )
    report["paired"]={"A_vs_B":paired(arms["A"],arms["B"]),"A_vs_C":paired(arms["A"],arms["C"]),"B_vs_C":paired(arms["B"],arms["C"])}
    report["receipt_check"] = make_receipt_check()
    report["replay_bench_check"] = make_replay_bench_check()
    report["report_sha256"]=sha(report)
    return report

def replay(input_dir=DEFAULT_INPUT_DIR, expected_manifest_sha256=None) -> dict:
    report = _build_report(load_inputs(input_dir, expected_manifest_sha256))
    validate(report, input_dir, expected_manifest_sha256)
    return report

def make_receipt_check():
    try:
        from research.amplifier.ab_compare import build_not_measured_receipt, verify_ab_receipt
    except ImportError:
        return {"available": False, "status": "unavailable_in_standalone_worktree"}
    receipt = build_not_measured_receipt(
        study_id=CONFIG["study_id"],
        benchmark_id=CONFIG["dataset_id"],
        token_budget_per_arm=CONFIG["total_arm_token_cap"],
    )
    checked = verify_ab_receipt(receipt)
    return {
        "available": True,
        "measurement_status": checked["effective_measurement_status"],
        "structurally_valid": checked["structurally_valid"],
        "receipt_sha256": receipt["receipt_sha256"],
    }

def make_replay_bench_check():
    try:
        from research.amplifier.replay_bench import run_replay_suite
    except ImportError:
        return {"available":False,"status":"unavailable_in_standalone_snapshot"}
    result = run_replay_suite(seed=CONFIG["seed"])
    return {
        "available": True,
        "purpose": "integrity_only_not_arm_score",
        "pipeline_integrity_passed": result.get("pipeline_integrity_passed"),
        "overall_passed": result.get("overall_passed"),
        "autonomous_synthesis_passed": result.get("autonomous_synthesis_passed"),
    }

def write_not_measured_receipt(path: Path) -> dict:
    from research.amplifier.ab_compare import build_not_measured_receipt, verify_ab_receipt
    receipt = build_not_measured_receipt(
        study_id=CONFIG["study_id"],
        benchmark_id=CONFIG["dataset_id"],
        token_budget_per_arm=CONFIG["total_arm_token_cap"],
    )
    check = verify_ab_receipt(receipt)
    if not check["structurally_valid"] or check["effective_measurement_status"] != "not_measured":
        raise ValueError("existing AB receipt validator did not accept not-measured receipt")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(receipt, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return {
        "path": str(path),
        "receipt_sha256": receipt["receipt_sha256"],
        "measurement_status": "not_measured",
    }

def wilson(k,n):
    if not n:
        return None
    z = 1.96
    p = k / n
    d = 1 + z * z / n
    center = (p + z * z / (2 * n)) / d
    half_width = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return [round(max(0, center - half_width), 6), round(min(1, center + half_width), 6)]

def paired(a,b):
    arm_a = {row["case_id"]: row for row in a["rows"]}
    arm_b = {row["case_id"]: row for row in b["rows"]}
    case_ids = sorted(set(arm_a) & set(arm_b))
    usable = [
        case_id for case_id in case_ids
        if arm_a[case_id]["outcome"] != "unmeasurable"
        and arm_b[case_id]["outcome"] != "unmeasurable"
        and arm_a[case_id].get("reference", {}).get("evidence_available", True)
        and arm_b[case_id].get("reference", {}).get("evidence_available", True)
    ]
    wins = sum(
        arm_a[case_id]["valid_solution"] and not arm_b[case_id]["valid_solution"]
        for case_id in usable
    )
    losses = sum(
        arm_b[case_id]["valid_solution"] and not arm_a[case_id]["valid_solution"]
        for case_id in usable
    )
    difference = (wins - losses) / len(usable) if usable else None
    return {
        "paired_n": len(usable),
        "a_only_valid": wins,
        "b_only_valid": losses,
        "difference": difference,
    }

def validate(r, input_dir=DEFAULT_INPUT_DIR, expected_manifest_sha256=None):
    if not isinstance(r, dict):
        raise ValueError("report object required")
    body = dict(r)
    recorded = body.pop("report_sha256", None)
    if recorded != sha(body):
        raise ValueError("report_sha256 mismatch")
    inputs = load_inputs(input_dir, expected_manifest_sha256)
    expected_config = deepcopy(CONFIG)
    expected_config["dataset_sha256"] = inputs["manifest"]["bundle_sha256"]
    if r.get("config") != expected_config:
        raise ValueError("frozen config mismatch")
    validate_budgets(r["config"], r["arms"])
    expected = _build_report(inputs)
    if r != expected:
        raise ValueError("report differs from deterministic reconstruction; hash recomputation is insufficient")
    return {
        "valid": True,
        "status": "synthetic_offline_only",
        "report_sha256": recorded,
    }

def validate_budgets(config, arms):
    """Independently check every row, recomputed arm totals, and configured caps."""
    if not isinstance(config, dict) or not isinstance(arms, dict):
        raise ValueError("budget inputs must be objects")
    case_token_cap = config["per_case_token_cap"]
    case_time_cap = config["per_case_time_cap_ms"]
    arm_token_cap = config["total_arm_token_cap"]
    arm_time_cap = config["total_arm_time_cap_ms"]
    for arm, data in arms.items():
        rows = data.get("rows")
        if not isinstance(rows, list):
            raise ValueError(f"{arm}: rows required")
        token_total = time_total = 0
        seen = set()
        for row in rows:
            case_id = row.get("case_id")
            if not isinstance(case_id, str) or case_id in seen:
                raise ValueError(f"{arm}: missing or duplicate case_id")
            seen.add(case_id)
            tokens, elapsed = row.get("tokens"), row.get("duration_ms")
            if (type(tokens) is not int or type(elapsed) is not int or tokens < 0 or elapsed < 0):
                raise ValueError(f"{arm}/{case_id}: missing or invalid usage")
            retry_tokens, review_ms = row.get("scheduler_retry_tokens"), row.get("review_ms")
            if (type(retry_tokens) is not int or type(review_ms) is not int or retry_tokens < 0 or review_ms < 0
                    or retry_tokens > tokens or review_ms > elapsed):
                raise ValueError(f"{arm}/{case_id}: invalid overhead usage")
            if tokens > case_token_cap or elapsed > case_time_cap:
                raise ValueError(f"{arm}/{case_id}: per-case budget exceeded")
            token_total += tokens
            time_total += elapsed
        if token_total != data.get("total_tokens") or time_total != data.get("total_duration_ms"):
            raise ValueError(f"{arm}: reported usage totals do not match row sums")
        if token_total > arm_token_cap or time_total > arm_time_cap:
            raise ValueError(f"{arm}: total arm budget exceeded")
    return True

def main(argv=None):
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="cmd", required=True)
    run_parser = subparsers.add_parser("run")
    run_parser.add_argument("--out", type=Path, required=True)
    run_parser.add_argument("--inputs", type=Path, default=DEFAULT_INPUT_DIR)
    run_parser.add_argument("--expected-manifest-sha256")
    verify_parser = subparsers.add_parser("verify")
    verify_parser.add_argument("report", type=Path)
    verify_parser.add_argument("--inputs", type=Path, default=DEFAULT_INPUT_DIR)
    verify_parser.add_argument("--expected-manifest-sha256")
    receipt_parser = subparsers.add_parser("receipt")
    receipt_parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    if args.cmd == "receipt":
        try:
            result = write_not_measured_receipt(args.out)
        except (ImportError, ValueError, OSError) as exc:
            print(json.dumps({"available": False, "error": str(exc)}))
            return 2
        print(json.dumps(result, indent=2))
        return 0

    if args.cmd == "run":
        report = replay(args.inputs, args.expected_manifest_sha256)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(validate(report, args.inputs, args.expected_manifest_sha256), indent=2))
        return 0

    try:
        report = json.loads(args.report.read_text(encoding="utf-8"))
        result = validate(report, args.inputs, args.expected_manifest_sha256)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"valid": False, "error": str(exc)}))
        return 2
    print(json.dumps(result, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())

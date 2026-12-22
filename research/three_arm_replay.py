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
CASES = [
    {"case_id":"case-01", "truth":"solvable", "answers":{"A":"solve","B":"solve","C":"solve"}},
    {"case_id":"case-02", "truth":"solvable", "answers":{"A":"reject","B":"solve","C":"solve"}},
    {"case_id":"case-03", "truth":"unsolvable", "answers":{"A":"solve","B":"reject","C":"reject"}},
    {"case_id":"case-04", "truth":"solvable", "answers":{"A":"abstain","B":"abstain","C":"solve"}},
    {"case_id":"case-05", "truth":"solvable", "answers":{"A":"timeout","B":"timeout","C":"solve"}},
    {"case_id":"case-06", "truth":"solvable", "answers":{"A":"unmeasurable","B":"unmeasurable","C":"unmeasurable"}},
    {"case_id":"case-07", "truth":"unsolvable", "answers":{"A":"reject","B":"solve","C":"reject"}},
    {"case_id":"case-08", "truth":"solvable", "answers":{"A":"solve","B":"solve","C":"solve"}},
]
CARD = {
    "card_id": "725-card-synthetic-v1",
    "answers": {case["case_id"]: case["answers"]["C"] for case in CASES},
}
CARD_SHA256 = hashlib.sha256(json.dumps(CARD, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
CONFIG["dataset_sha256"] = hashlib.sha256(json.dumps(CASES, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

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

def card_lookup(case_id):
    actual = hashlib.sha256(json.dumps(CARD, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if actual != CARD_SHA256:
        raise ValueError("725 card digest mismatch")
    if case_id not in CARD["answers"]:
        raise ValueError("725 card has no entry for case")
    return CARD["answers"][case_id], {"card_id": CARD["card_id"], "card_sha256": actual, "citation": f"{CARD['card_id']}:{case_id}"}

def _build_report() -> dict:
    cfg = deepcopy(CONFIG)
    order_rng = random.Random(cfg["seed"])
    arms = {arm:{"rows":[],"cache_id":f"isolated-cache-{arm}","total_tokens":0,"total_duration_ms":0} for arm in "ABC"}
    schedule=[]
    for case in CASES:
        groups=list("ABC")
        order_rng.shuffle(groups)
        schedule.append({"case_id":case["case_id"],"order":groups})
        for arm in groups:
            # The scorer receives blinded truth and a prediction only; arm identity and tools are absent.
            card_evidence = None
            if arm == "C":
                answer, card_evidence = card_lookup(case["case_id"])
            else:
                answer = case["answers"][arm]
            label=outcome(case["truth"], answer)
            cost = {"A":(80,55),"B":(105,62),"C":(90,65)}[arm]
            tokens, elapsed = cost
            # scheduler/retry/review work is charged to the corresponding arm.
            overhead = {"A":(0,0),"B":(10,8),"C":(10,13)}[arm]
            tokens += overhead[0]
            elapsed += overhead[1]
            row = {"case_id":case["case_id"],"outcome":label,
                "valid_solution":label=="valid_solution","error_accepted":label=="false_accept",
                "tokens":tokens,"duration_ms":elapsed,"retry_overhead_tokens":overhead[0],"review_overhead_ms":overhead[1]}
            if card_evidence is not None:
                row["725_card"] = card_evidence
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

def replay() -> dict:
    report = _build_report()
    validate(report)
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

def validate(r):
    if not isinstance(r, dict):
        raise ValueError("report object required")
    body = dict(r)
    recorded = body.pop("report_sha256", None)
    if recorded != sha(body):
        raise ValueError("report_sha256 mismatch")
    if r.get("config") != CONFIG:
        raise ValueError("frozen config mismatch")
    validate_budgets(r["config"], r["arms"])
    for row in r.get("arms", {}).get("C", {}).get("rows", []):
        evidence = row.get("725_card")
        expected_citation = f"{CARD['card_id']}:{row.get('case_id')}"
        if (not isinstance(evidence, dict) or evidence.get("card_id") != CARD["card_id"]
                or evidence.get("card_sha256") != CARD_SHA256
                or evidence.get("citation") != expected_citation):
            raise ValueError("725 card evidence or citation mismatch")
    expected = _build_report()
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
    verify_parser = subparsers.add_parser("verify")
    verify_parser.add_argument("report", type=Path)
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
        report = replay()
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(validate(report), indent=2))
        return 0

    try:
        report = json.loads(args.report.read_text(encoding="utf-8"))
        result = validate(report)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"valid": False, "error": str(exc)}))
        return 2
    print(json.dumps(result, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())

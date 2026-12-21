#!/usr/bin/env python3
"""Offline deterministic scorer for the preregistered 6-item A/B descriptive pilot."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
CLASSES = ("strict_error", "missing_input", "valid_local")


def score_arm(
    gold_items: list[dict[str, Any]],
    predictions: dict[str, str],
    *,
    arm_name: str,
    tokens_used_actual: int | None = None,
    tokens_estimated: int | None = None,
) -> dict[str, Any]:
    matrix = {g: {p: 0 for p in CLASSES} for g in CLASSES}
    false_strict_on_valid = 0
    mismatches: list[dict[str, str]] = []
    correct = 0

    for item in gold_items:
        iid = item["id"]
        gold = item["expected_label"]
        pred = predictions.get(iid)
        if pred not in CLASSES:
            mismatches.append({"id": iid, "gold": gold, "pred": str(pred)})
            continue
        matrix[gold][pred] += 1
        if pred == gold:
            correct += 1
        else:
            mismatches.append({"id": iid, "gold": gold, "pred": pred})
            if gold == "valid_local" and pred == "strict_error":
                false_strict_on_valid += 1

    n = len(gold_items)
    return {
        "arm": arm_name,
        "accuracy_n_over_N": f"{correct}/{n}",
        "false_strict_counterexample_on_valid": false_strict_on_valid,
        "confusion_matrix": matrix,
        "mismatches": mismatches,
        "tokens_used_actual": tokens_used_actual,
        "tokens_estimated": tokens_estimated,
    }


def evaluate_pilot(
    benchmark_path: Path,
    arm_preds: dict[str, tuple[dict[str, str], int | None, int | None]],
) -> dict[str, Any]:
    bench = json.loads(benchmark_path.read_text(encoding="utf-8"))
    if bench.get("dataset_split") == "regression_seed":
        raise ValueError("regression_seed data cannot be used as A/B benchmark")
    items = bench["items"]
    results = [
        score_arm(items, preds, arm_name=arm, tokens_used_actual=act, tokens_estimated=est)
        for arm, (preds, act, est) in arm_preds.items()
    ]
    report = {
        "schema_version": 1,
        "protocol_id": "ab-pilot-6-v1",
        "benchmark_id": bench["benchmark_id"],
        "study_kind": "descriptive_pilot_no_significance_claim",
        "arms": results,
    }
    raw = json.dumps(report, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    report["report_sha256"] = hashlib.sha256(raw).hexdigest()
    return report


def run_self_test() -> int:
    bench_path = HERE / "benchmarks" / "pilot_6.json"
    synthetic_arms = {
        "naked": (
            {"p6-01": "strict_error", "p6-02": "missing_input", "p6-03": "missing_input", "p6-04": "valid_local", "p6-05": "strict_error", "p6-06": "valid_local"},
            None,
            12000,
        ),
        "gate_only": (
            {"p6-01": "strict_error", "p6-02": "strict_error", "p6-03": "missing_input", "p6-04": "valid_local", "p6-05": "valid_local", "p6-06": "valid_local"},
            None,
            13500,
        ),
        "gate_kb_swarm": (
            {"p6-01": "strict_error", "p6-02": "strict_error", "p6-03": "missing_input", "p6-04": "missing_input", "p6-05": "valid_local", "p6-06": "valid_local"},
            None,
            15000,
        ),
    }
    rep = evaluate_pilot(bench_path, synthetic_arms)
    assert rep["arms"][0]["false_strict_counterexample_on_valid"] == 1
    assert rep["arms"][2]["accuracy_n_over_N"] == "6/6"
    print(json.dumps(rep, indent=2, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Preregistered 6-item A/B descriptive pilot scorer")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--benchmark", type=Path, default=HERE / "benchmarks" / "pilot_6.json")
    parser.add_argument("--predictions", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.self_test:
        return run_self_test()
    if not args.predictions:
        parser.error("pass --self-test or --predictions <file.json>")
    data = json.loads(args.predictions.read_text(encoding="utf-8"))
    arms = {
        k: (v["predictions"], v.get("tokens_used_actual"), v.get("tokens_estimated"))
        for k, v in data["arms"].items()
    }
    print(json.dumps(evaluate_pilot(args.benchmark, arms), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

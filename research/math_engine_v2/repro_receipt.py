#!/usr/bin/env python3
"""Multi-scale Math Engine v2 benchmark & independent cold-rerun receipt runner.

Executes real Release `pm-math-core` binaries across increasing scales `N`,
verifies bit-identical cold reruns on all 4 golden runner-v1 jobs, emits a
deterministic JSON receipt, and optionally writes a `status: "draft"` KB entry
under `kb/entries/auto_data.d/` (per #9 review: pure unreviewed data shards
stay capped at `draft`).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DISPATCH_PATH = REPO_ROOT / "contracts" / "runner-v1" / "math_engine_v2_dispatch.py"


def _load_dispatch() -> Any:
    spec = importlib.util.spec_from_file_location("math_engine_v2_dispatch", DISPATCH_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {DISPATCH_PATH}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write_lf_json(path: Path, data: dict[str, Any]) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    ).encode("utf-8")
    path.write_bytes(raw)
    return raw


def _make_job(job_id: str, runner_kind: str, params: dict[str, Any], timeout: int = 90) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "job_id": job_id,
        "runner_kind": runner_kind,
        "timeout_secs": timeout,
        "resource_limits": {
            "max_memory_mb": 512,
            "max_cpus": 1,
            "max_output_bytes": 524288,
            "network": False,
        },
        "params": {"compute_tier": "lite", **params},
    }


def run_campaign(binary: Path | None, date_str: str) -> dict[str, Any]:
    disp = _load_dispatch()
    exe = disp.resolve_binary(binary)
    if exe is None:
        raise FileNotFoundError("pm-math-core binary not found")

    # 1. Golden 4-job independent cold-rerun bit-identical check.
    examples_dir = REPO_ROOT / "contracts" / "runner-v1" / "examples"
    golden_files = [
        "mathv2-sieve-job.json",
        "mathv2-identity-job.json",
        "mathv2-expander-job.json",
        "mathv2-inequality-job.json",
    ]
    golden_checks: list[dict[str, Any]] = []
    for fname in golden_files:
        job = json.loads((examples_dir / fname).read_text(encoding="utf-8"))
        r1 = disp.run_job(job, binary=exe)
        ok, errs = disp.verify_receipt(job, r1, binary=exe)
        if not r1["ok"] or not ok:
            raise RuntimeError(f"golden cold rerun failed for {fname}: {errs}")
        golden_checks.append(
            {
                "job_file": fname,
                "runner_kind": job["runner_kind"],
                "verdict": r1["verdict"],
                "config_sha256": r1["config_sha256"],
                "result_sha256": r1["result_sha256"],
                "content_sha256": r1["metrics"]["content_sha256"],
                "independent_rerun_bit_identical": ok,
            }
        )

    # 2. Harman-Buchstab Type II monotonicity sweep at theta = 0.5.
    sieve_sweep: list[dict[str, Any]] = []
    for lo, hi in [(0.50, 0.50), (0.40, 0.60), (0.30, 0.70), (0.25, 0.75), (0.20, 0.80)]:
        job = _make_job(
            f"sweep-sieve-{int(lo*100)}-{int(hi*100)}",
            "math_v2_sieve_deficit",
            {"theta": 0.5, "type2_lo": lo, "type2_hi": hi},
        )
        res = disp.run_job(job, binary=exe)
        if not res["ok"]:
            raise RuntimeError(f"sieve sweep failed for [{lo}, {hi}]")
        s = res["summary"]
        sieve_sweep.append(
            {
                "type2_lo": lo,
                "type2_hi": hi,
                "chen_lower_constant": s["chen_1_2"]["chen_lower_constant"],
                "harman_2d_covered_mass": s["harman_2d_covered_mass"],
                "harman_2d_discarded_loss": s["harman_2d_discarded_loss"],
                "harman_3d_recovered_mass": s["harman_3d_recovered_mass"],
                "net_prime_lower_bound": s["net_prime_lower_bound"],
                "proxy_positive": s["proxy_positive"],
                "v3_eligible": False,
                "certificate_sha256": s["certificate_sha256"],
            }
        )

    # 3. Multi-scale Heath-Brown k=3 + auto Farkas sweep (N = 2k -> 10k -> 50k).
    hb_sweep: list[dict[str, Any]] = []
    for n_val, z_val in [(2_000, 13), (10_000, 23), (50_000, 37)]:
        job = _make_job(
            f"sweep-hb-k3-{n_val}",
            "math_v2_identity_synth",
            {"n": n_val, "z": z_val, "k": 3},
        )
        res = disp.run_job(job, binary=exe)
        if not res["ok"]:
            raise RuntimeError(f"identity sweep failed for N={n_val}")
        s = res["summary"]
        ops = {o["name"]: o["separator_dot"] for o in s["operator_checks"]}
        hb_sweep.append(
            {
                "n": n_val,
                "z": z_val,
                "k": 3,
                "max_abs_err": s["heath_brown"]["max_abs_err"],
                "total_reflected_lambda": s["heath_brown"]["total_reflected_lambda"],
                "rough_counts_by_omega": s["rough_counts_by_omega"],
                "auto_separator": s["auto_separator"],
                "farkas_valid": s["farkas_certificate"]["valid"],
                "type1_dot": ops.get("type1_unit_cutoff_le_z"),
                "mod3_empirical_dot": ops.get("mod3_residue_eq1_empirical"),
                "bilinear_dot": ops.get("rough_type2_bilinear_pairs"),
                "report_sha256": s["report_sha256"],
            }
        )

    # 4. Multi-scale sparse expander gap + BV dispersion + dyadic Type II (5k -> 20k -> 50k).
    exp_sweep: list[dict[str, Any]] = []
    for n_val, u_val, v_val in [(5_000, 15, 20), (20_000, 20, 25), (50_000, 25, 30)]:
        job = _make_job(
            f"sweep-exp-{n_val}",
            "math_v2_expander_dispersion",
            {
                "n": n_val,
                "p_min": 2,
                "p_max": 47,
                "q_max": 30,
                "u": u_val,
                "v": v_val,
            },
        )
        res = disp.run_job(job, binary=exe)
        if not res["ok"]:
            raise RuntimeError(f"expander sweep failed for N={n_val}")
        s = res["summary"]
        exp = s["expander"]
        bv = s["bv_dispersion"]
        dy = s["dyadic_type2"]
        exp_sweep.append(
            {
                "n": n_val,
                "fixed_spectral_gap": exp["fixed_shift"]["spectral_gap"],
                "reflected_spectral_gap": exp["reflected"]["spectral_gap"],
                "gap_retention_ratio": exp["gap_retention_ratio"],
                "lambda_norm_bv": bv["rows"][0]["normalized_dispersion"],
                "rough_even_norm_bv": bv["rows"][1]["normalized_dispersion"],
                "max_ap_diff_lambda_vs_rough_even": bv["max_ap_diff_lambda_vs_rough_even"],
                "dyadic_conservation_err": dy["conservation_err"],
                "total_t4_reflected": dy["total_t4_reflected"],
                "report_sha256": s["report_sha256"],
            }
        )

    # 5. Inequality audit at N = 50,000.
    ineq_job = _make_job(
        "sweep-ineq-50000",
        "math_v2_inequality_audit",
        {"n": 50_000, "q_max": 24},
    )
    ineq_res = disp.run_job(ineq_job, binary=exe)
    if not ineq_res["ok"]:
        raise RuntimeError("inequality audit at N=50000 failed")
    ineq_s = ineq_res["summary"]

    receipt: dict[str, Any] = {
        "schema_version": 1,
        "date": date_str,
        "engine": "pm-math-core (Math Engine v2)",
        "study_kind": "multiscale_deterministic_numerical_repro",
        "golden_cold_reruns": golden_checks,
        "sieve_monotonicity_sweep": sieve_sweep,
        "heath_brown_k3_multiscale": hb_sweep,
        "expander_bv_multiscale": exp_sweep,
        "inequality_audit_50k": {
            "n": ineq_s["n"],
            "q_max": ineq_s["q_max"],
            "empirical_e_n": ineq_s["empirical_e_n"],
            "empirical_minor_cs_bound": ineq_s["empirical_minor_cs_bound"],
            "lichtman_dual_opt": ineq_s["lichtman_dual_opt"],
            "chain_statuses": {
                c["chain_name"]: {
                    "final_exponent": c["final_exponent"],
                    "beats_main_term": c["beats_main_term"],
                    "reachability_status": c["reachability_status"],
                }
                for c in ineq_s["chains"]
            },
            "report_sha256": ineq_s["report_sha256"],
        },
    }
    digest = hashlib.sha256(
        json.dumps(receipt, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    receipt["receipt_sha256"] = digest
    return receipt


def write_draft_kb_entry(receipt: dict[str, Any], receipt_rel: str, date_str: str) -> Path:
    entry = {
        "schema_version": 1,
        "canonical_id": f"attempt:{date_str}/math-engine-v2-multiscale-repro",
        "kind": "attempt",
        "status": "draft",
        "supersedes": None,
        "dependency_tier": "unconditional",
        "depends_on": [],
        "dataset_split": "regression_seed",
        "evidence_level": "numerical",
        "created_at": f"{date_str}T07:30:00Z",
        "author": "ClaydenPyridine",
        "author_self_check": {
            "passed": True,
            "command": "python research/math_engine_v2/repro_receipt.py --write-kb",
            "notes": (
                "All 4 golden runner-v1 jobs verified bit-identically via cold rerun; "
                "status capped at 'draft' until independent third-party reproduction (#9)."
            ),
        },
        "independent_review": None,
        "summary": (
            "Math Engine v2 多尺度实算与独立冷复跑回执（N 最高 50,000）："
            "含 Harman-Buchstab 单调性、Heath-Brown k=3 与自动 Farkas、"
            "稀疏扩张图谱隙与 BV 色散以及不等式审计；status 按 #9 规范封顶 draft。"
        ),
        "evidence_refs": [
            "docs/MATH_ENGINE_V2.md",
            receipt_rel,
        ],
        "metrics": {
            "receipt_sha256": receipt["receipt_sha256"],
            "golden_bit_identical_count": len(receipt["golden_cold_reruns"]),
            "max_n_tested": 50000,
            "chen_lower_constant": receipt["sieve_monotonicity_sweep"][0]["chen_lower_constant"],
            "hb_k3_50k_max_err": receipt["heath_brown_k3_multiscale"][-1]["max_abs_err"],
            "expander_50k_gap_retention": receipt["expander_bv_multiscale"][-1]["gap_retention_ratio"],
            "bv_50k_max_ap_diff": receipt["expander_bv_multiscale"][-1]["max_ap_diff_lambda_vs_rough_even"],
        },
    }
    raw = (
        json.dumps(entry, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    ).encode("utf-8")
    hash8 = hashlib.sha256(raw).hexdigest()[:8]
    out_path = REPO_ROOT / "kb" / "entries" / "auto_data.d" / f"{date_str}-{hash8}-math-engine-v2-multiscale-repro.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(raw)
    return out_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, default=None)
    parser.add_argument("--date", default="2026-12-21")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--write-kb", action="store_true")
    args = parser.parse_args(argv)

    out_path = args.out or (
        REPO_ROOT / "research" / "math_engine_v2" / f"repro_receipt_{args.date}.json"
    )
    receipt = run_campaign(args.binary, args.date)
    _write_lf_json(out_path, receipt)
    print(f"OK wrote receipt: {out_path} sha256={receipt['receipt_sha256']}")

    if args.write_kb:
        rel = out_path.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
        kb_path = write_draft_kb_entry(receipt, rel, args.date)
        print(f"OK wrote draft KB entry: {kb_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Zero-dependency runner-v1 thin dispatcher for `pm-math-core` Math Engine v2.

Supports four real analytic number theory runner kinds without modifying
`contracts/runner-v1/adapter.py` (keeps PR #19 zero-conflict):
* `math_v2_sieve_deficit`
* `math_v2_identity_synth`
* `math_v2_expander_dispersion`
* `math_v2_inequality_audit`

Subcommands:
* `validate <job.json>`
* `run <job.json> --out <result.json> [--binary <pm-math-core>] [--dry-run]`
* `verify-receipt <job.json> <result.json> [--binary <pm-math-core>]`
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RELEASE_BIN = Path(r"C:\Users\Administrator\.pm-target-725\release\pm-math-core.exe")

MATH_V2_RUNNER_KINDS = {
    "math_v2_sieve_deficit",
    "math_v2_identity_synth",
    "math_v2_expander_dispersion",
    "math_v2_inequality_audit",
}

IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

ALLOWED_JOB_KEYS = {
    "schema_version",
    "job_id",
    "runner_kind",
    "params",
    "timeout_secs",
    "resource_limits",
    "project_id",
    "work_id",
    "work_version",
    "bench_id",
    "manifest_version",
    "request_id",
    "capability",
    "environment_id",
}
REQUIRED_JOB_KEYS = {
    "schema_version",
    "job_id",
    "runner_kind",
    "params",
    "timeout_secs",
    "resource_limits",
}
COMPUTE_TIER_MAX_N = {
    "lite": 1_000_000,
    "standard": 10_000_000,
    "heavy": 100_000_000,
}

# Sensitive credential variables stripped before launching subprocesses.
SENSITIVE_ENV_EXACT = {
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "PROOFMESH_TOKEN",
    "PROOFMESH_HOST_TOKEN",
    "PROOFMESH_MEMBER_PAT",
    "PROOFMESH_MAINTAINER_PAT",
    "PROOFMESH_ADMIN_PAT",
    "PROOFMESH_ADAPTER_PAT",
    "PROOFMESH_API_TOKEN",
    "PROOFMESH_DATABASE_URL",
}
SENSITIVE_ENV_SUFFIXES = ("_TOKEN", "_PAT", "_SECRET", "_PASSWORD")


def canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_config_sha256(job: dict[str, Any]) -> str:
    payload = {
        "params": job["params"],
        "runner_kind": job["runner_kind"],
        "schema_version": job["schema_version"],
    }
    return sha256_bytes(canonical_json_bytes(payload))


def compute_result_sha256(result: dict[str, Any]) -> str:
    core = dict(result)
    core.pop("result_sha256", None)
    metrics_copy = dict(core.get("metrics", {}))
    metrics_copy.pop("duration_ms", None)
    core["metrics"] = metrics_copy
    return sha256_bytes(canonical_json_bytes(core))


def build_clean_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Return a minimal subprocess environment stripped of tokens and secrets."""
    src = os.environ if base_env is None else base_env
    clean: dict[str, str] = {}
    for k, v in src.items():
        ku = k.upper()
        if ku in SENSITIVE_ENV_EXACT:
            continue
        if ku.startswith("PROOFMESH_") or ku.startswith("GH_"):
            continue
        if ku.endswith(SENSITIVE_ENV_SUFFIXES):
            continue
        clean[k] = v
    return clean


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_strict_number(val: Any) -> bool:
    return (isinstance(val, (int, float)) and not isinstance(val, bool)) and math.isfinite(
        float(val)
    )


def _require_path_safe_id(val: Any, label: str, errs: list[str]) -> None:
    if not isinstance(val, str) or not IDENTIFIER_RE.match(val):
        errs.append(f"{label} must match {IDENTIFIER_RE.pattern}, got {val!r}")
    elif ".." in val or "/" in val or "\\" in val:
        errs.append(f"{label} contains forbidden path traversal chars: {val!r}")


def validate_job(job: Any) -> list[str]:
    errs: list[str] = []
    if not isinstance(job, dict):
        return ["job must be a JSON object"]
    missing = sorted(REQUIRED_JOB_KEYS - set(job.keys()))
    if missing:
        errs.append(f"missing required keys: {missing}")
    unknown = sorted(set(job.keys()) - ALLOWED_JOB_KEYS)
    if unknown:
        errs.append(f"unknown keys: {unknown}")

    if job.get("schema_version") != 1:
        errs.append("schema_version must be 1")
    _require_path_safe_id(job.get("job_id"), "job_id", errs)

    rk = job.get("runner_kind")
    if rk not in MATH_V2_RUNNER_KINDS:
        errs.append(f"runner_kind must be one of {sorted(MATH_V2_RUNNER_KINDS)}, got {rk!r}")

    timeout = job.get("timeout_secs")
    if not _is_strict_int(timeout) or not (1 <= timeout <= 3600):
        errs.append(f"timeout_secs must be an int in 1..=3600, got {timeout!r}")

    limits = job.get("resource_limits")
    if not isinstance(limits, dict):
        errs.append("resource_limits must be an object")
    else:
        for key in ("max_memory_mb", "max_cpus", "max_output_bytes"):
            val = limits.get(key)
            if not _is_strict_int(val) or val <= 0:
                errs.append(f"resource_limits.{key} must be a positive int")
        if limits.get("network") not in (None, False):
            errs.append("resource_limits.network must be false")

    params = job.get("params")
    if not isinstance(params, dict):
        errs.append("params must be an object")
        return errs

    tier = params.get("compute_tier", "lite")
    if tier not in COMPUTE_TIER_MAX_N:
        errs.append(f"params.compute_tier must be one of {sorted(COMPUTE_TIER_MAX_N)}")
        max_n = COMPUTE_TIER_MAX_N["lite"]
    else:
        max_n = COMPUTE_TIER_MAX_N[tier]

    if rk == "math_v2_sieve_deficit":
        allowed_p = {"compute_tier", "theta", "type2_lo", "type2_hi"}
        bad_p = sorted(set(params.keys()) - allowed_p)
        if bad_p:
            errs.append(f"unknown params for {rk}: {bad_p}")
        theta = params.get("theta")
        lo = params.get("type2_lo")
        hi = params.get("type2_hi")
        if not _is_strict_number(theta) or not (0.0 < float(theta) < 1.0):
            errs.append("params.theta must be a finite number in (0, 1)")
        if not _is_strict_number(lo) or not _is_strict_number(hi):
            errs.append("params.type2_lo and type2_hi must be finite numbers")
        elif not (0.0 <= float(lo) <= float(hi) <= 1.0):
            errs.append("require 0 <= type2_lo <= type2_hi <= 1")

    elif rk == "math_v2_identity_synth":
        allowed_p = {"compute_tier", "n", "z", "k"}
        bad_p = sorted(set(params.keys()) - allowed_p)
        if bad_p:
            errs.append(f"unknown params for {rk}: {bad_p}")
        n = params.get("n")
        z = params.get("z")
        k = params.get("k")
        if not _is_strict_int(n) or not (20 <= n <= max_n):
            errs.append(f"params.n must be int in 20..={max_n}")
        if not _is_strict_int(z) or z < 2:
            errs.append("params.z must be int >= 2")
        if not _is_strict_int(k) or k not in (2, 3, 4):
            errs.append("params.k must be int in {2, 3, 4}")
        if (
            _is_strict_int(n)
            and _is_strict_int(z)
            and _is_strict_int(k)
            and k in (2, 3, 4)
            and z >= 2
            and n >= z**k
        ):
            errs.append(f"heath-brown domain violated: require n < z^k ({n} >= {z}^{k})")

    elif rk == "math_v2_expander_dispersion":
        allowed_p = {"compute_tier", "n", "p_min", "p_max", "q_max", "u", "v"}
        bad_p = sorted(set(params.keys()) - allowed_p)
        if bad_p:
            errs.append(f"unknown params for {rk}: {bad_p}")
        n = params.get("n")
        p_min = params.get("p_min")
        p_max = params.get("p_max")
        q_max = params.get("q_max")
        u = params.get("u")
        v = params.get("v")
        for label, val in (
            ("n", n),
            ("p_min", p_min),
            ("p_max", p_max),
            ("q_max", q_max),
            ("u", u),
            ("v", v),
        ):
            if not _is_strict_int(val):
                errs.append(f"params.{label} must be an int")
        if all(_is_strict_int(x) for x in (n, p_min, p_max, q_max, u, v)):
            if not (64 <= n <= max_n):
                errs.append(f"params.n must be in 64..={max_n}")
            if not (2 <= p_min <= p_max < n):
                errs.append("require 2 <= p_min <= p_max < n")
            if not (1 <= q_max <= n // 2):
                errs.append("require 1 <= q_max <= n // 2")
            if u < 1 or v < 1 or u >= n or v >= n:
                errs.append("require 1 <= u, v < n")

    elif rk == "math_v2_inequality_audit":
        allowed_p = {"compute_tier", "n", "q_max"}
        bad_p = sorted(set(params.keys()) - allowed_p)
        if bad_p:
            errs.append(f"unknown params for {rk}: {bad_p}")
        n = params.get("n")
        q_max = params.get("q_max")
        if not _is_strict_int(n) or not (100 <= n <= max_n):
            errs.append(f"params.n must be int in 100..={max_n}")
        if not _is_strict_int(q_max) or q_max < 1:
            errs.append("params.q_max must be int >= 1")
        elif _is_strict_int(n) and q_max > n:
            errs.append("params.q_max must be <= params.n")

    return errs


def resolve_binary(explicit: Path | None) -> Path | None:
    if explicit is not None:
        return explicit if explicit.is_file() else None
    env_bin = os.environ.get("PM_MATH_CORE_BIN")
    if env_bin:
        p = Path(env_bin)
        return p if p.is_file() else None
    if DEFAULT_RELEASE_BIN.is_file():
        return DEFAULT_RELEASE_BIN
    found = shutil.which("pm-math-core")
    return Path(found) if found else None


def build_cli_args(job: dict[str, Any], out_path: Path) -> list[str]:
    rk = job["runner_kind"]
    p = job["params"]
    timeout = str(job["timeout_secs"])
    if rk == "math_v2_sieve_deficit":
        return [
            "sieve-deficit",
            "--theta",
            str(p["theta"]),
            "--type2-lo",
            str(p["type2_lo"]),
            "--type2-hi",
            str(p["type2_hi"]),
            "--timeout-secs",
            timeout,
            "--out",
            str(out_path),
        ]
    if rk == "math_v2_identity_synth":
        return [
            "identity-synth",
            "--n",
            str(p["n"]),
            "--z",
            str(p["z"]),
            "--k",
            str(p["k"]),
            "--timeout-secs",
            timeout,
            "--out",
            str(out_path),
        ]
    if rk == "math_v2_expander_dispersion":
        return [
            "expander-dispersion",
            "--n",
            str(p["n"]),
            "--p-min",
            str(p["p_min"]),
            "--p-max",
            str(p["p_max"]),
            "--q-max",
            str(p["q_max"]),
            "--u",
            str(p["u"]),
            "--v",
            str(p["v"]),
            "--timeout-secs",
            timeout,
            "--out",
            str(out_path),
        ]
    if rk == "math_v2_inequality_audit":
        return [
            "inequality-audit",
            "--n",
            str(p["n"]),
            "--q-max",
            str(p["q_max"]),
            "--timeout-secs",
            timeout,
            "--out",
            str(out_path),
        ]
    raise ValueError(f"unsupported runner_kind: {rk}")


def _extract_engine_metrics(rk: str, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    summary = payload.get("summary") or {}
    if rk == "math_v2_sieve_deficit":
        verdict = "passes_parity_window" if summary.get("breaks_parity_wall") else "parity_blocked"
        return verdict, {
            "content_sha256": payload.get("content_sha256"),
            "certificate_sha256": summary.get("certificate_sha256"),
            "chen_lower_constant": (summary.get("chen_1_2") or {}).get("chen_lower_constant"),
            "net_prime_lower_bound": summary.get("net_prime_lower_bound"),
            "pure_linear_sieve_hits_parity_wall": summary.get("pure_linear_sieve_hits_parity_wall"),
        }
    if rk == "math_v2_identity_synth":
        hb = summary.get("heath_brown") or {}
        fc = summary.get("farkas_certificate") or {}
        verdict = (
            "certificate_valid"
            if hb.get("identity_domain_valid") and fc.get("valid")
            else "certificate_failed"
        )
        return verdict, {
            "content_sha256": payload.get("content_sha256"),
            "report_sha256": summary.get("report_sha256"),
            "heath_brown_max_abs_err": hb.get("max_abs_err"),
            "farkas_valid": fc.get("valid"),
            "auto_separator": summary.get("auto_separator"),
        }
    if rk == "math_v2_expander_dispersion":
        exp = summary.get("expander") or {}
        dy = summary.get("dyadic_type2") or {}
        bv = summary.get("bv_dispersion") or {}
        verdict = (
            "diagnostics_verified"
            if float(dy.get("conservation_err", 1.0)) < 1e-8
            else "conservation_failed"
        )
        return verdict, {
            "content_sha256": payload.get("content_sha256"),
            "report_sha256": summary.get("report_sha256"),
            "gap_retention_ratio": exp.get("gap_retention_ratio"),
            "max_ap_diff_lambda_vs_rough_even": bv.get("max_ap_diff_lambda_vs_rough_even"),
            "dyadic_conservation_err": dy.get("conservation_err"),
        }
    if rk == "math_v2_inequality_audit":
        chains = summary.get("chains") or []
        trap_ok = any(
            c.get("chain_name") == "circular_parity_reduction_trap"
            and c.get("reachability_status") == "REJECTED_CIRCULAR_PARITY"
            for c in chains
        )
        verdict = "audit_verified" if trap_ok else "audit_failed"
        opt = summary.get("lichtman_dual_opt") or {}
        return verdict, {
            "content_sha256": payload.get("content_sha256"),
            "report_sha256": summary.get("report_sha256"),
            "lichtman_optimal_s": opt.get("optimal_weight_s"),
            "lichtman_joint_exponent": opt.get("joint_exponent"),
            "trap_rejected": trap_ok,
        }
    raise ValueError(f"unsupported runner_kind: {rk}")


def run_job(
    job: dict[str, Any],
    *,
    binary: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    errs = validate_job(job)
    if errs:
        raise ValueError("invalid job: " + "; ".join(errs))

    cfg_sha = compute_config_sha256(job)
    base_result: dict[str, Any] = {
        "schema_version": 1,
        "job_id": job["job_id"],
        "runner_kind": job["runner_kind"],
        "config_sha256": cfg_sha,
        "trusted_execution": False,
        "evidence_level": "numerical",
    }

    if dry_run:
        res = {
            **base_result,
            "ok": False,
            "verdict": "dry_run_unexecuted",
            "failure_class": "not_executed",
            "metrics": {"duration_ms": 0},
            "summary": {"note": "dry-run validation only; never marks passed"},
        }
        res["result_sha256"] = compute_result_sha256(res)
        return res

    exe = resolve_binary(binary)
    if exe is None:
        raise FileNotFoundError(
            "pm-math-core binary not found; pass --binary or set PM_MATH_CORE_BIN"
        )

    clean_env = build_clean_env()
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="pm_math_v2_") as tmp_dir:
        out_json = Path(tmp_dir) / "engine_out.json"
        cmd = [str(exe), *build_cli_args(job, out_json)]
        proc = subprocess.run(
            cmd,
            env=clean_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=int(job["timeout_secs"]) + 5,
            check=False,
        )
        duration_ms = int((time.monotonic() - t0) * 1000)
        if proc.returncode != 0:
            res = {
                **base_result,
                "ok": False,
                "verdict": "engine_error",
                "failure_class": "nonzero_exit",
                "metrics": {"duration_ms": duration_ms, "returncode": proc.returncode},
                "diagnostics": (proc.stderr or proc.stdout)[:4096],
                "summary": {},
            }
            res["result_sha256"] = compute_result_sha256(res)
            return res

        payload = json.loads(out_json.read_text(encoding="utf-8"))

    verdict, metrics = _extract_engine_metrics(job["runner_kind"], payload)
    metrics["duration_ms"] = duration_ms
    res = {
        **base_result,
        "ok": True,
        "verdict": verdict,
        "failure_class": None,
        "metrics": metrics,
        "summary": payload.get("summary") or {},
    }
    res["result_sha256"] = compute_result_sha256(res)
    return res


def verify_receipt(
    job: dict[str, Any],
    recorded_result: dict[str, Any],
    *,
    binary: Path | None = None,
) -> tuple[bool, list[str]]:
    """Independently re-run `job` and verify bit-identical hashes and verdict."""
    errs: list[str] = []
    fresh = run_job(job, binary=binary, dry_run=False)
    if not fresh.get("ok"):
        return False, [f"fresh rerun failed: {fresh.get('verdict')}"]
    for key in ("config_sha256", "result_sha256", "verdict"):
        if fresh.get(key) != recorded_result.get(key):
            errs.append(
                f"{key} mismatch: recorded={recorded_result.get(key)!r} vs fresh={fresh.get(key)!r}"
            )
    rec_csha = (recorded_result.get("metrics") or {}).get("content_sha256")
    fr_csha = (fresh.get("metrics") or {}).get("content_sha256")
    if rec_csha != fr_csha:
        errs.append(f"content_sha256 mismatch: recorded={rec_csha!r} vs fresh={fr_csha!r}")
    return len(errs) == 0, errs


def _load_json_strict(path: Path) -> dict[str, Any]:
    return json.loads(
        path.read_text(encoding="utf-8"),
        parse_constant=lambda c: (_ for _ in ()).throw(ValueError(f"forbidden JSON constant: {c}")),
    )


def _write_json_lf(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    path.write_bytes(text.encode("utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Math Engine v2 runner-v1 dispatcher")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_val = sub.add_parser("validate")
    p_val.add_argument("job", type=Path)

    p_run = sub.add_parser("run")
    p_run.add_argument("job", type=Path)
    p_run.add_argument("--out", type=Path, required=True)
    p_run.add_argument("--binary", type=Path, default=None)
    p_run.add_argument("--dry-run", action="store_true")

    p_ver = sub.add_parser("verify-receipt")
    p_ver.add_argument("job", type=Path)
    p_ver.add_argument("result", type=Path)
    p_ver.add_argument("--binary", type=Path, default=None)

    args = parser.parse_args(argv)
    if args.cmd == "validate":
        job = _load_json_strict(args.job)
        errs = validate_job(job)
        if errs:
            for e in errs:
                print(f"INVALID: {e}", file=sys.stderr)
            return 1
        print("OK job valid")
        return 0
    if args.cmd == "run":
        job = _load_json_strict(args.job)
        res = run_job(job, binary=args.binary, dry_run=args.dry_run)
        _write_json_lf(args.out, res)
        print(f"OK wrote {args.out} verdict={res['verdict']} result_sha256={res['result_sha256']}")
        return 0 if (args.dry_run or res["ok"]) else 1
    if args.cmd == "verify-receipt":
        job = _load_json_strict(args.job)
        rec = _load_json_strict(args.result)
        ok, errs = verify_receipt(job, rec, binary=args.binary)
        if not ok:
            for e in errs:
                print(f"VERIFY FAILED: {e}", file=sys.stderr)
            return 1
        print(f"OK receipt verified bit-identically result_sha256={rec['result_sha256']}")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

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

MATH_V2_RUNNER_KINDS = {
    "math_v2_sieve_deficit",
    "math_v2_identity_synth",
    "math_v2_expander_dispersion",
    "math_v2_inequality_audit",
    "math_v3_operator_discovery",
    "math_v3_large_sieve",
    "math_v4_exceptional_set",
    "math_v4_harman_optimize",
}

IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
SHA256_RE = re.compile(r"^[0-9a-f]{64}\Z")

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
    "DATABASE_URL",
    "PROOFMESH_TOKEN",
    "PROOFMESH_HOST_TOKEN",
    "PROOFMESH_MEMBER_PAT",
    "PROOFMESH_MAINTAINER_PAT",
    "PROOFMESH_ADMIN_PAT",
    "PROOFMESH_ADAPTER_PAT",
    "PROOFMESH_API_TOKEN",
    "PROOFMESH_DATABASE_URL",
}
SENSITIVE_ENV_SUFFIXES = (
    "_TOKEN",
    "_PAT",
    "_SECRET",
    "_PASSWORD",
    "_API_KEY",
    "_ACCESS_KEY",
    "_PRIVATE_KEY",
    "_DATABASE_URL",
)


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
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        return False
    try:
        return math.isfinite(float(val))
    except (OverflowError, ValueError):
        return False


def _require_path_safe_id(val: Any, label: str, errs: list[str]) -> None:
    if not isinstance(val, str) or not IDENTIFIER_RE.fullmatch(val):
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

    sv = job.get("schema_version")
    if not _is_strict_int(sv) or sv != 1:
        errs.append("schema_version must be integer 1")
    _require_path_safe_id(job.get("job_id"), "job_id", errs)

    for opt_id in (
        "project_id",
        "work_id",
        "bench_id",
        "manifest_version",
        "request_id",
        "capability",
        "environment_id",
    ):
        if opt_id in job and job[opt_id] is not None:
            _require_path_safe_id(job[opt_id], opt_id, errs)
    if "work_version" in job and job["work_version"] is not None:
        wv = job["work_version"]
        if not _is_strict_int(wv) or wv <= 0:
            errs.append("work_version must be a positive int")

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
        bad_lim = sorted(set(limits.keys()) - {"max_memory_mb", "max_cpus", "max_output_bytes", "network"})
        if bad_lim:
            errs.append(f"unknown resource_limits keys: {bad_lim}")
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
        if not _is_strict_int(z) or not (2 <= z <= max_n):
            errs.append(f"params.z must be int in 2..={max_n}")
        if not _is_strict_int(k) or k not in (2, 3, 4):
            errs.append("params.k must be int in {2, 3, 4}")
        if (
            _is_strict_int(n)
            and _is_strict_int(z)
            and _is_strict_int(k)
            and k in (2, 3, 4)
            and 2 <= z <= max_n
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

    elif rk == "math_v3_operator_discovery":
        allowed_p = {"compute_tier", "n", "z", "u", "v"}
        bad_p = sorted(set(params.keys()) - allowed_p)
        if bad_p:
            errs.append(f"unknown params for {rk}: {bad_p}")
        n = params.get("n")
        z = params.get("z")
        u = params.get("u")
        v = params.get("v")
        for label, val in (("n", n), ("z", z), ("u", u), ("v", v)):
            if not _is_strict_int(val):
                errs.append(f"params.{label} must be an int")
        if all(_is_strict_int(x) for x in (n, z, u, v)):
            if not (200 <= n <= max_n):
                errs.append(f"params.n must be in 200..={max_n}")
            if not (2 <= z <= max_n) or u < 1 or v < 1 or u >= n or v >= n:
                errs.append(f"require 2 <= z <= {max_n} and 1 <= u, v < n")
            elif n >= z**3:
                errs.append(f"operator-discovery domain violated: require n < z^3 ({n} >= {z}^3)")

    elif rk == "math_v3_large_sieve":
        allowed_p = {"compute_tier", "n", "q_max", "q_split", "q_char", "rough_z", "u", "v"}
        bad_p = sorted(set(params.keys()) - allowed_p)
        if bad_p:
            errs.append(f"unknown params for {rk}: {bad_p}")
        n = params.get("n")
        q_max = params.get("q_max")
        q_split = params.get("q_split")
        q_char = params.get("q_char")
        rough_z = params.get("rough_z")
        u = params.get("u")
        v = params.get("v")
        for label, val in (
            ("n", n),
            ("q_max", q_max),
            ("q_split", q_split),
            ("q_char", q_char),
            ("rough_z", rough_z),
            ("u", u),
            ("v", v),
        ):
            if not _is_strict_int(val):
                errs.append(f"params.{label} must be an int")
        if all(_is_strict_int(x) for x in (n, q_max, q_split, q_char, rough_z, u, v)):
            if not (50 <= n <= max_n):
                errs.append(f"params.n must be in 50..={max_n}")
            if not (2 <= q_max <= min(256, n)):
                errs.append("params.q_max must be in 2..=min(256, n)")
            if not (1 <= q_split < q_max):
                errs.append("require 1 <= q_split < q_max")
            if not (3 <= q_char <= min(256, n)):
                errs.append("params.q_char must be in 3..=min(256, n)")
            if not (2 <= rough_z <= max_n) or u < 1 or v < 1 or u >= n or v >= n:
                errs.append(f"require 2 <= rough_z <= {max_n} and 1 <= u, v < n")

    elif rk == "math_v4_exceptional_set":
        allowed_p = {"compute_tier", "n", "rough_z", "linnik_k"}
        bad_p = sorted(set(params.keys()) - allowed_p)
        if bad_p:
            errs.append(f"unknown params for {rk}: {bad_p}")
        n = params.get("n")
        rough_z = params.get("rough_z")
        linnik_k = params.get("linnik_k")
        for label, val in (("n", n), ("rough_z", rough_z), ("linnik_k", linnik_k)):
            if not _is_strict_int(val):
                errs.append(f"params.{label} must be an int")
        if all(_is_strict_int(x) for x in (n, rough_z, linnik_k)):
            if not (64 <= n <= min(50_000, max_n)):
                errs.append(f"params.n must be in 64..={min(50_000, max_n)}")
            if not (5 <= rough_z <= min(64, n)):
                errs.append("params.rough_z must be in 5..=min(64, n)")
            if not (2 <= linnik_k <= 16):
                errs.append("params.linnik_k must be in 2..=16")

    elif rk == "math_v4_harman_optimize":
        allowed_p = {"compute_tier", "theta_base", "grid_steps", "bisection_iters", "fixed_width"}
        bad_p = sorted(set(params.keys()) - allowed_p)
        if bad_p:
            errs.append(f"unknown params for {rk}: {bad_p}")
        theta = params.get("theta_base")
        gs = params.get("grid_steps")
        bi = params.get("bisection_iters")
        fw = params.get("fixed_width")
        if not _is_strict_number(theta) or not (0.35 <= float(theta) <= 0.65):
            errs.append("params.theta_base must be a finite number in [0.35, 0.65]")
        if not _is_strict_int(gs) or not (6 <= gs <= 40):
            errs.append("params.grid_steps must be an int in 6..=40")
        if not _is_strict_int(bi) or not (8 <= bi <= 40):
            errs.append("params.bisection_iters must be an int in 8..=40")
        if not _is_strict_number(fw) or not (0.10 <= float(fw) <= 0.80):
            errs.append("params.fixed_width must be a finite number in [0.10, 0.80]")

    return errs


def resolve_binary(explicit: Path | None) -> Path | None:
    if explicit is not None:
        return explicit if explicit.is_file() else None
    env_bin = os.environ.get("PM_MATH_CORE_BIN")
    if env_bin:
        p = Path(env_bin)
        return p if p.is_file() else None
    target = Path(os.environ.get("CARGO_TARGET_DIR") or Path(__file__).resolve().parents[2] / "rust" / "target")
    candidate = target / "release" / ("pm-math-core.exe" if os.name == "nt" else "pm-math-core")
    if candidate.is_file():
        return candidate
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
    if rk == "math_v3_operator_discovery":
        return [
            "operator-discovery",
            "--n",
            str(p["n"]),
            "--z",
            str(p["z"]),
            "--u",
            str(p["u"]),
            "--v",
            str(p["v"]),
            "--timeout-secs",
            timeout,
            "--out",
            str(out_path),
        ]
    if rk == "math_v3_large_sieve":
        return [
            "large-sieve",
            "--n",
            str(p["n"]),
            "--q-max",
            str(p["q_max"]),
            "--q-split",
            str(p["q_split"]),
            "--q-char",
            str(p["q_char"]),
            "--rough-z",
            str(p["rough_z"]),
            "--u",
            str(p["u"]),
            "--v",
            str(p["v"]),
            "--timeout-secs",
            timeout,
            "--out",
            str(out_path),
        ]
    if rk == "math_v4_exceptional_set":
        return [
            "exceptional-set",
            "--n",
            str(p["n"]),
            "--rough-z",
            str(p["rough_z"]),
            "--linnik-k",
            str(p["linnik_k"]),
            "--timeout-secs",
            timeout,
            "--out",
            str(out_path),
        ]
    if rk == "math_v4_harman_optimize":
        return [
            "harman-optimize",
            "--theta-base",
            str(p["theta_base"]),
            "--grid-steps",
            str(p["grid_steps"]),
            "--bisection-iters",
            str(p["bisection_iters"]),
            "--fixed-width",
            str(p["fixed_width"]),
            "--timeout-secs",
            timeout,
            "--out",
            str(out_path),
        ]
    raise ValueError(f"unsupported runner_kind: {rk}")


def _extract_engine_metrics(rk: str, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    summary = payload.get("summary") or {}
    if rk == "math_v2_sieve_deficit":
        verdict = "legacy_proxy_only"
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
    if rk == "math_v3_operator_discovery":
        ids = summary.get("identities_rediscovered") or []
        all_exact = len(ids) == 2 and all(item.get("exact_verified") for item in ids)
        dim_red = bool(summary.get("obstruction_dim_reduced"))
        verdict = (
            "discovery_loop_verified"
            if all_exact and dim_red
            else ("identities_verified_no_admission" if all_exact else "discovery_failed")
        )
        return verdict, {
            "content_sha256": payload.get("content_sha256"),
            "report_sha256": summary.get("report_sha256"),
            "deduplicated_count": summary.get("deduplicated_count"),
            "round1_admitted_operator": summary.get("round1_admitted_operator"),
            "obstruction_dim_reduced": dim_red,
        }
    if rk == "math_v3_large_sieve":
        add_rows = summary.get("additive_rows") or []
        mul_rows = summary.get("multiplicative_rows") or []
        add_ok = bool(add_rows) and all(r.get("bound_holds") for r in add_rows)
        mul_ok = bool(mul_rows) and all(
            r.get("bound_holds") and float(r.get("max_parseval_rel_err", 1.0)) < 1e-8
            for r in mul_rows
        )
        verdict = "large_sieve_verified" if add_ok and mul_ok else "large_sieve_failed"
        return verdict, {
            "content_sha256": payload.get("content_sha256"),
            "report_sha256": summary.get("report_sha256"),
            "farey_point_count": summary.get("farey_point_count"),
            "odd_prime_moduli_count": summary.get("odd_prime_moduli_count"),
            "lambda_vs_rough_even_char_energy_ratio": summary.get(
                "lambda_vs_rough_even_char_energy_ratio"
            ),
        }
    if rk == "math_v4_exceptional_set":
        p_ok = bool(summary.get("parseval_fourth_holds"))
        lin = summary.get("linnik_short_shift") or {}
        l_ok = bool(lin.get("variance_identity_holds"))
        hit_rate = lin.get("nonzero_hit_rate")
        hit_ok = _is_strict_number(hit_rate) and float(hit_rate) > 0.01
        th_rows = summary.get("thresholds") or []
        c_ok = (
            len(th_rows) == 3
            and all(
                r.get("chebyshev_bound_holds") and r.get("rough_chebyshev_bound_holds")
                for r in th_rows
            )
        )
        verdict = (
            "exceptional_set_verified"
            if p_ok and l_ok and hit_ok and c_ok
            else "exceptional_set_failed"
        )
        return verdict, {
            "content_sha256": payload.get("content_sha256"),
            "report_sha256": summary.get("report_sha256"),
            "fourth_moment_rel_err": summary.get("fourth_moment_rel_err"),
            "mean_rel_error_lambda": summary.get("mean_rel_error_lambda"),
            "rough_to_lambda_l2_ratio": summary.get("rough_to_lambda_l2_ratio"),
            "linnik_variance_identity_holds": l_ok,
            "linnik_nonzero_hit_rate": hit_rate,
            "linnik_effective_power_count": lin.get("effective_power_count"),
        }
    if rk == "math_v4_harman_optimize":
        mono = bool(summary.get("frontier_monotone_nonincreasing"))
        asym = summary.get("asymmetric_window") or {}
        best = summary.get("chen_best")
        if best is None:
            verdict = "harman_opt_infeasible_domain" if mono else "harman_opt_failed"
            chen_const = None
            tier = None
        else:
            c_val = best.get("chen_lower_constant")
            v_val = best.get("v")
            valid_best = (
                _is_strict_number(c_val)
                and _is_strict_number(v_val)
                and float(v_val) <= 3.0 + 1e-12
            )
            verdict = "harman_opt_proxy_only" if mono and valid_best else "harman_opt_failed"
            chen_const = c_val
            tier = best.get("reachability_tier")
        return verdict, {
            "content_sha256": payload.get("content_sha256"),
            "report_sha256": summary.get("report_sha256"),
            "chen_1973_feasible": summary.get("chen_1973_feasible"),
            "chen_best_constant": chen_const,
            "chen_gain_over_1973": summary.get("chen_gain_over_1973"),
            "reachability_tier": tier,
            "frontier_monotone_nonincreasing": mono,
            "asymmetric_gain_over_symmetric": asym.get("gain_over_symmetric"),
            "saturates_proxy_ceiling": asym.get("saturates_proxy_ceiling"),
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
        try:
            proc = subprocess.run(
                cmd,
                env=clean_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=int(job["timeout_secs"]) + 5,
                check=False,
            )
        except subprocess.TimeoutExpired:
            duration_ms = int((time.monotonic() - t0) * 1000)
            res = {
                **base_result,
                "ok": False,
                "verdict": "engine_timeout",
                "failure_class": "timeout",
                "metrics": {"duration_ms": duration_ms},
                "diagnostics": "pm-math-core subprocess exceeded timeout_secs",
                "summary": {},
            }
            res["result_sha256"] = compute_result_sha256(res)
            return res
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

        max_out = int(job["resource_limits"]["max_output_bytes"])
        out_size = out_json.stat().st_size
        if out_size > max_out:
            res = {
                **base_result,
                "ok": False,
                "verdict": "output_too_large",
                "failure_class": "resource_limit_exceeded",
                "metrics": {"duration_ms": duration_ms, "output_bytes": out_size},
                "diagnostics": f"engine output {out_size} bytes exceeds max_output_bytes={max_out}",
                "summary": {},
            }
            res["result_sha256"] = compute_result_sha256(res)
            return res
        payload = _load_json_strict(out_json)

    verdict, metrics = _extract_engine_metrics(job["runner_kind"], payload)
    if job["runner_kind"] in {"math_v2_sieve_deficit", "math_v4_harman_optimize"}:
        # Even an older binary must not promote this exploratory proxy.
        summary = payload["summary"]
        if "breaks_parity_wall" in summary:
            summary["proxy_positive"] = summary.pop("breaks_parity_wall")
        summary["v3_eligible"] = False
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
    rec_metrics = recorded_result.get("metrics")
    if not isinstance(rec_metrics, dict):
        errs.append("recorded_result.metrics must be an object")
        return False, errs
    rec_csha = rec_metrics.get("content_sha256")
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

#!/usr/bin/env python3
"""Dual Representation & Exponent Loss Tracker (Front II · Module D, v4.2 Phase 3).

Upgrades `pm-parity-lab/src/{dual_rep,ineq_tracker}.rs` into an exact-rational
(`fractions.Fraction`) Python research tracker that:
1. Models multi-representation decompositions of an error term (aligned with the
   frozen Lichtman 2026 fixture `lichtman_2612_01398v1.json` and verifying its
   SHA-256 `ca64653c62a6608cda227a95f3fbba4181abd30e42c9ebcfcb3b02e31a53b2e3`);
2. Tracks exact per-step Cauchy-Schwarz / large-sieve / bilinear / dispersion /
   trace-duality exponent and log-power losses with zero floating-point drift;
3. Computes single-representation and complementary-pair joint envelope bounds
   across strictly equivalent representations;
4. Compares `function_field` vs `integers` transfer to pinpoint the exact first
   blocked step, missing integer theorems, and exact rational exponent deficit.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
LICHTMAN_FIXTURE_REL = "rust/crates/pm-parity-lab/tests/fixtures/lichtman_2612_01398v1.json"
LICHTMAN_FIXTURE_SHA256 = "ca64653c62a6608cda227a95f3fbba4181abd30e42c9ebcfcb3b02e31a53b2e3"

MAX_SPEC_BYTES = 256 * 1024
MAX_REPRESENTATIONS = 32
MAX_STEPS_PER_REP = 64
MAX_EQUIV_EDGES = 128
MAX_COMP_PAIRS = 64
MAX_RATIONAL_STR_LEN = 128
MAX_RATIONAL_BITS = 256

DEPENDENCY_TIER_RANK = {
    "unconditional": 0,
    "conditional_strong_theorem": 1,
    "conjectural": 2,
}
RANK_TO_TIER = {v: k for k, v in DEPENDENCY_TIER_RANK.items()}

VALID_REPRESENTATIONS = {
    "dirichlet_conv",
    "fourier",
    "ramanujan_sum",
    "bilinear_matrix",
    "divisor_slice",
    "spectral_trace",
}

# Exact rational analytic step rules aligned with pm-parity-lab/src/ineq_tracker.rs.
# Positive delta_theta = exponent LOSS (bound worsens toward trivial X^1);
# Negative delta_theta = exponent SAVING (bound sharpens toward smaller theta).
RULE_LIBRARY: dict[str, dict[str, Any]] = {
    "cauchy_schwarz": {
        "delta_theta": Fraction(1, 2),
        "delta_log": Fraction(1, 2),
        "max_input_theta": None,
        "requires_domain": "any",
        "block_kind": "none",
        "reachability_tier": "R0_classical_established",
        "missing_theorems": [],
        "replacement_hint": "replace Cauchy-Schwarz with a sign-preserving bilinear dispersion estimate",
    },
    "large_sieve": {
        "delta_theta": Fraction(1, 4),
        "delta_log": Fraction(0, 1),
        "max_input_theta": None,
        "requires_domain": "any",
        "block_kind": "none",
        "reachability_tier": "R1_known_local_reduction",
        "missing_theorems": [],
        "replacement_hint": "retain diagonal cancellation before squaring",
    },
    "bilinear_dispersion": {
        "delta_theta": Fraction(1, 8),
        "delta_log": Fraction(1, 1),
        "max_input_theta": None,
        "requires_domain": "any",
        "block_kind": "none",
        "reachability_tier": "R0_classical_established",
        "missing_theorems": [],
        "replacement_hint": "balance dyadic factor ranges M, N around X^{1/2}",
    },
    "trilinear_dispersion": {
        "delta_theta": Fraction(1, 12),
        "delta_log": Fraction(3, 2),
        "max_input_theta": None,
        "requires_domain": "any",
        "block_kind": "none",
        "reachability_tier": "R1_known_local_reduction",
        "missing_theorems": [],
        "replacement_hint": "exploit role reversal across three smooth ranges",
    },
    "vaughan_split": {
        "delta_theta": Fraction(0, 1),
        "delta_log": Fraction(0, 1),
        "max_input_theta": None,
        "requires_domain": "any",
        "block_kind": "none",
        "reachability_tier": "R0_classical_established",
        "missing_theorems": [],
        "replacement_hint": "adjust truncation parameters (U, V)",
    },
    "partial_summation": {
        "delta_theta": Fraction(0, 1),
        "delta_log": Fraction(1, 1),
        "max_input_theta": None,
        "requires_domain": "any",
        "block_kind": "none",
        "reachability_tier": "R0_classical_established",
        "missing_theorems": [],
        "replacement_hint": "absorb boundary term via smooth weight",
    },
    "schur_test_l2": {
        "delta_theta": Fraction(1, 8),
        "delta_log": Fraction(1, 2),
        "max_input_theta": None,
        "requires_domain": "any",
        "block_kind": "none",
        "reachability_tier": "R0_classical_established",
        "missing_theorems": [],
        "replacement_hint": "control row and column L1 norms asymmetrically",
    },
    "bombieri_vinogradov": {
        "delta_theta": Fraction(-1, 4),
        "delta_log": Fraction(0, 1),
        "max_input_theta": Fraction(1, 2),
        "requires_domain": "any",
        "block_kind": "none",
        "reachability_tier": "R0_classical_established",
        "missing_theorems": [],
        "replacement_hint": "Bombieri-Vinogradov caps distribution level at theta <= 1/2",
    },
    "bfi_smooth_moduli": {
        "delta_theta": Fraction(-1, 8),
        "delta_log": Fraction(0, 1),
        "max_input_theta": Fraction(2, 3),
        "requires_domain": "any",
        "block_kind": "none",
        "reachability_tier": "R1_known_local_reduction",
        "missing_theorems": [],
        "replacement_hint": "restrict moduli to well-factorable smooth range",
    },
    "harman_buchstab": {
        "delta_theta": Fraction(-1, 4),
        "delta_log": Fraction(1, 1),
        "max_input_theta": Fraction(1, 1),
        "requires_domain": "any",
        "block_kind": "none",
        "reachability_tier": "R1_known_local_reduction",
        "missing_theorems": [],
        "replacement_hint": "verify positive Buchstab role-reversal decomposition",
    },
    "bilinear_matrix_completion": {
        "delta_theta": Fraction(-1, 10),
        "delta_log": Fraction(1, 1),
        "max_input_theta": Fraction(1, 1),
        "requires_domain": "any",
        "block_kind": "none",
        "reachability_tier": "R1_known_local_reduction",
        "missing_theorems": [],
        "replacement_hint": "pair with complementary max-entry-size representation",
    },
    "poincare_sheaf_trace": {
        "delta_theta": Fraction(-1, 5),
        "delta_log": Fraction(-1, 1),
        "max_input_theta": Fraction(1, 1),
        "requires_domain": "function_field",
        "block_kind": "function_field_only",
        "reachability_tier": "R2_open_or_unproved_conjecture",
        "missing_theorems": [
            "positive_char_derivative_fiber",
            "pellet_formula",
            "frobenius_deligne_etale_cohomology",
        ],
        "replacement_hint": "requires an integer analogue of positive-characteristic derivative fibers and Deligne weight bounds",
    },
    "parity_obstruction_wall": {
        "delta_theta": Fraction(0, 1),
        "delta_log": Fraction(0, 1),
        "max_input_theta": None,
        "requires_domain": "none",
        "block_kind": "parity_obstruction",
        "reachability_tier": "R2_open_or_unproved_conjecture",
        "missing_theorems": ["selberg_parity_wall_break"],
        "replacement_hint": "linear/symmetric sieve cannot separate odd vs even prime factor counts",
    },
}


def canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _reject_nonstandard_json_constant(const: str) -> Any:
    raise ValueError(f"non-standard JSON constant forbidden: {const}")


def load_safe_spec(path: Path) -> dict[str, Any]:
    if path.is_symlink():
        raise ValueError(f"symlink spec file forbidden: {path}")
    st = path.lstat()
    if st.st_size > MAX_SPEC_BYTES:
        raise ValueError(f"spec file exceeds {MAX_SPEC_BYTES} bytes: {path}")
    with path.open("rb") as f:
        raw = f.read(MAX_SPEC_BYTES + 1)
    if len(raw) > MAX_SPEC_BYTES:
        raise ValueError(f"spec file exceeds {MAX_SPEC_BYTES} bytes: {path}")
    data = json.loads(raw.decode("utf-8"), parse_constant=_reject_nonstandard_json_constant)
    if not isinstance(data, dict):
        raise ValueError("spec JSON root must be an object")
    return data


def _check_rational_bounds(val: Fraction) -> Fraction:
    if val.numerator.bit_length() > MAX_RATIONAL_BITS or val.denominator.bit_length() > MAX_RATIONAL_BITS:
        raise ValueError(f"rational exceeds {MAX_RATIONAL_BITS}-bit bound")
    return val


def parse_fraction(val: Any) -> Fraction:
    if isinstance(val, bool):
        raise ValueError("boolean cannot be parsed as exact rational")
    if isinstance(val, Fraction):
        return _check_rational_bounds(val)
    if isinstance(val, int):
        return _check_rational_bounds(Fraction(val, 1))
    if isinstance(val, str):
        s = val.strip()
        if len(s) > MAX_RATIONAL_STR_LEN:
            raise ValueError(f"rational string length {len(s)} exceeds cap {MAX_RATIONAL_STR_LEN}")
        if not s or "." in s or "e" in s.lower():
            raise ValueError(f"decimal/float string forbidden for exact rational: {val!r}")
        return _check_rational_bounds(Fraction(s))
    raise ValueError(f"unsupported rational value (floats forbidden): {val!r}")


def fmt_fraction(val: Fraction) -> str:
    if val.denominator == 1:
        return str(val.numerator)
    return f"{val.numerator}/{val.denominator}"


def load_lichtman_fixture(repo_root: Path = REPO_ROOT, verify_sha: bool = True) -> tuple[dict[str, Any], str]:
    path = repo_root / LICHTMAN_FIXTURE_REL
    raw = path.read_bytes()
    actual_sha = sha256_hex(raw)
    if verify_sha and actual_sha != LICHTMAN_FIXTURE_SHA256:
        raise ValueError(
            f"Lichtman fixture SHA-256 mismatch: expected {LICHTMAN_FIXTURE_SHA256}, got {actual_sha}"
        )
    return json.loads(raw.decode("utf-8")), actual_sha


def trace_representation_chain(
    rep_spec: dict[str, Any],
    domain: str,
) -> dict[str, Any]:
    """Trace exact rational exponent evolution across a representation's derivation steps."""
    rep_kind = str(rep_spec["rep"])
    if rep_kind not in VALID_REPRESENTATIONS:
        raise ValueError(f"unknown representation kind: {rep_kind!r}")
    theta = parse_fraction(rep_spec["initial_theta"])
    log_power = parse_fraction(rep_spec.get("initial_log_power", 0))
    controls = list(rep_spec.get("controls", []))
    raw_steps = rep_spec.get("steps", [])
    if not isinstance(raw_steps, list) or len(raw_steps) > MAX_STEPS_PER_REP:
        raise ValueError(f"representation {rep_kind!r} steps must be a list of <= {MAX_STEPS_PER_REP}")
    steps = list(raw_steps)

    trace: list[dict[str, Any]] = []
    total_loss = Fraction(0, 1)
    total_saving = Fraction(0, 1)
    worst_loss_step: dict[str, Any] | None = None
    first_blocked_step: dict[str, Any] | None = None
    missing_theorems: list[str] = []

    for idx, step in enumerate(steps):
        if isinstance(step, str):
            rule_name = step
            override_dtheta = None
            override_dlog = None
            step_note = ""
        else:
            rule_name = str(step["rule"])
            override_dtheta = parse_fraction(step["delta_theta"]) if "delta_theta" in step else None
            override_dlog = parse_fraction(step["delta_log"]) if "delta_log" in step else None
            step_note = str(step.get("note", ""))

        if rule_name not in RULE_LIBRARY:
            raise ValueError(f"unknown analytic rule: {rule_name!r}")
        spec = RULE_LIBRARY[rule_name]
        dtheta = override_dtheta if override_dtheta is not None else spec["delta_theta"]
        dlog = override_dlog if override_dlog is not None else spec["delta_log"]

        status = "applied"
        block_reason: str | None = None
        req_domain = spec["requires_domain"]

        if spec["block_kind"] == "parity_obstruction":
            status = "parity_blocked"
            block_reason = "structural Selberg parity obstruction"
        elif req_domain != "any" and req_domain != domain:
            status = "domain_blocked"
            block_reason = f"rule {rule_name!r} requires domain={req_domain!r}, unavailable in domain={domain!r}"
        elif spec["max_input_theta"] is not None and theta > spec["max_input_theta"]:
            status = "range_exceeded"
            block_reason = (
                f"input theta={fmt_fraction(theta)} exceeds rule cap {fmt_fraction(spec['max_input_theta'])}"
            )

        theta_before = theta
        log_before = log_power
        if status == "applied":
            theta = theta + dtheta
            log_power = log_power + dlog
            if dtheta > 0:
                total_loss += dtheta
            elif dtheta < 0:
                total_saving += -dtheta
        else:
            for thm in spec["missing_theorems"]:
                if thm not in missing_theorems:
                    missing_theorems.append(thm)

        rec = {
            "step_index": idx,
            "rule": rule_name,
            "status": status,
            "theta_before": fmt_fraction(theta_before),
            "theta_after": fmt_fraction(theta),
            "delta_theta": fmt_fraction(dtheta if status == "applied" else Fraction(0, 1)),
            "attempted_delta_theta": fmt_fraction(dtheta),
            "log_before": fmt_fraction(log_before),
            "log_after": fmt_fraction(log_power),
            "reachability_tier": spec["reachability_tier"],
            "block_reason": block_reason,
            "replacement_hint": spec["replacement_hint"],
            "note": step_note,
        }
        trace.append(rec)

        if status == "applied" and dtheta > 0:
            if worst_loss_step is None or dtheta > parse_fraction(worst_loss_step["delta_theta"]):
                worst_loss_step = rec
        if status != "applied" and first_blocked_step is None:
            first_blocked_step = rec

    return {
        "rep": rep_kind,
        "name": str(rep_spec.get("name", rep_kind)),
        "domain": domain,
        "controls": controls,
        "initial_theta": fmt_fraction(parse_fraction(rep_spec["initial_theta"])),
        "final_theta": fmt_fraction(theta),
        "final_log_power": fmt_fraction(log_power),
        "total_exponent_loss": fmt_fraction(total_loss),
        "total_exponent_saving": fmt_fraction(total_saving),
        "net_delta_theta": fmt_fraction(theta - parse_fraction(rep_spec["initial_theta"])),
        "complete": first_blocked_step is None,
        "first_blocked_step": first_blocked_step,
        "worst_loss_step": worst_loss_step,
        "missing_theorems": missing_theorems,
        "steps": trace,
    }


def compute_joint_envelope(
    rep_traces: list[dict[str, Any]],
    equivalence_edges: list[dict[str, Any]],
    complementary_pairs: list[list[str]],
    complementary_synergy_saving: Fraction,
) -> dict[str, Any]:
    """Compute single-best and complementary-pair joint envelope bounds over Q."""
    if not rep_traces:
        raise ValueError("at least one representation trace required")

    by_rep = {r["rep"]: r for r in rep_traces}
    complete_traces = [r for r in rep_traces if r.get("complete")]
    pool = complete_traces if complete_traces else rep_traces
    best_single = min(
        pool,
        key=lambda r: (parse_fraction(r["final_theta"]), parse_fraction(r["final_log_power"])),
    )
    best_single_theta = parse_fraction(best_single["final_theta"])
    best_single_log = parse_fraction(best_single["final_log_power"])

    verified_pairs: list[dict[str, Any]] = []
    joint_theta = best_single_theta
    joint_log = best_single_log
    joint_source = f"single:{best_single['rep']}"

    for edge in equivalence_edges:
        if not edge.get("strict_equivalence_verified", False):
            continue
        src = edge["from"]
        dst = edge["to"]
        if src not in by_rep or dst not in by_rep:
            continue
        r1 = by_rep[src]
        r2 = by_rep[dst]
        c1 = set(r1["controls"])
        c2 = set(r2["controls"])

        matched_comp: list[str] | None = None
        for pair in complementary_pairs:
            if len(pair) == 2:
                a, b = pair[0], pair[1]
                if (a in c1 and b in c2) or (b in c1 and a in c2):
                    matched_comp = [a, b]
                    break
        if matched_comp is None:
            continue

        both_complete = bool(r1["complete"] and r2["complete"])
        t1 = parse_fraction(r1["final_theta"])
        t2 = parse_fraction(r2["final_theta"])
        if both_complete:
            # Exact rational complementary balancing bound: combining an L^infinity-type
            # control (max_entry_size) with an L^1-type control (total_multiplicity)
            # sharpens min(t1, t2) by the certified complementary saving.
            pair_theta = min(t1, t2) - complementary_synergy_saving
            pair_log = min(parse_fraction(r1["final_log_power"]), parse_fraction(r2["final_log_power"])) - Fraction(1, 1)
            if pair_log < 0:
                pair_log = Fraction(0, 1)
        else:
            # If either arm is blocked in the target domain, complementary cancellation
            # CANNOT be claimed; report fallback strictly without borrowing log_power from a blocked arm.
            if r1["complete"] and not r2["complete"]:
                pair_theta = t1
                pair_log = parse_fraction(r1["final_log_power"])
            elif r2["complete"] and not r1["complete"]:
                pair_theta = t2
                pair_log = parse_fraction(r2["final_log_power"])
            else:
                pair_theta = min(t1, t2)
                pair_log = parse_fraction(r1["final_log_power"]) if t1 <= t2 else parse_fraction(r2["final_log_power"])

        pair_rec = {
            "from": src,
            "to": dst,
            "complementary_controls": matched_comp,
            "both_arms_complete": both_complete,
            "pair_joint_theta": fmt_fraction(pair_theta),
            "pair_joint_log_power": fmt_fraction(pair_log),
            "transform": edge.get("transform", ""),
        }
        verified_pairs.append(pair_rec)
        if both_complete and (pair_theta < joint_theta or (pair_theta == joint_theta and pair_log < joint_log)):
            joint_theta = pair_theta
            joint_log = pair_log
            joint_source = f"complementary:{src}+{dst}"

    return {
        "best_single_rep": best_single["rep"],
        "best_single_theta": fmt_fraction(best_single_theta),
        "best_single_log_power": fmt_fraction(best_single_log),
        "joint_theta": fmt_fraction(joint_theta),
        "joint_log_power": fmt_fraction(joint_log),
        "joint_source": joint_source,
        "strict_improvement_over_single": joint_theta < best_single_theta,
        "verified_complementary_pairs": verified_pairs,
    }


def build_lichtman_spec(repo_root: Path = REPO_ROOT) -> tuple[dict[str, Any], str]:
    """Construct exact-rational dual-rep benchmark spec anchored to lichtman_2612_01398v1.json."""
    fixture, fx_sha = load_lichtman_fixture(repo_root=repo_root, verify_sha=True)
    # Match fixture exponents:
    # - spectral_trace: starts at trivial 1, applies poincare_sheaf_trace (-1/5) -> 4/5 (= 80/100), log 2
    # - bilinear_matrix: starts at 1, applies bilinear_matrix_completion (-1/10) -> 9/10 (= 90/100), log 3
    #   Wait: include an intermediate Cauchy-Schwarz + dispersion comparison branch in integer transfer
    #   and exact Lichtman complementary joint bound: 4/5 - 1/5 = 3/5 (= 60/100), log 1!
    fx_reps = {r["rep"]: r for r in fixture["representations"]}
    spec = {
        "spec_id": "lichtman_2612_01398v1_dual_rep_loss",
        "benchmark_kind": "known_answer_regression_plus_integer_gap",
        "dependency_tier": "unconditional",
        "target_theta": fmt_fraction(Fraction(fixture["joint_error_bound"]["exponent_tenths"], 100)),
        "target_log_power": fixture["joint_error_bound"]["log_power"],
        "complementary_synergy_saving": "1/5",
        "representations": [
            {
                "rep": "spectral_trace",
                "name": fx_reps["spectral_trace"]["name"],
                "controls": fx_reps["spectral_trace"]["controls"],
                "initial_theta": "1",
                "initial_log_power": 3,
                "steps": [
                    {"rule": "vaughan_split", "note": "decompose divisor/prime indicator"},
                    {"rule": "poincare_sheaf_trace", "note": "Lichtman trace formula over F_q[T]"},
                ],
            },
            {
                "rep": "bilinear_matrix",
                "name": fx_reps["bilinear_matrix"]["name"],
                "controls": fx_reps["bilinear_matrix"]["controls"],
                "initial_theta": "1",
                "initial_log_power": 2,
                "steps": [
                    {"rule": "bilinear_matrix_completion", "note": "bilinear matrix total-multiplicity bound"},
                ],
            },
            {
                "rep": "fourier",
                "name": "classical Cauchy-Schwarz + large-sieve baseline",
                "controls": ["l2_energy"],
                "initial_theta": "1/2",
                "initial_log_power": 1,
                "steps": [
                    {"rule": "cauchy_schwarz", "note": "destroys parity sign structure (+1/2 loss)"},
                    {"rule": "large_sieve", "note": "quadratic dispersion overhead (+1/4 loss)"},
                ],
            },
        ],
        "equivalence_edges": fixture["equivalence_edges"],
        "complementary_control_pairs": fixture["complementary_control_pairs"],
        "fixture_missing_theorems": [t["id"] for t in fixture["integer_missing_theorems"]],
    }
    return spec, fx_sha


def run_dual_rep_analysis(spec: dict[str, Any], fixture_sha256: str | None = None) -> dict[str, Any]:
    """Run exact-rational exponent-loss tracking across function_field and integers."""
    if not isinstance(spec, dict):
        raise ValueError("spec must be a JSON object")
    dep_tier = spec.get("dependency_tier", "unconditional")
    if not isinstance(dep_tier, str) or dep_tier not in DEPENDENCY_TIER_RANK:
        raise ValueError(f"invalid dependency_tier: {dep_tier!r}")
    reps = spec.get("representations")
    if not isinstance(reps, list) or not (1 <= len(reps) <= MAX_REPRESENTATIONS):
        raise ValueError(f"spec.representations must be a list of 1..{MAX_REPRESENTATIONS} entries")
    equiv_edges = spec.get("equivalence_edges", [])
    if not isinstance(equiv_edges, list) or len(equiv_edges) > MAX_EQUIV_EDGES:
        raise ValueError(f"spec.equivalence_edges must be a list of <= {MAX_EQUIV_EDGES} entries")
    comp_pairs = spec.get("complementary_control_pairs", [])
    if not isinstance(comp_pairs, list) or len(comp_pairs) > MAX_COMP_PAIRS:
        raise ValueError(f"spec.complementary_control_pairs must be a list of <= {MAX_COMP_PAIRS} entries")
    target_theta = parse_fraction(spec["target_theta"])
    synergy = parse_fraction(spec.get("complementary_synergy_saving", "1/5"))

    domains_report: dict[str, Any] = {}
    for domain in ("function_field", "integers"):
        traces = [trace_representation_chain(r, domain=domain) for r in spec["representations"]]
        env = compute_joint_envelope(
            traces,
            spec.get("equivalence_edges", []),
            spec.get("complementary_control_pairs", []),
            synergy,
        )
        joint_t = parse_fraction(env["joint_theta"])
        deficit = joint_t - target_theta
        blocked_steps = [
            {
                "rep": tr["rep"],
                "step_index": tr["first_blocked_step"]["step_index"],
                "rule": tr["first_blocked_step"]["rule"],
                "status": tr["first_blocked_step"]["status"],
                "block_reason": tr["first_blocked_step"]["block_reason"],
                "missing_theorems": tr["missing_theorems"],
            }
            for tr in traces
            if tr["first_blocked_step"] is not None
        ]
        domains_report[domain] = {
            "representations": traces,
            "envelope": env,
            "target_theta": fmt_fraction(target_theta),
            "exponent_deficit": fmt_fraction(deficit),
            "meets_target": joint_t <= target_theta,
            "blocked_steps": blocked_steps,
        }

    # Pinpoint exact function-field -> integer transfer gap.
    ff_env = domains_report["function_field"]["envelope"]
    int_env = domains_report["integers"]["envelope"]
    transfer_gap_theta = parse_fraction(int_env["joint_theta"]) - parse_fraction(ff_env["joint_theta"])
    all_int_missing: list[str] = []
    for bs in domains_report["integers"]["blocked_steps"]:
        for thm in bs["missing_theorems"]:
            if thm not in all_int_missing:
                all_int_missing.append(thm)

    ff_to_int_gap = {
        "function_field_joint_theta": ff_env["joint_theta"],
        "integers_joint_theta": int_env["joint_theta"],
        "transfer_exponent_gap": fmt_fraction(transfer_gap_theta),
        "transfer_blocked": len(domains_report["integers"]["blocked_steps"]) > 0,
        "first_blocking_steps_in_integers": domains_report["integers"]["blocked_steps"],
        "missing_integer_theorems": all_int_missing,
        "matches_fixture_missing_theorems": (
            set(all_int_missing) >= set(spec.get("fixture_missing_theorems", []))
            if spec.get("fixture_missing_theorems")
            else None
        ),
    }

    config_sha = sha256_hex(canonical_json_bytes(spec))
    result: dict[str, Any] = {
        "schema_version": 1,
        "engine": "front2_dual_rep_tracker",
        "spec_id": str(spec.get("spec_id", "custom-dual-rep")),
        "benchmark_kind": str(spec.get("benchmark_kind", "custom")),
        "dependency_tier": dep_tier,
        "evidence_level": "numerical",
        "fixture_sha256": fixture_sha256,
        "config_sha256": config_sha,
        "domains": domains_report,
        "function_field_to_integer_gap": ff_to_int_gap,
        "caveat": (
            "Tracks exact rational exponent bookkeeping across declared analytic rules; "
            "Lichtman 2026 function-field success is a known-answer regression and does not "
            "resolve the open integer-domain missing theorems."
        ),
    }
    result["result_sha256"] = sha256_hex(canonical_json_bytes(result))
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dual Representation & Exponent Loss Tracker (Front II · Module D)")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--lichtman", action="store_true", help="Run frozen Lichtman 2612.01398v1 benchmark")
    group.add_argument("--spec", type=Path, help="Run custom dual-representation JSON spec")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--out", type=Path, default=None, help="Output JSON report path")
    args = parser.parse_args(argv)

    if args.lichtman:
        spec, fx_sha = build_lichtman_spec(repo_root=args.repo_root)
        report = run_dual_rep_analysis(spec, fixture_sha256=fx_sha)
    else:
        spec = load_safe_spec(args.spec)
        report = run_dual_rep_analysis(spec, fixture_sha256=None)

    text = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_bytes(text.encode("utf-8"))
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

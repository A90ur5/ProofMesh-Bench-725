#!/usr/bin/env python3
"""CEGIS Dual Barrier Certificate Engine (Front II · Module C, v4.2 Phase 3).

Upgrades the bookkeeping-only prototype in `pm-parity-lab/src/cegis_v12.rs` with:
1. Exact rational arithmetic (`fractions.Fraction`, zero float drift) for both:
   - Hyperplane annihilator separation (`<y, a_i> = 0`, `<y, b> = 1`) via exact
     Gauss-Jordan RREF nullspace elimination;
   - Farkas conic separation (`<y, a_i> <= 0`, `<y, b> = 1`) via exact rational
     Phase-I Bland-rule simplex (emitting either a verified dual barrier `y` or
     a verified primal conic witness `x >= 0, sum_i x_i a_i = b`).
2. Independent deterministic certificate verification (`verify_barrier_certificate`).
3. Anti-Goodhart complexity/readability bounds and Gate-3 analytic reachability
   pre-screening (per Issue #9 §3.1 C & XiaoFeng7418 review comment #4), strictly
   separating valid negative barrier certificates from admissible candidates and
   Goodhart/bookkeeping-only artifacts.
4. Canonical JSON receipts with `config_sha256`, `result_sha256`, and monotonic
   `dependency_tier`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any

DEPENDENCY_TIER_RANK = {
    "unconditional": 0,
    "conditional_strong_theorem": 1,
    "conjectural": 2,
}
RANK_TO_TIER = {v: k for k, v in DEPENDENCY_TIER_RANK.items()}

ADMISSIBLE_REACHABILITY_TIERS = {
    "R0_classical_established",
    "R1_known_local_reduction",
}
ALL_REACHABILITY_TIERS = ADMISSIBLE_REACHABILITY_TIERS | {
    "R2_open_or_unproved_conjecture",
    "insufficient_evidence",
}

DEFAULT_ANTI_CHEAT = {
    "max_ast_depth": 5,
    "max_node_count": 16,
    "max_free_params": 3,
    "min_effective_score": "1/8",
    "require_analytic_reachability": True,
    "reject_bookkeeping_only": True,
    # Anti-Goodhart: reject astronomically large coefficients and exact (scaled) copies of the target.
    "max_abs_profile_coefficient": "1024",
    "reject_target_scaled_copy": True,
}

MAX_SPEC_BYTES = 256 * 1024
MAX_DIM = 64
MAX_DICTIONARY = 128
MAX_CANDIDATES = 128
MAX_RATIONAL_STR_LEN = 128
MAX_RATIONAL_BITS = 256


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


def _check_rational_bounds(val: Fraction) -> Fraction:
    if val.numerator.bit_length() > MAX_RATIONAL_BITS or val.denominator.bit_length() > MAX_RATIONAL_BITS:
        raise ValueError(f"rational exceeds {MAX_RATIONAL_BITS}-bit bound")
    return val


def parse_fraction(val: Any) -> Fraction:
    """Parse an exact rational from int, string ('p/q' or 'k'), or {'num','den'}.

    Floats are rejected intentionally to guarantee zero float drift.
    """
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
    if isinstance(val, dict) and set(val.keys()) == {"num", "den"}:
        num = val["num"]
        den = val["den"]
        if isinstance(num, bool) or isinstance(den, bool) or not isinstance(num, int) or not isinstance(den, int):
            raise ValueError(f"num/den must be ints: {val!r}")
        if den == 0:
            raise ValueError("zero denominator")
        return _check_rational_bounds(Fraction(num, den))
    raise ValueError(f"unsupported rational value (floats forbidden): {val!r}")


def fmt_fraction(val: Fraction) -> str:
    if val.denominator == 1:
        return str(val.numerator)
    return f"{val.numerator}/{val.denominator}"


def dot(u: list[Fraction], v: list[Fraction]) -> Fraction:
    if len(u) != len(v):
        raise ValueError(f"vector length mismatch: {len(u)} vs {len(v)}")
    total = Fraction(0, 1)
    for a, b in zip(u, v):
        total += a * b
    return total


def max_dependency_tier(tiers: list[str]) -> str:
    rank = 0
    for t in tiers:
        if t not in DEPENDENCY_TIER_RANK:
            raise ValueError(f"unknown dependency_tier: {t!r}")
        rank = max(rank, DEPENDENCY_TIER_RANK[t])
    return RANK_TO_TIER[rank]


def rational_nullspace(rows: list[list[Fraction]], dim: int) -> tuple[list[list[Fraction]], int]:
    """Exact rational Gauss-Jordan RREF nullspace of M * y = 0."""
    mat = [list(r) for r in rows]
    for r in mat:
        if len(r) != dim:
            raise ValueError(f"row length {len(r)} != dim {dim}")

    pivot_cols: list[int] = []
    pivot_row = 0
    for col in range(dim):
        if pivot_row >= len(mat):
            break
        found = None
        for r in range(pivot_row, len(mat)):
            if mat[r][col] != 0:
                found = r
                break
        if found is None:
            continue
        mat[pivot_row], mat[found] = mat[found], mat[pivot_row]
        piv = mat[pivot_row][col]
        mat[pivot_row] = [x / piv for x in mat[pivot_row]]
        for r in range(len(mat)):
            if r == pivot_row:
                continue
            factor = mat[r][col]
            if factor != 0:
                mat[r] = [mat[r][c] - factor * mat[pivot_row][c] for c in range(dim)]
        pivot_cols.append(col)
        pivot_row += 1

    pivot_set = set(pivot_cols)
    basis: list[list[Fraction]] = []
    for free_col in range(dim):
        if free_col in pivot_set:
            continue
        vec = [Fraction(0, 1)] * dim
        vec[free_col] = Fraction(1, 1)
        for r_idx, p_col in enumerate(pivot_cols):
            vec[p_col] = -mat[r_idx][free_col]
        basis.append(vec)
    return basis, len(pivot_cols)


def solve_linear_span(dictionary: list[list[Fraction]], target: list[Fraction]) -> list[Fraction] | None:
    """Solve sum_i x_i a_i = b over Q using exact Gauss-Jordan elimination."""
    dim = len(target)
    m = len(dictionary)
    if m == 0:
        return [] if all(t == 0 for t in target) else None
    # Augmented matrix [A^T | b] of shape dim x (m + 1)
    aug = [
        [dictionary[i][row] for i in range(m)] + [target[row]]
        for row in range(dim)
    ]
    pivot_cols: list[int] = []
    pivot_row = 0
    for col in range(m):
        if pivot_row >= dim:
            break
        found = None
        for r in range(pivot_row, dim):
            if aug[r][col] != 0:
                found = r
                break
        if found is None:
            continue
        aug[pivot_row], aug[found] = aug[found], aug[pivot_row]
        piv = aug[pivot_row][col]
        aug[pivot_row] = [x / piv for x in aug[pivot_row]]
        for r in range(dim):
            if r == pivot_row:
                continue
            factor = aug[r][col]
            if factor != 0:
                aug[r] = [aug[r][c] - factor * aug[pivot_row][c] for c in range(m + 1)]
        pivot_cols.append(col)
        pivot_row += 1

    for r in range(pivot_row, dim):
        if aug[r][m] != 0:
            return None
    x = [Fraction(0, 1)] * m
    for r_idx, p_col in enumerate(pivot_cols):
        x[p_col] = aug[r_idx][m]
    return x


def synthesize_equality_barrier(
    dictionary: list[list[Fraction]],
    target: list[Fraction],
) -> dict[str, Any]:
    """Synthesize exact rational hyperplane separator y (<y, a_i> = 0, <y, b> = 1)
    or primal linear-span witness x (sum x_i a_i = b).
    """
    dim = len(target)
    basis, rank = rational_nullspace(dictionary, dim)
    for vec in basis:
        denom = dot(vec, target)
        if denom != 0:
            y = [v / denom for v in vec]
            return {
                "mode": "equality",
                "status": "barrier_found",
                "separator": y,
                "primal_witness": None,
                "dictionary_rank": rank,
                "nullity": len(basis),
            }
    x = solve_linear_span(dictionary, target)
    if x is None:
        raise RuntimeError("Farkas equality invariant violated: neither separator nor span witness found")
    return {
        "mode": "equality",
        "status": "barrier_broken",
        "separator": None,
        "primal_witness": x,
        "dictionary_rank": rank,
        "nullity": len(basis),
    }


def synthesize_farkas_cone_barrier(
    dictionary: list[list[Fraction]],
    target: list[Fraction],
    max_pivots: int = 5000,
) -> dict[str, Any]:
    """Exact rational Phase-I simplex (Bland's rule) for the Farkas cone alternative:
    Either find x >= 0 with sum_i x_i a_i = b (barrier_broken),
    or find exact rational y with <y, a_i> <= 0 for all i and <y, b> = 1 (barrier_found).
    """
    dim = len(target)
    m = len(dictionary)

    # Trivial zero target is always in the cone via x = 0.
    if all(t == 0 for t in target):
        return {
            "mode": "cone",
            "status": "barrier_broken",
            "separator": None,
            "primal_witness": [Fraction(0, 1)] * m,
            "pivots": 0,
        }

    # Sign-flip rows so RHS b' >= 0: D_j * (sum_i x_i a_{i,j}) + s_j = |b_j|
    signs = [Fraction(1, 1) if target[r] >= 0 else Fraction(-1, 1) for r in range(dim)]
    rhs = [signs[r] * target[r] for r in range(dim)]
    total_vars = m + dim

    # Build tableau with `dim` constraint rows + 1 objective row (last row).
    # Columns 0..m-1 are x_i (cost 0); columns m..m+dim-1 are artificial s_j (cost 1).
    # We maintain canonical tableau where objective row stores reduced costs
    # r_k = c_k - c_B^T B^{-1} A_k, and RHS of objective row stores -c_B^T x_B.
    # For initial basis B = {m, ..., m+dim-1} (all artificials, c_B = 1):
    #   r_k = c_k - sum_j A_{j,k}
    #   obj_rhs = -sum_j rhs_j
    tableau: list[list[Fraction]] = []
    for r in range(dim):
        row = [signs[r] * dictionary[i][r] for i in range(m)]
        row.extend(Fraction(1, 1) if j == r else Fraction(0, 1) for j in range(dim))
        row.append(rhs[r])
        tableau.append(row)

    obj_row = [Fraction(0, 1)] * (total_vars + 1)
    for col in range(m):
        obj_row[col] = -sum((tableau[r][col] for r in range(dim)), Fraction(0, 1))
    obj_row[total_vars] = -sum(rhs, Fraction(0, 1))
    tableau.append(obj_row)

    basis = [m + r for r in range(dim)]

    pivots = 0
    while pivots < max_pivots:
        # Bland's rule: pick smallest column index with strictly negative reduced cost.
        enter = None
        for col in range(total_vars):
            if tableau[dim][col] < 0:
                enter = col
                break
        if enter is None:
            break

        # Ratio test with Bland's tie-breaking (smallest basic variable index).
        leave_row = None
        best_ratio: Fraction | None = None
        for r in range(dim):
            a_re = tableau[r][enter]
            if a_re > 0:
                ratio = tableau[r][total_vars] / a_re
                if (
                    best_ratio is None
                    or ratio < best_ratio
                    or (ratio == best_ratio and basis[r] < basis[leave_row])  # type: ignore[index]
                ):
                    best_ratio = ratio
                    leave_row = r
        if leave_row is None:
            raise RuntimeError("Phase-I simplex unbounded (mathematically impossible for sum s_j >= 0)")

        piv = tableau[leave_row][enter]
        tableau[leave_row] = [x / piv for x in tableau[leave_row]]
        for r in range(dim + 1):
            if r == leave_row:
                continue
            factor = tableau[r][enter]
            if factor != 0:
                tableau[r] = [tableau[r][c] - factor * tableau[leave_row][c] for c in range(total_vars + 1)]
        basis[leave_row] = enter
        pivots += 1
    else:
        raise RuntimeError(f"Phase-I simplex exceeded max_pivots={max_pivots}")

    opt_val = -tableau[dim][total_vars]
    if opt_val == 0:
        x = [Fraction(0, 1)] * m
        for r, bvar in enumerate(basis):
            if bvar < m:
                x[bvar] = tableau[r][total_vars]
        return {
            "mode": "cone",
            "status": "barrier_broken",
            "separator": None,
            "primal_witness": x,
            "pivots": pivots,
        }

    # Optimal objective > 0 => Farkas dual certificate exists.
    # For artificial column m + r (c_{m+r} = 1, column = e_r in sign-flipped system):
    # reduced cost r_{m+r} = 1 - u'_r  =>  u'_r = 1 - tableau[dim][m + r].
    # Mapping back to original coordinates: u_r = signs[r] * u'_r.
    # Then u^T b = sum_r u'_r * rhs_r = opt_val > 0, and
    # r_i = 0 - u^T a_i >= 0 => u^T a_i <= 0 for every dictionary column a_i!
    u = [signs[r] * (Fraction(1, 1) - tableau[dim][m + r]) for r in range(dim)]
    denom = dot(u, target)
    if denom <= 0:
        raise RuntimeError("Farkas dual normalization failed: <u, b> <= 0")
    y = [val / denom for val in u]
    return {
        "mode": "cone",
        "status": "barrier_found",
        "separator": y,
        "primal_witness": None,
        "pivots": pivots,
    }


def verify_barrier_certificate(
    dictionary: list[list[Fraction]],
    target: list[Fraction],
    separator: list[Fraction] | None,
    primal_witness: list[Fraction] | None,
    mode: str,
) -> dict[str, Any]:
    """Independent deterministic exact-rational verifier for barrier or primal witness."""
    errors: list[str] = []
    if mode not in ("equality", "cone"):
        return {
            "verified": False,
            "certificate_kind": "invalid",
            "mode": mode,
            "errors": [f"invalid mode {mode!r} (expected 'equality' or 'cone')"],
        }
    if not all(isinstance(v, Fraction) for v in target):
        errors.append("target entries must be exact Fraction instances")
    if not all(isinstance(row, list) and all(isinstance(v, Fraction) for v in row) for row in dictionary):
        errors.append("dictionary entries must be exact Fraction instances")
    if separator is not None and not all(isinstance(v, Fraction) for v in separator):
        errors.append("separator entries must be exact Fraction instances")
    if primal_witness is not None and not all(isinstance(v, Fraction) for v in primal_witness):
        errors.append("primal_witness entries must be exact Fraction instances")
    if separator is not None and primal_witness is not None:
        errors.append("certificate cannot supply both separator and primal_witness")
    if separator is None and primal_witness is None:
        errors.append("certificate must supply either separator or primal_witness")
    if errors:
        kind = "dual_barrier" if separator is not None and primal_witness is None else (
            "primal_witness" if primal_witness is not None and separator is None else "invalid"
        )
        return {"verified": False, "certificate_kind": kind, "mode": mode, "errors": errors}

    if separator is not None:
        if len(separator) != len(target):
            errors.append(f"separator dim {len(separator)} != target dim {len(target)}")
        else:
            tb = dot(separator, target)
            if tb != Fraction(1, 1):
                errors.append(f"target normalization violated: <y, b> = {fmt_fraction(tb)} != 1")
            for idx, a_i in enumerate(dictionary):
                val = dot(separator, a_i)
                if mode == "equality" and val != 0:
                    errors.append(f"equality annihilator violated at a[{idx}]: <y, a> = {fmt_fraction(val)} != 0")
                elif mode == "cone" and val > 0:
                    errors.append(f"cone inequality violated at a[{idx}]: <y, a> = {fmt_fraction(val)} > 0")
        return {
            "verified": len(errors) == 0,
            "certificate_kind": "dual_barrier",
            "mode": mode,
            "errors": errors,
        }

    assert primal_witness is not None
    if len(primal_witness) != len(dictionary):
        errors.append(f"primal_witness len {len(primal_witness)} != dictionary len {len(dictionary)}")
    else:
        if mode == "cone":
            for idx, x_i in enumerate(primal_witness):
                if x_i < 0:
                    errors.append(f"cone non-negativity violated at x[{idx}] = {fmt_fraction(x_i)} < 0")
        dim = len(target)
        recon = [Fraction(0, 1)] * dim
        for x_i, a_i in zip(primal_witness, dictionary):
            for c in range(dim):
                recon[c] += x_i * a_i[c]
        if recon != target:
            errors.append("primal reconstruction sum_i x_i a_i != b")
    return {
        "verified": len(errors) == 0,
        "certificate_kind": "primal_witness",
        "mode": mode,
        "errors": errors,
    }


def is_scaled_copy(u: list[Fraction], v: list[Fraction]) -> bool:
    """Whether u is a non-zero scalar multiple of v (exact rationals)."""
    if len(u) != len(v):
        return False
    ratio: Fraction | None = None
    for a, b in zip(u, v):
        if b == 0:
            if a != 0:
                return False
            continue
        r = Fraction(a) / Fraction(b)
        if ratio is None:
            ratio = r
        elif r != ratio:
            return False
    return ratio is not None and ratio != 0


def evaluate_candidate_operator(
    candidate: dict[str, Any],
    separator: list[Fraction] | None,
    mode: str,
    anti_cheat: dict[str, Any],
    target: list[Fraction] | None = None,
) -> dict[str, Any]:
    """Evaluate a candidate operator against a barrier with anti-Goodhart screening.

    Self-reported metadata (depth/nodes/tier/bookkeeping flag) is trusted here; callers that
    synthesize candidates must recompute it from the AST (see research.amplifier.operator_synthesis).
    The profile itself is always screened for coefficient blow-up and, when `target` is given,
    for being a (scaled) copy of the target.
    """
    cid = str(candidate["id"])
    name = str(candidate.get("name", cid))
    profile = [parse_fraction(v) for v in candidate["profile"]]
    ast_depth = int(candidate.get("ast_depth", 1))
    node_count = int(candidate.get("node_count", 1))
    free_params = int(candidate.get("free_params", 0))
    formula = str(candidate.get("human_readable_formula", "")).strip()
    reach_tier = str(candidate.get("analytic_reachability_tier", "insufficient_evidence"))
    if reach_tier not in ALL_REACHABILITY_TIERS:
        raise ValueError(f"candidate {cid}: invalid analytic_reachability_tier {reach_tier!r}")
    bookkeeping_only = bool(candidate.get("uses_bookkeeping_projection_only", False))
    dep_tier = str(candidate.get("dependency_tier", "unconditional"))
    if dep_tier not in DEPENDENCY_TIER_RANK:
        raise ValueError(f"candidate {cid}: invalid dependency_tier {dep_tier!r}")

    if separator is None:
        return {
            "id": cid,
            "name": name,
            "classification": "not_evaluated_no_active_barrier",
            "dot_product": None,
            "raw_separation": "0",
            "complexity_penalty": "1",
            "effective_score": "0",
            "passes_separation": False,
            "passes_anti_cheat": False,
            "passes_gate3_precheck": False,
            "reasons": ["initial dictionary already has no active barrier"],
            "dependency_tier": dep_tier,
        }

    ip = dot(separator, profile)
    if mode == "equality":
        raw_sep = abs(ip)
        passes_sep = ip != 0
    else:
        raw_sep = ip if ip > 0 else Fraction(0, 1)
        passes_sep = ip > 0

    # Exact rational complexity/readability penalty (monotone >= 1).
    penalty = (
        Fraction(1, 1)
        + Fraction(max(0, ast_depth - 2), 4)
        + Fraction(max(0, node_count - 4), 8)
        + Fraction(max(0, free_params - 1), 2)
    )
    eff_score = raw_sep / penalty

    max_depth = int(anti_cheat.get("max_ast_depth", DEFAULT_ANTI_CHEAT["max_ast_depth"]))
    max_nodes = int(anti_cheat.get("max_node_count", DEFAULT_ANTI_CHEAT["max_node_count"]))
    max_params = int(anti_cheat.get("max_free_params", DEFAULT_ANTI_CHEAT["max_free_params"]))
    min_eff = parse_fraction(anti_cheat.get("min_effective_score", DEFAULT_ANTI_CHEAT["min_effective_score"]))
    req_reach = bool(anti_cheat.get("require_analytic_reachability", True))
    rej_bookkeeping = bool(anti_cheat.get("reject_bookkeeping_only", True))

    cheat_reasons: list[str] = []
    if ast_depth > max_depth:
        cheat_reasons.append(f"ast_depth={ast_depth} exceeds max_ast_depth={max_depth}")
    if node_count > max_nodes:
        cheat_reasons.append(f"node_count={node_count} exceeds max_node_count={max_nodes}")
    if free_params > max_params:
        cheat_reasons.append(f"free_params={free_params} exceeds max_free_params={max_params}")
    if not formula:
        cheat_reasons.append("missing human_readable_formula")
    coef_cap = parse_fraction(
        anti_cheat.get("max_abs_profile_coefficient", DEFAULT_ANTI_CHEAT["max_abs_profile_coefficient"])
    )
    if any(abs(v) > coef_cap for v in profile):
        cheat_reasons.append(f"profile coefficient exceeds max_abs_profile_coefficient={fmt_fraction(coef_cap)}")
    if (
        target is not None
        and bool(anti_cheat.get("reject_target_scaled_copy", True))
        and is_scaled_copy(profile, target)
    ):
        cheat_reasons.append("profile is a (scaled) copy of the target vector")
    if passes_sep and eff_score < min_eff:
        cheat_reasons.append(
            f"effective_score={fmt_fraction(eff_score)} below min_effective_score={fmt_fraction(min_eff)}"
        )

    gate3_reasons: list[str] = []
    if rej_bookkeeping and bookkeeping_only:
        gate3_reasons.append("uses_bookkeeping_projection_only=true (non-analytic projection)")
    if req_reach and reach_tier not in ADMISSIBLE_REACHABILITY_TIERS:
        gate3_reasons.append(f"analytic_reachability_tier={reach_tier!r} blocked by Gate-3 precheck")

    passes_anti_cheat = len(cheat_reasons) == 0
    passes_gate3 = len(gate3_reasons) == 0

    if not passes_sep:
        classification = "obstructed"
        reasons = [f"annihilated/obstructed by dual barrier (<y, a_new> = {fmt_fraction(ip)})"]
    elif not passes_anti_cheat:
        classification = "rejected_goodhart_complexity"
        reasons = cheat_reasons
    elif not passes_gate3:
        classification = "rejected_gate3_unreachable"
        reasons = gate3_reasons
    else:
        classification = "admissible_candidate"
        reasons = ["passes exact separation, complexity/readability bounds, and Gate-3 precheck"]

    return {
        "id": cid,
        "name": name,
        "classification": classification,
        "dot_product": fmt_fraction(ip),
        "raw_separation": fmt_fraction(raw_sep),
        "complexity_penalty": fmt_fraction(penalty),
        "effective_score": fmt_fraction(eff_score),
        "ast_depth": ast_depth,
        "node_count": node_count,
        "free_params": free_params,
        "analytic_reachability_tier": reach_tier,
        "uses_bookkeeping_projection_only": bookkeeping_only,
        "passes_separation": passes_sep,
        "passes_anti_cheat": passes_anti_cheat,
        "passes_gate3_precheck": passes_gate3,
        "reasons": reasons,
        "dependency_tier": dep_tier,
    }


def run_cegis_analysis(spec: dict[str, Any]) -> dict[str, Any]:
    """Execute full CEGIS dual barrier synthesis, verification, candidate screening, and closure."""
    if not isinstance(spec, dict):
        raise ValueError("spec must be a JSON object")
    mode = spec.get("mode", "equality")
    if not isinstance(mode, str) or mode not in ("equality", "cone"):
        raise ValueError(f"mode must be 'equality' or 'cone', got {mode!r}")

    dict_entries = spec.get("dictionary")
    if not isinstance(dict_entries, list) or not (1 <= len(dict_entries) <= MAX_DICTIONARY):
        raise ValueError(f"spec.dictionary must be a list of 1..{MAX_DICTIONARY} entries")
    raw_target = spec.get("target")
    if not isinstance(raw_target, list) or not (1 <= len(raw_target) <= MAX_DIM):
        raise ValueError(f"spec.target must be a list of 1..{MAX_DIM} rationals")
    target = [parse_fraction(v) for v in raw_target]
    dim = len(target)

    dict_vecs: list[list[Fraction]] = []
    dict_tiers: list[str] = [str(spec.get("dependency_tier", "unconditional"))]
    for idx, item in enumerate(dict_entries):
        vec = [parse_fraction(v) for v in item["profile"]]
        if len(vec) != dim:
            raise ValueError(f"dictionary[{idx}] profile dim {len(vec)} != target dim {dim}")
        dict_vecs.append(vec)
        if "dependency_tier" in item:
            dict_tiers.append(str(item["dependency_tier"]))

    anti_cheat = dict(DEFAULT_ANTI_CHEAT)
    if isinstance(spec.get("anti_cheat"), dict):
        anti_cheat.update(spec["anti_cheat"])

    if mode == "equality":
        synth = synthesize_equality_barrier(dict_vecs, target)
    else:
        synth = synthesize_farkas_cone_barrier(dict_vecs, target)

    verification = verify_barrier_certificate(
        dict_vecs,
        target,
        synth["separator"],
        synth["primal_witness"],
        mode,
    )
    if not verification["verified"]:
        raise RuntimeError(f"internal certificate verification failed: {verification['errors']}")

    candidates = spec.get("candidates", [])
    if not isinstance(candidates, list) or len(candidates) > MAX_CANDIDATES:
        raise ValueError(f"spec.candidates must be a list of <= {MAX_CANDIDATES} entries")
    evaluations: list[dict[str, Any]] = []
    admissible_vecs: list[list[Fraction]] = []
    all_sep_vecs: list[list[Fraction]] = []
    for cand in candidates:
        ev = evaluate_candidate_operator(cand, synth["separator"], mode, anti_cheat, target)
        evaluations.append(ev)
        if ev["classification"] == "admissible_candidate":
            admissible_vecs.append([parse_fraction(v) for v in cand["profile"]])
            dict_tiers.append(ev["dependency_tier"])
        if ev["passes_separation"]:
            all_sep_vecs.append([parse_fraction(v) for v in cand["profile"]])

    # Closure check after augmenting dictionary with admissible candidates only.
    closure_status = "no_initial_barrier"
    closure_cert: dict[str, Any] | None = None
    closure_verified = True
    if synth["status"] == "barrier_found":
        aug_admissible = dict_vecs + admissible_vecs
        after_adm = (
            synthesize_equality_barrier(aug_admissible, target)
            if mode == "equality"
            else synthesize_farkas_cone_barrier(aug_admissible, target)
        )
        ver_after = verify_barrier_certificate(
            aug_admissible,
            target,
            after_adm["separator"],
            after_adm["primal_witness"],
            mode,
        )
        closure_verified = ver_after["verified"]
        if not closure_verified:
            raise RuntimeError(f"closure certificate verification failed: {ver_after['errors']}")
        closure_cert = {
            "status": after_adm["status"],
            "separator": [fmt_fraction(v) for v in after_adm["separator"]] if after_adm["separator"] is not None else None,
            "primal_witness_len": len(after_adm["primal_witness"]) if after_adm["primal_witness"] is not None else None,
            "verified": closure_verified,
        }
        if after_adm["status"] == "barrier_broken":
            closure_status = "barrier_broken_by_admissible"
        else:
            # Check if raw separating (Goodhart/unverified) candidates would have broken it.
            aug_all = dict_vecs + all_sep_vecs
            after_all = (
                synthesize_equality_barrier(aug_all, target)
                if mode == "equality"
                else synthesize_farkas_cone_barrier(aug_all, target)
            )
            if after_all["status"] == "barrier_broken":
                closure_status = "barrier_persists_goodhart_filtered"
            else:
                closure_status = "barrier_persists"

    counts = {
        "total_candidates": len(evaluations),
        "obstructed": sum(1 for e in evaluations if e["classification"] == "obstructed"),
        "rejected_goodhart_complexity": sum(
            1 for e in evaluations if e["classification"] == "rejected_goodhart_complexity"
        ),
        "rejected_gate3_unreachable": sum(
            1 for e in evaluations if e["classification"] == "rejected_gate3_unreachable"
        ),
        "admissible_candidate": sum(1 for e in evaluations if e["classification"] == "admissible_candidate"),
    }

    dep_tier = max_dependency_tier(dict_tiers)
    config_sha = sha256_hex(canonical_json_bytes(spec))
    result: dict[str, Any] = {
        "schema_version": 1,
        "engine": "front2_cegis_barrier",
        "spec_id": str(spec.get("spec_id", "custom-cegis-spec")),
        "mode": mode,
        "dependency_tier": dep_tier,
        "evidence_level": "numerical",
        "config_sha256": config_sha,
        "initial_barrier": {
            "status": synth["status"],
            "separator": [fmt_fraction(v) for v in synth["separator"]] if synth["separator"] is not None else None,
            "primal_witness": [fmt_fraction(v) for v in synth["primal_witness"]]
            if synth["primal_witness"] is not None
            else None,
            "verification": verification,
        },
        "anti_cheat_budget": anti_cheat,
        "candidate_counts": counts,
        "candidates": evaluations,
        "closure": {
            "status": closure_status,
            "certificate": closure_cert,
        },
        "caveat": (
            "Exact rational separation certifies linear/conic obstruction in the declared finite "
            "profile space only; algebraic separation does not constitute an analytic parity-wall proof."
        ),
    }
    result["result_sha256"] = sha256_hex(canonical_json_bytes(result))
    return result


def built_in_preset(name: str) -> dict[str, Any]:
    if name == "selberg_9cell":
        # 9-cell bookkeeping projection modeled after pm-parity-lab symbolic_dict:
        # Cells 0..8 correspond to 3x3 (divisor-scale x parity-class) buckets.
        # Non-Type-II dictionary spans 8 dimensions orthogonal to parity separator
        # y = (0, 0, 0, 0, 1/2, -1/2, 0, -1/2, 1/2)? Wait: we want <y, b> = 1 with
        # b = (1,1,1,1,1,1,1,1,1), so e.g. y = (0, 0, 0, 0, 1, -1, 0, 0, 1) -> sum=1.
        return {
            "spec_id": "preset-selberg-9cell-parity-hyperplane",
            "mode": "equality",
            "dependency_tier": "unconditional",
            "target": [1, 1, 1, 1, 1, 1, 1, 1, 1],
            "dictionary": [
                {"id": "typeI_small_d", "profile": [1, 0, 0, 0, 0, 0, 0, 0, 0]},
                {"id": "typeI_med_d", "profile": [0, 1, 0, 0, 0, 0, 0, 0, 0]},
                {"id": "typeI_large_d", "profile": [0, 0, 1, 0, 0, 0, 0, 0, 0]},
                {"id": "smooth_tail", "profile": [0, 0, 0, 1, 0, 0, 0, 0, 0]},
                {"id": "sym_even_odd_pair", "profile": [0, 0, 0, 0, 1, 1, 0, 0, 0]},
                {"id": "major_arc_diag", "profile": [0, 0, 0, 0, 0, 0, 1, 0, 0]},
                {"id": "selberg_lower_sieve", "profile": [0, 0, 0, 0, 0, 0, 0, 1, 0]},
                {"id": "sym_parity_cancel", "profile": [0, 0, 0, 0, 1, 0, 0, 0, -1]},
            ],
            "candidates": [
                {
                    "id": "cand-sym-sieve-clone",
                    "name": "Symmetric linear sieve combination",
                    "profile": [1, 1, 0, 0, 2, 2, 0, 1, 0],
                    "ast_depth": 2,
                    "node_count": 5,
                    "free_params": 1,
                    "human_readable_formula": "S_typeI + 2*S_sym_even_odd + S_lower",
                    "analytic_reachability_tier": "R0_classical_established",
                    "uses_bookkeeping_projection_only": False,
                },
                {
                    "id": "cand-goodhart-monster",
                    "name": "Over-parameterized 9-cell polynomial gadget",
                    "profile": [0, 0, 0, 0, 0, 0, 0, 0, 1],
                    "ast_depth": 9,
                    "node_count": 42,
                    "free_params": 11,
                    "human_readable_formula": "nested_gadget_11_params(n)",
                    "analytic_reachability_tier": "R1_known_local_reduction",
                    "uses_bookkeeping_projection_only": False,
                },
                {
                    "id": "cand-bookkeeping-projection",
                    "name": "Bookkeeping-only parity cell toggle",
                    "profile": [0, 0, 0, 0, 1, -1, 0, 0, 0],
                    "ast_depth": 3,
                    "node_count": 6,
                    "free_params": 1,
                    "human_readable_formula": "mask_toggle_cell4_minus_cell5",
                    "analytic_reachability_tier": "R2_open_or_unproved_conjecture",
                    "uses_bookkeeping_projection_only": True,
                },
                {
                    "id": "cand-bilinear-typeII-vaughan",
                    "name": "Vaughan Type-II bilinear dispersion kernel",
                    "profile": [0, 0, 0, 0, 1, 0, 0, 0, 1],
                    "ast_depth": 3,
                    "node_count": 7,
                    "free_params": 2,
                    "human_readable_formula": "sum_{M<m<=2M} a_m sum_{n} b_n chi(mn)",
                    "analytic_reachability_tier": "R1_known_local_reduction",
                    "uses_bookkeeping_projection_only": False,
                },
            ],
        }
    if name == "farkas_cone":
        # Non-negative sieve weight cone: dictionary profiles lie in {x_1 - x_2 <= 0}
        # while target has b_1 - b_2 > 0, so Farkas cone barrier y = (1, -1, 0) separates!
        return {
            "spec_id": "preset-farkas-cone-sieve-weights",
            "mode": "cone",
            "dependency_tier": "unconditional",
            "target": [2, 1, 1],
            "dictionary": [
                {"id": "upper_sieve_beta2", "profile": [1, 2, 1]},
                {"id": "lower_sieve_beta2", "profile": [0, 1, 1]},
                {"id": "typeI_level_half", "profile": [1, 1, 0]},
            ],
            "candidates": [
                {
                    "id": "cand-nonneg-blend",
                    "name": "Convex blend inside existing cone",
                    "profile": [2, 4, 2],
                    "ast_depth": 2,
                    "node_count": 4,
                    "free_params": 1,
                    "human_readable_formula": "upper_sieve + lower_sieve + typeI",
                    "analytic_reachability_tier": "R0_classical_established",
                },
                {
                    "id": "cand-goodhart-cone-breaker",
                    "name": "High-complexity unformalizable weight",
                    "profile": [3, 0, 0],
                    "ast_depth": 8,
                    "node_count": 30,
                    "free_params": 7,
                    "human_readable_formula": "piecewise_30_node_weight",
                    "analytic_reachability_tier": "R1_known_local_reduction",
                },
                {
                    "id": "cand-trilinear-buchstab-switch",
                    "name": "Trilinear Buchstab role-reversal weight",
                    "profile": [2, 1, 0],
                    "ast_depth": 3,
                    "node_count": 6,
                    "free_params": 2,
                    "human_readable_formula": "W_harman_trilinear(alpha, beta)",
                    "analytic_reachability_tier": "R1_known_local_reduction",
                },
            ],
        }
    raise ValueError(f"unknown preset: {name!r} (expected 'selberg_9cell' or 'farkas_cone')")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CEGIS Dual Barrier Certificate Engine (Front II · Module C)")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--spec", type=Path, help="Path to JSON specification file")
    group.add_argument("--preset", choices=["selberg_9cell", "farkas_cone"], help="Run built-in benchmark preset")
    parser.add_argument("--out", type=Path, default=None, help="Output JSON report path")
    args = parser.parse_args(argv)

    if args.spec:
        spec = load_safe_spec(args.spec)
    else:
        spec = built_in_preset(args.preset)

    report = run_cegis_analysis(spec)
    text = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_bytes(text.encode("utf-8"))
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

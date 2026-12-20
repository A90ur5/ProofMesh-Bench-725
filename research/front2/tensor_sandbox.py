#!/usr/bin/env python3
"""Non-Beurling Integer Arithmetic Tensor Rigidity Sandbox (Front II · Module E, v4.2 Phase 3).

Finite, reproducible, zero-dependency sandbox probing the elementary mechanisms from
`openai/math` 382-1 / 382-2 (`thm:robust-cut-rank` and local scaling `T = diag(1, p^m)`)
on two contrasting arithmetic tensor families:
1. Reflection tensor (`a + b = N`, and scaled slice `a + p^m * b = N`),
2. Additive-multiplicative tensor (`a * b + h`, and scaled slice `a * (p^m * b) + h`).

Measures parity-resolution separation of true von Mangoldt `Lambda` against MULTIPLE
orthogonal parity adversaries:
- `lambda_tilde_minus`: z1-rough even-Omega(n) Selberg parity adversary (mass-matched),
- `twisted_liouville_rough`: z2-rough even-Omega(n) adversary at an orthogonal cutoff.

Per Issue #9 §1.1(4) and §3.2(3), a negative/null finding on reflection parity separation
is honestly reported as a valid completed outcome (`status: "negative_result"`,
`completed: true`), never coerced into a false breakthrough.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any

COMPUTE_TIER_DEFAULTS: dict[str, dict[str, Any]] = {
    "lite": {
        "n_values": [1200, 2400],
        "window": 28,
        "rough_z1": 7,
        "rough_z2": 11,
        "primes": [2, 3, 5],
        "exponents": [1, 2],
        "shift_h": 1,
    },
    "standard": {
        "n_values": [4000, 8000],
        "window": 48,
        "rough_z1": 11,
        "rough_z2": 17,
        "primes": [2, 3, 5],
        "exponents": [1, 2],
        "shift_h": 1,
    },
}

COMPUTE_TIER_MAX_N = {
    "lite": 1_000_000,
    "standard": 10_000_000,
}

# Pre-registered thresholds for honest signal_detected vs negative_result classification.
MIN_SEPARATION_THRESHOLD = 0.15
MIN_SCALE_RETENTION_RATIO = 0.70
RANK_MOD_PRIME = 1_000_003
MAX_SPEC_BYTES = 256 * 1024
MAX_N_VALUES = 8
MAX_PRIMES = 8
MAX_PRIME_VAL = 97
MAX_EXPONENTS = 6
MAX_EXPONENT_VAL = 6
MAX_SHIFT_H = 10_000


def _strict_int(val: Any, name: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"{name} must be an integer (bool forbidden), got {val!r}")
    return val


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


def r6(val: float) -> float:
    """Canonical fixed-precision rounding for cross-platform SHA-256 determinism."""
    if not math.isfinite(val):
        raise ValueError(f"non-finite float encountered: {val!r}")
    return round(val, 6)


def sieve_spf_and_omega(limit: int) -> tuple[list[int], list[int]]:
    """Compute smallest prime factor (spf) and total prime factors with multiplicity (Omega)."""
    spf = list(range(limit + 1))
    omega = [0] * (limit + 1)
    if limit >= 1:
        spf[0] = 0
        spf[1] = 1
    for i in range(2, limit + 1):
        if spf[i] == i:
            omega[i] = 1
            for j in range(i * i, limit + 1, i):
                if spf[j] == j:
                    spf[j] = i
        else:
            p = spf[i]
            omega[i] = omega[i // p] + 1
    return spf, omega


def build_arithmetic_weights(limit: int, rough_z1: int, rough_z2: int) -> dict[str, list[float]]:
    """Build true von Mangoldt Lambda and two orthogonal parity-flipped adversaries."""
    spf, omega = sieve_spf_and_omega(limit)
    lam = [0.0] * (limit + 1)
    adv1_raw = [0.0] * (limit + 1)
    adv2_raw = [0.0] * (limit + 1)

    for n in range(2, limit + 1):
        p = spf[n]
        # True von Mangoldt Lambda(n) = log(p) if n = p^k else 0.
        m = n
        while m % p == 0:
            m //= p
        if m == 1:
            lam[n] = math.log(p)

        # Adversary 1: Selberg parity-flipped rough even-Omega weight (z1-rough, Omega even).
        if p > rough_z1 and (omega[n] % 2 == 0):
            adv1_raw[n] = math.log(n)

        # Adversary 2: Orthogonal roughness cutoff z2, even-Omega weight.
        if p > rough_z2 and (omega[n] % 2 == 0):
            adv2_raw[n] = math.log(n)

    # Mass-normalize adversaries on [2, limit] to match sum Lambda(n) so naive L1 mass
    # differences cannot masquerade as parity separation.
    mass_lam = sum(lam)
    mass_1 = sum(adv1_raw)
    mass_2 = sum(adv2_raw)
    if mass_lam <= 0.0:
        raise ValueError(f"degenerate von Mangoldt mass on [2, {limit}]")
    if mass_1 <= 0.0 or mass_2 <= 0.0:
        raise ValueError(
            f"degenerate adversary has zero mass on [2, {limit}] "
            f"(rough_z1={rough_z1}, mass_1={mass_1}; rough_z2={rough_z2}, mass_2={mass_2})"
        )
    scale_1 = mass_lam / mass_1
    scale_2 = mass_lam / mass_2

    return {
        "lambda_true": lam,
        "lambda_tilde_minus": [v * scale_1 for v in adv1_raw],
        "twisted_liouville_rough": [v * scale_2 for v in adv2_raw],
    }


def _matrix_frobenius_and_spectral(mat: list[list[float]], power_iters: int = 24) -> tuple[float, float]:
    """Compute Frobenius norm squared and deterministic power-iteration top singular value squared."""
    rows = len(mat)
    cols = len(mat[0]) if rows > 0 else 0
    frob_sq = 0.0
    for row in mat:
        for v in row:
            frob_sq += v * v
    if frob_sq <= 1e-18 or rows == 0 or cols == 0:
        return 0.0, 0.0

    # Deterministic initial vector (no RNG).
    v = [1.0 / math.sqrt(cols)] * cols
    sigma_sq = 0.0
    for _ in range(power_iters):
        # u = M v
        u = [sum(mat[r][c] * v[c] for c in range(cols)) for r in range(rows)]
        u_norm = math.sqrt(sum(x * x for x in u))
        if u_norm <= 1e-18:
            return frob_sq, 0.0
        u = [x / u_norm for x in u]
        # w = M^T u
        w = [sum(mat[r][c] * u[r] for r in range(rows)) for c in range(cols)]
        w_norm = math.sqrt(sum(x * x for x in w))
        if w_norm <= 1e-18:
            return frob_sq, 0.0
        sigma_sq = w_norm * w_norm
        v = [x / w_norm for x in w]
    return frob_sq, sigma_sq


def _quantized_mod_rank(mat: list[list[float]], mod: int = RANK_MOD_PRIME) -> int:
    """Exact algebraic rank over F_mod of quantized matrix entries (robust cut-rank witness)."""
    rows = len(mat)
    cols = len(mat[0]) if rows > 0 else 0
    if rows == 0 or cols == 0:
        return 0
    grid = [[int(round(val * 1000.0)) % mod for val in row] for row in mat]
    rank = 0
    for c in range(cols):
        piv = None
        for r in range(rank, rows):
            if grid[r][c] != 0:
                piv = r
                break
        if piv is None:
            continue
        grid[rank], grid[piv] = grid[piv], grid[rank]
        inv = pow(grid[rank][c], mod - 2, mod)
        row_r = grid[rank]
        for j in range(c, cols):
            row_r[j] = (row_r[j] * inv) % mod
        for r in range(rank + 1, rows):
            factor = grid[r][c]
            if factor != 0:
                row_i = grid[r]
                for j in range(c, cols):
                    row_i[j] = (row_i[j] - factor * row_r[j]) % mod
        rank += 1
        if rank == rows:
            break
    return rank


def tensor_rigidity_metrics(mat: list[list[float]]) -> dict[str, Any]:
    """Compute 382-1 robust cut-rank / stable-rank & mass statistics for a finite matrix slice."""
    rows = len(mat)
    cols = len(mat[0]) if rows > 0 else 0
    frob_sq, top_sv_sq = _matrix_frobenius_and_spectral(mat)
    stable_rank = (frob_sq / top_sv_sq) if top_sv_sq > 1e-18 else 0.0
    max_dim = max(1, min(rows, cols))
    normalized_stable_rank = stable_rank / max_dim
    alg_rank = _quantized_mod_rank(mat)
    total_mass = sum(sum(r) for r in mat)
    mean_entry = total_mass / max(1, rows * cols)
    return {
        "dim": [rows, cols],
        "total_mass": r6(total_mass),
        "mean_entry": r6(mean_entry),
        "frobenius_norm": r6(math.sqrt(frob_sq)),
        "top_singular_value": r6(math.sqrt(top_sv_sq)),
        "stable_rank": r6(stable_rank),
        "normalized_stable_rank": r6(normalized_stable_rank),
        "algebraic_rank_mod_q": alg_rank,
        "normalized_algebraic_rank": r6(alg_rank / max_dim),
    }


def build_reflection_slice(
    weights: list[float],
    n_target: int,
    window: int,
    scale_y: int = 1,
) -> list[list[float]]:
    """Reflection tensor slice under T = diag(1, scale_y):
    M[i, j] = w(a_i) * w(N - a_i - scale_y * b_j) for 1 <= i, j <= window,
    measuring parity correlation along reflected triples / shifted reflection a + p^m b = N.
    """
    mat: list[list[float]] = []
    # Anchor grid on odd/coprime offset near N/3 so reflection lies strictly inside (1, N).
    base_a = max(2, n_target // 4)
    limit = len(weights) - 1
    for i in range(window):
        a = base_a + i
        row: list[float] = []
        wa = weights[a] if 0 <= a <= limit else 0.0
        for j in range(window):
            b = n_target - a - scale_y * (j + 1)
            wb = weights[b] if 0 <= b <= limit else 0.0
            row.append(wa * wb)
        mat.append(row)
    return mat


def build_add_mul_slice(
    weights: list[float],
    window: int,
    shift_h: int = 1,
    scale_y: int = 1,
) -> list[list[float]]:
    """Additive-multiplicative tensor slice under T = diag(1, scale_y):
    M[i, j] = w((i + 1) * (scale_y * (j + 1)) + h).
    """
    limit = len(weights) - 1
    mat: list[list[float]] = []
    for i in range(window):
        a = i + 2
        row: list[float] = []
        for j in range(window):
            val = a * (scale_y * (j + 2)) + shift_h
            row.append(weights[val] if 0 <= val <= limit else 0.0)
        mat.append(row)
    return mat


def relative_gap(a: float, b: float) -> float:
    denom = max(abs(a), abs(b), 1e-9)
    return abs(a - b) / denom


def run_scale_experiment(
    n_target: int,
    window: int,
    rough_z1: int,
    rough_z2: int,
    primes: list[int],
    exponents: list[int],
    shift_h: int,
    max_sieve_limit: int = COMPUTE_TIER_MAX_N["standard"],
) -> dict[str, Any]:
    """Run 382-1 cut-rank + 382-2 T=diag(1, p^m) local gap comparison at a fixed scale N."""
    max_scale = max((p**m for p in primes for m in exponents), default=1)
    max_add_mul_idx = (window + 2) * (max_scale * (window + 2)) + abs(shift_h) + 5
    sieve_limit = max(n_target + 10, max_add_mul_idx)
    if sieve_limit > max_sieve_limit:
        raise ValueError(
            f"derived sieve_limit={sieve_limit} (max_add_mul_idx={max_add_mul_idx}) "
            f"exceeds compute_tier cap ({max_sieve_limit})"
        )
    weight_map = build_arithmetic_weights(sieve_limit, rough_z1=rough_z1, rough_z2=rough_z2)

    # 1. Unscaled (T = I) robust cut-rank metrics for reflection vs add-mul across all weight models.
    unscaled_reflection: dict[str, dict[str, Any]] = {}
    unscaled_add_mul: dict[str, dict[str, Any]] = {}
    for wname, wvec in weight_map.items():
        unscaled_reflection[wname] = tensor_rigidity_metrics(
            build_reflection_slice(wvec, n_target=n_target, window=window, scale_y=1)
        )
        unscaled_add_mul[wname] = tensor_rigidity_metrics(
            build_add_mul_slice(wvec, window=window, shift_h=shift_h, scale_y=1)
        )

    # 2. Local scaling gap under T = diag(1, p^m) for each (p, m).
    local_gaps: list[dict[str, Any]] = []
    for p in primes:
        for m in exponents:
            scale = p**m
            refl_by_w: dict[str, float] = {}
            addm_by_w: dict[str, float] = {}
            for wname, wvec in weight_map.items():
                r_scaled = tensor_rigidity_metrics(
                    build_reflection_slice(wvec, n_target=n_target, window=window, scale_y=scale)
                )
                a_scaled = tensor_rigidity_metrics(
                    build_add_mul_slice(wvec, window=window, shift_h=shift_h, scale_y=scale)
                )
                # Local scaling gap = relative change in normalized stable rank under T = diag(1, p^m).
                refl_by_w[wname] = r6(
                    relative_gap(
                        r_scaled["normalized_stable_rank"],
                        unscaled_reflection[wname]["normalized_stable_rank"],
                    )
                )
                addm_by_w[wname] = r6(
                    relative_gap(
                        a_scaled["normalized_stable_rank"],
                        unscaled_add_mul[wname]["normalized_stable_rank"],
                    )
                )

            local_gaps.append(
                {
                    "operator": f"diag(1,{p}^{m})",
                    "p": p,
                    "m": m,
                    "scale_factor": scale,
                    "reflection_local_gap": refl_by_w,
                    "add_mul_local_gap": addm_by_w,
                }
            )

    # 3. Parity-resolution separation against EACH orthogonal adversary.
    adversaries = ("lambda_tilde_minus", "twisted_liouville_rough")
    parity_sep_reflection: dict[str, float] = {}
    parity_sep_add_mul: dict[str, float] = {}
    for adv in adversaries:
        # Combine unscaled stable-rank separation and mean T=diag(1,p^m) gap separation.
        r_sr_sep = relative_gap(
            unscaled_reflection["lambda_true"]["normalized_stable_rank"],
            unscaled_reflection[adv]["normalized_stable_rank"],
        )
        r_loc_sep = sum(
            abs(g["reflection_local_gap"]["lambda_true"] - g["reflection_local_gap"][adv])
            for g in local_gaps
        ) / max(1, len(local_gaps))
        parity_sep_reflection[adv] = r6(0.5 * (r_sr_sep + r_loc_sep))

        a_sr_sep = relative_gap(
            unscaled_add_mul["lambda_true"]["normalized_stable_rank"],
            unscaled_add_mul[adv]["normalized_stable_rank"],
        )
        a_loc_sep = sum(
            abs(g["add_mul_local_gap"]["lambda_true"] - g["add_mul_local_gap"][adv])
            for g in local_gaps
        ) / max(1, len(local_gaps))
        parity_sep_add_mul[adv] = r6(0.5 * (a_sr_sep + a_loc_sep))

    return {
        "n": n_target,
        "window": window,
        "sieve_limit": sieve_limit,
        "unscaled_reflection": unscaled_reflection,
        "unscaled_add_mul": unscaled_add_mul,
        "local_scaling_gaps": local_gaps,
        "parity_separation_reflection": parity_sep_reflection,
        "parity_separation_add_mul": parity_sep_add_mul,
        "min_reflection_separation": r6(min(parity_sep_reflection.values())),
        "min_add_mul_separation": r6(min(parity_sep_add_mul.values())),
    }


def run_tensor_sandbox(spec: dict[str, Any]) -> dict[str, Any]:
    """Run full multi-scale tensor rigidity sandbox and emit deterministic SHA-256 receipt."""
    if not isinstance(spec, dict):
        raise ValueError("spec must be a JSON object")
    tier = spec.get("compute_tier", "lite")
    if not isinstance(tier, str) or tier not in COMPUTE_TIER_DEFAULTS:
        raise ValueError(f"compute_tier must be 'lite' or 'standard', got {tier!r}")
    defaults = COMPUTE_TIER_DEFAULTS[tier]

    raw_n_values = spec.get("n_values", defaults["n_values"])
    if not isinstance(raw_n_values, list) or not (1 <= len(raw_n_values) <= MAX_N_VALUES):
        raise ValueError(f"n_values must be a list of 1..{MAX_N_VALUES} integers")
    n_values = [_strict_int(v, "n_values[]") for v in raw_n_values]
    if any(v < 100 for v in n_values):
        raise ValueError("n_values must be non-empty list of ints >= 100")
    cap = COMPUTE_TIER_MAX_N[tier]
    if any(v > cap for v in n_values):
        raise ValueError(f"n_values exceeds compute_tier={tier!r} cap ({cap})")
    n_values = sorted(n_values)

    window = _strict_int(spec.get("window", defaults["window"]), "window")
    if not (4 <= window <= 128):
        raise ValueError("window must be in [4, 128]")
    rough_z1 = _strict_int(spec.get("rough_z1", defaults["rough_z1"]), "rough_z1")
    rough_z2 = _strict_int(spec.get("rough_z2", defaults["rough_z2"]), "rough_z2")
    if rough_z1 < 3 or rough_z2 <= rough_z1:
        raise ValueError("require 3 <= rough_z1 < rough_z2 for orthogonal adversaries")

    raw_primes = spec.get("primes", defaults["primes"])
    if not isinstance(raw_primes, list) or not (1 <= len(raw_primes) <= MAX_PRIMES):
        raise ValueError(f"primes must be a list of 1..{MAX_PRIMES} integers")
    primes = [_strict_int(p, "primes[]") for p in raw_primes]
    if any(not (2 <= p <= MAX_PRIME_VAL) for p in primes):
        raise ValueError(f"each prime must be in [2, {MAX_PRIME_VAL}]")

    raw_exponents = spec.get("exponents", defaults["exponents"])
    if not isinstance(raw_exponents, list) or not (1 <= len(raw_exponents) <= MAX_EXPONENTS):
        raise ValueError(f"exponents must be a list of 1..{MAX_EXPONENTS} integers")
    exponents = [_strict_int(m, "exponents[]") for m in raw_exponents]
    if any(not (1 <= m <= MAX_EXPONENT_VAL) for m in exponents):
        raise ValueError(f"each exponent must be in [1, {MAX_EXPONENT_VAL}]")

    shift_h = _strict_int(spec.get("shift_h", defaults["shift_h"]), "shift_h")
    if abs(shift_h) > MAX_SHIFT_H:
        raise ValueError(f"abs(shift_h) must be <= {MAX_SHIFT_H}")

    raw_thresh = spec.get("min_separation_threshold", MIN_SEPARATION_THRESHOLD)
    if isinstance(raw_thresh, bool) or not isinstance(raw_thresh, (int, float)):
        raise ValueError("min_separation_threshold must be a finite number")
    min_sep_thresh = float(raw_thresh)
    if not math.isfinite(min_sep_thresh) or min_sep_thresh < 0.0:
        raise ValueError("min_separation_threshold must be a finite non-negative number")

    # Pre-check derived sieve_limit against compute_tier cap before running any scale.
    max_scale = max(p**m for p in primes for m in exponents)
    max_add_mul_idx = (window + 2) * (max_scale * (window + 2)) + abs(shift_h) + 5
    if max(max(n_values) + 10, max_add_mul_idx) > cap:
        raise ValueError(
            f"derived sieve_limit={max(max(n_values) + 10, max_add_mul_idx)} "
            f"exceeds compute_tier={tier!r} cap ({cap})"
        )

    canonical_config = {
        "spec_id": str(spec.get("spec_id", f"tensor-sandbox-{tier}")),
        "compute_tier": tier,
        "n_values": n_values,
        "window": window,
        "rough_z1": rough_z1,
        "rough_z2": rough_z2,
        "primes": primes,
        "exponents": exponents,
        "shift_h": shift_h,
        "min_separation_threshold": r6(min_sep_thresh),
    }

    scales = [
        run_scale_experiment(
            n_target=n_val,
            window=window,
            rough_z1=rough_z1,
            rough_z2=rough_z2,
            primes=primes,
            exponents=exponents,
            shift_h=shift_h,
            max_sieve_limit=cap,
        )
        for n_val in n_values
    ]

    # Evaluate honest signal vs negative_result across all scales and orthogonal adversaries.
    worst_refl_sep = min(s["min_reflection_separation"] for s in scales)
    largest_scale_refl_sep = scales[-1]["min_reflection_separation"]
    smallest_scale_refl_sep = scales[0]["min_reflection_separation"]
    scale_retention = (
        largest_scale_refl_sep / smallest_scale_refl_sep
        if smallest_scale_refl_sep > 1e-9
        else 1.0
    )

    passes_threshold = worst_refl_sep >= min_sep_thresh
    passes_scale_extrap = (len(scales) == 1) or (scale_retention >= MIN_SCALE_RETENTION_RATIO)
    signal_detected = bool(passes_threshold and passes_scale_extrap)
    status = "signal_detected" if signal_detected else "negative_result"

    config_sha = sha256_hex(canonical_json_bytes(canonical_config))
    result: dict[str, Any] = {
        "schema_version": 1,
        "engine": "front2_tensor_sandbox",
        "spec_id": canonical_config["spec_id"],
        "compute_tier": tier,
        "dependency_tier": "unconditional",
        "evidence_level": "numerical",
        "completed": True,
        "status": status,
        "config_sha256": config_sha,
        "mechanisms_probed": [
            "382-1:thm:robust-cut-rank (stable rank & F_q algebraic cut-rank)",
            "382-2:T=diag(1,p^m) local scaling gap on reflection vs add-mul slices",
        ],
        "orthogonal_adversaries": ["lambda_tilde_minus", "twisted_liouville_rough"],
        "decision_summary": {
            "worst_reflection_separation": r6(worst_refl_sep),
            "largest_scale_reflection_separation": r6(largest_scale_refl_sep),
            "scale_retention_ratio": r6(scale_retention),
            "min_separation_threshold": r6(min_sep_thresh),
            "passes_threshold": passes_threshold,
            "passes_scale_extrapolation": passes_scale_extrap,
            "interpretation": (
                "Finite-window reflection separation persisted across orthogonal adversaries and scale growth "
                "(requires Gate-3 analytic audit before any mathematical claim)."
                if signal_detected
                else "Honest negative/null result: 382-1/382-2 finite reflection slices do not clear "
                "pre-registered parity separation across orthogonal adversaries and scale extrapolation. "
                "Valid completed outcome per v4.2 §1.1(4) & §3.2(3)."
            ),
        },
        "scales": scales,
    }
    result["result_sha256"] = sha256_hex(canonical_json_bytes(result))
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Non-Beurling Integer Arithmetic Tensor Rigidity Sandbox (Front II · Module E)"
    )
    parser.add_argument("--spec", type=Path, default=None, help="Optional JSON specification file")
    parser.add_argument("--tier", choices=["lite", "standard"], default="lite", help="Compute tier")
    parser.add_argument("--out", type=Path, default=None, help="Output JSON report path")
    args = parser.parse_args(argv)

    if args.spec:
        spec = load_safe_spec(args.spec)
    else:
        spec = {"compute_tier": args.tier}

    report = run_tensor_sandbox(spec)
    text = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_bytes(text.encode("utf-8"))
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

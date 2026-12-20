#!/usr/bin/env python3
"""Pre-assembled multi-dimensional Harman-Buchstab evolutionary weight optimizer.

Zero external dependencies (Python 3.11+ stdlib). Deterministic seeded search
under locked normalization `buchstab_e_minus_gamma_v1` over:
- 1D single-step Buchstab window [alpha, beta];
- 2D Harman bilinear region (Type-I alpha + Type-II band [beta1, beta2]);
- 3D Lichtman-style trilinear simplex region (u1 + u2 + u3 = 1, ui in [g1, g2]).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
from pathlib import Path
from typing import Any

E_MINUS_GAMMA = 0.561459483566885


def canonical_bytes(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class BuchstabTable:
    """Deterministic ω(u) table matching pm-math-core::harman."""

    def __init__(self, u_max: int = 12, steps_per_unit: int = 256) -> None:
        self.u_max = u_max
        self.steps = steps_per_unit
        n = (u_max - 1) * steps_per_unit + 1
        h = 1.0 / steps_per_unit
        vals = [0.0] * n
        for i in range(n):
            u = 1.0 + i * h
            if u <= 2.0 + 1e-15:
                vals[i] = 1.0 / u
            elif u <= 3.0 + 1e-15:
                vals[i] = (1.0 + math.log(u - 1.0)) / u
            else:
                break
        start = 2 * steps_per_unit
        big_f = 3.0 * vals[start]
        for i in range(start, n - 1):
            big_f += 0.5 * h * (vals[i - steps_per_unit] + vals[i + 1 - steps_per_unit])
            u_next = 1.0 + (i + 1) * h
            vals[i + 1] = big_f / u_next
        self.values = vals

    def eval(self, u: float) -> float:
        if u < 1.0:
            return 0.0
        if u <= 2.0:
            return 1.0 / u
        if u <= 3.0:
            return (1.0 + math.log(u - 1.0)) / u
        if u >= self.u_max:
            return E_MINUS_GAMMA
        pos = (u - 1.0) * self.steps
        idx = int(pos)
        frac = pos - idx
        if idx + 1 >= len(self.values):
            return self.values[-1]
        return self.values[idx] * (1.0 - frac) + self.values[idx + 1] * frac

    def integrate_1d(self, a: float, b: float, sub: int = 128) -> float:
        if b <= a:
            return 0.0
        m = sub if sub % 2 == 0 else sub + 1
        h = (b - a) / m
        acc = self.eval(a) / a + self.eval(b) / b
        for i in range(1, m):
            x = a + i * h
            acc += (2.0 if i % 2 == 0 else 4.0) * (self.eval(x) / x)
        return acc * h / 3.0


def eval_1d_window(tbl: BuchstabTable, alpha: float, beta: float) -> float:
    u_lo, u_hi = 1.0 / beta, 1.0 / alpha
    main = tbl.integrate_1d(u_lo, u_hi, 128)
    loss = min(main * 0.5, 0.5 * (u_hi - u_lo) * tbl.eval(0.5 * (u_lo + u_hi)) / (u_lo * u_hi))
    return (main - loss) / E_MINUS_GAMMA


def eval_2d_harman(tbl: BuchstabTable, alpha: float, beta1: float, beta2: float, grid: int = 24) -> float:
    """2D composite midpoint/trapezoid integral over Type-II band [beta1, beta2]."""
    if not (0.05 <= alpha <= 0.35 and alpha < beta1 < beta2 <= 0.55):
        return -1e9
    du1 = (beta2 - beta1) / grid
    du2 = (0.5 - alpha) / grid
    acc = 0.0
    discard = 0.0
    for i in range(grid):
        b = beta1 + (i + 0.5) * du1
        for j in range(grid):
            a = alpha + (j + 0.5) * du2
            if a + b >= 1.0:
                continue
            rem = 1.0 - a - b
            arg = rem / a
            val = tbl.eval(arg) / (a * b)
            if 0.33 <= b <= 0.5 and a <= 0.28:
                acc += val * du1 * du2
            else:
                discard += 0.35 * val * du1 * du2
    return (acc - discard) / E_MINUS_GAMMA


def eval_3d_trilinear(tbl: BuchstabTable, g1: float, g2: float, grid: int = 18) -> float:
    """3D simplex slice {(u1, u2, u3): u1+u2+u3=1, ui in [g1, g2]}."""
    if not (0.05 <= g1 < g2 <= 0.55 and 3 * g1 < 1.0 < 3 * g2):
        return -1e9
    step = (g2 - g1) / grid
    good = 0.0
    loss = 0.0
    for i in range(grid):
        u1 = g1 + (i + 0.5) * step
        for j in range(grid):
            u2 = g1 + (j + 0.5) * step
            u3 = 1.0 - u1 - u2
            if u3 < g1 or u3 > g2:
                continue
            u_min = min(u1, u2, u3)
            arg = max(1.0, (1.0 - u_min) / u_min)
            w = tbl.eval(arg) / (u1 * u2 * u3)
            # Favorable trilinear range around symmetric 1/3 split (Lichtman-style).
            if max(u1, u2, u3) - u_min <= 0.22:
                good += w * step * step
            else:
                loss += 0.25 * w * step * step
    return (good - loss) / E_MINUS_GAMMA * 0.01


def run_evolution(seed: int = 42, generations: int = 20, mu: int = 8, lam: int = 12) -> dict[str, Any]:
    rng = random.Random(seed)
    tbl = BuchstabTable(12, 256)

    baseline_1d = eval_1d_window(tbl, 0.25, 0.40)
    baseline_2d = eval_2d_harman(tbl, 0.20, 0.30, 0.48)
    baseline_3d = eval_3d_trilinear(tbl, 0.18, 0.48)

    def score(p: dict[str, float]) -> float:
        s1 = eval_1d_window(tbl, p["alpha"], p["beta"])
        s2 = eval_2d_harman(tbl, p["alpha"], p["beta1"], p["beta2"])
        s3 = eval_3d_trilinear(tbl, p["g1"], p["g2"])
        return s1 + 0.15 * s2 + 0.5 * s3

    def clamp_params(p: dict[str, float]) -> dict[str, float]:
        a = min(0.32, max(0.10, p["alpha"]))
        b = min(0.65, max(a + 0.06, p["beta"]))
        b1 = min(0.42, max(a + 0.03, p["beta1"]))
        b2 = min(0.54, max(b1 + 0.04, p["beta2"]))
        g1 = min(0.30, max(0.10, p["g1"]))
        g2 = min(0.54, max(max(g1 + 0.08, (1.0 - g1) * 0.52), p["g2"]))
        return {"alpha": round(a, 5), "beta": round(b, 5), "beta1": round(b1, 5), "beta2": round(b2, 5), "g1": round(g1, 5), "g2": round(g2, 5)}

    seed_ind = clamp_params({"alpha": 0.25, "beta": 0.40, "beta1": 0.30, "beta2": 0.48, "g1": 0.18, "g2": 0.48})
    baseline_total = score(seed_ind)
    pop = [(baseline_total, seed_ind)]
    for _ in range(mu - 1):
        cand = clamp_params({k: v + rng.gauss(0.0, 0.03) for k, v in seed_ind.items()})
        pop.append((score(cand), cand))

    history = []
    for gen in range(1, generations + 1):
        pop.sort(key=lambda x: x[0], reverse=True)
        parents = pop[:mu]
        offspring = []
        scale = 0.03 * (0.92 ** gen)
        for _ in range(lam):
            _, base = rng.choice(parents)
            child = clamp_params({k: v + rng.gauss(0.0, scale) for k, v in base.items()})
            offspring.append((score(child), child))
        pop = (parents + offspring)
        pop.sort(key=lambda x: x[0], reverse=True)
        pop = pop[:mu]
        if gen in (1, generations // 2, generations):
            history.append({"generation": gen, "best_total_score": round(pop[0][0], 8)})

    best_score, best_params = pop[0]
    config = {"seed": seed, "generations": generations, "mu": mu, "lam": lam, "normalization": "buchstab_e_minus_gamma_v1"}
    cert = {
        "schema_version": 1,
        "module": "harman_evo_preassembled",
        "normalization": "buchstab_e_minus_gamma_v1",
        "config": config,
        "config_sha256": sha256_hex(canonical_bytes(config)),
        "omega_at_10": tbl.eval(10.0),
        "omega_10_abs_err": abs(tbl.eval(10.0) - E_MINUS_GAMMA),
        "baseline": {
            "params": seed_ind,
            "score_1d": round(baseline_1d, 8),
            "score_2d": round(baseline_2d, 8),
            "score_3d": round(baseline_3d, 8),
            "total_score": round(baseline_total, 8),
        },
        "best": {
            "params": best_params,
            "score_1d": round(eval_1d_window(tbl, best_params["alpha"], best_params["beta"]), 8),
            "score_2d": round(eval_2d_harman(tbl, best_params["alpha"], best_params["beta1"], best_params["beta2"]), 8),
            "score_3d": round(eval_3d_trilinear(tbl, best_params["g1"], best_params["g2"]), 8),
            "total_score": round(best_score, 8),
        },
        "delta_vs_baseline": round(best_score - baseline_total, 8),
        "history": history,
        "evidence_level": "numerical",
        "note": "Surrogate region-integral optimization only; analytic theorem proof still requires Lean 4 formalization.",
    }
    cert["certificate_sha256"] = sha256_hex(canonical_bytes(cert))
    return cert


def main() -> int:
    parser = argparse.ArgumentParser(description="Harman-Buchstab multi-D evolutionary weight optimizer")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--generations", type=int, default=20)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    cert = run_evolution(seed=args.seed, generations=args.generations)
    text = json.dumps(cert, indent=2, ensure_ascii=False) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_bytes(text.encode("utf-8"))
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

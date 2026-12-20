#!/usr/bin/env python3
"""Pre-assembled multi-scale campaign driver for `pm-math-core` (up to N=10^6).

Runs four deterministic curves and computes honest log-log scaling slopes:
1. parity-spectrum  (Λ vs Λ̃₋ vs Λ̃₊ vs χ₅λ vs small-factor blind)
2. minor-arc-energy (Parseval conservation + minor-arc L² share + joint G₂)
3. tensor-sandbox   (Hankel & bilinear stable rank / cut-norm gap vs N)
4. dual-rep-eval    (Fourier CS loss ratio vs Vaughan Type I/II loss ratio)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any


def find_math_core(explicit: str | None) -> str:
    for cand in (explicit, os.environ.get("PM_MATH_CORE_BIN"), shutil.which("pm-math-core")):
        if cand and Path(cand).is_file():
            return str(Path(cand).resolve())
    raise FileNotFoundError("pm-math-core binary not found; pass --math-core-bin or set PM_MATH_CORE_BIN")


def loglog_slope(xs: list[float], ys: list[float]) -> float | None:
    pts = [(math.log(x), math.log(y)) for x, y in zip(xs, ys) if x > 0 and y > 0]
    if len(pts) < 2:
        return None
    mx = sum(p[0] for p in pts) / len(pts)
    my = sum(p[1] for p in pts) / len(pts)
    num = sum((p[0] - mx) * (p[1] - my) for p in pts)
    den = sum((p[0] - mx) ** 2 for p in pts)
    return round(num / den, 6) if den > 0 else None


def run_cmd(mc_bin: str, args: list[str]) -> dict[str, Any]:
    proc = subprocess.run([mc_bin, *args], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(proc.stdout)


def run_campaign(mc_bin: str, quick: bool = False) -> tuple[dict[str, Any], str]:
    t0 = time.monotonic()
    if quick:
        parity_ns = [1024, 4096]
        minor_ns = [1024, 4096]
        tensor_ns = [1024, 4096]
        dual_ns = [1000, 2000]
        dim = 16
    else:
        parity_ns = [4096, 16384, 65536, 262144, 1000000]
        minor_ns = [4096, 16384, 65536, 262144]
        tensor_ns = [4096, 16384, 65536, 262144]
        dual_ns = [2000, 8000, 32000]
        dim = 32

    parity_rows = []
    for n in parity_ns:
        z = max(7, int(n ** 0.15))
        s = run_cmd(mc_bin, ["parity-spectrum", "--n", str(n), "--rough-z", str(z)])["summary"]
        by_lbl = {r["label"]: r for r in s["rows"]}
        lam = by_lbl["von_mangoldt"]
        re = by_lbl[f"rough_even_lambda_z{z}"]
        ro = by_lbl[f"rough_odd_lambda_z{z}"]
        q5 = by_lbl[f"twisted_rough_z{z}_q5"]
        sf = by_lbl["small_factor_blind_c7"]
        parity_rows.append({
            "n": n,
            "rough_z": z,
            "lambda_mean": lam["mean_normalized_corr"],
            "rough_even_mean": re["mean_normalized_corr"],
            "rough_odd_mean": ro["mean_normalized_corr"],
            "q5_mean": q5["mean_normalized_corr"],
            "small_factor_mean": sf["mean_normalized_corr"],
            "abs_gap_lambda_vs_rough_even": abs(lam["mean_normalized_corr"] - re["mean_normalized_corr"]),
            "lambda_std": lam["std_normalized_corr"],
        })

    minor_rows = []
    for n in minor_ns:
        z = max(7, int(n ** 0.15))
        q_max = max(8, int((math.log(n) ** 2) / 2))
        shift_len = max(4, int(math.log2(n) / 2))
        reps = run_cmd(
            mc_bin,
            ["minor-arc-energy", "--n", str(n), "--q-max", str(q_max), "--shift-len", str(shift_len), "--rough-z", str(z)],
        )["reports"]
        r_lam = reps[0]
        r_re = reps[1]
        minor_rows.append({
            "n": n,
            "q_max": q_max,
            "shift_len": shift_len,
            "lambda_minor_share": r_lam["minor_arc_share"],
            "rough_even_minor_share": r_re["minor_arc_share"],
            "lambda_joint_g2": r_lam["minor_arc_joint_g2_energy"],
            "parseval_err": r_lam["parseval_abs_error"],
        })

    tensor_rows = []
    for n in tensor_ns:
        z = max(7, int(n ** 0.15))
        s = run_cmd(mc_bin, ["tensor-sandbox", "--n", str(n), "--dim", str(dim), "--rough-z", str(z)])["summary"]
        tensor_rows.append({
            "n": n,
            "dim": dim,
            "rough_z": z,
            "hankel_srank_gap": s["hankel_srank_gap_lambda_vs_rough_even"],
            "bilinear_srank_gap": s["bilinear_srank_gap_lambda_vs_rough_even"],
            "max_frob_err": max(m["frobenius_conservation_err"] for m in s["metrics"]),
        })

    dual_rows = []
    for n in dual_ns:
        u = max(8, int(n ** 0.33))
        v = max(10, int(n ** 0.35))
        q_max = max(8, int((math.log(n) ** 2) / 2))
        s = run_cmd(mc_bin, ["dual-rep-eval", "--n", str(n), "--u", str(u), "--v", str(v), "--q-max", str(q_max), "--rough-z", "10"])["summary"]
        by_name = {r["name"]: r for r in s["representations"]}
        dual_rows.append({
            "n": n,
            "u": u,
            "v": v,
            "q_max": q_max,
            "equivalence_verified": s["equivalence_verified"],
            "fourier_cs_loss_ratio": by_name["fourier_major_minor_cs"]["bound_loss_ratio"],
            "vaughan_loss_ratio": by_name["vaughan_type1_type2_split"]["bound_loss_ratio"],
            "fourier_err": s["fourier_recon_err"],
            "vaughan_err": s["vaughan_recon_err"],
        })

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    slopes = {
        "parity_gap_vs_n": loglog_slope([r["n"] for r in parity_rows], [r["abs_gap_lambda_vs_rough_even"] for r in parity_rows]),
        "parity_std_vs_n": loglog_slope([r["n"] for r in parity_rows], [r["lambda_std"] for r in parity_rows]),
        "minor_joint_g2_vs_n": loglog_slope([r["n"] for r in minor_rows], [r["lambda_joint_g2"] for r in minor_rows]),
        "hankel_srank_gap_vs_n": loglog_slope([r["n"] for r in tensor_rows], [r["hankel_srank_gap"] for r in tensor_rows]),
        "bilinear_srank_gap_vs_n": loglog_slope([r["n"] for r in tensor_rows], [r["bilinear_srank_gap"] for r in tensor_rows]),
        "fourier_cs_loss_vs_n": loglog_slope([r["n"] for r in dual_rows], [r["fourier_cs_loss_ratio"] for r in dual_rows]),
    }

    payload = {
        "schema_version": 1,
        "campaign": "phase4-preassembled-multiscale",
        "mode": "quick" if quick else "full_1e6",
        "evidence_level": "numerical",
        "elapsed_ms": elapsed_ms,
        "parity_spectrum": parity_rows,
        "minor_arc_energy": minor_rows,
        "tensor_sandbox": tensor_rows,
        "dual_rep_eval": dual_rows,
        "loglog_slopes": slopes,
    }
    digest_core = {k: v for k, v in payload.items() if k != "elapsed_ms"}
    payload["result_sha256"] = hashlib.sha256(
        json.dumps(digest_core, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()

    md_lines = [
        "# 多尺度（至 `N = 10^6`）对抗、次弧、张量刚性与双表示实测报告",
        "",
        f"> 模式：`{payload['mode']}` · 确定性结果摘要：`{payload['result_sha256']}` · 耗时：`{elapsed_ms} ms`",
        "> 声明：本报告仅为有限尺度数值证据（`evidence_level: numerical`），不构成奇偶性障碍的解析突破。",
        "",
        "## 1. 门 1 奇偶对抗谱（`parity-spectrum`）",
        "| N | z | `Λ` 均值 | `Λ̃₋` 均值 | `Λ̃₊` 均值 | `|Λ - Λ̃₋|` | `χ₅λ` 均值 |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in parity_rows:
        md_lines.append(
            f"| {r['n']} | {r['rough_z']} | {r['lambda_mean']:.6f} | {r['rough_even_mean']:.6f} | {r['rough_odd_mean']:.6f} | {r['abs_gap_lambda_vs_rough_even']:.6f} | {r['q5_mean']:.6f} |"
        )
    md_lines += [
        "",
        f"- Log-log 斜率：`|Λ - Λ̃₋| ~ N^{slopes['parity_gap_vs_n']}`，`std ~ N^{slopes['parity_std_vs_n']}`",
        "",
        "## 2. 主/次弧能量与短移位 `G₂`（`minor-arc-energy`）",
        "| N | Q | L | `Λ` 次弧占比 | `Λ̃₋` 次弧占比 | `Λ` 联合 `G₂` 能量 | Parseval 误差 |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in minor_rows:
        md_lines.append(
            f"| {r['n']} | {r['q_max']} | {r['shift_len']} | {r['lambda_minor_share']:.4f} | {r['rough_even_minor_share']:.4f} | {r['lambda_joint_g2']:.2f} | {r['parseval_err']:.2e} |"
        )
    md_lines += [
        "",
        "## 3. 反射 Hankel / 双线性矩阵刚性（`tensor-sandbox`, `d=" + str(dim) + "`）",
        "| N | z | Hankel 稳定秩差 | Bilinear 稳定秩差 | 最大 Frobenius 误差 |",
        "| ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in tensor_rows:
        md_lines.append(
            f"| {r['n']} | {r['rough_z']} | {r['hankel_srank_gap']:.4f} | {r['bilinear_srank_gap']:.4f} | {r['max_frob_err']:.2e} |"
        )
    md_lines += [
        "",
        f"- Log-log 斜率：`hankel_gap ~ N^{slopes['hankel_srank_gap_vs_n']}`，`bilinear_gap ~ N^{slopes['bilinear_srank_gap_vs_n']}`",
        "",
        "## 4. 四表示等价与损耗比瓶颈（`dual-rep-eval`）",
        "| N | Fourier CS 损耗比 | Vaughan 损耗比 | Fourier 残差 | Vaughan 残差 | 等价通过 |",
        "| ---: | ---: | ---: | ---: | ---: | :---: |",
    ]
    for r in dual_rows:
        md_lines.append(
            f"| {r['n']} | {r['fourier_cs_loss_ratio']:.4f} | {r['vaughan_loss_ratio']:.4f} | {r['fourier_err']:.2e} | {r['vaughan_err']:.2e} | {r['equivalence_verified']} |"
        )
    return payload, "\n".join(md_lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Run multi-scale pm-math-core campaign")
    parser.add_argument("--math-core-bin", default=None)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--out-dir", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args()

    mc = find_math_core(args.math_core_bin)
    payload, md = run_campaign(mc, quick=args.quick)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    res_name = "quick_results.json" if args.quick else "scale_campaign_results.json"
    (args.out_dir / res_name).write_bytes((json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    if not args.quick:
        (args.out_dir / "scale_campaign_report.md").write_bytes(md.encode("utf-8"))
    print(json.dumps({"result_sha256": payload["result_sha256"], "elapsed_ms": payload["elapsed_ms"], "loglog_slopes": payload["loglog_slopes"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

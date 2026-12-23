"""从 #34 的检出目录导出 E1 真实候选，作为本模块前后对照的固定输入。

只调用 #34 的公开函数，参数与 `run_e1_real_atlas` 的默认值一致，并核对总数与逐例计数。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from .contract import digest, utf8_console

CANDIDATES_SCHEMA = "pm725.relation-evidence.candidates/v1"
SEED, MAX_CASES, MAX_DEPTH, MAX_BRIDGES = 20261221, 24, 8, 5


def _reference_counts(reference: dict[str, Any]) -> tuple[int, list[tuple[str, str, int]]]:
    """`run_e1_real_atlas` 自报的候选总数与逐例被 V4 拦截数；兼容 #34 复审前后的两种字段。"""
    total = reference.get("bridge_candidates_total")
    if total is None:
        total = reference["diagnostics"]["bridge_candidates_total"]
    cases = []
    for c in reference["cases"]:
        if "v4_trivial_routes_rejected" in c:
            blocked = c["v4_trivial_routes_rejected"]
        else:
            blocked = sum(any(b.startswith("v4_") for b in x["blocks"]) for x in c["bridge_candidates"])
        cases.append((c["hidden_node_id"], c["goal_node_id"], blocked))
    return total, cases


def export(amplifier_root: Path, atlas_path: Path, commit: str) -> dict[str, Any]:
    git = ["git", "-C", str(amplifier_root)]
    head = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, encoding="utf-8", check=True).stdout.strip()
    dirty = subprocess.run([*git, "status", "--porcelain", "--", "research"], capture_output=True, encoding="utf-8", check=True).stdout
    if head != commit or dirty.strip():
        raise SystemExit(f"checkout is at {head}{' with local changes' if dirty.strip() else ''}, not a clean {commit}")
    sys.path.insert(0, str(amplifier_root))
    from research.amplifier import atlas_to_graph as atg  # type: ignore[import-not-found]
    from research.amplifier.discovery import discover_routes  # type: ignore[import-not-found]

    if amplifier_root not in Path(atg.__file__).resolve().parents:
        raise SystemExit("research.amplifier was imported from another checkout")
    atlas = atg.load_atlas(atlas_path)
    graph = atg.build_theorem_graph(atlas, exclude_rel_paths=atg.DEFAULT_E1_EXCLUDED_REL_PATHS)
    nodes = {n.node_id: n for n in atg.theorem_nodes_from_graph(graph)}
    sample = atg.sample_hidden_step_chains(graph, max_cases=MAX_CASES, seed=SEED)
    reference = atg.run_e1_real_atlas(graph, corpus_kind="synthetic", corpus_label="check", seed=SEED, max_cases=MAX_CASES)
    want_total, want_cases = _reference_counts(reference)
    strip = len(atg.FACT_PREFIX)
    cases = []
    for idx, case in enumerate(sample["cases"]):
        hidden, goal = nodes[case["hidden"]], nodes[case["goal"]]
        universe = [nodes[u] for u in case["universe"]]
        anon = atg.anonymize_proof_graph(
            available_facts=sorted(n.conclusion for n in universe if not n.premises),
            goal=goal.conclusion, nodes=universe, seed=SEED + idx,
        )
        found = discover_routes(
            available_facts=anon["available_facts"], goal=anon["goal"], nodes=anon["nodes"],
            max_depth=MAX_DEPTH, max_bridges=MAX_BRIDGES,
        )
        name = {k: v[strip:] for k, v in anon["reverse_fact_map"].items()}
        candidates = []
        for route in found["routes"]:
            lemma = route.get("bridge_lemma")
            if not lemma:
                continue
            steps = (lemma["difficulty_drop_evidence"] or {}).get("reduction_steps", [])
            candidates.append({
                "candidate_id": f"e1-{idx:02d}-{len(candidates)}",
                "from": name[lemma["premise"]], "to": name[lemma["conclusion"]],
                "backward_chain": [name[s["conclusion"]] for s in steps],
                "closes_goal_if_proved": bool(route["bridge_closes_goal_if_proved"]),
                "v4_blocked": bool(route["v4_trivial_bridge"]), "v4_reason_codes": sorted(route["v4_reason_codes"]),
            })
        if (hidden.node_id, goal.node_id, sum(c["v4_blocked"] for c in candidates)) != want_cases[idx]:
            raise SystemExit(f"case {idx} differs from run_e1_real_atlas")
        cases.append({
            "case_index": idx, "hidden": hidden.qualified_name, "goal": goal.qualified_name, "candidates": candidates,
        })
    total = sum(len(c["candidates"]) for c in cases)
    if total != want_total or len(cases) != len(want_cases):
        raise SystemExit("candidate total differs from run_e1_real_atlas")
    body = {
        "schema": CANDIDATES_SCHEMA, "amplifier_commit": commit,
        "atlas_entries_sha256": atg.recompute_entries_sha256(atlas), "graph_sha256": graph["graph_sha256"],
        "excluded_rel_paths": graph["excluded_rel_paths"],
        "parameters": {"seed": SEED, "max_cases": MAX_CASES, "max_depth": MAX_DEPTH, "max_bridges": MAX_BRIDGES},
        "totals": {
            "cases": len(cases), "candidates": total,
            "v4_blocked": sum(c["v4_blocked"] for x in cases for c in x["candidates"]),
        },
        "cases": cases,
    }
    return body | {"candidates_sha256": digest(body)}


def main(argv: list[str] | None = None) -> int:
    utf8_console()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--amplifier-root", type=Path, required=True, help="#34 检出目录")
    ap.add_argument("--amplifier-commit", required=True, help="该目录的完整 SHA，写入输出")
    ap.add_argument("--atlas", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    data = export(args.amplifier_root.resolve(), args.atlas, args.amplifier_commit)
    args.out.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(data["totals"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

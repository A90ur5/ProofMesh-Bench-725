"""复现合成 E1 的 Top-1、固定 Top-k 与“按答案择优”三种口径。

`replay_bench` 用隐藏引理给每条候选打分后取最好的一条，得到的是预言机命中，不是系统自己的首选。
本脚本调用同一批用例、同一搜索和同一判据，只改取法。只读，不修改 `research/amplifier`。

    python3 -m research.relation_evidence.e1_top1_probe --seeds 200 --out e1-top1-probe.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from .contract import digest, utf8_console
from .lean_slot import REPO_ROOT, digest_key

SCHEMA = "pm725.relation-evidence.e1-top1-probe/v1"
BASE_SEED = 20261221
MAX_BRIDGES = 5


def code_digests(repo_root: Path = REPO_ROOT) -> dict[str, str]:
    """被测代码的摘要。它变了，已提交的命中数就只是历史记录。"""
    files = [repo_root / "research" / "amplifier" / f"{n}.py" for n in ("discovery", "ir", "reconstruction", "replay_bench")]
    return {digest_key(f, repo_root): hashlib.sha256(f.read_bytes()).hexdigest() for f in files}


def probe(seeds: int, repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    from research.amplifier import discovery, reconstruction, replay_bench

    ks = range(1, MAX_BRIDGES + 1)
    cases = replay_bench._build_e1_cases()
    rows = [{"case_id": c["case_id"], "hidden_arity": len(set(c["nodes"][c["hidden_index"]].premises)),
             "first_correct_rank": Counter()} for c in cases]
    totals = {"top_k_hits": Counter(), "answer_selected_hits": 0}
    for offset in range(seeds):
        for idx, case in enumerate(cases):
            hidden = case["nodes"][case["hidden_index"]]
            anon = replay_bench.anonymize_proof_graph(
                available_facts=case["available_facts"], goal=case["goal"],
                nodes=[n for i, n in enumerate(case["nodes"]) if i != case["hidden_index"]],
                seed=BASE_SEED + offset + idx,
            )
            found = discovery.discover_routes(
                available_facts=anon["available_facts"], goal=anon["goal"], nodes=anon["nodes"],
                max_depth=3, max_bridges=MAX_BRIDGES,
            )
            name = anon["reverse_fact_map"]
            closure = discovery.derive_closure(anon["available_facts"], anon["nodes"])
            derivable = [name.get(v["fact"], v["fact"]) for v in closure.values()]
            rank = None
            for i, route in enumerate((r for r in found["routes"] if r.get("bridge_lemma")), start=1):
                lemma = route["bridge_lemma"]
                audit = replay_bench.audit_reasoning_trajectory(route, allowed_node_ids=set(anon["allowed_node_ids"]))
                ok = reconstruction.check_full_reconstruction(
                    hidden,
                    {"premises": [name.get(lemma["premise"], lemma["premise"])],
                     "conclusion": name.get(lemma["conclusion"], lemma["conclusion"])},
                    derivable, trajectory_ok=bool(audit["valid"]),
                    v4_trivial_bridge=bool(route.get("v4_trivial_bridge")),
                    cross_slot_unaligned=bool(route.get("cross_slot_unaligned")),
                )["ok"]
                if ok:
                    rank = i
                    break
            rows[idx]["first_correct_rank"][str(rank)] += 1
            totals["answer_selected_hits"] += rank is not None
            for k in ks:
                totals["top_k_hits"][k] += rank is not None and rank <= k
    trials = seeds * len(cases)
    body = {
        "schema": SCHEMA, "data": "synthetic", "base_seed": BASE_SEED, "seeds": seeds,
        "cases": len(cases), "trials": trials,
        "code_sha256": code_digests(repo_root),
        "top_1_hits": totals["top_k_hits"][1],
        "top_k_hits": {str(k): totals["top_k_hits"][k] for k in ks},
        "answer_selected_hits": totals["answer_selected_hits"],
        "per_case": [r | {"first_correct_rank": dict(sorted(r["first_correct_rank"].items()))} for r in rows],
        "note": "answer_selected_hits 用答案挑候选，只作诊断，不是自主重建率。同一用例换种子只改匿名编号，不是独立样本。",
    }
    return body | {"probe_sha256": digest(body)}


def main(argv: list[str] | None = None) -> int:
    utf8_console()
    ap = argparse.ArgumentParser(description="复现合成 E1 的 Top-1 / Top-k / 按答案择优")
    ap.add_argument("--seeds", type=int, default=200)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    if args.seeds < 1:
        ap.error("--seeds must be positive")
    result = probe(args.seeds)
    args.out.write_text(
        json.dumps(result, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({k: result[k] for k in ("trials", "top_1_hits", "top_k_hits", "answer_selected_hits")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

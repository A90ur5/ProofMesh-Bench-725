"""把已有证据交给 #34 的原检查器复验。只读调用，不修改 V4/V5。

核对三件事：完整证据能通过 `verify_derivation`；抽掉任一前提就不能通过；
缺一步补证时，桥接是否仍被 V4 拦截，并用改标关系的对照说明拦截确实来自关系未标注。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any


def to_derivation(r: dict[str, Any]) -> dict[str, Any] | None:
    """把一条 `supported` 结果转为 `{goal, facts, nodes, derivation}`；含无前提定理时返回 None。

    `verify_derivation` 把无前提定理视为未证（fail-closed），因此这类结果无法用它表达。
    """
    nodes: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []
    facts: list[str] = []
    slot_id = r["candidate"]["slot_id"]

    def children(path: str) -> list[dict[str, Any]]:
        return [p for p in r["premises"] if p["premise"].startswith(path + "/") and "/" not in p["premise"][len(path) + 1 :]]

    def emit(path: str, name: str, conclusion: str) -> int | None:
        ids, premises = [], []
        for p in children(path):
            if p["source"] == "local_hypothesis":
                facts.append(p["type"])
                steps.append({"step_id": len(steps), "fact": p["type"], "source": "available_fact"})
                sid: int | None = len(steps) - 1
            elif p["source"] == "visible_declaration":
                sid = emit(p["premise"], p["name"], p["type"])
            else:
                sid = None
            if sid is None:
                return None
            ids.append(sid)
            premises.append(p["type"])
        if not premises:
            return None
        # 节点是定理在此处的实例，不是定理本身，所以编号带路径。
        node_id = f"{name}@{path or '/'}"
        nodes.append({
            "node_id": node_id, "slot_id": slot_id, "qualified_name": name, "premises": premises, "conclusion": conclusion,
        })
        steps.append({
            "step_id": len(steps), "fact": conclusion, "source": "theorem", "node_id": node_id, "premise_step_ids": ids,
        })
        return len(steps) - 1

    if r["verdict"] != "supported" or emit("", r["candidate"]["name"], r["conclusion"]) is None:
        return None
    return {
        "goal": r["conclusion"], "facts": sorted(set(facts)), "nodes": nodes,
        "derivation": {"conclusion": r["conclusion"], "steps": steps},
    }


def check(amplifier_root: Path, results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sys.path.insert(0, str(amplifier_root))
    from research.amplifier.derivation_check import verify_derivation  # type: ignore[import-not-found]
    from research.amplifier.discovery import TheoremNode, discover_routes  # type: ignore[import-not-found]

    out = []
    for r in results:
        if r["verdict"] != "supported":
            continue
        d = to_derivation(r)
        if d is None:
            out.append({"id": r["id"], "representable": False})
            continue

        def verify(facts: list[str]) -> bool:
            return verify_derivation(d["derivation"], goal=d["goal"], available_facts=facts, nodes=d["nodes"])["ok"]

        def released(relation: str) -> tuple[int, int]:
            """只留根定理和真实已知事实：缺的正是补证那一步。返回 (放行的桥接数, 桥接总数)。"""
            root = dict(d["nodes"][-1], premises=tuple(d["nodes"][-1]["premises"]), relation=relation)
            found = discover_routes(available_facts=d["facts"], goal=d["goal"], nodes=[TheoremNode(**root)], max_depth=2)
            bridges = [x for x in found["routes"] if x.get("bridge_lemma")]
            return sum(not b["v4_trivial_bridge"] for b in bridges), len(bridges)

        ours, total = released("unspecified")
        # 对照：仅把关系改标为 implication。若它也不放行，说明此例无法检验关系标签的作用。
        control, _ = released("implication")
        out.append({
            "id": r["id"], "representable": True, "verify_derivation_ok": verify(d["facts"]),
            "ok_after_dropping_each_fact": [verify([f for f in d["facts"] if f != x]) for x in d["facts"]],
            "v4_probe": {
                "bridges": total, "released_as_exported": ours, "released_if_labeled_implication": control,
                "informative": control > 0,
            },
        })
    return out

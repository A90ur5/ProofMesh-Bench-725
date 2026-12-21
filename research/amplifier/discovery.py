"""#26 v2.1 M2 独立模块：Route Discovery Engine（数学组合搜索引擎）。

核心能力（避免将跨定理组合能力押宝于单个大模型）：
1. 目标反向搜索（`backward_expand`）：从目标 `G` 反向展开所需充分条件树；
2. 定理正向搜索（`forward_expand`）：从已知前提/已核验定理正向推演推论前沿；
3. 双向连接与缺失中间引理生成（`discover_routes`）：
   - 前后前沿交汇时输出闭合组合链；
   - 未交汇但已有实质推进时合成显式桥接引理 `L_bridge: f => b`，并调用 `V4`
     （`detect_trivial_bridge_reduction`）拦截任何退化为 `S0 => G` 的空心归约；
4. 三维确定性排序（`rank_routes`）：验证成本、假设强度、结构新颖性；
5. 未闭合原因反馈闭环（`extract_disconnect_feedback`）。
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from .ir import (
    canonical_json_bytes,
    detect_trivial_bridge_reduction,
    sha256_hex,
)

ASSUMPTION_PENALTY = {
    "unconditional": 0.0,
    "RH": 0.25,
    "GRH": 0.35,
    "ERH": 0.35,
    "SiegelZeros": 0.2,
    "ABC": 0.55,
    "EffectiveABC": 0.65,
    "ClassicalABC": 0.5,
    "SharpHigherABC": 0.75,
    "BSD": 0.45,
    "ShaFiniteness": 0.4,
    "Vojta": 0.6,
    "EffectiveVojta": 0.7,
    "EH": 0.65,
    "StrongArtin": 0.45,
}


def _norm_fact(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower()).strip(".;, ")


@dataclass(frozen=True)
class TheoremNode:
    """图谱中可用于双向组合搜索的定理节点。"""

    node_id: str
    slot_id: str
    qualified_name: str
    premises: tuple[str, ...]
    conclusion: str
    assumptions: tuple[str, ...] = ()
    primitive_only: bool = True
    cost: float = 1.0
    tactic_tag: str = "CUSTOM"
    difficulty_drop_kind: str = "classical_tool_reducible"
    difficulty_drop_mechanism: str = ""
    triple: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "slot_id": self.slot_id,
            "qualified_name": self.qualified_name,
            "premises": list(self.premises),
            "conclusion": self.conclusion,
            "assumptions": list(self.assumptions),
            "primitive_only": self.primitive_only,
            "cost": self.cost,
            "tactic_tag": self.tactic_tag,
            "difficulty_drop_kind": self.difficulty_drop_kind,
            "difficulty_drop_mechanism": self.difficulty_drop_mechanism,
            "triple": self.triple,
        }


def _max_assumption_strength(assumptions: set[str]) -> float:
    if not assumptions:
        return 0.0
    return max(ASSUMPTION_PENALTY.get(a, 0.5) for a in assumptions)


def _jaccard_distance(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 1.0
    union = a | b
    return 1.0 - (len(a & b) / len(union))


def forward_expand(
    available_facts: list[str],
    nodes: list[TheoremNode],
    *,
    max_depth: int = 3,
    max_states: int = 64,
) -> dict[str, dict[str, Any]]:
    """从已知前提/已核验定理正向推演可达前沿 `fact_norm -> {fact, steps, path, assumptions, cost, slots}`。"""
    frontier: dict[str, dict[str, Any]] = {}
    for fact in available_facts:
        nf = _norm_fact(fact)
        if nf and nf not in frontier:
            frontier[nf] = {
                "fact": fact.strip(),
                "norm": nf,
                "steps": 0,
                "path": [],
                "assumptions": set(),
                "cost": 0.0,
                "slots": set(),
                "tactics": set(),
            }

    for _depth in range(max_depth):
        new_entries: list[dict[str, Any]] = []
        known_keys = set(frontier.keys())
        for node in nodes:
            if not node.premises:
                continue
            prem_norms = [_norm_fact(p) for p in node.premises]
            if not all(p in known_keys for p in prem_norms):
                continue
            conc_norm = _norm_fact(node.conclusion)
            if not conc_norm:
                continue
            parent_states = [frontier[p] for p in prem_norms]
            steps = max(s["steps"] for s in parent_states) + 1
            path_ids: list[str] = []
            assump: set[str] = set(node.assumptions)
            slots: set[str] = {node.slot_id}
            tactics: set[str] = {node.tactic_tag}
            total_cost = node.cost
            for s in parent_states:
                for nid in s["path"]:
                    if nid not in path_ids:
                        path_ids.append(nid)
                assump |= s["assumptions"]
                slots |= s["slots"]
                tactics |= s["tactics"]
                total_cost += s["cost"]
            path_ids.append(node.node_id)

            prev = frontier.get(conc_norm)
            if prev is None or (total_cost, steps) < (prev["cost"], prev["steps"]):
                new_entries.append(
                    {
                        "fact": node.conclusion.strip(),
                        "norm": conc_norm,
                        "steps": steps,
                        "path": path_ids,
                        "assumptions": assump,
                        "cost": total_cost,
                        "slots": slots,
                        "tactics": tactics,
                    }
                )
        if not new_entries:
            break
        for ent in sorted(new_entries, key=lambda x: (x["cost"], x["steps"], x["norm"])):
            if ent["norm"] not in frontier and len(frontier) >= max_states:
                break
            prev = frontier.get(ent["norm"])
            if prev is None or (ent["cost"], ent["steps"]) < (prev["cost"], prev["steps"]):
                frontier[ent["norm"]] = ent

    return frontier


def backward_expand(
    goal: str,
    nodes: list[TheoremNode],
    *,
    max_depth: int = 3,
    max_states: int = 64,
) -> dict[str, dict[str, Any]]:
    """从目标 `G` 反向展开充分条件子目标前沿。"""
    goal_norm = _norm_fact(goal)
    frontier: dict[str, dict[str, Any]] = {
        goal_norm: {
            "fact": goal.strip(),
            "norm": goal_norm,
            "steps": 0,
            "path": [],
            "assumptions": set(),
            "cost": 0.0,
            "slots": set(),
            "tactics": set(),
            "node_ref": None,
        }
    }
    queue: deque[str] = deque([goal_norm])

    by_conclusion: dict[str, list[TheoremNode]] = {}
    for node in nodes:
        by_conclusion.setdefault(_norm_fact(node.conclusion), []).append(node)

    while queue and len(frontier) < max_states:
        cur_norm = queue.popleft()
        cur = frontier[cur_norm]
        if cur["steps"] >= max_depth:
            continue
        for node in sorted(by_conclusion.get(cur_norm, []), key=lambda n: (n.cost, n.node_id)):
            for prem in node.premises:
                prem_norm = _norm_fact(prem)
                if not prem_norm:
                    continue
                cand_path = [node.node_id] + [nid for nid in cur["path"] if nid != node.node_id]
                cand = {
                    "fact": prem.strip(),
                    "norm": prem_norm,
                    "steps": cur["steps"] + 1,
                    "path": cand_path,
                    "assumptions": cur["assumptions"] | set(node.assumptions),
                    "cost": cur["cost"] + node.cost,
                    "slots": cur["slots"] | {node.slot_id},
                    "tactics": cur["tactics"] | {node.tactic_tag},
                    "node_ref": node,
                }
                prev = frontier.get(prem_norm)
                if prev is None and len(frontier) < max_states:
                    frontier[prem_norm] = cand
                    queue.append(prem_norm)
                elif prev is not None and (cand["cost"], cand["steps"]) < (prev["cost"], prev["steps"]):
                    frontier[prem_norm] = cand

    return frontier


def _infer_drop_metadata(
    f_state: dict[str, Any],
    b_state: dict[str, Any],
    goal_norm: str,
) -> tuple[str, str]:
    """根据双向推进深度与子目标变化生成实质降难说明；未推进时返回空串以便 V4 拦截。"""
    if f_state["steps"] == 0 and b_state["steps"] == 0:
        return "", ""
    if b_state["norm"] == goal_norm and f_state["steps"] == 0:
        return "", ""
    # 明确识别有推进的降阶机制类别。
    b_text = b_state["fact"].lower()
    if "exceptional" in b_text or "almost all" in b_text or "density" in b_text:
        return (
            "exceptional_set_shrunk",
            f"正向已推进 {f_state['steps']} 步、反向将原目标拆解为局部例外集/密度条件",
        )
    if "bilinear" in b_text or "dispersion" in b_text or "type_ii" in b_text:
        return (
            "dimension_reduced",
            f"双向推进（前 {f_state['steps']} 步 / 后 {b_state['steps']} 步）将目标降阶为双线性/色散子问题",
        )
    if "shift" in b_text or "minor_arc" in b_text or "local" in b_text:
        return (
            "shift_localized",
            f"双向推进（前 {f_state['steps']} 步 / 后 {b_state['steps']} 步）将目标局域化至可控区间/位移子条件",
        )
    if "parity" in b_text or "sign" in b_text or "trace" in b_text:
        return (
            "parity_eliminated",
            f"双向推进（前 {f_state['steps']} 步 / 后 {b_state['steps']} 步）将问题转化为符号/迹互补条件",
        )
    return (
        "classical_tool_reducible",
        f"双向逼近（前 {f_state['steps']} 步 / 后 {b_state['steps']} 步）将目标转化为中间局部命题 {f_state['fact']} ⇒ {b_state['fact']}",
    )


def rank_routes(
    routes: list[dict[str, Any]],
    *,
    known_barrier_tokens: set[str] | None = None,
    w_cost: float = 0.35,
    w_assumption: float = 0.40,
    w_novelty: float = 0.25,
) -> list[dict[str, Any]]:
    """按 验证成本 / 假设强度 / 结构新颖性 三维确定性综合打分排序（分数越高越优先）。"""
    barrier_toks = {t.lower() for t in (known_barrier_tokens or set()) if t.strip()}
    scored: list[dict[str, Any]] = []
    for r in routes:
        cost = float(r.get("total_cost", 1.0))
        cost_score = 1.0 / (1.0 + max(cost, 0.0))

        assump = set(r.get("assumptions", []))
        assump_penalty = _max_assumption_strength(assump)
        assump_score = 1.0 - min(assump_penalty, 1.0)

        route_toks = set(
            re.findall(
                r"[a-z0-9_]+",
                " ".join(
                    [
                        " ".join(r.get("path_node_ids", [])),
                        " ".join(r.get("tactics", [])),
                        str(r.get("bridge_lemma", {}).get("statement", "") if r.get("bridge_lemma") else ""),
                    ]
                ).lower(),
            )
        )
        novelty_dist = _jaccard_distance(route_toks, barrier_toks) if barrier_toks else 0.7
        cross_bonus = min(len(r.get("tactics", [])) - 1, 2) * 0.1
        novelty_score = min(1.0, novelty_dist + cross_bonus)

        closed_bonus = 0.5 if r.get("closed") else 0.0
        trivial_penalty = 2.0 if r.get("v4_trivial_bridge") else 0.0
        composite = (
            w_cost * cost_score
            + w_assumption * assump_score
            + w_novelty * novelty_score
            + closed_bonus
            - trivial_penalty
        )
        item = dict(r)
        item["score_breakdown"] = {
            "cost_score": round(cost_score, 6),
            "assumption_score": round(assump_score, 6),
            "novelty_score": round(novelty_score, 6),
            "closed_bonus": round(closed_bonus, 6),
            "trivial_penalty": round(trivial_penalty, 6),
            "composite_score": round(composite, 6),
        }
        scored.append(item)

    scored.sort(
        key=lambda x: (
            -x["score_breakdown"]["composite_score"],
            x["route_id"],
        )
    )
    return scored


def extract_disconnect_feedback(
    *,
    goal: str,
    forward_frontier: dict[str, dict[str, Any]],
    backward_frontier: dict[str, dict[str, Any]],
    routes: list[dict[str, Any]],
) -> dict[str, Any]:
    """将无法闭合的连接断点结构化回流给下一轮搜索与四态分流判决器。"""
    has_closed = any(r.get("closed") for r in routes)
    if has_closed:
        return {
            "status": "connected",
            "reason_codes": [],
            "blocked_features": [],
            "suggested_next_weights": {"backward_depth_delta": 0, "forward_depth_delta": 0},
        }

    reason_codes: list[str] = []
    blocked_features: list[str] = []
    all_text = " ".join(
        [goal]
        + [s["fact"] for s in forward_frontier.values()]
        + [s["fact"] for s in backward_frontier.values()]
    ).lower()

    if "minor" in all_text or "phase" in all_text or "log n" in all_text:
        reason_codes.append("phase_cancellation_gap")
        blocked_features.append("丢弃 e(-Nα) 相位造成 log N 损耗")
    if "almost all" in all_text or "exceptional" in all_text:
        reason_codes.append("almost_all_to_every_N_gap")
        blocked_features.append("均值/例外集结论尚未覆盖任意固定偶数 N")
    if "frey" in all_text or "bsd" in all_text or "abc" in all_text:
        reason_codes.append("primality_quality_mismatch")
        blocked_features.append("算术几何秩/高度/ABC 质量尚未建立保素计数编码")
    if "parity" in all_text:
        reason_codes.append("selberg_parity_wall")
        blocked_features.append("受限于固定反射型 Selberg 奇偶障碍")
    if any(r.get("v4_trivial_bridge") for r in routes):
        reason_codes.append("trivial_bridge_rejected")
        blocked_features.append("候选桥接退化为 F => G 空心归约")
    if not reason_codes:
        reason_codes.append("frontier_disconnected")
        blocked_features.append("当前搜索深度下正/反向前沿未交汇")

    return {
        "status": "disconnected",
        "reason_codes": sorted(set(reason_codes)),
        "blocked_features": blocked_features,
        "forward_frontier_size": len(forward_frontier),
        "backward_frontier_size": len(backward_frontier),
        "suggested_next_weights": {
            "backward_depth_delta": 1 if len(backward_frontier) <= len(forward_frontier) else 0,
            "forward_depth_delta": 1 if len(forward_frontier) < len(backward_frontier) else 0,
            "prefer_sign_preserving": "phase_cancellation_gap" in reason_codes or "selberg_parity_wall" in reason_codes,
        },
    }


def discover_routes(
    *,
    available_facts: list[str],
    goal: str,
    nodes: list[TheoremNode],
    max_depth: int = 3,
    max_bridges: int = 5,
    known_barrier_tokens: set[str] | None = None,
) -> dict[str, Any]:
    """执行双向组合搜索：输出闭合证明链、通过 V4 校验的非平凡桥接缺口与断点反馈。"""
    goal_norm = _norm_fact(goal)
    fwd = forward_expand(available_facts, nodes, max_depth=max_depth)
    bwd = backward_expand(goal, nodes, max_depth=max_depth)

    closed_routes: list[dict[str, Any]] = []
    # 1. 寻找正/反向前沿交汇节点。
    for norm_key in sorted(set(fwd.keys()) & set(bwd.keys())):
        fs = fwd[norm_key]
        bs = bwd[norm_key]
        path_ids: list[str] = []
        for nid in fs["path"] + bs["path"]:
            if nid not in path_ids:
                path_ids.append(nid)
        if not path_ids and fs["norm"] != goal_norm:
            continue
        assump = sorted(fs["assumptions"] | bs["assumptions"])
        slots = sorted(fs["slots"] | bs["slots"])
        tactics = sorted(fs["tactics"] | bs["tactics"])
        rid_seed = canonical_json_bytes({"kind": "closed", "meet": norm_key, "path": path_ids})
        closed_routes.append(
            {
                "route_id": f"rd-closed-{sha256_hex(rid_seed)[:10]}",
                "closed": True,
                "meet_fact": fs["fact"],
                "path_node_ids": path_ids,
                "assumptions": assump,
                "slots": slots,
                "tactics": tactics,
                "total_cost": round(fs["cost"] + bs["cost"], 4),
                "bridge_lemma": None,
                "v4_trivial_bridge": False,
                "v4_reasons": [],
            }
        )

    # 2. 若未直接闭合，在正/反向前沿中合成有实质推进的桥接引理并运行 V4 反退化校验。
    bridge_routes: list[dict[str, Any]] = []
    if not closed_routes:
        scored_pairs: list[tuple[int, float, dict[str, Any], dict[str, Any]]] = []
        for fk, fs in fwd.items():
            for bk, bs in bwd.items():
                if fk == bk:
                    continue
                progress = fs["steps"] + bs["steps"]
                # 计算轻量符号相似度，优先连接共享数学对象的推进前沿对。
                f_toks = set(re.findall(r"[a-z0-9_]+", fk))
                b_toks = set(re.findall(r"[a-z0-9_]+", bk))
                overlap = len(f_toks & b_toks) / max(len(f_toks | b_toks), 1)
                scored_pairs.append((-progress, -(overlap - 0.05 * (fs["cost"] + bs["cost"])), fs, bs))
        scored_pairs.sort(key=lambda t: (t[0], t[1], t[2]["norm"], t[3]["norm"]))

        for _, _, fs, bs in scored_pairs[: max_bridges * 2]:
            drop_kind, drop_mech = _infer_drop_metadata(fs, bs, goal_norm)
            stmt = f"{fs['fact']} => {bs['fact']}"
            lemma = {
                "id": f"L-bridge-{sha256_hex(stmt.encode('utf-8'))[:8]}",
                "statement": stmt,
                "premise": fs["fact"],
                "conclusion": bs["fact"],
                "difficulty_drop_kind": drop_kind,
                "difficulty_drop_mechanism": drop_mech,
            }
            trivial, reasons = detect_trivial_bridge_reduction(
                goal_statement=goal,
                bridge_lemmas=[lemma],
            )
            path_ids = []
            for nid in fs["path"] + bs["path"]:
                if nid not in path_ids:
                    path_ids.append(nid)
            rid_seed = canonical_json_bytes({"kind": "bridge", "stmt": stmt, "path": path_ids})
            bridge_routes.append(
                {
                    "route_id": f"rd-bridge-{sha256_hex(rid_seed)[:10]}",
                    "closed": False,
                    "meet_fact": None,
                    "path_node_ids": path_ids,
                    "assumptions": sorted(fs["assumptions"] | bs["assumptions"]),
                    "slots": sorted(fs["slots"] | bs["slots"]),
                    "tactics": sorted(fs["tactics"] | bs["tactics"]),
                    "total_cost": round(fs["cost"] + bs["cost"] + 1.0, 4),
                    "bridge_lemma": lemma,
                    "v4_trivial_bridge": trivial,
                    "v4_reasons": reasons,
                }
            )
            if len(bridge_routes) >= max_bridges:
                break

    all_routes = rank_routes(
        closed_routes + bridge_routes,
        known_barrier_tokens=known_barrier_tokens,
    )
    feedback = extract_disconnect_feedback(
        goal=goal,
        forward_frontier=fwd,
        backward_frontier=bwd,
        routes=all_routes,
    )
    return {
        "schema_version": 1,
        "goal": goal.strip(),
        "available_facts": [f.strip() for f in available_facts],
        "has_closed_route": bool(closed_routes),
        "has_nontrivial_bridge": any((not r["closed"]) and (not r["v4_trivial_bridge"]) for r in all_routes),
        "forward_frontier_size": len(fwd),
        "backward_frontier_size": len(bwd),
        "routes": all_routes,
        "disconnect_feedback": feedback,
    }

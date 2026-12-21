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

闭合判定是严格的 AND-OR 推导（`derive_closure`）：一个事实可推出 ⇔ 它是已知事实，或存在某条图谱定理
其**全部**前提都已在更早轮次可推出（最小不动点，按轮次分层，循环依赖无法自证）。双向搜索的交汇点只有在
反向链条上每个节点的全部兄弟前提都可推出时才算闭合；每条闭合路线输出按拓扑序排列的完整推导
（`derivation.steps`，每个前提引用更早的步骤或已知事实），可由 `derivation_check.verify_derivation` 独立复核。
事实匹配使用严格归一化 `normalize_statement_strict`（不折叠大小写/下标、不合并整数字面量边界）；
宽松归一化只用于 V4 的目标判等。
M3 增补（真实 Lean 图谱驱动）：路线一旦跨越两个不同 `slot_id` 的节点连接（闭合路线的前提边、
桥接路线的前提边与桥接边），自动调用 `V5`（`check_cross_slot_bridge`），对 `cross_slot_unaligned` 路线显式打
`v5_blocked` 阻断标记并在排序中施加惩罚；桥接候选优先“补上即可闭合目标”的缺口（按严格 AND 语义判定）。
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from .derivation_check import duplicate_node_ids, verify_derivation
from .tier2_audit import check_cross_slot_bridge
from .ir import (
    STRUCTURAL_CHECK_BUDGET_STEPS,
    structural_check_scope,
    EQUIVALENCE_RELATIONS,
    RELATION_UNSPECIFIED,
    REQUIRE_NONEMPTY_PREMISES,
    THEOREM_RELATIONS,
    audit_bridge_lemmas_trusted_index,
    build_drop_evidence,
    build_theorem_index,
    canonical_json_bytes,
    is_structural_weakening,
    normalize_statement_strict,
    sha256_hex,
    statement_contains_goal,
    v4_reason_codes,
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


EQUIVALENCE_STEP_PENALTY = 0.5
# 名称暗示“定义展开 / iff 方向”的声明（`foo_def`、`Foo.unfold`、`bar_iff.mpr` …）。
_EQUIV_NAME_TOKENS = frozenset({"def", "defn", "definition", "unfold", "unfolding", "iff", "mp", "mpr", "equiv", "eq"})
_NAME_SPLIT_RE = re.compile(r"[._\s'-]+|(?<=[a-z0-9])(?=[A-Z])")


def _name_suggests_equivalence(name: str) -> bool:
    """名称（点号/下划线/驼峰分词后）含 def/unfold/iff/mp/mpr/equiv 等词元时视为等价改写步骤。"""
    return any(tok.lower() in _EQUIV_NAME_TOKENS for tok in _NAME_SPLIT_RE.split(name or "") if tok)


def _norm_fact(text: str) -> str:
    # 闭合判定/事实匹配只用严格归一化：纯语法等价，不折叠大小写与下标、不合并整数字面量边界。
    # （V4 目标判等另用宽松归一化，宁可多拦。）
    return normalize_statement_strict(text)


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
    # "implication"（显式单向蕴含，唯一可构成非平凡降难的关系）| "iff"（等价的一个方向）|
    # "definitional_unfolding"（定义展开）| "unspecified"（默认：未标注，按可能的改名/展开 fail-closed）。
    relation: str = RELATION_UNSPECIFIED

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
            "relation": self.relation,
        }


V5_UNALIGNED_PENALTY = 1.5


def _node_v5_entry(node: TheoremNode) -> dict[str, Any]:
    """把图谱节点转成 `V5` 输入：槽位、原语标记与三元组中的非原语符号。"""
    triple = node.triple if isinstance(node.triple, dict) else {}
    syms = triple.get("non_primitive_symbols")
    return {
        "slot_id": node.slot_id,
        "qualified_name": node.qualified_name,
        "primitive_only": node.primitive_only,
        "non_primitive_symbols": list(syms) if isinstance(syms, list) else [],
        "triple": triple,
    }


def _v5_route_checks(
    path_ids: list[str],
    node_by_id: dict[str, TheoremNode],
    *,
    bridge_endpoints: tuple[str | None, str | None] = (None, None),
) -> list[dict[str, Any]]:
    """对路线上所有真实相连（结论喂给前提）或经桥接相连的跨槽节点对运行 `V5`。"""
    nodes = [node_by_id[n] for n in path_ids if n in node_by_id]
    pairs: list[tuple[TheoremNode, TheoremNode, str]] = []
    for a in nodes:
        a_conc = _norm_fact(a.conclusion)
        for b in nodes:
            if a.node_id == b.node_id or a.slot_id == b.slot_id:
                continue
            if a_conc in {_norm_fact(p) for p in b.premises}:
                pairs.append((a, b, "premise_link"))
    src, dst = bridge_endpoints
    if src and dst and src in node_by_id and dst in node_by_id:
        a, b = node_by_id[src], node_by_id[dst]
        if a.slot_id != b.slot_id:
            pairs.append((a, b, "bridge_link"))
    checks: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for a, b, link in pairs:
        key = (a.node_id, b.node_id, link)
        if key in seen:
            continue
        seen.add(key)
        res = check_cross_slot_bridge(_node_v5_entry(a), _node_v5_entry(b))
        checks.append({"from_node": a.node_id, "to_node": b.node_id, "link": link, **res})
    return checks


def _attach_v5(route: dict[str, Any], checks: list[dict[str, Any]]) -> dict[str, Any]:
    unaligned = any(c["cross_slot_unaligned"] for c in checks)
    route["v5_checks"] = checks
    route["cross_slot_unaligned"] = unaligned
    route["v5_blocked"] = unaligned
    route["v5_blocking_symbols"] = sorted({s for c in checks for s in c.get("blocking_symbols", [])})
    return route


def _backward_chain_closes(
    b_state: dict[str, Any],
    derived_facts: set[str],
    goal_norm: str,
    node_by_id: dict[str, TheoremNode],
) -> bool:
    """沿反向链条逐节点核验合取前提：每个节点的全部前提都已可得时才推出其结论。"""
    derived = set(derived_facts)
    derived.add(b_state["norm"])
    for nid in b_state["path"]:
        node = node_by_id.get(nid)
        if node is None:
            return False
        if not all(_norm_fact(p) in derived for p in node.premises):
            return False
        derived.add(_norm_fact(node.conclusion))
    return goal_norm in derived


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


def effective_relations(nodes: list[TheoremNode]) -> dict[str, str]:
    """推断每个节点的关系类别：显式 iff/定义展开保持不变；显式 implication 与未标注节点在名称像
    定义展开/iff 方向，或图中存在单前提反向节点（P ⇒ C 与 C ⇒ P 同在）时降为等价改写；
    显式 implication 但属结构性弱化（`ir.is_structural_weakening`）的降为 `unspecified`；
    其余未标注节点保持 `unspecified`（fail-closed：不能单独构成非平凡降难，不依赖名称启发式放行）。"""
    single: set[tuple[str, str]] = set()
    for n in nodes:
        if len(n.premises) == 1:
            single.add((_norm_fact(n.premises[0]), _norm_fact(n.conclusion)))
    out: dict[str, str] = {}
    for n in nodes:
        rel = n.relation if n.relation in THEOREM_RELATIONS else RELATION_UNSPECIFIED
        if rel in ("implication", RELATION_UNSPECIFIED):
            if _name_suggests_equivalence(n.qualified_name or ""):
                rel = "definitional_unfolding"
            elif len(n.premises) == 1 and (_norm_fact(n.conclusion), _norm_fact(n.premises[0])) in single:
                rel = "iff"
            elif rel == "implication" and is_structural_weakening(list(n.premises), n.conclusion):
                # 自报 implication 的结构性弱化步骤（∧-消去/∨-引入/原子不增）降为 unspecified。
                rel = RELATION_UNSPECIFIED
        out[n.node_id] = rel
    return out


def _theorem_index(nodes: list[TheoremNode]) -> dict[str, Any]:
    """供 V4 独立复核降难证据、由图谱节点生成并带摘要封装的定理索引。"""
    rels = effective_relations(nodes)
    return build_theorem_index(
        {
            n.node_id: {"premises": list(n.premises), "conclusion": n.conclusion, "relation": rels[n.node_id]}
            for n in nodes
        }
    )


def derive_closure(available_facts: list[str], nodes: list[TheoremNode]) -> dict[str, dict[str, Any]]:
    """严格 AND 推导的最小不动点：`norm -> {fact, rank, via}`。

    第 0 轮为已知事实；第 r 轮只用“前 r-1 轮已推出”的事实触发定理（全部前提都须已推出），
    因此每个事实的推导都良基（前提轮次严格更小），循环依赖（B ⇒ C、C ⇒ B）无法自证。
    无前提节点与正向搜索一致不自动视为已证事实。
    """
    dups = duplicate_node_ids(nodes)
    if dups:
        raise ValueError(f"duplicate theorem node_id(s) in graph: {dups}")
    closure: dict[str, dict[str, Any]] = {}
    for fact in available_facts:
        nf = _norm_fact(fact)
        if nf and nf not in closure:
            closure[nf] = {"fact": fact.strip(), "rank": 0, "via": None}
    prepared = [
        (n, [_norm_fact(p) for p in n.premises], _norm_fact(n.conclusion))
        for n in sorted(nodes, key=lambda n: (n.cost, n.node_id))
        if n.premises or not REQUIRE_NONEMPTY_PREMISES
    ]
    rank = 0
    while True:
        rank += 1
        snapshot = set(closure)
        added = False
        for node, prem, conc in prepared:
            if not conc or conc in closure:
                continue
            if all(p in snapshot for p in prem):
                closure[conc] = {"fact": node.conclusion.strip(), "rank": rank, "via": node.node_id}
                added = True
        if not added:
            return closure


class _DerivationBuilder:
    """把闭合证据写成拓扑序步骤表：每一步的前提都引用更早的步骤（无环、可逐条复核）。"""

    def __init__(self, closure: dict[str, dict[str, Any]], node_by_id: dict[str, TheoremNode]) -> None:
        self.closure = closure
        self.node_by_id = node_by_id
        self.steps: list[dict[str, Any]] = []
        self.by_norm: dict[str, int] = {}

    def _append(self, step: dict[str, Any], norm: str) -> int:
        step["step_id"] = len(self.steps)
        self.steps.append(step)
        self.by_norm[norm] = step["step_id"]
        return step["step_id"]

    def emit(self, norm: str) -> int:
        """按不动点记录的首次推导（轮次严格递减）发射 `norm` 的推导步骤。"""
        if norm in self.by_norm:
            return self.by_norm[norm]
        stack: list[tuple[str, bool]] = [(norm, False)]
        while stack:
            cur, ready = stack.pop()
            if cur in self.by_norm:
                continue
            ent = self.closure[cur]
            if ent["via"] is None:
                self._append({"fact": ent["fact"], "source": "available_fact"}, cur)
                continue
            node = self.node_by_id[ent["via"]]
            prem = [_norm_fact(p) for p in node.premises]
            if not ready:
                stack.append((cur, True))
                stack.extend((p, False) for p in reversed(prem) if p not in self.by_norm)
                continue
            self._append(
                {
                    "fact": node.conclusion.strip(),
                    "source": "theorem",
                    "node_id": node.node_id,
                    "premise_step_ids": [self.by_norm[p] for p in prem],
                },
                cur,
            )
        return self.by_norm[norm]

    def emit_chain(self, meet_norm: str, chain: list[str]) -> tuple[int | None, list[str]]:
        """沿反向链条逐节点发射；任一节点有前提不可推出即返回缺失前提（不闭合）。"""
        cur_id = self.emit(meet_norm)
        cur = meet_norm
        for nid in chain:
            node = self.node_by_id.get(nid)
            if node is None:
                return None, [f"<unknown node {nid}>"]
            prem = [_norm_fact(p) for p in node.premises]
            missing = [p_raw for p_raw, p in zip(node.premises, prem) if p != cur and p not in self.closure]
            if missing or cur not in prem:
                return None, missing or [f"<chain break at {nid}>"]
            ids = [cur_id if p == cur else self.emit(p) for p in prem]
            conc = _norm_fact(node.conclusion)
            if conc in self.by_norm:
                cur_id = self.by_norm[conc]
            else:
                cur_id = self._append(
                    {
                        "fact": node.conclusion.strip(),
                        "source": "theorem",
                        "node_id": node.node_id,
                        "premise_step_ids": ids,
                    },
                    conc,
                )
            cur = conc
        return cur_id, []

    def derivation(self, goal: str) -> dict[str, Any]:
        return {"conclusion": goal.strip(), "steps": self.steps}


def _chain_missing(b_state: dict[str, Any], derivable: set[str], node_by_id: dict[str, TheoremNode]) -> list[str]:
    """反向链条上不可推出的兄弟前提（`b_state` 自身视为已给出）。"""
    cur = b_state["norm"]
    missing: list[str] = []
    for nid in b_state["path"]:
        node = node_by_id.get(nid)
        if node is None:
            return [f"<unknown node {nid}>"]
        for p_raw in node.premises:
            p = _norm_fact(p_raw)
            if p != cur and p not in derivable:
                missing.append(p_raw)
        cur = _norm_fact(node.conclusion)
    return missing


def _infer_drop_metadata(
    f_state: dict[str, Any],
    b_state: dict[str, Any],
    goal_norm: str,
    node_by_id: dict[str, TheoremNode],
    goal: str = "",
) -> dict[str, Any]:
    """为桥接 `f => b` 生成降难元数据。

    硬规则：反向零拆解（`b` 归一化后仍是原目标 G）时，无论正向推进了多少步，
    一律返回空降难元数据并标记 `v4_trivial_bridge = True`——正向多走几步不构成降难。
    仅当反向已经借图谱定理把 G 拆成不同于 G 的子目标 `b` 时，才附带由反向定理链
    构成、可被 V4 逐条复核的 `difficulty_drop_evidence`。
    """
    empty = {
        "difficulty_drop_kind": "",
        "difficulty_drop_mechanism": "",
        "difficulty_drop_evidence": None,
        "v4_trivial_bridge": True,
    }
    if (
        b_state["norm"] == goal_norm
        or b_state["steps"] == 0
        or not b_state["path"]
        or statement_contains_goal(b_state["fact"], goal)
    ):
        return empty
    steps: list[dict[str, Any]] = []
    for nid in b_state["path"]:
        node = node_by_id.get(nid)
        if node is None:
            return empty
        steps.append({"node_id": node.node_id, "premises": list(node.premises), "conclusion": node.conclusion})

    # 类别标签仅作描述；放行与否由 V4 对证据链的结构化复核决定，而非关键词。
    b_text = b_state["fact"].lower()
    if "exceptional" in b_text or "almost all" in b_text or "density" in b_text:
        kind = "exceptional_set_shrunk"
    elif "bilinear" in b_text or "dispersion" in b_text or "type_ii" in b_text:
        kind = "dimension_reduced"
    elif "shift" in b_text or "minor_arc" in b_text or "local" in b_text:
        kind = "shift_localized"
    elif "parity" in b_text or "sign" in b_text or "trace" in b_text:
        kind = "parity_eliminated"
    else:
        kind = "classical_tool_reducible"
    mechanism = (
        f"反向经 {len(steps)} 条图谱定理（{', '.join(s['node_id'] for s in steps)}）把原目标拆为子目标 "
        f"{b_state['fact']}；正向已推进 {f_state['steps']} 步，桥接缺口为 {f_state['fact']} ⇒ {b_state['fact']}"
    )
    evidence = build_drop_evidence(kind=kind, reduced_subgoal=b_state["fact"], reduction_steps=steps)
    return {
        "difficulty_drop_kind": kind,
        "difficulty_drop_mechanism": mechanism,
        "difficulty_drop_evidence": evidence,
        "v4_trivial_bridge": False,
    }


def rank_routes(
    routes: list[dict[str, Any]],
    *,
    known_barrier_tokens: set[str] | None = None,
    goal: str | None = None,
    w_cost: float = 0.35,
    w_assumption: float = 0.40,
    w_novelty: float = 0.25,
) -> list[dict[str, Any]]:
    """按 验证成本 / 假设强度 / 结构新颖性 三维确定性综合打分排序（分数越高越优先）。

    给定 `goal` 时，所有“未闭合且桥接右侧归一化后等价于原目标 G”的候选一律强制
    `v4_trivial_bridge = True`、施加惩罚，且不得计入 `has_nontrivial_bridge`。
    """
    goal_text = goal or ""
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

        item = dict(r)
        lemma = r.get("bridge_lemma") or {}
        rhs_goal_equiv = bool(
            goal_text.strip()
            and not r.get("closed")
            and lemma
            and any(
                text.strip() and statement_contains_goal(text, goal_text)
                for text in (str(lemma.get("conclusion") or ""), str(lemma.get("statement") or ""))
            )
        )
        item["bridge_rhs_goal_equivalent"] = rhs_goal_equiv
        if rhs_goal_equiv and not item.get("v4_trivial_bridge"):
            item["v4_trivial_bridge"] = True
            item["v4_reasons"] = list(item.get("v4_reasons", [])) + [
                f"{lemma.get('id', 'bridge')}: [unreduced_forward_chain_to_goal] rank_routes 复核：未闭合桥接右侧等价于原目标 G"
            ]
            item["v4_reason_codes"] = v4_reason_codes(item["v4_reasons"])
        closed_bonus = 0.5 if r.get("closed") else 0.0
        trivial_penalty = 2.0 if item.get("v4_trivial_bridge") else 0.0
        goal_equiv_penalty = 1.0 if rhs_goal_equiv else 0.0
        equiv_penalty = EQUIVALENCE_STEP_PENALTY if item.get("uses_equivalence_steps") else 0.0
        v5_penalty = V5_UNALIGNED_PENALTY if item.get("cross_slot_unaligned") else 0.0
        composite = (
            w_cost * cost_score
            + w_assumption * assump_score
            + w_novelty * novelty_score
            + closed_bonus
            - trivial_penalty
            - goal_equiv_penalty
            - equiv_penalty
            - v5_penalty
        )
        item["score_breakdown"] = {
            "cost_score": round(cost_score, 6),
            "assumption_score": round(assump_score, 6),
            "novelty_score": round(novelty_score, 6),
            "closed_bonus": round(closed_bonus, 6),
            "trivial_penalty": round(trivial_penalty, 6),
            "goal_equivalent_bridge_penalty": round(goal_equiv_penalty, 6),
            "equivalence_step_penalty": round(equiv_penalty, 6),
            "v5_cross_slot_penalty": round(v5_penalty, 6),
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
        # #26 M3 复审 P2-3：除 trivial_bridge_rejected（来自 V4 结构化判定）外，原因码由前沿/目标文本的
        # 关键词匹配得出，是文本分类启发式，不是验证结论；下游不得据此判定“已识别障碍”。
        "reason_code_method": "keyword_text_heuristic",
        "reason_codes_verified": False,
        "blocked_features": blocked_features,
        "forward_frontier_size": len(forward_frontier),
        "backward_frontier_size": len(backward_frontier),
        "suggested_next_weights": {
            "backward_depth_delta": 1 if len(backward_frontier) <= len(forward_frontier) else 0,
            "forward_depth_delta": 1 if len(forward_frontier) < len(backward_frontier) else 0,
            "prefer_sign_preserving": "phase_cancellation_gap" in reason_codes or "selberg_parity_wall" in reason_codes,
        },
    }


def discover_routes(**kwargs: Any) -> dict[str, Any]:
    """执行双向组合搜索（见 `_discover_routes`）。整个调用内的结构判定（弱化降级、V4 加强版判定）
    共享一个访问步数预算；耗尽时 fail-closed，相关桥接记 `structural_check_budget_exhausted`。"""
    with structural_check_scope(STRUCTURAL_CHECK_BUDGET_STEPS):
        return _discover_routes(**kwargs)


def _discover_routes(
    *,
    available_facts: list[str],
    goal: str,
    nodes: list[TheoremNode],
    max_depth: int = 3,
    max_bridges: int = 5,
    known_barrier_tokens: set[str] | None = None,
) -> dict[str, Any]:
    """执行双向组合搜索：输出闭合证明链、通过 V4 校验的非平凡桥接缺口与断点反馈。"""
    dups = duplicate_node_ids(nodes)
    if dups:
        raise ValueError(f"duplicate theorem node_id(s) in graph: {dups}")
    goal_norm = _norm_fact(goal)
    node_by_id = {n.node_id: n for n in nodes}
    relations = effective_relations(nodes)
    theorem_index = _theorem_index(nodes)
    fwd = forward_expand(available_facts, nodes, max_depth=max_depth)
    bwd = backward_expand(goal, nodes, max_depth=max_depth)
    closure = derive_closure(available_facts, nodes)
    derivable = set(closure)
    # 证据链中“其余前提”只能引用严格可推出的事实（已知事实或全部前提已满足的定理结论）。
    known_facts = [ent["fact"] for ent in closure.values()]

    def _route_from_derivation(kind_seed: dict[str, Any], derivation: dict[str, Any], meet_fact: str) -> dict[str, Any]:
        used = [s["node_id"] for s in derivation["steps"] if s["source"] == "theorem"]
        used_nodes = [node_by_id[n] for n in used]
        rid_seed = canonical_json_bytes({**kind_seed, "path": used})
        return {
            "route_id": f"rd-closed-{sha256_hex(rid_seed)[:10]}",
            "closed": True,
            "meet_fact": meet_fact,
            "path_node_ids": used,
            "assumptions": sorted({a for n in used_nodes for a in n.assumptions}),
            "slots": sorted({n.slot_id for n in used_nodes}),
            "tactics": sorted({n.tactic_tag for n in used_nodes}),
            "total_cost": round(sum(n.cost for n in used_nodes), 4),
            "bridge_lemma": None,
            "v4_trivial_bridge": False,
            "v4_reasons": [],
            "v4_reason_codes": [],
            "derivation": derivation,
        }

    closed_routes: list[dict[str, Any]] = []
    rejected_meets: list[dict[str, Any]] = []
    seen_paths: set[tuple[str, ...]] = set()
    # 1. 寻找正/反向前沿交汇节点；交汇点须通过严格 AND 推导（反向链条上全部兄弟前提可推出）才算闭合。
    for norm_key in sorted(set(fwd.keys()) & set(bwd.keys())):
        fs = fwd[norm_key]
        bs = bwd[norm_key]
        if goal_norm not in derivable:
            rejected_meets.append(
                {"meet_fact": fs["fact"], "missing_premises": _chain_missing(bs, derivable, node_by_id)}
            )
            continue
        builder = _DerivationBuilder(closure, node_by_id)
        final_id, missing = builder.emit_chain(norm_key, bs["path"])
        if final_id is None or builder.steps[final_id]["source"] not in ("theorem", "available_fact"):
            rejected_meets.append({"meet_fact": fs["fact"], "missing_premises": missing})
            continue
        if _norm_fact(builder.steps[final_id]["fact"]) != goal_norm:
            rejected_meets.append({"meet_fact": fs["fact"], "missing_premises": ["<chain does not end at goal>"]})
            continue
        route = _route_from_derivation({"kind": "closed", "meet": norm_key}, builder.derivation(goal), fs["fact"])
        key = tuple(sorted(route["path_node_ids"]))
        if key in seen_paths:
            continue
        seen_paths.add(key)
        closed_routes.append(route)
    if goal_norm in derivable and not closed_routes:
        # 搜索深度/状态上限内未能经交汇重建时，直接给出不动点推导（仍是严格 AND 推导）。
        builder = _DerivationBuilder(closure, node_by_id)
        builder.emit(goal_norm)
        closed_routes.append(_route_from_derivation({"kind": "closed_fixpoint"}, builder.derivation(goal), goal.strip()))
    # 1b. 每条闭合路线都交给独立验真器（双重判等）复核；搜索与验真不一致时 fail-closed（不计闭合）。
    verified_closed: list[dict[str, Any]] = []
    for route in closed_routes:
        check = verify_derivation(route["derivation"], goal=goal, available_facts=available_facts, nodes=nodes)
        if check["ok"]:
            verified_closed.append(route)
        else:
            rejected_meets.append(
                {"meet_fact": route["meet_fact"], "missing_premises": [], "verifier_errors": check["errors"]}
            )
    closed_routes = verified_closed
    # 1c. 闭合路线同样做 V5 跨槽复核（只打标与惩罚，不改变推导结论）。
    closed_routes = [_attach_v5(r, _v5_route_checks(r["path_node_ids"], node_by_id)) for r in closed_routes]

    # 2. 若未直接闭合，在正/反向前沿中合成有实质推进的桥接引理并运行 V4 反退化校验。
    bridge_routes: list[dict[str, Any]] = []
    if not closed_routes:
        scored_pairs: list[tuple[int, int, float, dict[str, Any], dict[str, Any]]] = []
        for fk, fs in fwd.items():
            for bk, bs in bwd.items():
                if fk == bk:
                    continue
                # 结构优先级（不读取任何隐藏答案）：补上该缺口即可让反向链条全部合取前提严格可推出者优先。
                # 注：#26 M3 复审 P0-1 移除了“悬空正向事实优先”键——它在抽样子图中会把被隐藏声明的
                # 前提暴露为唯一无消费者事实，构成答案结构泄漏。
                closes = 1 if bk != goal_norm and not _chain_missing(bs, derivable | {bk}, node_by_id) else 0
                progress = fs["steps"] + bs["steps"]
                # 计算轻量符号相似度，优先连接共享数学对象的推进前沿对。
                f_toks = set(re.findall(r"[a-z0-9_]+", fk))
                b_toks = set(re.findall(r"[a-z0-9_]+", bk))
                overlap = len(f_toks & b_toks) / max(len(f_toks | b_toks), 1)
                scored_pairs.append((-closes, -progress, -(overlap - 0.05 * (fs["cost"] + bs["cost"])), fs, bs))
        scored_pairs.sort(key=lambda t: (t[0], t[1], t[2], t[3]["norm"], t[4]["norm"]))

        for _, _, _, fs, bs in scored_pairs[: max_bridges * 2]:
            meta = _infer_drop_metadata(fs, bs, goal_norm, node_by_id, goal)
            stmt = f"{fs['fact']} => {bs['fact']}"
            lemma = {
                "id": f"L-bridge-{sha256_hex(stmt.encode('utf-8'))[:8]}",
                "statement": stmt,
                "premise": fs["fact"],
                "conclusion": bs["fact"],
                "forward_steps": fs["steps"],
                "backward_steps": bs["steps"],
                "difficulty_drop_kind": meta["difficulty_drop_kind"],
                "difficulty_drop_mechanism": meta["difficulty_drop_mechanism"],
                "difficulty_drop_evidence": meta["difficulty_drop_evidence"],
            }
            closes_if_proved = bool(
                bs["norm"] != goal_norm and not _chain_missing(bs, derivable | {bs["norm"]}, node_by_id)
            )
            # 索引由本函数从图谱节点自行生成（可信来源），走内部入口。
            audit = audit_bridge_lemmas_trusted_index(
                goal_statement=goal,
                bridge_lemmas=[lemma],
                theorem_index=theorem_index,
                known_facts=known_facts,
            )
            v4_hit = any(a["trivial"] for a in audit)
            reasons = [r for a in audit for r in a["reasons"]]
            trivial = bool(meta["v4_trivial_bridge"] or v4_hit)
            path_ids = []
            for nid in fs["path"] + bs["path"]:
                if nid not in path_ids:
                    path_ids.append(nid)
            rid_seed = canonical_json_bytes({"kind": "bridge", "stmt": stmt, "path": path_ids})
            bridge_routes.append(
                _attach_v5(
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
                    "v4_reason_codes": v4_reason_codes(reasons),
                    "bridge_closes_goal_if_proved": closes_if_proved,
                },
                _v5_route_checks(
                    path_ids,
                    node_by_id,
                    bridge_endpoints=(
                        fs["path"][-1] if fs["path"] else None,
                        bs["path"][0] if bs["path"] else None,
                    ),
                ),
                )
            )
            if len(bridge_routes) >= max_bridges:
                break

    for r in closed_routes + bridge_routes:
        r["uses_equivalence_steps"] = any(relations.get(n) in EQUIVALENCE_RELATIONS for n in r["path_node_ids"])
    all_routes = rank_routes(
        closed_routes + bridge_routes,
        known_barrier_tokens=known_barrier_tokens,
        goal=goal,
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
        "has_nontrivial_bridge": any(
            (not r["closed"])
            and (not r["v4_trivial_bridge"])
            and (not r.get("bridge_rhs_goal_equivalent"))
            and (not r.get("v5_blocked"))
            for r in all_routes
        ),
        "has_v5_blocked_route": any(r.get("v5_blocked") for r in all_routes),
        "forward_frontier_size": len(fwd),
        "backward_frontier_size": len(bwd),
        "derivable_fact_count": len(closure),
        "rejected_meets": rejected_meets,
        "routes": all_routes,
        "disconnect_feedback": feedback,
    }

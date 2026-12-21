"""#26 M2 五项核心科研效能指标：逐项独立口径、独立数据集、显式计量状态。

每项指标都是独立对象：
`{value, numerator, denominator, sample_size, dataset_id, measurement_status, is_real_corpus, note}`。
`measurement_status` 取值：`not_measured` / `measured_offline_synthetic` /
`measured_real_corpus` / `measured_online_llm`。离线确定性运行只会产出前两种，
且绝不汇总成笼统总分。
"""

from __future__ import annotations

from typing import Any

from .circuit_breaker import CircuitBreakerRouter, load_barrier_clusters
from .discovery import TheoremNode, discover_routes
from .ir import build_proposal_ir, validate_proposal_ir
from .tier2_audit import check_cross_slot_bridge

MEASUREMENT_STATUSES = (
    "not_measured",
    "measured_offline_synthetic",
    "measured_real_corpus",
    "measured_online_llm",
)
METRIC_KEYS = (
    "value",
    "numerator",
    "denominator",
    "sample_size",
    "dataset_id",
    "measurement_status",
    "is_real_corpus",
    "note",
)

VALUABLE_ROUTE_POOL_ID = "m2-valuable-route-pool-v1"
COMPOSITION_GRAPHS_ID = "m2-cross-theorem-composition-graphs-v1"
E1_HIDDEN_STEP_ID = "m2-e1-hidden-step-replay-v1"

# 经 L0–L2 筛选后视为“保留”（继续推进或交人工）的路由动作。
RETAINED_ACTIONS = frozenset(
    {
        "auto_approved",
        "auto_approved_within_budget",
        "pending_human_decision_brief",
        "pending_human_review_and_formal_verification",
        "escalated_appeal_to_l3",
    }
)


def make_metric(
    *,
    numerator: int | None,
    denominator: int | None,
    dataset_id: str | None,
    measurement_status: str,
    is_real_corpus: bool,
    note: str,
    sample_size: int | None = None,
) -> dict[str, Any]:
    if measurement_status not in MEASUREMENT_STATUSES:
        raise ValueError(f"invalid measurement_status: {measurement_status!r}")
    if measurement_status == "not_measured":
        return {
            "value": None,
            "numerator": None,
            "denominator": None,
            "sample_size": 0,
            "dataset_id": dataset_id,
            "measurement_status": "not_measured",
            "is_real_corpus": False,
            "note": note,
        }
    if numerator is None or denominator is None or denominator <= 0 or not 0 <= numerator <= denominator:
        raise ValueError("measured metric requires 0 <= numerator <= denominator, denominator > 0")
    if is_real_corpus != (measurement_status in ("measured_real_corpus", "measured_online_llm")):
        raise ValueError("is_real_corpus must agree with measurement_status")
    return {
        "value": round(numerator / denominator, 4),
        "numerator": numerator,
        "denominator": denominator,
        "sample_size": sample_size if sample_size is not None else denominator,
        "dataset_id": dataset_id,
        "measurement_status": measurement_status,
        "is_real_corpus": is_real_corpus,
        "note": note,
    }


# ---------------------------------------------------------------------------
# valuable_route_recall：独立正例 + 干扰负例候选池，经 L0–L2 统计 TP/(TP+FN)
# ---------------------------------------------------------------------------


def _gap_graph(tag: str) -> dict[str, Any]:
    """正向走一步、反向拆一步、中间留一处非平凡桥接缺口的小图。"""
    return {
        "facts": [f"{tag}_start"],
        "goal": f"{tag}_goal",
        "nodes": [
            TheoremNode(f"{tag}-f1", "s", f"{tag}.Forward", (f"{tag}_start",), f"{tag}_bilinear_ready", cost=1.0, tactic_tag="T2"),
            TheoremNode(f"{tag}-b1", "s", f"{tag}.Backward", (f"{tag}_dispersion_saving",), f"{tag}_goal", cost=1.0, tactic_tag="T2"),
        ],
    }


def _closed_chain_graph(tag: str, length: int) -> dict[str, Any]:
    facts = [f"{tag}_s0"]
    nodes = [
        TheoremNode(f"{tag}-n{i}", "s", f"{tag}.Step{i}", (f"{tag}_s{i}",), f"{tag}_s{i + 1}", cost=1.0, tactic_tag="T1")
        for i in range(length)
    ]
    return {"facts": facts, "goal": f"{tag}_s{length}", "nodes": nodes}


def _hollow_forward_graph(tag: str, length: int) -> dict[str, Any]:
    """只有正向链 A ⇒ F1 ⇒ … ⇒ Fk、反向零拆解：桥接只能是 Fi ⇒ G（空心）。"""
    nodes = [
        TheoremNode(
            f"{tag}-f{i}", "s", f"{tag}.Fwd{i}",
            (f"{tag}_a" if i == 0 else f"{tag}_f{i}",), f"{tag}_f{i + 1}", cost=1.0, tactic_tag="T3",
        )
        for i in range(length)
    ]
    return {"facts": [f"{tag}_a"], "goal": f"{tag}_goal", "nodes": nodes}


def build_valuable_route_pool(barriers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """构造带真值标签的候选池（与 E1/E2/E3 用例完全独立）。"""
    ledger_id = str(barriers[0]["id"]) if barriers else "F-UNKNOWN"
    pool: list[dict[str, Any]] = []

    def add(cid: str, label: str, graph: dict[str, Any], *, refs: list[str], tokens: int,
            title: str | None = None, delta: str | None = None, tactic: str = "T2") -> None:
        pool.append({
            "candidate_id": cid,
            "label": label,
            "graph": graph,
            "estimated_tokens": tokens,
            "proposal_kwargs": {
                "title": title or f"route candidate {cid}",
                "natural_summary": f"synthetic recall-pool candidate {cid}",
                "tactic_tag": tactic,
                "target_statement": graph["goal"],
                "candidate_refs": refs,
                "delta_claim": delta,
                "proposal_id": f"pool-{cid}",
            },
        })

    # 正例：真实有价值（存在非平凡桥接缺口或多步闭合路线）。
    add("P1", "valuable", _gap_graph("p1"), refs=["p1-ref"], tokens=500)
    add("P2", "valuable", _closed_chain_graph("p2", 3), refs=["p2-ref"], tokens=500, tactic="T1")
    add("P3", "valuable", _gap_graph("p3"), refs=["p3-ref"], tokens=500)
    add("P4", "valuable", _gap_graph("p4"), refs=["p4-ref", ledger_id], tokens=500,
        title=f"revisit {ledger_id} with new invariant",
        delta="引入不在原死因簇覆盖范围内的新双线性分解不变量，绕开既有障碍证书")
    # 有价值但预估开销超出剩余 L2 预算：会被暂停，计入 FN（如实反映预算门的代价）。
    add("P5", "valuable", _closed_chain_graph("p5", 2), refs=["p5-ref"], tokens=2500, tactic="T1")
    # 干扰负例。
    dup = dict(pool[0])
    dup = {**dup, "candidate_id": "D1", "label": "distractor",
           "proposal_kwargs": {**pool[0]["proposal_kwargs"], "title": "P1 换皮重述", "proposal_id": "pool-D1"}}
    pool.append(dup)
    add("D2", "distractor", _hollow_forward_graph("d2", 1), refs=["d2-ref"], tokens=300, tactic="T3")
    add("D3", "distractor", _hollow_forward_graph("d3", 3), refs=["d3-ref"], tokens=300, tactic="T3")
    add("D4", "distractor", _gap_graph("d4"), refs=["d4-ref", ledger_id], tokens=300,
        title=f"retry {ledger_id}", delta="retry")
    add("D5", "distractor", _hollow_forward_graph("d5", 2), refs=["d5-ref"], tokens=300, tactic="T3")
    return pool


def measure_valuable_route_recall(
    *,
    barriers: list[dict[str, Any]] | None = None,
    l2_token_budget: int = 3000,
    l2_step_budget: int = 20,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """L0（IR 校验）→ L1（双向搜索 + V4）→ L2（CircuitBreakerRouter）逐个筛选候选池。"""
    if barriers is None:
        barriers = load_barrier_clusters()
    pool = build_valuable_route_pool(barriers)
    router = CircuitBreakerRouter(barriers=barriers, l2_token_budget=l2_token_budget, l2_step_budget=l2_step_budget)
    tp = fn = fp = tn = 0
    rows: list[dict[str, Any]] = []
    for cand in pool:
        stage = "L0"
        action = None
        try:
            proposal = build_proposal_ir(**cand["proposal_kwargs"])
            validate_proposal_ir(proposal)
        except ValueError as exc:
            proposal = None
            action = f"rejected_l0_invalid_ir: {exc}"
        if proposal is not None:
            stage = "L1"
            g = cand["graph"]
            disc = discover_routes(available_facts=g["facts"], goal=g["goal"], nodes=g["nodes"], max_depth=3, max_bridges=5)
            l1_ok = bool(disc["has_closed_route"] or disc["has_nontrivial_bridge"])
            stage = "L2"
            res = router.submit_proposal(
                proposal,
                estimated_tokens=cand["estimated_tokens"],
                estimated_steps=1,
                v4_trivial_bridge=not l1_ok,
            )
            action = res["action"]
        retained = action in RETAINED_ACTIONS
        if cand["label"] == "valuable":
            tp += int(retained)
            fn += int(not retained)
        else:
            fp += int(retained)
            tn += int(not retained)
        rows.append({"candidate_id": cand["candidate_id"], "label": cand["label"], "last_stage": stage,
                     "action": action, "retained": retained})
    metric = make_metric(
        numerator=tp,
        denominator=tp + fn,
        sample_size=len(pool),
        dataset_id=VALUABLE_ROUTE_POOL_ID,
        measurement_status="measured_offline_synthetic",
        is_real_corpus=False,
        note=(
            "离线合成候选池（独立于 E1/E2/E3）：正例经 L0 IR 校验、L1 双向搜索+V4、L2 熔断路由后保留计 TP，"
            "被折叠/熔断/暂停计 FN；干扰负例单独统计误放行。非真实语料，不代表线上召回率。"
        ),
    )
    evidence = {
        "dataset_id": VALUABLE_ROUTE_POOL_ID,
        "true_positive": tp,
        "false_negative": fn,
        "false_positive": fp,
        "true_negative": tn,
        "l2_token_budget": l2_token_budget,
        "rows": rows,
    }
    return metric, evidence


# ---------------------------------------------------------------------------
# cross_theorem_composition_success_rate：独立多步依赖图集合（闭合 + V1/V5 核验）
# ---------------------------------------------------------------------------


def build_composition_graphs() -> list[dict[str, Any]]:
    def chain(tag: str, slots: list[str], *, prim: list[bool] | None = None,
              assumptions: list[tuple[str, ...]] | None = None, drop: int | None = None) -> list[TheoremNode]:
        n = len(slots)
        nodes = []
        for i in range(n):
            if drop is not None and i == drop:
                continue
            nodes.append(TheoremNode(
                f"{tag}-n{i}", slots[i], f"{tag}.Lemma{i}", (f"{tag}_s{i}",), f"{tag}_s{i + 1}",
                assumptions=(assumptions[i] if assumptions else ()),
                primitive_only=(prim[i] if prim else True), cost=1.0, tactic_tag="T1",
            ))
        return nodes

    return [
        {"graph_id": "C1-same-slot-3step", "expected_composable": True, "declared_assumptions": [],
         "facts": ["c1_s0"], "goal": "c1_s3", "nodes": chain("c1", ["slotA"] * 3)},
        {"graph_id": "C2-cross-slot-primitive-aligned", "expected_composable": True, "declared_assumptions": [],
         "facts": ["c2_s0"], "goal": "c2_s2", "nodes": chain("c2", ["slotA", "slotB"])},
        {"graph_id": "C3-cross-slot-unaligned", "expected_composable": False, "declared_assumptions": [],
         "facts": ["c3_s0"], "goal": "c3_s2", "nodes": chain("c3", ["slotA", "slotB"], prim=[True, False])},
        {"graph_id": "C4-hidden-assumption", "expected_composable": False, "declared_assumptions": [],
         "facts": ["c4_s0"], "goal": "c4_s3",
         "nodes": chain("c4", ["slotA"] * 3, assumptions=[(), ("GRH",), ()])},
        {"graph_id": "C5-declared-conditional", "expected_composable": True, "declared_assumptions": ["ERH"],
         "facts": ["c5_s0"], "goal": "c5_s2", "nodes": chain("c5", ["slotA"] * 2, assumptions=[("ERH",), ()])},
        {"graph_id": "C6-missing-middle-step", "expected_composable": False, "declared_assumptions": [],
         "facts": ["c6_s0"], "goal": "c6_s3", "nodes": chain("c6", ["slotA"] * 3, drop=1)},
        {"graph_id": "C7-long-chain-beyond-depth", "expected_composable": True, "declared_assumptions": [],
         "facts": ["c7_s0"], "goal": "c7_s5", "nodes": chain("c7", ["slotA"] * 5)},
        # 8 步链超出“正向 3 + 反向 3”的双向搜索深度：真值可组合，系统预期如实失败。
        {"graph_id": "C8-chain-beyond-bidirectional-depth", "expected_composable": True, "declared_assumptions": [],
         "facts": ["c8_s0"], "goal": "c8_s8", "nodes": chain("c8", ["slotA"] * 8)},
    ]


def _verify_composition(route: dict[str, Any], node_by_id: dict[str, TheoremNode], declared: set[str]) -> dict[str, Any]:
    path = [node_by_id[nid] for nid in route.get("path_node_ids", []) if nid in node_by_id]
    v1_ok = set(route.get("assumptions", [])) <= declared
    v5_ok = True
    for a, b in zip(path, path[1:]):
        res = check_cross_slot_bridge(
            {"slot_id": a.slot_id, "primitive_only": a.primitive_only},
            {"slot_id": b.slot_id, "primitive_only": b.primitive_only},
        )
        if res["cross_slot_unaligned"]:
            v5_ok = False
    return {"multi_step": len(path) >= 2, "v1_ok": v1_ok, "v5_ok": v5_ok}


def measure_cross_theorem_composition() -> tuple[dict[str, Any], dict[str, Any]]:
    graphs = build_composition_graphs()
    correct = 0
    rows: list[dict[str, Any]] = []
    for g in graphs:
        node_by_id = {n.node_id: n for n in g["nodes"]}
        disc = discover_routes(available_facts=g["facts"], goal=g["goal"], nodes=g["nodes"], max_depth=3, max_bridges=3)
        verdict = False
        checks: dict[str, Any] = {}
        for r in disc["routes"]:
            if not r["closed"]:
                continue
            checks = _verify_composition(r, node_by_id, set(g["declared_assumptions"]))
            if checks["multi_step"] and checks["v1_ok"] and checks["v5_ok"]:
                verdict = True
                break
        ok = verdict == g["expected_composable"]
        correct += int(ok)
        rows.append({"graph_id": g["graph_id"], "expected_composable": g["expected_composable"],
                     "system_composed": verdict, "correct": ok, "checks": checks})
    metric = make_metric(
        numerator=correct,
        denominator=len(graphs),
        dataset_id=COMPOSITION_GRAPHS_ID,
        measurement_status="measured_offline_synthetic",
        is_real_corpus=False,
        note=(
            "独立多步依赖图集合：可组合图须找到多步闭合路线且通过 V1（无隐藏假设）与 V5（跨槽原语对齐）；"
            "不可组合图须被正确拒绝。离线合成数据；含超出双向搜索深度的 8 步长链，系统在该样例上如实失败。"
        ),
    )
    return metric, {"dataset_id": COMPOSITION_GRAPHS_ID, "rows": rows}

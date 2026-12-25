"""把报告渲染成简短的 Markdown 摘要。内容只取自报告本身，重跑即整体替换。"""

from __future__ import annotations

from typing import Any


def _codes(actual: dict[str, Any]) -> str:
    return "、".join(f"`{c}`" for c in actual["reason_codes"]) or "—"


def _missing(actual: dict[str, Any]) -> str:
    return "、".join(f"`{m['name']}`（{m['kind']}）" for m in actual["missing_items"]) or "—"


def _totals(t: dict[str, Any]) -> str:
    return f"共 {t['total']} 条：通过 {t['accepted']}，拒绝 {t['rejected']}，未知 {t['unknown']}"


def _reasons(t: dict[str, Any]) -> list[str]:
    return [f"- `{k}`：{v}" for k, v in t["by_first_reason"].items()]


def _recheck_scope(report: dict[str, Any]) -> list[str]:
    """固定源复核到底执行了哪些项。状态不是 `passed` 时明说它不是整体通过。"""
    r, cov = report["inputs"]["source_recheck"], report["source_recheck_coverage"]
    if r["status"] == "passed":
        verdict = "每一项都执行并通过。"
    elif r["status"] == "required_checks_passed":
        verdict = "**这不是整体通过**：必过项全过，但下面列出的项没有执行。"
    else:
        verdict = "**没有通过**。"
    unexecuted = [f"- 未执行 `{u['id']}`（`{u['status']}`）：{u['reason']}" for u in r["unexecuted_checks"]]
    if r["atlas_entries_binding"] == "not_run":
        atlas = ("`atlas_entries_binding` 在报告里记未执行：它要用 pm-atlas 重新索引，结果随运行环境而定，"
                 "由 `cli run` / `cli recheck` / `cli export-inputs` / `cli atlas-check` 逐次执行。"
                 "`cli run` 的结果写进 `run-status.json`，`cli export-inputs` 的写进 `inputs-manifest.json`，"
                 "`cli recheck` / `cli atlas-check` 的只在各自的输出里；"
                 "重新索引与记录不一致时，该次运行构造的回执全部为 `failed`"
                 "（含取自内核导出、自身不带图谱摘要的记录的回执），没有候选晋升；"
                 "有 pm-atlas 但重新索引没有跑成时记未执行并写明原因。")
    else:
        atlas = f"`atlas_entries_binding` 在本次运行里执行了，结果 `{r['atlas_entries_binding']}`。"
    return [
        "## 固定源复核的覆盖范围", "",
        f"公开样例的复核回执 `{r['receipt_sha256']}`，状态 `{r['status']}`。{verdict}", "",
        "- 已执行：" + ("、".join(f"`{c}`" for c in r["executed_checks"]) or "（无）"),
        *(unexecuted or ["- 未执行：（无）"]),
        *([f"- 不适用：{'、'.join(f'`{c}`' for c in r['not_applicable_checks'])}"] if r["not_applicable_checks"] else []),
        "",
        atlas, "",
        f"全部候选按复核状态计数：{'，'.join(f'`{k}` {v}' for k, v in cov['candidates_by_recheck_status'].items())}。"
        f"通过的 {cov['accepted']} 条里，{cov['accepted_on_recheck_with_unexecuted_checks']} 条建立在有未执行项的回执上，"
        f"{cov['accepted_on_fully_executed_recheck']} 条建立在每一项都执行了的回执上。", "",
    ]


def markdown(report: dict[str, Any]) -> str:
    cal, trace, masked = report["calibration"], report["pair_trace"], report["masked_positive"]
    planted, auto = masked["planted_positive"], masked["autonomous_search"]
    out = [
        "# INT-1（#59）多前提 E1 计分：结果摘要", "",
        f"报告摘要 `{report['report_sha256']}`，内核证据包 `{report['inputs']['kernel_evidence']['bundle_sha256']}`。",
        "本文件由 `python3 -m research.multi_premise.cli run` 生成，不记录运行方式；现场内核重跑还是读取已提交证据，",
        "见同目录输出的 `run-status.json` 与命令退出码。", "",
        "全部数字只描述计分路径的行为，不是盲测成绩，也不是任何真实增益。", "",
        *_recheck_scope(report),
        "## 一、Heath-Brown 两前提应用的校准", "",
        f"隐藏记录 `{cal['hidden']['declaration']}`，前提 {cal['hidden']['premise_names']}，默认题目目标 `{cal['hidden']['goal']}`。"
        f"{_totals(cal['totals'])}；与预期一致 {cal['totals']['expectations_met']}/{cal['totals']['total']}。", "",
        "题目目标一栏只在与默认目标不同时写出：去掉某条前提的来源，做法是换成少了那条假设的目标（结论不变）。", "",
        "| 候选 | 对照 | 题目目标 | 预期 | 实际 | 正式判据状态 | 原因码 | 缺项 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for r in cal["rows"]:
        a = r["actual"]
        goal = "默认" if r["task_goal"] == cal["hidden"]["goal"] else f"`{r['task_goal'].rsplit('.', 1)[-1]}`"
        out.append(f"| `{r['candidate_id']}` | {r['control']} | {goal} | {r['expected']['final_class']} | {a['final_class']}"
                   f"{'' if r['matches_expectation'] else '（与预期不符）'} | `{a['reconstruction_status']}` | {_codes(a)} | {_missing(a)} |")
    fa, pol = cal["mathematical_false_accept"], cal["policy_controls"]
    out += [
        "",
        f"数学误收：分母（证书证伪的倒置陈述）{fa['denominator_certified_invalid']}，误收 {fa['false_accepts']}"
        f"（{fa['measurement_status']}）。证书可证的倒置陈述单列：{fa['certified_true_listed_separately']}；"
        f"无证书记未知：{fa['uncertified_unknown']}。{fa['note']}",
        f"规则对照（隐藏来源、循环、错槽、自定义公理）{pol['total']} 条，被错误通过 {pol['wrongly_accepted']} 条。", "",
        "## 二、#49 遮蔽目标检索的 1 个支持配对", "",
        f"查询 `{trace['pair']['query_id']}`：目标 `{trace['pair']['goal']}`，被隐藏 `{trace['pair']['withheld']}`，"
        f"候选 `{trace['pair']['candidate']}`。是否闭合：**{'是' if trace['closes'] else '否'}**。", "",
        "| 读法 | 候选前提 | 候选结论 | 实际 | 正式判据状态 | 原因码 |", "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for r in trace["rows"]:
        a = r["actual"]
        premises = "；".join(f"`{p['text']}`" for p in r["premises"]) or "（无）"
        out.append(f"| {r['description']} | {premises} | `{r['conclusion']}` | {a['final_class']} | `{a['reconstruction_status']}` | {_codes(a)} |")
    diag = trace["diagnostic_only"]
    # 「不闭合」是不是单由数学决定的：按现有输入到不了通过时，把原因原样写出，免得被读成数学结论。
    reach = (f"按现有输入，到得了通过的读法：{'、'.join(f'`{c}`' for c, b in trace['recheck_blocks_promotion'].items() if not b)}。"
             if trace["accepted_reachable"] else f"**按构造到不了通过。** {trace['accepted_unreachable_because']}")
    out += [
        "",
        reach, "",
        "各读法在固定源复核一关被拦的原因码："
        + "；".join(f"`{c}`：{'、'.join(f'`{x}`' for x in b) or '（无）'}" for c, b in trace["recheck_blocks_promotion"].items()) + "。",
        "",
        f"诊断（不计分）：第三种读法若不设 V4 标志、并假定轨迹审计通过（这三种读法没有交轨迹审计），正式判据状态为 `{diag['iff_direction_status_if_v4_flag_were_off']}`。{diag['note']}", "",
        "## 三、遮蔽正例：预置候选与自主搜索分表", "",
        f"遮蔽下得到的正例：**{'有' if report['findings']['real_masked_positive_found'] else '没有'}**。", "",
        "### 表 1 预置候选（保管方照抄隐藏引理的陈述；补证都不是在遮蔽下取得的，不算遮蔽正例，也不算搜索成功）", "",
    ]
    k3 = planted["heath_brown_k3"]
    same, query = k3["scoring_inputs_compared_with"], k3["kernel_evidence_query"]
    same_inputs = "、".join(label for label, key in (("隐藏记录", "same_hidden"), ("补证条目", "same_evidence"), ("复核回执", "same_recheck"))
                           if same[key]) or "（无）"
    out += [
        f"- `{k3['candidate_id']}`：被隐藏的声明 `{k3['hidden_declaration']}`（{k3['hidden_arity']} 条前提），"
        f"结果 **{k3['actual']['final_class']}**（`{k3['actual']['reconstruction_status']}`），"
        f"计入搜索成功：{'是' if k3['actual']['counts_as_search_success'] else '否'}，"
        f"是否遮蔽正例：**{'是' if k3['is_masked_positive'] else '否'}**。",
        f"  它与校准行 `{same['candidate_id']}` 的评分输入逐项比较：{same_inputs}相同；"
        f"候选记录只有 {'、'.join(f'`{f}`' for f in same['candidate_fields_that_differ']) or '（无）'} 不同。",
        f"  补证是保管方一侧的查询 `{query['id']}`，遮蔽名单 {query['hidden']}，"
        f"{'是' if query['obtained_under_masking'] else '不是'}在遮蔽下取得的。"
        f"求解侧另有一条遮蔽查询 `{k3['solver_side_masked_query']['id']}`"
        f"（`{k3['solver_side_masked_query']['verdict']}:{k3['solver_side_masked_query']['reason']}`），不参与这一行的计分。",
        f"  材料来源：隐藏引理 {k3['material_origin']['hidden_lemma']}；目标 {k3['material_origin']['goal']}；"
        f"h_trunc 的来源 {k3['material_origin']['premise_source']}。",
        f"- #42 真实语料 23 条边逐条预置：{_totals(planted['corpus_23_cases']['totals'])}。",
        *["  " + line for line in _reasons(planted["corpus_23_cases"]["totals"])],
        f"  {planted['corpus_23_cases']['accepted_unreachable_because']}", "",
        "### 表 2 自主搜索（现有检索与生成器在遮蔽下实际给出的候选）", "",
        "| 来源 | 候选数 | 通过 | 拒绝 | 未知 | 搜索成功 | 按构造能否到达通过 |", "| :--- | ---: | ---: | ---: | ---: | ---: | :--- |",
    ]
    for label, key in (("k3 遮蔽目标检索（#49 同法）", "k3_masked_retrieval"), ("k3 桥接生成器 `discover_routes`", "k3_bridge_generator"),
                       ("支持配对所在用例的 #34 原始候选", "case_pair_e1_candidates")):
        t = auto[key]["totals"]
        # 到得了的表写不出“为什么到不了”；那时只写“能”，细节看报告里这张表自己的字段。
        reach = "能" if auto[key]["accepted_reachable"] else "不能（" + auto[key]["accepted_unreachable_because"] + "）"
        out.append(f"| {label} | {t['total']} | {t['accepted']} | {t['rejected']} | {t['unknown']} | {t['search_successes']} | {reach} |")
    t = auto["totals"]
    reachable = auto["accepted_reachable_tables"]
    out += [
        f"| 合计 | {t['total']} | {t['accepted']} | {t['rejected']} | {t['unknown']} | {t['search_successes']} | — |", "",
        ("三张子表都按构造到不了通过：合计的 0 是逐表原因的清点，不是对搜索能力的测量。" if not reachable
         else f"按构造到得了通过的子表：{'、'.join(f'`{k}`' for k in reachable)}。"), "",
        "产生候选的搜索轨迹的防泄漏审计（传给正式判据的 `trajectory_ok`）按候选计数："
        f"{'，'.join(f'`{k}` {v}' for k, v in auto['trajectory_audits'].items())}。", "",
        f"#49 的支持配对：{auto['case_pair_masked_retrieval']}", "",
        f"自主搜索是否找到正例：**{'是' if auto['autonomous_positive_found'] else '否'}**。阻塞：", "",
        *[f"- `{b['code']}`：{b['summary']}（{'；'.join(b['refs'])}）" for b in auto["blockers"]], "",
        "## 四、issue 验收项与未过项", "",
        "| 验收项 | 状态 | 说明 |", "| :--- | :--- | :--- |",
        *[f"| {x['item']} | {x['status']} | {x.get('finding', '—')} |" for x in report["issue_acceptance"]], "",
        "未过项：", "",
        *[f"- `{x['code']}`：{x['summary']}" for x in report["unmet_items"]], "",
        "## 五、校准自检（不是 issue 验收）", "",
        "下列各项只说明计分路径对校准对照的行为符合预期。全部勾上不表示 issue 的验收全过，未过项见上一节。", "",
        *[f"- [{'x' if v else ' '}] `{k}`" for k, v in report["calibration_checks"].items()], "",
        "## 六、限制", "", *[f"- {x}" for x in report["limits"]], "",
    ]
    return "\n".join(out)

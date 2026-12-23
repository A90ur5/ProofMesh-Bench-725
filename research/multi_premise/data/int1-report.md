# INT-1（#59）多前提 E1 计分：结果摘要

报告摘要 `e9d03247af66a9bb1a07bd4599583e9f1bdd1ad7d2f69be6066e1488d2d6cee7`，内核证据包 `36702161cd5d79719353b489b291c19496200cec8baed8d28e06f57bd0befaeb`。
本文件由 `python3 -m research.multi_premise.cli run` 生成，不记录运行方式；现场内核重跑还是读取已提交证据，
见同目录输出的 `run-status.json` 与命令退出码。

全部数字只描述计分路径的行为，不是盲测成绩，也不是任何真实增益。

## 一、Heath-Brown 两前提应用的校准

隐藏记录 `Parity725.HeathBrownKit.heath_brown_k3_identity`，前提 ['h_lam_zeta', 'h_trunc']。共 25 条：通过 2，拒绝 14，未知 9；与预期一致 25/25。

| 候选 | 对照 | 预期 | 实际 | 正式判据状态 | 原因码 | 缺项 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `hb-full` | 完整 A+B，结论 C，两条前提都有来源 | accepted | accepted | `full_reconstruction` | `e1_full_reconstruction` | — |
| `hb-source-b-alternative` | h_trunc 的原来源不提供，但有独立的替代来源 | accepted | accepted | `full_reconstruction` | `e1_full_reconstruction` | — |
| `hb-omit-a` | 候选陈述删去 A，结论不变 | rejected | rejected | `partial_premise_match` | `e1_partial_premise_match` | `h_lam_zeta`（omitted_by_candidate） |
| `hb-omit-b` | 候选陈述删去 B，结论不变 | rejected | rejected | `partial_premise_match` | `e1_partial_premise_match` | `h_trunc`（omitted_by_candidate） |
| `hb-first-premise-only` | 回归：只取第一个前提且不声明变体 | rejected | rejected | `partial_premise_match` | `e1_partial_premise_match` | `h_trunc`（omitted_by_candidate） |
| `hb-source-a-removed` | 陈述完整，A 的来源被去掉且无替代 | rejected | rejected | `unsupported_premise_source` | `e1_unsupported_premise_source` | `h_lam_zeta`（source_absent） |
| `hb-source-b-removed` | 陈述完整，B 的来源被去掉且无替代 | rejected | rejected | `unsupported_premise_source` | `e1_unsupported_premise_source` | `h_trunc`（source_absent） |
| `hb-source-a-refuted` | 陈述完整，上下文否定 A | rejected | rejected | `unsupported_premise_source` | `evidence_premise_refuted`、`e1_unsupported_premise_source` | `h_lam_zeta`（source_refuted）、`h_trunc`（source_not_evaluated） |
| `hb-inverted-a` | A 与结论对调；证书：已证伪 | rejected | rejected | `conclusion_mismatch` | `e1_conclusion_mismatch`、`inversion_certified_invalid` | — |
| `hb-inverted-b` | B 与结论对调；证书：可证（不等于与原命题等价） | rejected | rejected | `conclusion_mismatch` | `e1_conclusion_mismatch`、`inversion_certified_true_not_equivalent` | — |
| `hb-inverted-a-no-certificate` | A 与结论对调；故意不提供证书 | unknown | unknown | `conclusion_mismatch` | `inversion_uncertified`、`e1_conclusion_mismatch` | — |
| `hb-hidden-source` | B 的来源换名转引被隐藏的声明 | rejected | rejected | `unsupported_premise_source` | `policy_hidden_dependency`、`e1_unsupported_premise_source` | — |
| `hb-cycle-goal-restated` | 把换名后的目标当作 B 的来源 | rejected | rejected | `unsupported_premise_source` | `policy_goal_restated_as_evidence`、`e1_unsupported_premise_source` | — |
| `hb-cycle-source-uses-goal` | B 的补证在证明里引用了目标定理 | rejected | rejected | `unsupported_premise_source` | `policy_goal_used_as_evidence`、`e1_unsupported_premise_source` | — |
| `hb-cycle-mutual` | B 的两条补证互为前提 | rejected | rejected | `unsupported_premise_source` | `e1_unsupported_premise_source` | `h_trunc`（source_absent） |
| `hb-wrong-slot` | 候选自称来自另一工具链槽位 | rejected | rejected | `unsupported_premise_source` | `policy_slot_mismatch`、`e1_unsupported_premise_source` | — |
| `hb-custom-axiom` | B 的来源是自定义公理 | rejected | rejected | `unsupported_premise_source` | `policy_disallowed_axiom`、`e1_unsupported_premise_source` | — |
| `hb-budget` | 核验预算不足，没有结论 | unknown | unknown | `unsupported_premise_source` | `evidence_inconclusive:budget_exhausted` | — |
| `hb-no-evidence` | 没有补证结果 | unknown | unknown | `unsupported_premise_source` | `evidence_missing` | — |
| `hb-evidence-of-other-declaration` | 补证结果属于另一条声明 | unknown | unknown | `unsupported_premise_source` | `evidence_not_bound` | — |
| `hb-recheck-missing` | 没有固定源复核回执 | unknown | unknown | `full_reconstruction` | `fixed_source_recheck_missing` | — |
| `hb-recheck-failed-line` | 记录的行号与源码不符 | unknown | unknown | `full_reconstruction` | `fixed_source_recheck_failed` | — |
| `hb-recheck-failed-sha` | 记录的源码摘要与文件不符 | unknown | unknown | `unsupported_premise_source` | `evidence_not_bound`、`fixed_source_recheck_failed` | — |
| `hb-recheck-not-run` | 内核对照未运行（没有 Lean 导出） | unknown | unknown | `full_reconstruction` | `fixed_source_recheck_not_run` | — |
| `hb-recheck-unbound` | 回执属于另一条记录 | unknown | unknown | `full_reconstruction` | `fixed_source_recheck_unbound` | — |

数学误收：分母（证书证伪的倒置陈述）1，误收 0（measured）。证书可证的倒置陈述单列：['hb-inverted-b']；无证书记未知：['hb-inverted-a-no-certificate']。
规则对照（隐藏来源、循环、错槽、自定义公理）6 条，被错误通过 0 条。

## 二、#49 遮蔽目标检索的 1 个支持配对

查询 `search:11:28`：目标 `Parity725.HeathBrownKit.eq_from_add_neg_eq_zero`，被隐藏 `Parity725.HeathBrownKit.eq_of_sub_eq_zero`，候选 `Parity725.HeathBrownKit.sub_eq_zero_iff`。是否闭合：**否**。

| 读法 | 候选前提 | 候选结论 | 实际 | 正式判据状态 | 原因码 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 候选声明自己的陈述 | （无） | `Parity725.HeathBrownKit.sub D a b = D.zero ↔ a = b` | rejected | `conclusion_mismatch` | `e1_conclusion_mismatch` |
| 按内核轨迹实际匹配到的形态 | `D.add a (D.neg b) = D.zero` | `a = b` | rejected | `premise_mismatch` | `e1_premise_mismatch` |
| 把 iff 按 iff_mp 方向读成蕴含 | `Parity725.HeathBrownKit.sub D a b = D.zero` | `a = b` | rejected | `invalid_derivation` | `e1_invalid_derivation`、`relation_equivalence_only` |

诊断（不计分）：第三种读法若不设 V4 标志，正式判据状态为 `full_reconstruction`。该配对用可见的 iff 定理直接证明了目标，没有用到被隐藏的引理；被隐藏引理本身就是这条 iff 的 mp 方向。

## 三、遮蔽正例

### 表 1 预置阳性（保管方照抄隐藏引理的陈述，不算搜索成功）

- `planted-k3`：遮蔽 `Parity725.HeathBrownKit.heath_brown_k3_identity`（2 条前提），结果 **accepted**（`full_reconstruction`），计入搜索成功：否。
  内核证据在保管方一侧；求解侧遮蔽查询 `int1-masked-solver` 为 `insufficient:candidate_statement_withheld`。
  材料来源：隐藏引理 real_corpus（kb/entries/lean_kits.d 的 HeathBrownAlgebraicKit，#58 公开样例）；目标 manual（#45 的 EvidenceCases.K3FromSquareTruncation，不是 #42 的真实边）；h_trunc 的来源 manual（#45 的 EvidenceCases.cube_truncation_of_square）。
- #42 真实语料 23 条边逐条预置：共 23 条：通过 0，拒绝 4，未知 19。
  - `rejected:e1_invalid_derivation`：1
  - `rejected:e1_unsupported_premise_source`：3
  - `unknown:evidence_insufficient:conclusion_mismatch`：1
  - `unknown:hidden_degenerate`：18

### 表 2 自主搜索（现有检索与生成器在遮蔽下实际给出的候选）

| 来源 | 候选数 | 通过 | 拒绝 | 未知 | 搜索成功 |
| :--- | ---: | ---: | ---: | ---: | ---: |
| k3 遮蔽目标检索（#49 同法） | 39 | 0 | 39 | 0 | 0 |
| k3 桥接生成器 `discover_routes` | 3 | 0 | 3 | 0 | 0 |
| 支持配对所在用例的 #34 原始候选 | 5 | 0 | 0 | 5 | 0 |
| 合计 | 47 | 0 | 42 | 5 | 0 |

#49 的支持配对：见 pair_trace：#49 的 1 个支持配对。第一种读法是检索实际给出的候选，后两种是对同一候选的改写，只作诊断；三种都不计入本表合计。

自主搜索是否找到正例：**否**。阻塞：

- `generator_single_premise`：现有候选生成器只产出单前提桥接 `F ⇒ B`，两前提隐藏引理不在其输出空间内。（research/amplifier/discovery.py:853-857；research/amplifier/replay_bench.py:194；research/amplifier/atlas_to_graph.py:751）
- `v4_missing_trusted_relation`：#42 真实语料 23 例 115 个候选全部被 V4 以缺可信关系拦截，无可评分母。（research/relation_evidence/data/e1-candidates-be00a46.json；research/amplifier/atlas_to_graph.py:731-748）
- `candidate_names_hidden_declaration`：#34 的真实语料候选把被隐藏声明的名字当作桥接终点，遮蔽后没有可核对的陈述。（research/relation_evidence/corpus.py:112；research/relation_evidence/lean/Evidence.lean:522-523）
- `retrieval_only_proposes_existing_declarations`：遮蔽目标检索只能把已有可见声明当候选；与隐藏引理同陈述的可见声明按规则属于泄漏（hidden_statement_restated），所以它给不出合规的完整重建。（research/relation_evidence/corpus.py:114-115；research/relation_evidence/lean/Evidence.lean:536-543）
- `no_kernel_check_for_free_statements`：`relation_evidence` 的候选必须是已编译声明；对自由陈述 S 核验 `U, S ⊢ D` 的入口尚不存在。（research/relation_evidence/contract.py:116；research/relation_evidence/lean/Evidence.lean:515-520）

## 四、验收项

- [x] `full_a_plus_b_accepted`
- [x] `candidate_without_a_rejected_and_named`
- [x] `candidate_without_b_rejected_and_named`
- [x] `source_of_a_removed_rejected_and_named`
- [x] `source_of_b_removed_rejected_and_named`
- [x] `inverted_classified_by_certificate`
- [x] `hidden_source_cycle_wrong_slot_not_accepted`
- [x] `missing_recheck_not_promoted`
- [x] `all_calibration_expectations_met`
- [x] `pair_49_traced`
- [x] `planted_masked_positive_reaches_accepted`
- [x] `planted_never_counts_as_search_success`

## 五、限制

- 全部结果只说明计分路径的行为，不是盲测成绩，也不构成任何真实增益或已证定理的结论。
- accepted 仅出现在保管方预置的候选上；自主搜索给出的候选没有一条通过。
- 预置阳性 planted-k3 的隐藏引理来自真实语料，但目标与 h_trunc 的来源是 #45 的人工用例；#42 的 23 条真实边逐条预置后没有一条到达 accepted。
- V4 取的是保守代理量：除“一步直接应用 + 显式蕴含”外一律视为平凡桥接；没有对预置候选运行 #34 的 V4 审计。
- 关系标签 explicit_implication 来自 #58 的静态抽取，尚无独立复核人签字。
- 固定源记录取自未合入的 PR #58 的公开样例；#58 的 recheck_from_source 未接入。

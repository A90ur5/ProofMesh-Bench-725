# INT-1（#59）多前提 E1 计分：结果摘要

报告摘要 `b9b9c77b97faf4c697eafdd6d4851a5e7428e066a85433de89d88813e9274eac`，内核证据包 `a6675ceb8d4e31046717d20d7669d2bf638c043e94b57d8bcac9454465b25936`。
本文件由 `python3 -m research.multi_premise.cli run` 生成，不记录运行方式；现场内核重跑还是读取已提交证据，
见同目录输出的 `run-status.json` 与命令退出码。

全部数字只描述计分路径的行为，不是盲测成绩，也不是任何真实增益。

## 固定源复核的覆盖范围

公开样例的复核回执 `f8b017e1cdac7d59896bc519600e069b23299046d976003037e90746bff82942`，状态 `required_checks_passed`。**这不是整体通过**：必过项全过，但下面列出的项没有执行。

- 已执行：`slot_binding`、`source_file_sha256`、`slot_pin`、`declaration_header_line`、`kernel_declaration`、`kernel_premise_names`、`kernel_text_bridge`
- 未执行 `atlas_entries_binding`（`not_run`）：no pm-atlas re-index was supplied to this receipt; the command line executes it per run when pm-atlas is available and reports the result in its own output
- 未执行 `upstream_recheck_from_source`（`not_available`）：PR #58 未合入 dev，pm-atlas 尚无 --semantic-out

`atlas_entries_binding` 在报告里记未执行：它要用 pm-atlas 重新索引，结果随运行环境而定，由 `cli run` / `cli recheck` / `cli export-inputs` / `cli atlas-check` 逐次执行。`cli run` 的结果写进 `run-status.json`，`cli export-inputs` 的写进 `inputs-manifest.json`，`cli recheck` / `cli atlas-check` 的只在各自的输出里；重新索引与记录不一致时，该次运行构造的回执全部为 `failed`（含取自内核导出、自身不带图谱摘要的记录的回执），没有候选晋升；有 pm-atlas 但重新索引没有跑成时记未执行并写明原因。

全部候选按复核状态计数：`failed` 2，`missing` 6，`not_run` 1，`required_checks_passed` 47，`unbound` 44。通过的 3 条里，3 条建立在有未执行项的回执上，0 条建立在每一项都执行了的回执上。

## 一、Heath-Brown 两前提应用的校准

隐藏记录 `Parity725.HeathBrownKit.heath_brown_k3_identity`，前提 ['h_lam_zeta', 'h_trunc']，默认题目目标 `Parity725.EvidenceCases.K3FromSquareTruncation`。共 26 条：通过 2，拒绝 15，未知 9；与预期一致 26/26。

题目目标一栏只在与默认目标不同时写出：去掉某条前提的来源，做法是换成少了那条假设的目标（结论不变）。

| 候选 | 对照 | 题目目标 | 预期 | 实际 | 正式判据状态 | 原因码 | 缺项 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `hb-full` | 完整 A+B，结论 C，两条前提都有来源 | 默认 | accepted | accepted | `full_reconstruction` | `e1_full_reconstruction` | — |
| `hb-source-b-alternative` | h_trunc 的原来源不提供，但有独立的替代来源 | 默认 | accepted | accepted | `full_reconstruction` | `e1_full_reconstruction` | — |
| `hb-omit-a` | 候选陈述删去 A，结论不变 | 默认 | rejected | rejected | `partial_premise_match` | `e1_partial_premise_match` | `h_lam_zeta`（omitted_by_candidate） |
| `hb-omit-b` | 候选陈述删去 B，结论不变 | 默认 | rejected | rejected | `partial_premise_match` | `e1_partial_premise_match` | `h_trunc`（omitted_by_candidate） |
| `hb-first-premise-only` | 回归：只取第一个前提且不声明变体 | 默认 | rejected | rejected | `partial_premise_match` | `e1_partial_premise_match` | `h_trunc`（omitted_by_candidate） |
| `hb-source-a-removed` | 陈述完整，A 的来源被去掉且无替代（目标里没有这条假设） | `K3WithoutLamZeta` | rejected | rejected | `unsupported_premise_source` | `e1_unsupported_premise_source` | `h_lam_zeta`（source_absent） |
| `hb-source-b-removed` | 陈述完整，B 的来源被去掉且无替代 | 默认 | rejected | rejected | `unsupported_premise_source` | `e1_unsupported_premise_source` | `h_trunc`（source_absent） |
| `hb-source-a-refuted` | 陈述完整，上下文否定 A（目标假设 ¬A） | `K3LamZetaRefuted` | rejected | rejected | `unsupported_premise_source` | `evidence_premise_refuted`、`e1_unsupported_premise_source` | `h_lam_zeta`（source_refuted）、`h_trunc`（source_not_evaluated） |
| `hb-inverted-a` | A 与结论对调；证书：已证伪 | `K3Reversed` | rejected | rejected | `conclusion_mismatch` | `e1_conclusion_mismatch`、`inversion_certified_invalid` | — |
| `hb-inverted-b` | B 与结论对调；证书：可证（不等于与原命题等价） | `K3ReversedTrunc` | rejected | rejected | `conclusion_mismatch` | `e1_conclusion_mismatch`、`inversion_certified_true_not_equivalent` | — |
| `hb-inverted-a-no-certificate` | A 与结论对调；故意不提供证书 | `K3Reversed` | unknown | unknown | `conclusion_mismatch` | `inversion_uncertified`、`e1_conclusion_mismatch` | — |
| `hb-hidden-source-k3` | B 的来源在证明里引用了被隐藏的 k3 恒等式（评分入口按依赖闭包发现） | 默认 | rejected | rejected | `full_reconstruction` | `policy_hidden_dependency` | — |
| `hb-hidden-source` | B 的来源换名转引另一条被遮蔽的声明（核验器按遮蔽名单发现） | 默认 | rejected | rejected | `unsupported_premise_source` | `policy_hidden_dependency`、`e1_unsupported_premise_source` | — |
| `hb-cycle-goal-restated` | 把换名后的目标当作 B 的来源 | 默认 | rejected | rejected | `unsupported_premise_source` | `policy_goal_restated_as_evidence`、`e1_unsupported_premise_source` | — |
| `hb-cycle-source-uses-goal` | B 的补证在证明里引用了目标定理 | `goal_restated` | rejected | rejected | `unsupported_premise_source` | `policy_goal_used_as_evidence`、`e1_unsupported_premise_source` | — |
| `hb-cycle-mutual` | B 的两条补证互为前提 | 默认 | rejected | rejected | `unsupported_premise_source` | `e1_unsupported_premise_source` | `h_trunc`（source_absent） |
| `hb-wrong-slot` | 候选自称来自另一工具链槽位 | 默认 | rejected | rejected | `unsupported_premise_source` | `policy_slot_mismatch`、`e1_unsupported_premise_source` | — |
| `hb-custom-axiom` | B 的来源是自定义公理 | 默认 | rejected | rejected | `unsupported_premise_source` | `policy_disallowed_axiom`、`e1_unsupported_premise_source` | — |
| `hb-budget` | 核验预算不足，没有结论 | 默认 | unknown | unknown | `unsupported_premise_source` | `evidence_inconclusive:budget_exhausted` | — |
| `hb-no-evidence` | 没有补证结果 | 默认 | unknown | unknown | `unsupported_premise_source` | `evidence_missing` | — |
| `hb-evidence-of-other-declaration` | 补证结果属于另一条声明 | 默认 | unknown | unknown | `unsupported_premise_source` | `evidence_not_bound` | — |
| `hb-recheck-missing` | 没有固定源复核回执 | 默认 | unknown | unknown | `full_reconstruction` | `fixed_source_recheck_missing` | — |
| `hb-recheck-failed-line` | 记录的行号与源码不符 | 默认 | unknown | unknown | `full_reconstruction` | `fixed_source_recheck_failed` | — |
| `hb-recheck-failed-sha` | 记录的源码摘要与文件不符 | 默认 | unknown | unknown | `unsupported_premise_source` | `evidence_not_bound`、`fixed_source_recheck_failed` | — |
| `hb-recheck-not-run` | 内核对照未运行（没有 Lean 导出） | 默认 | unknown | unknown | `full_reconstruction` | `fixed_source_recheck_not_run` | — |
| `hb-recheck-unbound` | 回执属于另一条记录 | 默认 | unknown | unknown | `full_reconstruction` | `fixed_source_recheck_unbound` | — |

数学误收：分母（证书证伪的倒置陈述）1，误收 0（measured）。证书可证的倒置陈述单列：['hb-inverted-b']；无证书记未知：['hb-inverted-a-no-certificate']。只有证书证伪的倒置陈述进入数学误收分母；缺来源、循环、错槽属于规则对照，另行计数。这里的倒置陈述与隐藏引理的结论不同，在读取任何证据之前就因陈述不符被拒；这个数字记录的是分类与归属，不是对接受条件的压力测试。
规则对照（隐藏来源、循环、错槽、自定义公理）7 条，被错误通过 0 条。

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
  这种证据形态按构造到不了 accepted：#49 语料报告的行没有源码摘要固定（evidence_source_not_pinned），也没有来源声明的依赖闭包；记录取自内核导出，复核回执为 same_origin。所以 0/23 是逐行原因的清点，不是可达性测量。

### 表 2 自主搜索（现有检索与生成器在遮蔽下实际给出的候选）

| 来源 | 候选数 | 通过 | 拒绝 | 未知 | 搜索成功 | 按构造能否到达通过 |
| :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| k3 遮蔽目标检索（#49 同法） | 39 | 0 | 39 | 0 | 0 | 不能（候选是已有的可见声明。要通过，它的陈述须与被隐藏引理相同，而这按 #49 的规则属于泄漏（hidden_statement_restated）；回执也不是关于隐藏声明的。） |
| k3 桥接生成器 `discover_routes` | 3 | 0 | 3 | 0 | 0 | 能（候选是自由陈述，取证用保管方对隐藏声明的补证（k3-after-evidence）与同一份回执。生成器若给出与隐藏引理逐项相同的陈述（含前提名与顺序）即可通过并计入搜索成功；这条路径由测试用一条合成候选走通过，不是测量结果。） |
| 支持配对所在用例的 #34 原始候选 | 5 | 0 | 0 | 5 | 0 | 不能（候选只给出被隐藏声明的名字，没有陈述，正式判据不调用。） |
| 合计 | 47 | 0 | 42 | 5 | 0 | — |

#49 的支持配对：见 pair_trace：#49 的 1 个支持配对。第一种读法是检索实际给出的候选，后两种是对同一候选的改写，只作诊断；三种都不计入本表合计。

自主搜索是否找到正例：**否**。阻塞：

- `generator_single_premise`：现有候选生成器只产出单前提桥接 `F ⇒ B`，两前提隐藏引理不在其输出空间内。（research/amplifier/discovery.py:853-857；research/amplifier/replay_bench.py:194；research/amplifier/atlas_to_graph.py:751）
- `v4_missing_trusted_relation`：#42 真实语料 23 例 115 个候选全部被 V4 以缺可信关系拦截，无可评分母。（research/relation_evidence/data/e1-candidates-be00a46.json；research/amplifier/atlas_to_graph.py:731-748）
- `candidate_names_hidden_declaration`：#34 的真实语料候选把被隐藏声明的名字当作桥接终点，遮蔽后没有可核对的陈述。（research/relation_evidence/corpus.py:112；research/relation_evidence/lean/Evidence.lean:522-523）
- `retrieval_only_proposes_existing_declarations`：遮蔽目标检索只能把已有可见声明当候选；与隐藏引理同陈述的可见声明按规则属于泄漏（hidden_statement_restated），所以它给不出合规的完整重建。（research/relation_evidence/corpus.py:114-115；research/relation_evidence/lean/Evidence.lean:536-543）
- `no_kernel_check_for_free_statements`：`relation_evidence` 的候选必须是已编译声明；对自由陈述 S 核验 `U, S ⊢ D` 的入口尚不存在。（research/relation_evidence/contract.py:116；research/relation_evidence/lean/Evidence.lean:515-520）
- `free_statement_must_reuse_hidden_binder_names`：自由陈述候选只能借保管方对隐藏声明的补证取证，轨迹路径用的是隐藏声明的前提名；候选的前提名、顺序与文本须与隐藏记录逐项相同才可能晋升。现有生成器不给前提名（这里统一记作 bridge_premise）。（research/multi_premise/scoring.py；research/multi_premise/evidence.py）

## 四、issue 验收项与未过项

| 验收项 | 状态 | 说明 |
| :--- | :--- | :--- |
| 完整 A+B 能通过；分别去掉 A、B 且无替代来源，保留同一结论，正式计分拒绝并指出缺项 | met | — |
| 倒置题按独立证书分类；隐藏来源、循环和错槽分别拒绝或标未知；缺固定源复核不得晋升 | met | — |
| 追踪 #49 遮蔽目标检索的 1 个支持配对，报告是否闭合 | met | 不闭合 |
| 另给一条可重放的真实遮蔽正例经同一评分入口，预置阳性与自主搜索分表；未找到则记录阻塞 | partial | 预置阳性有 1 条到达 accepted，但不是纯真实语料；自主搜索未找到正例，已记录阻塞，没有用解除遮蔽代替 |

未过项：

- `pair_49_does_not_close`：#49 遮蔽目标检索的 1 个支持配对经正式计分不闭合（三种读法都未通过）。
- `no_autonomous_masked_positive`：自主搜索没有遮蔽正例：47 个候选 0 条通过，记为阻塞。
- `planted_positive_not_pure_real_corpus`：预置阳性 planted-k3 的目标与 h_trunc 的来源是 #45 的人工用例；#42 的 23 条真实边预置后 0 条到达 accepted。
- `depends_on_unmerged_pr58`：固定源记录取自未合入的 PR #58 的公开样例；#58 的 recheck_from_source 未接入，须以合入版本重新验收。
- `fixed_source_recheck_not_fully_executed`：报告里的固定源复核回执状态是 required_checks_passed，不是整体通过：这份回执未执行 atlas_entries_binding（not_run）、upstream_recheck_from_source（not_available）。3 条 accepted 里有 3 条建立在这样的回执上。某次运行是否另外执行了其中一项，见该次运行输出的 fixed_source_recheck。

## 五、校准自检（不是 issue 验收）

下列各项只说明计分路径对校准对照的行为符合预期。全部勾上不表示 issue 的验收全过，未过项见上一节。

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
- [x] `recheck_with_unexecuted_checks_never_reported_as_passed`

## 六、限制

- 全部结果只说明计分路径的行为，不是盲测成绩，也不构成任何真实增益或已证定理的结论。
- accepted 仅出现在保管方预置的候选上；自主搜索给出的候选没有一条通过。
- 预置阳性 planted-k3 的隐藏引理来自真实语料，但目标与 h_trunc 的来源是 #45 的人工用例；#42 的 23 条真实边逐条预置后没有一条到达 accepted。
- V4 取的是保守代理量：除“一步直接应用 + 显式蕴含”外一律不放行；没有对预置候选运行 #34 的 V4 审计。
- 隐藏记录、补证条目、复核回执与对照证书是保管方提供的受信输入，评分入口只核对自摘要与相互绑定，不重做核验。
- 记录取自内核导出时，复核回执的内核三项与记录同源（same_origin），不构成独立核对；这类回执仍可支持晋升。
- 关系标签 explicit_implication 来自 #58 的静态抽取，尚无独立复核人签字。
- 固定源记录取自未合入的 PR #58 的公开样例；#58 的 recheck_from_source 未接入。
- 固定源复核回执的状态 required_checks_passed 只覆盖七条必过项。报告里的回执不执行 atlas_entries_binding（要用 pm-atlas 重新索引，结果随运行环境而定，由命令行逐次执行，结果只在该次运行的输出里），upstream_recheck_from_source 在 dev 上不可用；accepted 都建立在这样的回执上。

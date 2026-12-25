# INT-1（#59）多前提 E1 计分：结果摘要

报告摘要 `f5a65b1d8448dec25af0d805b8d7fba9e1eabafaf6eafa6992846ee22ee324ae`，内核证据包 `a6675ceb8d4e31046717d20d7669d2bf638c043e94b57d8bcac9454465b25936`。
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

**按构造到不了通过。** 按现有输入，这条配对在本入口里按构造到不了 accepted，所以「不闭合」不是单由数学决定的。候选是带声明的可见声明，不是被隐藏的声明：它的回执是关于它自己那条声明的，绑定不到隐藏声明上，三种读法的复核状态都是 unbound（各自被拦的原因码见 recheck_blocks_promotion）；后两种读法还带变体标签，本来就不能晋升。此外三种读法的轨迹审计状态是 not_supplied，补证取自 #49 语料报告的一行，没有源码摘要固定。

各读法在固定源复核一关被拦的原因码：`pair-as-declared`：`fixed_source_recheck_unbound`；`pair-as-applied-in-trace`：`fixed_source_recheck_unbound`、`candidate_variant_not_fixed_source`、`candidate_premises_differ_from_fixed_source`；`pair-iff-direction`：`fixed_source_recheck_unbound`、`candidate_variant_not_fixed_source`、`candidate_premises_differ_from_fixed_source`。

诊断（不计分）：第三种读法若不设 V4 标志、并假定轨迹审计通过（这三种读法没有交轨迹审计），正式判据状态为 `full_reconstruction`。该配对用可见的 iff 定理直接证明了目标，没有用到被隐藏的引理；被隐藏引理本身就是这条 iff 的 mp 方向。

## 三、遮蔽正例：预置候选与自主搜索分表

遮蔽下得到的正例：**没有**。

### 表 1 预置候选（保管方照抄隐藏引理的陈述；补证都不是在遮蔽下取得的，不算遮蔽正例，也不算搜索成功）

- `planted-k3`：被隐藏的声明 `Parity725.HeathBrownKit.heath_brown_k3_identity`（2 条前提），结果 **accepted**（`full_reconstruction`），计入搜索成功：否，是否遮蔽正例：**否**。
  它与校准行 `hb-full` 的评分输入逐项比较：隐藏记录、补证条目、复核回执相同；候选记录只有 `candidate_id`、`generator`、`origin` 不同。
  补证是保管方一侧的查询 `k3-after-evidence`，遮蔽名单 []，不是在遮蔽下取得的。求解侧另有一条遮蔽查询 `int1-masked-solver`（`insufficient:candidate_statement_withheld`），不参与这一行的计分。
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
| k3 桥接生成器 `discover_routes` | 3 | 0 | 3 | 0 | 0 | 不能（生成器的 bridge_lemma 只有一个 premise 字段，这里包出来的自由陈述恒为单前提；被隐藏引理有 2 条前提，单前提陈述经正式判据只能是 partial_premise_match、premise_mismatch 或 conclusion_mismatch。所以这一行的 0 是按构造得到的，不是测量。自由陈述这条计分路径本身可达（与隐藏引理同陈述、带有效轨迹审计时通过），只由测试用合成候选走到过。） |
| 支持配对所在用例的 #34 原始候选 | 5 | 0 | 0 | 5 | 0 | 不能（候选只给出被隐藏声明的名字，没有陈述，正式判据不调用。） |
| 合计 | 47 | 0 | 42 | 5 | 0 | — |

三张子表都按构造到不了通过：合计的 0 是逐表原因的清点，不是对搜索能力的测量。

产生候选的搜索轨迹的防泄漏审计（传给正式判据的 `trajectory_ok`）按候选计数：`not_supplied` 44，`passed` 3。

#49 的支持配对：见 pair_trace：#49 的 1 个支持配对。第一种读法是检索实际给出的候选，后两种是对同一候选的改写，只作诊断；三种都不计入本表合计。

自主搜索是否找到正例：**否**。阻塞：

- `generator_single_premise`：现有候选生成器只产出单前提桥接 `F ⇒ B`，两前提隐藏引理不在其输出空间内。（research/amplifier/discovery.py:853-857；research/amplifier/replay_bench.py:194；research/amplifier/atlas_to_graph.py:751）
- `v4_missing_trusted_relation`：#42 真实语料 23 例 115 个候选全部被 V4 以缺可信关系拦截，无可评分母。（research/relation_evidence/data/e1-candidates-be00a46.json；research/amplifier/atlas_to_graph.py:731-748）
- `candidate_names_hidden_declaration`：#34 的真实语料候选把被隐藏声明的名字当作桥接终点，遮蔽后没有可核对的陈述。（research/relation_evidence/corpus.py:112；research/relation_evidence/lean/Evidence.lean:522-523）
- `retrieval_only_proposes_existing_declarations`：遮蔽目标检索只能把已有可见声明当候选；与隐藏引理同陈述的可见声明按规则属于泄漏（hidden_statement_restated），所以它给不出合规的完整重建。（research/relation_evidence/corpus.py:114-115；research/relation_evidence/lean/Evidence.lean:536-543）
- `no_kernel_check_for_free_statements`：`relation_evidence` 的候选必须是已编译声明；对自由陈述 S 核验 `U, S ⊢ D` 的入口尚不存在。（research/relation_evidence/contract.py:116；research/relation_evidence/lean/Evidence.lean:515-520）

## 四、issue 验收项与未过项

| 验收项 | 状态 | 说明 |
| :--- | :--- | :--- |
| 完整 A+B 能通过；分别去掉 A、B 且无替代来源，保留同一结论，正式计分拒绝并指出缺项 | met | — |
| 倒置题按独立证书分类；隐藏来源、循环和错槽分别拒绝或标未知；缺固定源复核不得晋升 | met | — |
| 追踪 #49 遮蔽目标检索的 1 个支持配对，报告是否闭合 | met | 不闭合；按现有输入在本入口里按构造也到不了 accepted（见 pair_trace.accepted_unreachable_because），这里的 met 只表示追踪并报告了 |
| 另给一条可重放的真实遮蔽正例经同一评分入口，预置阳性与自主搜索分表；未找到则记录阻塞 | not_met | 没有找到真实遮蔽正例，阻塞已记录。预置行 planted-k3 到达 accepted，但它与校准行 hb-full 是同一组评分输入、补证未设遮蔽、目标是人工用例，不算遮蔽正例；#42 的 23 条真实边预置后 0 条通过；自主搜索 47 个候选 0 条通过。预置与自主搜索已分表，没有拿未遮蔽的结果充当遮蔽正例 |

未过项：

- `pair_49_does_not_close`：#49 遮蔽目标检索的 1 个支持配对经正式计分不闭合（三种读法都未通过）。这个结果不是单由数学决定的：按现有输入，三种读法在本入口里按构造都到不了 accepted（候选是带声明的可见声明，拿不到绑定在隐藏声明上的回执）。验收项里这一条的 met 只表示追踪并报告了，不表示闭合。
- `no_real_masked_positive`：没有可重放的真实遮蔽正例，issue 的这一项未满足。预置行 planted-k3 与校准行 hb-full 是同一组评分输入（只换了候选编号、来源标签与生成器标签），补证是保管方一侧未设遮蔽的查询，不是遮蔽下得到的；自主搜索也没有找到。阻塞已记录，没有拿未遮蔽的结果充当遮蔽正例。
- `no_autonomous_masked_positive`：自主搜索没有遮蔽正例：47 个候选 0 条通过（三张子表都按构造到不了 accepted，这个 0 是清点，不是测量），记为阻塞。
- `planted_positive_not_pure_real_corpus`：预置行 planted-k3 的目标与 h_trunc 的来源是 #45 的人工用例，只有隐藏引理来自真实语料；#42 的 23 条真实边预置后 0 条到达 accepted，且这 23 行用的是解除遮蔽的诊断行，按构造到不了 accepted。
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
- [x] `planted_copy_of_hidden_statement_reaches_accepted`
- [x] `planted_never_counts_as_search_success`
- [x] `recheck_with_unexecuted_checks_never_reported_as_passed`

## 六、限制

- 全部结果只说明计分路径的行为，不是盲测成绩，也不构成任何真实增益或已证定理的结论。
- accepted 仅出现在保管方由隐藏记录派生的候选上（校准对照与预置行）；自主搜索给出的候选没有一条通过，且自主搜索的三张子表都按构造到不了 accepted。
- 没有遮蔽下得到的正例。预置行 planted-k3 与校准行 hb-full 是同一组评分输入，补证是保管方一侧未设遮蔽的查询，目标与 h_trunc 的来源是 #45 的人工用例；#42 的 23 条真实边逐条预置后没有一条到达 accepted。
- 自由陈述与隐藏记录怎么比，取决于文本里有没有写到前提名。隐藏记录与候选的前提名都不作为完整的标识符记号出现在任何一边的前提或结论文本里时（let 绑定代入前后都查），按代入 let 后严格归一化的前提文本对齐，前提名与顺序不参与。只要有一个前提名被写到（依赖型假设，如 h3 : P h1，或结论 Q h1），按文本比较就不成立（名字在前提之间对调后文本不变，陈述已是另一条），改按名字：候选的（前提名，文本）必须与隐藏记录逐对相同，带名字的陈述摘要也必须相同，否则记 unknown（free_statement_references_premise_name），不拒绝，也不晋升。记号的边界：h1 不算出现在 h10、h1'、foo.h1 里，h1.symm、h1.1 算；哪些字符算标识符字符照抄 Lean 4，不用 Python 正则的字母数字类（它把 ᶜ、²、λ 也算进去），所以 h1ᶜ、h1²、λh1 也算写到 h1；不是普通标识符的前提名一律算被写到。有意多报的几处：绑定变量恰好与某个前提名同名、h1!、h1?、(f x).h1 都算。
- 上面这条规则只看得见写出来的前提名，另有两种情形自由陈述一律记 unknown，名字逐对相同也不行。一是任何一边的文本里有没写出来的项：Lean 打印器省掉的 ⋯（内核文本用缺省选项打印，不是单个名字的证明项都印成 ⋯，h3 : P h1.symm 印出来是 h3 : P ⋯），以及 …、..、待填的 _ 与 ?m、策略块 by …、‹A›、sorry。那一项可以指向某条前提而不出现它的名字，文本没有把陈述写全（free_statement_text_omits_a_term）。二是 let 绑定碰到前提：自由陈述自己带 let 绑定，或隐藏记录的 let 绑定名与某个前提名相同、出现在前提文本里，或代入用的整词边界与 Lean 的记号边界不一致。let 绑定只管结论，而代入是对前提文本也做的整词替换，候选交来的 let 可以把前提里的名字改写掉（free_statement_let_binding_not_comparable）。仍然看不见的：打印器不留任何记号的隐式参数与实例参数（{h : a = b}、[inst : Fact p]）也可以指向某条前提，从文本里看不出来，没有处理；这样的两条不同陈述印出来的文本相同，仍会被当成同一条。
- 上面三条规则没有任何已提交的候选走到：证据包里 48 条声明中有 0 条的前提或结论写到自己的前提名、有 0 条带没写出来的项的记号，计分的 3 条自由陈述里有 0 条写到前提名、0 条带那些记号、0 条碰到 let 绑定的规则（带 let 绑定的自由陈述 0 条）；#58 公开样例的记录有 3 个 let 绑定，其中碰到前提的 0 个。这三条规则只由测试里的合成陈述覆盖。按文本比较的其余缺口没有变：绑定变量换了名字、被写到的前提整体换名、或逻辑等价但写法不同的同一条陈述仍然对不上（拒绝或未知）。这是本评分入口的限制，不是搜索一侧的外部阻塞。
- #49 的支持配对「不闭合」不是单由数学决定的：按现有输入，三种读法在本入口里按构造都到不了 accepted（见 pair_trace.accepted_unreachable_because）。
- 取自 #49 语料报告的补证行，kernel_checked 与 recompiled 两个标志是本包的 evidence.corpus_row_evidence 对每条 supported 行写死的 true，#49 的报告行里没有这两个字段。7 条计分因此显示 kernel_verified: true（pair-as-applied-in-trace、pair-as-declared、pair-iff-direction、planted-corpus:11、planted-corpus:15、planted-corpus:19、planted-corpus:6）。这是按 #49 管线的语义推定的，不是读出来的实测；这些行没有源码摘要固定，到不了 accepted。
- 传给正式判据的 trajectory_ok 是产生候选的搜索轨迹的防泄漏审计，由评测程序交进来：只有生成器那三条候选做了（#34 的 audit_reasoning_trajectory，只查节点编号与泄漏词表）；校准对照与预置行不是搜索产生的，记 not_applicable。补证条目自己的推导校验（evidence_derivation）出自同一条补证，只是结构自检，不是独立核验。
- V4 取的是保守代理量：除“一步直接应用 + 显式蕴含”外一律不放行；没有对预置候选运行 #34 的 V4 审计。
- 隐藏记录、补证条目、复核回执与对照证书是保管方提供的受信输入，评分入口只核对自摘要与相互绑定，不重做核验。
- 记录取自内核导出时，复核回执的内核三项与记录同源（same_origin），不构成独立核对；这类回执仍可支持晋升。所以「缺固定源复核不晋升」只对 #58 公开样例的记录有实质含义：取自内核导出的记录，陈述没有被独立复核过，回执却照样可以支持晋升。生成器的自由陈述（唯一接了轨迹审计的自主搜索路径）用的就是这样一份回执。
- 关系标签 explicit_implication 来自 #58 的静态抽取，尚无独立复核人签字。
- 固定源记录取自未合入的 PR #58 的公开样例；#58 的 recheck_from_source 未接入。
- 固定源复核回执的状态 required_checks_passed 只覆盖七条必过项。报告里的回执不执行 atlas_entries_binding（要用 pm-atlas 重新索引，结果随运行环境而定，由命令行逐次执行，结果只在该次运行的输出里），upstream_recheck_from_source 在 dev 上不可用；accepted 都建立在这样的回执上。

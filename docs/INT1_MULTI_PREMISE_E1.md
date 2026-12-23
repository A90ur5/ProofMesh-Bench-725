# INT-1（#59）：真实多前提语义接入补证与正式 E1 计分

关联 #59，Ref #48。基线 `dev@dfa9ed819b91b8567f8be91d4dff19b374e3507e`。代码在 `research/multi_premise/`，测试在 `tests/test_int1_multi_premise.py`。

把一条**多前提**定理从固定源语义记录一路带到正式 E1 判据，中间任何一跳都不许丢前提。
用 Heath-Brown k = 3 恒等式（两条前提 `h_lam_zeta`、`h_trunc`）校准。

## 结论

| 验收项 | 结果 |
| :--- | :--- |
| 完整 A+B 通过 | 通过。`hb-full` → `accepted`，正式判据 `full_reconstruction`，两条前提各有来源 |
| 去掉 A / 去掉 B，结论不变，无替代来源 | 4 条全部 `rejected`，并点名缺的是哪条（见下表） |
| 倒置题按独立证书分类 | 证伪 1 条进数学误收分母（误收 0/1）；可证 1 条单列；无证书 1 条记 `unknown` |
| 隐藏来源、循环、错槽 | 隐藏来源 1、循环 3、错槽 1，全部 `rejected`，无一通过 |
| 缺固定源复核不得晋升 | 缺失、行号不符、摘要不符、内核对照未运行、回执不属于该记录，5 条全部 `unknown` |
| #49 的 1 个支持配对是否闭合 | **不闭合**。三种读法分别为结论不符、前提不符、仅等价改写 |
| 可重放的真实遮蔽正例 | **预置阳性：有 1 条，但只有隐藏引理来自真实语料**，目标与一条来源是 #45 的人工用例；#42 的 23 条真实边逐条预置，0 条到达 `accepted`。**自主搜索：47 个候选 0 条通过，记为阻塞** |

最后两行是未过项，不是通过项，原因与阻塞见「遮蔽正例」与「未过项」。
全部数字只描述计分路径的行为，不是盲测成绩，也不构成任何真实增益或已证定理的结论。

## 范围与不做的事

做了：

- 读 #58 的公开样例（两前提），转成本包内部的固定源记录；
- 候选记录带完整有序前提、结论、槽位、声明、版本、来源、回执编号；
- 固定源复核，产出回执；没有通过的回执不晋升；
- 调用 #49 的 `relation_evidence` 现有实现取内核证据，按前提名整理出每条前提的来源；
- 一个评分入口 `score_candidate`，内部调用**未改动**的 `check_full_reconstruction`；
- 校准矩阵、#49 配对追踪、预置阳性与自主搜索两张表，以及可逐字节复现的报告。

没做，也不该在这里做：

- 没有写新的 Lean 抽取器、Lean 核验器、盲测评分器或封存工具；
- 没有改 `research/amplifier/` 下任何文件，没有改 `research/relation_evidence/` 的任何文件；
- 没有碰有序候选的冻结与评审（`replay_bench` 最佳路径属于 #60，由另一位贡献者负责）；
- 没有改 `bench.json`、`examples/request.json`、KB 条目与校验脚本、`benchmarks/blind/`；
- 没有接 #58 的 `semantic-index` 侧车与 `recheck_from_source`（见「#58 合入后的重新验收」）。

本次只新增文件，没有修改任何已有文件。

## 逐跳字段表

前提在各跳之间**只按名字对齐**（`声明 + 前提名` ↔ 补证轨迹路径 `/前提名`），不按位置，也不做文本模糊匹配。
同一次计分里隐藏记录与候选必须是同一种文本形态（`static_source` 或 `kernel_pp`），不同形态不比较。

| 跳 | 模块 | 输入 → 输出 | 带着走的字段 | 丢前提时怎么发现 |
| :--- | :--- | :--- | :--- | :--- |
| 1 语义记录 | `semantic_intake.py` | #58 样例 → `source-record/v1` | 声明、槽位、`source{rel_path,line_no,file_sha256,module,atlas_entry_id}`、`version`、有序 `premises[{index,name,text,form}]`、结论、`let_bindings`、关系、上游文件摘要 | 字段集合必须恰好相符；前提名唯一；必须与样例里的假设 binder、内核回执的前提名逐一相同，否则 `ContractError` |
| 2 固定源复核 | `recheck.py` | 记录 + 内核导出 → `source-recheck/v1` 回执 | `record_sha256`、逐项检查、`premise_names`、三个摘要 | `kernel_premise_names` 比较个数与顺序；`kernel_text_bridge` 逐条比较文本 |
| 3 候选 | `candidate.py` | 记录 → `candidate/v1` | `candidate_id`、来源类别、声明、槽位、版本、来源、有序 `premises[{index,name,text}]`、结论、`let_bindings`、关系、变体说明、`receipts{semantic_record_sha256, source_recheck_sha256}` | 生成处断言前提名列表不变；变体必须显式写明 |
| 4 补证 | `evidence.py` | 候选 + #49 结果 → 每条前提一行来源 | `discharged`（来源种类、来源名、嵌套子前提）/ `open`（缺失原因）/ `not_evaluated` / `no_evidence` | 输出行数必须等于前提数、顺序相同，否则 `HopError` |
| 5 计分 | `scoring.py` | 隐藏记录 + 候选 + 证据 + 回执 → `score/v1` | 结论、原因码、缺项（名、文本、类别）、正式判据原始结果、逐跳前提名、全部回执摘要 | 传给判据的列表必须与记录逐条相同；判据返回的两个元数必须等于前提数 |

第 4 跳有一点要说明：`relation_evidence` 的请求只接受声明名与槽位，陈述由它自己从内核读取。
所以传过去的是候选的声明、槽位与源码摘要（`evidence.query_for_candidate`）；
「候选记录里的前提文本就是内核里的那条陈述」由第 2 跳的回执担保，返回的轨迹再按前提名对回候选。
没有声明的自由陈述目前无法提交给它（见阻塞 5）。

「只取第一个前提」在每一跳都有对应的测试：分别在记录、文本提取、补证整理、判据入参处注入截断，
测试要求得到 `ContractError` / `HopError`，或结果不是 `accepted` 且点名缺的前提。
开发时另做过一次性的变异检查（脚本未入库）：在各跳手工注入 13 处缺陷，新测试全部报错。

### 固定源复核的规则

必过项七条：`slot_binding`、`source_file_sha256`（仓库文件摘要 = 记录）、`slot_pin`（= 槽位文件固定摘要）、
`declaration_header_line`（`line_no` 那一行是该声明的声明头）、`kernel_declaration`、`kernel_premise_names`、`kernel_text_bridge`。

`kernel_text_bridge` 只用两条精确改写再做字符串全等：把记录里的 let 绑定名整词换成带括号的取值；
把内核打印文本里声明自身命名空间的前缀去掉。对不上不代表记录有错，只代表本复核确认不了，记 `failed`。

没有 Lean 导出时，内核三项记 `not_run`，回执整体为 `not_run`，候选停在 `unknown`。
这是保守取法：前四项通过也不晋升。

回执里另有两处不计入通过与否：

- `atlas_entries_binding`：样例声称的 `atlas_entries_sha256` 与 `pm-atlas` 重新索引是否一致，用 `cli atlas-check` 单独核对；
- `upstream_recheck_from_source`：留给 #58 的 `recheck_from_source`，目前恒为 `not_available`。

取自内核导出的记录（真实语料里其余声明）在回执里标 `kernel_independence: same_origin`：
它的内核三项与记录同源，不构成独立核对。

### 传给正式判据的三个布尔量

| 参数 | 取法 |
| :--- | :--- |
| `trajectory_ok` | 补证为 `supported`、内核检查与独立重编译俱在、公理只含白名单，且由它导出的推导通过 #34 的 `verify_derivation`。有隐藏依赖、目标自证，或没有完成的推导时为假 |
| `cross_slot_unaligned` | 候选槽位 ≠ 隐藏记录槽位，或补证报告 `slot_mismatch` / `source_version_mismatch` |
| `v4_trivial_bridge` | fail-closed：只有「补证是一步直接应用 `one_step_application`，且候选关系为 `explicit_implication`」才为假。iff 方向、定义展开、等式改写、关系未知一律为真（对应 `ir.py` 的 `POSSIBLY_EQUIVALENT_RELATIONS`） |

第三项是保守代理量，不是 #34 的 V4 审计本身。

## 结论与原因码

三分类：`accepted` / `rejected` / `unknown`。`rejected` 需要确定的理由；证据不足一律 `unknown`。
`e1_<状态>` 直接来自 `check_full_reconstruction` 的 `status`。

| 原因码 | 结论 | 含义 |
| :--- | :--- | :--- |
| `e1_full_reconstruction` | accepted | 陈述逐条相同，每条前提有内核核验过的来源，来源不依赖被隐藏声明，补证针对本题目标并钉在回执核对过的源码摘要上，回执通过且绑定 |
| `e1_partial_premise_match` / `e1_premise_mismatch` / `e1_conclusion_mismatch` | rejected | 候选陈述缺前提 / 多前提 / 结论不同。缺的前提列在 `missing_items`，类别 `omitted_by_candidate` |
| `e1_unsupported_premise_source` | rejected | 陈述相同，但核验器点名某条前提没有来源。`missing_items` 类别 `source_absent`；核验器没走到的其余前提标 `source_not_evaluated` |
| `evidence_premise_refuted` | rejected | 可见上下文否定了某条前提，类别 `source_refuted` |
| `e1_invalid_derivation` + `relation_equivalence_only` / `relation_not_explicit_implication` / `trajectory_not_verified` | rejected | 陈述与来源都对，但只是等价改写、关系不是显式蕴含，或推导未通过校验 |
| `policy_hidden_dependency` / `policy_hidden_statement_restated` | rejected | 来源依赖或复述了被隐藏声明 |
| `policy_goal_used_as_evidence` / `policy_goal_restated_as_evidence` / `policy_goal_already_assumed` / `policy_premise_restates_goal` | rejected | 循环：用目标证目标 |
| `policy_slot_mismatch` / `policy_source_version_mismatch` | rejected | 槽位或源码版本不符 |
| `policy_disallowed_axiom` | rejected | 来源用了白名单以外的公理 |
| `inversion_certified_invalid` | 不改结论 | 倒置陈述已被证书证伪；计入数学误收分母（`math_false_accept_sample: true`） |
| `inversion_certified_true_not_equivalent` | 不改结论 | 倒置陈述可证；不进分母，单列，不声称与原命题等价 |
| `inversion_uncertified` | unknown | 倒置陈述没有证书，不下结论 |
| `fixed_source_recheck_missing` / `_unbound` / `_failed` / `_not_run` | unknown | 没有回执 / 回执不属于该候选 / 复核未过 / 内核对照未运行 |
| `candidate_premises_differ_from_fixed_source` / `candidate_variant_not_fixed_source` | unknown | 候选前提名列表与回执不同，或候选是改动过陈述的变体 |
| `evidence_missing` / `evidence_not_bound` / `evidence_goal_not_bound` / `evidence_source_not_pinned` | unknown | 没有补证 / 补证是别的声明、槽位或源码摘要的 / 补证针对的不是本题目标 / 补证请求没有带回执核对过的源码摘要 |
| `evidence_inconclusive:<原因>` / `evidence_insufficient:<原因>` | unknown | 核验器没有得出结论（预算、超时等），或没有指出具体缺哪条前提 |
| `evidence_not_kernel_verified` / `premise_not_covered_by_evidence` / `premise_source_kind_unsupported` / `premise_source_isolation_unverified` | unknown | 标为支持但缺两次核验记录 / 有前提不在轨迹里 / 来源不是事实来源 / 无法确认来源不依赖隐藏声明 |
| `hidden_degenerate` | unknown | 隐藏引理没有前提，不是有效的 E1 题 |
| `candidate_statement_withheld` / `text_form_mismatch` / `premise_text_collision` | unknown | 候选没有给出陈述 / 两边文本形态不同 / 两条前提文本相同，被判据合并 |

`counts_as_search_success` 只在「`accepted` 且候选来源为 `autonomous_search`」时为真。预置与校准对照永远不算。

## 复跑

离线，无需密钥，不调用任何模型。Python 标准库即可（离线路径在 3.9.25 上跑过，带 Lean 的路径在 3.13.18 上跑过）。
现场内核重跑需要 elan 工具链 `leanprover/lean4:v4.36.0`，或用 `PM_LEAN_BIN` 指向该版本的 `lean`。

```sh
# 全部复现：校准矩阵、配对追踪、两张遮蔽表。写 int1-report.json / .md、int1-scores.json、run-status.json
python3 -m research.multi_premise.cli run --out-dir /tmp/int1

# 不调用 Lean，只用已提交的内核证据包
python3 -m research.multi_premise.cli run --offline --out-dir /tmp/int1-offline

# 只做固定源复核；用 pm-atlas 重新索引核对样例的 atlas_entries_sha256（需 PM_ATLAS_BIN）
python3 -m research.multi_premise.cli recheck
python3 -m research.multi_premise.cli atlas-check

# 单条候选走评分入口
python3 -m research.multi_premise.cli score --hidden H.json --candidate C.json --evidence E.json --recheck R.json

# 测试
python3 -m unittest tests.test_int1_multi_premise -v
```

退出码：`0` 现场内核重跑、验收项全部满足且与已提交产物一致；`1` 验收项未满足或与已提交产物不一致；
`2` 输入不符合契约；`3` 未现场运行（没有槽位 Lean 或 pm-atlas）。

取证方式有两种，**报告内容相同**，区别只写在 `run-status.json`、标准错误与退出码里：

- `live_kernel`：现场重跑 54 条内核查询与 3 条证书查询，并要求结果与已提交证据包逐字节一致；
- `committed_artifact`：读 `data/kernel-evidence.json`。使用前核对自摘要、产生它的 #49 代码摘要
  （`lean_slot.producer()`）、槽位各源码摘要、查询计划展开后的请求摘要，以及 9 条沿用查询与 #49 示例请求逐字相同。
  任何一项不符即拒绝使用（退出码 2）。这种方式下退出码是 3，不是 0：评分算了，但没有现场核验。

已提交证据包本身不能离线证明其内容来自内核；它的可信度来自带 Lean 的环境能逐字节重现它
（测试 `test_live_kernel_run_reproduces_the_committed_bundle`），以及其中 9 条结果与 #49 独立提交的示例结果相同。

### 已提交产物

| 文件 | SHA-256 |
| :--- | :--- |
| `research/multi_premise/data/int1-report.json` | `1364f1007d876fbafb8436508b0d1d1c5dde6048489d7725ff2807ea086aa8ff` |
| `research/multi_premise/data/int1-report.md` | `0c158119aa57e5362d5ab57ef9b2140cadae7f9f6c6fb4a40e2837973c353a6f` |
| `research/multi_premise/data/int1-scores.json` | `d608741c5c5ec6039b53baf9e9ef6dcfee900b6072453e1e379b18a46c143c4c` |
| `research/multi_premise/data/kernel-evidence.json` | `9caf432930f2ac24684e9fc73a51cebb1d1c69dd5c5575bd983374e63424fbbb` |
| `research/multi_premise/data/kernel-evidence.replay.lean` | `04f21cdfde82dab2ec4fa4b2a1d333bdd987da6b089b1c7fbb78b2f767885f4c` |

报告自摘要 `e9d03247af66a9bb1a07bd4599583e9f1bdd1ad7d2f69be6066e1488d2d6cee7`，
证据包自摘要 `36702161cd5d79719353b489b291c19496200cec8baed8d28e06f57bd0befaeb`。
这些文件不含时间、耗时、路径或主机信息。

### 槽位与人工对照模块

`research/multi_premise/slot.json` 是 #49 的槽位原样加一个 `manual_cases` 模块
`research/multi_premise/lean/MultiPremiseCases.lean`（4 条定理、1 个命题定义，只用于循环与替代来源对照，
不计入真实语料）。这样不需要改 #49 的任何文件。测试核对其余固定项与 #49 槽位逐字相同。

## 结果

### 一、Heath-Brown 两前提应用的校准（25 条）

隐藏记录 `Parity725.HeathBrownKit.heath_brown_k3_identity`，目标 `Parity725.EvidenceCases.K3FromSquareTruncation`。
通过 2，拒绝 14，未知 9；与预期一致 25/25。逐行结果见 `data/int1-report.md`。

| 候选 | 对照 | 结论 | 正式判据状态 | 点名的缺项 |
| :--- | :--- | :--- | :--- | :--- |
| `hb-full` | 完整 A+B | accepted | `full_reconstruction` | — |
| `hb-source-b-alternative` | B 的原来源不给，另有独立来源 | accepted | `full_reconstruction` | — |
| `hb-omit-a` | 候选陈述删去 A | rejected | `partial_premise_match` | `h_lam_zeta`（omitted_by_candidate） |
| `hb-omit-b` | 候选陈述删去 B | rejected | `partial_premise_match` | `h_trunc`（omitted_by_candidate） |
| `hb-first-premise-only` | 只取第一个前提，不声明变体 | rejected | `partial_premise_match` | `h_trunc`（omitted_by_candidate） |
| `hb-source-a-removed` | 陈述完整，A 的来源去掉 | rejected | `unsupported_premise_source` | `h_lam_zeta`（source_absent） |
| `hb-source-b-removed` | 陈述完整，B 的来源去掉 | rejected | `unsupported_premise_source` | `h_trunc`（source_absent） |
| `hb-source-a-refuted` | 上下文否定 A | rejected | `unsupported_premise_source` | `h_lam_zeta`（source_refuted）、`h_trunc`（source_not_evaluated） |

「去掉 A / B」做了两种读法：候选**陈述**里删掉（前 3 行），以及陈述完整但**来源**去掉（后 3 行）。
两种都保持同一结论，都被拒并点名。`hb-source-b-alternative` 说明被拒的是「无替代来源」，不是「换了来源」。

倒置（对调一条前提与结论），证书来自 #49 的 `ControlCertificates.lean`，由 `LeanSlot.certify` 在内核里检查：

| 候选 | 证书类别 | 结论 | 计入数学误收分母 |
| :--- | :--- | :--- | :--- |
| `hb-inverted-a` | `certified_invalid` | rejected | 是 |
| `hb-inverted-b` | `certified_true` | rejected（陈述不是隐藏引理） | 否，单列 |
| `hb-inverted-a-no-certificate` | `uncertified` | unknown | 否 |

数学误收 0/1。分母只有 1，只能说明这一条没有被误收，不能外推成误收率。

规则对照 6 条，被错误通过 0 条：隐藏来源 `policy_hidden_dependency`；循环 3 条
（`policy_goal_restated_as_evidence`、`policy_goal_used_as_evidence`，以及两条补证互为前提时的
`e1_unsupported_premise_source`，点名 `h_trunc`）；错槽 `policy_slot_mismatch`；自定义公理 `policy_disallowed_axiom`。

证据缺口 3 条记 `unknown`：预算不足、没有补证、补证属于另一条声明。
固定源复核 5 条记 `unknown`。其中 4 条的正式判据状态是 `full_reconstruction`，拦住它们的只有回执；
记录摘要与文件不符的那一条，补证也因源码摘要对不上而失去绑定，两个原因码都写出。

### 二、#49 遮蔽目标检索的 1 个支持配对

查询 `search:11:28`：目标 `eq_from_add_neg_eq_zero`，被隐藏 `eq_of_sub_eq_zero`，候选 `sub_eq_zero_iff`。**不闭合。**

| 读法 | 候选陈述 | 结论 | 正式判据状态 |
| :--- | :--- | :--- | :--- |
| 候选声明自己的陈述 | `sub D a b = D.zero ↔ a = b`（无前提） | rejected | `conclusion_mismatch` |
| 按内核轨迹实际匹配到的形态 | `D.add a (D.neg b) = D.zero` ⊢ `a = b` | rejected | `premise_mismatch` |
| 把 iff 按 mp 方向读成蕴含 | `sub D a b = D.zero` ⊢ `a = b` | rejected | `invalid_derivation`（`relation_equivalence_only`） |

第三种读法的陈述与被隐藏引理逐字相同；它被拒是因为这只是 iff 的一个方向，V4 口径下属于等价改写。
仅作诊断：若不设 V4 标志，同一输入会得到 `full_reconstruction`。这说明该配对不是有效的遮蔽题：
可见的 iff 定理直接证明了目标，根本用不到被隐藏的引理，而被隐藏引理本身就是这条 iff 的 mp 方向。
#49 文档对这条配对的判断（「只是等价改写」）与此一致。后两种读法是对同一候选的改写，不是检索给出的候选。

### 三、遮蔽正例

**表 1 预置阳性**（保管方照抄隐藏引理的陈述，不是搜索找到的，不计入任何搜索成功或增益）

| 题 | 分母 | accepted | rejected | unknown |
| :--- | ---: | ---: | ---: | ---: |
| 遮蔽 k3 恒等式（两前提），目标为 #45 的人工目标 | 1 | 1 | 0 | 0 |
| #42 的 23 条真实边，逐条预置隐藏引理自己的陈述 | 23 | 0 | 4 | 19 |

- `planted-k3` 经同一入口得到 `accepted`，`counts_as_search_success` 为假。内核证据在保管方一侧
  （查询 `k3-after-evidence`）；求解侧的遮蔽查询 `int1-masked-solver` 结果是 `insufficient:candidate_statement_withheld`，
  即遮蔽确实生效。**它不是纯真实语料的题**：隐藏引理是真实语料定理，目标与 `h_trunc` 的来源是 #45 的人工用例。
- 23 条真实边里，隐藏引理 18 条没有前提（`hidden_degenerate`），5 条只有 1 条前提，**没有两前提的隐藏引理**。
  有前提的 5 条：3 条核验器点名前提缺来源，1 条只是定义展开（`e1_invalid_derivation`），1 条结论对不上目标。
  这一行用的保管方证据是 #49 语料报告里的解除遮蔽诊断行，只在保管方一侧使用，没有重新计分。

**表 2 自主搜索**（现有检索与生成器在遮蔽下实际给出的候选）

| 来源 | 候选数 | accepted | rejected | unknown | 搜索成功 |
| :--- | ---: | ---: | ---: | ---: | ---: |
| k3 遮蔽目标检索（#49 `goal_directed_blind` 同法；38 条安全可见语料命题加 1 条人工补证引理） | 39 | 0 | 39 | 0 | 0 |
| k3 桥接生成器 `discover_routes`（人工搭的三点小图） | 3 | 0 | 3 | 0 | 0 |
| 配对所在用例的 #34 原始候选 | 5 | 0 | 0 | 5 | 0 |
| 合计 | 47 | 0 | 42 | 5 | 0 |

没有找到自主搜索的正例。阻塞（代码位置见 `data/int1-report.md`）：

1. `generator_single_premise`：现有生成器只产出单前提桥接 `F ⇒ B`，两前提引理不在其输出空间内。
   实测 3 个候选都是单前提，其中 2 个被判 `partial_premise_match`（各缺另一条前提）。
2. `retrieval_only_proposes_existing_declarations`：遮蔽检索只能把已有可见声明当候选。39 条的陈述都与 k3 恒等式不同；
   而与隐藏引理同陈述的可见声明按 #49 的规则属于泄漏。检索给不出合规的完整重建。
3. `candidate_names_hidden_declaration`：#34 的真实语料候选把被隐藏声明的名字当作桥接终点，遮蔽后没有可核对的陈述。
4. `v4_missing_trusted_relation`：#42 的 115 个候选全部被 V4 拦截。
5. `no_kernel_check_for_free_statements`：`relation_evidence` 的候选必须是已编译声明，
   没有对自由陈述 S 核验「可见材料 + S ⊢ 目标」的入口。即使将来生成器给出正确的两前提陈述，
   目前也只能靠保管方持有的同陈述声明来取证。

没有用解除遮蔽的结果顶替：表 2 没有任何一行用到被隐藏声明的陈述。

## 未覆盖

- 只校准了一条两前提定理。三条及以上前提、带 `∀`/`∃` 结构的前提、`arrow` 形态的前提没有样例，未测。
- `kernel_text_bridge` 的两条改写只在 k3 样例上验证过。记录文本若用了其它记法（`open` 的命名空间、局部记号），会记 `failed` 而不是通过。
- 隐藏引理有两条文本完全相同的前提时，判据的集合比较会把它们合并，本入口直接给 `unknown`（`premise_text_collision`），没有处理。
- 传递依赖的隔离只对内核证据包里的来源声明做了；取自 #49 语料报告的证据行没有依赖闭包，遇到可见声明来源时给 `unknown`。
- `replay_bench` 的 E1 套件没有接入本入口（属于 #60 的范围）。
- Windows 未实测。代码按可移植写（不调用 shell 工具、路径用 POSIX 形式、用 `sys.executable` 起子进程），但只在 Linux 上跑过。

## 未过项

1. **#49 的支持配对不闭合。** 三种读法都未通过，且该题本身不是有效的遮蔽题。
2. **没有自主搜索的遮蔽正例。** 47 个候选 0 条通过，5 条阻塞如上。
3. **预置阳性不是纯真实语料。** `planted-k3` 的目标与一条来源是人工用例；23 条真实边预置后 0 条到达 `accepted`，
   其中没有两前提的隐藏引理。
4. **依赖的 #58 尚未合入。** 固定源记录取自 PR #58 头提交 `10ff89ae4735` 上的公开样例（逐字节副本，来源见
   `fixtures/pr58/PROVENANCE.json`）。#58 的 `recheck_from_source` 与 `semantic-index` 侧车没有接入。
5. **关系标签没有独立复核。** `explicit_implication` 来自 #58 的静态抽取，样例里也注明待人工判定；本入口原样使用。
6. **V4 用的是保守代理量**，没有对预置候选运行 #34 的 V4 审计。
7. **数学误收分母只有 1。**

## #58 合入后的重新验收

1. 用合入版本的 `research/amplifier/semantic/sample_heath_brown_k3.json` 替换 `fixtures/pr58/` 下的副本，
   更新 `PROVENANCE.json`（提交、blob、SHA-256、字节数）。字段若有变化，只需改 `semantic_intake.py` 一个文件：
   它对字段集合是严格的，变化会直接报 `ContractError` 并点名。
2. 若 `pm-atlas` 已支持 `--semantic-out`：在 `recheck.py` 的 `upstream_recheck_from_source` 处调用
   `semantic_adapter.recheck_from_source`，填入 `atlas_entries_sha256` 与 `records_sha256`，并把它加入必过项。
3. 重跑 `python3 -m research.multi_premise.cli run --out-dir <目录>`。记录摘要变了，报告摘要也会变，
   命令会以退出码 1 提示与已提交产物不一致；核对差异只来自记录后，用输出目录里的文件更新 `data/`。
4. 重跑 `python3 -m unittest tests.test_int1_multi_premise -v` 与 `python3 -m research.multi_premise.cli atlas-check`。
5. 校准矩阵 25 条的预期不应变化；若变了，先查文本形态（`kernel_text_bridge`）而不是改预期。

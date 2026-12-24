# INT-1（#59）：真实多前提语义接入补证与正式 E1 计分

关联 #59，Ref #48。基线 `dev@dfa9ed819b91b8567f8be91d4dff19b374e3507e`。代码在 `research/multi_premise/`，测试在 `tests/test_int1_multi_premise.py`。

把一条**多前提**定理从固定源语义记录一路带到正式 E1 判据，中间任何一跳都不许丢前提。
用 Heath-Brown k = 3 恒等式（两条前提 `h_lam_zeta`、`h_trunc`，下文记作 A、B）校准。

## 结论

| issue 验收项 | 状态 | 实测 |
| :--- | :--- | :--- |
| 完整 A+B 能通过；分别去掉 A、B 且无替代来源，保留同一结论，正式计分拒绝并指出缺项 | 满足 | `hb-full` → `accepted`（`full_reconstruction`）。候选陈述删 A / 删 B、来源去掉 A / 去掉 B，4 条全部 `rejected` 并点名缺的那条 |
| 倒置题按独立证书分类；隐藏来源、循环和错槽分别拒绝或标未知；缺固定源复核不得晋升 | 满足 | 证伪 1 条进数学误收分母（0/1），可证 1 条单列，无证书 1 条 `unknown`；隐藏来源 2、循环 3、错槽 1 全部 `rejected`；缺复核 5 种全部 `unknown` |
| 追踪 #49 遮蔽目标检索的 1 个支持配对，报告是否闭合 | 已追踪，结论为**不闭合** | 三种读法分别为结论不符、前提不符、仅等价改写 |
| 另给一条可重放的真实遮蔽正例经同一评分入口，预置阳性与自主搜索分表；未找到则记录阻塞 | **未满足**：没有找到，阻塞已记录 | 没有遮蔽下得到的正例。预置行 `planted-k3` 到达 `accepted`，但它与校准行 `hb-full` 是同一组评分输入（只换了候选编号、来源标签与生成器标签），补证是保管方一侧没有设遮蔽的查询，目标是人工用例，不算遮蔽正例。#42 的 23 条真实边预置后 0 条到达 `accepted`。自主搜索 47 个候选 0 条通过，三张子表都按构造到不了 `accepted`。预置与自主搜索已分表 |

后两行里的负面结果是未过项，见「未过项」。
表里的 `accepted` 都建立在状态为 `required_checks_passed` 的固定源复核回执上：七条必过项全过，
另有两个附加项没有执行（`atlas_entries_binding`、`upstream_recheck_from_source`）。这不是整体通过，见「固定源复核的规则」与未过项 6。
全部数字只描述计分路径的行为，不是盲测成绩，也不构成任何真实增益或已证定理的结论。

## 范围与不做的事

做了：

- 读 #58 的公开样例（两前提），转成本包内部的固定源记录；
- 候选记录带完整有序前提、结论、let 绑定、槽位、声明、版本、来源、回执编号；
- 固定源复核，产出回执；必过项没有全过、或没有按内容绑定的回执不晋升；回执写明哪些项执行了、哪些没有；
- 调用 #49 的 `relation_evidence` 现有实现取内核证据，把返回的轨迹对回候选的每条前提；
- 一个评分入口 `score_candidate`，内部调用**未改动**的 `check_full_reconstruction`；
- 校准矩阵、#49 配对追踪、预置候选与自主搜索两张表，以及可逐字节复现的报告。

没做，也不该在这里做：

- 没有写新的 Lean 抽取器、Lean 核验器、盲测评分器或封存工具；
- 没有改 `research/amplifier/` 下任何文件，没有改 `research/relation_evidence/` 的任何文件；
- 没有碰有序候选的冻结与评审（`replay_bench` 最佳路径属于 #60，由另一位贡献者负责）；
- 没有改 `bench.json`、`examples/request.json`、KB 条目与校验脚本、`benchmarks/blind/`；
- 没有接 #58 的 `semantic-index` 侧车与 `recheck_from_source`（见「#58 合入后的重新验收」）。

相对 `dev`，本分支只新增文件，没有修改任何已有文件。

## 逐跳字段表

带声明的候选，前提在各跳之间**只按名字对齐**（`声明 + 前提名` ↔ 补证轨迹路径 `/前提名`），不按位置，也不做文本模糊匹配。
不带声明的自由陈述没有自己的补证，借用的是保管方对隐藏声明的那一条，轨迹路径用的是隐藏声明的前提名；
自由陈述自己的前提名没有逻辑含义，所以它**按前提文本对齐**：代入 let 绑定并按 `normalize_statement_strict` 取键后，
与隐藏记录里文本相同的那条前提共用一条轨迹路径，前提名与顺序不参与（`scoring._trace_names`，结果的逐跳记录里写着 `aligned_by`）。
这是精确匹配，不是模糊匹配：文本对不上的前提没有轨迹路径，任一侧有两条文本相同的前提时不猜，记 `unknown`。
同一次计分里隐藏记录与候选必须是同一种文本形态（`static_source` 或 `kernel_pp`），不同形态不比较。

| 跳 | 模块 | 输入 → 输出 | 带着走的字段 | 丢前提时怎么发现 |
| :--- | :--- | :--- | :--- | :--- |
| 1 语义记录 | `semantic_intake.py` | #58 样例 → `source-record/v1` | 声明、槽位、`source{rel_path,line_no,file_sha256,module,atlas_entry_id}`、`version`、有序 `premises[{index,name,text,form}]`、结论、`let_bindings`、关系、上游文件摘要 | 字段集合必须恰好相符；前提名唯一；必须与样例里的假设 binder、内核回执的前提名逐一相同，否则 `ContractError` |
| 2 固定源复核 | `recheck.py` | 记录 + 内核导出 → `source-recheck/v1` 回执 | `record_sha256`、`status`、`executed_checks`、`unexecuted_checks`、`not_applicable_checks`、逐项检查、`premise_names`、`binding{statement_sha256,source,version,relation}`、三个摘要 | `kernel_premise_names` 比较个数与顺序；`kernel_text_bridge` 逐条比较前提与结论文本 |
| 3 候选 | `candidate.py` | 记录 → `candidate/v1` | `candidate_id`、来源类别、声明、槽位、版本、来源、有序 `premises[{index,name,text}]`、结论、`let_bindings`、关系、变体说明、`receipts{semantic_record_sha256, source_recheck_sha256}` | 生成处断言前提名列表不变；变体必须显式写明，且标签只来自固定词表 |
| 4 补证 | `evidence.py` | 候选 + #49 结果 → 每条前提一行来源 | `discharged`（来源种类、来源名、嵌套子前提）/ `open`（缺失原因）/ `not_evaluated` / `no_evidence` | 输出行数必须等于前提数、顺序相同，否则 `HopError` |
| 5 计分 | `scoring.py` | 隐藏记录 + 候选 + 证据 + 回执（+ 轨迹审计）→ `score/v1` | 结论、原因码、缺项（名、文本、类别）、正式判据原始结果、候选与隐藏记录的身份字段（声明、槽位、版本、来源、陈述摘要）、逐跳前提名与对齐依据、全部回执摘要、`recheck{status,executed_checks,unexecuted_checks,…}`、`trajectory_audit{required,status,auditor,findings,…}` | 传给判据的列表必须与记录逐条相同；判据返回的两个元数必须等于前提数；隐藏记录的陈述摘要必须等于回执里被复核的那条，带声明的候选也一样，自由陈述则与隐藏记录比不看前提名的陈述摘要 |

第 4 跳有一点要说明：`relation_evidence` 的请求只接受声明名与槽位，陈述由它自己从内核读取。
所以传过去的是候选的声明、槽位与源码摘要（`evidence.query_for_candidate`）；
「候选记录里的前提文本就是内核里的那条陈述」由第 2 跳的回执担保，评分时再按内容核对（见「晋升条件」），返回的轨迹按前提名对回候选。
没有声明的自由陈述目前无法提交给它（见阻塞 5），只能借保管方对隐藏声明的补证，按前提文本对回（见上）。

「只取第一个前提」在每一跳都有对应的测试：分别在记录、文本提取、补证整理、判据入参处注入截断，
测试要求得到 `ContractError` / `HopError`，或结果不是 `accepted` 且点名缺的前提。
隐藏记录与候选被同一个缺陷一起截断时（正式判据会认为两边一致），由回执里被复核陈述的摘要拦住；
候选原样、带任意变体标签、或是不带声明的自由陈述，三种情形都测了。

### 陈述怎么比

#58 样例的静态结论文本是 `lam = D.add (sub D (D.add (D.add t1 t1) t1) …) t3`，其中 `t1/t2/t3` 只在 `let_bindings` 里有定义。
只比较这段文本，换掉或删掉 let 绑定的另一条陈述也会「逐字相同」。所以：

- 隐藏记录与候选都带 `let_bindings`；交给正式判据之前，各自把 let 绑定名整词替换成带括号的取值（`candidate.self_contained`）。
  这与固定源复核 `kernel_text_bridge` 在记录一侧做的改写是同一个函数。传给判据的仍是固定源记录这一种文本形态，只是不再依赖记录外的绑定。
- 陈述摘要 `statement_sha256` = 文本形态 + 有序的（前提名，代入后按 `normalize_statement_strict` 取键）+ 结论。
  判等口径与正式判据相同：只差空白或多余括号不算不同；前提名、顺序、文本、let 绑定任何一处不同都算不同。
- 自由陈述另用一个不看前提名与顺序的摘要 `unnamed_statement_sha256` = 文本形态 + 排序后的前提键 + 结论键，只用来把自由陈述与隐藏记录相比。
  前提名是 binder 名，自由陈述猜不猜中它，不影响这是不是同一条陈述；隐藏记录自己与回执仍按带名字的摘要逐项比较。

### 固定源复核的规则

必过项七条：`slot_binding`、`source_file_sha256`（仓库文件摘要 = 记录）、`slot_pin`（= 槽位文件固定摘要）、
`declaration_header_line`（`line_no` 那一行是该声明的声明头）、`kernel_declaration`、`kernel_premise_names`、`kernel_text_bridge`。

`kernel_text_bridge` 只用两条精确改写再做字符串全等：把记录里的 let 绑定名整词换成带括号的取值；
把内核打印文本里声明自身命名空间的前缀去掉。对不上不代表记录有错，只代表本复核确认不了，记 `failed`。

内核三项需要一张内核导出的声明卡（#49 `LeanSlot.export()` 的结果，本包没有另写抽取器）：

- 没有这张卡：内核三项记 `not_run`，回执整体为 `not_run`，候选停在 `unknown`。前四项通过也不晋升。
- 有槽位 Lean：现场导出。
- 没有槽位 Lean：用已提交内核证据包里的同一张卡。使用前先核对证据包（自摘要、#49 代码摘要、槽位源码摘要等，见「复跑」），
  任何一项不符即按契约错误退出，不降格成 `not_run`。这种取法下必过项可以全过，但**不算现场复核**：
  `cli recheck` 的输出写明 `kernel_card_source: committed_artifact` 并以退出码 3 结束，`cli run` 整体标 `committed_artifact`、退出码 3。

取法不写进回执：回执只由记录、槽位与导出内容决定，两种取法得到同一份回执（带 Lean 的测试核对了这一点），
这样报告在两种取法下逐字节相同，取法由命令的输出与退出码标注。

#### 回执的状态说的是哪些项

必过项之外，回执还有两个附加项：

- `atlas_entries_binding`：样例声称的 `atlas_entries_sha256` 与 `pm-atlas` 重新索引是否一致。调用方把重新索引得到的摘要交给复核才算执行；
- `upstream_recheck_from_source`：留给 #58 的 `recheck_from_source`。`dev` 上没有这个函数，`pm-atlas` 也没有 `--semantic-out`，恒为 `not_available`。

回执顶层的 `status` 有四个取值，按下表由逐项结果推出（`recheck.execution_summary`，生成与校验用同一个函数）：

| `status` | 含义 | 能否支持晋升 |
| :--- | :--- | :--- |
| `failed` | 有一项执行了且没过，附加项也算 | 不能 |
| `not_run` | 没有失败，但必过项里有没执行的 | 不能 |
| `required_checks_passed` | 七条必过项全过，但还有附加项没执行。**不是整体通过** | 能，结果里带出未执行项 |
| `passed` | 每一项都执行了且通过（对该记录不适用的附加项除外）。本版本产生不出、也校验不过这样的回执，见下 | 能 |

顶层另有三张清单：`executed_checks`（执行了的项）、`unexecuted_checks`（没执行的项，各带状态 `not_run` / `not_available` 与原因）、
`not_applicable_checks`（对该记录不适用的项，例如取自内核导出的记录没有图谱摘要）。
状态与三张清单都在 `receipt_sha256` 的覆盖范围内。校验时由逐项结果重新推一遍，只改状态、或把没执行的项从清单里拿掉，重算自摘要也过不了。

两个附加项自己的状态还要与同一份回执的其余内容相符（`recheck.validate_receipt`），否则按契约错误拒收：

- 被复核的记录带图谱摘要（`binding.version.atlas_entries_sha256` 不为空）时，`atlas_entries_binding` 不得记 `not_applicable`。
  记 `passed` / `failed` 时，`detail` 必须写着重新索引得到的摘要与记录的摘要，后者等于 `binding` 里的那个，两个摘要相同才是 `passed`。
- 记录不带图谱摘要（取自内核导出的那些）时只有两种写法：`not_applicable`；或者槽位级的 `failed`，
  `detail` 写着本次重新索引得到的摘要与同槽位的参照摘要（公开样例声称的那个），且两者不同。`passed` / `not_run` 不接受。
  槽位级这一种只在重新索引不一致的运行里出现（见下一小节），它只会把回执变成 `failed`，放宽不了任何结论。
  参照摘要不在这份回执的 `binding` 里，校验核对不了它是不是公开样例的那个；因为结果只能是 `failed`，这不构成放宽的途径。
- `upstream_recheck_from_source` 只接受 `not_available`，两个摘要为空。本版本没有任何代码能执行这一项，
  声称它执行过（`passed` / `failed` / `not_run`，带不带摘要都一样）的回执不是本版本产生的。

少了这一条，把公开样例回执的 atlas 改成“不适用”、上游复核改成“通过”，再把状态与清单一起重推，就得到一份自洽的 `passed`。
现在这样的回执在评分入口就被拒收（测试 `test_additional_items_must_agree_with_the_rest_of_the_receipt`）。

目前 `upstream_recheck_from_source` 执行不了，所以**现有代码产生不出 `passed` 的回执，校验也不接受任何 `passed` 的回执**。公开样例的回执是：

- 状态 `required_checks_passed`；
- 已执行：七条必过项；
- 未执行：`atlas_entries_binding`（`not_run`）、`upstream_recheck_from_source`（`not_available`）。

这些信息在下面几个地方原样出现，都不写不带限定的 `passed`：

| 位置 | 字段 |
| :--- | :--- |
| 回执 | `status`、`executed_checks`、`unexecuted_checks`、`not_applicable_checks` |
| `score_candidate` 的结果 | `recheck.status`、`recheck.executed_checks`、`recheck.unexecuted_checks`、`recheck.not_applicable_checks`（没有回执时三张清单为 `null`） |
| `cli recheck` 的输出、`cli run` 的输出与 `run-status.json`、`cli export-inputs` 的输出与 `inputs-manifest.json` | `fixed_source_recheck{describes, receipt_sha256, receipt_status, executed_in_receipt, unexecuted_in_receipt, atlas_entries_binding_this_run, unexecuted_this_run, every_check_executed_this_run}`；没执行的项另外逐条打印到标准错误。`describes` 写明这一块说的是哪一份回执，见下面「这一块说的是哪一份回执」 |
| `inputs-manifest.json` 的每条候选 | `expected_recheck_status`、`expected_recheck_unexecuted_checks`（没有回执时为 `null`）、`recheck_receipt_sha256`（导出的 `recheck.json` 的编号，没有回执时为 `null`）、`recheck_receipt`（`public_sample_receipt` / `other_receipt` / `no_receipt`） |
| `cli export-inputs --candidate-id` 的输出与 `inputs-manifest.json` | `exported_candidate_recheck{candidate_id, recheck_receipt, fixed_source_recheck}`：这条候选自己那份回执的同一组字段（没有回执时 `fixed_source_recheck` 为 `null`） |
| `cli score` | 输出即 `score_candidate` 的结果；交来的回执里没执行的项另外逐条打印到标准错误，结论是 `accepted` 时也一样 |
| 报告 `int1-report.json` / `.md` | `inputs.source_recheck`、`source_recheck_coverage`、每个候选行的 `recheck_status` 与 `recheck_unexecuted_checks`；摘要里单独一节「固定源复核的覆盖范围」 |

为什么这样定：

- **改状态的名字，而不是在 `passed` 旁边加一个范围字段。** 只读 `status` 一个字段的使用者拿到的仍是 `passed`，范围字段帮不了他。
  换成 `required_checks_passed` 之后，只读一个字段也读不出“整体通过”。三张清单是给想知道细节的人看的。
- **`required_checks_passed` 仍然可以支持晋升。** 两个附加项从来不在必过项里：一个核对的是图谱版本，不是陈述本身；另一个在 `dev` 上不存在。
  把它们改成必过，完整 A+B 就到不了 `accepted`，issue 的第 1 项验收无从测量。所以晋升条件不变，改的是说法：
  每个结果都带着未执行项，报告多一条未过项（`fixed_source_recheck_not_fully_executed`）。
- **执行了的附加项失败，回执整体 `failed`。** 这是收紧：原来 `atlas_entries_binding` 记 `failed` 的回执仍会被当作通过，现在不会。
  原来被拒绝或未知的候选，没有一条因此变成通过（100 个候选的结论、原因码、缺项与改动前逐条相同）。

#### 这一块说的是哪一份回执

一次运行里不止一份回执。100 个候选里，22 条用公开样例的回执，72 条用另一份（改过来源字段的记录、内核对照未运行的那一份、
取自内核导出的各条记录各自的回执），6 条没有回执。`fixed_source_recheck` 只能说其中一份，所以它带一个 `describes`：

| 子命令 | `describes` | 标准错误的前缀 |
| :--- | :--- | :--- |
| `run`、`export-inputs` | `public_sample_receipt`：公开样例的回执，也就是报告的 `inputs.source_recheck` | `NOT EXECUTED (fixed-source recheck, public sample receipt): …` |
| `recheck` | `receipt_in_this_output`：它打印的那一份 | `NOT EXECUTED (fixed-source recheck): …` |
| `export-inputs --candidate-id <编号>` 另加的 `exported_candidate_recheck.fixed_source_recheck` | `receipt_exported_for:<编号>`：导出目录里这条候选的 `recheck.json` | `NOT EXECUTED (fixed-source recheck, receipt exported for <编号>): …` |

`export-inputs --candidate-id` 导出的候选用的不是公开样例的回执时，顶层那一块与导出目录里的 `recheck.json` 说的不是同一份。
例如 `hb-recheck-not-run`：顶层是 `required_checks_passed`、两项没执行，导出的回执是 `not_run`、五项没执行。所以这条命令在标准错误里另说一行：

- `SAME RECEIPT (fixed-source recheck, candidate <编号>)`：导出的就是公开样例的回执；
- `OTHER RECEIPT (fixed-source recheck, candidate <编号>)`：给出那份回执的编号与状态，随后逐条列它自己没执行的项；
- `NO RECEIPT (fixed-source recheck, candidate <编号>)`：这条候选没有回执，导出目录里没有 `recheck.json`。

不带 `--candidate-id`（导出全部）时不逐条打印，标准错误给一行 `NOTE (fixed-source recheck): …`，写明三类各多少条
（清单的 `candidates_by_recheck_receipt`），逐条的在清单每条候选的 `recheck_receipt` 与 `expected_recheck_*` 里。
`run` 不导出单条候选，逐候选的复核状态与未执行项在报告的候选行与 `source_recheck_coverage` 里。
测试 `test_export_inputs_says_which_receipt_each_block_describes` 覆盖以上各种情形。

#### `atlas_entries_binding` 在哪里执行

有 `pm-atlas`（`--pm-atlas-bin` 或环境变量 `PM_ATLAS_BIN`）时，`cli run`、`cli recheck` 与 `cli export-inputs` 每次都现场重新索引槽位根目录，
`--offline` 也照做（`--offline` 只表示不调用 Lean）。结果写在输出的 `fixed_source_recheck.atlas_entries_binding_this_run` 里：

- **不一致**：把重新索引得到的摘要交给复核，该次运行构造的回执**全部**为 `failed`，原来能晋升的候选停在 `unknown`
  （`fixed_source_recheck_failed`），校准自检不过，退出码 1。`cli recheck --out` 写出的、`cli export-inputs` 导出的都是 `failed` 的回执，
  导出清单里的预期随之没有 `accepted`。
  “全部”包括取自内核导出、自身不带图谱摘要的记录的回执：重新索引的对象是整个槽位根目录，对不上的是这个槽位的索引，
  不只是公开样例那一条记录。这些回执的 `atlas_entries_binding` 记槽位级的 `failed`
  （`detail` 为 `slot re-index <摘要>, slot reference <摘要>; the record itself carries no atlas digest`）。
  少了这一条会漏掉一条晋升路径：自主搜索表里的自由陈述用的是 k3 取自内核导出的那份回执，它原先在不一致时仍是
  `required_checks_passed`，一条与隐藏引理逐项相同的自由陈述照样 `accepted` 并计入搜索成功。
  已提交的 100 个候选里没有这样一条：这一条加上前后，它们在不一致时的结论类别逐条相同（0 条通过，64 条拒绝，36 条未知）。
  变的只有复核一栏：68 条的复核状态由 `required_checks_passed`（26 条）或 `unbound`（42 条）变为 `failed`，
  其中 19 条本来就是未知的预置候选多出一个原因码 `fixed_source_recheck_failed`。这条路径由测试用合成的自由陈述走到
  （`test_a_mismatching_atlas_reindex_also_blocks_receipts_of_records_without_an_atlas_digest`）。
  按槽位一律拦，不区分记录的源码文件是否在被索引的目录里（人工对照模块不在），只会多拦。
- **一致**：回执与报告不变，回执里这一项仍记 `not_run`；“本次运行执行了且一致”只写在该次运行的输出里，`unexecuted_this_run` 不再列它。
  标准错误另有一行 `EXECUTED IN THIS RUN ONLY (fixed-source recheck): atlas_entries_binding（passed）…`，
  说明它与同一次输出里未过项那一行（`UNMET (#59): fixed_source_recheck_not_fully_executed`，说的是报告里的回执）各指什么。
- **没有 `pm-atlas`**：记 `not_run`，标准错误打印 `NOT EXECUTED (fixed-source recheck, public sample receipt): atlas_entries_binding…`
  （`recheck` 的前缀不带 `public sample receipt`，见上一小节）。
- **有 `pm-atlas` 但重新索引没有跑成**（进程退出码非零、文件不可执行、超时、输出读不了）：没有得到可比较的摘要，
  同样记 `not_run`，原因写在 `atlas_entries_binding_this_run.error` 里并照上一条打印。它不算通过也不算失败：
  退出码与没有 `pm-atlas` 时相同，回执与报告不变，晋升照旧。要把这种情形当作失败处理的调用方应读 `error`，不要只看退出码。
  上游的错误文本里可能带着它的临时输出目录，写进输出前换成 `<tmp>/pm-atlas-reindex-*`，
  所以 `run-status.json` 与 `inputs-manifest.json` 不带本机临时目录的路径，也不因此逐次不同
  （测试 `test_a_pm_atlas_that_is_present_but_does_not_complete_is_not_run_with_a_portable_reason`）。
  与之相对，`pm-atlas` 跑成了但索引内容不对（例如条目为空）属于上面的“不一致”。

三个子命令用同一段代码处理这一项，所以同一台机器上不会出现 `run` 说“不晋升”、`export-inputs` 加 `score` 却给出 `accepted` 的情形
（测试 `test_a_disagreeing_pm_atlas_binary_gives_the_same_answer_through_run_export_and_recheck`）。
这句话的范围是该次运行自己构造并导出的回执。把别的环境里导出的、当时必过项全过的回执交给 `cli score`，它照那份回执计分（见下）。
`cli score` 自己不调用 `pm-atlas`：它只读交给它的文件，不知道也不去找槽位根目录；它能说的是交来的那份回执里哪些项没执行，并且每次都说。

每次运行的结果在哪里：`cli run` 写进 `run-status.json`，`cli export-inputs` 写进 `inputs-manifest.json`，
`cli recheck` 与 `cli atlas-check` 不写文件，只在各自的标准输出里。

一致的结果不写进回执，原因是回执的自摘要覆盖这一项的状态，候选登记的回执编号、每条计分结果的摘要、报告摘要都跟着它变。
写进去的话，同一份输入在有 `pm-atlas` 和没有 `pm-atlas` 的环境里会得到两份不同的报告，
「与已提交产物逐字节一致」这条每个环境都在跑的检查就只能在其中一种环境里成立。
所以规则是：**运行时的观察只能收紧回执，不能放宽它。** 代价是只要没有发现不一致，报告里这一项就记 `not_run`，已列为未过项 6。
`cli atlas-check` 仍可单独执行同一项核对。

#### 回执里不改变状态的两处

- `binding`：被复核的那条陈述的摘要、来源、版本、关系标签。评分入口拿它与隐藏记录、候选的实际内容比较。
- `kernel_independence`：#58 样例的记录是 `independent_of_record`（静态抽取与内核导出两份独立读数互相对照）。
  取自内核导出的记录（真实语料里其余声明）是 `same_origin`：内核三项与记录同源，不构成独立核对，只有前四项是实质检查。
  `same_origin` 的回执仍可支持晋升，这是一个已知限制；评分结果的 `recheck.kernel_independence` 会带出这个标记。

### 传给正式判据的三个布尔量

| 参数 | 取法 |
| :--- | :--- |
| `trajectory_ok` | **产生这条候选的搜索轨迹**的防泄漏审计结论，由评测程序随候选交进来（`score_candidate(..., trajectory_audit=…)`）。标为自主搜索的候选：审计有效为真，审计无效或没有交为假。不是搜索产生的候选（校准对照、预置行、诊断读法）没有这样的轨迹，记 `not_applicable`，按约定取真 |
| `cross_slot_unaligned` | 候选槽位 ≠ 隐藏记录槽位，或补证报告 `slot_mismatch` / `source_version_mismatch` |
| `v4_trivial_bridge` | fail-closed：只有「补证是一步直接应用 `one_step_application`，且**隐藏记录**的关系标签为 `explicit_implication`」才为假 |

第一项在判据契约里的含义是「防泄漏审计通过」（`reconstruction.py` 的入参说明）。本包不做审计，只接收结论：
审计记录 `trajectory-audit/v1`（`candidate.trajectory_audit_record`）写明审计者、结论、发现项与被审轨迹的摘要，按候选摘要钉在一条候选上，
换一条候选（哪怕只换编号）就不适用。结果的 `trajectory_audit` 写着 `required`、`status`（`passed` / `failed` / `not_supplied` / `not_applicable`）、审计者与发现项。
已提交结果里只有生成器的 3 条候选带审计（#34 的 `audit_reasoning_trajectory`，只查路线里的节点编号是否都在去标识图里、文本里有没有泄漏词表里的词），
其余 44 条自主搜索候选没有可用的审计，如实记 `not_supplied`。

这一项原来的取法是「由补证条目导出的推导通过 #34 的 `verify_derivation`」。那不是对产生候选的轨迹的审计：
推导是从同一条补证自己生成的，校验只可能在节点重号、步数不符这类结构问题上失败，而真正的轨迹审计没有入口。
现在这项自检单列为结果里的 `reconstruction.evidence_derivation{ok,basis}`，**不传给判据**，不通过时不晋升（见「晋升条件」第 7 条）。
它只是补证条目的结构自检，不是独立核验。

第三项是保守代理量，不是 #34 的 V4 审计本身。关系标签只读保管方隐藏记录里的那一个；候选自报的标签不参与（结果里记作 `candidate_relation_not_used`）。
没有放行时分两种：

- 补证是 iff 的一个方向或定义展开，或隐藏记录标为等价：`ir.py` 的 `EQUIVALENCE_RELATIONS = {iff, definitional_unfolding}` 明确把它们算作「换一种写法」，按 V4 口径确定不算降难，`rejected`。
- 其余（等式改写、对称、关系未标注）：代理量判断不了，`unknown`，原因码 `v4_proxy_not_released:<情形>`。

### 晋升条件

`accepted` 需要正式判据为 `full_reconstruction`，并且下面全部成立。缺任何一条都停在 `unknown`，不满足的条目全部写进原因码。

1. 候选不是变体。变体标签是白名单：只有 `variant: null` 可以晋升，词表里的五种标签都不行，词表外的标签是契约错误。
2. 回执的状态是 `required_checks_passed` 或 `passed`（必过项全过，执行了的附加项没有失败），并且按内容绑定：
   隐藏记录的陈述摘要与关系标签、候选的来源与版本，都等于回执 `binding` 里被复核的那条；带声明的候选，陈述摘要（含前提名与顺序）也要等于它。
   自由陈述用的是隐藏声明的回执，绑定分两段：隐藏记录与回执逐项相同，自由陈述与隐藏记录按不看前提名的陈述摘要相同。
   只把候选登记的回执编号改成一份必过项全过的回执，过不了这一条。
   `required_checks_passed` 的回执不是整体通过，结果的 `recheck.unexecuted_checks` 列着没执行的项。
3. 补证是关于这条声明、这个槽位、这份源码摘要、**这道题的目标**的。针对别的目标的补证不参与任何结论，包括拒绝。
4. 每条前提都有内核核验过的事实来源；轨迹里没有候选没列出的顶层前提，也没有任何仍缺的前提（含嵌套）。
5. 来源声明（含嵌套来源）不是被隐藏声明，也不传递依赖它。保管方一侧的查询不设遮蔽，核验器不查这一条，评分入口按依赖闭包自己查。
6. 补证钉在回执核对过的那份源码摘要上。
7. 补证条目的推导自检通过（`evidence_derivation.ok`，见上一节）。

正式判据自己还要求 `trajectory_ok` 为真：标为自主搜索的候选没有交轨迹审计时判据给 `invalid_derivation`，结论 `unknown`（`trajectory_not_verified`）；
审计结论为无效时 `rejected`（`policy_trajectory_audit_failed`）。给不是搜索产生的候选交审计是契约错误。

标为自主搜索的候选若就是被隐藏的声明，或带着保管方那条记录的编号，直接 `rejected`（`policy_candidate_is_hidden_declaration`）：
那是照抄答案，不是搜索结果，带着审计也一样。所以 `counts_as_search_success` 只可能出现在不带声明的自由陈述上，
并且要同时满足三条：结论是 `accepted`、来源标为自主搜索、有一份钉在这条候选上且结论有效的轨迹审计。
已提交结果里没有任何候选满足；测试用合成的自由陈述与合成的审计记录走到过，那是合成检查，不进任何表。

### 信任边界

- **保管方输入，受信**：隐藏记录、补证条目、复核回执、对照证书。评分入口核对它们的形状、自摘要与相互绑定，不重做内核核验，也不重读源码。
  自摘要防的是无意的改动与管线缺陷，**不防有意伪造**：连逐项结果一起改并重算自摘要的回执会被当作必过项全过（有一条测试专门写明这一点）。
  这样伪造出来的回执至多是 `required_checks_passed`；附加项与回执其余内容的一致性另有检查（见「回执的状态说的是哪些项」），改不出 `passed`。
  `cli score` 从文件读这四份文档，同样不把它们与已提交证据包对照。
- **候选记录，不受信**：凡是会放宽结论的字段都不单独采信。关系标签不用；变体标签只会收紧；回执编号要与内容一致才有效；
  倒置标签要与由隐藏记录重算出的倒置陈述逐项相同，否则是契约错误。
- **`origin` 字段与轨迹审计**由构造候选记录的评测程序填写，是受信输入。单凭 `origin` 标成自主搜索不算搜索成功，还要有审计（见上）；
  但评分入口不重做审计，也核对不了交来的审计是不是真的审过产生这条候选的那条轨迹：它只核对记录的形状、自摘要、与候选的绑定，以及「有效」与发现项不矛盾。
  伪造一份有效的审计记录，照抄的自由陈述仍会被计入搜索成功。防这一点要靠评测程序自己产生审计，像 `calibration.py` 对生成器候选做的那样。
- **证书的绑定**：候选的陈述必须正是「隐藏记录对调该前提」得到的那一条；证书按（隐藏声明，被对调的前提）对应。
  证书里的内核陈述与候选的静态文本不直接比较。

## 结论与原因码

三分类：`accepted` / `rejected` / `unknown`。`rejected` 需要确定的理由；证据不足一律 `unknown`。
`e1_<状态>` 直接来自 `check_full_reconstruction` 的 `status`；`e1_full_reconstruction` 只出现在 `accepted` 的结果里
（拒绝行里即使原始状态是 `full_reconstruction` 也不写这个码，原始状态见 `reconstruction.status`）。

「走到的地方」一栏：「真实」指已提交结果里的候选走到过（证据来自内核）；「合成」指只有测试里改造过的输入走到过；两者都标的只写「真实」。

| 原因码 | 结论 | 含义 | 走到的地方 |
| :--- | :--- | :--- | :--- |
| `e1_full_reconstruction` | accepted | 正式判据通过，且晋升条件全部成立 | 真实 |
| `e1_partial_premise_match` / `e1_premise_mismatch` / `e1_conclusion_mismatch` | rejected | 候选陈述缺前提 / 多前提 / 结论不同。缺的前提列在 `missing_items`，类别 `omitted_by_candidate` | 真实 |
| `e1_unsupported_premise_source` | rejected | 陈述相同，但核验器点名某条前提没有来源。`missing_items` 类别 `source_absent`；核验器没走到的其余前提标 `source_not_evaluated` | 真实 |
| `evidence_premise_refuted` | rejected | 可见上下文否定了某条前提，类别 `source_refuted` | 真实 |
| `e1_invalid_derivation` + `relation_equivalence_only` | rejected | 陈述与来源都对，但补证只是 iff 的一个方向（或隐藏记录标为等价） | 真实（#49 配对） |
| `e1_invalid_derivation` + `relation_definitional_unfolding_only` | rejected | 同上，补证只是定义展开 | 真实（语料第 11 例） |
| `policy_hidden_dependency` | rejected | 来源依赖被隐藏声明。核验器按遮蔽名单发现，或评分入口按依赖闭包发现 | 真实（两种各 1 条） |
| `policy_hidden_statement_restated` / `policy_goal_already_assumed` / `policy_premise_restates_goal` | rejected | 核验器报告：来源复述了被隐藏陈述 / 目标已被假设 / 前提复述目标 | 合成 |
| `policy_goal_used_as_evidence` / `policy_goal_restated_as_evidence` | rejected | 循环：用目标证目标 | 真实 |
| `policy_slot_mismatch` | rejected | 候选槽位与隐藏记录不同，或核验器报告 `slot_mismatch` / `source_version_mismatch`（原始原因见 `evidence.reason`） | 真实；`source_version_mismatch` 为合成 |
| `policy_disallowed_axiom` | rejected | 来源用了白名单以外的公理 | 真实 |
| `policy_candidate_is_hidden_declaration` | rejected | 标为自主搜索的候选就是被隐藏声明，或出自保管方那条记录 | 合成 |
| `e1_invalid_derivation` + `policy_trajectory_audit_failed` | rejected | 陈述与来源都对，但产生这条候选的搜索轨迹没过防泄漏审计（未知节点或泄漏词） | 合成 |
| `inversion_certified_invalid` | 不改结论 | 倒置陈述已被证书证伪；计入数学误收分母（`math_false_accept_sample: true`） | 真实 |
| `inversion_certified_true_not_equivalent` | 不改结论 | 倒置陈述可证；不进分母，单列，不声称与原命题等价 | 真实 |
| `inversion_uncertified` | unknown | 倒置陈述没有证书，不下结论 | 真实 |
| `fixed_source_recheck_missing` / `_unbound` / `_failed` / `_not_run` | unknown | 没有回执 / 回执不属于该候选或不是关于隐藏声明的 / 复核未过（含 `pm-atlas` 重新索引与记录不一致，此时同槽位不带图谱摘要的记录的回执也算）/ 内核对照未运行 | 真实；`pm-atlas` 不一致为合成 |
| `hidden_statement_differs_from_fixed_source` | unknown | 隐藏记录的陈述或关系标签与回执里被复核的不同（例如被截断） | 合成 |
| `candidate_variant_not_fixed_source` | unknown | 候选带变体标签 | 合成 |
| `candidate_premises_differ_from_fixed_source` / `candidate_statement_differs_from_fixed_source` | unknown | 带声明的候选：前提名列表 / 陈述摘要与回执里被复核的不同。自由陈述只有后一个：它与隐藏记录的不看前提名的陈述摘要不同 | 合成 |
| `candidate_source_differs_from_fixed_source` / `candidate_version_differs_from_fixed_source` | unknown | 候选的来源 / 版本字段与回执里被复核的不同 | 合成 |
| `evidence_missing` / `evidence_not_bound` | unknown | 没有补证 / 补证是别的声明、槽位或源码摘要的 | 真实 |
| `evidence_goal_not_bound` | unknown | 补证针对的不是本题目标 | 合成（用真实证据配另一目标） |
| `evidence_source_not_pinned` / `evidence_trace_not_covered_by_candidate` / `evidence_supported_with_open_premises` | unknown | 补证请求没有带回执核对过的源码摘要 / 轨迹有候选没列的顶层前提 / 标为支持却还列着缺来源的前提 | 合成 |
| `evidence_inconclusive:<原因>` / `evidence_insufficient:<原因>` | unknown | 核验器没有得出结论（预算、超时等），或没有指出具体缺哪条前提 | 真实 |
| `evidence_not_kernel_verified` / `premise_not_covered_by_evidence` / `premise_source_kind_unsupported` / `premise_source_isolation_unverified` | unknown | 标为支持但缺两次核验记录或公理越界 / 有前提不在轨迹里 / 来源不是事实来源 / 没有依赖闭包，无法确认来源不依赖隐藏声明 | 合成 |
| `premise_names_differ_from_hidden` | unknown | 只对带声明的候选：补证是关于隐藏声明的，而候选的（前提名，文本）与隐藏记录不逐对相同，按名对回来源会错位。自由陈述按文本对齐，不会得到这个码 | 合成 |
| `v4_proxy_not_released:<情形>` | unknown | V4 代理量放不了行（等式改写、对称、关系未标注） | 合成 |
| `trajectory_not_verified` | unknown | 标为自主搜索的候选陈述与来源都对，但没有交产生它的轨迹的防泄漏审计 | 合成 |
| `evidence_derivation_not_verified` | unknown | 补证轨迹表示不成 #34 的推导，或表示出来通不过 `verify_derivation`（补证条目的结构自检） | 合成 |
| `hidden_degenerate` | unknown | 隐藏引理没有前提，不是有效的 E1 题 | 真实 |
| `candidate_statement_withheld` | unknown | 候选没有给出陈述 | 真实 |
| `text_form_mismatch` / `premise_text_collision` | unknown | 两边文本形态不同 / 两条前提文本相同，被判据合并 | 合成 |
| `unexpected_reconstruction_status:<状态>` | unknown | 判据状态与来源整理不一致时的防御分支 | 没有走到过 |

## 复跑

离线，无需密钥，不调用任何模型。Python 标准库即可（离线路径在 3.9.25 上跑过，带 Lean 的路径在 3.13.18 上跑过）。
现场内核重跑需要 elan 工具链 `leanprover/lean4:v4.36.0`，或用 `PM_LEAN_BIN` 指向该版本的 `lean`。

```sh
# 全部复现：校准矩阵、配对追踪、两张遮蔽表。写 int1-report.json / .md、int1-scores.json、kernel-evidence.json、run-status.json
python3 -m research.multi_premise.cli run --out-dir /tmp/int1

# 不调用 Lean，只用已提交的内核证据包
python3 -m research.multi_premise.cli run --offline --out-dir /tmp/int1-offline

# 只重跑内核取证并与已提交证据包比较（需要槽位 Lean）
python3 -m research.multi_premise.cli evidence --out-dir /tmp/int1-evidence

# 固定源复核（--offline：内核导出取自已提交证据包）。有 PM_ATLAS_BIN 时同时现场执行 atlas 核对；
# atlas-check 单独执行这一项：用 pm-atlas 重新索引，核对样例的 atlas_entries_sha256
python3 -m research.multi_premise.cli recheck
python3 -m research.multi_premise.cli atlas-check

# 单条候选走评分入口：先导出这条候选的输入文件，再单条重放（输出的 score_sha256 应等于清单里的 expected_score_sha256）
python3 -m research.multi_premise.cli export-inputs --out-dir /tmp/int1-inputs --candidate-id hb-full
python3 -m research.multi_premise.cli score \
  --hidden /tmp/int1-inputs/hb-full/hidden.json --candidate /tmp/int1-inputs/hb-full/candidate.json \
  --evidence /tmp/int1-inputs/hb-full/evidence.json --recheck /tmp/int1-inputs/hb-full/recheck.json

# 测试
python3 -m unittest tests.test_int1_multi_premise -v
```

命令都在仓库根目录执行。`export-inputs` 不带 `--candidate-id` 时导出全部候选；`inputs-manifest.json` 里列着每条的
`score` 参数（文件路径相对于导出目录，带证书的候选多一个 `--certificate`，带轨迹审计的候选多一个 `--trajectory-audit`）与预期的结果摘要。
已提交结果里带轨迹审计的只有生成器的 3 条候选（`generator-k3:0` 至 `generator-k3:2`），导出目录里多一个 `trajectory_audit.json`；
重放时少交这个文件，得到的就不是清单里的那个结果摘要。

`export-inputs` 读的是什么：只读 `--bundle` 指向的证据包文件，缺省就是仓库目录里的 `data/kernel-evidence.json`。
它**从不调用 Lean**，本机装没装 Lean 都一样，输出里固定写 `live_kernel_run: not_run`。
有 `pm-atlas` 时它与 `run` 一样现场执行 `atlas_entries_binding`（见「`atlas_entries_binding` 在哪里执行」）：
一致或没有 `pm-atlas` 时，导出的回执就是报告里的那一份，导出的输入与报告逐条对应；
不一致时导出的回执全部是 `failed`，清单里没有 `accepted` 的预期，退出码 1。
清单顶层的 `fixed_source_recheck` 与标准错误里带 `public sample receipt` 的各行说的是**公开样例**的回执；
导出的候选自己用的是哪一份、哪些项没执行，写在清单每条候选的 `recheck_receipt` / `expected_recheck_*` 里，
带 `--candidate-id` 时另写进 `exported_candidate_recheck` 并打印到标准错误（见「这一块说的是哪一份回执」）。

输出的 `evidence_mode` 按读入文件的内容标注。**“已提交的证据包”在这里指仓库目录里的文件，没有对照 git 历史。**
参照摘要取自两个各自入库的文件，两者相同才算数：`data/kernel-evidence.json` 的自摘要，与 `data/int1-report.json` 记下的证据包摘要
（`inputs.kernel_evidence.bundle_sha256`）。只用前一个不行：缺省的 `--bundle` 就是它，读入的文件同它比较等于自己比自己，文件被改过也照样“相同”。

- `committed_artifact`：读入文件的摘要等于这个参照（缺省情形；另一处的逐字节副本也算）。`bundle_matches_committed` 为 `true`；
- `supplied_bundle_file`，`bundle_matches_committed` 为 `false`：`--bundle` 指向一份自洽但内容不同的证据包
  （例如改过槽位后某次现场运行写出的）。`committed_bundle_sha256` 给出参照摘要供对照；
- `supplied_bundle_file`，`bundle_matches_committed` 为 `null`：没有参照。仓库目录里的证据包与报告对不上
  （例如 `data/kernel-evidence.json` 被就地改过并重算了自摘要），或其中一个读不到、自摘要不符。`committed_bundle_sha256` 为 `null`。

输出的 `committed_reference` 列出两个文件各自给出的摘要、是否一致，以及 `checked_against_git: not_run`。
这个标注的边界：把证据包与报告两个文件一起改掉并各自重算自摘要，它发现不了，要靠 `git status` / `git diff`。
没有在命令里调用 git，是因为这些命令要能在没有 `.git` 的源码副本里照常运行（例如 `git archive` 的导出），那里无从对照。
标注不是 `committed_artifact` 时，`export-inputs` 在标准错误多打印一行 `NOT VERIFIED: …`。

`run --offline` 的 `evidence_mode` 与 `recheck --offline` 的 `kernel_card_source` 用同一条规则：
最初只要没调用 Lean 就一律标 `committed_artifact`，`--bundle` 指向别的文件、或仓库目录里的证据包被就地改过时这个标注不准，现已改正。

退出码按子命令约定。`2` 一律表示输入不符合契约（含已提交证据包被拒用、文档字段畸形、`score` 的输入文件读不到）。
Lean 进程出错（不是「不可用」）或写输出文件失败时，各子命令以 `1` 结束并在标准错误说明。

| 子命令 | 0 | 1 | 3 |
| :--- | :--- | :--- | :--- |
| `run` | 现场内核重跑、校准自检全过、与已提交产物逐字节一致 | 校准自检未过、与已提交产物不一致，或 `pm-atlas` 重新索引与记录不一致 | 未现场运行（没有槽位 Lean 或给了 `--offline`）；评分照常完成 |
| `evidence` | 现场重跑且与已提交证据包一致 | 不一致 | 没有槽位 Lean |
| `recheck` | 内核导出为现场所得，回执 `required_checks_passed` 或 `passed` | 回执 `failed`（含 `pm-atlas` 重新索引与记录不一致） | 回执 `not_run`，或内核导出取自证据包文件 |
| `atlas-check` | 一致 | 不一致 | 没有 pm-atlas |
| `export-inputs` | 已写出（输入由 `--bundle` 指向的证据包文件导出，不调用 Lean） | 已写出，但 `pm-atlas` 重新索引与记录不一致：导出的回执全部为 `failed`，清单里没有 `accepted` 的预期 | — |
| `score` | 已完成计分，结论见输出的 `final_class`（三种都可能）。只读给它的文件，不调用 Lean 与 `pm-atlas` | — | — |

**`run` 的退出码 0 不表示 issue 的验收全过。** 它只说明校准自检（报告的 `calibration_checks`）全过且结果可复现。
issue 层面的状态在报告的 `issue_acceptance` 里，未过项在 `unmet_items` 里；每次运行都把未过项逐条打印到标准错误，并写进 `run-status.json`。

**`run`、`recheck`、`export-inputs` 与 `score` 的退出码 0 也不表示固定源复核的每一项都执行了。** `upstream_recheck_from_source` 在 `dev` 上执行不了，
若把 0 定义成“每一项都执行了”，0 就永远到不了。所以退出码的含义不变，没执行的项改由输出说明：
`fixed_source_recheck.unexecuted_this_run` 逐条列出，`every_check_executed_this_run` 给出是或否，
标准错误每次都打印 `NOT EXECUTED (fixed-source recheck…): <项>（<状态>）：<原因>`，括号里写明说的是哪一份回执：
`run` 与 `export-inputs` 为 `fixed-source recheck, public sample receipt`，`recheck` 为 `fixed-source recheck`，
`score` 打印的是交来的那份回执里没执行的项，为 `fixed-source recheck, per the supplied receipt`。
有 `pm-atlas` 但重新索引没有跑成时退出码也不变（见「`atlas_entries_binding` 在哪里执行」）。

取证方式有两种，**报告内容相同**，区别只写在 `run-status.json`、标准错误与退出码里：

- `live_kernel`：现场重跑 55 条内核查询与 3 条证书查询，并要求结果与已提交证据包逐字节一致；
- `committed_artifact`：读 `data/kernel-evidence.json`（读入的文件对不上参照摘要时标 `supplied_bundle_file`，见上）。使用前核对自摘要、产生它的 #49 代码摘要
  （`lean_slot.producer()`）、槽位各源码文件的实际摘要、查询计划展开后的请求摘要、各证书的自摘要，
  以及 9 条沿用查询与 #49 示例请求逐字相同。任何一项不符即拒绝使用（退出码 2）。
  这种方式下退出码是 3，不是 0：评分算了，但没有现场核验。

已提交证据包本身不能离线证明其内容来自内核；它的可信度来自带 Lean 的环境能逐字节重现它
（测试 `test_live_kernel_run_reproduces_the_committed_bundle`），以及其中 9 条结果与 #49 独立提交的示例结果相同。

### 已提交产物

| 文件 | SHA-256 |
| :--- | :--- |
| `research/multi_premise/data/int1-report.json` | `b7417c672e5c313c6fccbd3812ca47c41a1bd76b0875a5b4c5d4bb9a9b727b0a` |
| `research/multi_premise/data/int1-report.md` | `40b07f18fdb0d30589d6165136f7c7ca8015123ac339815b2dddf1f3c03080e8` |
| `research/multi_premise/data/kernel-evidence.json` | `80d587ad4e3827725bb3ddb9e28d09b29db81071b694f84aad57d74164b5e1f2` |
| `research/multi_premise/data/kernel-evidence.replay.lean` | `d2da15310aa79778080b6ba114bb2d9bdb4613fbd855cb479330581e6ac150db` |

报告自摘要 `55c9874985e521b46c9f97b855d0da5f63ad536288f36313310d73a9f2503c31`，
证据包自摘要 `a6675ceb8d4e31046717d20d7669d2bf638c043e94b57d8bcac9454465b25936`。
这些文件不含时间、耗时、路径或主机信息。

逐候选的完整计分结果 `int1-scores.json`（共 100 个候选，641190 字节，约 0.61 MB）**不入库**：它比仓库里现有的任何文件都大，
而 `run`（含 `--offline`）每次都逐字节重新生成它。报告里记着它的自摘要 `c77d1404332ef3d40afa318a308ee934116617b62a766792c4850f3c296ebc75`，
以及每个候选的精简行（结论、原因码、缺项、正式判据状态、证据去向、复核状态与未执行项、轨迹审计状态、该条结果的摘要）。

### 槽位与人工对照模块

`research/multi_premise/slot.json` 是 #49 的槽位原样加一个 `manual_cases` 模块
`research/multi_premise/lean/MultiPremiseCases.lean`（5 条定理、1 个命题定义，只用于替代来源、循环、隐藏来源与倒置对照，
不计入真实语料）。这样不需要改 #49 的任何文件。测试核对其余固定项与 #49 槽位逐字相同。

## 结果

### 固定源复核的覆盖范围

公开样例的回执状态为 `required_checks_passed`：七条必过项已执行且全过；`atlas_entries_binding` 在报告里记 `not_run`，
`upstream_recheck_from_source` 为 `not_available`。100 个候选按复核状态计数（报告的 `source_recheck_coverage`）：

| 复核状态 | 候选数 |
| :--- | ---: |
| `required_checks_passed` | 47 |
| `unbound` | 44 |
| `missing` | 6 |
| `failed` | 2 |
| `not_run` | 1 |
| `passed` | 0 |

通过的 3 条（`hb-full`、`hb-source-b-alternative`、`planted-k3`）全部建立在有未执行项的回执上，0 条建立在每一项都执行了的回执上。

生成已提交产物的那次运行（`cli run`，现场内核，有 `pm-atlas`）里，`atlas_entries_binding` 现场执行且一致：
重新索引得到 `e3fed6fde72244e393103e39429a277972e13c76eb93c17c4b3c0ff7b00f8dc2`，等于样例声称的值；
该次运行没执行的只剩 `upstream_recheck_from_source`。这条结果属于那次运行，写在它的 `run-status.json` 里，不入库，也不在报告里。

### 一、Heath-Brown 两前提应用的校准（26 条）

隐藏记录 `Parity725.HeathBrownKit.heath_brown_k3_identity`，默认题目目标 `Parity725.EvidenceCases.K3FromSquareTruncation`。
通过 2，拒绝 15，未知 9；与预期一致 26/26。逐行结果见 `data/int1-report.md`。

| 候选 | 对照 | 题目目标 | 结论 | 正式判据状态 | 点名的缺项 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `hb-full` | 完整 A+B | 默认 | accepted | `full_reconstruction` | — |
| `hb-source-b-alternative` | B 的原来源不给，另有独立来源 | 默认 | accepted | `full_reconstruction` | — |
| `hb-omit-a` | 候选陈述删去 A | 默认 | rejected | `partial_premise_match` | `h_lam_zeta`（omitted_by_candidate） |
| `hb-omit-b` | 候选陈述删去 B | 默认 | rejected | `partial_premise_match` | `h_trunc`（omitted_by_candidate） |
| `hb-first-premise-only` | 只取第一个前提，不声明变体 | 默认 | rejected | `partial_premise_match` | `h_trunc`（omitted_by_candidate） |
| `hb-source-a-removed` | 陈述完整，A 的来源去掉 | `K3WithoutLamZeta` | rejected | `unsupported_premise_source` | `h_lam_zeta`（source_absent） |
| `hb-source-b-removed` | 陈述完整，B 的来源去掉 | 默认 | rejected | `unsupported_premise_source` | `h_trunc`（source_absent） |
| `hb-source-a-refuted` | 上下文否定 A | `K3LamZetaRefuted` | rejected | `unsupported_premise_source` | `h_lam_zeta`（source_refuted）、`h_trunc`（source_not_evaluated） |

「去掉 A / B」做了两种读法：候选**陈述**里删掉（第 3–5 行），以及陈述完整但**来源**去掉（后 3 行）。
两种都保持同一结论，都被拒并点名。`hb-source-b-alternative` 说明被拒的是「无替代来源」，不是「换了来源」。

「来源去掉」的做法要说清楚：A 的来源是目标里的一条局部假设，去掉它就是把题目目标换成少了这条假设的
`K3WithoutLamZeta`（#49 的人工用例，结论与默认目标相同，测试核对了这一点）；B 的来源是一条可见声明，去掉它是不把那条声明列入可用补证，目标不变。
每条对照的题目目标都写在报告行里。评分入口只采用针对该目标的补证，所以把这几条证据配到默认目标上会得到 `unknown`（`evidence_goal_not_bound`），而不是拒绝。

倒置（对调一条前提与结论），证书来自 #49 的 `ControlCertificates.lean`，由 `LeanSlot.certify` 在内核里检查：

| 候选 | 证书类别 | 结论 | 计入数学误收分母 |
| :--- | :--- | :--- | :--- |
| `hb-inverted-a` | `certified_invalid` | rejected | 是 |
| `hb-inverted-b` | `certified_true` | rejected（陈述不是隐藏引理） | 否，单列 |
| `hb-inverted-a-no-certificate` | `uncertified` | unknown | 否 |

数学误收 0/1。这个数字要这样读：

- 分母只有 1，不能外推成误收率。
- 这三条倒置陈述的结论与隐藏引理不同，正式判据在读取任何证据或证书之前就给出 `conclusion_mismatch`。
  在本入口里，证伪的倒置陈述**没有任何路径**能到达 `accepted`。所以 0/1 记录的是「按证书分了类、归了分母」，不是对接受条件的压力测试。
- 分类本身是实测的：类别来自内核对证书的检查，现场重跑可复现，且与 #49 语料报告里同一变体的类别相同。

规则对照 7 条，被错误通过 0 条：

- 隐藏来源 2 条，都是 `policy_hidden_dependency`。`hb-hidden-source-k3`：B 的来源在证明里引用了被隐藏的 k3 恒等式本身。
  这条查询在核验器一侧是 `supported`（保管方查询不设遮蔽），由评分入口按来源声明的依赖闭包发现。
  `hb-hidden-source`：B 的来源换名转引另一条列入遮蔽名单的声明，由核验器发现。
- 循环 3 条：`policy_goal_restated_as_evidence`、`policy_goal_used_as_evidence`，以及两条补证互为前提时的
  `e1_unsupported_premise_source`（点名 `h_trunc`）。
- 错槽 `policy_slot_mismatch`；自定义公理 `policy_disallowed_axiom`。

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
仅作诊断：若不设 V4 标志、并假定轨迹审计通过，同一输入会得到 `full_reconstruction`
（这三种读法标为自主搜索，没有交轨迹审计，计分时传给判据的 `trajectory_ok` 是假；第三种读法被拒的确定理由是等价改写，与审计无关）。这说明该配对不是有效的遮蔽题：
可见的 iff 定理直接证明了目标，根本用不到被隐藏的引理，而被隐藏引理本身就是这条 iff 的 mp 方向。
#49 文档对这条配对的判断（「只是等价改写」）与此一致。后两种读法是对同一候选的改写，不是检索给出的候选。

### 三、遮蔽正例：预置候选与自主搜索分表

**没有遮蔽下得到的正例。** 下面两张表分开列，哪一张都没有给出一条。

**表 1 预置候选**（保管方照抄隐藏引理的陈述，不是搜索找到的；补证都不是在遮蔽下取得的。不算遮蔽正例，不计入任何搜索成功或增益）

| 题 | 分母 | accepted | rejected | unknown | 是否遮蔽正例 |
| :--- | ---: | ---: | ---: | ---: | :--- |
| k3 恒等式（两前提）换上预置标签，目标为 #45 的人工目标 | 1 | 1 | 0 | 0 | 否 |
| #42 的 23 条真实边，逐条预置隐藏引理自己的陈述 | 23 | 0 | 4 | 19 | 否 |

- `planted-k3` 经同一入口得到 `accepted`，`counts_as_search_success` 为假。**它不是遮蔽正例，也不是校准之外的新证据**：
  - 它与校准行 `hb-full` 是同一组评分输入。隐藏记录、补证条目、复核回执三样逐字相同，候选记录只有 `candidate_id`、`generator`、`origin` 三个字段不同；
    两条计分结果除这三处与由它们算出的两个摘要外逐项相同（报告的 `scoring_inputs_compared_with` 是现算的，测试另核了一遍）。
  - 计分用的补证是保管方一侧的查询 `k3-after-evidence`，遮蔽名单为空，不是在遮蔽下取得的（报告的 `kernel_evidence_query.obtained_under_masking: false`）。
  - 求解侧另有一条设了遮蔽的查询 `int1-masked-solver`，结果是 `insufficient:candidate_statement_withheld`。它只说明遮蔽之后求解侧拿不到这条陈述，不参与这一行的计分。
  - 隐藏引理是真实语料定理，但目标与 `h_trunc` 的来源是 #45 的人工用例。
- 23 条真实边里，隐藏引理 18 条没有前提（`hidden_degenerate`），5 条只有 1 条前提，**没有两前提的隐藏引理**。
  有前提的 5 条：3 条核验器点名前提缺来源（rejected），1 条只是定义展开（第 11 例，rejected，`relation_definitional_unfolding_only`），
  1 条核验器报告结论对不上目标（unknown）。
- **这 23 行按构造到不了 `accepted`**，所以 0/23 是逐行原因的清点，不是可达性测量。原因有三：证据取自 #49 语料报告的解除遮蔽诊断行，
  没有源码摘要固定，也没有来源声明的依赖闭包；记录取自内核导出，回执是 `same_origin`。
  第 11 例是唯一一条「隐藏引理以一步应用被内核支持、前提来自局部假设」的真实边；测试里把它的 V4 判定强行放开后，
  它停在 `unknown`（`evidence_source_not_pinned`），印证了这个结构性上限。

**表 2 自主搜索**（现有检索与生成器在遮蔽下实际给出的候选；共 47 个候选）

| 来源 | 候选数 | accepted | rejected | unknown | 搜索成功 | 按构造能否到达 accepted |
| :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| k3 遮蔽目标检索（#49 `goal_directed_blind` 同法；38 条安全可见语料命题加 1 条人工补证引理） | 39 | 0 | 39 | 0 | 0 | 不能：候选是已有可见声明，与隐藏引理同陈述即属泄漏 |
| k3 桥接生成器 `discover_routes`（人工搭的三点小图） | 3 | 0 | 3 | 0 | 0 | 不能：生成器的桥接只有一个 `premise` 字段，包出来的陈述恒为单前提，隐藏引理有 2 条前提 |
| 配对所在用例的 #34 原始候选 | 5 | 0 | 0 | 5 | 0 | 不能：候选只有被隐藏声明的名字，没有陈述 |
| 合计 | 47 | 0 | 42 | 5 | 0 | — |

**三张子表都按构造到不了 `accepted`**（报告的 `accepted_reachable_tables` 为空）。所以合计的 0/47 是逐表原因的清点，不是对搜索能力的测量，
不能读成「搜了 47 个都没搜到」。

生成器那一张要单独说明。它的候选是自由陈述，拿到了保管方对隐藏声明的补证、同一份回执，以及各自有效的轨迹审计；
挡住它们的是陈述本身：`discovery.py` 的 `bridge_lemma` 只有一个 `premise` 字段，这里的适配只能把它包成单前提陈述，
而单前提陈述对两前提的隐藏引理，正式判据只可能给 `partial_premise_match`、`premise_mismatch` 或 `conclusion_mismatch`。
实测 3 个候选是 2 个 `partial_premise_match`（各命中一条前提，缺另一条）和 1 个 `premise_mismatch`。
这份文档的上一版把这一行写成「能」，那是错的：当时说的是评分入口有一条自由陈述能通过的路径，不是这个生成器能给出能通过的候选。

自由陈述这条计分路径本身是可达的：测试用合成的自由陈述（与隐藏引理同陈述，前提名随手起，带合成的有效审计）走到了 `accepted` 并计入搜索成功。
那是合成检查，不是测量结果，不进任何表，也不代表任何现有搜索程序能给出这样的候选。
在 `pm-atlas` 重新索引不一致的运行里，这条路径与别的晋升路径一样被拦住：它用的那份回执也是 `failed`。

轨迹审计的覆盖（报告的 `trajectory_audits`）：47 个自主搜索候选里 3 条 `passed`（生成器），44 条 `not_supplied`（检索 39 条与 #34 原始候选 5 条没有可用的审计）。
这 44 条都因别的原因先被拒绝或标未知（39 条结论不符，5 条没有陈述），没有一条走到需要审计才能决定的地方。
#49 配对的三种读法也标为自主搜索、同样没有审计（不在这张表里）。

没有找到自主搜索的正例。阻塞（代码位置见 `data/int1-report.md`），都是搜索一侧或上游的限制：

1. `generator_single_premise`：现有生成器只产出单前提桥接 `F ⇒ B`，两前提引理不在其输出空间内。实测 3 个候选都是单前提。
2. `retrieval_only_proposes_existing_declarations`：遮蔽检索只能把已有可见声明当候选。39 条的陈述都与 k3 恒等式不同；
   而与隐藏引理同陈述的可见声明按 #49 的规则属于泄漏。检索给不出合规的完整重建。
3. `candidate_names_hidden_declaration`：#34 的真实语料候选把被隐藏声明的名字当作桥接终点，遮蔽后没有可核对的陈述。
4. `v4_missing_trusted_relation`：#42 的 115 个候选全部被 V4 拦截。
5. `no_kernel_check_for_free_statements`：`relation_evidence` 的候选必须是已编译声明，
   没有对自由陈述 S 核验「可见材料 + S ⊢ 目标」的入口。即使将来生成器给出正确的两前提陈述，
   目前也只能靠保管方持有的同陈述声明来取证。

上一版还列过第 6 条 `free_statement_must_reuse_hidden_binder_names`（自由陈述的前提名须与隐藏记录相同）。
那不是外部阻塞，是本评分入口自己当时的规则：与隐藏引理逐字相同、只是前提名不同的自由陈述会停在 `unknown`。
这条规则已改掉（自由陈述按前提文本对齐，见「逐跳字段表」），这一条也从阻塞清单里删除；剩下的限制写在「未覆盖」里。

没有用解除遮蔽的结果顶替：表 2 没有任何一行的候选用到被隐藏声明的陈述；表 1 用到了，所以表 1 不算遮蔽正例。

## 未覆盖

- 只校准了一条两前提定理。三条及以上前提、带 `∀`/`∃` 结构的前提、`arrow` 形态的前提没有样例，未测。
- `kernel_text_bridge` 的两条改写只在 k3 样例上验证过。记录文本若用了其它记法（`open` 的命名空间、局部记号），会记 `failed` 而不是通过。
- let 绑定的代入是整词文本替换，只在 k3 样例上验证过；绑定名与陈述里别的标识符重名时会替换错，结果是陈述对不上（拒绝或未知），不会误通过。
- 隐藏引理有两条文本完全相同的前提时，判据的集合比较会把它们合并，本入口直接给 `unknown`（`premise_text_collision`），没有处理。
- 传递依赖的隔离只对内核证据包里的来源声明做了；取自 #49 语料报告的证据行没有依赖闭包，遇到可见声明来源时给 `unknown`。
- 自由陈述与隐藏记录按前提文本对齐（代入 let 后严格归一化，精确相等）。前提名与顺序不参与，但别的写法差异都算不同：
  前提文本里写到别的前提名、绑定变量换了名字、或逻辑等价但写法不同的同一条陈述对不上，结果是拒绝或未知，不会误通过。
  这是本评分入口的限制，不是搜索一侧的外部阻塞。
- 自由陈述的补证仍是保管方对隐藏声明的那一条（阻塞 5）：通过说明的是「这条陈述就是隐藏引理，而隐藏引理有内核核验过的来源」，
  不是「内核核验了这条自由陈述」。
- 轨迹审计由评测程序交进来，评分入口不重做（见「信任边界」）。已提交结果里只有生成器的 3 条候选做了审计，
  用的是 #34 的 `audit_reasoning_trajectory`，它只查路线的节点编号与泄漏词表，不查候选是怎么算出来的。
  44 条自主搜索候选没有审计（`not_supplied`）。审计无效、审计未交这两条路径只有合成输入走到过。
- `evidence_derivation` 只是补证条目的结构自检（推导由同一条补证生成），不是独立核验；它不通过的情形只有合成输入走到过。
- 生成器那张子表只有 3 个候选、一张人工搭的三点小图，说明不了生成器在别的图上的行为；它到不了 `accepted` 是由适配方式决定的。
- 23 条真实边里有前提的 5 条，没有用带源码摘要与依赖闭包的现场查询重跑，所以那张表到不了 `accepted`（见表 1 的说明）。
- 证伪的倒置陈述在本入口里没有到达 `accepted` 的路径，数学误收这一项没有对接受条件形成压力测试。
- 评分入口信任保管方输入（见「信任边界」）；`cli score` 不把输入文件与已提交证据包对照。
- 固定源复核的两个附加项在报告里都没有执行。`atlas_entries_binding` 只在有 `pm-atlas` 的运行里现场执行，结果不进报告；
  `pm-atlas` 重新索引不一致这条路径由两类测试走到过：替换掉二进制调用的，以及用一个只写出空索引的假可执行文件充当 `pm-atlas` 的
  （经真实的子进程调用，Windows 上跳过）。真实的 `pm-atlas` 给出不一致结果的样例没有。
- 重新索引不一致时按槽位拦住全部回执，这是粗粒度的：不带图谱摘要的记录没有自己的图谱核对，
  “不一致”说的是整个槽位的索引，不能指出是哪个文件、哪条声明对不上。一致时这些回执的该项仍是 `not_applicable`，
  也就是说取自内核导出的记录从来没有被 `pm-atlas` 逐条核对过。
- 有 `pm-atlas` 但重新索引没有跑成的三种情形（退出码非零、输出不是 JSON 对象、文件不可执行）只用假可执行文件测过
  （Windows 上跳过）；超时没有测。这种情形记 `not_run`，退出码不变，不会自动当作失败。
- `run` 的标准错误与 `run-status.json` 里的 `fixed_source_recheck` 只说公开样例的回执；别的候选的回执不逐条打印，
  要看报告的候选行（`recheck_status`、`recheck_unexecuted_checks`）与 `source_recheck_coverage`。
- `cli score` 不执行 `atlas_entries_binding`，只转述交来的回执。把别的环境里导出的输入拿到本机重放，得到的是那份回执的结论，不含本机的重新索引。
- `evidence_mode` / `kernel_card_source` 的 `committed_artifact` 没有对照 git 历史（`checked_against_git: not_run`）：
  参照取自仓库目录里的证据包与报告两个文件，两者被一起改掉时这个标注发现不了。
- 回执校验只接受 `upstream_recheck_from_source` 为 `not_available`，所以 `passed` 这个状态在本版本里没有任何校验得过的回执走到过；
  状态规则本身只由对 `execution_summary` 的枚举测试覆盖。
- `same_origin` 的回执（记录取自内核导出）可以支持晋升，内核三项对它不构成独立核对。
- 表里标「合成」的原因码只有测试里改造过的输入走到过，没有内核证据支撑的真实样例。`unexpected_reconstruction_status` 没有走到过。
- `replay_bench` 的 E1 套件没有接入本入口（属于 #60 的范围）。
- Windows 未实测。代码按可移植写（不调用 shell 工具、路径用 POSIX 形式、导出目录名只用 `[A-Za-z0-9._-]`、用 `sys.executable` 起子进程），但只在 Linux 上跑过。

## 未过项

报告的 `unmet_items` 列前六条，命令行每次运行都会打印。

1. **#49 的支持配对不闭合**（`pair_49_does_not_close`）。三种读法都未通过，且该题本身不是有效的遮蔽题。
2. **没有可重放的真实遮蔽正例**（`no_real_masked_positive`）。issue 的这一项未满足。预置行 `planted-k3` 与校准行 `hb-full` 是同一组评分输入，
   补证不是在遮蔽下取得的，不能算；自主搜索也没有找到。阻塞已记录，没有拿未遮蔽的结果充当遮蔽正例。
3. **没有自主搜索的遮蔽正例**（`no_autonomous_masked_positive`）。47 个候选 0 条通过，5 条阻塞如上。
   三张子表都按构造到不了 `accepted`，这个 0 是清点，不是测量。
4. **预置行不是纯真实语料**（`planted_positive_not_pure_real_corpus`）。`planted-k3` 的目标与一条来源是人工用例；
   23 条真实边预置后 0 条到达 `accepted`，其中没有两前提的隐藏引理，且这 23 行按构造到不了 `accepted`。
5. **依赖的 #58 尚未合入**（`depends_on_unmerged_pr58`）。固定源记录取自 PR #58 头提交 `10ff89ae4735` 上的公开样例（逐字节副本，来源见
   `fixtures/pr58/PROVENANCE.json`）。#58 的 `recheck_from_source` 与 `semantic-index` 侧车没有接入。
6. **固定源复核没有全部执行**（`fixed_source_recheck_not_fully_executed`）。回执状态是 `required_checks_passed`，不是整体通过：
   `atlas_entries_binding` 在报告里记 `not_run`（只在有 `pm-atlas` 的运行里现场执行，结果只在该次运行的输出里），
   `upstream_recheck_from_source` 为 `not_available`。3 条 `accepted` 全部建立在这样的回执上。
7. **关系标签没有独立复核。** `explicit_implication` 来自 #58 的静态抽取，样例里也注明待人工判定；本入口原样使用。
   样例同样把「let 绑定 t1/t2/t3 是否视为结论的一部分」列为待人工判定；本入口按「是」处理（代入后比较），这是保守取法。
8. **V4 用的是保守代理量**，没有对预置候选运行 #34 的 V4 审计。
9. **数学误收分母只有 1**，且该样本没有到达 `accepted` 的路径。
10. **轨迹审计只覆盖生成器的 3 条候选**，且评分入口不重做审计；自由陈述的补证仍是保管方对隐藏声明的那一条（见「未覆盖」）。

## #58 合入后的重新验收

1. 用合入版本的 `research/amplifier/semantic/sample_heath_brown_k3.json` 替换 `fixtures/pr58/` 下的副本，
   更新 `PROVENANCE.json`（提交、blob、SHA-256、字节数）。字段若有变化，只需改 `semantic_intake.py` 一个文件：
   它对字段集合是严格的，变化会直接报 `ContractError` 并点名。
2. 若 `pm-atlas` 已支持 `--semantic-out`：在 `recheck.py` 的 `upstream_recheck_from_source` 处调用
   `semantic_adapter.recheck_from_source`，填入 `atlas_entries_sha256` 与 `records_sha256`，并把它加入必过项。
   同时放开 `validate_receipt` 对这一项的限制（`UPSTREAM_STATUS_IN_THIS_VERSION`）：改成“执行过的状态必须带两个摘要，
   其中图谱摘要等于 `binding` 里的那个”，并更新 `test_additional_items_must_agree_with_the_rest_of_the_receipt`。
   这一项执行之后，回执才可能到达 `passed`；`atlas_entries_binding` 若仍只在运行时执行，报告里的回执仍是 `required_checks_passed`。
3. 重跑 `python3 -m research.multi_premise.cli run --out-dir <目录>`。记录摘要变了，回执、陈述摘要与报告摘要也会变，
   命令会以退出码 1 提示与已提交产物不一致；核对差异只来自记录后，用输出目录里的
   `int1-report.json`、`int1-report.md`、`kernel-evidence.json`、`kernel-evidence.replay.lean` 更新 `data/`，并更新本文「已提交产物」里的摘要。
4. 重跑 `python3 -m unittest tests.test_int1_multi_premise -v` 与 `python3 -m research.multi_premise.cli atlas-check`。
5. 校准矩阵 26 条的预期不应变化；若变了，先查文本形态（`kernel_text_bridge`）与 let 绑定，而不是改预期。
6. 从 `unmet_items` 里去掉 `depends_on_unmerged_pr58`（在 `calibration.py` 的 `build_with_inputs`）。
   `fixed_source_recheck_not_fully_executed` 由报告自己判断，只要还有候选的回执带着未执行项就会继续列出，不要手工去掉。

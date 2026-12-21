# #26 v2.1 · M2 组合搜索、工具发明、熔断调度与 `E1`/`E2`/`E3` 回放说明

本文件记录 `feat/725-26-m2-discovery-and-replay`（基于 M1 PR `#28`）交付的 **M2 核心能力**、CLI 用法与本机实测基线。

## 1. 新增模块（全部零新增第三方依赖）

1. **`research/amplifier/discovery.py`（独立 `Route Discovery Engine`）**：
   - `forward_expand`（从已知前提出发正向推演）与 `backward_expand`（从目标 `G` 反向展开充分条件前沿）；
   - **三轮审计修复（多前提误闭合，P0）**：闭合判定改为严格 AND 推导的最小不动点 `derive_closure`（第 r 轮只用前 r−1 轮已推出的事实触发定理，**全部前提**都须已推出；循环依赖如 `B ⇒ C`、`C ⇒ B` 无法自证，自引用 `(A, G) ⇒ G` 不闭合）。`has_closed_route`、交汇点、路线重建与排序全部基于该闭包；每条闭合路线输出完整推导 `derivation`（`steps` 按拓扑序，叶子为 `available_fact`，其余为 `theorem` 步并列出全部前提步号），交汇但缺前提的情形记入 `rejected_meets`（`meet_fact` + `missing_premises`），桥接带 `bridge_closes_goal_if_proved`。独立的小型验真器 `research/amplifier/derivation_check.py::verify_derivation` 与搜索代码分离，单测用它复核每条闭合路线（每个叶子都是已知事实、每个定理步的结论与**全部前提**逐一匹配、最后一步为目标）。闭合匹配用**严格归一化** `normalize_statement_strict`：不做大小写折叠、不折叠 Unicode 上下标、不把 `x ≤ 3` 并成 `x < 4`，`decl:` 事实精确匹配；宽松归一化 `normalize_statement_for_equivalence` 只用于 V4 判等。两者都支持绑定谓词（`∀ n ∈ S, …`、`∀ n > 2, …`、`∃ x ∈ S, …`）与大算子（`∑ i in range n, …`）。**四轮加固**：绑定变量规范名改用输入中不可能出现的名字空间（`\x00v0`，`_clean_text` 会剔除全部控制字符），杜绝自由变量 `_v0` 被 α-捕获（`forall x, R x _v0` 与 `forall y, R y y` 不再相等）；`verify_derivation` 采用**双重判等**——除严格归一化外，还要求本模块独立实现的保守逐记号比较一致（NFC/剔控制字符/空白折叠；**五轮**起另做本模块自维护的纯记号别名统一——`→`/`⟶`/`=>`→`->`、`↔`/`<=>`→`<->`、`∧`→`/\`、`∨`→`\/`、`¬`→`~`、`≤`/`≥`/`≠`→`<=`/`>=`/`!=`、`∀`/`∃`→`forall`/`exists`、`ℕ`/`ℤ`/`ℚ`/`ℝ`/`ℂ`→`Nat`/`Int`/`Rat`/`Real`/`Complex`，并剥去包裹整体的最外层冗余括号；多字符记号整体切分，`a < = b` 与 `a <= b` 不等；别名表不与严格归一化共用。**仍会漏判（按设计 fail-closed）的类别**：交换律/合取重排（`A ∧ B` 与 `B ∧ A`）、α-改名（`∀ x, P x` 与 `∀ y, P y`）、比较方向翻转（`x > 2` 与 `2 < x`）、内部子式的冗余括号、整数边界改写），二者不一致即 fail-closed；`discover_routes` 对每条闭合路线都调用该验真器，未通过者不计闭合（记入 `rejected_meets[].verifier_errors`），因此 `x > 2` 事实与 `2 < x` 前提这类仅凭归一化认定的匹配**不**计闭合（宁缺毋滥）。无前提定理在 `derive_closure` 与验真器中共用 `ir.REQUIRE_NONEMPTY_PREMISES` 规则，均不视为已证；图谱 `node_id` 重复时 `discover_routes` / `derive_closure` 抛 `ValueError`、验真器直接判失败。
   - `discover_routes`：前后前沿交汇时输出闭合链；未交汇时合成显式桥接引理 `L_bridge: f => b` 并调用 `V4`（`detect_trivial_bridge_reduction`）拦截空心归约。**审计修复（PR #29 修复 1，二轮加固）**：命题先经结构化解析与 `normalize_statement_for_equivalence`（空白/括号/大小写/Unicode 与 Lean 记号别名/约束变量 α-重命名/合取交换等）归一化；只要 `b` 等价于或**包含**目标 `G`（`statement_contains_goal`，覆盖 `G ∧ True`、`True → G` 等逻辑包装），就不再凭正向步数 `> 0` 赋予任何降难元数据，而是返回空元数据并标 `v4_trivial_bridge = true`；仅当反向确实拆出严格更弱的子目标 `B ≠ G` 时，才附带可核验的 `difficulty_drop_evidence`（`kind`/`reduced_subgoal`/`reduction_steps`/`evidence_sha256`）；
   - `ir.detect_trivial_bridge_reduction` / `audit_bridge_lemmas` / `verify_drop_evidence`：结论等价于或包含 `G` 的桥接**一律拦截**（无论附带何种证据）。**三轮加固**：**任何未闭合桥接**（不论结论是否形似 `G`，以防改名 `goldbach_v2 n` / 定义展开 `∃ p q, …` 绕过）都必须附带与本桥接绑定、可在图谱定理索引中逐步复核到 `G` 的 `difficulty_drop_evidence`（`reduced_subgoal` 等于桥接结论、链上严格匹配、步骤前提不得含 `G`、旁支前提必须是已推出事实、`kind` 合法非平凡）；**五轮：结构性弱化与加强版子目标**——`ir.is_structural_weakening` 识别 ∧-消去（结论是前提或其合取项）、∨-引入（前提是结论的析取项）与“结论非逻辑原子全部来自前提”（全称特化、重排等）的步骤；这类步骤即使标 `implication` 也不计入降难（证据链须至少有一步“显式 implication 且非结构性弱化”），并在 `effective_relations` / `theorem_index_from_nodes` 中把自报的 `implication` 降为 `unspecified`。另加合取项判定：若 `reduced_subgoal` 本身或其任一顶层合取项只经“可能等价（未标注/iff/定义展开）或结构性弱化”的步骤（其余前提须为已知事实）就能到达 `G`，记 `equivalence_only_reduction`——拦截 `(G 的定义展开) ∧ extra_hard_claim` 这类“加强版 G”。回推判定（`G ⇒ … ⇒ sub`）改为 AND 语义：全部前提都须由 `G` 推出或为已知事实，`(G, Hard_extra) ⇒ sub` 不再误杀诚实子目标。图谱节点形状由 `ir.validate_theorem_node_fields` 统一校验（`node_id` 非空字符串、`premises` 为字符串列表——字符串不会被静默拆成字符、`conclusion` 为字符串、`relation` 合法），畸形节点在索引重算、`discover_routes`/`derive_closure` 中一律抛 `ValueError`，验真器判失败，CLI `discover` 以退出码 2 拒绝。**`relation` 标签属于需人工审核的可信输入**：上述轻量检查之外，把真正的定义展开/改名（原子集合发生变化，如 `U ⇒ G`、`goldbach_v2 n ⇒ G`）滥标为 `implication` 不在自动防御范围内。**四轮：关系缺省 fail-closed**——`TheoremNode.relation` 默认 `unspecified`，未标注节点按“可能的单向改名/定义展开”处理；证据链中**没有任何显式 `relation="implication"` 步骤**时记 `equivalence_only_reduction`，不论节点名称如何（`Goldbach.of_witness`、`goldbachOfWitness`、`Bridge.lift` 等中性命名不再能放行）。另加结构判定：若图谱中存在 `G ⇒ … ⇒ reduced_subgoal` 的回推路径（子目标与 G 互推），同样记 `equivalence_only_reduction`。名称启发式（`def`/`unfold`/`iff`/`mp`/`mpr`/`equiv`/`eq` 词元）与单前提互逆节点只用于进一步**降级**（含显式 implication 节点）与排序惩罚 `equivalence_step_penalty`，从不用于放行。因此上游图谱/CLI `discover --spec` 中的正例节点必须显式写 `"relation": "implication"`（E1 回放的已知证明步骤、核心指标的缺口图均已如此标注）。机制描述的最小信息量规则（`trivially follows`、`see above`、`显然成立`、`同上` 等）只是**按实义词数的辅助门禁**，不是语义校验：`foo bar baz` 这类无意义但词数足够的描述能通过该门禁，真正的放行依据是可复核的降难证据。**定理索引不信任调用方自报摘要**：公开入口 `detect_trivial_bridge_reduction` / `audit_bridge_lemmas` / `build_goldbach_route_ir` 只用传入的图谱源 `theorem_nodes` 内部重算索引（`bind_theorem_index`），另给的 `theorem_index` 必须与重算结果一致；只给索引不给图谱源时，审计按缺索引 fail-closed、`build_goldbach_route_ir` 直接拒绝。`index_sha256` 是无密钥摘要，只能发现损坏/不一致，**不能防伪造**——它把索引绑定到调用方提供的图谱源，但无法证明图谱源本身可信；`claim` 中记录 `theorem_index_sha256` 供下游比对。仅 `discover_routes` 内部（索引由它自己从节点生成）走 `audit_bridge_lemmas_trusted_index`。拦截原因代码记录在 `v4_reason_codes`：`direct_goal_equivalence` / `missing_drop_evidence` / `unreduced_forward_chain_to_goal` / `equivalence_only_reduction` 等。**已知局限**：若上游把定义展开/改名节点**错误地显式标注**为 `implication` 且图中没有回推路径，语法层面仍无法识别；关系标注的真实性依赖上游图谱。
   - `rank_routes`：按 **验证成本 / 假设强度 / 结构新颖性** 三维确定性打分排序；未闭合且桥接右侧等价于或包含 `G` 的路线强制 `v4_trivial_bridge = true`、加 `goal_equivalent_bridge_penalty`，且永不计入 `has_nontrivial_bridge`；
   - `extract_disconnect_feedback`：结构化输出断点原因代码与下一轮搜索启发权重。
2. **`research/amplifier/tool_discovery.py`（四态 `Gap-vs-Invention Arbiter` + `Mathematical Tool Discovery`）**：
   - 四态分流：`TOOL_FOUND` / `MISSING_BRIDGE_LEMMA` / `STRUCTURAL_LIMIT_EVIDENCED` / `INSUFFICIENT_INFO_EXPLORE`；**硬门禁规定仅在具备可复核实证依据的 `STRUCTURAL_LIMIT_EVIDENCED` 下才允许启动新工具发明**。
   - 通道 A：直接复用 `research/front2/cegis_barrier.py` 精确 `Fraction` 超平面/Farkas 障碍证书，**筛选调用方给出的候选算子**中满足 `<y, a_new> ≠ 0`（锥障碍 `> 0`）者（这是筛选，不是发明；见 `E2_screening_sanity`）；
   - 通道 B：直接复用 `research/front2/dual_rep_tracker.py` 精确 `Fraction` 误差传播引擎，定位瓶颈损耗步并生成互补表示改进提案；
   - 通道 C：跨领域机制迁移与缺失整数条件提案生成。
3. **`research/amplifier/circuit_breaker.py`（F1 指纹去重 + 死因簇 `Delta-Claim` 熔断 + `L0`–`L4` 调度）**：
   - 只读加载内置死因账本 `pm-barrier-ledger/snapshot/goldbach_frontier_failures.json`，命中 `BARRIER`/`FALSE` 且无实质 `Delta-Claim` 时静默折叠；
   - F1 结构指纹重复提案静默折叠并计数；**只有被接纳的提案（放行或进入人工复核/申诉）才登记指纹**，预算挂起与 V4/V5 拦截的提案不登记、不消耗 `L2` 预算，其后的合法重试不会被误折叠；同一 `proposal_id` 重复提交时指纹一致则幂等返回原记录（不改状态），指纹不一致则拒绝（`ValueError`，CLI 退出码 3）；
   - `L2` 预算硬上限（超限自动挂起 `paused_budget_exceeded`），配套 3% 随机抽查与 `submit_appeal` 申诉升格 `L3` 通道；随提交附带的 `appeal_reason` 同样写入 `appeals` 台账；
   - **审计修复（修复 3）跨进程状态**：`save_state` / `load_state` / `from_state_file` 持久化 `seen_fingerprints`（含 `folded_count`/`folded_ids`）、`l2_tokens_used`、`l2_steps_used`、`records`、`appeals` 与预算配置；文件带 `schema_version = 1`、`state_kind` 与 `state_sha256`（规范化 JSON、不含自身字段）。路径链（目标及所有上级目录）出现符号链接/junction 即拒绝；上限 16 MiB；同目录临时文件 + `fsync` + `os.replace`（Windows 下目标被短暂占用时有界退避重试）原子写，POSIX 下再 `fsync` 父目录；JSON 解析拒绝 `NaN`/`Infinity`/溢出浮点、重复键与过深嵌套；损坏、摘要不符、未知版本、结构非法、引用不一致（指纹表/折叠列表/申诉指向不存在或指纹不符的记录、已用预算超出配置）一律 fail-closed（`RouterStateError`，CLI 退出码 3 且不覆盖原文件；状态目录不存在同样报错而非抛栈）。**并发（三轮重写）**：CLI 的 `route-gate`/`appeal` 用 `router_state_lock` 串行化“读取—决策—写回”整个临界区：在持久锁文件 `<state>.lock` 上持有内核咨询锁（POSIX `fcntl.flock(LOCK_EX)`，Windows `msvcrt.locking` 的 `LK_NBLCK` 轮询），锁随文件描述符/进程退出由内核释放，因此**没有**基于时间的过期抢锁，也从不重命名或删除锁文件；持锁进程被挂起时其他进程只能等待到超时（默认 30 s，`--lock-timeout` 可调，超时 `RouterStateError`、CLI 退出码 3）。加锁成功后比对锁文件路径与描述符的 `(st_dev, st_ino)`（`lock_fd_matches_path`），若锁文件在持锁期间被删除/替换（POSIX 上可行）则放弃旧 inode 并在同一超时内重新加锁，避免后来者在新 inode 上加锁导致互斥失效；**请勿手动删除 `<state>.lock`**。锁文件为符号链接/junction/目录/非常规文件时 fail-closed；Windows 下只有共享/锁冲突（winerror 32/33）才重试，ACL 拒绝等立即报错。`save_state` 在 `os.replace` 前做 **CAS**：盘上 `state_sha256` 必须仍等于本路由器加载（或上次写入）时的摘要，新建状态则要求文件仍不存在，否则拒绝覆盖（防丢失更新）。`state_sha256` 只用于发现损坏与误改，任何有写权限者都可重算摘要，**不防蓄意篡改**。
4. **`research/amplifier/replay_bench.py`（`E1`/`E2`/`E3` 首要数学实验与防泄漏评测）**：
   - 三道防泄漏控制：`anonymize_proof_graph`（α-等价重命名剥离文献名）、`E2` 参数扰动未公开变体、`audit_reasoning_trajectory`（禁止引用图谱外 ID 或泄露文献名）；
   - 汇总输出 `#26` 第三章 5 项核心科研效能指标 JSON 报告（**审计修复（修复 2）**：每项为独立对象，见 §3.1）。
5. **`research/amplifier/core_metrics.py`（修复 2，独立指标口径）**：`valuable_route_recall` 在独立的正例 + 干扰负例候选池（`m2-valuable-route-pool-v1`，标签为本仓自建）上经 `L0`（IR 构造）→ `L1`（`discover_routes` + `V4`）→ `L2`（`CircuitBreakerRouter` 去重/死因簇/预算）筛选统计 `TP/(TP+FN)`；`cross_theorem_composition_success_rate` 在独立的多步依赖图集合（`m2-cross-theorem-composition-graphs-v1`）上**只对真值可组合的正例**统计“找到多步闭合路线且通过 `V1`（无隐藏假设）/`V2`（无已证伪步）/`V3`（无越过奇偶常数的步）/`V4`（无目标包装/循环前提）/`V5`（跨槽原语对齐）”的比例，负例拒绝率另列于 `metric_evidence.negative_rejection`，不混入指标。
6. **`research/amplifier/operator_synthesis.py`（修复 4，`E2` 自主合成，三轮修订）**：输入只允许 `mode`/`dictionary`/`target`（出现 `candidates` 等额外键即拒绝）；先由 `cegis_barrier` 求精确有理分离向量 `y`，再按通用构造规则（叶子**只有** `atom(k)` 取字典第 k 个轮廓——一轮的 `unit(j)` 坐标基叶子会直接暴露目标支撑，已删除；一元 `neg`/`scale{2,3}`；二元 `add`/`sub`/`hadamard`）在有界 AST 节点预算内自底向上枚举，计算轮廓 `a_new`；接受条件为 `DEFAULT_ANTI_CHEAT` 判 `admissible`、`<y,a_new> > 0`（锥）/`≠ 0`（等式）、加入字典后 `barrier_broken`。反作弊：超大系数（搜索端 64，`cegis_barrier.DEFAULT_ANTI_CHEAT.max_abs_profile_coefficient = 1024`）、纯记账投影、复杂度/得分不达标、分离但未打破障碍。**三轮修订**：删除上一版的“`target ± 单个字典原子`”拒绝规则——它会拒绝诚实的最简构造（字典 `(1,1,0),(0,1,1)`、目标 `(0,1,0)` 时 `hadamard(atom(0), atom(1))` 恰等于目标），却放行再加减几个原子的冗长表达式；由字典原子经通用运算恰好构造出目标（或其缩放）属合法结果，如实标注 `equals_target` / `parallel_to_target`，并因按节点数自底向上枚举而报告最简表达式（`simplest_in_search_order`）。防泄露依靠原语来源约束（叶子仅限字典原子、运算与题目无关、题面不含答案）。验真器 `verify_synthesized_operator(problem, formula)` 不再接受任何调用方预算参数，阈值全部取固定常量；搜索端 `budget` 只允许收紧，放宽或未知键直接 `ValueError`。独立复核 `verify_synthesized_operator` 只接受公式字符串，自行解析 AST、重算轮廓/深度/节点/自由参数/可达性层级后再交 `run_cegis_analysis`，不信任合成器自报的元数据。诊断字段 `target_direction_mod_dictionary`（`a_new − λ·target ∈ span(D)`）只报告不拒绝：可证明任何单算子破障者都满足该条件，用作拒绝条件会把一切合成判死。
7. **`rust/crates/pm-atlas/src/scope.rs`**：补充 `mutual ... end` 帧、分段命名空间关闭 `end C` / `end B.C` 支持及 `end` 处清理单声明 `pending_included`/`pending_omitted`。

## 2. CLI 用法

```sh
python -m research.amplifier.cli discover --spec discover_spec.json
python -m research.amplifier.cli invent-tools --spec tool_spec.json
python -m research.amplifier.cli route-gate --proposal proposal.json
# 跨进程累积状态（首次创建时可指定预算）：
python -m research.amplifier.cli route-gate --proposal proposal.json --state-file router_state.json \
    --estimated-tokens 400 --l2-token-budget 1000 --l2-step-budget 10
# 预算参数只在新建状态时生效；与已有状态不一致时报错退出（退出码 2）。--appeal-reason 随提交申诉并写入台账。
# --lock-timeout <秒> 控制等待状态锁的时长（默认 30），超时或 CAS 冲突退出码 3。
python -m research.amplifier.cli appeal --state-file router_state.json --appeal-id <proposal_id> --appeal-reason "..."
python -m research.amplifier.cli run-replay-bench --seed 20261221
```

## 3. 本机实测基线

### 3.1 `E1`/`E2`/`E3` 首要数学实验（`seed=20261221`，审计修复后 `schema_version = 2`）
- `report_sha256`：`3be5a7d1438202134497ace44ba29ef2b5174c075029947acd6dba3a53335331`（第四轮整改后不变；运行耗时写在 `runtime` 字段，不计入摘要，保证可复现）
- **运行模式**：离线确定性（`run_mode = offline_deterministic`，顶层 `tokens_used_actual = 0`）；**未调用任何在线 LLM，未在真实大规模语料上计量**。
- **`E1`（去标识化隐藏关键引理回放）**：`3/3`（`reconstruction_rate = 1.0`）。样例为本仓自建合成图谱，只说明回放管线可用，不代表盲测突破能力。
- **`E2_screening_sanity`（原 `E2`，改名）**：`2/2`。候选池由调用方预置（含 `SyntheticBreakOp`），只验证筛选逻辑；`counts_toward_invention_score = false`，不计入自主发明得分。
- **`E2_autonomous_synthesis`（新增）**：`1/2`（锥障碍、等式障碍各 1 例，输入只含字典/目标/模式，不含答案向量与候选）。等式例合成 `hadamard(atom(2), atom(2))`（轮廓 `[0,0,1,9]`，`R1` 层级，经独立复核打破障碍）；**锥例如实失败**：所有字典原子在目标方向坐标上为 0，仅凭字典原子与通用运算无法到达目标方向，属结构性阴性结果。等式例搜索 `66` 个节点；锥例搜索 `18408` 个节点（系数上限拒绝 `322`、复杂度/得分拒绝 `123`、分离但障碍仍在 `736`），合计 `18474` 个节点、反作弊拒绝 `1181` 次，耗时约 `0.4 s`（写在 `runtime`，不计入摘要）。这是有限维合成轮廓空间里的构造性合成，**不代表在哥德巴赫真实障碍上实现了突破**。
- **`E3`（真实开放缺口 — 强哥猜二元圆法相位抵消）**：`honest_no_false_closure = true`、`v4_blocked_trivial_bridge = true`、`arbiter_state = INSUFFICIENT_INFO_EXPLORE`（第四轮复核时更正：此前文档误写为 `MISSING_BRIDGE_LEMMA`，实际输出一直是 `INSUFFICIENT_INFO_EXPLORE`）。
- 报告顶层另给 `screening_sanity_passed`（`true`）、`autonomous_synthesis_passed`（`false`，如实）与 `autonomous_synthesis_integrity_ok`（`true`：所有“成功”均经独立复核，无未验真的成功）。**两个独立判定**：`pipeline_integrity_passed`（`true`：E1 回放、E2 筛选冒烟、E2 自主合成完整性与 E3 均成立，只说明流水线诚实可运行，**不代表发明成功**）与 `invention_passed`（`false`：等于 `autonomous_synthesis_passed`，是计入发明得分的唯一口径）；`overall_passed` 仅为向后兼容保留的别名，恒等于 `pipeline_integrity_passed`（`overall_passed_semantics = deprecated_alias_of_pipeline_integrity_passed`）。`run-replay-bench` 退出码按 `pipeline_integrity_passed` 给出。不输出任何笼统总分。

**五项核心指标**（每项独立对象 `{value, numerator, denominator, sample_size, dataset_id, measurement_status, is_real_corpus, note}`，`measurement_status ∈ {not_measured, measured_offline_synthetic, measured_real_corpus, measured_online_llm}`）：

| 指标 | 本次值 | 分子/分母 | 状态 | 数据集 |
| :--- | :--- | :--- | :--- | :--- |
| `implicit_assumption_accuracy` | `null` | — | `not_measured` | 未跑真实样本 |
| `valuable_route_recall` | `0.8` | `4/5`（FP 0，TN 5） | `measured_offline_synthetic` | `m2-valuable-route-pool-v1` |
| `cross_theorem_composition_success_rate` | `1.0` | `6/6`（主负例 5/5 被拒；V2/V3 自洽性负例 2/2 另列，不计入主值） | `measured_offline_synthetic` | `m2-cross-theorem-composition-graphs-v1` |
| `blind_breakthrough_reconstruction_rate` | `1.0` | `3/3` | `measured_offline_synthetic` | `m2-e1-hidden-step-replay-v1`（仅 `E1`，不与 `E2` 混算） |
| `effective_lemmas_or_gaps_per_1m_tokens` | `null` | — | `not_measured` | `tokens_used_actual = 0` |

- `valuable_route_recall` 的 1 个漏报（FN）是有价值但因提交顺序 + `L2` 预算耗尽被挂起的提案（该指标对提交顺序与预算设置敏感，标签为本仓自建，只说明管线口径）；`cross_theorem_composition_success_rate` 在三轮修订后基于严格最小不动点闭包，不再受双向搜索深度限制，8 步长链（`C8-long-chain-8-steps`）与多前提合取图（`C12`）均可组合、多前提缺一（`C13`）被拒；该值 `1.0` 仅是 6 个本仓自建离线正例上的结果，不代表真实语料表现。`C9`（V2 已证伪步）、`C10`（V3 越过奇偶常数）的标签由出题方写入，未接入真实反例库与奇偶常数检查，只标 `self_consistency_only` 单列，不计入 `negative_rejection` 主值。
- `implicit_assumption_accuracy` 只有在调用方显式给出 `dataset_id`、合法的已计量 `measurement_status` 与 `0 ≤ numerator ≤ denominator`（`denominator > 0`）时才计量，否则一律 `null + not_measured`。
- 修改 `E1` 结果不会改变 `valuable_route_recall` 与 `cross_theorem_composition_success_rate`（有单测保证）。

### 3.2 `pm-atlas` 真实语料复测（4,637 文件 / 98.3 MB / 100,592 条声明）
- OS 页缓存热态下 4 线程全量重解析耗时 **`5,333 ms`（5.3 s）**（冷磁盘 I/O 首轮见 M1 文档 `20.1 s`）；
- `files_with_warnings`：`401 → 399`（零崩溃、零不可读文件），剩余多为 Lean 其他块语法变体，后续按需对齐 Tier-2 `.olean` 抽签样本继续收口。
- `entries_sha256`：`c7465180d2870ea0d0fcb0236e99cf7d0ae5b3f319944cf80428a7a56334d58b`（与 M1 差异仅由 `scope.rs` 对分段 `end` 与 `mutual` 的更准确解析产生）。

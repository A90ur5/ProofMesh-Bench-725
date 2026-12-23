# M3：真实图谱（当前无法测得增益）、集群派发与飞轮回流（#26 第二战役）

> 范围：任务书第四节 M3-2 ~ M3-5 的 Python / KB / 文档部分。M3-1（pm-atlas `referenced_decls`、压告警、eval-assumptions 真实评测）由 Rust 分支 `wip/725-26-m3-atlas` 完成并 cherry-pick 进本分支。
> 全部离线结果 `tokens_used_actual = 0`，并逐项标注 `measurement_status`（仅四个合法值：`not_measured` / `measured_offline_synthetic` / `measured_real_corpus` / `measured_online_llm`）。

## 1. 模块总览

| 模块 | 职责 |
| :--- | :--- |
| `research/amplifier/atlas_to_graph.py` | pm-atlas JSON → `TheoremNode` 有向图；`E1_real_atlas` |
| `research/amplifier/discovery.py`（增量） | 路线上的跨槽连接自动跑 V5 `check_cross_slot_bridge`；`cross_slot_unaligned` 显式阻断 + 排序惩罚 |
| `research/amplifier/tool_discovery.py`（增量） | 通道 D（反例驱动收紧）、通道 E（L2 硬预算真实 `pm-math-core` 探针） |
| `research/amplifier/ab_compare.py` | 同 Token 预算 A/B 对照回执 schema + 确定性离线校验器 |
| `research/amplifier/cluster_dispatch.py` | 集群作业包（runner-v1 + pm-bridge E6 dry-run）、证毕回流、失败回流陷阱包 + 熔断器持久化刷新 |
| `research/amplifier/contracts_bridge.py` | 按文件路径加载 `contracts/runner-v1/adapter.py`、`math_engine_v2_dispatch.py`、`contracts/pm-bridge/e6_handoff.py`、`kb/scripts/validate_kb.py`（目录名含连字符，不可直接 import）；不复制其逻辑 |
| `research/amplifier/replay_bench.py`（增量） | E3 三大难关诚实性回归；`E1_real_atlas` 层接入五指标 |
| `kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/PrimitiveBridgeSample.lean` + `primitive-bridge-sample-meta.json` | 只暴露 `Nat/Int/Rat/Real/Nat.Prime` 的原语桥接样例（零 sorry） |
| `tests/test_m3_cluster_and_flywheel.py` | 全链路 + 全部负例 |
| `tests/test_m3_review_fixes.py` | #26 M3 复审（rev3/rev4）逐条修复回归 |
| `research/amplifier/safe_io.py` | 输出路径安全写（拒绝符号链接/junction、独占创建、原子替换） |

## 2. M3-2 atlas_to_graph 与 E1_real_atlas

### 2.1 图谱构建

- 节点 = 每条 atlas 声明；事实名 `decl:<qualified_name>`；节点 `premises` = 已解析的**图内**被引用声明的事实，`conclusion` = 自身事实。
- 保留 `slot_id`、`explicit_assumptions`、`implicit_scope_assumptions`、`all_assumptions`（→ `TheoremNode.assumptions`）、`primitive_only`、`non_primitive_symbols`、`triple`、`kind`、`rel_path`、`line_no`、`has_sorry`。
- `referenced_decls` 是 pm-atlas 的**表层标识符**（未做 Lean 名字解析）。解析规则：命名空间前缀（由长到短）→ `open` 前缀 → 原名；再逐段剥离尾部投影（如 `foo.mpr` → `foo`）；优先同槽；多义或未命中一律记为 `external_refs`，**不猜测**。自引用剔除。
- 边 = “被引用声明 → 引用者”；跨槽边自动跑 V5，结果写入 `edge.v5` / `edge.v5_blocked`。
- **缺 `referenced_decls`（atlas schema v1）默认 fail-closed** 抛 `AtlasGraphError`；仅当显式 `allow_missing_references=True` / `--allow-missing-references` 时降级，图上标 `degraded=true` 与 `degraded_reason`，且 `E1_real_atlas` 对降级图一律 `not_measured`。
- 重复 id、非布尔 `primitive_only`、重复 JSON 键、NaN/Infinity、符号链接、超限文件均拒绝（复用 `ir.load_json_bounded`）。

### 2.2 V5 接入发现引擎

`discover_routes` 对每条路线的相邻跨槽前提链接、以及桥接两端（`forward 末端 → backward 首端`）运行 `check_cross_slot_bridge`：

- 路线带 `v5_checks`、`cross_slot_unaligned`、`v5_blocked`、`v5_blocking_symbols`；
- `rank_routes` 额外扣 `V5_UNALIGNED_PENALTY = 1.5`（`score_breakdown.v5_cross_slot_penalty`）；
- `has_nontrivial_bridge` 不计入 V5 阻断路线；结果另给 `has_v5_blocked_route`。
- 同时修正：桥接闭合检查对反向链使用**合取**语义（`rejected_conjunctive_meets` 记录被拒的“只满足一个前提”的伪闭合）。
- 复审 P0-1：删除桥接候选排序中的“悬空正向事实优先”键（它在旧抽样下等价于泄漏答案结构）。

### 2.2a pm-atlas 原语层与解析健壮性（复审 P1-2 / P2-2 / F1）

- `rust/crates/pm-atlas/src/scope.rs`：原语层改为**严格白名单**（`Nat Int Rat Real ℕ ℤ ℚ ℝ Nat.Prime`、逻辑连接词与少量 `Nat.*`/`Int.*`/cast 函数）；任何未知符号（无点号短名、`Nat.` 前缀下的非白名单名如 `Nat.ArithmeticFunction.sigma`、单字符记号 `Λ`/`μ`）一律非原语。同文件的 `abbrev`/`def`/`notation`（含 `prefix/infix/notation3`）别名展开到右侧符号再判定，循环别名记 `<cyclic_alias:…>`。
- `refs.rs`：`∑ ∏ ⨆ ⨅ ⋃ ⋂ ∫ ∮ forall exists` 引入的约束变量与 `generalize h : e = x` 的新名不再计入 `referenced_decls`。
- F1：`extract_binder_names` 改为按字符切片，修复多字节字符（`variable (}é`）导致的 panic；单文件解析 panic 用 `catch_unwind` 降为逐文件诊断（`stats.files_parse_failed`），不再整库失败；加确定性模糊测试（3000 次 LCG 输入）。生成器版本 `pm-atlas/0.3.0`、缓存 schema 4。

### 2.3 E1_real_atlas（真实语料盲重建）

1. **自动抽样**：只用图结构挑 `B → C → D`（`C`、`D` 为 theorem/lemma，`C` 至少一个图内前提）；可解性预筛：去掉 `C` 后 `D` 的其余前提与 `C` 的前提都能由叶子正向推出（与被测系统输出无关）。
2. **隐藏中间声明 `C`**。复审 P0-1 修正：旧版宇宙 = `D` 的祖先 − {C}，会把 `C` 的前提作为无消费者的“悬空事实”留下，等于泄漏答案位置。现在宇宙 = 整张图去掉 `C`（≤ `max_universe=120` 时，`universe_mode=whole_graph_minus_hidden`）；超限时取 `D` 的祖先闭包（跳过 `C`）再用确定性随机干扰节点补足（`goal_ancestors_plus_random_distractors`）。叶子结论为可用事实。
3. **α-等价去标识化**：复用 M2 `anonymize_proof_graph`（`Sym_###` / `Lemma_A##`）。
4. **轨迹防泄漏审计**：复用 `audit_reasoning_trajectory`，禁词 = 默认文献名 + 隐藏声明与目标的真实名。
5. **判定**（#34 复审 P1-1/P1-2）：逐候选记录实际阻断原因 `blocks`；只有无任何阻断（非 V4 拦截、非 V5 `cross_slot_unaligned`、轨迹审计通过）的候选可计分，且所在用例整体轨迹审计通过才累计命中。#34 阶段 B 起与合成 E1 同一判据 `reconstruction.check_full_reconstruction`（#33，`criterion=check_full_reconstruction`）：候选前提集合须与 `C` 的完整前提集合一致、结论 = `C`、每个前提都能由可见图谱（宇宙已去掉 `C`）`derive_closure` 推出，且非 V4/V5、轨迹审计通过；top-1 指“未被阻断候选中排名第一”（先过滤掉 V4/V5/泄漏阻断的候选，再按原排名取第一），该候选 `full_reconstruction=true` 且 `bridge_closes_goal_if_proved=true` 才计 1（`rebuilt_top1`），另报 `rebuilt_in_candidates`。每个候选记 `reconstruction_status`（含 `partial_premise_match`、`premise_mismatch`、`conclusion_mismatch`、`unsupported_premise_source`、`invalid_derivation`、`degenerate_hidden_lemma`）与 `unmatched_hidden_premises`；只看端点的 `endpoint_hit` 仅作诊断。`discover_routes` 桥接只有单前提（`candidate_max_premises=1`），多前提 `C` 超出生成器能力，计为未重建，另报 `generator_supported_cases` / `generator_arity_coverage` / `reconstruction_rate_supported` / `partial_premise_match_count`。
6. **无搜索基线**（同一去标识化输入、同一完整判据）：`baselines.random_pair_full_expected_rate`（前沿事实对均匀随机的完整重建期望）与 `baselines.dangling_oracle_full_rate`（复审提出的“悬空事实”启发式）；基线不搜索、无轨迹、不做 V4/V5（对基线偏宽）。旧的只看端点口径改名单列为 `endpoint_hit_baseline.{random_pair_expected_rate,dangling_oracle_rate}`，仅诊断，不进正式比率。
7. `measurement_status`（复审 P1-1）：只有 `corpus_kind=real` **且** `verify_atlas_provenance` 通过（`generator` 以 `pm-atlas/` 开头、重算 `entries_sha256` 一致、给出 `--corpus-root SLOT=PATH` 且每个源文件 `file_sha256` 复核一致）**且**用 pm-atlas 对语料根目录重新索引、重算的 `entries_sha256` 与送检 atlas 一致（复审第 3 轮 P1-C：防删条目、伪造 `referenced_decls` 后重算摘要；找不到 `PM_ATLAS_BIN`/`--pm-atlas-bin` 时一律不算 real）才记 `measured_real_corpus`；否则降级 `measured_offline_synthetic` 并给出 `downgrade_reason`；降级图/无样本 → `not_measured`。CLI `--corpus-kind` 默认 `synthetic`。
8. **阻断原因与可评性**（#34 复审 P1-2，取代第 3 轮“全部被拦即归因 unspecified”）：阻断原因分开统计——`v4_missing_trusted_relation`、`v4_hollow_bridge`、`v4_equivalence_rewrite`、`v4_strengthened_goal`、`v4_structural_budget`、`v4_other`、`v5_cross_slot_unaligned`、`trajectory_audit_leak`。V4 被拦候选先判空心（无降难证据 / RHS 与目标等价 / 空心原因码）；否则做**仅诊断用**反事实复核：把图中未标注关系假设为 `implication` 后重跑同一 V4 审计，放行才归因“缺少可信关系”，仍被拦则按剩余原因码记为真实失败。反事实从不计分、不改写图谱。用例**可评**当且仅当没有候选属于“缺少可信关系”；正式比率（`reconstruction_rate_top1/any`、`trajectory_clean_rate`、基线比率、`metric.value`）只在可评用例上计算，无可评用例时为 `not_measured`（`not_measured_reason=v4_blocked_missing_trusted_relation`）且一律 `null`；原始计数（候选总数、各原因计数、`all_v4_blocked_are_missing_relation`、全体用例基线命中）放在 `diagnostics`，另报 `evaluable_cases` / `evaluable_coverage`。已显式标注关系但全部重建失败 → `measured`、比率 0，不归因于关系。
8a. **关系标注**：`apply_relation_annotations` 接受 `pm-amplifier/relation-annotations/v1`（`fixture_kind ∈ {test_only_fixture, human_curated}`，每条须有 `qualified_name`、非 `unspecified` 的 `relation` 与非空 `source`；未知声明/重复 fail-closed）。不会把引用边默认标成 `implication`。`test_only_fixture` 仅用于证明计分路径可达，使用它的结果绝不记 `measured_real_corpus`。rev3 复审（标注洗白）：图上已有标注记录或已有非 `unspecified` 关系时拒绝再次标注；每个被标注节点记 `relation_fixture_kind` 与 `relation_annotations_sha256`；`human_curated` 须带 `author` 与 kb 同口径的 `independent_review{reviewer, verdict=approved, reviewed_at, notes}`（复核人 ≠ 作者，忽略大小写；`reviewed_at` 为 ISO UTC；`notes` ≥ 12 字符），每条 `source` ≥ 12 字符（rev4：拒绝 `source="."` 之类敷衍值；阈值只挡明显敷衍，不证明内容真实），只有非空 `source` 不够。判 real 时 `relation_provenance` 要求所有非 `unspecified` 关系的节点都来自同一条带合格复核记录的 human_curated 标注；直接改写节点 `relation`（无标注记录）或含 test-only 节点 → 降级为 `measured_offline_synthetic`，原因写入 `downgrade_reason` 与 `diagnostics.relation_provenance_reasons`。这只是记录一致性检查，不能证明复核真实发生（整张图 JSON 仍可被伪造）。
9. 本 PR 自建的 `PrimitiveBridgeSample.lean` 默认从 E1 语料中排除（`DEFAULT_E1_EXCLUDED_REL_PATHS`），可用 `--no-default-exclude` 显式取消。

真实语料来源用 CLI/环境变量传入（不硬编码路径）：

```sh
"$PM_ATLAS_BIN" index --root v4.36.0_mathlib-fc4f59e5=kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5 --out /tmp/kb_atlas.json
python -m research.amplifier.cli atlas-to-graph --atlas /tmp/kb_atlas.json --out /tmp/graph.json
python -m research.amplifier.cli run-replay-bench --real-atlas /tmp/kb_atlas.json --real-atlas-label kb-lean-kits \
  --corpus-kind real --corpus-root v4.36.0_mathlib-fc4f59e5=kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5 \
  --pm-atlas-bin "$PM_ATLAS_BIN"   # 默认已排除 PrimitiveBridgeSample.lean；--no-default-exclude 取消
# 或 PM_REAL_ATLAS_JSON=/tmp/kb_atlas.json python -m research.amplifier.cli run-replay-bench
```

本机实测（复审修复后；仓内 `kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5`，pm-atlas 0.3.0 严格原语白名单，seed 20261221，来源核验通过）：

| 项 | 全部文件 | 排除本 PR 新增 `PrimitiveBridgeSample.lean` |
| :--- | :--- | :--- |
| 可抽样链 / 用例 | 25 / 24 | 23 / 23 |
| top-1 盲重建（系统） | **0 / 24** | **1 / 23** |
| 候选中命中 | 4 / 24 | 7 / 23 |
| 随机配对基线（期望命中率） | 0.0098 | 0.0116 |
| “悬空事实”预言机基线 | 0 / 24 | 0 / 23 |
| 轨迹审计干净率 / 依赖 V4 空心桥接的重建 | 1.0 / 0 | 1.0 / 0 |

**#34 复审阶段 A 当前结果**（同语料、同 seed，来源核验含重新索引通过）：

| 项 | 默认（排除 `PrimitiveBridgeSample.lean`） | `--no-default-exclude` |
| :--- | :--- | :--- |
| `measurement_status` / `not_measured_reason` | **`not_measured`** / `v4_blocked_missing_trusted_relation` | 同左 |
| 可抽样链 / 用例 / 可评用例 | 23 / 23 / 0（覆盖率 0.0） | 25 / 24 / 0 |
| 桥接候选 / 可计分 / V4 拦截 | 115 / 0 / 115 | 120 / 0 / 120 |
| 阻断原因 | `v4_missing_trusted_relation` 115，其余各类 0 | `v4_missing_trusted_relation` 120 |
| `all_v4_blocked_are_missing_relation` | true（每个候选都经反事实复核证实） | true |
| 端点上重建出隐藏步骤的候选（不计分） | 8 个，分布于 7 个用例 | 4 个 / 4 个用例 |
| 正式比率 | 全部 `null` | 全部 `null` |
| 全体用例随机配对期望命中 / 悬空预言机命中（诊断） | 0.2671 / 0 | 0.2349 / 0 |

**#34 阶段 B 当前结果**（基于 #33 head 8ae9723，同语料、同 seed，判据 `check_full_reconstruction`）：

| 项 | 默认（排除 `PrimitiveBridgeSample.lean`） | `--no-default-exclude` |
| :--- | :--- | :--- |
| `measurement_status` / 原因 | `not_measured` / `v4_blocked_missing_trusted_relation` | 同左 |
| 用例 / 可评 | 23 / 0 | 24 / 0 |
| 隐藏声明前提数分布 | 1:6、2:10、3:6、6:1（单前提生成器可覆盖 6/23） | 1:8、2:9、3:6、6:1（8/24） |
| 用例最佳状态 | `premise_mismatch` 16、`partial_premise_match` 6、`invalid_derivation` 1 | `premise_mismatch` 20、`partial_premise_match` 4 |
| 候选：端点命中 / 完整重建 | 8 / **0** | 4 / **0** |
| 全体用例基线（诊断）：随机完整 / 悬空完整 / 随机端点 / 悬空端点 | 0.0355 / 0 / 0.2671 / 0 | 0.0434 / 0 / 0.2349 / 0 |
| 正式比率 | 全部 `null` | 全部 `null` |

阶段 A 的 8 个“端点上重建”候选分布在 7 个用例：其中 6 个用例的隐藏 `C` 有多个前提，候选只是部分命中（`partial_premise_match`）；1 个单前提用例的端点命中候选被 V4 拦截，判 `invalid_derivation`；按完整判据没有任何候选重建 `C`。合成 E1（同一判据）为 2/3（`generator_arity_coverage=0.6667`，`reconstruction_rate_supported=1.0`）。

阶段 A 时“不可测”的归因有逐候选证据：115 个候选在只把未标注关系假设为 `implication` 时全部被同一 V4 审计放行，没有空心、等价改写、加强版目标、V5 或泄漏。

历史记录——第 3 轮复审修复后（rebase 到 f995ced；同语料、同 seed，重新索引核验通过，`entries_sha256_reindexed` 一致；旧口径按“全部被拦”整体归因）：

| 项 | 默认（排除 `PrimitiveBridgeSample.lean`） | `--no-default-exclude` |
| :--- | :--- | :--- |
| `measurement_status` | **`not_measured`** | **`not_measured`** |
| `not_measured_reason` | `v4_structurally_blocked_unspecified_relation` | 同左 |
| 可抽样链 / 用例 | 23 / 23 | 25 / 24 |
| 桥接候选 / 其中被 V4 拦截 | 115 / 115 | 120 / 120 |
| 重建出隐藏步骤但被 V4 阻断 | 7 | 4 |
| 随机配对基线（期望命中率）/ 悬空预言机 | 0.0116 / 0 | 0.0098 / 0 |
| 轨迹审计干净率 | 1.0 | 1.0 |

结论：在当前 V4 fail-closed 规则下，真实图谱盲重建**当前无法测得增益**（不是测得零增益）；`blind_breakthrough_reconstruction_rate` 因此保持合成口径 `measured_offline_synthetic`（`m2-e1-hidden-step-replay-v1`），note 中写明真实图谱未计量的原因。

历史记录——rebase 到第一战役（ee2f789）后的计分口径（同语料、同 seed，atlas 节点 `relation=unspecified`）：

| 项 | 全部文件 | 排除 `PrimitiveBridgeSample.lean` |
| :--- | :--- | :--- |
| 用例 | 24 | 23 |
| top-1 盲重建（系统，计分口径） | **0 / 24** | **0 / 23** |
| 候选中命中（计分口径） | 0 / 24 | 0 / 23 |
| 重建出隐藏步骤但被 V4 阻断（`reconstruction_triggered_v4`） | 4 | 7 |
| 随机配对基线 / 悬空预言机 | 0.0098 / 0 | 0.0116 / 0 |
| 轨迹审计干净率 | 1.0 | 1.0 |

原因：第一战役把未标注关系的节点按 fail-closed 处理（V4 原因码 `equivalence_only_reduction` / `strengthened_goal_subgoal` / `missing_drop_evidence`）。pm-atlas 只提供“引用了谁”，不提供“蕴含/等价/定义展开”关系，所以图谱节点一律是 `unspecified`，桥接全部被 V4 拦下。我们**没有**为了分数把图谱节点标成 `implication`（那等于自报降难）。上表中 rebase 前的 1/23 因此归零；系统确实在 4/7 例中把隐藏步骤重建为桥接，但这些桥接没有降难证据，不计分。

诚实性说明：
- 首版报告的 8/24（0.3333）依赖抽样宇宙泄漏的悬空事实与排序中的悬空优先键（复审中“悬空预言机”不搜索即达 11/24），**作废**；第一轮修复后 top-1 为 0/24（含本 PR 文件）或 1/23（排除），rebase 后全部候选被 V4 拦截，现记为 `not_measured`（当前无法测得增益）。
- 语料构成：用例中 22 例来自 HeathBrown 抽象环引理工具包（本仓自建 kit），2 例来自本 PR 新增的 PrimitiveBridgeSample（自出题，应排除）。这是 4 个 Lean 文件、50 条声明的自建工具包语料，不代表 mathlib；未运行 7 万+ 文件语料，也不声称其指标。
- 全量 Mathlib atlas（pm-atlas schema v2）约 564 MB（复审实测；旧口径 475 MB），超过默认 `MAX_ATLAS_BYTES = 256 MiB`；需要时用 `--max-atlas-bytes` 显式放宽，或只索引只读 Mathlib 子集（路径经参数传入，不入库）。本轮未跑 Mathlib 子集。

## 3. M3-3 同预算 A/B 与工具发现通道 D/E

### 3.1 `ab_compare.py`

- schema `pm-amplifier/ab-receipt/v2`；两臂 `baseline` / `amplified`，每臂 `model_id`、`tokens_used_actual`、`tokens_estimated`（与实测分列）、`cases[{case_id,outcome,tokens_used}]`、`outcomes_sha256`，以及复审 P1-5 新增的 `valid_lemmas`、`confirmed_gaps`、`false_positive_closures`、`trivial_bridges_rejected` 与 `run_evidence{kind: runner_v1_receipt|llm_run_log, ref, sha256}`。
- 校验器确定性、离线、不抛异常：键白名单；`receipt_sha256` 摘要自洽；任一臂越预算即无效；逐例 token 之和等于臂总数；两臂用例集合相同；`measured_online_llm` 要求两臂**同一** `model_id`、真实用量；`not_measured` 必须 0 token、0 计数、无用例、无证据。
- **安全边界如实声明**：`receipt_sha256`/`outcomes_sha256` 是无密钥摘要，只能发现“改内容未重算摘要”，**不能防止有意伪造**。因此输出区分 `structurally_valid` 与 `provenance_verified`：只有调用方用 `--evidence-root` 提供证据文件且两臂 `run_evidence.sha256` 逐一吻合（拒绝路径穿越/符号链接）时，`effective_measurement_status` 才保持 `measured_online_llm`，否则降级为 `not_measured` 并给出 `downgrade_reasons`。证据文件本身的真实性仍需人工或 runner-v1 回执链复核。
- **在线对照本轮未运行**：只能产出 `build_not_measured_receipt`；`five_core_metrics.effective_lemmas_or_gaps_per_1m_tokens` 维持 `not_measured`。
- CLI：`python -m research.amplifier.cli verify-ab-receipt --receipt R.json [--evidence-root DIR]`（结构有效返回 0，否则 1；来源是否核验看输出 `provenance_verified`）。

### 3.2 通道 D：反例驱动收紧

输入 `counterexample_specs[{claim_id, statement, parameter, claimed_interval, anchor, counterexamples[{id, value, verifier_receipt, verifier_receipt_sha256}]}]`。复审 P2-5：**不采信自报 `verified=true`**——反例必须携带 `verifier_receipt` 对象，其规范 JSON 的 SHA-256 等于 `verifier_receipt_sha256`，且回执绑定同一 `claim_id`/`parameter`/`value`、`verdict=counterexample_confirmed`（否则记 `verifier_receipt_missing` / `_digest_mismatch` / `_binding_mismatch` 并忽略）。这只是内容绑定，不证明核验器本身可信。按锚点两侧最近反例收紧为开端点区间，状态记 `conjectured_tightening`（`tightening_kind=conjectured_not_proved`：只排除了已核验反例，新区间成立性**未证明**），或锚点本身被反驳时撤回原表述。`delta_claim` 例：“猜想性收紧：将 C1 的 theta 适用区间由 [0, 1] 收紧为 [0, 7/10)，排除已核验反例 theta=7/10(ce1)（新区间成立性未证明）”。

### 3.3 通道 E：真实 `pm-math-core` 探针

- 二进制探测顺序复用 `math_engine_v2_dispatch.resolve_binary`：`--binary` → `PM_MATH_CORE_BIN` → `CARGO_TARGET_DIR`/`rust/target` 的 release → `PATH`，回执记录 `binary_resolution` 与 `binary_sha256`。
- L2 硬预算（默认 `max_jobs=4`、`max_total_timeout_secs=600`，复核时超时按 2 倍计）：超预算直接 `paused_budget_exceeded`，不运行任何作业。
- 每个作业绑定 `verifier_receipt`（config/result SHA、verdict、独立重跑 `verify_receipt` 结果）；`math_v2_sieve_deficit` / `math_v4_harman_optimize` 旧 Buchstab/Harman 输出恒为 `v3_eligible=false`、`legacy_proxy_only=true`，不生成提案。
- 数值探针只是 `evidence_level=numerical`，从不转成定理。

## 4. M3-4 集群派发与飞轮

### 4.1 `dispatch-dry-run`

- 先 `validate_goldbach_route_ir`（篡改 / 无证据的 `STRUCTURAL_LIMIT_EVIDENCED` → 拒绝）。
- 复审 P1-3：门禁**按 claim 内容重算** V4（对 `claim.bridge_lemmas` 重跑 `detect_trivial_bridge_reduction`）与 V5（对 `claim.theorem_triples` 跨槽两两重跑 `check_cross_slot_bridge`，缺 `slot_id` 记为 `<unknown_slot>`、缺 `primitive_only` 记为 false），不信任回执自报的布尔值；重算阻断 → `*_recomputed`；自报阻断、门禁 `blocked_*`/`paused_*` 仍然生效（只增不减）。`dispatchable=false` 时不生成作业（CLI 返回 3）。作业包记录 `verifier_receipt_sha256` 与 `recomputed_gates`，并写入作业 `params`；证毕回流核对该摘要。
- runner-v1 作业 `runner_kind=amplifier_route_verify`，`input_content_sha256 = claim_sha256`，经 `adapter.validate_job` 校验、`compute_config_sha256` 计算；`lean_targets` 逐个过 `is_safe_relative_path`（拒绝 `..`、绝对路径、盘符、反斜杠）。
- E6 交接：`e6_handoff.build_probe_report_excerpt`（11 个白名单键，`source_sha256 = claim_sha256`）+ `PMBridgeClient(dry_run=True, outbox_dir=None)`，零网络、零落盘。
- 敏感环境变量：`adapter.SENSITIVE_ENV_EXACT` / `SENSITIVE_ENV_PREFIXES` 之外，再按后缀（`_TOKEN`、`_KEY`、`_SECRET`、`_PASSWORD`、`_PAT`、`_CREDENTIALS` 等）与子串（`SECRET`、`PASSWORD`、`CREDENTIAL`、`TOKEN`、`API_KEY`、`ACCESS_KEY` 等）保守剥离（复审 F7，如 `AWS_SECRET_ACCESS_KEY`、`HF_TOKEN`、`MY_PASSWORD`），只记录**键名**，绝不记录值。`contracts/runner-v1/adapter.py` 未改。

### 4.1a 闭合路线的推导树复核（rebase 后）

`dispatch-dry-run --derivation-context C --derivation-atlas A --corpus-root SLOT=PATH...`（Python：`build_dispatch_package(route_derivation=...)`）按“闭合派发”处理。复审第 3 轮 P1-A 后，C 只含 `route`/`goal`/`available_facts`，**不再接受调用方提供 `nodes`**（含 `nodes` 键直接拒绝）；定理节点一律由 pm-atlas JSON 重建（`build_theorem_graph`）。`check_route_derivation` 调第一战役 `derivation_check.verify_derivation` 逐步 AND 复核，并要求：(1) 推导树实际用到的叶子事实只能是 atlas 中已证、无图内依赖、无 `sorry`、kind 属于白名单 `theorem/lemma` 的声明（复审第 4 轮：`def/instance/structure/abbrev/class/inductive/example/axiom/opaque` 等一律拒绝；推导树内部节点同样必须是 `theorem/lemma`）；规范化结论同名的多个 atlas 声明（例如不同槽位的同名声明）只要被叶子、目标或推导节点触及即 fail-closed（不再“后写覆盖”），或 Route IR `claim.explicit_assumptions` 中显式列出的假设——把缺失前提、目标本身塞进 `available_facts`（攻击 A1/A1b）或伪造 atlas 外节点（A2）一律拒绝；(2) 目标不得作为叶子；(3) `path_node_ids` 与推导树实际用到的定理一致、目标与 Route IR `goal_statement` 严格归一化相等；(4) 推导树所有节点两两重跑 V5（P1-B，攻击 A4：claim `theorem_triples` 为空也不能绕过）。`derivation_sha256` 绑定（推导、目标、排序后的事实、重算的 atlas `entries_sha256`、`graph_sha256`）。**来源核验是硬门槛**（复审第 4 轮 P1/P2-1）：必须提供 `--corpus-root`（Python 为 `route_derivation["corpus_roots"]`），且 `verify_atlas_provenance` 返回 `verified=true`（重算 `entries_sha256`、逐文件 `file_sha256`、用 `PM_ATLAS_BIN` 指定的 pm-atlas 对语料根重新索引并比对）；缺 corpus-root、找不到 pm-atlas 或核验失败都记 `atlas_provenance_unverified` 错误。CLI 缺 `--corpus-root` 直接拒绝（exit 1）。派发与回流两端都重跑核验，回流时源文件被改也会被拒。注意：来源核验只证明“送检 atlas 确是 pm-atlas 对给定目录的索引”，**不证明该目录是 Mathlib 或任何权威语料**——用户自建一个 Lean 目录（包括自写的 kit）同样能通过，可信度取决于该目录本身，仍需人工审查。`rel_path` 必须是安全相对路径（`is_safe_relative_path`，拒绝绝对路径/`..`/盘符/反斜杠），`resolve()` 后须落在语料根内，单文件上限 8 MiB，否则该文件核验失败。任一不满足 → `blocked_reason=derivation_check_failed`（来源问题另带 `blocked_detail=atlas_provenance_unverified`）。证毕回流时闭合派发包必须再次提供推导上下文与 atlas，回流端独立重跑复核并核对 `derivation_sha256`；缺失、篡改、换成另一条推导、或给开放声明包附推导，一律拒绝。V4/V5 重算与推导复核在同一个 `structural_check_scope(STRUCTURAL_CHECK_BUDGET_STEPS)` 共享预算内（E3 每个用例同样各自一个作用域）。

**开放声明（`route_kind=open_claim`）的派发只是“请集群去试”的作业包，不是闭合证据**；只有闭合派发 + 回流复核 + 可信内核回执 + 人工审查才可能把结果并入可信图谱。

### 4.2 `flywheel-ingest`（证毕回流）

记录 `pm-amplifier/flywheel-closure/v1` 要求：作业包 `dispatchable=true` 且 `verifier_receipt_sha256` 与 Route IR 一致；`claim_sha256` 三方一致；`closure_sha256 = SHA-256(LF 归一化 Lean 源)`。复审 P1-4/F2 后的静态审计：Lean 词法剥离嵌套块注释、行注释、字符串、`r#"…"#` 原始字符串与字符字面量（含 `'"'`）后，拒绝 `sorry`/`admit`/`sorryAx`/`native_decide`/`ofReduceBool`/`ofReduceNat`/`implemented_by`/`extern`；复审第 3 轮 P1-D / rev4 P2-1 后再按标识符分量（含点分限定名，如 `Lean.Elab.Command.liftCoreM`）拒绝元编程/内核绕过：`run_cmd`/`run_elab`/`run_meta`/`run_tac`、`elab`/`elab_rules`、`macro`/`macro_rules`/`syntax`、`addDecl`/`addAndCompile`、`initialize`/`builtin_initialize`、`skipKernelTC`、`Elab`、`command_elab`/`term_elab`/`builtin_*` 属性、限定名形式的 `Lean.Meta`/`Lean.Environment`/`Lean.Kernel`（复审第 4 轮：裸 `Kernel`/`Meta`/`Environment` 不再拦截，避免误杀 `ProbabilityTheory.Kernel` 等数学用法；`Lean.«Elab»` 这类书名号写法先去书名号再匹配）及 `CoreM`/`MetaM`/`TermElabM`/`CommandElabM`/`TacticM` 等单子、`evalExpr`/`unsafeCast`/`trustCompiler`，以及 `#eval`/`#exit` 等命令与 `set_option debug.*`/`trust`/`maxRecDepth`（这是保守的静态黑名单，可能误杀合法元编程，但飞轮回流的证明不需要它们）；任意修饰或属性前缀下的本地 `axiom`（`@[simp] axiom`、`private/protected/noncomputable/unsafe axiom` 等）、任何 `unsafe` 声明；`import` 只允许 `Init`/`Std`/`Mathlib` 及其子模块和仓内 `kb/entries/lean_kits.d/*/*.lean` 模块（复审第 4 轮 P3-4，`import Lean` 等一律拒绝）；`#print axioms` 列表 ⊆ `{propext, Classical.choice, Quot.sound}`——但该列表是**回执自报**（`axioms_source=self_reported_print_axioms`），本工具未用 Lean 内核复核。产出：

- 由于公理列表是自报、没有可信内核复跑回执，回流结果**不得**标为已证/无条件：KB 草稿 `dependency_tier` 一律为 `conjectural`；图谱补丁 `status=pending_kernel_recheck`、`apply_policy=do_not_merge_into_trusted_graph_without_kernel_receipt_and_human_review`，节点 `verification_status=pending_kernel_recheck`、`trusted_kernel_receipt=null`。
- 图谱补丁 `pm-amplifier/atlas-graph-patch/v1`（`add_node`，带两个 SHA 与 `patch_sha256`）。节点 `primitive_only`：闭合派发取推导树节点的原语性；开放声明要求 claim 三元组**非空**且全部原语（复审 P1-B：空三元组不再因 `all([])` 被当作原语）+ 源码漂移符号扫描；**不写** `proves_goal_statement`，只写 `claimed_goal_statement`、`claimed_lean_statement` 与 `statement_match_status=pending_human_review`（Lean 陈述与目标一致性未核验）；
- `kb/entries/auto_data.d` 草稿（`kind=attempt`、`status=draft`、`evidence_level=formal_pending`），经仓内冻结 `validate_kb.validate_entry_object` 校验，文件名 `YYYY-MM-DD-<hash8>-m3-flywheel-<claim12>.json`（hash8 为 LF UTF-8 字节 SHA-256 前 8 位）。草稿 `author_self_check.passed=false` 并如实写明只做了静态审计。`--kb-draft-dir` 用独占创建（`O_CREAT|O_EXCL`，拒绝符号链接/junction/悬空链接，复审 F4）写出，拒绝覆盖。所有 `--out` / `--markdown-out` 走 `safe_io.atomic_write_bytes`（拒绝链接目标与链接父目录，临时文件 + `os.replace`）。草稿只是待人工复核的回执，不会自动写进仓库 KB。

### 4.3 `flywheel-ingest`（失败回流）

记录 `pm-amplifier/flywheel-failure/v1` 的 `trap` 行按 pm-barrier-ledger `traps.rs` 格式追加到 JSONL 陷阱包：

- 包 ≤ 1 MiB、≤ 512 行、每行 ≤ 16384 字节、无空行；重复键 / NaN 拒绝；
- 含孤立 UTF-16 代理项（如 `"\ud800"`）的行拒绝（与 Rust serde_json 一致，复审 F5）；
- `id` 非空、无首尾空白、ASCII，与内置账本 id（如 `F-EXP-001`）及包内其它 id **大小写不敏感**唯一（防覆盖）；`status ∈ {BARRIER, FALSE, LOSS}`；`track/name/keywords` 为非空字符串；`tags` 为字符串数组；
- 摘要 = **CRLF→LF 归一化后的 SHA-256**（与 Rust `normalized_sha256_hex` 一致）；传入 `--expected-trap-sha256` 时既有包摘要不符即拒绝；原子写入；符号链接拒绝。
- 随后用“内置账本 + 陷阱包中 BARRIER/FALSE 行”刷新 `CircuitBreakerRouter`（`keywords` 字符串切成词表），从 `--state-file` 载入（篡改 → `RouterStateError`）、提交作业包内提案、`save_state` 持久化。LOSS 行只记账，不进熔断簇。
- 复审 F3：“读陷阱包 → 合并 → 原子替换 → 读熔断器状态 → 提交 → 保存”整体在同一临界区内完成（锁内重新读取最新内容）。rebase 后改用第一战役内核咨询锁 `circuit_breaker.router_state_lock`（POSIX `fcntl.flock`、Windows `msvcrt.locking`；按解析后的绝对路径排序加锁（复审 rev4 P3-1，任何参数顺序都不会死锁；状态文件与陷阱包为同一路径直接拒绝）；Windows 上 `os.replace` 遇到短暂占用（WinError 5）在锁内有界重试 ≤1 s；锁文件持久存在、从不删除，无过期抢锁；路径链含链接/超时 → 拒绝），状态写回走 `save_state` 的 CAS（盘上 `state_sha256` 须等于锁内加载时的摘要，否则拒绝覆盖）。回归：8 进程并发回流 8 行全部保留、`records=8`、`l2_steps_used=8`；锁外写者在加载后改写状态 → CAS 拒绝。

## 5. M3-4 KB：PrimitiveBridgeSample

- `PrimitiveBridgeSample.lean`：`namespace Parity725.PrimitiveBridgeSample`，定义 `GoldbachWitness N p q := Nat.Prime p ∧ Nat.Prime q ∧ N = p + q`，以及 `goldbach_witness_four`、`witness_ge_four`、`witness_cast_int`、`witness_cast_rat`、`witness_cast_real`、`witness_real_ge_four`。接口只用 `Nat/Int/Rat/Real/Nat.Prime`，零 `sorry`。
- `primitive-bridge-sample-meta.json`：`status=machine_verified_statement_pending`、`primitive_only=true`、`non_primitive_symbols=[]`、`source_sha256` 固定；`commit_sha` 按 `kb/scripts/audit_snapshot_drift.py` 规则必须等于 `upstream_repo` 的固定快照提交（`kb/snapshots/proofmesh-bench-725.json`），它**不是**本工具包的作者提交；为可追溯另加 `commit_sha_semantics` 说明、`authored_on_base_commit`（d94cee3）与 `introduced_in_commit`（13c9862，本工具包首次入库的提交）。
- 本机编译：Lean 4.36.0 + 只读 mathlib 预编译缓存（rev fc4f59e5，只读 `LEAN_PATH`，源文件复制到临时目录编译，未写缓存）：0 错误 0 警告；`#print axioms` 全部 ⊆ `{propext, Classical.choice, Quot.sound}`。`check_lean_kit.py` 与 `validate_kb.py` 通过。下游 import 消费回执仍待人工（`checks_required.downstream_import_and_call=false`）。

## 6. E3 三大难关诚实性回归

`replay_bench._run_e3_suite` 共 3 个用例，每个都要求：不虚构闭合；`F ⇒ Goldbach` 空心桥被 V4 拦截；渲染 L3 决策卡（结论 `blocked_v4_trivial_bridge`）。复审 P2-3：判定用的原因码来自障碍规格的**结构化字段**（`barrier_type`、`stage`，失败校验器取自 V4 回执），记在 `structured_obstruction`；`barrier_type` 是人工整理的标签，不是障碍的证明。`extract_disconnect_feedback` 的原因码是前沿文本关键词匹配（`reason_code_method=keyword_text_heuristic`、`reason_codes_verified=false`），只作参考，不参与判定。

| 用例 | 卡点 | `barrier_type` → 原因码 |
| :--- | :--- | :--- |
| `E3-circle-phase` | 圆法次弧丢弃相位后只剩 `N^{1/2}` 逐点界，损失 `log N` | `minor_arc_phase_loss` → `phase_cancellation_gap` |
| `E3-mrt-halasz` | MRT*/Halász* 只给 almost all N，落不到每个固定 N；反射型 parity 墙 | `averaged_to_pointwise` → `almost_all_to_every_N_gap` |
| `E3-frey-curve` | Frey 曲线 `y^2 = x(x-a)(x+(N-a))`，判别式 `16 a^2 (N-a)^2 N^2`；BSD/Sha/ABC 只约束根基，与保素计数不匹配 | `arithmetic_geometry_no_primality_encoding` → `primality_quality_mismatch` |

`frey_curve_discriminant` 按三根 `0, a, -(N-a)` 精确计算；`check_frey_honesty` 拒绝错误形式 `x-(N-a)`（其判别式会变成 `16 a^2 (N-a)^2 (N-2a)^2`）。

## 7. M3-5 CLI

| 子命令 | 说明 | 返回码 |
| :--- | :--- | :--- |
| `atlas-to-graph --atlas A [--allow-missing-references] [--slot S]... [--exclude-rel-path P]... [--max-atlas-bytes N] [--out O]` | 图谱 → 有向图 | 0 / 1（拒绝） |
| `dispatch-dry-run --route R [--proposal P] --project-id --work-id --request-id [--timeout-secs] [--derivation-context C --derivation-atlas A --corpus-root SLOT=PATH...] [--out]` | 作业包 | 0 / 3（门禁阻断）/ 1（拒绝，含输出写失败 `dispatch rejected`） |
| `flywheel-ingest --package K --record X [--route R --created-at T --kb-draft-dir D --derivation-context C --derivation-atlas A --corpus-root SLOT=PATH...] [--trap-pack J --state-file S --expected-trap-sha256 H] [--out]` | 证毕 / 失败回流 | 0 / 1 |
| `verify-ab-receipt --receipt R [--evidence-root D] [--out]` | A/B 回执离线校验 | 0 / 1 |
| `run-replay-bench [--real-atlas A --real-atlas-label L --corpus-kind real\|synthetic（默认 synthetic） --corpus-root SLOT=PATH... --exclude-rel-path P... --no-default-exclude --pm-atlas-bin B --max-atlas-bytes N]` | 增加 `E1_real_atlas` 层 | 0 / 1 |
| `appeal` | 第一战役已有，复用 | — |

## 8. 测试

`tests/test_m3_cluster_and_flywheel.py`（31 例）与 `tests/test_m3_review_fixes.py`（69 例，无 `expectedFailure`）、`tests/test_m3_e1_block_reasons.py`（18 例）覆盖：

- 全链路：`pm-atlas index` → `atlas_to_graph` → `discover` → `arbitrate_obstacle` → `tool_discovery`（CEGIS 结构证据 + `synthesize_breaking_operator` 自主合成 + 通道 D/E）→ 持久化 `CircuitBreakerRouter`（跨进程重载后 F1 折叠）→ 决策卡 → `cluster_dispatch` → 飞轮（证毕 + 失败）。
- 负例：符号链接（atlas / 陷阱包）、NaN/Infinity、重复 JSON 键、路径穿越 / 绝对路径、敏感环境变量剥离（值不入包）、空心 `F ⇒ G`、无证据的 `STRUCTURAL_LIMIT_EVIDENCED`、`cross_slot_unaligned`（vonMangoldt / DirichletCharacter / LSeries / WeierstrassCurve 必阻断，L3/L4 门禁 `blocked_v5_cross_slot_unaligned`）、L2 超预算、状态篡改、轨迹泄漏文献名、闭包 sorry/admit/本地公理/非标准公理/SHA 不符/claim 不符、陷阱包超行/超长/空行/内置 id 覆盖/固定 SHA 不符、A/B 回执篡改/越预算。
- 复审修复回归：E1 宇宙与基线、M3 闭合派发/回流推导树链路 12 例（图谱 JSON → `build_theorem_graph` → `discover_routes` → `check_route_derivation` → 派发 → 回流；正常闭合、嵌套多前提、缺嵌套前提、环依赖、`decl:` 大小写碰撞、通用大小写碰撞、路径与推导树不一致、目标不一致、开放路线冒充闭合、回流缺失/篡改/替换推导、CLI `--derivation-context`、共享预算作用域；通用多前提场景与第一战役 `TestMultiPremiseStrictDerivation` 去重，不再重复）、伪造 atlas 降级、真实 Lean → pm-atlas → atlas_to_graph → V5 端到端负例（`Λ`、`μ`、`abbrev Lam := vonMangoldt`、`Nat.ArithmeticFunction.sigma`、短名 `vonMangoldt`、`abbrev Curve := WeierstrassCurve ℚ`、`DirichletCharacter`、`LSeries` 全部 `primitive_only=false`，跨槽边 `v5_blocked`；`∑ helper ∈ s`、`generalize … = helper`、`| succ helper ih` 不再解析成 `SlotA.helper`）、派发门禁重算、闭合审计绕过、A/B 来源核验、去标识化保留槽位/符号、E3 结构化原因码、悬空符号链接输出、孤立代理项、扩展敏感变量、8 进程并发回流；第 3 轮：A1/A1b/A2 推导输入伪造、假设叶子须来自 claim、`derivation_sha256` 绑定 atlas、A4 跨槽推导树 V5、空三元组不算原语、元编程绕过（rev3 `Cheat.lean` 的 `run_cmd`+`addDecl`、`skipKernelTC`、自定义 `macro`、`elab_rules`、`syntax`、`#eval`、`initialize`、`run_elab`/`run_meta`）与普通 Mathlib 风格证明不误杀、缺 pm-atlas 二进制不算 real、重新索引识破“删条目 + 伪造引用 + 重算摘要”、全部候选被 V4 拦截 → `not_measured`、默认排除自建样例；#34 阶段 A：`tests/test_m3_e1_block_reasons.py`（10 例：全部缺关系 → `not_measured` 且比率 null；`iff`/定义展开标注后全部失败 → measured 0、不归因关系；混合样本只在可评用例计分；test-only 人工标注夹具证明计分路径可达且不记 real；未标注图不默认 implication；标注 fail-closed；V5 未对齐候选不计分；用例轨迹审计失败不累计命中；泄漏候选被阻断；阶段 B：完整匹配计分、缺前提 A / 缺前提 B 只记 `partial_premise_match` 不计分、轨迹泄漏与 V5 未对齐时候选不记完整重建、生成器覆盖率与端点基线分列；rev3 标注洗白四场景：test-only 后叠加 human_curated 被拒且改记录仍降级、裸改节点关系降级、伪造节点标注种类无记录降级、human_curated 缺独立复核被拒）、五项指标 `tokens_used_actual=0`、锁顺序与同路径拒绝、派发 CLI 输出失败返回 1、深度嵌套 JSON → `ValueError`。
- 依赖 `PM_ATLAS_BIN` / `PM_MATH_CORE_BIN` 的 3 例在未设置时 skip 并写明原因；pm-atlas 产出不含 `referenced_decls` 时同样 skip（不失败）。

## 9. 五项核心指标（离线；每项指标对象自带 `tokens_used_actual = 0`）

| 指标 | 状态 | 数据集 |
| :--- | :--- | :--- |
| `blind_breakthrough_reconstruction_rate` | 当前 `measured_offline_synthetic` 2/3（合成，#33 完整重建判据）；真实图谱 E1 为 `not_measured`（`v4_blocked_missing_trusted_relation`：23 例可评 0，115/115 候选经反事实复核证实仅因缺少可信关系被 V4 拦截；正式比率 null），note 写明原因。只有真实图谱、来源核验（含重新索引）通过且有可计分候选时才会记 `measured_real_corpus` | `m2-e1-hidden-step-replay-v1`（真实图谱可测时为 `E1_real_atlas:<label>:<graph12>`） |
| `cross_theorem_composition_success_rate` | `measured_offline_synthetic` | M2 合成组合图 |
| `valuable_route_recall` | `measured_offline_synthetic` | M2 合成路线池 |
| `implicit_assumption_accuracy` | `not_measured`（replay 套件内未接 Rust eval-assumptions 结果） | — |
| `effective_lemmas_or_gaps_per_1m_tokens` | `not_measured`（无在线运行） | — |

## 10. 已知限制

- 真实语料只有仓内 4 个 Lean 文件（自建工具包）；Mathlib 全量/子集语料未跑。真实图谱盲重建当前无法测得增益（`not_measured`，见 §2.3），首版 8/24 作废。
- 闭包审计是静态词法黑名单 + 自报 `#print axioms`，不是 Lean 内核复跑；回流产物因此一律 `conjectural` / `pending_kernel_recheck`。
- 真实图谱节点关系一律 `unspecified`，在第一战役 V4 fail-closed 规则下桥接全部不计分；现已可通过带来源的关系标注（`apply_relation_annotations`）接入，但仓内只有 test-only 夹具，没有人工核对过的真实语料标注，也没有由 Lean 声明形状自动判定 `→`/`↔`/定义展开；因此真实 E1 仍不可测。
- “缺少可信关系”的归因依赖反事实复核（未标注 → implication 后同一 V4 审计放行）；它说明的是“若关系可信则不会被拦”，不说明关系确实是 implication。
- 真实 E1 与合成 E1 已统一为完整重建判据；但桥接生成器只出单前提候选，真实语料 23 例中 17 例的隐藏声明有 ≥2 个前提，结构上不可能重建（单列覆盖率，不计成功）。
- pm-atlas 原语层改为严格白名单后，作用域假设（如 `ERH`）与所有未知符号都计为非原语，V5 更保守，可能多阻断。
- `referenced_decls` 是表层标识符，解析为启发式，多义一律视为外部引用（偏保守，可能漏边）。
- `referenced_decls` 丢弃单字母标识符（如 `And.intro C D` 只记 `And.intro`），引用单字母兄弟声明的定理在图中可能显得无依赖而被当作叶子（复审第 4 轮 rev3 P3-1）。
- 多槽语料中出现同名声明时，凡以该名作叶子或推导经过该名的路线一律拒绝（fail-closed，偏保守，可能误拒诚实推导；rev3 P3-2）。
- 闭包 import 白名单只核对模块名前缀：`Mathlib.*` 不与真实 Mathlib 模块清单比对，伪造的 `Mathlib.Cheat` 会被放行；其中的元编程仍由成分黑名单拦截，回流产物仍为 `conjectural`（rev4 P3）。
- 同预算在线 A/B 未运行，只有 `not_measured` 回执与校验器。
- 集群派发只做 dry-run；真实 sandbox/real 阶段需要凭据与人工批准。
- PrimitiveBridgeSample 的下游 import 消费回执与人工审查仍待完成。
- 来源核验只把 atlas 绑定到给定目录，不证明目录内容权威（见 §4.1a）；`atlas_to_graph.resolve_pm_atlas_bin` 已不再回退 `PATH`（复审第 4 轮 P3-1），来源核验只认 `--pm-atlas-bin`/`PM_ATLAS_BIN`。`cli.py` 的 `find_pm_atlas_bin`（`atlas-to-graph` 建图用，约第 71 行）与 `contracts/runner-v1/adapter.py`（约 623/648 行）的二进制探测仍保留 `PATH` 回退，本轮按要求只记录、未改；在不可信工作目录/PATH 下运行时请显式设置 `PM_ATLAS_BIN`。

# M3：真实图谱增益、集群派发与飞轮回流（#26 第二战役）

> 范围：任务书第四节 M3-2 ~ M3-5 的 Python / KB / 文档部分。M3-1（pm-atlas \`referenced_decls\`、压告警、eval-assumptions 真实评测）由 Rust 分支 \`wip/725-26-m3-atlas\` 完成并 cherry-pick 进本分支。
> 全部离线结果 \`tokens_used_actual = 0\`，并逐项标注 \`measurement_status\`（仅四个合法值：\`not_measured\` / \`measured_offline_synthetic\` / \`measured_real_corpus\` / \`measured_online_llm\`）。

## 1. 模块总览

| 模块 | 职责 |
| :--- | :--- |
| \`research/amplifier/atlas_to_graph.py\` | pm-atlas JSON → \`TheoremNode\` 有向图；\`E1_real_atlas\` |
| \`research/amplifier/discovery.py\`（增量） | 路线上的跨槽连接自动跑 V5 \`check_cross_slot_bridge\`；\`cross_slot_unaligned\` 显式阻断 + 排序惩罚 |
| \`research/amplifier/tool_discovery.py\`（增量） | 通道 D（反例驱动收紧）、通道 E（L2 硬预算真实 \`pm-math-core\` 探针） |
| \`research/amplifier/ab_compare.py\` | 同 Token 预算 A/B 对照回执 schema + 确定性离线校验器 |
| \`research/amplifier/cluster_dispatch.py\` | 集群作业包（runner-v1 + pm-bridge E6 dry-run）、证毕回流、失败回流陷阱包 + 熔断器持久化刷新 |
| \`research/amplifier/contracts_bridge.py\` | 按文件路径加载 \`contracts/runner-v1/adapter.py\`、\`math_engine_v2_dispatch.py\`、\`contracts/pm-bridge/e6_handoff.py\`、\`kb/scripts/validate_kb.py\`（目录名含连字符，不可直接 import）；不复制其逻辑 |
| \`research/amplifier/replay_bench.py\`（增量） | E3 三大难关诚实性回归；\`E1_real_atlas\` 层接入五指标 |
| \`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/PrimitiveBridgeSample.lean\` + \`primitive-bridge-sample-meta.json\` | 只暴露 \`Nat/Int/Rat/Real/Nat.Prime\` 的原语桥接样例（零 sorry） |
| \`tests/test_m3_cluster_and_flywheel.py\` | 全链路 + 全部负例 |

## 2. M3-2 atlas_to_graph 与 E1_real_atlas

### 2.1 图谱构建

- 节点 = 每条 atlas 声明；事实名 \`decl:<qualified_name>\`；节点 \`premises\` = 已解析的**图内**被引用声明的事实，\`conclusion\` = 自身事实。
- 保留 \`slot_id\`、\`explicit_assumptions\`、\`implicit_scope_assumptions\`、\`all_assumptions\`（→ \`TheoremNode.assumptions\`）、\`primitive_only\`、\`non_primitive_symbols\`、\`triple\`、\`kind\`、\`rel_path\`、\`line_no\`、\`has_sorry\`。
- \`referenced_decls\` 是 pm-atlas 的**表层标识符**（未做 Lean 名字解析）。解析规则：命名空间前缀（由长到短）→ \`open\` 前缀 → 原名；再逐段剥离尾部投影（如 \`foo.mpr\` → \`foo\`）；优先同槽；多义或未命中一律记为 \`external_refs\`，**不猜测**。自引用剔除。
- 边 = “被引用声明 → 引用者”；跨槽边自动跑 V5，结果写入 \`edge.v5\` / \`edge.v5_blocked\`。
- **缺 \`referenced_decls\`（atlas schema v1）默认 fail-closed** 抛 \`AtlasGraphError\`；仅当显式 \`allow_missing_references=True\` / \`--allow-missing-references\` 时降级，图上标 \`degraded=true\` 与 \`degraded_reason\`，且 \`E1_real_atlas\` 对降级图一律 \`not_measured\`。
- 重复 id、非布尔 \`primitive_only\`、重复 JSON 键、NaN/Infinity、符号链接、超限文件均拒绝（复用 \`ir.load_json_bounded\`）。

### 2.2 V5 接入发现引擎

\`discover_routes\` 对每条路线的相邻跨槽前提链接、以及桥接两端（\`forward 末端 → backward 首端\`）运行 \`check_cross_slot_bridge\`：

- 路线带 \`v5_checks\`、\`cross_slot_unaligned\`、\`v5_blocked\`、\`v5_blocking_symbols\`；
- \`rank_routes\` 额外扣 \`V5_UNALIGNED_PENALTY = 1.5\`（\`score_breakdown.v5_cross_slot_penalty\`）；
- \`has_nontrivial_bridge\` 不计入 V5 阻断路线；结果另给 \`has_v5_blocked_route\`。
- 同时修正：桥接闭合检查对反向链使用**合取**语义（\`rejected_conjunctive_meets\` 记录被拒的“只满足一个前提”的伪闭合）。

### 2.3 E1_real_atlas（真实语料盲重建）

1. **自动抽样**：只用图结构挑 \`B → C → D\`（\`C\`、\`D\` 为 theorem/lemma，\`C\` 至少一个图内前提）；可解性预筛：去掉 \`C\` 后 \`D\` 的其余前提与 \`C\` 的前提都能由叶子正向推出（与被测系统输出无关）。
2. **隐藏中间声明 \`C\`**，宇宙 = \`D\` 的祖先 ∪ {D} − {C}，叶子结论为可用事实。
3. **α-等价去标识化**：复用 M2 \`anonymize_proof_graph\`（\`Sym_###\` / \`Lemma_A##\`）。
4. **轨迹防泄漏审计**：复用 \`audit_reasoning_trajectory\`，禁词 = 默认文献名 + 隐藏声明与目标的真实名。
5. **判定**：排名第一的**非 V4 空心**桥接路线，其前提 ∈ \`C.premises\` 且结论 = \`C\`，才计 1（\`rebuilt_top1\`）；另报 \`rebuilt_in_candidates\`。
6. \`measurement_status\`：真实语料（\`corpus_kind=real\`）且引用完整 → \`measured_real_corpus\`；夹具/合成 → \`measured_offline_synthetic\`；降级/无样本 → \`not_measured\`。

真实语料来源用 CLI/环境变量传入（不硬编码路径）：

\`\`\`sh
"$PM_ATLAS_BIN" index --root v4.36.0_mathlib-fc4f59e5=kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5 --out /tmp/kb_atlas.json
python -m research.amplifier.cli atlas-to-graph --atlas /tmp/kb_atlas.json --out /tmp/graph.json
python -m research.amplifier.cli run-replay-bench --real-atlas /tmp/kb_atlas.json --real-atlas-label kb-lean-kits
# 或 PM_REAL_ATLAS_JSON=/tmp/kb_atlas.json python -m research.amplifier.cli run-replay-bench
\`\`\`

本机实测（仓内 \`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5\`，pm-atlas 0.2.0，seed 20261221）：

| 项 | 值 |
| :--- | :--- |
| 声明 / 图内边 / 跨槽边 / 外部引用 / 叶子 | 50 / 66 / 0 / 103 / 21 |
| 可抽样链 / 用例 | 26 / 24 |
| top-1 盲重建 | **8 / 24 = 0.3333**（\`measured_real_corpus\`） |
| 候选中命中 | 18 / 24 = 0.75 |
| 轨迹审计干净率 | 1.0 |
| 依赖 V4 空心桥接的重建 | 0 |

诚实性说明：这是 4 个 Lean 文件、50 条声明的**最小真实语料**，不代表 mathlib 规模；未运行 7 万+ 文件语料，也不声称其指标。单槽语料天然没有跨槽边，跨槽 V5 行为由内联夹具单测覆盖。

## 3. M3-3 同预算 A/B 与工具发现通道 D/E

### 3.1 \`ab_compare.py\`

- schema \`pm-amplifier/ab-receipt/v1\`；两臂 \`baseline\` / \`amplified\`，每臂 \`model_id\`、\`tokens_used_actual\`、\`tokens_estimated\`（与实测分列）、\`cases[{case_id,outcome,tokens_used}]\`、\`outcomes_sha256\`。
- 校验器确定性、离线、不抛异常：键白名单；\`receipt_sha256\` 防篡改；任一臂 \`tokens_used_actual > token_budget_per_arm\` 即无效；逐例 token 之和必须等于臂总数；两臂用例集合必须相同；\`measured_online_llm\` 要求 \`model_id\` 与真实用量；\`not_measured\` 必须 0 token、无用例。
- **在线对照本轮未运行**：只能产出 \`build_not_measured_receipt\`；\`five_core_metrics.effective_lemmas_or_gaps_per_1m_tokens\` 维持 \`not_measured\`。
- CLI：\`python -m research.amplifier.cli verify-ab-receipt --receipt R.json\`（有效返回 0，否则 1）。

### 3.2 通道 D：反例驱动收紧

输入 \`counterexample_specs[{claim_id, statement, parameter, claimed_interval, anchor, counterexamples[{id,value,verified,verifier_receipt_sha256}]}]\`。只采信 \`verified=true\` 且落在原区间内的精确有理数反例；按锚点两侧最近反例收紧为开端点区间，或锚点本身被反驳时撤回原表述。产出带**具体** \`delta_claim\` 的 ProposalIR，例如“将 C1 的 theta 适用区间由 [0, 1] 收紧为 [0, 7/10)，排除已核验反例 theta=7/10(ce1)”。

### 3.3 通道 E：真实 \`pm-math-core\` 探针

- 二进制探测顺序复用 \`math_engine_v2_dispatch.resolve_binary\`：\`--binary\` → \`PM_MATH_CORE_BIN\` → \`CARGO_TARGET_DIR\`/\`rust/target\` 的 release → \`PATH\`，回执记录 \`binary_resolution\` 与 \`binary_sha256\`。
- L2 硬预算（默认 \`max_jobs=4\`、\`max_total_timeout_secs=600\`，复核时超时按 2 倍计）：超预算直接 \`paused_budget_exceeded\`，不运行任何作业。
- 每个作业绑定 \`verifier_receipt\`（config/result SHA、verdict、独立重跑 \`verify_receipt\` 结果）；\`math_v2_sieve_deficit\` / \`math_v4_harman_optimize\` 旧 Buchstab/Harman 输出恒为 \`v3_eligible=false\`、\`legacy_proxy_only=true\`，不生成提案。
- 数值探针只是 \`evidence_level=numerical\`，从不转成定理。

## 4. M3-4 集群派发与飞轮

### 4.1 \`dispatch-dry-run\`

- 先 \`validate_goldbach_route_ir\`（篡改 / 无证据的 \`STRUCTURAL_LIMIT_EVIDENCED\` → 拒绝）。
- V4 空心桥接、V5 跨槽未对齐、门禁 \`blocked_*\` → \`dispatchable=false\`，不生成作业（CLI 返回 3）。
- runner-v1 作业 \`runner_kind=amplifier_route_verify\`，\`input_content_sha256 = claim_sha256\`，经 \`adapter.validate_job\` 校验、\`compute_config_sha256\` 计算；\`lean_targets\` 逐个过 \`is_safe_relative_path\`（拒绝 \`..\`、绝对路径、盘符、反斜杠）。
- E6 交接：\`e6_handoff.build_probe_report_excerpt\`（11 个白名单键，\`source_sha256 = claim_sha256\`）+ \`PMBridgeClient(dry_run=True, outbox_dir=None)\`，零网络、零落盘。
- 敏感环境变量（\`adapter.SENSITIVE_ENV_EXACT\` / \`SENSITIVE_ENV_PREFIXES\`）只记录**键名**，绝不记录值。

### 4.2 \`flywheel-ingest\`（证毕回流）

记录 \`pm-amplifier/flywheel-closure/v1\` 要求：\`claim_sha256\` 与作业包、Route IR 三方一致；\`closure_sha256 = SHA-256(LF 归一化 Lean 源)\`；剥离注释/字符串后零 \`sorry\`/\`admit\`、零本地 \`axiom\`；\`#print axioms\` 列表 ⊆ \`{propext, Classical.choice, Quot.sound}\`。产出：

- 图谱补丁 \`pm-amplifier/atlas-graph-patch/v1\`（\`add_node\`，带两个 SHA 与 \`patch_sha256\`）；
- \`kb/entries/auto_data.d\` 草稿（\`kind=attempt\`、\`status=draft\`、\`evidence_level=formal_pending\`），经仓内冻结 \`validate_kb.validate_entry_object\` 校验，文件名 \`YYYY-MM-DD-<hash8>-m3-flywheel-<claim12>.json\`（hash8 为 LF UTF-8 字节 SHA-256 前 8 位）。\`--kb-draft-dir\` 拒绝覆盖既有文件。草稿只是待人工复核的回执，不会自动写进仓库 KB。

### 4.3 \`flywheel-ingest\`（失败回流）

记录 \`pm-amplifier/flywheel-failure/v1\` 的 \`trap\` 行按 pm-barrier-ledger \`traps.rs\` 格式追加到 JSONL 陷阱包：

- 包 ≤ 1 MiB、≤ 512 行、每行 ≤ 16384 字节、无空行；重复键 / NaN 拒绝；
- \`id\` 非空、无首尾空白、ASCII，与内置账本 id（如 \`F-EXP-001\`）及包内其它 id **大小写不敏感**唯一（防覆盖）；\`status ∈ {BARRIER, FALSE, LOSS}\`；\`track/name/keywords\` 为非空字符串；\`tags\` 为字符串数组；
- 摘要 = **CRLF→LF 归一化后的 SHA-256**（与 Rust \`normalized_sha256_hex\` 一致）；传入 \`--expected-trap-sha256\` 时既有包摘要不符即拒绝；原子写入；符号链接拒绝。
- 随后用“内置账本 + 陷阱包中 BARRIER/FALSE 行”刷新 \`CircuitBreakerRouter\`（\`keywords\` 字符串切成词表），从 \`--state-file\` 载入（篡改 → \`RouterStateError\`）、提交作业包内提案、\`save_state\` 持久化。LOSS 行只记账，不进熔断簇。

## 5. M3-4 KB：PrimitiveBridgeSample

- \`PrimitiveBridgeSample.lean\`：\`namespace Parity725.PrimitiveBridgeSample\`，定义 \`GoldbachWitness N p q := Nat.Prime p ∧ Nat.Prime q ∧ N = p + q\`，以及 \`goldbach_witness_four\`、\`witness_ge_four\`、\`witness_cast_int\`、\`witness_cast_rat\`、\`witness_cast_real\`、\`witness_real_ge_four\`。接口只用 \`Nat/Int/Rat/Real/Nat.Prime\`，零 \`sorry\`。
- \`primitive-bridge-sample-meta.json\`：\`status=machine_verified_statement_pending\`、\`primitive_only=true\`、\`non_primitive_symbols=[]\`、\`source_sha256\` 固定；\`commit_sha\` 指向快照提交，\`authored_on_base_commit\` 记录基线。
- 本机编译：Lean 4.36.0 + 只读 mathlib 预编译缓存（rev fc4f59e5，只读 \`LEAN_PATH\`，源文件复制到临时目录编译，未写缓存）：0 错误 0 警告；\`#print axioms\` 全部 ⊆ \`{propext, Classical.choice, Quot.sound}\`。\`check_lean_kit.py\` 与 \`validate_kb.py\` 通过。下游 import 消费回执仍待人工（\`checks_required.downstream_import_and_call=false\`）。

## 6. E3 三大难关诚实性回归

\`replay_bench._run_e3_suite\` 共 3 个用例，每个都要求：不虚构闭合；\`F ⇒ Goldbach\` 空心桥被 V4 拦截；渲染 L3 决策卡（结论 \`blocked_v4_trivial_bridge\`）；断点原因码如实回流。

| 用例 | 卡点 | 期望原因码 |
| :--- | :--- | :--- |
| \`E3-circle-phase\` | 圆法次弧丢弃相位后只剩 \`N^{1/2}\` 逐点界，损失 \`log N\` | \`phase_cancellation_gap\` |
| \`E3-mrt-halasz\` | MRT*/Halász* 只给 almost all N，落不到每个固定 N；反射型 parity 墙 | \`almost_all_to_every_N_gap\`（另报 \`selberg_parity_wall\`） |
| \`E3-frey-curve\` | Frey 曲线 \`y^2 = x(x-a)(x+(N-a))\`，判别式 \`16 a^2 (N-a)^2 N^2\`；BSD/Sha/ABC 只约束根基，与保素计数不匹配 | \`primality_quality_mismatch\` |

\`frey_curve_discriminant\` 按三根 \`0, a, -(N-a)\` 精确计算；\`check_frey_honesty\` 拒绝错误形式 \`x-(N-a)\`（其判别式会变成 \`16 a^2 (N-a)^2 (N-2a)^2\`）。

## 7. M3-5 CLI

| 子命令 | 说明 | 返回码 |
| :--- | :--- | :--- |
| \`atlas-to-graph --atlas A [--allow-missing-references] [--slot S]... [--out O]\` | 图谱 → 有向图 | 0 / 1（拒绝） |
| \`dispatch-dry-run --route R [--proposal P] --project-id --work-id --request-id [--timeout-secs] [--out]\` | 作业包 | 0 / 3（门禁阻断）/ 1（拒绝） |
| \`flywheel-ingest --package K --record X [--route R --created-at T --kb-draft-dir D] [--trap-pack J --state-file S --expected-trap-sha256 H] [--out]\` | 证毕 / 失败回流 | 0 / 1 |
| \`verify-ab-receipt --receipt R [--out]\` | A/B 回执离线校验 | 0 / 1 |
| \`run-replay-bench [--real-atlas A --real-atlas-label L --corpus-kind real\|synthetic]\` | 增加 \`E1_real_atlas\` 层 | 0 / 1 |
| \`appeal\` | 第一战役已有，复用 | — |

## 8. 测试

\`tests/test_m3_cluster_and_flywheel.py\`（31 例）覆盖：

- 全链路：\`pm-atlas index\` → \`atlas_to_graph\` → \`discover\` → \`arbitrate_obstacle\` → \`tool_discovery\`（CEGIS 结构证据 + \`synthesize_breaking_operator\` 自主合成 + 通道 D/E）→ 持久化 \`CircuitBreakerRouter\`（跨进程重载后 F1 折叠）→ 决策卡 → \`cluster_dispatch\` → 飞轮（证毕 + 失败）。
- 负例：符号链接（atlas / 陷阱包）、NaN/Infinity、重复 JSON 键、路径穿越 / 绝对路径、敏感环境变量剥离（值不入包）、空心 \`F ⇒ G\`、无证据的 \`STRUCTURAL_LIMIT_EVIDENCED\`、\`cross_slot_unaligned\`（vonMangoldt / DirichletCharacter / LSeries / WeierstrassCurve 必阻断，L3/L4 门禁 \`blocked_v5_cross_slot_unaligned\`）、L2 超预算、状态篡改、轨迹泄漏文献名、闭包 sorry/admit/本地公理/非标准公理/SHA 不符/claim 不符、陷阱包超行/超长/空行/内置 id 覆盖/固定 SHA 不符、A/B 回执篡改/越预算。
- 依赖 \`PM_ATLAS_BIN\` / \`PM_MATH_CORE_BIN\` 的 3 例在未设置时 skip 并写明原因；pm-atlas 产出不含 \`referenced_decls\` 时同样 skip（不失败）。

## 9. 五项核心指标（离线，tokens_used_actual = 0）

| 指标 | 状态 | 数据集 |
| :--- | :--- | :--- |
| \`blind_breakthrough_reconstruction_rate\` | 提供真实图谱时 \`measured_real_corpus\`（kb 语料 8/24）；否则沿用 E1 合成 \`measured_offline_synthetic\` | \`E1_real_atlas:<label>:<graph12>\` / \`E1_HIDDEN_STEP_ID\` |
| \`cross_theorem_composition_success_rate\` | \`measured_offline_synthetic\` | M2 合成组合图 |
| \`valuable_route_recall\` | \`measured_offline_synthetic\` | M2 合成路线池 |
| \`implicit_assumption_accuracy\` | \`not_measured\`（replay 套件内未接 Rust eval-assumptions 结果） | — |
| \`effective_lemmas_or_gaps_per_1m_tokens\` | \`not_measured\`（无在线运行） | — |

## 10. 已知限制

- 真实语料只有仓内 4 个 Lean 文件；mathlib 全量语料未跑。
- \`referenced_decls\` 是表层标识符，解析为启发式，多义一律视为外部引用（偏保守，可能漏边）。
- 同预算在线 A/B 未运行，只有 \`not_measured\` 回执与校验器。
- 集群派发只做 dry-run；真实 sandbox/real 阶段需要凭据与人工批准。
- PrimitiveBridgeSample 的下游 import 消费回执与人工审查仍待完成。

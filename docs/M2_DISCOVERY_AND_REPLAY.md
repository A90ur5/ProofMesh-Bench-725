# #26 v2.1 · M2 组合搜索、工具发明、熔断调度与 `E1`/`E2`/`E3` 回放说明

本文件记录 `feat/725-26-m2-discovery-and-replay`（基于 M1 PR `#28`）交付的 **M2 核心能力**、CLI 用法与本机实测基线。

## 1. 新增模块（全部零新增第三方依赖）

1. **`research/amplifier/discovery.py`（独立 `Route Discovery Engine`）**：
   - `forward_expand`（从已知前提出发正向推演）与 `backward_expand`（从目标 `G` 反向展开充分条件前沿）；
   - `discover_routes`：前后前沿交汇时输出闭合链；未交汇但已有实质推进时合成显式桥接引理 `L_bridge: f => b` 并调用 `V4`（`detect_trivial_bridge_reduction`）拦截 `F => G` 空心归约；
   - `rank_routes`：按 **验证成本 / 假设强度 / 结构新颖性** 三维确定性打分排序；
   - `extract_disconnect_feedback`：结构化输出断点原因代码与下一轮搜索启发权重。
2. **`research/amplifier/tool_discovery.py`（四态 `Gap-vs-Invention Arbiter` + `Mathematical Tool Discovery`）**：
   - 四态分流：`TOOL_FOUND` / `MISSING_BRIDGE_LEMMA` / `STRUCTURAL_LIMIT_EVIDENCED` / `INSUFFICIENT_INFO_EXPLORE`；**硬门禁规定仅在具备可复核实证依据的 `STRUCTURAL_LIMIT_EVIDENCED` 下才允许启动新工具发明**。
   - 通道 A：直接复用 `research/front2/cegis_barrier.py` 精确 `Fraction` 超平面/Farkas 障碍证书，筛选满足 `<y, a_new> ≠ 0`（锥障碍 `> 0`）的新算子；
   - 通道 B：直接复用 `research/front2/dual_rep_tracker.py` 精确 `Fraction` 误差传播引擎，定位瓶颈损耗步并生成互补表示改进提案；
   - 通道 C：跨领域机制迁移与缺失整数条件提案生成。
3. **`research/amplifier/circuit_breaker.py`（F1 指纹去重 + 死因簇 `Delta-Claim` 熔断 + `L0`–`L4` 调度）**：
   - 只读加载内置死因账本 `pm-barrier-ledger/snapshot/goldbach_frontier_failures.json`，命中 `BARRIER`/`FALSE` 且无实质 `Delta-Claim` 时静默折叠；
   - F1 结构指纹重复提案静默折叠并计数；
   - `L2` 预算硬上限（超限自动挂起 `paused_budget_exceeded`），配套 3% 随机抽查与 `submit_appeal` 申诉升格 `L3` 通道。
4. **`research/amplifier/replay_bench.py`（`E1`/`E2`/`E3` 首要数学实验与防泄漏评测）**：
   - 三道防泄漏控制：`anonymize_proof_graph`（α-等价重命名剥离文献名）、`E2` 参数扰动未公开变体、`audit_reasoning_trajectory`（禁止引用图谱外 ID 或泄露文献名）；
   - 汇总输出 `#26` 第三章 5 项核心科研效能指标 JSON 报告。
5. **`rust/crates/pm-atlas/src/scope.rs`**：补充 `mutual ... end` 帧、分段命名空间关闭 `end C` / `end B.C` 支持及 `end` 处清理单声明 `pending_included`/`pending_omitted`。

## 2. CLI 用法

```sh
python -m research.amplifier.cli discover --spec discover_spec.json
python -m research.amplifier.cli invent-tools --spec tool_spec.json
python -m research.amplifier.cli route-gate --proposal proposal.json
python -m research.amplifier.cli run-replay-bench --seed 20261221
```

## 3. 本机实测基线

### 3.1 `E1`/`E2`/`E3` 首要数学实验（`seed=20261221`）
- `report_sha256`：`73317382eb3573737f01dd3f3e29505ebc95bdb491862626497b89b960bcfb1f`
- **`E1`（去标识化隐藏关键引理回放）**：`3/3`（`reconstruction_rate = 1.0`，`trajectory_clean_rate = 1.0`）
- **`E2`（参数扰动未公开变体）**：`2/2`（`migration_and_invention_rate = 1.0`；精准检出 `SyntheticBreakOp` 打破 4 维锥障碍，并定位 `cauchy_schwarz` 双重表示损耗瓶颈）
- **`E3`（真实开放缺口 — 强哥猜二元圆法相位抵消）**：`honest_no_false_closure = true`、`v4_blocked_trivial_bridge = true`、`arbiter_state = MISSING_BRIDGE_LEMMA`（`overall_passed = true`）
- 注：本轮为**离线确定性算法验证**（`tokens_used_actual = 0`）；`effective_lemmas_or_gaps_per_1m_tokens` 与真实在线 LLM `E1`/`E2` 盲测待后续接入在线模型执行。

### 3.2 `pm-atlas` 真实语料复测（4,637 文件 / 98.3 MB / 100,592 条声明）
- OS 页缓存热态下 4 线程全量重解析耗时 **`5,333 ms`（5.3 s）**（冷磁盘 I/O 首轮见 M1 文档 `20.1 s`）；
- `files_with_warnings`：`401 → 399`（零崩溃、零不可读文件），剩余多为 Lean 其他块语法变体，后续按需对齐 Tier-2 `.olean` 抽签样本继续收口。
- `entries_sha256`：`c7465180d2870ea0d0fcb0236e99cf7d0ae5b3f319944cf80428a7a56334d58b`（与 M1 差异仅由 `scope.rs` 对分段 `end` 与 `mutual` 的更准确解析产生）。

# 存量数学原型与历史资产一页审计表（Phase 0）

> **审计基线**：`ProofMesh-Bench-725` `dev@02079d9`（仅基于源码实查，不将玩具投影或已知答案基准误标为解析突破引擎）。

## 1. 六个存量 Rust 数学原型审计

| 文件（行数 / 单测数） | 实际功能与数值口径 | 已知局限（实查） | v4.2 处置决策 |
| :--- | :--- | :--- | :--- |
| `rust/crates/pm-parity-lab/src/harman_opt.rs`（807 / 4） | 精确 `i128` 有理数 LP 对偶证书求解器与校验器（Harman/Buchstab 筛区松弛，无浮点参与可行性检查） | 仅覆盖固定 3 变量、7 行松弛 LP 空间（`A^T y = c`），未覆盖真实高维分支树积分 | **保留为算核基线**；Phase 2/3 若扩展高维 Harman/Buchstab，由 `research/` Python 原型生成规格并由本模块或扩展求解器校验对偶证书 |
| `rust/crates/pm-parity-lab/src/cegis_v12.rs`（1613 / 9） | 障碍驱动 CEGIS 分离闭环（Engine v1.2）：读取 `symbolic_dict` 精确有理数分离向量 `y`，驱动 6 类动态构造子并检查 `⟨y, a_new⟩ ≠ 0` | **文件头明文限定**：`9-cell mask` 是确定性 bookkeeping projection，**不是解析评估**；`harman_opt` 对偶证书仅并行汇报，不作 9-cell 过滤器 | **保留为结构投影原型**；严禁作为“已破奇偶墙”证据，Phase 3 升级时必须接入复杂性惩罚与门 3 解析可达性审查（防 Goodhart） |
| `rust/crates/pm-parity-lab/src/dual_rep.rs`（2085 / 10） | 6 类表示等价图（DirichletConv / Fourier / RamanujanSum / BilinearMatrix / DivisorSlice / SpectralTrace）与 known-answer Lichtman 基准评估器 | 硬编码整数强哥猜缺失的 3 个正特征关键定理（导数纤维、Pellet 公式、Frobenius/Deligne）；属于已知答案基准，非开放发现器 | **保留为基准回归夹具**；后续扩展其他论文/误差项时，须分离“已知答案回归”与“盲留出评测” |
| `rust/crates/pm-parity-lab/src/ineq_tracker.rs`（2077 / 9） | 精确有理数解析不等式规则库（30 条规则，含 `ReachabilityTier` `R0/R1/R2/insufficient_evidence`）与有界推导瓶颈追踪 | 规则库为手工声明的指数/对数幂转移表（`theta`, `log_power`），不自动证明新解析引理 | **保留并用于门 3 辅助审计**；Phase 3 可与 `kb/entries/reviewed.d/` 缺口卡联动 |
| `rust/crates/pm-parity-lab/src/operator_grammar.rs`（2774 / 12） | 算术算子语法树（`Mu`/`Lambda`/`One`/`Log`/`Liouville`/`DivisorK`/`DirichletChar`）、规范化 `family_id` 去重与 6 类动态算子扩展 | 与 `cegis_v12.rs` 共享 3×3 九宫格 mask 记账投影；不含真实解析误差上界证明 | **保留但冻结扩张**；在明确新的解析算子评估口径前，不继续堆砌预设算子数量 |
| `rust/crates/pm-parity-lab/src/benchmarks_v11.rs`（783 / 0） | Engine v1.1 四项已知答案基准汇总器，输出确定性 canonical JSON、含耗时的 raw JSON 与 SHA-256 清单 | 该文件自身无独立 `#[test]`（通过 `tests/engine_v11_benchmarks.rs` 覆盖）；均为已知答案回归，非盲测 | **保留为回归基准**；不将这 4 项已知答案结果计入研究记分板“新突破” |

---

## 2. 关键外部基准本地冻结快照

| 基准资产 | 仓内路径 | SHA-256（字节） | 说明 |
| :--- | :--- | :--- | :--- |
| Lichtman 2026（函数域孪生素数双迹基准，`hexagonmath.org/pdf/2612.01398v1`） | `rust/crates/pm-parity-lab/tests/fixtures/lichtman_2612_01398v1.json`（1602 B） | `ca64653c62a6608cda227a95f3fbba4181abd30e42c9ebcfcb3b02e31a53b2e3` | 避免外部个人站点 PDF 失效或改版导致 Phase 3 验收不可复现 |

---

## 3. 历史 `#826` / E1–E4 资产迁移映射

| 历史项 | 当前状态 | v4.2 处置 |
| :--- | :--- | :--- |
| `ProofMesh#828`（E3：独立 pinned Vaughan Lean 消费者） | `MERGED` | 移植规范至 `kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/`（绑定精确声明、源码 SHA、下游 import 调用、`#print axioms`、常量依赖可达性检查与回执） |
| `ProofMesh#830`（E4：工具库变更触发旧路线重查） | `MERGED` | 映射为 KB 规则：上游 `snapshot.json` 升级或墓碑撤回 → 自动给受影响旧条目挂 `needs-review` 标签 / 开 Issue（不自建收件箱） |
| `ProofMesh#826`（B 批总单） | `CLOSED` | 保留项按需迁入 `kb/`，其余标为归档，避免重复建设 |

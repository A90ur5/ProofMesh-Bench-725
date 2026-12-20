# 契约边界、Track 映射与留出集规范（v4.2）

> **基线**：`ProofMesh-org/ProofMesh-Bench-725` **`dev@02079d9`**（PR `#8` 已合入 `dev`；`main` 仍为 `86e38ff`）。  
> **总规划**：[`ProofMesh-Bench-725#9`](https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/9)

---

## 1. 变更分级与爆炸半径隔离（L0–L3）

| 层级 | 覆盖范围 | 允许改动策略 |
| :--- | :--- | :--- |
| **L0** | `ProofMesh-Verifier`、打金验证生产链 CI、`ProofMesh-Bench-Lean4` | 仅性能优化、Bug 修复与监控；725 严禁飞线改动 |
| **L1** | `ProofMesh` 主仓内核、数据库迁移、`/api/v4/projects`、`tests/cross_repo/workbenches-v1.json` | 提需评审；升版 `bench.json` 必须跨仓联动 PR |
| **L2** | `ProofMesh-Adapter-Goldbach` 等领域适配器 | 按需修改 |
| **L3** | `ProofMesh-Bench-725`（`rust/`、`contracts/runner-v1/`、`kb/`、`research/`） | 高频独立迭代，不震动 L0/L1 |

---

## 2. `bench.json` `0.1.0` 锁定面（Phase 0 / 1a 零改动）

| 固定文件 | SHA-256 / 固定断言 | 改动条件 |
| :--- | :--- | :--- |
| `bench.json` | `83a88e4efb9beff87cf95e81f02116edd6c0e79c30c6b7c9b9293247d71c3a05` | 仅 `version: "0.1.0"`、`work_kinds: ["hypothesis_probe"]`、`delivery_kinds: ["probe_report"]`（`auto_accept_on_verify_pass: false`） |
| `examples/request.json` | `4b546c452bdd7192e4adc932a9580f8d3888b02b90d7e7d474eff0b0af9442cf` | 须与 `bench.json` 字段严格一致 |
| `rust/crates/pm-parity-lab/tests/fixtures/reflection_small.v02.json` | `820f66619a2f0fdf94a934d4c3fd8c2aa7caa6f56d21c855d893798a18db3ad3` | 主仓 `tests/cross_repo/workbenches-v1.json` 固定其输出节选摘要 `report_sha256` |

- **升版规则**：若未来需要新增 `work_kind` 或 `delivery_kind`（如 `0.2.0`），必须同步发起跨仓 PR 更新 `ProofMesh/tests/cross_repo/workbenches-v1.json` 的 `manifest_sha256`、夹具与 E2E 测试。本仓 **Phase 0 / 1a 保持 `0.1.0` 逐字节不动**。

---

## 3. 五大模块 ↔ 三条轨道 ↔ `work_kinds` 显式映射

| 轨道 | 对应模块（v4.2） | `bench.json 0.1.0` 承载方式 | 规划 `0.2.0` `work_kind`（需跨仓联动） |
| :--- | :--- | :--- | :--- |
| **Track-R（归约与缺口编译）** | A–E 上游缺口、声明语义核对（`statement_scope_audit`） | `hypothesis_probe` + `params.track = "R"` | `gap_compilation` / `reduction_audit` / `statement_scope_audit` |
| **Track-B（门禁候选生成）** | A（Harman）、B（次弧/扩张图）、C（CEGIS）、D（双表示）、E（算术张量） | `hypothesis_probe` + `params.track = "B"` | `barrier_probe` / `weight_optimization` / `dual_rep_search` |
| **Track-F（专职证伪审计）** | B2 证伪猎手、反例与边界/归一化审计 | `hypothesis_probe` + `params.track = "F"` | `counterexample_audit` |

> `delivery_kind` 在 `0.1.0` 统一为 `probe_report`（`evidence_level: "numerical"`，`verification_status: "unverified"`）；**Runner `verdict = "passed"` 仅表示执行按契约完成，绝不自动接受交付或写入正式证明图**。

---

## 4. `runner-v1` 与 PM 桥接缺口清单

| 组件 / 通道 | 当前状态 | 缺失项与推进阶段 |
| :--- | :--- | :--- |
| **`contracts/runner-v1/adapter.py`** | **Phase 1a 已落地** | 零依赖 Python 封装 `pm-parity-lab run`；支持 `config_sha256`/`result_sha256`、`duration_ms`、可选 `tokens_used`/`model_id`、`compute_tier`（`lite`/`standard`/`heavy`）与 `--dry-run` |
| **PM HTTP 正向桥接（E6）** | **未接入真实服务端** | 当前仅本地 `DeliveryOutbox` 与注入的 `ProjectDeliveryTransport`；Phase 2 按 **`dry-run → sandbox host → real project`** 三步接通，并利用 `supersedes_delivery_id` / 活跃分支锁消除“双 accepted 无唯一收束” |
| **KB → PM/Lean4 反向失效通道** | **契约已定义，自动化待建** | 当 `kb/entries/` 新增 `status: "retracted"` 或 `"refuted"` 墓碑记录时，须反向向引用该 `canonical_id` 的 PM / Lean4 工单挂 `needs-review` 标签或开 Issue（映射 `#830`，不自建收件箱） |

---

## 5. 留出集命名统一规范（消除历史撞名）

实查 `rust/crates/` 现存命名冲突如下：

1. `pm-parity-lab/src/main.rs` 与 `calibration.rs` 的 CLI 参数 `--split` 仅区分 `explore` / `holdout`（无 `val` 与 `regression_seed` 区分）；
2. `pm-parity-lab/src/anti_cheat.rs` 使用 `holdout_rows` / `blind holdout` 指代防作弊校准矩阵；
3. `pm-parity-daemon/tests/fixtures/probe_holdout_5e5.v02.json` 与 `run-gap-campaign --stage holdout` 将 `5e5` 固定夹具与 Stage 2 blind holdout 同称 `holdout`。

自 v4.2 起，`kb/` 与所有新实验脚本统一采用以下四个互斥的 `dataset_split` 值：

| `dataset_split` | 含义 | 可否被候选产生者读取 |
| :--- | :--- | :--- |
| `explore` | 日常探索与开发调试 | 可以 |
| `val` | 冻结验证集（用于调参比较与基线对照） | 仅只读评估 |
| `blind_holdout` | 盲留出集（候选产生者不接触标签） | 禁止接触标签 |
| `regression_seed` | 已知公开历史回归种子（如 12-19 A1/A2/B1/B2、`reflection_small`） | 可以（**严禁混充盲留出集**） |

> 注：为保持 `bench.json 0.1.0` 与既有 Rust CLI 兼容，Rust 侧 `--split explore|holdout` 参数名暂不破坏，映射关系由 `contracts/runner-v1/adapter.py` 与 `kb/` 元数据显式维护。

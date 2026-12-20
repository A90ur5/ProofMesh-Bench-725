# 725 实验研究台（白磷苍星计划 · v4.2）

四个 Rust crate 来自 [ProofMesh 的 725-dev 快照](https://github.com/ProofMesh-org/ProofMesh/tree/b3f60d0e1c59810db969a25b08626d949afc5f8c/rust/crates)。保留上游 MIT 许可、测试夹具、障碍快照与参考签名。独立 workspace 沿用原有目录结构，锁文件已按子集收敛。

> 当前总规划与进度跟踪：[#9 — 725 奇偶墙特攻工程 v4.2 独立模块化架构与收敛总规划](https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/9)（基线 `dev@02079d9`；`main` 仍为 `86e38ff`）。

## 目录结构（v4.2 模块化边界）

| 路径 | 职责 | 跨仓固定面 / 变更级别 |
| --- | --- | --- |
| `rust/crates/pm-parity-lab` | 数值探针、校准、实验循环与 6 个存量研究原型 | `run` 命令与 `reflection_small.v02.json` 节选报告 |
| `rust/crates/pm-parity-daemon` | 实验编排、检查点恢复与本地 `DeliveryOutbox` | 主仓联调运行 `delivery_recovery` 测试 |
| `rust/crates/pm-barrier-ledger` | 障碍记录快照与晋级规则库 | 被 `pm-parity-lab` 与 `daemon` 依赖 |
| `rust/crates/pm-success-miner` | 成功案例索引与检索 | 独立研究工具 |
| `rust/crates/pm-math-core` | **新 725 数学引擎核心算核**：分段算术基、Vaughan 分解、门 1 对抗族、FFT 反射卷积/次弧能量谱、精确 Farkas 验证器 | 零新增外部依赖，供上层模块复用 |
| `contracts/runner-v1/` | 零外部依赖 Python `runner-v1` 双模式薄适配层（`parity_725` / `math_core`） | 对齐 ProofMesh `LAB_RUNNER_CONTRACT.md` |
| `contracts/pm-bridge/` | 零外部依赖 `/api/v4/projects` 薄 HTTP 客户端（预写 outbox、幂等重放、禁自审） | 对齐 ProofMesh `PROJECT_WORKBENCHES.md` |
| `kb/` | 零冲突分片知识协作台（Phase 1a 仓内先行，后续可 `subtree` 拆出） | `auto_data.d/` 纯数据与 `reviewed.d/` 人工审隔离 |
| `research/` | 轻量 Python 数学研究原型入口 | 统一走 `runner-v1` JSON 契约，不侵入 L0/L1 |
| `docs/` | 契约边界、底层架构说明（[FOUNDATION_ARCHITECTURE.md](docs/FOUNDATION_ARCHITECTURE.md)）、存量原型审计 | 文档基线 |

`bench.json` 当前锁定 `0.1.0`：`schema_version=1`、`bench_id=parity-725`、`work_kinds` 仅含 `hypothesis_probe`、`delivery_kinds` 仅含 `probe_report`（`auto_verify_capability=lab725:holdout-check`，`auto_accept_on_verify_pass=false`）。`examples/request.json` 是合成请求，`content_sha256` 取 `bench_id` 的 UTF-8 字节 SHA-256。清单不会自动注册或授权。

主仓 `tests/cross_repo/workbenches-v1.json` 固定本仓提交、`bench.json` 字节摘要、夹具路径与 `pm-parity-lab run` 的节选报告摘要。完整契约边界、Track ↔ 模块 ↔ `work_kinds` 映射与升级规则见 [docs/CONTRACT_BOUNDARY.md](docs/CONTRACT_BOUNDARY.md)；6 个存量数学原型能力/限制审计见 [docs/PROTOTYPE_AUDIT.md](docs/PROTOTYPE_AUDIT.md)。

## 本地三档算力与耗时口径

| 档位 | 规模上限 | 适用场景 |
| --- | --- | --- |
| `lite` | `N <= 10^6` | 低配机快速自检、单次探针、PR 回归验证 |
| `standard` | `N <= 10^7` | 日常对照实验与基准复跑 |
| `heavy` | `N <= 10^8` | 大数筛表与全量回归测试（数百 MB 内存） |

耗时分别计账，绝不混淆：
- **暖缓存 Rust 算核单测**：目标 `<2 分钟`；
- **冷启动 / 首次单 Lean 模块编译（带 Mathlib 缓存）**：实测约 `~300 秒` 量级。

## 本地跑通

需要 Rust 1.88+ 与 Python 3.11+。在本仓根目录执行：

```sh
# 1. 小样例（lite 档位，秒级）
cargo run --locked --manifest-path rust/Cargo.toml -p pm-parity-lab -- \
  run rust/crates/pm-parity-lab/tests/fixtures/reflection_small.v02.json \
  --max-n 1006 --split explore --timeout-secs 10

# 2. 通过 runner-v1 薄适配层执行 / 干跑
python3 contracts/runner-v1/adapter.py \
  --job contracts/runner-v1/examples/parity725-job.json \
  --out /tmp/parity725-result.json --dry-run

# 3. 校验 kb/ 分片与运行 Python 契约测试（无网络、无执行 PR 脚本）
python3 kb/scripts/validate_kb.py
python3 -m unittest discover -s tests -p "test_*.py" -v

# 4. 全量 Rust 检查与测试（与 CI 一致；全量测试含 1e8 筛表回归）
cargo fmt --manifest-path rust/Cargo.toml --all -- --check
cargo clippy --locked --manifest-path rust/Cargo.toml --all-targets -- -D warnings
cargo test --locked --manifest-path rust/Cargo.toml --workspace
```

每个二进制的 `--help` 给出完整参数。`pm-parity-lab` 还提供 `run-loop`、`run-experiment-b`、`run-experiment-c`、`run-v11-benchmarks`、`run-anti-cheat`；`pm-parity-daemon` 提供 `run-campaign`、`resume-campaign`、`run-gap-campaign`；`pm-success-miner` 提供 `index`、`mine`。

## 如何做实验与提交分片

- **candidate JSON v02**（见 `rust/crates/pm-parity-lab/tests/fixtures/*.v02.json`）：必填 `schema_version: 2`、`mode: "probe"`、`probe_type`（`reflection_mobius` / `bilinear_type2` / `short_interval_entropy`）、`proof_status: "numerical"`、`id`、`statement`、`target_task`、`target_node`、`node_version`、`even_n`、`deduction`、`required_saving`、`missing_inputs`。
- **实验输出边界**：先检查报告中的 `proof_status`、`rough_control_verdict`、`missing_inputs`。数值输出不是已证明结论，绝不直接写入正式证明图。
- **KB 分片与 AI 提交规范**：请阅读 [AGENTS.md](AGENTS.md)。

研究台只写自己的运行状态，不访问 PM 数据库或网络。`pm-parity-daemon::delivery` 先原子落盘本地 outbox，再通过注入的 `ProjectDeliveryTransport` 边界提交交付。真实 PM 租约、交付、复核接口接入（按 `dry-run → sandbox host → real project`）由 [#9](https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/9) 与 [docs/CONTRACT_BOUNDARY.md](docs/CONTRACT_BOUNDARY.md) 跟踪。

## 协作

开发变更基于 `dev`，稳定基线保留在 `main`。参考[主仓架构提案](https://github.com/ProofMesh-org/ProofMesh/issues/885)与[本仓 v4.2 总规划 (#9)](https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/9)。

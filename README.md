# 725 实验研究台

四个 Rust crate 来自 [ProofMesh 的 725-dev 快照](https://github.com/ProofMesh-org/ProofMesh/tree/b3f60d0e1c59810db969a25b08626d949afc5f8c/rust/crates)。保留上游 MIT 许可、测试夹具、障碍快照与参考签名。独立 workspace 沿用原有目录结构，锁文件已按子集收敛。

## 组件与契约边界

| crate | 二进制 | 用途 | 跨仓固定面 |
| --- | --- | --- | --- |
| pm-parity-lab | `pm-parity-lab` | 数值探针、校准、实验循环 | `run` 命令与 `reflection_small.v02.json` 的节选报告 |
| pm-parity-daemon | `pm-parity-daemon` | 实验编排、检查点与恢复；`delivery` 模块提供交付节选、本地 outbox 与对账 | 主仓联调运行其 `delivery_recovery` 测试 |
| pm-barrier-ledger | 库 | 障碍记录快照与晋级规则 | 被 `pm-parity-lab` 与 daemon 依赖 |
| pm-success-miner | `pm-success-miner` | 成功案例索引与检索 | 独立研究工具 |

`bench.json` 是 workbench-v1 清单：`schema_version=1`、`bench_id=parity-725`、`version=0.1.0`、`work_kinds` 含 `hypothesis_probe`、`delivery_kinds` 含 `probe_report`（`auto_verify_capability=lab725:holdout-check`，`auto_accept_on_verify_pass=false`）。`examples/request.json` 是合成请求，`content_sha256` 取 `bench_id` 的 UTF-8 字节 SHA-256。清单不会自动注册或授权。

主仓 `tests/cross_repo/workbenches-v1.json` 固定本仓提交、`bench.json` 字节摘要、夹具路径与 `pm-parity-lab run` 的节选报告摘要，联调还会运行 `cargo test -p pm-parity-daemon --test delivery_recovery`。改动 `bench.json` 字节、`reflection_small.v02.json` 或该报告的输出字段时，需要主仓同步升级 pin 与期望摘要；只改其它内部代码，合入后也需更新 pin 的提交号。

## 本地跑通

需要 Rust 1.88+（CI 使用 stable）。在本仓根目录执行：

```sh
# 小样例（秒级）；--out 可把完整报告写入文件
cargo run --locked --manifest-path rust/Cargo.toml -p pm-parity-lab -- \
  run rust/crates/pm-parity-lab/tests/fixtures/reflection_small.v02.json \
  --max-n 1006 --split explore --timeout-secs 10

# 全量测试：含筛表上限 1e8 的回归，需数百 MB 内存和数分钟
cargo test --locked --manifest-path rust/Cargo.toml --workspace

# 静态检查（与 CI 一致）
cargo fmt --manifest-path rust/Cargo.toml --all -- --check
cargo clippy --locked --manifest-path rust/Cargo.toml --all-targets -- -D warnings
```

每个二进制的 `--help` 给出完整参数。`pm-parity-lab` 还有 `--out`、`--source`、`--frozen-configs`、`--batch-dir/--out-dir`，以及研究入口 `run-loop`、`run-experiment-b`、`run-experiment-c`、`run-v11-benchmarks`、`run-anti-cheat`。`pm-parity-daemon` 提供 `run-campaign`、`resume-campaign`、`run-gap-campaign`。`pm-success-miner` 提供 `index`、`mine`。

## 如何做实验与自定义

单次实验的输入是一份 candidate JSON，示例见 `rust/crates/pm-parity-lab/tests/fixtures/*.v02.json`：

- 必填：`schema_version: 2`、`mode: "probe"`、`probe_type`、`proof_status: "numerical"`、`id`、`statement`、`target_task`、`target_node`、`node_version`、`even_n`、`deduction`、`required_saving`、`missing_inputs`。
- `probe_type` 三选一：`reflection_mobius`（可选 `shift`、`statistic`、`small_prime_cutoff`）、`bilinear_type2`（可选 `alpha`、`beta`、`m_exp`）、`short_interval_entropy`（可选 `window`、`offset`）。探针专用选项不能混用到其它类型。
- `even_n` 为 4–32 个升序互异的偶数（≥100，且不超过 `--max-n`）；`roughness_exp` 可省略（默认 `[0.15, 0.25]`），否则为 1–8 个位于 `(0, 0.5)` 的互异有理指数。
- 自定义输入后先看报告中的 `proof_status`、`rough_control_verdict`、`missing_inputs`。实验输出是数值证据，不能当作已证明结论。
- 批量与编排：`--batch-dir` 运行多份 candidate；`pm-parity-daemon run-campaign` 读取 campaign spec（`schema_version`、`campaign_id`、`candidate_budget`、`tasks`，完整样例见 `tests/campaign_resilience.rs`）；`run-gap-campaign` 用 `--gap-spec` 自定义 gap 实验。
- 成功案例检索：`pm-success-miner index --corpus-root <lean-dir> --out index.json`，再 `mine --index index.json --target <内置档位|profile.json> --out report.json`。内置档位与 profile JSON 字段见 `--help` 和 `src/profiles.rs`。

研究台只写自己的运行状态，不访问 PM 数据库或网络。`pm-parity-daemon::delivery` 先原子落盘本地 outbox，再通过注入的 `ProjectDeliveryTransport` 边界提交交付；真实 PM 租约、交付与复核接口的接入仍由[本仓首期任务](https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/1)跟踪。

## 协作

开发变更基于 `dev`，稳定基线保留在 `main`。参见[主仓架构提案](https://github.com/ProofMesh-org/ProofMesh/issues/885)和[本仓首期任务](https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/1)。

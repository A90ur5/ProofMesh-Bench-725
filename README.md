# 725 实验研究台

四个 Rust crate 来自 [ProofMesh 的 725-dev 快照](https://github.com/ProofMesh-org/ProofMesh/tree/b3f60d0e1c59810db969a25b08626d949afc5f8c/rust/crates)。保留上游 MIT 许可、测试夹具、障碍快照、E4 配置与参考签名。独立 workspace 沿用原有目录结构，锁文件已按子集收敛。

| 模块 | 用途 |
| --- | --- |
| pm-parity-lab | 数值探针与可复现实验 |
| pm-parity-daemon | 实验编排、检查点与恢复 |
| pm-barrier-ledger | 障碍记录与晋级规则 |
| pm-success-miner | 成功案例索引与检索 |

先运行小样例。完整测试含上限为一亿的筛表回归，需预留数百 MB 内存和数分钟时间。

```sh
cargo run --locked --manifest-path rust/Cargo.toml -p pm-parity-lab -- run rust/crates/pm-parity-lab/tests/fixtures/reflection_small.v02.json
cargo test --locked --manifest-path rust/Cargo.toml --workspace
```

迁出时仅调整了 campaign_resilience 中一次模拟中断的同步点，等待第一个子任务的完成事件写入后再终止进程。检查点和事件之间崩溃的恢复语义仍由 #1 跟踪。实验输出保留证据等级，不能用作已证明结论。尚未接入 PM 的真实租约、交付或复核接口。

## 研究台契约草案

`bench.json` 声明能力，`examples/request.json` 是合成请求，摘要取研究台 ID 的 UTF-8 字节。将请求交给 [Verifier](https://github.com/ProofMesh-org/ProofMesh-Verifier) 离线检查时只应收到未执行状态。清单不会自动注册或授权。

## 从已认领的工作准备交付

`pm-parity-lab prepare WORK.json CLAIM.json REQUEST_ID STATE_DIR` 读取 Host 返回的原始 JSON，在本地运行探针并冻结提交请求。以下命令从仓库根目录运行，示例使用合成数据。

```sh
state=$(mktemp -d)
cargo run --locked --manifest-path rust/Cargo.toml -p pm-parity-lab -- \
  prepare examples/work.json examples/claim.json r1 "$state" > "$state/first.json"
cargo run --locked --manifest-path rust/Cargo.toml -p pm-parity-lab -- \
  prepare examples/work.json examples/claim.json r1 "$state" > "$state/replay.json"
cmp "$state/first.json" "$state/replay.json"
cat "$state"/*/checkpoint.json
```

在授权项目中，用 `POST /api/v4/projects/{p}/work/{w}/claim` 的回执替换 CLAIM，用同一成员随后取得的 `GET /api/v4/projects/{p}/work/{w}` 响应替换 WORK。输入文件只含 JSON 正文，不保存请求头。程序逐项核对项目、工作、研究台、清单版本、工作版本、持有人、租约轮次和到期值，并要求工作状态为 `LEASED`。已发租约按工作锁定的清单执行，当前绑定暂停或升级不覆盖该清单。仅支持 `examples/work.json` 中的 `hypothesis_probe` 配置，内置 `reflection_small.v02.json`，分组 `explore`，最大 N 为 1006，单次上限 10 秒。

每台机器应为同一运行复用同一个受保护的持久目录。程序对项目、工作、工作版本的 JSON 数组计算 SHA-256，以此为目录名独占预留一次预算。完成后再次输入相同请求会逐字节核对归档并返回原请求。身份、轮次或请求 ID 改变，文件不全、损坏或已有失败记录时停止，不自动重算。新工作版本单独计费。

同一项目、工作和作者的请求 ID 跨工作版本保留。复核退回后请换用新 ID。例如版本 1 使用了 `r1`，版本 2 再用 `r1` 会在扣减预算前停止，换用 `r2` 仍可运行。不同作者可以使用相同 ID。

首次为新运行预留预算时，程序读取已有提交意图对应的 `input.json`，在状态目录下建立 `.requests` 索引。旧归档仍可原样重放。升级后请保留整个状态目录，避免新旧程序交替写入。索引只记录本地预留，无法获知其他机器的提交。若预留请求 ID 后进程中断，该 ID 可能继续被占用。

| 文件 | 用途 |
| --- | --- |
| `input.json`、`candidate.json` | 冻结认领字段、锁定清单、配置、来源、预算、引擎及入口版本和候选原文。配置摘要按换行规范化后的候选字节计算 |
| `report.json` | 完整数值报告。研究台 `report_sha256` 对移除同名字段后排序压缩的 JSON 计算。另以 `report_file_sha256` 记录完整文件字节 |
| `excerpt.json` | 保留样本、负结果、缺失条件与推导说明。UTF-8 正文含末尾 LF，上限 64 KiB，`content_sha256` 供核对 Host 回执 |
| `checkpoint.json`、`intent.json` | 记录已用次数、各摘要和待提交状态。最后持久化 POST 请求体，再输出完全相同的字节到标准输出 |
| `failure.json` | 探针超时或运行中 I/O 失败记录 `environment_failure` 与诊断。报告验证失败记录 `invalid_result`。若存储本身不可写，错误从标准错误输出，归档不完整时停止 |

程序不访问网络，不判断离线快照此刻是否仍获授权。提交前由调用方复查 Host 的实时状态与具名身份。只有成功退出时的输出才可用于原项目和工作的 `POST /work/{w}/deliveries`。Host 最终裁定租约、交付和复核。此阶段不自动发送、切换持租人或补偿中断。数值证据保持 `numerical`，不产生证明结论。

### 核对上游夹具

[上游 b3f60d0e](https://github.com/ProofMesh-org/ProofMesh/tree/b3f60d0e1c59810db969a25b08626d949afc5f8c/rust/crates) 与本仓基线 `86e38ff` 的四个 crate 共 74 个文件中，73 个 Git blob 相同。唯一差异为 `pm-parity-daemon/tests/campaign_resilience.rs` 中断同步点。探针输入、障碍快照、内置案例检索和参考报告等 17 个文件的 SHA-256 直接来自上游 Git blob，见 [清单](docs/fixtures.sha256)。可在 Linux 上独立复核。

```sh
sha256sum --check docs/fixtures.sha256
cargo test --locked --manifest-path rust/Cargo.toml -p pm-parity-lab --bin pm-parity-lab
cargo test --locked --manifest-path rust/Cargo.toml -p pm-parity-lab --lib three_v02_probes_match_python_fixture_reports
cargo test --locked --manifest-path rust/Cargo.toml -p pm-barrier-ledger -p pm-success-miner --lib
```

样例报告内部摘要为 `8e75d81f666469bf9bef0a2d605094e681310cce349cfc5ee815964553a58890`，提交正文摘要为 `9c846cfe9838ba1c04a3791244a5c127b7b07f12963d24c2bb188cb9bca7ad31`。后者与 PM 的 `bench-725-report.json` 一致。

## 协作

使用 Rust 1.88+，建议在 Linux 运行。参见[主仓架构提案](https://github.com/ProofMesh-org/ProofMesh/issues/885)和[本仓首期任务](https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/1)。开发变更请基于 `dev`，稳定基线保留在 `main`。

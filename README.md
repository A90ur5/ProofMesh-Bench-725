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

## 协作

使用 Rust 1.88+，建议在 Linux 运行。参见[主仓架构提案](https://github.com/ProofMesh-org/ProofMesh/issues/885)和[本仓首期任务](https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/1)。开发变更请基于 `dev`，稳定基线保留在 `main`。

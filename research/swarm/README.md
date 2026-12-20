# `research/swarm/` — MathSwarm 可插拔子模块（Track-F / `#11`）

本目录将 [`ProofMesh-Bench-725#11`](https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/11) 的对抗审查、见证复算与失败回流机制实现为**零外部依赖、可独立运行与卸载的同仓子模块（“模块的模块”）**：

- **零 PM 依赖**：无服务、无模型密钥即可离线重放完整案例包；
- **零反向污染**：删除或关闭本目录后，`pm-math-core`、`bench.json 0.1.0` 和跨仓固定面零回归；
- **安全红线**：F3 见证检查器仅收纯数据（`<= 256 KiB`），绝不执行参与者任意脚本。

## 一条命令离线回放最小案例包

```sh
python3 research/swarm/swarm_cli.py replay-case-pack research/swarm/examples/case_pack_b1_b2
```

## 子命令一览

| 子命令 | 对应工作包 | 功能 |
| :--- | :--- | :--- |
| `freeze-candidate` | F1 | 仅对结构化字段求规范化 SHA-256（自然语言不入键） |
| `commit-review` / `reveal-review` | F2 | 信任型盲审承诺—揭示校验、回避检查与确定优先级合并 |
| `check-witness` | F3 | 纯数据可判定算术见证检查 + Selberg 反模型假设覆盖机检 |
| `replay-case-pack` | F4 | 完整回放 `v1 冻结 → 反例严判 → 缺口提取 → v2 修订重测 → 消融复现` |

完整融合评估见 [docs/MATHSWARM_INTEGRATION.md](../../docs/MATHSWARM_INTEGRATION.md)。

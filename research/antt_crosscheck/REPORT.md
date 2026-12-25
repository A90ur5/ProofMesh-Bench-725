# Issue #55 实验短报告：Rattle / AnTT 跨系统复核

> 结论：**完成了可选后端的实证整备，满足“讨论保留可选后端”的条件，但本分支不正式启用它。** 20 条公开本仓声明均在未修改的上游工具链上完成 Lean 4.35.0 重编译、翻译和 AnTT 双内核复核；四个受控对照也已运行。默认关闭，不写 KB、不覆盖原 Lean 回执、不据此宣称 V4 降难或语义等价。

## 1. 固定环境与能力边界

- Rattle：`anthropics/rattle@3237c1496bb7566637d2bacf51c67d8c984d4e56`（Initial release，Apache-2.0，research preview）。
- 上游目标槽：Lean `4.35.0`（commit `eb6cafb7290e8bd5f2937522d8d804f58f02bafc`），Mathlib `56a005855ea17e0b0958f73ec801ae140b0a1679`。
- AnTT 构建：Rust `nightly-2026-08-15`，即 `rustc 1.99.0-nightly (d453bdd8f 2026-08-14)`；宿主 stable 1.100.1 未改。
- 主机：4 核 Debian x86_64 VPS，7.4 GiB RAM + 8 GiB swap；所有安装、构建、缓存和输出均在隔离 `/tmp` 目录。
- 上游 `run.sh` 只暴露七个固定 target；但底层 `dump`、`tr`、`check.py` 原生接受指定模块/声明。本次未修改这些工具，20 条均用逐条独立 `dump → tr → check.py` 复核。
- 完整版本、依赖、许可证、缓存来源、命令与信任边界见 [上游证据报告](evidence/upstream/ISSUE55_UPSTREAM_K32F_REPORT.md) 和 [环境指标](evidence/upstream/logs/summary_metrics.json)。
- 生成语句文本涉及的许可证、版权行与 notices 原文保存在 [licenses/](licenses/)，含固定 Rattle 的第三方法律文件及实际 Lean/Mathlib 输入许可，不以摘要替代原文。

**版本兼容性**：

| 槽位 | 实测状态 |
| --- | --- |
| Lean 4.35.0 / Mathlib 56a00585 | 正式上游路径通过；20 条本仓源码原字节重编译、翻译和 AnTT 检查全部通过 |
| Lean 4.36.0 / Mathlib fc4f59e5 | 源端 20/20 通过；上游默认 `run.sh` 实测 exit 2。非官方绕过门禁仅验证核心子集与 `NewPos`，没有对 20 条绕过重跑，不支持正式接入 |
| Lean 4.34.1 | 未安装/未运行，运行时兼容性 `unknown`；默认入口源码只接受 4.35.0 |

20 条目标结果是把**原 `.lean` 文本**在 4.35.0/56a00585 下重新编译后翻译，不是直接读取 4.36.0 的 `.olean`；跨版本 `.olean` 已实测报 `incompatible header`。

## 2. 20 条公开声明结果

清单为 [public_20.json](public_20.json)：素数/原语桥接、卷积、筛法、条件定理、多前提桥接各 4 条。canonical manifest SHA-256 为 `0058e5af8c224e0eec20a373975cb32a782086f2bee0396acbd34af4f12aaba5`；文件字节 SHA-256 为 `fbd29d0d7c76e6f7332e34e9125faf3610a0689934b6ef7dca4015ed56e47442`。

| 指标 | 数量 / 20 |
| --- | ---: |
| 原槽 Lean 4.36.0 源端通过 | 20 |
| 上游槽 Lean 4.35.0 原字节重编译通过 | 20 |
| 可翻译 | 20 |
| AnTT 双内核通过 | 20 |
| 源端与目标端均通过 | 20 |
| 跨系统语义有证据的一致/差异判定 | 0 |
| 跨系统语义 `unknown` | 20 |
| 样本级额外发现 | 0 |
| 实验级额外发现（见 §4） | 5 |

每条均有独立日志、实测耗时/RSS、目标语句和公理；同时每组 4 条还跑过一次组级 `check.py`，5/5 组通过。最终适配器回执为 [receipts.jsonl](receipts.jsonl)，确定性汇总为 [summary.json](summary.json)，其文件 SHA-256 分别为 `6eec02fcac26f96a49b3db20e824d73f51a3db73fffc8f94e9343d02accb606c` 与 `8b19d640d0616d72915a863304baebf4fb75a1ad0ddfe4b9b74bb72968a57d15`。

AnTT 公理分布：13 条仅 `Prim.Axiom.lem`，7 条为 `lem + ml.Base.Choice.eps`，0 条依赖 `Prim.Axiom.ac`。这些名字不能和 Lean 的 `propext/Classical.choice/Quot.sound` 直接按字符串比较。

## 3. 四个对照

| 对照 | 源端证据 | 目标端实测 | 跨系统语义 |
| --- | --- | --- | --- |
| X01 等价改名 | `Iff.rfl` 形式化类型一致 | original、renamed、`type_equivalence` 均翻译并双内核通过 | `unknown` |
| X02 删除必要前提 | Lean 拒绝 variant，并给出 `0 ≤ N ≤ 3` 可能反例；Agent 结构复核为差异 | 未生成 `.olean`，翻译/AnTT 均为 `missing`，未误放 | `unknown` |
| 量词变化 | ∀ 改 ∃，Agent 结构复核为差异 | 两者均通过，且 AnTT 公理相同（仅 `lem`） | `unknown` |
| X04 同名定义替换 | `definitions_differ` 给出形式化反例 | 两个 headline 及 `definitions_differ` 均翻译并双内核通过 | `unknown` |

X02 整个模块失败，因此同文件中正确的 `with_premise` 也没有被单独“抢救”为通过。所有目标端语义字段保持 `unknown/none`；表中的源端一致/差异不自动升级成跨系统语义结论。

独立人类复核为 **0 条**。X02、X03 的 `manual_review` 是 Agent 结构复核，不是独立人工验收。详见 [control_results.json](control_results.json) 与 [对照原始回执](evidence/upstream/logs/bench725_controls_receipts.jsonl)。

## 4. 额外发现

适配器的 `additional_findings=0` 专指 20 条主样本的样本级语义差异/Lean 公理不匹配。实验层面另有 **5 项**发现：

1. 四个标称 4.36.0 的源文件在 4.35.0/56a00585 下原字节可编译；这是特定小样本的源码兼容性，不代表 `.olean` 可跨版本复用。
2. 20/20 AnTT 记录都有 `lem`，7/20 另有 `eps`；两端公理命名与编码不同，不能用字符串集合判等价。
3. X03 实证：量词不同、语义不同，但双内核通过且公理完全相同。
4. X04 实证：底层定义不同，但双内核通过；连“定义不等价”的证明本身也在 AnTT 通过。X04 还说明公理集合不同不能单独证明语义差异。
5. X02 实证：源端拒绝时目标端保持 `missing`，不会把未运行当成通过。

因此，第二套检查器提供了可复核的独立内核回执和受控差异证据，但**没有替代语义对照**。

## 5. 成本

以下均为实测；采样 RSS 是进程树峰值，源模块编译成本不按声明重复累计。

| 项目 | 耗时 | 峰值内存 / 磁盘 |
| --- | --- | --- |
| AnTT release 构建 | 19m14s | target 601.3 MiB |
| 上游正式 `small` | 40.170s | 1.517 GiB RSS；工作目录 148.67 MiB |
| 本仓 20 条的 4 个源模块 4.35 编译 | 合计 4.339s | 最大 1636.4 MiB RSS |
| 本仓 20 条逐条 dump + tr | 合计 25.262s | 最大 1372.15 MiB RSS |
| 本仓 20 条逐条 `check.py` | 合计 61.082s | 最大 395.03 MiB RSS |
| 4 个对照的 8 次可编译声明 `check.py` | 合计 19.974s | 最大 230.09 MiB RSS |
| Primitive 所需 Mathlib 补缓存（414 文件） | 35.536s | 905.03 MiB RSS |
| Lean 4.36 干净源端复放 | 13.112s | 最大 1,639,332 KiB RSS |

Lean 4.35 解压工具链约 2.925 GiB，隔离 Rust 前缀约 588.84 MiB；这些均未纳入仓库。仓库只保存文本证据、日志、语句和摘要，不含整库缓存或二进制。

## 6. 复验与默认关闭

- Lean 4.36 源端干净复放：20/20 通过，五组 stdout 与初次记录逐字节一致；[source_only_summary.json](source_only_summary.json) 的 SHA-256 为 `d6c6ea08260bab5ce029173c157139946ea2fa9e58443b992f9897f0c9f5f143`。
- 文本证据校验：上游 67 项、本仓 20 条/对照日志 224 项、目标语句 28 项，共 **319 项 SHA-256 全部通过**；许可原文及清单另有 **38 项 SHA-256 全部通过**。
- 专项单元测试和证据完整性测试：33 项通过。
- 全量 Python：`320` 项通过，`11` 项因未配置可选测试二进制而跳过；全量 Rust：`cargo fmt --check` 与 `cargo test --locked --workspace` 全部通过（含 `1e8` 边界回归）。
- 未跑资源超出本机安全余量的全量 `grh/client/held/mathlib/base/library`；未做恶意缓存/敌意 `.olean` 对抗；4.34.1 运行时未测。

复跑命令见 [README.md](README.md)。现有主流程不导入 `research.antt_crosscheck`；删除或不调用该目录即可关闭适配器。正式接入仍需另立评审，尤其是 4.36.0 入口适配、独立语义对照、人类复核与信任边界审查。

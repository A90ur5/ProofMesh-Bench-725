# #26 v2.1 · M0 五个 PR 的集成边界

集成 #19 的权限、输入校验和超时保护，以及 #20 → #21 → #22 → #23 的数学引擎链。合并时保留 harman-eval 的 deadline 和后续新增命令。bench.json、固定请求及反射样例保持原样。

## 使用限制

- math_v2_sieve_deficit 与 math_v4_harman_optimize 的 Buchstab 数值仍供回归。两种输出均标 v3_eligible=false，正值不能作为严格下界、破墙证据或 V3 认证。历史 JSON 只作旧版记录，勿重标。改正符号和积分域并独立复现前，不得晋级。
- 数值引擎按 --binary、PM_MATH_CORE_BIN、Cargo release 目录、PATH 查找。显式路径失效时停止。CI 显式传入两个真实二进制文件。
- MathSwarm 保留 candidate_digest 的父版本绑定。math_fingerprint 忽略父记录，仅提示结构字段相同，不能自动判定数学等价或否决候选。
- 新账本修正 F-EXP-166/167/171/179 为 BARRIER，178/181 为 LOSS。旧账本摘要不可替代新摘要。可选 Rust API pm_barrier_ledger::check_with_traps(query, jsonl, pinned_sha256) 只读叠加受审数据，摘要按 CRLF 转 LF 计算。每行包含 id、track、name、keywords、tags 字符串数组和 status（BARRIER、FALSE 或 LOSS）。上限 1 MiB、512 行、每行 16 KiB。组合回执另计摘要，拒绝覆盖内置 ID。告警需复核适用域。

## Lean 4.36 可信环境复核

默认 check_lean_kit.py 仅进行静态预检。独立审计命令须在可信、已构建的工具链目录执行，LEAN_PATH 指向锁定版本的编译产物。禁止在有发布权限的作业中加载未审的 .olean 或插件。

```sh
python kb/scripts/check_lean_kit.py --audit-olean VaughanConsumer Parity725.ConsumerSample.vaughan_identity_shape
```

使用 --lean 选择工具链，--forbid 可重复指定额外条件常量。对每个消费定理分别运行。工具检查根定理所属模块，遍历类型及证明体可达常量，输出非标准公理与条件名命中。找不到根、执行失败或无条件审计不通过返回非零。closure_sha256 只标识依赖名称集合，不能证明两槽定义等价。禁止用该结果代替源文件、编译产物版本绑定和数学陈述审查。

## 后续工作

M1–M3 的签名图谱、双向搜索、盲测与集群回流单独验收。本次变更不修改 PM 主仓固定接口，不自动升级知识条目。

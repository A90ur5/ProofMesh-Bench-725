# #39：k=10,d=9 粗糙数窗口条件归约

状态：候选归约与有限探针。未证明 Goldbach，也未导入或上传上游 Lean 文件。

## 固定来源与版本

上游源固定到 [AlphaLeakage.lean @ 74a700e](https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/GoldbachATG/AlphaLeakage.lean)，对应 [GitHub issue 2 评论](https://github.com/murongyunye/goldbach-atg/issues/2#issuecomment-7918036536)。上游 pin 为 Lean `v4.37.0`、Mathlib `435c53e99f12b8534ea80b5ca0248dc4d373ab29`，候选槽 `v4.37.0_mathlib-435c53e9`。ProofMesh 现有 `v4.36.0_mathlib-fc4f59e5` 与其不对齐；无双槽兼容回执前不得跨槽组合或计分。

锁定声明：`alpha_rank_split` 与 `leakage_factor_bound`（源文件分别约 L26–54、L56–63）。这里只引用固定 SHA 的上游声明，不把它们当本仓已导入验证的 Lean 常量。

## 条件数学问题

定义 `alphaRows(10,9,n)` 为按素数第一坐标 `p` 去重的 Finset：存在 `r,q`，满足 `r=1 ∨ r.Prime`、`q.Prime`、`n=p+r*q`、`r^10≤q^9`。`leakageRows` 是同一集合中要求 `r,q` 都为素数的部分。

锁定的 `alpha_rank_split` 给出

`alphaRows.card = rank(flattenInt n) + leakageRows.card`。

因此候选逐点条件

`∀ n≥4, Even n → alphaRows(10,9,n).card > leakageRows(10,9,n).card`

等价于 `rank(flattenInt n)>0`；结合上游 rank/Goldbach-count 恒等式可得 Goldbach 表示。**这个差正条件只是秩正的等价重述，不能算难度下降或独立数学增益。** 实际未解决任务是证明每个偶数上的点态秩正，或得到严格强于重述、能推出点态秩正的估计。

`leakage_factor_bound` 给每个泄漏行一个素数因子 `r | n-p` 且 `r^19≤(n-p)^9`。`r>1` 与 `10>9` 推出 `r<q`。泄漏余数是恰有两个素因子（计重数）的半素数；平方 `r²` 因 `r=q` 且幂界不成立被排除，更高素数幂也不能表示成两个素数之积。所有见证按 `p` 去重，不能按 `(r,q)` 多重计数。

假设仅为 `n≥4`、`Even n`、引用的条件定理及自然数算术；不假设素数分布、平均到逐点估计、强 Goldbach 或外部 `1+a` 定理。

## 条件依赖与缺口

| 结论 | 依据 | 状态 |
|---|---|---|
| alpha 行分成 Goldbach 行与 leakage 行，得到 `alpha_rank_split` | 上游 Finset 分拆、互斥性、rank/card 恒等式 | 引用上游 Lean 4.37；本轮未在目标 slot 编译/导入 |
| 每个 leakage 行满足 `r^19≤(n-p)^9` 且 `r<q` | `leakage_factor_bound` 与 `k=10,d=9` | 条件推论；未得点态计数上界 |
| Goldbach 对所有偶数成立 | 每个偶数 `n≥4` 的 `rank(flattenInt n)>0` | 未解决；差正条件等价于此，不能冒充新进展 |
| 上游到 ProofMesh M3 跨槽组合 | v4.37 slot 与现有 v4.36 slot 对齐证明 | 不可计分；V5 应阻断 |

## 可复制命令与运行结果

同一命令在 dev 上缺少 M3 amplifier 时仍输出有限回执，并让两项 M3 测试明确 skip；在 ProofMesh #34 M3 联调环境中继续执行 API 检索/V4/V5：

```sh
PYTHONPATH=. python3 -m research.atg_k10_d9.check --out issue39_receipt.json
PYTHONPATH=. python3 -m unittest tests.test_atg_k10_d9 -v
```

#34 M3 联调另跑正式目标叶子交接负例：

```sh
PYTHONPATH=. python3 -m unittest tests.test_m3_review_fixes.TestM3ClosedDerivationPipeline.test_a1b_goal_given_as_fact_is_rejected -v
```

有限枚举对 `4≤n≤500` 的 249 个偶数检查得到 9,567 个 `(p,r,q)` 见证、9,567 个去重 alpha 行、4,428 个去重 leakage 行；本区间重复见证折叠数为 0，每条泄漏行满足幂界和 `r<q`。例：`(n,p,r,q)=(8,2,2,3),(12,2,2,5),(16,2,2,7),(18,3,3,5),(20,5,3,5)`。这是有限计算，不外推。

ProofMesh #34 M3 联调中的合成 API 检索把 `alpha_rank_split` 给出的等式作为已知事实，用标记为 `rank_flattenInt_eq` 的合成节点表示秩正推出 Goldbach。另列未证条件 `alphaRows(10,9,n).card > leakageRows(10,9,n).card` 和目标 `GoldbachATG.IsGoldbachSum n`，产出 2 个候选桥接，V4 2/2 拒绝，原因包含 `missing_drop_evidence`、`equivalence_only_reduction`、`strengthened_goal_subgoal`。这是对 M3 门的候选流程试测，不是这些节点之间的数学证明或 Goldbach 搜索命中。V5 对 `alphaRows/leakageRows/flattenInt` 跨 v4.37/v4.36 接口返回 `cross_slot_unaligned` 并阻断。

目标改写负例把完整逐点差正条件直接作为 available leaf。发现器只报零步骤可达；它没有桥接或难度下降，故不计命中。裸 `verify_derivation` 也会接受零步叶子，M3 正式独立门必须拒绝；现有 A1b 回归在 #34 联调环境已实跑通过。测试不能把这个叶子路径当成 Goldbach 证明。

## 形式验证与回执边界

dev checkout 缺 M3 amplifier 时，驱动仍写有限 JSON 回执并标出 M3 API `not_available`；三项测试中两项 M3 用例按原因 skip。ProofMesh #34 联调环境实跑 M3 API 的 V4、V5、目标叶负例及三项测试，并生成 `issue39_receipt.json`。该回执是合成流程/有限检查回执，不是 proof receipt。因 v4.37 pinned corpus/atlas 尚不存在，本轮没有跑真实来源核验、独立推导派发或生成成功 proof receipt；没有伪造 provenance。

形式证明状态：上游两项声明的 pin 已定位，但本轮未在指定 Lean 4.37/Mathlib slot 编译消费。条件归约、有限计算、形式证明三类结果分开报告；剩余核心缺口仍是对所有偶数的点态秩正估计。

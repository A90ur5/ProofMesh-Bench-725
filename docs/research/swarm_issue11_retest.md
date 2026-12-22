# F3/F4 · 旧见证出域后，修订区间内还有 8 个反例

[认领范围](https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/11#issuecomment-7960405923) · [首次公开复核](https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/11#issuecomment-7958116751) · [新增单测](../../tests/test_swarm_revised_domain.py)

在 [case_pack_b1_b2][pack] 中，修订版把偶数下限从 10 提到 40，要求每个偶数至少有 4 对素数之和表示，按 $p \le q$ 计。原回放对 $n=12$ 给出 `inapplicable`，正确说明该点已出域。但新下端点 40 只有 $(3,37)$、$(11,29)$、$(17,23)$ 三对，修订版的有限计数要求在该点已失败。

## 同一个谓词，三个版本

| 版本 | 闭区间 | 偶数个数 | 不足 4 对 | 12 的对数 | 40 的对数 |
| --- | --- | ---: | ---: | ---: | ---: |
| v1 | [10, 10000] | 4996 | 21 | 1 | 3 |
| v2 修订 | [40, 10000] | 4981 | 8 | 出域 | 3 |
| v2 消融 | [10, 10000] | 4996 | 21 | 1 | 3 |

修订排除了 15 个偶数。其中 34、36 原本均有 4 对，其余 13 个均不足 4 对。去掉阈值后，这 13 个失败点重新落入区间。三个版本共同保留的 8 个失败点如下。

| 对数 | 全部共同失败点 |
| ---: | --- |
| 2 | 68 |
| 3 | 40、44、52、56、62、98、128 |

固定上限 10000，仅允许调整偶数下端点，则能让区间内所有偶数达标的最小下端点为 130。理由是 128 仍失败，其后已穷举至 10000。这个下限是看完公开样例后得到的，只适用于本次有限区间。

## 如何复核

在仓库根目录使用 Python 3.10+ 标准库运行。

~~~sh
python -B -m unittest discover -s tests -p test_swarm_revised_domain.py -v
~~~

基线为 [dev@aeafb5d89e53904504749ce30d7dffba9a4223a0][base]。预期 4 项通过，CPython 3.12.16 实测 4 项全部通过。无需 PM、网络或额外数据。

1. 单测用埃氏筛枚举不超过 10000 的素数，再把每个无序素数对的和计入对应位置。相同素数允许出现两次，同一对只计一次。这样能一次统计全区间，与[原检查器][count]逐点试除的方法独立。
2. 依照[原回放][replay]在内存中给两个派生版本补入 v1 的摘要。每次调用 [check_witness][check] 都核对返回的候选摘要与原回放中该版本在 12 上的摘要一致，避免把消融结果记到修订版。
3. 原检查器复核三个版本在 [10, 38] 的全部偶数及 8 个共同失败点，另检查修订版的奇偶性、端点和取等情况。全域统计由独立枚举完成，未逐点调用原检查器遍历整个区间。

| 修订版输入 | 预期与实测 | 检查的差异 |
| --- | --- | --- |
| 38、41、10002 | `inapplicable`，不返回观测数 | 下端点外、奇数、上端点外 |
| 40 | 3 对，`strict_counterexample` | 下端点在范围内 |
| 42 | 4 对，`no_counterexample_found` | 恰好取等，无对角项 |
| 46 | 4 对，`no_counterexample_found` | 3+43、5+41、17+29、23+23，漏掉最后一对会误判 |
| 10000 | 127 对，`no_counterexample_found` | 上端点在范围内 |

**证据边界**　这是公开回归。检查对象是样例的有限素数对数，未检验 `type1_distribution_half`，也未裁决 Selberg 模型、条件推导或渐近命题。若要推广到更大区间，仍需新范围的独立证据。未更改原回放、案例数据或判词。

[base]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/tree/aeafb5d89e53904504749ce30d7dffba9a4223a0
[pack]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/tree/aeafb5d89e53904504749ce30d7dffba9a4223a0/research/swarm/examples/case_pack_b1_b2
[count]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/blob/aeafb5d89e53904504749ce30d7dffba9a4223a0/research/swarm/swarm_cli.py#L192-L214
[check]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/blob/aeafb5d89e53904504749ce30d7dffba9a4223a0/research/swarm/swarm_cli.py#L270-L415
[replay]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/blob/aeafb5d89e53904504749ce30d7dffba9a4223a0/research/swarm/swarm_cli.py#L421-L455

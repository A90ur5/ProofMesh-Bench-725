# A4 · 相同的反射窗口指标，不同的半素数泄漏数

[Issue #31][issue] · [认领范围][claim]。固定窗口宽 4，取 $n=136,138$。沙盒中 `lambda_true` 的归一化稳定秩都为 $1/4$，缩放相对差都为 0。按 [Lean 源码][alpha] 的首素数定义，泄漏行数分别为 **15 和 13**。仅给出这组指标，无法恢复全局泄漏数。

## 两个对象怎样计数

| 比较项 | [张量沙盒][slice] | [固定 Lean 声明][alpha] |
| --- | --- | --- |
| 行 | 从 $\max(2,\lfloor n/4\rfloor)$ 起的连续 4 个整数，按可执行表达式取值 | 所有 $p\le n$ 中符合条件的素数 |
| 列与补数 | 列 $j=1,\ldots,4$，补数 $n-a_i-sj$，本例 $s=1,2$ | 补数 $n-p$，对因子见证作存在判断 |
| 权重 | [两项权重的乘积][weight] $\Lambda(a_i)\Lambda(n-a_i-sj)$，素数幂取底数的自然对数 | 每个合格首素数计 1，交换因子不会重复计同一行 |
| 统计量 | [窗口稳定秩与量化模秩][metrics]分别除以较短边长 | [有理数域上的精确展平秩][rank]等于有序素数对数，泄漏行另计，无窗口归一化 |

[源码][alpha]中固定 $(k,d)=(1,2)$。若 $n-p$ 为素数，将 $p$ 计入素数对集合；若 $n-p=rq$ 且 $r,q$ 都是素数、$r\le q^2$，将 $p$ 计入泄漏集合。两者不交，并集大小为 $A$。求泄漏时只需检查最小素因子的商是否为素数，因为此时较小因子自然满足 $r\le q\le q^2$。该简化不推广到任意 $k,d$。单测另外枚举两个因子次序，直接用原不等式验证集合。

## 为什么汇总指标相同

两次的首坐标均为 $34,35,36,37$。前三个数各有至少两种素因子，权重为零。第 4 行的补数依次为

| $n$ | $s$ | 四个补数 | 唯一非零位置，从 1 计 |
| ---: | ---: | --- | --- |
| 136 | 1 | 98、97、96、95 | (4, 2) |
| 136 | 2 | 97、95、93、91 | (4, 1) |
| 138 | 1 | 100、99、98、97 | (4, 4) |
| 138 | 2 | 99、97、95、93 | (4, 2) |

每个矩阵都只有一个非零值 $c=\ln(37)\ln(97)$。Frobenius 范数与最大奇异值均等于 $c$，稳定秩 $\lVert M\rVert_F^2/\sigma_1^2=1$。一般矩阵上沙盒用 24 轮幂迭代估计最大奇异值；此例从全正初向量出发，一次乘法即落在唯一非零方向，等值也能直接证明。

量化时 $\operatorname{round}(1000c)=16519$，模 $1000003$ 仍非零，故模秩也为 1。两个秩归一化后均为 $1/4$。[相对差][gap]用绝对差除以两个绝对值与 $10^{-9}$ 的最大值，本例为 0。固定同一尺度比较两个 $n$ 时，非零位置不同，等值仅限上述汇总指标。跨尺度时，$(136,1)$ 与 $(138,2)$ 两个切片甚至逐项相同。这里没有比较整份报告或声称对抗权重有区分能力。

**反向检查**　另取 $n=130,s=1$，左上角为 $\Lambda(32)\Lambda(97)=\ln(2)\ln(97)>0$。合数 32 不可能是上述任一 Lean 行的首素数。即使某个沙盒条目为正，也不能直接把该行登记为素数对。

## 离线复现

从仓库根目录运行，Python 3.10+ 标准库。直接导入仓内沙盒，无需下载上游源码。单测还把同一组参数送入 `run_tensor_sandbox`，核对未缩放字段及缩放相对差。采用 `n_values=[136,138]`、`window=4`、`primes=[2]`、`exponents=[1]`、`rough_z1=5`、`rough_z2=7`、`shift_h=1`，其余为 lite 默认值。两种粗糙度用于沙盒构造对照权重，本文只取真实权重。

~~~sh
python -B -m research.atg_issue31_a4
python -B -m unittest discover -s tests -p test_atg_issue31_a4.py -v
~~~

预期与 CPython 3.12.16 实测一致，4 项测试通过。每个尺度的支持位置见上表。

| $n$ | $A$ | 有序素数对 | 泄漏行 | 每个尺度总质量 | 归一化稳定秩、模秩 | 缩放相对差 |
| ---: | ---: | ---: | ---: | ---: | --- | ---: |
| 136 | 25 | 10 | 15 | 16.518906 | 0.25、0.25 | 0.0 |
| 138 | 29 | 16 | 13 | 16.518906 | 0.25、0.25 | 0.0 |

**边界**　沙盒固定于 [dev@aeafb5d][slice]，Lean 来源固定于 [goldbach-atg@74a700e][alpha]。Python 只枚举首坐标，并未计算上游有理数矩阵的秩。Lean 编译、公理与依赖回执待 A2。本例只作公开回归，不计盲测。若希望把窗口量转成全局结论，仍需覆盖窗口外的行，处理移位、权重和计数口径，并证明相应估计。[三张方法卡](atg_issue31_a1.md)列出使用割秩界另需满足的结构与误差条件。

[issue]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/31
[claim]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/31#issuecomment-7959758049
[slice]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/blob/aeafb5d89e53904504749ce30d7dffba9a4223a0/research/front2/tensor_sandbox.py#L269-L292
[weight]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/blob/aeafb5d89e53904504749ce30d7dffba9a4223a0/research/front2/tensor_sandbox.py#L135-L149
[metrics]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/blob/aeafb5d89e53904504749ce30d7dffba9a4223a0/research/front2/tensor_sandbox.py#L181-L266
[gap]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/blob/aeafb5d89e53904504749ce30d7dffba9a4223a0/research/front2/tensor_sandbox.py#L316-L374
[alpha]: https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/GoldbachATG/AlphaLeakage.lean#L9-L52
[rank]: https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/GoldbachATG/DivisibleRank.lean#L152-L166

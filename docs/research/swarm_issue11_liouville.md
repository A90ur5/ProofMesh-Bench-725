# F3 · Liouville 部分和的两条临界值复核

[认领范围][claim]为公开的有限见证复核。基线 [dev@dfa9ed8 的 check_witness][f3] 先算浮点上界，再与整数部分和的绝对值比较。在这版检查器上，**n = 9 漏掉一次严格违反，n = 95 误报一次严格违反**。两点的精确十进制系数和实际存储系数都给出这一结果。

## 两个单点命题

记 $\lambda(m)=(-1)^{\Omega(m)}$，其中素因子按重数计，$\lambda(1)=1$。令 $L(n)=\sum_{m\le n}\lambda(m)$。两个候选分别在 $[n,n]$ 断言 $|L(n)|\le c\sqrt n$，显式下限等于 n，无额外假设。各点均有 $L(n)=-1$。

| n | 系数原文 | 实测浮点上界 | 基线判词 | 精确复核 |
| --- | --- | --- | --- | --- |
| 9 | `0.3333333333333333` | `1.0` | `no_counterexample_found` | 上界严格小于 1，单点违反 |
| 95 | `0.10259783520851541` | `0.9999999999999999` | `strict_counterexample` | 上界严格大于 1，撤销该点的反例依据 |

### 不用浮点根号复核

1. 对每个正整数 m，$\sum_{d\mid m}\lambda(d)$ 在 m 为平方时等于 1，否则等于 0。逐个素因子展开即可，每项是从 1 开始、长度为指数加一的交错和。再对 $m\le n$ 求和，按 $j=m/d$ 分组，得到 $\sum_{j=1}^n L(\lfloor n/j\rfloor)=\lfloor\sqrt n\rfloor$。移去 $j=1$，其余下标均小于 n。用 `isqrt` 自底向上独立递推，1 到 95 逐点与仓内直接试除结果相同。
2. 对非负有理数 $c=a/b$（既约，$b>0$），只计算整数 $\Delta=(bL(n))^2-na^2$。严格违反当且仅当 $\Delta>0$，等号满足原命题。分别从十进制文本和实际浮点值的精确分数取 a、b。两列分母不同，只比较符号。

| n | 存储值的精确分数 | 十进制 $\Delta$ | 存储值 $\Delta$ |
| --- | --- | ---: | ---: |
| 9 | $6004799503160661/2^{54}$ | 19999999999999999 | 36028797018963967 |
| 95 | $7392953158625433/2^{56}$ | −88565707397094695 | −208855473142341359 |

例如 n = 9 的十进制上界恰为 `0.9999999999999999`，浮点乘积却取到 1。n = 95 的存储值余量表明即使固定已读入的系数，直接与舍入后的浮点乘积比较仍会误判。

## 六条对照

- n = 64 时 $L(64)=-2$。依次取 `0.125`、`0.25`、`0.5`，上界为 1、2、4。三条均与基线一致，覆盖严格违反、取等和严格满足。
- 保持 n = 64 和 `0.125`，分别改为 `effective_unspecified` 与 `ineffective`。两条基线均为 `warning`。有限点违反无法否定“充分大时成立”。
- n = 9 改用 `0.33333333333333334`。十进制上界超过 1，存储值却与第一例相同。原 `candidate_digest` 也相同，故另存原文，并返回 `check_coefficient`。两种解释分歧时先明确系数语义。

## 一条命令复跑

从仓库根目录使用 Python 3.10+ 标准库。第一条打印八条案例的 JSON 报告，第二条运行定向测试。

~~~sh
python -B -X utf8 -m research.swarm.liouville_points
python -B -X utf8 -m unittest discover -s tests -p "test_swarm_liouville_points.py" -v
~~~

[回放脚本](../../research/swarm/liouville_points.py) 只读固定公开样例，保留 `original` 完整判词及候选摘要，复算结果另列于 `point` 与 `comparison`。基线为 `dfa9ed819b91b8567f8be91d4dff19b374e3507e`，本次在 Windows、CPython 3.12.16 上得到下列结果。

- 依次为 `missed_violation`、`false_alarm`、三条 `agrees`、两条 `finite_only` 和一条 `check_coefficient`。
- 原 `swarm_cli.py` 字节 SHA-256 为 `e81100497f5856fe4b9ce77e65364ffe975d3301b015abf64e8244e0a351c679`。
- `rows_sha256` 为 `e3bfed2a7761c4b7c808c682590ac5d721c1fa6b6d0fb71e8be209904e6c4f94`，覆盖八条记录的 `canonical_bytes`，包含系数文本和原检查器输出。环境版本单列。平台或检查器变化可能改变浮点记录及摘要，复核时优先看精确整数。

[单测](../../tests/test_swarm_liouville_points.py) 固定精确结果，用历史标签单独测试差异分类，允许原检查器将来纠正判词。本次未改原检查器或自动裁决流程。结论仅限这里的有限谓词，不外推至渐近命题，不计入盲测。

[claim]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/11#issuecomment-7998798086
[f3]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/blob/dfa9ed819b91b8567f8be91d4dff19b374e3507e/research/swarm/swarm_cli.py#L360-L364

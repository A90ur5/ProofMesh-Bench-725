# B5 · 素数个数、倒数和与逐点量词

[Issue #32][issue] 的 [B4 截断下界](atg_issue32_b4.md) 用到下面的和。令 $n\ge2$，$n\equiv0,2\pmod{6}$，$Y=n^{1/16}$，各求和字母 $q$ 均为素数，记

$$
H(n)=\sum_{\substack{5\le q\le Y\\(n/q)=1}}\frac1q,
$$

其中 $(n/q)$ 为 Legendre 符号。目标是给定任意 $C>0$，存在一个 $N(C)$，使两个同余类中**所有** $n\ge N(C)$ 都有 $H(n)\ge C$。本稿排除一种错误引用，给出平均结果，并列出逐点仍缺的估计。

| 量词 | 本次能得到的结论 | 适用边界 |
| --- | --- | --- |
| 固定模数 | 固定非主二次特征，截断 $y\to\infty$ 时，取值为 1 的素数倒数和为 $\tfrac12\log\log y+O_\chi(1)$ | 常数允许依赖特征，无法直接代入变动的 $n$ |
| 按同余类平均 | 对 $a=0,2$ 分别成立，$[X,2X)$ 内至多 $O(X/(\log\log X)^2)$ 个 $n\equiv a\pmod{6}$ 满足 $H(n)<\tfrac14\log\log X$ | 仍允许无穷多个稀疏例外 |
| 附加假设 | 对非平方 $n$，第 1 节的 $L(1,\chi_n)$ 条件足以推出逐点发散 | 未提供该一致下界 |
| 逐点无条件 | 平方 $n$ 可以直接处理。一般 $n$ 有第 3 节的一致恒等式 | 该式只改写目标，一般情形未闭合 |

## 1. Pollack 的两处结论分别能用到哪里

取 $m=4n$，$\chi_n(k)=\left(\frac{4n}{k}\right)$ 为 Kronecker 符号给出的模 $m$ 特征。对奇素数 $q$，$\chi_n(q)=(n/q)$，包括 $q\mid n$ 时的零值。$n$ 非平方时它是非主二次特征。保留模 $4n$ 可自动排除所有整除 $n$ 的素数，直接换成本原特征可能重新计入其中一部分。

**错误迁移。** [Pollack，arXiv:1508.05035v2，第 3 页定理 1.3][thm] 对固定 $\varepsilon,A>0$ 和充分大的 $m$，对任意模 $m$ 的非主二次特征 $\chi$，给出 $q\le m^{1/4+\varepsilon}$、$\chi(q)=1$ 的素数个数至少为 $(\log m)^A$。这与[题面所引作者版][author]的编号一致。

- **范围。** $m=4n$ 时，该上端超过 $Y$，计数本身没有规定多少个素数落入较短区间。
- **权重。** 即使把相同计数下界移到 $Y$，直接换权也只保证至少 $(\log m)^A/Y$，这个保证趋于零。事实上，取 $K=\lceil\exp(\sqrt{\log m})\rceil$，则对每个固定 $A>0$ 最终都有 $K\ge(\log m)^A$，且 $K=o(Y/\log Y)$。按素数定理，可在 $(Y/2,Y]$ 中取 $K$ 个素数，它们的倒数和至多为 $2K/Y\to0$。这是对“只凭个数就能推出发散”的反例模型，没有断言某个二次特征恰好这样分布。

**可以使用的加权结果。** [同一 v2 第 10 页、定理证明后的 Remark][remark] 给出到 $m$ 的倒数和下界。对非平方 $n$，去掉 $2,3$ 只损失有界量。由 [Mertens 定理][mertens]，缩短区间的损失也至多为

$$
\sum_{Y<q\le m}1/q=\log(\log m/\log Y)+O(1)=O(1).
$$

所以对充分大的非平方 $n$，有绝对常数 $C_0$ 使

$$
H(n)\ge\frac12\log\!\left(\frac{\varphi(m)}m L(1,\chi_n)\log m\right)-C_0.
$$

**足够条件**为括号内的量随 $n$ 一致趋向无穷。仅有每个特征各自的正性，或对每个固定 $\delta>0$ 的 $L(1,\chi_n)\gg_\delta m^{-\delta}$，都不能从这个下界读出所需增长。这里没有把充分条件写成必要条件。

## 2. 按两个同余类分别做无条件平均

固定 $a\in\{0,2\}$。在 $[X,2X)$ 中所有 $n\equiv a\pmod{6}$ 上等权平均，样本数 $M=X/6+O(1)$。先把截断固定在 $Y_0=X^{1/16}\le Y$。设

$$
I_q(n)=\mathbf{1}_{(n/q)=1},\quad c_q=\frac{q-1}{2q},\quad A_q=I_q-c_q,
\qquad U(n)=\sum_{5\le q\le Y_0}\frac{A_q(n)}q.
$$

步长 6 与 $q\ge5$ 互素，一个周期内恰有 $(q-1)/2$ 个非零平方剩余，故 $A_q$ 均值为零。不同素数 $q,r$ 的乘积 $A_q A_r$ 在长度 $qr$ 的完整周期内也由中国剩余定理得到均值零。尾段不足一周期，故 $|\mathbb E A_q A_r|\le qr/M$。对角项直接用 $|A_q|\le1$，得到

$$
\mathbb E U^2\le\sum_{q\ge5}q^{-2}+\frac{\pi(Y_0)^2}{M}=O(1).
$$

由 Mertens 定理，$\sum_{5\le q\le Y_0}c_q/q=\tfrac12\log\log X+O(1)$。若 $H(n)<\tfrac14\log\log X$，则当 $X$ 足够大时 $|U|\ge\tfrac18\log\log X$。对 $U^2$ 使用 Markov 不等式即得表中例外数。这里没有对任意子列作平均。

**复核周期。** 下列标准库片段只检查 $5,7$ 的完整周期，不把小样本当成渐近结论。CPython 3.12.16 实测两行分别为 `0 14 15 6 0` 和 `2 14 15 6 0`。各列依次为同余类、两个边际计数、交集计数与中心化乘积之和。

~~~python
from fractions import Fraction as F
for a in (0, 2):
    rows = []
    for j in range(35):
        n = 6 * j + a
        i, k = (int(n % q in {x * x % q for x in range(1, q)}) for q in (5, 7))
        rows.append((i, k, (i - F(2, 5)) * (k - F(3, 7))))
    print(a, sum(i for i, k, _ in rows), sum(k for i, k, _ in rows),
          sum(i * k for i, k, _ in rows), sum(v for _, _, v in rows))
~~~

## 3. 将逐点问题改写到绝对收敛区间

下面是独立推导。取 $s=1+1/\log n$。对 $q\ge5$，$2I_q(n)=\mathbf{1}_{q\nmid m}+\chi_n(q)$。第一部分满足

$$
\sum_{5\le q\le Y,\ q\nmid m}\frac1q
=\log\log n+\log\frac{\varphi(m)}m+O(1).
$$

这是因为 $\log(1-1/q)=-1/q+O(1/q^2)$，而大于 $Y$ 的不同素因子只有 $O(1)$ 个。第二部分满足

$$
\sum_{5\le q\le Y}\frac{\chi_n(q)}q
=\sum_q\frac{\chi_n(q)}{q^s}+O(1)=\log L(s,\chi_n)+O(1).
$$

三个误差对 $n$ 一致有界。

1. 截断内换权损失至多 $\sum_{q\le Y}\log q/(q\log n)=O(1)$，用 Mertens 估计及分部求和即可。补入 $2,3$ 的成本有界。
2. 截断外按 $(Y^{2^j},Y^{2^{j+1}}]$ 分块，$j\ge0$。每块的素数倒数和为 $O(1)$，再乘至多 $\exp(-2^j/16)$，总和收敛。
3. 对 $s>1$ 取绝对收敛的 Euler 乘积的对数，二次以上幂的总贡献为 $O(\sum_q q^{-2})$。

合并得到

$$
2H(n)=\log\!\left(\frac{\varphi(4n)}{4n}\log n\cdot L(1+1/\log n,\chi_n)\right)+O(1).
$$

因此括号内**移动点**的量一致趋向无穷与 B5 等价。第 1 节用的是 $s=1$ 处的单侧估计，不能未经论证互换。对固定非主二次特征，同样的换权用 $s=1+1/\log y$，再用固定特征的 $L(1,\chi)>0$ 和连续性，可得表中第一行。

若 $n$ 为平方，所有不整除 $4n$ 的奇素数都有 $\chi_n(q)=1$，直接使用第一部分即可。将整除 $4n$ 的素数在 $\log n$ 处分界，小素数的倒数和至多 $\log\log\log n+O(1)$，大素数的个数至多 $\log(4n)/\log\log n$。故此时 $H(n)\ge\log\log n-\log\log\log n-O(1)$。

**证据边界。** 本稿核对指定文献的适用范围并给出上述推导，未做穷尽性文献检索。一般非平方 $n$ 的逐点一致发散仍待证明。未使用 L20/L21，两者均缺失可复验回执。

核对版本为 Paul Pollack 的 *Bounds for the first several prime character nonresidues*，所读 [arXiv v2 PDF][thm] 的 SHA-256 为 `d17fe8568492804f2192e818f7c1cde6e8a41b03cd78b6bd1eedd5235dac4d2f`。

[issue]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/32
[author]: https://www.pollack-math.net/hudson.pdf#page=3
[thm]: https://arxiv.org/pdf/1508.05035v2#page=3
[remark]: https://arxiv.org/pdf/1508.05035v2#page=10
[mertens]: https://arxiv.org/abs/math/0504289v3

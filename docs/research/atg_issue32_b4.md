# B4 · 平方移位联合筛的截断下界

[Issue #32][issue] 询问在整数变量上同时筛去 $x$ 与 $n-x^2$ 的小素因子能获得多少增益。本文给出一个只用截断和内部各项的下界，随后分列三类损失。**逐点得到小量还缺 [B5 的一致发散](atg_issue32_b5.md)**。以下是独立推导和公开回归，供人工复核。

## 结论和量词

令 $n\ge 2$ 为偶数，$n\equiv0,2\pmod{6}$，$z=n^{1/8}$，$N=\lfloor\sqrt n\rfloor$。用自然对数，$p,q$ 表示素数。记

$$
F(x)=x(n-x^2),\qquad \nu_q=\#\{x\bmod q:q\mid F(x)\},\qquad
Q=\{5\le q\le\sqrt z:(\tfrac nq)=1\}.
$$

下文涉及 $h,g$ 的求和只取平方自由正整数，含空积 $h(1)=g(1)=1$。设 $g(q)=\nu_q/q$，$h(q)=\nu_q/(q-\nu_q)$，按互素乘法延拓。则

$$
G=G_n(z)=\sum_{d\le z}h(d)
\ \ge\ \log z\left(1+\sum_{q\in Q}\frac{1}{q-3}\right).
$$

因此，只要 $\sum_{q\in Q}1/q$ 随 $n$ 一致趋向无穷，就能在上述两个同余类上推出

$$
T(n)=\sum_{p^2\le n}\log p\,\Lambda(n-p^2)=o(\sqrt n\log n).
$$

这里 $\Lambda(q^a)=\log q$（$a\ge1$），其余非负整数的权重为零，含 $0,1$。这个条件推论没有使用缺陷量的两侧界或任何素数对质量下界。

## 1. 先数禁用类

零总是根。若 $q\mid n$，方程 $x^2\equiv n\pmod q$ 只给出同一个零。其余情形直接数非零根。

| 素数 | 条件 | $\nu_q$ |
| --- | --- | ---: |
| 2 | $n$ 偶或奇 | 分别为 1、2 |
| 3 | $n$ 模 3 为 0、1、2 | 分别为 1、3、1 |
| 至少 5 | $q\mid n$ 或 $n$ 为非平方剩余 | 1 |
| 至少 5 | $n$ 为非零平方剩余 | 3 |

若某个 $q\le z$ 有 $\nu_q=q$，则没有任何整数能通过筛，停止计算 $G$，避免分母为零。例如 $n\equiv4\pmod{6}$ 且 $z\ge3$ 时，由 3 完全阻塞。此时仍要计入小素数和小底数幂的例外贡献，不能判 $T=0$。若阻塞素数在截断外，则不参与本次筛选。

## 2. 保留一个增量

置 $b(q)=1/(q-1)$ 并作相同的乘法延拓，故 $b(d)=1/\varphi(d)$。对上面的两个同余类，所有 $h(q)\ge b(q)$，且 $\nu_q=3$ 时

$$
\Delta_q=h(q)-b(q)=\frac{2q}{(q-3)(q-1)}.
$$

记 $B(X)=\sum_{m\le X}b(m)$，$B_q(X)$ 另限 $q\nmid m$。两者只计平方自由正整数，$0\le X<1$ 时均为零。对每个平方自由 $d\le z$ 单独展开 $\prod_{q\mid d}(b(q)+\Delta_q)$，只留下全取 $b$ 的项，以及恰有一个增量且其素数属于 $Q$ 的项。所有舍去的项非负，得到**精确可算的下界**

$$
G\ge L:=B(z)+\sum_{q\in Q}\Delta_q B_q(z/q).
$$

这里 $d=qm$，故必须同时保留 $qm\le z$ 和 $q\nmid m$。例如 $5,7\in Q$ 时，$d=35$ 贡献 $9/8$，其中留下 $1/24+5/24+7/48=19/48$，舍去的是 $\Delta_5\Delta_7=35/48$。两个一次项是不同的乘积项。

对 $X\ge1$，将所有正整数 $k\le X$ 按不同素因子之积 $m=\operatorname{rad}(k)$ 分组。每组的倒数之和至多为 $\prod_{p\mid m}\sum_{a\ge1}p^{-a}=b(m)$，故

$$
B(X)\ge\sum_{k\le X}\frac1k\ge\log X,\qquad
B(X)=B_q(X)+\frac{B_q(X/q)}{q-1}\le\frac{q}{q-1} B_q(X).
$$

于是 $\Delta_q B_q(z/q)\ge 2\log(z/q)/(q-3)\ge\log z/(q-3)$，最后一步用 $q\le\sqrt z$。代回即得结论。

**方向检查。** 完整有限乘积 $\prod_{q\le z}(1+h(q))$ 还包含 $d>z$ 的项，因而大于等于 $G$。例如 $n=6^8$ 时，它多计了 $10,15,30$，给出 $15/2$，实际 $G=9/2$。脚本只把该乘积用作反向对照。

## 3. 筛权及余项

令 $S$ 为 $1\le x\le N$ 中满足所有 $q\le z$ 均不整除 $F(x)$ 的整数个数。这里筛的是整数。对平方自由的 $l$，中国剩余定理给出 $\nu_l=\prod_{q\mid l}\nu_q$ 个根，故 $l\mid F(x)$ 的计数为 $Ng(l)+r_l$，其中 $|r_l|\le\nu_l$。

以下给出所用 Selberg 上界筛的有限计算。对平方自由 $d\le z$ 取

$$
G_d(Y)=\sum_{\substack{m\le Y\\(m,d)=1}}h(m),\qquad
\lambda_d=\frac{\mu(d)h(d)G_d(z/d)}{g(d)G}.
$$

有 $\lambda_1=1$ 且 $|\lambda_d|\le1$。事实上对 $G_d(z/d)$ 内各 $m$ 配上每个 $t\mid d$，得到 $tm\le z$，由 $t=(tm,d)$ 知互不重复。利用 $\sum_{t\mid d}h(t)=h(d)/g(d)$ 即得。于是

$$
S\le\sum_{x\le N}\left(\sum_{\substack{d\le z\\d\mid F(x)}}\lambda_d\right)^2.
$$

主项除以 $N$ 后为 $\sum_{d,e\le z}\lambda_d\lambda_e g([d,e])$，其中 $[d,e]$ 是最小公倍数。由 $1/g((d,e))=\sum_{r\mid(d,e)}1/h(r)$，它等于

$$
\sum_{r\le z}\frac1{h(r)}\left(\sum_{\substack{d\le z\\r\mid d}}\lambda_d g(d)\right)^2
=\sum_{r\le z}\frac{h(r)}{G^2}=\frac1G.
$$

中间等式可直接展开 $G_d$。固定 $k=dm$ 后，$\sum_{r\mid d\mid k}\mu(d)$ 仅在 $k=r$ 时非零，值为 $\mu(r)$，从而内和为 $\mu(r)h(r)/G$。

余项绝对值至多 $\sum_{d,e\le z}\nu_{[d,e]}\le (\sum_{d\le z}\tau_3(d))^2$。这里 $\tau_3(d)$ 计有序正整数三因子分解，平方自由时每个素因子有三种分配。放宽到所有 $d\le z$ 并先求第三因子个数，得 $\sum_{abc\le z}1\le z(1+\log z)^2$。因此

$$
S\le N/G+z^2(1+\log z)^4.
$$

## 4. 从整数筛回到加权和

先剔除 $p\le z$，再处理 $p>z$ 且补数为小底数素数幂的项。其余有贡献的 $p$ 必计入 $S$，每项至多 $W=\log(\sqrt n)\log n$。

| 来源 | 对 $T$ 的上界 | 依据 |
| --- | --- | --- |
| 筛主项 | $WN/G$ | 由第 2 节下界，除以 $\sqrt n\log n$ 后至多为 $4/(1+\sum_{q\in Q}1/(q-3))$ |
| 筛权余项 | $Wz^2(1+\log z)^4$ | 第 3 节，$z^2=n^{1/4}$ |
| $p\le z$ | $\pi(z)\log z\log n$ | 直接数素数 |
| $p>z$ 且 $n-p^2=q^a$，$q\le z$ | $\pi(z) W$ | 每个 $(q,a)$ 至多一个正 $p$，每个 $q$ 的指数数目乘 $\log q$ 至多为 $\log n$ |

后三行均为 $o(\sqrt n\log n)$，只需 $\pi(z)\le z$。第一行仍需额外增益。若只知道 B5 在密度一的集合上成立，也只得到该集合上的小量结论。

## 5. 离线复算

仓库根目录，Python 3.10+ 标准库。脚本用三次整数平方根确定截断，用分数精确求和，无需枚举到 $\sqrt n$。

~~~sh
python -B -m research.atg_issue32_b4
python -B -m unittest discover -s tests -p test_atg_issue32_b4.py -v
~~~

CPython 3.12.16 实测如下。单测另按合数模 $d$ 直接枚举，同时统计 $d\mid F(x)$ 及 $(F(x),d)=1$ 的类数，用两者之比独立还原 $h(d)$。

| $n$ | $\lfloor z\rfloor$ | $Q$ | $B$ | $L$ | $G$ |
| --- | ---: | --- | ---: | ---: | ---: |
| $6^8$ | 6 | 空 | 13/4 | 13/4 | 9/2 |
| $25^8-1$ | 24 | 空 | 35549/7920 | 35549/7920 | 7003/720 |
| $25^8+1$ | 25 | 5 | 35549/7920 | 60299/7920 | 4481/560 |
| $49^8+23$ | 49 | 5、7 | 417952/79695 | 14151997/1275120 | 28837831/2202480 |

**来源与边界。** [#32 B4][issue] 给出问题、截断与目标，见[认领范围][claim]。上游背景固定为 [goldbach-atg@74a700e][atg]。文中筛权、界与算例均独立推导，未据此核准上游报告。L20/L21 **缺失可复验回执**。以上样例不计首次盲测，不据此推出强哥德巴赫猜想。

[issue]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/32
[claim]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/32#issuecomment-7958354546
[atg]: https://github.com/murongyunye/goldbach-atg/tree/74a700e63781b4368f17f884ac9e849b5e3b043a

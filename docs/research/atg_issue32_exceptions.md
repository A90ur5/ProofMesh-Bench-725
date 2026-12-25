# B4/B5 · 联合筛增益与分同余类的例外集

[认领记录][claim]。沿用 [B4 的截断筛][b4] 和 [B5 的二次剩余指标][b5]，基线为 [dev@dfa9ed8][base]。下文给出一份独立推导，供数学复核。所有对数均为自然对数，$p,q$ 表示素数。

## 结论

固定 $a\in\{0,2\}$，在 $X\le n<2X$ 且 $n\equiv a\pmod 6$ 的整数中，除至多 $O(X^{15/16})$ 个例外，以下两式同时成立，常数与 $X,n$ 无关。

$$
H_*(n):=\sum_{\substack{5\le q\le n^{1/64}\\(n/q)=1}}\frac1q
\ \ge\ \tfrac12\log\log X-\tfrac12\log\log\log X-O(1),
\qquad
T(n):=\sum_{p^2\le n}\log p\,\Lambda(n-p^2)\ll\sqrt n\log\log X.
$$

这里 $(n/q)$ 是 Legendre 符号，$q\mid n$ 的项不计。$\Lambda(q^r)=\log q$ 对 $r\ge1$ 成立，其余非负整数的权重均为零。B5 原截断 $n^{1/16}$ 更大，所以其倒数和 $H(n)\ge H_*(n)$。两类各自的分母为 $M=X/6+O(1)$。

与已有二阶矩的 $O(X/(\log\log X)^2)$ 例外数相比，这里得到幂次节省。**仍可能有无穷多个例外。** 目标中的逐点一致发散、独立的素数对质量下界均未取得。没有使用上游 L20/L21，两者均缺失可复验回执。

## 1. 在截断内保留多项增量

设 $z=n^{1/8}$，$w=z^{1/8}$。沿用 B4，$\nu_q$ 是 $q\mid x(n-x^2)$ 的模 $q$ 根数。在这两类 $n$ 上，$\nu_q=1$ 或 $3$，后者恰为 $q\ge5$ 且 $(n/q)=1$。令

$$
h(q)=\frac{\nu_q}{q-\nu_q},\qquad b(q)=\frac1{q-1},\qquad
\Delta(q)=h(q)-b(q).
$$

分别按乘法延拓到平方自由数，空积为 1。以下 $d,m$ 只取平方自由正整数。对任意选自 $5\le q\le z,\ (n/q)=1$ 的集合 $Q$，记 $P=\prod_{q\in Q}q$，$B_d(u)=\sum_{m\le u,(m,d)=1} b(m)$，$B=B_1$。

在每个 $h(m)$ 的乘积中展开 $b(q)+\Delta(q)$，只保留所有增量素因子均来自 $Q$ 的项。各项非负，以增量素因子的乘积 $d$ 分组，得

$$
G_n(z)=\sum_{m\le z}h(m)\ge\sum_{d\mid P}\Delta(d)B_d(z/d).
$$

当 $u\ge1$，按整数的不同素因子乘积分组，$B(u)\ge\sum_{j\le u}1/j\ge\log u$。另一方面，按与 $d$ 的最大公因数分组，

$$
B(u)=\sum_{e\mid d}b(e)B_d(u/e)\le\frac d{\varphi(d)}B_d(u).
$$

因而 $\Delta(d)B_d(z/d)\ge A(d)\log(z/d)$，其中 $A(d)=\Delta(d)\varphi(d)/d=\prod_{q\mid d}2/(q-3)$。对 $d>z$，左边为零，右边为负，仍然成立。将这些**负项也保留在下界中**，分开对 $\log z$ 和 $\sum_{q\mid d}\log q$ 求和，得到

$$
G_n(z)\ge\sum_{d\mid P}A(d)\log(z/d)
=\prod_{q\in Q}\left(1+\frac2{q-3}\right)
\left(\log z-\sum_{q\in Q}\frac{2\log q}{q-1}\right). \tag{1}
$$

这一步的乘积带有明确的截断损失。直接展开完整的 $\prod_{q\le z}(1+h(q))$ 会多计截断外的项，只给出 $G_n(z)$ 的上界。

现在取 $Q$ 为 $H_*$ 的素数集。对任意 $u\ge1$，记 $r=\lfloor u\rfloor$。由 $\lfloor r/q\rfloor\ge r/(2q)$ 和阶乘分解，

$$
\sum_{q\le u}\frac{\log q}{q}\le\frac2r\sum_{q\le r}\lfloor r/q\rfloor\log q
\le\frac2r\log(r!)\le2\log u.
$$

因 $2q/(q-1)\le5/2$，式 (1) 中减去的和至多 $5\log w=\tfrac58\log z$。又 $\log(1+2/(q-3))\ge 2/(q-1)\ge2/q$，故对这两类的每个 $n$ 都有

$$
G_n(z)\ge\tfrac38\log z\,\exp(2H_*(n)). \tag{2}
$$

## 2. 逐段控制高阶矩

记 $L=\log X$。对 $j=0,1,\ldots$，依次取

$$
k=16\cdot 2^j,\qquad y_j=X^{1/(4k)},\qquad v_j=y_{j+1}=X^{1/(8k)}.
$$

保留所有 $v_j\ge L^{12}$ 的段 $(v_j,y_j]$。第一段上端恰为 $X^{1/64}\le w$。固定其中一段，简记 $y=y_j,v=v_j$，则 $k\le L/(96\log L)$。在该同余类的 $M$ 个数上等权平均。写

$$
I_q=\mathbf 1_{(n/q)=1},\qquad c_q=\frac{q-1}{2q},\qquad
U=\sum_{v<q\le y}\frac{I_q-c_q}{q}.
$$

对充分大的 $X$，各段均只含大于 3 的素数。我们证明

$$
\mathbb E U^{2k}\le (2k)^{2k}2^k v^{-k}+\frac{y^{2k}}M. \tag{3}
$$

1. 展开为有序 $2k$ 元组。设其中不同素数的乘积为 $D$。步长 6 与 $D$ 互素，连续 $D$ 步构成一整周期。中心化因子的乘积绝对值至多 1，故样本平均的绝对值至多为完整周期均值的绝对值加 $D/M$。除以元组中所有素数的乘积后，尾段每元组至多贡献 $1/M$，元组数至多 $y^{2k}$。
2. 完整周期内由中国剩余定理分解，任一素数恰出现一次就使均值为零。出现三次等奇数次时未必为零。按相同素数的位置分块，至多 $(2k)^{2k}$ 种分法，每个存活的分法有 $s\le k$ 块。
3. 每块大小 $r\ge2$，放宽不同块必须取不同素数的限制，权重和至多 $\sum_{m>v}m^{-r}\le v^{-r}+v^{1-r}/(r-1)\le2v^{1-r}$（此处 $m$ 遍历所有整数）。乘起各块得 $2^s v^{s-2k}\le2^k v^{-k}$。这就给出式 (3)。

用 Markov 不等式和 $v^k=X^{1/8},\ y^{2k}=X^{1/2}$ 得

$$
\Pr(|U|>1/k)\le (8k^4)^k X^{-1/8}+k^{2k} X^{1/2}/M
\ll X^{-7/96}+X^{-46/96}.
$$

最后一步用 $\log 8+4\log k\le5\log L$ 和 $2\log k\le2\log L$。合并 $O(\log L)$ 段，失败比例为 $O(X^{-1/16})$。乘以 $M$ 即得所述例外数，无需假定不同段相互独立。

## 3. 从倒数和回到加权和

末段下端 $v_*$ 满足 $L^{12}\le v_*<L^{24}$，因为下一段下端是它的平方根。例外集外，所有段的中心化误差总和绝对值至多 $\sum_{j\ge0}1/(16\cdot2^j)=1/8$。只保留这些段便得

$$
H_*(n)\ge\sum_{v_*<q\le X^{1/64}}\frac{c_q}q-\tfrac18
=\tfrac12\log\log X-\tfrac12\log\log\log X+O(1).
$$

这里用到 $\sum_{q\le u}1/q=\log\log u+O(1)$。简证如下。有限乘积 $\prod_{q\le u}(1-1/q)^{-1}$ 包含直到 $u$ 的全部整数倒数，取对数并吸收 $\sum_q O(q^{-2})$ 得下界。上界取 $s=1+1/\log u$，将 $1/q$ 换为 $1/q^s$ 至多损失 $\sum_{q\le u}\log q/(q\log u)\le2$。换权后的和至多为 $\log\sum_{m\ge1}m^{-s}\le\log(1+\log u)$。

最后引用 [B4 第 3–4 节][b4] 的有限筛余项和小底数损失。用 $W=\tfrac12\log^2 n$ 和 $\pi(z)\le z$，

$$
T(n)\le W\left(\frac{\sqrt n}{G_n(z)}+z^2(1+\log z)^4+2z\right).
$$

后两项乘 $W$ 后均为 $o(\sqrt n)$。由式 (2)，首项至多为 $\tfrac{32}3\sqrt n\log n\,e^{-2H_*(n)}$。例外集外 $e^{-2H_*}\ll(\log\log X)/\log X$，得到所述 $T$ 上界。该论证只用整数筛和区间上的平均，未裁决任何单独指定的例外。

## 4. 有限复核与负例

仓库根目录，Python 3.10+ 标准库。大整数只取六次整数平方根和小模数剩余，精确枚举筛和只用 $\lfloor z\rfloor=7,35$。分数均用有理数复算，对数列仅作浮点展示。

~~~sh
python -B -m research.atg_issue32_exceptions
python -B -m unittest discover -s tests -p 'test_atg_issue32_exceptions.py' -v
~~~

CPython 3.12.16 实测 10 项测试通过。真实短截断下，$5^{64}-1,5^{64}+1,7^{64}+85$ 依次选出空集、$\{5\}$、$\{5,7\}$，式 (1) 的乘积因子依次为 1、2、3。

下表特意放宽为 $Q=\{5,7\}$，复核一般式 (1) 和漏掉损失的后果。$d=35$ 列为 $\Delta(35)B_{35}(z/35)$。

| $n$ | $d=35$ | $G_n(z)$ | 式 (1) 右端 | 错删损失后 |
| --- | ---: | ---: | ---: | ---: |
| $7^8+85$ | 0 | $21/4$ | 1.477669 | 5.837736 |
| $35^8+1$ | $35/48$ | $141439/10920$ | 6.305977 | 10.666044 |

第一行的 $5.837736>21/4$，说明对任意选集直接保留乘积会越界。第二行才首次允许 $d=35$ 进入截断。两行都没有把放宽后的选集用于式 (2)。

再取 $n=6i+a$，$i$ 从零起，记 $A_q=I_q-c_q$。两个同余类在 35 步内均有 $\mathbb E(A_5 A_7)=0$。增加一步后，$a=0,2$ 时依次变为 $1/210,-2/315$。完整 35 步中又都有 $\mathbb E(A_5^3 A_7^3)=72/42875$。因此高阶矩里既要保留尾段，也不能删除所有奇重数项。

以上是公开回归，有限检查只复核局部恒等式与反例。渐近结论依赖第 1–3 节的数学推导，尚待独立复核。未运行 Lean，未将案例计作盲测。

[claim]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/32#issuecomment-7997641145
[base]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/tree/dfa9ed819b91b8567f8be91d4dff19b374e3507e
[b4]: atg_issue32_b4.md
[b5]: atg_issue32_b5.md

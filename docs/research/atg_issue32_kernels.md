# B5 · 平方乘子能删掉多少倒数和

[认领记录][claim]，基线为 [dev@dfa9ed8][base]。沿用 [B5][b5] 的逐点问题。以下为独立推导，待数学复核。记 $p$ 为素数，$(n/p)$ 为 Legendre 符号，所有对数均为自然对数。

把正整数唯一写成 $n=dr^2$，其中 $d$ 无平方因子，允许 $d=1$。对 $a=0,2$ 分别定义

$$
\mathcal D_a(X)=\{1\le d\le X : d\text{ 无平方因子},\ a=2\Rightarrow d\equiv 2\pmod 3\}.
$$

当 $a=2$ 时模 3 条件必要，因为 $r^2$ 模 3 只能为 0 或 1。反过来，取 $r=2$ 就满足该同余类。对 $a=0$，取 $r=6$ 即可。写 $L=\log X,\ \ell=\log L$，以下取 $X$ 充分大。比较

$$
H(n)=\sum_{\substack{5\le p\le n^{1/16}\\(n/p)=1}}\frac1p,
\qquad R_X(d)=\sum_{\substack{L<p\le X^{1/16}\\(d/p)=1}}\frac1p.
$$

**结论。** 在每个同余类中，$H(n)$ 随 $n$ 一致趋于无穷，当且仅当 $\min_{d\in\mathcal D_a(X)}R_X(d)$ 随 $X$ 趋于无穷。并且对每个固定 $\varepsilon>0$，

$$
\#\{d\in\mathcal D_a(X):R_X(d)<\ell/4\}\ll_\varepsilon X^\varepsilon. \tag{1}
$$

这将剩余任务限制到每个尺度的少量核。仍须排除 $X_j\to\infty$ 时有界的 $R_{X_j}(d_j)$ 序列。式 (1) 容许每个尺度都有一个坏核，甚至更多。

## 1. 最小尾和与逐点目标等价

以下更精确的估计对 $d\in\mathcal D_a(X)$ 一致成立，其中 $r$ 遍历正整数。

$$
\min_{\substack{X\le dr^2\le X^{1+3/\ell}\\dr^2\equiv a\pmod6}}H(dr^2)
=R_X(d)+O\!\left(\frac{\log\ell}{\ell}\right). \tag{2}
$$

**下界。** 对 $p\ge5$，有 $\mathbf1_{(dr^2/p)=1}=\mathbf1_{(d/p)=1}\mathbf1_{p\nmid r}$。只保留尾和区间。每个 $p>L$ 的删项至多为 $1/L$，不同的这类素因子至多 $\log r/\log L$ 个。所以总损失不超过 $\log r/(L\ell)=O(1/\ell)$。

**上界与非空性。** 取 $Y=L/\ell^2$，令

$$
r_0=c_a\prod_{\substack{5\le p\le Y\\(d/p)=1}}p,\qquad c_0=6,\quad c_2=2.
$$

由 $\log r_0\le\log 6+Y\log Y\le 3L/(2\ell)$ 得 $dr_0^2\le X^{1+3/\ell}$。若 $dr_0^2<X$，将 $r_0$ 反复加倍，在首次满足 $dr^2\ge X$ 时停止，此时 $dr^2<4X$。两种情形都保持同余条件。由于到 $Y$ 的所有贡献已被删去，超出 $R_X(d)$ 的部分至多来自

$$
(Y,L]\quad\text{和}\quad (X^{1/16},X^{(1+3/\ell)/16}].
$$

对 $v\ge u\ge3$，$\sum_{u<p\le v}1/p\ll(1+\log(v/u))/\log u$。实际只需按 $(t,2t]$ 分段，每段素数个数为 $O(t/\log t)$，因为对整数 $h=\lfloor t\rfloor$，$(h,2h]$ 内素数的乘积整除 $\binom{2h}{h}\le4^h$，另计至多一个端点。故上面两段分别贡献 $O(\log\ell/\ell)$ 和 $O(1/\ell)$，得到式 (2)。扩大窗口的上端很重要，$d$ 接近 $X$ 时初始乘积已经可能使 $dr_0^2\ge4X$。

若 $H$ 一致发散，式 (2) 左边的所有输入都至少为 $X$，故右边的尾和也一致发散。反向给定 $n$ 取 $X=n$，用下界即可。对固定 $d>1$，由 [B5 的固定特征估计][b5] 得 $R_X(d)=\tfrac12(\ell-\log\ell)+O_d(1)$。对 $d=1$ 系数为 1。固定核估计中的常数没有给出所需的一致性。

## 2. 按不同的核作二次型估计

设 $f_d(m)$ 在偶数上为零，在奇正整数上为 Jacobi 符号 $(d/m)$。它完全积性，在奇素数处给出上文的 Legendre 符号。对不同的无平方因子正整数 $d,e$，乘积 $f_d f_e$ 在长度 $8\operatorname{lcm}(d,e)$ 的完整周期上和为零。

- 由二次互反律，固定奇数 $m$ 的模 8 类后，奇素因子 $p\mid d$ 的贡献 $(p/m)$ 等于固定符号乘 $(m/p)$，包括零值。
- 若 $d,e$ 的奇素因子集合不同，则在仅出现一次的奇素因子处求和为零。其他局部因子由中国剩余定理分离。
- 若仅相差因子 2，则共同奇素因子只留下互素指示，模 8 上的 $(2/m)$ 依次为 $1,-1,-1,1$，和仍为零。

取矩阵 $F=(f_d(m))_{d\in\mathcal D_a(X),1\le m\le N}$。$FF^\mathsf{T}$ 对角项至多 $N$，非对角项绝对值至多 $8de$，来自不满一周期的尾段。每行绝对值之和至多 $N+8X^3$。由对称矩阵的最大绝对行和界和 $\|F\|_2^2=\|FF^\mathsf{T}\|_2$，对任意实系数有

$$
\sum_d\left|\sum_{m\le N} b_m f_d(m)\right|^2\le (N+8X^3)\sum_{m\le N}|b_m|^2. \tag{3}
$$

不能直接以全部 $n$ 作行标并保留消去。比如 $1,4$ 的符号在所有奇数上相同。

## 3. 每个尺度只留下少量候选核

固定 $\varepsilon>0$，取 $A=\max(2,24/\varepsilon)$。把 $(L^A,X^{1/16}]$ 从左起分成 $(B,2B]$，末段按实际上端截短。每段记

$$
S_d=\sum_{p\ \text{在本段}}\frac{f_d(p)}p,\qquad k=\left\lceil\frac{3L}{\log(2B)}\right\rceil,\qquad N=\lfloor(2B)^k\rfloor.
$$

展开 $S_d^k=\sum_{m\le N}b_m f_d(m)$。若乘积 $m$ 出现 $c_m$ 次，则 $b_m=c_m/m$，由唯一分解 $c_m\le k!$，有重复素数时排列更少。因此

$$
\sum_m b_m^2\le k!\sum_m c_m/m^2=k!\left(\sum_{p\ \text{在本段}}p^{-2}\right)^k\le k!(2/B)^k.
$$

用 $(2B)^k\ge X^3$ 代入式 (3)，得到

$$
\#\{d:|S_d|>1/L\}\le 9(2B)^k k!(2/B)^k L^{2k}\le 9(4kL^2)^k.
$$

这里保留每段自己的 $(2B)^k$ 来消去 $B^{-k}$。充分大时 $k\le4L/(A\ell)$ 且 $4k\le L$，所以每段至多 $9X^{12/A}$ 个坏核。对 $O(L)$ 段取并集，例外核数为 $O_\varepsilon(X^\varepsilon)$。这一步允许把 $d=1$ 多算作例外。

并集外各段 $S_d$ 的总和为 $O(1)$。由 $2\mathbf1_{(d/p)=1}=1+f_d(p)-\mathbf1_{p\mid d}$，整除项的倒数和至多 $L/(L^A\log(L^A))=o(1)$。仅保留这些段得

$$
R_X(d)\ge\tfrac12\sum_{L^A<p\le X^{1/16}}1/p-O(1)
=\tfrac12(\ell-\log\ell)-O_\varepsilon(1).
$$

最后一步用 $\sum_{p\le u}1/p=\log\log u+O(1)$。简证如下。对有限 Euler 乘积 $\prod_{p\le u}(1-1/p)^{-1}$，保留所有 $j\le u$ 的 $1/j$，取对数并吸收 $\sum_p O(p^{-2})$ 得下界。上界取 $s=1+1/\log u$，有 $\sum_{p\le u}p^{-s}\le\log\sum_{j\ge1}j^{-s}\le\log(1+\log u)$。由第 1 节的分段计数，$\sum_{p\le u}(\log p)/p=O(\log u)$，换权损失至多该和除以 $\log u$。

这就证明式 (1)。回到 $X\le n<2X$，以 **$2X$** 为核的尺度。以此尺度重新分段，令 $d_1<\dots<d_J$ 枚举所有段上 $|S_d|>1/\log(2X)$ 的坏核集合的并集。在好核上，从 $R_{2X}(d)$ 换到 $H(n)$ 只需扣除整除 $r$ 的大素数，以及 $(n^{1/16},(2X)^{1/16}]$ 的上端差，按第 1 节二者均为 $o(1)$。因此除至多

$$
\sum_{i\le J}\sqrt{2X/d_i}\le\sqrt{2X}\sum_{i\le J}i^{-1/2}\ll_\varepsilon X^{1/2+\varepsilon/2}
$$

个整数外，$H(n)\ge\tfrac12(\ell-\log\ell)-O_\varepsilon(1)$。这是按平方类成组控制的例外数。它与 [#67][prior] 按整数直接取矩的证明独立，本稿不依赖其筛权估计。

## 4. 有限反例和复算

仓库根目录，Python 3.10+ 标准库。对小参数直接指定整数删除上限 $y$，与第 1 节只在充分大 $X$ 使用的 $Y$ 分开。取 $x=5^{16},y=5$，用四次整数平方根求真实截断，按有理数累加。

~~~sh
python -B -m research.atg_issue32_kernels
python -B -m unittest discover -s tests -p 'test_atg_issue32_kernels.py' -v
~~~

| $a$ | $d$ | $r$ | $n=dr^2$ | $\lfloor n^{1/16}\rfloor$ | 只看 $d$ | $H(n)$ |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 6 | 245760 | 362387865600 | 5 | $1/5$ | 0 |
| 2 | 14 | 163840 | 375809638400 | 5 | $1/5$ | 0 |

两例都因 $5\mid r$ 删掉了唯一一项。另对 $(d,e)=(5,10),(5,5),(1,4)$，完整周期内的乘积和依次为 $0,16,16$。最后一对故意违反无平方因子的要求。CPython 3.12.16 实测 10 项通过，覆盖两类构造、整除与重复因子、整数根端点、周期消去和乘积重数。

这些是公开回归。有限数值只核对局部步骤。逐点无条件发散、独立的互素 Mangoldt 对质量下界仍开放。未运行 Lean，L20/L21 缺失可复验回执。

[claim]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/32#issuecomment-7999136792
[base]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/tree/dfa9ed819b91b8567f8be91d4dff19b374e3507e
[b5]: atg_issue32_b5.md
[prior]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/pull/67

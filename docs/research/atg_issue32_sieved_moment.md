# B5 · 固定阈值下，多少个不同的平方类能同时例外？

[认领记录][claim]，基于 [dev@dfa9ed8][base]。本文给出 [#32 B5][b5] 的一个替代估计，待独立数学复核。记 $p$ 为素数，$(n/p)$ 为 Legendre 符号，取自然对数。写 $n=dr^2$，$d$ 为正的无平方因子整数，允许 $d=1$。定义

$$
H(n)=\sum_{\substack{5\le p\le n^{1/16}\\(n/p)=1}}\frac1p,\quad
E_M(X)=\{n\in[\sqrt X,X]\cap\mathbb N:H(n)\le M\},\quad
D_M(X)=\{d:dr^2\in E_M(X)\text{ 对某个正整数 }r\}.
$$

**先固定 $M\ge0$，再让 $X\to\infty$。** 以下结论对所有正整数成立，因而也适用于 $n\equiv0,2\pmod6$ 中任一类。

| 对象 | 界 | 依据 |
|---|---|---|
| 不同的例外核 | $\lvert D_M(X)\rvert\ll_M 1$ | 第 1–2 节的筛权高阶矩 |
| 小核 | 存在 $\eta=\eta(M)>0$，至多一个例外核 $d\le X^\eta$ | 第 3 节在同一模数上保留可能的例外特征 |
| 例外整数 | 除至多一个平方类外，$\ll_M X^{(1-\eta)/2}$ 个 | 每核至多 $\sqrt{X/d}$ 个整数 |
| 全部例外整数 | 对每个固定 $A>0$，$\lvert E_M(X)\rvert\ll_{M,A}\sqrt X/(\log X)^A$ | 第 4 节再用 Siegel–Walfisz，常数非有效 |

[此前的增长阈值估计][prior] 允许阈值随 $X$ 增长，得到每尺度 $O_\varepsilon(X^\varepsilon)$ 个核。这里改为固定阈值，常数会随 $M$ 增大。即使每个尺度只有一个例外，仍可能在无穷多个尺度换成不同的核。**逐点一致发散需要每个固定 $M$ 的例外最终为零。**

## 1. 在整段尺度内共用一段素数

置 $L=4M+4$，$\delta=e^{-L}/32$，$U=X^\delta$，$V=X^{1/32}$。于是 $V\le n^{1/16}$ 且最终 $U>5$。将 [Mertens 定理（Villarino，第 4 页定理 3）][mertens] 用于两个端点再相减，得 $\sum_{U<p\le V}1/p=\log(\log V/\log U)+o(1)=L+o(1)$。记

$$
S_d=\sum_{U<p\le V}\frac{(d/p)}p.
$$

对 $n=dr^2\in E_M(X)$，非零平方剩余指示满足 $2\mathbf1_{(d/p)=1}=1+(d/p)-\mathbf1_{p\mid d}$。从 $d$ 换到 $n$ 只可能删去整除 $r$ 的项。故

$$
S_d\le 2M-\sum_{U<p\le V}\frac1p+2\sum_{p\mid n,\ p>U}\frac1p
\le 2M-L+o(1)\le -L/2. \tag{1}
$$

最后的素因子损失至多 $2/(\delta U)$，误差对这些整数一致。特别地 $d=1$ 不可能例外。

## 2. 筛去乘积支撑之外的质量

取 $k=\lceil6/\delta\rceil$，$Y=X^6$，$Z=V^k$，$z=\lfloor X^{\delta/2}\rfloor$。这些是证明参数，复算脚本不会展开这个阶数。我们要证

$$
\sum_{\substack{d\le X\\d\text{ 无平方因子}}}|S_d|^{2k}\ll_M 1. \tag{2}
$$

直接使用 $1/m$ 衡量 $(Y,Z]$ 会使对角项多出 $\log X$ 量级。$S_d^k$ 只涉及大于 $z$ 的素数的乘积，因而可以换用下述在这些乘积上恒等于 1 的权。

### 有限筛权

沿用 [B4][b4] 的一维情形，下面写出全部所需恒等式。令 $\mu$ 为 Möbius 函数，$\varphi$ 为 Euler 函数，$[h,j]$ 表示最小公倍数。设

$$
G=\sum_{s\le z}\frac{\mu^2(s)}{\varphi(s)},\quad
y_s=\frac{\mu(s)}{G\varphi(s)},\quad
\lambda_h=h\sum_{\substack{s\le z\\h\mid s}}\mu(s/h)y_s,\quad
W(m)=\left(\sum_{\substack{h\le z\\h\mid m}}\lambda_h\right)^2.
$$

按 $j$ 的不同素因子之积 $s$ 分组，每组 $1/j$ 之和至多 $1/\varphi(s)$，故 $G\ge\sum_{j\le z}1/j\ge\log z$。有 $\lambda_1=1$，由 $\sum_s|y_s|=1$ 得 $|\lambda_h|\le h$。有限反演给出 $\sum_{h\le z,\ s\mid h}\lambda_h/h=y_s$。利用 $(h,j)=\sum_{s\mid(h,j)}\varphi(s)$ 得

$$
\sum_{h,j\le z}\frac{\lambda_h\lambda_j}{[h,j]}
=\sum_{s\le z}\varphi(s)y_s^2=1/G. \tag{3}
$$

### 带权 Gram 矩阵

令 $f_d(m)$ 在奇正整数上为 Jacobi 符号 $(d/m)$，偶数上为零，故完全积性成立。对不同的无平方因子核 $d,e$，$f_df_e$ 在一个周期 $8de$ 上和为零。二次互反律表明，固定奇数的模 8 类后，若某个奇素数只整除两核之一，对该素数处的剩余类求和即消去。若两核仅差因子 2，则模 8 上的 $(2/m)$ 消去。共同素因子只给出互素限制。中国剩余定理允许逐处求和。**同一理由在模 $8de$ 的单位群上也成立。**

取向量 $v_d(m)=f_d(m)\sqrt{W(m)/m}$，坐标为 $Y<m\le Z$。先用 $f_d^2\le1$ 及 $W\ge0$，再展开权。对 $l=[h,j]\le z^2$，$\sum_{Y<m\le Z,\ l\mid m}1/m=\log(Z/Y)/l+O(1/Y)$，因而由 (3)

$$
\|v_d\|^2\le\sum_{Y<m\le Z}W(m)/m
=\frac{\log(Z/Y)}{G}+O(z^4/Y)\ll_M1.
$$

非对角项展开后，单个 $l$ 给出

$$
\frac{f_d(l) f_e(l)}l\sum_{Y/l<t\le Z/l}\frac{f_d(t)f_e(t)}t\ll de/Y.
$$

这里周期消去使任意区间部分和为 $O(de)$，分部求和后 $l$ 抵消。用 $\sum_{h\le z}|\lambda_h|\ll z^2$，每行非对角绝对值之和至多 $O(X^3z^4/Y)=o(1)$。所以 Gram 矩阵的最大绝对行和为 $O_M(1)$。

### 高阶矩

记 $c_m$ 为 $k$ 个 $(U,V]$ 内素数构成有序乘积 $m$ 的重数。只要 $c_m>0$，就有 $Y<m\le Z$ 且 $W(m)=1$。取 $b(m)=c_m/\sqrt m$。唯一分解给 $c_m\le k!$，故

$$
\langle v_d,b\rangle=S_d^k,\qquad
\|b\|^2\le k!\sum_m c_m/m=k!\left(\sum_{U<p\le V}1/p\right)^k\ll_M1.
$$

以 $v_d$ 为行的矩阵的算子范数平方等于其 Gram 矩阵的最大特征值，后者至多为最大绝对行和。应用于 $b$ 就得到 (2)，再结合 (1) 得 $\#D_M(X)\ll_M1$。

## 3. 两个小核放到同一模数

这里单独引入外部结果。记 $\theta(t;q,a)=\sum_{p\le t,\ p\equiv a\bmod q}\log p$。按 [Thorner–Zaman，arXiv:2108.10878v2，第 3 页推论 1.4 和注 1.5][tz]，对 $t\ge q^{12}$ 的充分大 $t$ 和单位类 $a$，有绝对常数 $c,C>0$ 使

$$
\theta(t;q,a)=\frac t{\varphi(q)} B_a(t)(1+\rho_a(t)),\qquad
|\rho_a(t)|\le C\left(e^{-c\log t/\log q}+e^{-c(\log t)^{3/5}/(\log\log t)^{1/5}}\right).
$$

无例外零时 $B_a(t)=1$，否则 $B_a(t)=1-\chi_1(a)t^{\beta_1-1}/\beta_1$。这里 $\chi_1$ 是该模数至多一个例外实特征，$\beta_1$ 为相应实零点，定义见[同文第 1 页][tz0]。固定 $q$ 后该特征不随 $t$ 改变。由[第 2 页式 (1.7)][positive]，$B_a(t)$ 非负。由特征正交性，对单位类求和得 $\sum_a^*B_a(t)=\varphi(q)$。

取 $0<\eta<\delta/36$ 足够小，使 $C\exp(-c\delta/(3\eta))<1/20$。若存在两个不同的例外核 $d,e\le X^\eta$，取**同一个** $q=8de$。充分大时 $\log q\le3\eta\log X$，因而 $U\ge q^{12}$，在 $U\le t\le V$ 上一致有 $|\rho_a(t)|\le1/10$。

把 $f_d,f_e$ 限制到模 $q$ 的单位群，在非单位类上均补零。由第 2 节的消去论证，它们是不同的实特征，且因两核均大于 1，分别与主特征正交。至少一个也与可能的 $\chi_1$ 正交，记为 $\chi$，其核为 $b$。对 $a$ 乘 $\chi(a)$ 求和，两个主项均消去，剩余误差满足

$$
|F_{\chi}(t)|=\left|\sum_{p\le t}\chi(p)\log p\right|
\le \frac{t}{10\varphi(q)}\sum_{a\bmod q}^{*} B_a(t)=t/10.
$$

星号只取单位类。在 $(U,V]$ 上 $p>q$，故补零没有改变 $S_b$。对 $F_{\chi}(t)$ 用权 $1/(t\log t)$ 分部求和，得到

$$
|S_b|\le\frac1{10}\left(\log\frac{\log V}{\log U}+\frac2{\log U}\right)<L/2,
$$

与 (1) 矛盾。这说明至多有一个小核。若分用两个模数再分别丢弃例外项，便没有这一步。其他核每个至多给出 $X^{(1-\eta)/2}$ 个整数，结合 (2) 得到表中第三行。

## 4. 全部例外整数的计数

给定 $A>0$。若 $1<d\le(\log X)^{2A}$，在整个区间 $U\le t\le V$ 上最终有 $q=8d\le(\log t)^{2A+1}$。使用 [Siegel–Walfisz 的 $\theta$ 形式][sw]，在这一范围对单位类一致有 $\theta(t;q,a)=t(1+o(1))/\varphi(q)$。这次对单个非主特征求和即可得 $F_{\chi}(t)=o(t)$，如第 3 节分部求和便与 (1) 矛盾。

所以固定 $M,A$ 后，每个例外核最终都大于 $(\log X)^{2A}$。每核贡献至多 $\sqrt X/(\log X)^A$ 个整数，再用 (2) 即得所述界。此结论不提供可计算的起始阈值。若只取第 1–2 节，不调用两条算术级数估计，仍有 $\#E_M(X)\ll_M\sqrt X$。

**跨尺度限制。** 对 $X,\sqrt X,X^{1/4},\ldots$ 重复应用核数界，至固定起点为止。所有 $n\le X$ 中 $H(n)\le M$ 的不同核总计至多 $O_M(1+\log\log X)$ 个。这仍允许无穷序列。没有得到 (1) 对每个单独的大核都不可能成立的结论，也不能据此宣称逐点的平方移位相关小量或强哥猜已证。没有运行 Lean，L20/L21 缺失可复验回执。

### 对平方移位相关的推论

在 $n\equiv0,2\pmod6$ 中，令 $T(n)=\sum_{p^2\le n}\log p\,\Lambda(n-p^2)$，约定 $\Lambda(0)=0$。由 [B4 第 4 节][b4]，对 $H(n)$ 定义中的同一组素数 $Q$ 有

$$
\frac{T(n)}{\sqrt n\log n}
\le\frac4{1+\sum_{q\in Q}1/(q-3)}+o(1)
\le\frac4{1+H(n)}+o(1).
$$

固定 $\varepsilon>0$，取 $M=8/\varepsilon$。当 $X$ 足够大时，整个 $[\sqrt X,X]$ 上余项绝对值小于 $\varepsilon/2$。若 $H(n)>M$，主项也小于 $\varepsilon/2$。因此 $T(n)\ge\varepsilon\sqrt n\log n$ 的这些整数都在 $E_M(X)$ 中。表中的四个上界都适用，特别是它们至多落在 $O_\varepsilon(1)$ 个平方类内，总数为 $O_{\varepsilon,A}(\sqrt X/(\log X)^A)$。此处只用了集合包含关系，不要求反向蕴含。

## 5. 精确有限回归

仓库根目录，Python 标准库。采用小参数单独复核恒等式、矩阵界和失败情形。有限样例不用于推定渐近阈值或验证文献中的零点假设。

~~~sh
python -B -m research.atg_issue32_sieved_moment
python -B -m unittest discover -s tests -p 'test_atg_issue32_sieved_moment.py' -v
~~~

- 取 $z=3$，系数为 $(1,-4/5,-3/5)$，$G=5/2$。测试另对 $1\le z\le10$ 遍历完整周期，确认 $W$ 的平均为 $1/G$。
- 取 $k=2$，素数 $5,7,11$，核 $2,3,5,6$，区间 $(16,121]$。实跑 $\|b\|^2=45599/148225$，四阶矩为 $99273843/21970650625$，小于最大绝对行和乘 $\|b\|^2$。另用直接求和核对最小公倍数展开的 16 个矩阵元。若把筛限改为 5，则 $W(25)=36/121$，乘积支撑上的等式失效。
- 模 48 的单位群上，核 2 与 3 的特征内积为零。用 $1-3\chi_3(a)/4$ 模拟偏差，两投影分别为 0 和 $-12$，展示为何不能忽略与例外特征相同的那一项。改取 2 与 8，模 128 的单位群上内积为 64，二者属于同一平方类。
- CPython 3.12.16 本地实跑 12 项新增单测通过。公开材料只作回归。

[claim]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/32#issuecomment-8000012363
[base]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/tree/dfa9ed819b91b8567f8be91d4dff19b374e3507e
[b5]: atg_issue32_b5.md
[b4]: atg_issue32_b4.md
[prior]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/pull/71
[mertens]: https://arxiv.org/pdf/math/0504289v3#page=4
[tz]: https://arxiv.org/pdf/2108.10878v2#page=3
[tz0]: https://arxiv.org/pdf/2108.10878v2#page=1
[positive]: https://arxiv.org/pdf/2108.10878v2#page=2
[sw]: https://arxiv.org/pdf/2108.10878v2#page=3

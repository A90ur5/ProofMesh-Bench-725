# A1 · 从共享指标到割秩的三张方法卡

[Issue #31][issue] · [本次认领][claim]。复核时先问矩阵来自什么张量，再查误差落在哪个格点，最后决定能用哪个秩界。三张卡都使用二进对数。文中的小例子为独立计算。

## 来源与证据等级

| 来源与署名 | 固定版本及入口 | 许可和用途 |
| --- | --- | --- |
| murongyunye，《算术张量几何导论》讲练增订稿 | [30e8ff738b1bfd32bdf47d3910781acf6f38fa15][notes]，仓库根目录《算术张量几何.pdf》 | [自述][notesreadme]未明确再分发许可。仅给链接和自行归纳的页码索引 |
| OpenAI，*Arithmetic tensor geometry*，2026 年 12 月 11 日版 | [0a7d702ba75db81ba09de7600adeefcd637588c1][original]，build/main.tex | [Apache-2.0][olicense]。核对原稿定义、定理条件与不等式方向 |
| murongyunye 及贡献者，goldbach-atg | [74a700e63781b4368f17f884ac9e849b5e3b043a][lean]，下表列出文件 | [Apache-2.0][glicense]。只读 Lean 声明和证明文本 |
| murongyunye，goldbach-atg-host | [05180a3fa8a3df771e48f573b3764c8dc259c0fc][host]，lean-engine.js | 快照根目录未见许可文件。仅链接并概述索引逻辑 |

讲义共 506 个 PDF 页面，SHA-256 为 `5add65b479e9b234dc2bf438f986fc948a537a9125d10d1e5c2a825b8a888cff`。下文用“印刷页 / PDF 页”双定位，PDF 首页计 1。原文对应关系见讲义 456 / 473 页文献 [1] 及 460 / 477 页表 6，后者给出上述原稿提交号。可在各固定链接直接核查，无需编译或运行网站。

- **原文主张**按固定源码定位。核对条件和转述不构成对全部证明的独立复核。
- **条件归约**须保留输入。下表中出现的 Lean 声明只作静态索引，编译、依赖和公理回执待 A2。
- **有限结果**只覆盖卡中的小矩阵及 [A4 的两个反射窗口](atg_issue31_a4.md)。本稿没有将任何条目标记为已独立复核定理。

## 卡 1 · 展平与割秩

**定位**　第一章第四节，89 / 106 页式 (1-9)，94–95 / 111–112 页。原稿 [共享指标定义][shared]、[第 2 节开头][cut]。

**输入与输出**　给定若干独立共享指标的乘积 $Y=\bigotimes_\nu D_{I_\nu}(d_\nu)$，每个指标在所涉及的点上复制同一个标号，匹配处系数为 1。固定非空两侧的割。把两侧坐标分别编为行、列，删除不一致的零行列后，每对内部赋值给出同一单位块。所得矩阵经重排为 $J_{a\times b}\otimes I_r$，$J$ 全为 1，故秩为跨割指标的维数之积 $r$，每个指标只乘一次。逐点线性限制使展平秩不增。

**边界复核**　讲义 94 / 111 页第三步讨论非零系数时，须连同下一步的块结构一起读。若允许不同内部赋值独立改权，取 $r=2$，原矩阵 $J_{2\times2}\otimes I_2$ 的秩为 2。把右下块改成 $2I_2$，每块仍可逆，整体却是

$$
\begin{pmatrix}1&1\\1&2\end{pmatrix}\otimes I_2,
$$

其秩为 4。可见逐块非零信息不足以沿用原公式。该改权已超出原稿的共享指标乘积假设。若要用于反射窗口，须另证有相应块分解。

## 卡 2 · 双误差估计

**定位**　第二章第二节，112–113 / 129–130 页式 (2-4) 至 (2-7)。原稿[定理 1.1][dual]。

**输入与输出**　平面有限点集 $S$ 上取卡 1 的目标，写 $Y=Z+G+L$，逐条目要求 $Z\in2^{-b}\mathbb Z$、$G\in2^q\mathbb Z$，其中整数 $b\ge0,q\ge1$。设 $\epsilon=\lVert L\rVert_F/\lVert Y\rVert_F$，$\delta=\log_2(1+3\epsilon)+b/(b+q)$。仅在 $\delta<1$ 时使用

$$
(1-\delta)\bigl(w(Y)-\mathcal P(Z)\bigr)
\le \delta\,\operatorname{diam}(S)\log_2 D_Y+\Delta(S)\log_2 3.
$$

$D_Y$ 包括零条目，$\Delta$ 为凸包半周长，线段按长度计。$w(Y)=\sum_\nu\Delta(I_\nu)\log_2 d_\nu$。$\mathcal P$ 对原稿指定的相容复谱泛函取逐点上确界。常数项在误差为零时仍可能存在。

**小例子**　两点相距 1，取 $Y=I_4$，$G=1024E_{11}$，$L=E_{44}/4$，$Z=Y-G-L$，其中 $E_{ij}$ 为矩阵单位。取 $b=2,q=10$，则 $\epsilon=1/8$，$\delta\approx0.626098$。因 $D_Y=16$，损失上界约为 10.937，已大于 $w(Y)=2$。条件满足，单凭此界仍得不到正下界。迁移前应逐项核验格点，不能把浮点截断误差直接当作整除项。

## 卡 3 · 稳健割秩

**定位**　第三章第一节，132 / 149 页式 (3-1)、(3-2)，136–138 / 153–155 页。原稿[定理 2.1 及证明][robust]，原稿此处用 $E$ 表示卡 2 的 $L$。

**输入与输出**　沿用上述共享指标乘积和两个格点条件，固定一割，要求 $0\le\epsilon<1$。令 $r$、$R$ 分别为 $Y$、$Z$ 的展平秩，则

$$
R\ge (1-\epsilon^2)r\,
\frac{q-\log_2(1+\epsilon/\sqrt{1-\epsilon^2})}{q+b}.
$$

证明先抽出相对误差合格的单位块，用核空间控制扰动后块的秩，再对同一个非零子式比较整除性下界与奇异值上界。若右端为负，只保留 $R\ge0$。此处的 $R$ 是通常的矩阵秩，沙盒给出的归一化稳定秩和量化模秩都需要额外的比较论证。

**复算**　沿用卡 2 的小例子，唯一非平凡割有 $r=4$。下面片段预期和实测均为 `0.626098 10.936980 3.225078 4`，依次为 $\delta$、损失上界、单割实数下界及其上取整。直接看 $Z$ 的对角元 $(-1023,1,1,3/4)$ 亦得秩 4。一般情况下，下界本身不提供满足预算的构造。

~~~python
from math import ceil, log2, sqrt

b, q, e, r = 2, 10, 1 / 8, 4
delta = log2(1 + 3 * e) + b / (b + q)
loss = (delta * log2(r * r) + log2(3)) / (1 - delta)
bound = (1 - e**2) * r * (q - log2(1 + e / sqrt(1 - e**2))) / (q + b)
print(f'{delta:.6f} {loss:.6f} {bound:.6f}', ceil(bound))
~~~

## 接入时还要核查什么

| 静态入口 | 可定位的内容 | 尚缺的证据 |
| --- | --- | --- |
| [GoldbachATG/AlphaLeakage.lean][alpha] | 按首素数计候选与泄漏，分解中的秩取在有理数域 | 候选下界与泄漏上界之间的严格余量。若改成带权版本，先核实两侧同权 |
| [GoldbachATG/ForwardReduction.lean][forward] | 正秩等价于表示数为正，前向输入包含桥接条件 | 需给出独立输入并排除桥接循环 |
| [ATGMain/L1_Input.lean][s5] | 各条路径所需的 S5Input 及归约方向 | 需提供至少一个构造子的完整前提 |
| [ATGMain/L9_RefutedBoundaries.lean][guard] | 均值、窗口和保留行的边界 | 平均结果仍缺逐点覆盖，改名后的目标不能当作新增证据 |

[murongyunye 的公开建议][comment]以同一首坐标、同一筛权作比较。看板把[源文本散列截为 12 个十六进制字符][cache]用于[缓存复用][edges]，再按模块导入连边。这个索引可用于定位。定理级依赖和下游可用性须另取 Lean 回执。

[issue]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/31
[claim]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/31#issuecomment-7959758049
[notes]: https://github.com/murongyunye/arithmetic-tensor-geometry/blob/30e8ff738b1bfd32bdf47d3910781acf6f38fa15/%E7%AE%97%E6%9C%AF%E5%BC%A0%E9%87%8F%E5%87%A0%E4%BD%95.pdf
[notesreadme]: https://github.com/murongyunye/arithmetic-tensor-geometry/blob/30e8ff738b1bfd32bdf47d3910781acf6f38fa15/README.md
[original]: https://github.com/openai/math/tree/0a7d702ba75db81ba09de7600adeefcd637588c1/preprints/Arithmetic-tensor-geometry-December-11-2026
[olicense]: https://github.com/openai/math/blob/0a7d702ba75db81ba09de7600adeefcd637588c1/LICENSE
[shared]: https://github.com/openai/math/blob/0a7d702ba75db81ba09de7600adeefcd637588c1/preprints/Arithmetic-tensor-geometry-December-11-2026/build/main.tex#L166-L186
[cut]: https://github.com/openai/math/blob/0a7d702ba75db81ba09de7600adeefcd637588c1/preprints/Arithmetic-tensor-geometry-December-11-2026/build/main.tex#L432-L455
[dual]: https://github.com/openai/math/blob/0a7d702ba75db81ba09de7600adeefcd637588c1/preprints/Arithmetic-tensor-geometry-December-11-2026/build/main.tex#L234-L267
[robust]: https://github.com/openai/math/blob/0a7d702ba75db81ba09de7600adeefcd637588c1/preprints/Arithmetic-tensor-geometry-December-11-2026/build/main.tex#L457-L519
[lean]: https://github.com/murongyunye/goldbach-atg/tree/74a700e63781b4368f17f884ac9e849b5e3b043a
[glicense]: https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/LICENSE
[alpha]: https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/GoldbachATG/AlphaLeakage.lean#L9-L52
[forward]: https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/GoldbachATG/ForwardReduction.lean#L39-L73
[s5]: https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/ATGMain/L1_Input.lean#L24-L78
[guard]: https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/ATGMain/L9_RefutedBoundaries.lean#L20-L47
[comment]: https://github.com/murongyunye/goldbach-atg/issues/2#issuecomment-7918036536
[host]: https://github.com/murongyunye/goldbach-atg-host/tree/05180a3fa8a3df771e48f573b3764c8dc259c0fc
[cache]: https://github.com/murongyunye/goldbach-atg-host/blob/05180a3fa8a3df771e48f573b3764c8dc259c0fc/lean-engine.js#L159
[edges]: https://github.com/murongyunye/goldbach-atg-host/blob/05180a3fa8a3df771e48f573b3764c8dc259c0fc/lean-engine.js#L190-L224

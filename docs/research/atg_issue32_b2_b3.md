# B2 / B3 · 平方移位上界和单边归约的反例

[Issue #32][issue] 的公开回归样例，考察 von Mangoldt 权重中高次素数幂的贡献。B2 给出一个同余类上的初等上界。B3 检查从缺陷量与平方移位和之间的两侧界删去一侧后，哪个推理方向仍然成立。

## 离线复算

在仓库根目录运行，仅需 Python 3.10+ 标准库。

~~~sh
python -B -m research.atg_issue32_b2_b3
python -B -m unittest discover -s tests -p test_atg_issue32_b2_b3.py -v
~~~

## B2 · 正例

取自然对数。对素数 $q$ 和整数 $a\ge1$，令 $\Lambda(q^a)=\log q$。其余非负整数权重为零，包括 $0$ 和 $1$。按题面遍历所有满足 $p^2\le n$ 的素数 $p$，不另加互素筛选。对正整数 $n\equiv4\pmod6$，要核对

$$
T(n)=\sum_{\substack{p^2\le n\\p\text{ prime}}}\log p\,\Lambda(n-p^2)
\le B(n)=(\log n)^2+\log 3\,\log n.
$$

1. 若 $p=3$，仅在 $n\ge9$ 时入和。此项至多 $\log 3\,\log n$，补数可以有别的素数底。
2. 若 $p^2=n$，保留端点，贡献为零。例如 $n=4$ 时唯一一项为 $p=2$。
3. 其余项中 $p^2\equiv n\equiv1\pmod3$，正补数被 3 整除。若权重非零，必有 $n-p^2=3^a$。每个指数至多对应一个正素数 $p$，指数个数至多 $\lfloor\log n/\log 3\rfloor$。每项至多 $\tfrac12\log n\,\log 3$。

合并得 $T(n)\le\tfrac12(\log n)^2+\log 3\,\log n\le B(n)$。该推导覆盖整个指定同余类。

### 数值基准

脚本先列出所有素数幂的底数，再按定义逐项求和。它没有预先排除底数异于 3 的项。单测对 $4,10,\ldots,10000$ 的 **1,667** 个样本检查 $T(n)>B(n)+10^{-12}$ 的次数，应为 **0**。最大 $T/B$ 约为 **0.4028449057334495**，出现在 **$n=52$**。命令行显示到小数点后九位。

| $p$ | $52-p^2$ | 脚本记录的底数 | 对 $T(52)$ 的贡献 |
| --- | --- | --- | --- |
| 2 | 48 | 0 | 0 |
| 3 | 43 | 43 | $\log 3\,\log 43$ |
| 5 | 27 | 3 | $\log 5\,\log 3$ |
| 7 | 3 | 3 | $\log 7\,\log 3$ |

底数 0 标记零权重。特别地，$\Lambda(27)=\log 3$。据此 $T(52)=\log 3\,(\log 43+\log 5+\log 7)\approx8.038049738$，$B(52)\approx19.953211828$。另检查 $n=10,p=3$ 时补数 1 的零权重。有限浮点检查仅用于回归。

## B3 · 删去上界后仍判等价，应拒绝

沿同一偶数子序列令 $n\to\infty$，记 $S=\sqrt n\log n$、$L=(\log n)^2$、$E=4(n^{1/3}+2)L$。把题面中关于缺陷量 $D$ 的两侧界作为**待核前提**。

$$
T-L\le D\le2T+E.
$$

由于 $L/S=\log n/\sqrt n\to0$ 且 $E/S=4(n^{-1/6}+2n^{-1/2})\log n\to0$，可逐向检查所用前提。

| 推理方向 | 需要的界 | 删去上界后的判定 |
| --- | --- | --- |
| $D=o(S)\Rightarrow T=o(S)$ | 由下界得 $0\le T\le D+L$ | 保留 |
| $T=o(S)\Rightarrow D=o(S)$ | 两侧合用才有 $-L\le D\le 2T+E$ | 拒绝，缺 $D\le2T+E$ |

**反例序列**　令 $T_{\ast}(n)=0$、$D_{\ast}(n)=S(n)$。此时 $T_{\ast}-L\le D_{\ast}$ 恒成立，但 $T_{\ast}/S=0$ 而 $D_{\ast}/S=1$。脚本取 $n=2^{60}$ 展示保留的下界成立、被删的上界失败。序列反驳的是单凭下界推出等价的逻辑，未对真实算术函数给出反例。

**仍缺的输入**　即使恢复两侧界，也要控制其余目标偶数上的 $T$，并在相同互素口径下独立证明 Mangoldt 对质量 $P(n)\ge cS(n)$，其中 $c>0$ 固定，对所有充分大偶数逐点成立。要覆盖所有偶数 $n\ge4$，还需核对阈值以下的有限区间。不能据此报告强哥德巴赫猜想已闭合。

## 固定来源与验证边界

上游固定为 [murongyunye/goldbach-atg][atg] 的 `74a700e63781b4368f17f884ac9e849b5e3b043a`。

| 状态 | 范围 |
| --- | --- |
| 已核实 | 上述 B2 有限回归与 B3 抽象序列。[公开缺陷定义][defect] 是两个有序卷积的差，未显式加互素筛选。[公开粗界][bound] 除以 $S$ 后为 $4\log n$，不能据此推出小量。 |
| 未核实 | 题面 $D$ 的互素条件、端点、适用阈值与两侧界原证明。不可直接将公开卷积及其缺陷等同于 $P,D$。第十六轮联合筛不在本例内。 |
| 缺失本地 Lean 回执 | **L20/L21 及题面注明未推送的本地结果均缺失可复验回执**。[公开目录][modules]和[导入清单][imports]不能证明其内容或验证状态。未运行 Lean 编译、下游 import、公理或常量依赖检查。 |

[issue]: https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/32
[atg]: https://github.com/murongyunye/goldbach-atg/tree/74a700e63781b4368f17f884ac9e849b5e3b043a
[defect]: https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/S5/PrimePowerFilter.lean#L128-L145
[bound]: https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/GoldbachATG/EvenPointwise.lean#L108-L112
[modules]: https://github.com/murongyunye/goldbach-atg/tree/74a700e63781b4368f17f884ac9e849b5e3b043a/ATGMain
[imports]: https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/ATGMain.lean#L8-L23

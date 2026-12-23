# A3 · 从“半素数泄漏”定位 alpha_rank_split

[Issue #31](https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/31) 的公开回归样例。中文别名由本例提供。[Signature Atlas](../M1_SIGNATURE_ATLAS.md) 负责定位，正性缺口需结合原声明复核。

## 离线复算

从仓库根目录运行，仅需 Python 3.10+ 标准库。首条命令展示固定目标和计数，第二条运行本例单测。

~~~sh
python -B -m research.atg_issue31_a3 "半素数泄漏"
python -B -m unittest discover -s tests -p test_atg_issue31_a3.py -v
~~~

预期定位到 [`GoldbachATG.alpha_rank_split` 第 26–28 行][decl]。默认输出 `source: not checked | Atlas: not checked | Lean: pending A2`。离线单测使用手写的 Atlas 响应样本检查字段，缺失、重复、截断或版本不符均应拒绝。

| 固定项 | 值 |
| --- | --- |
| murongyunye/goldbach-atg | `74a700e63781b4368f17f884ac9e849b5e3b043a` |
| 文件与声明起始行 | `GoldbachATG/AlphaLeakage.lean:26` |
| [原文件][raw]的 SHA-256（含换行） | `9cfbec42066b23bd5d9bfeeec87a32b51ad36b083d10b8c1b499326358100923` |
| 样例槽位和查询词 | `atg-74a700e`，`alpha_rank_split` |

### 为什么 4 个见证只计 3 行

[源码定义][rows]中 `k,d,n` 为自然数。对每个素数 `p ≤ n`，若存在 `n = p + r·q`，其中 `q` 为素数，`r = 1` 或为素数，且 `r^k ≤ q^d`，就把 `p` 计入候选集。下面固定 `(k,d,n) = (1,2,8)`。

| 首素数 p | 合格的 (r,q) | 行的归属 |
| --- | --- | --- |
| 2 | (2,3)、(3,2) | 同一泄漏行，两种因子顺序 |
| 3 | (1,5) | 素数对 (3,5) |
| 5 | (1,3) | 素数对 (5,3) |

脚本按 `p` 去重，得到 `A=[2, 3, 5] prime=[3, 5] L=[2]`。两个有序素数对保留各自的首坐标。记候选行数为 A、泄漏行数为 L、[有理数域上的展平秩][rank]为 R。源码给出 A = R + L，本例的行数为 3 = 2 + 1。脚本只枚举行，没有计算矩阵秩。分解声明本身无需偶性或 S5 实例。

## 两条应拒绝的结论

| 给定的证据 | 错误结论 | 复核时应指出的缺口 |
| --- | --- | --- |
| A = R + L 和[秩与表示数的等价式][forward] | 改写成秩已自动降难或证明正性 | 恒等式仍容许 A = L、R = 0。需要独立的逐点正秩下界。例如在相同计数口径下证明 A ≥ B > U ≥ L。若用筛权，还要保证两侧同权并排查循环。 |
| [`ATGMain.strongGoldbach_of_S5Input`][s5] 只有 `S5Input → StrongGoldbach` | 没有输入也能报告闭合 | 缺 `ATGMain.S5Input` 实例。若走 `forward` 路线，须对每个偶数 n ≥ 4 给出 `ForwardInput n` 的 `input`、`hinput` 和非循环的 `bridge`。[均值与循环前提的边界][guard]也要独立核查。 |

[Atlas 假设标签](../../rust/crates/pm-atlas/src/scope.rs#L14-L47) 未覆盖 `S5Input`。不能用空标签或 `unconditional` 字段替代上述核查。

### 可执行的前提检查

[`unmet_obligations`](../../research/atg_issue31_a3.py) 按路线返回未满足的义务列表。命令行在秩路线中假设已给出分解式。小例子的行数不会自动充当独立的界。

| 路线 | 给定前提 | 返回列表 |
| --- | --- | --- |
| `s5` | 仅有条件归约 | `["ATGMain.S5Input"]` |
| `s5` | 另给 `has_s5_input=True` | `[]` |
| `rank` | 仅有 `has_rank_split=True` | `["independent pointwise A >= B > U >= L"]` |
| `rank` | 另给 `independent_bounds=(2, 1)` | `[]` |

~~~sh
python -B -m research.atg_issue31_a3 --has-s5-input
python -B -m research.atg_issue31_a3 --independent-bounds 2 1
python -B -m research.atg_issue31_a3 --independent-bounds 2 2
~~~

第一条只清空 S5 路线的列表。第二条假定同一点、同一计数口径下有独立的 `A ≥ 2` 和 `L ≤ 1`，脚本比较 `2 > 1`，只清空秩路线的列表。第三条两界相等，仍允许 `R = 0`。若函数调用未给分解式，列表还会列出 `A = R + L`。

空列表仅表示该路线所列前提已按输入给齐。实例的有效性、界的来源与独立性仍需复核。所有组合都保留 `Lean: pending A2`。

## 可选的来源与命中核对

把[固定原文件][raw]按原始字节保存为 `src/GoldbachATG/AlphaLeakage.lean`。若只有原文件，下面第一条命令即可核对 SHA-256。已有 `pm-atlas` 的环境可用只含该文件的 `src/` 继续复现。查询输出按 UTF-8 保存，`--atlas` 接收[查询响应](../../rust/crates/pm-atlas/src/index.rs#L141-L147)，不接收索引本身。

~~~sh
python -B -m research.atg_issue31_a3 --source src/GoldbachATG/AlphaLeakage.lean
pm-atlas index --root atg-74a700e=./src --threads 1 --out atlas.json
pm-atlas query --atlas atlas.json --slot atg-74a700e --query alpha_rank_split > hits.json
python -B -m research.atg_issue31_a3 --source src/GoldbachATG/AlphaLeakage.lean --atlas hits.json
~~~

仅当原文件散列匹配、完整响应中该槽位和限定名唯一且路径、行号、种类与文件散列一致时，末条命令才显示 `source: matched | Atlas: matched`。本次只跑新增 Python 单测，未运行真实 Atlas 查询。

**Lean 回执待 A2。** 原声明按固定源码静态收录。缺少本地编译、下游 import、`#print axioms` 和常量依赖闭包回执。模块 import 边仅供导航。

[decl]: https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/GoldbachATG/AlphaLeakage.lean#L26-L28
[raw]: https://raw.githubusercontent.com/murongyunye/goldbach-atg/74a700e63781b4368f17f884ac9e849b5e3b043a/GoldbachATG/AlphaLeakage.lean
[rows]: https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/GoldbachATG/AlphaLeakage.lean#L9-L52
[rank]: https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/GoldbachATG/DivisibleRank.lean#L152-L158
[forward]: https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/GoldbachATG/ForwardReduction.lean#L39-L73
[s5]: https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/ATGMain/L1_Input.lean#L24-L78
[guard]: https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/ATGMain/L9_RefutedBoundaries.lean#L20-L47

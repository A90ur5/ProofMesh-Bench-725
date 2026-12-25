# A2 · 半素数泄漏的静态声明与 Tier-2 提取目标

[Issue #31 的静态接入部分](https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/31#issuecomment-7998285532)。从 [A3 的首素数去重样例](atg_issue31_a3.md) 出发，定位 10 条待提取定理、8 个输入构造器和 3 条反例边界。**仅核对公开源码，Lean 待验**。没有取得 S5 输入实例，未写入 KB。

## 离线复核

在仓库根目录使用 Python 3.10+ 标准库。无参数时仅打印固定清单，`source_status=not_checked`。脚本不访问网络，不调用 Lean。

~~~sh
python -B -X utf8 -m research.atg_issue31_a2
python -B -X utf8 -m unittest discover -s tests -p "test_atg_issue31_a2.py" -v
python -B -X utf8 -m research.atg_issue31_a2 --emit-lean
~~~

[固定快照](https://github.com/murongyunye/goldbach-atg/tree/74a700e63781b4368f17f884ac9e849b5e3b043a) 为 murongyunye/goldbach-atg 的 `74a700e63781b4368f17f884ac9e849b5e3b043a`。若需核对源码，按输出中 `files` 的 12 个相对路径，在独立的 `ATG_SRC` 目录中保存对应版本的原始字节。用相对路径替换下面的 `<path>` 即可定位原文件。保留目录结构和原换行，无须其余源码或依赖。

~~~text
https://raw.githubusercontent.com/murongyunye/goldbach-atg/74a700e63781b4368f17f884ac9e849b5e3b043a/<path>
~~~

~~~sh
python -B -X utf8 -m research.atg_issue31_a2 --source-root ATG_SRC
~~~

| 核对项 | 本次结果与边界 |
| --- | --- |
| [lean-toolchain](https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/lean-toolchain)、[lakefile.toml](https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/lakefile.toml)、[lake-manifest.json](https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/lake-manifest.json) | 文件指定 Lean `v4.37.0`，Mathlib 请求版本与解析版本同为 `435c53e99f12b8534ea80b5ca0248dc4d373ab29`。未核实已安装环境。 |
| [固定 SHA-256、模块和行号](../../research/atg_issue31_a2.py) | 3 个版本文件及 9 个 Lean 文件合计 91,386 字节，12 项原始字节匹配。文件缺失、散列不符或索引与声明不符时命令失败。 |
| 声明文本 | 实测 `source_status=matched`，10 个定理与 8 个构造器均返回 `source_header`。行号从 1 开始，含首尾。按固定区间摘取，保留源码中的局部名字、记号和可能的证明起始符。 |
| Lean 证据 | 两种模式均为 `lean_status=not_run`。缺失可复验的编译、精确类型、公理、常量依赖和下游消费回执。A3 的 `atg-74a700e` 只用于检索。 |

## 从分解式到显式前提

[AlphaLeakage 第 26–28 行](https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/GoldbachATG/AlphaLeakage.lean#L26-L28) 给出按首素数去重的候选行数等于有理展平秩加泄漏行数。[DivisibleRank 第 154–155 行](https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/GoldbachATG/DivisibleRank.lean#L154-L155) 将秩改写为表示数。两式仍容许秩为零。

[ForwardReduction](https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/GoldbachATG/ForwardReduction.lean#L40-L91) 的四个目标分别处理计数与秩的正性等价、给定输入时的计数正性、表示存在性及全称秩条件。[L0](https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/ATGMain/L0_Foundation.lean#L18-L20) 公开相关别名。[L1 第 76 行](https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/ATGMain/L1_Input.lean#L76) 只给出 `S5Input → StrongGoldbach`。

[L1 的八个构造器](https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/ATGMain/L1_Input.lean#L26-L71) 是八种可选入口。选一条时仍需提供该行全部参数。下表的逐点范围为每个偶数 n ≥ 4，尾界另列端点。

| 构造器及行号 | 调用方须提供的内容 |
| --- | --- |
| `forward` 28 | 逐点的 `ForwardInput n`，含命题 `input`、证据 `hinput`、导出正秩的 `bridge`。另审输入与桥是否循环。 |
| `roughParity` 30–35 | 逐点的 Liouville 和加两倍三因子行数，严格小于窗口大小。 |
| `roughWeighted` 37–41 | 逐点的带符号权和严格为正。 |
| `siftedExcess` 43–49 | 每一点存在同一组 k、B 同时满足成本控制和严格正余量。 |
| `analyticEventually` 51–54 | 渐近输入 h、与 h 配套的有限验证、h.GRH 和 h.spectral。 |
| `arcEndpoint` 56–61 | 弧分解、N ≤ 40004、c > 0、同参数下的主弧下界和余弧节省，以及 4 至 40002 的偶数验证。 |
| `tail66` 63–65 | 每个偶数 n > 40002 满足 `ArcFold.tail n > −1082n/30000`。 |
| `eventualTail66` 67–71 | N₀ > 40002，偶数 n ≥ N₀ 满足同一严格尾界，另验 4 ≤ n < N₀ 的全部偶数。 |

## L9 应提取哪条定理

[仓内提取器](../../kb/scripts/extract_signature_triple.lean) 要求实际定义模块和请求模块一致，且根声明必须是定理。`S5Input` 是归纳类型，`ForwardInput` 是结构，[L9 第 21–29 行](https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/ATGMain/L9_RefutedBoundaries.lean#L21-L29) 是三个 `abbrev`。直接提交这些名字会选错提取根。

| L9 别名 | 定义模块及原定理 | 不能用来闭合 S5 的原因 |
| --- | --- | --- |
| `ATGMain.s5MeanBoundary` | [S5.LocalMoments 250–253](https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/S5/LocalMoments.lean#L250-L253) · `S5CorrMoment.mean_forces_not_all_target_exceptions` | 在非空窗口和均值条件下，只排除全体异常，仍容许个别异常。 |
| `ATGMain.s5OutsideRankBoundary` | [S5.WindowSieve 184–187](https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/S5/WindowSieve.lean#L184-L187) · `GoldbachATG.S5ReviewWindow.globalRank_pos_of_outside_lt_fourCount` | 左侧是非负计数的四倍，严格小于表示数的四倍已经要求表示数为正。 |
| `ATGMain.s5RetainedRowsBoundary` | [S5.Leakage 575–577](https://github.com/murongyunye/goldbach-atg/blob/74a700e63781b4368f17f884ac9e849b5e3b043a/S5/Leakage.lean#L575-L577) · `retainedRows_eq_goldbachIndexSet_of_cut` | 当 `z^(k+d) > n^d`，保留行集就是目标行集。以其非空为输入会循环。根命名空间的提取名省去 `_root_.`。 |

## 留给固定工具链的复核

1. 在已预编译、可信且版本匹配的独立环境中，逐条使用 JSON 的 `targets[].module` 和 `root`。示例命令为 `lean --run /path/to/725/kb/scripts/extract_signature_triple.lean GoldbachATG.AlphaLeakage GoldbachATG.alpha_rank_split`。记录实际工具链、依赖版本、命令与退出码，禁止跨版本导入。
2. 保留原始 `type_pretty`、`type_constants`、`dependencies` 和 `axioms`，核对隐式参数、假设和证明依赖。[Tier-2 审计](../../research/amplifier/tier2_audit.py) 的 `closure_sha256` 只摘要排序后的依赖名。逐项审查 `unexpected_axioms`、`conditional_hits` 和显式前提，空命中不能解除 S5 义务。
3. 将 `--emit-lean` 输出按 UTF-8 保存为独立模块 `ATGCheck31.lean`。示例拟查 10 个原定理的公理，只为两条提供实际调用代码。编译后对 `ATGCheck31.consumeSplit` 和 `ATGCheck31.consumeS5` 再提取，分别确认依赖闭包中含有 `GoldbachATG.alpha_rank_split` 和 `ATGMain.strongGoldbach_of_S5Input`，后者仍要求 `h : ATGMain.S5Input`。仅导入模块或打印名字不足以确认消费。其余八条若要升级也须另补消费回执及独立人工复核。

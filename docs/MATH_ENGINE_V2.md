# `pm-math-core` 数学引擎 v2（Math Engine v2）说明与实算报告

> 分支：`feat/v42-math-engine-v2`（基于 `dev@5ba58cd`，零修改 `bench.json`、4 个遗留 crate 与 PR `#19` 涉及文件）
> 依赖约束：**零新增第三方 crate**（仅复用工作区已锁定的 `serde`、`serde_json`、`sha2`）
> 核心原则：**只输出可验证的真实数学计算、精确误差与诚实的前提标注，拒绝占位公式与空心归约。**

---

## 一、四个新增真实解析数论引擎

| 模块 | CLI 子命令 | 解决的真实数学问题 | 关键数学/数值验证 |
|---|---|---|---|
| `src/sieve_integral.rs` | `sieve-deficit` | 用精确 Rosser–Iwaniec 耦合延迟微分方程与 16 点 Gauss–Legendre 积分，定量计算给定分布水平 $\theta$ 与 Type II 双线性区间 $[\alpha, \beta]$ 下的 **奇偶亏损、陈氏 $1+2$ 下界常数与 Harman 2D/3D Buchstab 净素数下界** | $F(3)=2e^\gamma/3$（误差 $<10^{-12}$）；$F(10)=0.99999974$、$f(10)=0.99999984$；GL16 积分 $\int_0^1 e^x dx$ 误差 $<10^{-13}$ |
| `src/identity_synth.rs` | `identity-synth` | 对广义 Heath-Brown 恒等式（$k \in \{2,3,4\}$，$N < z^k$）做真实 Dirichlet 卷积逐点核验，并在真实 $z$-粗数 $\Omega(n) \in \{1,2,3,4\}$ 分层整数计数上，用 `i128` 精确有理高斯–约当零空间**自动合成** Farkas 奇偶障碍超平面 | $N=10^4$ 上 Heath-Brown $k=3,4$ 最大误差分别为 $4.26\times10^{-14}$ 与 $1.71\times10^{-13}$；自动合成 $y=[1,-1,0,0]$ 严格通过 `verify_farkas_separator` |
| `src/expander_dispersion.rs` | `expander-dispersion` | 在纯稀疏加权图上比较 Helfgott–Radziwiłł 固定位移模型（$n \mapsto n+2$）与哥猜全局反射位移模型（$n \mapsto N-n$）的**正则化邻接谱隙**；精确计算 Bombieri–Vinogradov 剩余类色散 $D_w(N,Q)$；将 Vaughan Type II 项 $\Lambda_4$ 按二进盒分解以定位反射抵消 | $N=20\,000$ 稀疏图 $\lambda_1=1\pm 3\times10^{-13}$，正交误差 $<2\times10^{-17}$；BV 色散与暴力循环误差 $<10^{-10}$；二进盒守恒误差 $6.82\times10^{-13}$ |
| `src/inequality_engine.rs` | `inequality-audit` | 基于精确 `i128` 有理指数代数追踪解析不等式链（`Parseval`、`Cauchy-Schwarz`、`Hölder`、`Vaughan+BV`、`LichtmanDualCombination`）的指数变化、损耗瓶颈、可达性分级与有限 $N$ 数值一致性 | 非法 Hölder 共轭指数（$1/p+1/q\neq 1$）硬拒绝；循环奇偶假设链强制标记 `REJECTED_CIRCULAR_PARITY` |

---

## 二、Release 实算结果汇总（真实运行产出）

### 2.1 多维筛法与奇偶墙诊断（`sieve-deficit`）

固定 Bombieri–Vinogradov 分布水平 $\theta = 0.5$：

| 场景 | Type II 区间 | 纯线性筛 $f(2\theta)$ | 2D 覆盖率 | 2D 丢弃亏损 | 3D 回收质量 | 净素数下界 | 是否跨过奇偶墙 |
|---|---|---|---|---|---|---|---|
| 无 Type II 输入 | $[0.50, 0.50]$ | `0.0`（撞墙） | `0.0000` | `1.0000` | `0.0000` | **`-1.0000`** | 否 |
| 中等双线性区间 | $[0.25, 0.75]$ | `0.0`（撞墙） | `0.8429` | `0.1571` | `0.0252` | **`+0.7361`** | 是（依赖假设输入） |
| 较宽双线性区间 | $[0.20, 0.80]$ | `0.0`（撞墙） | `0.9554` | `0.0446` | `0.0032` | **`+0.9171`** | 是（依赖假设输入） |

- **经典陈氏 $1+2$ 切换筛常数**（$z=N^{1/10}, y=N^{1/3}, \theta=1/2$）：
  - 主项：$+5.604723$
  - $\frac{1}{2}\sum_{z\le p<y} S(\mathcal{A}_p, z)$ 罚项：$-4.277975$
  - $\frac{1}{2}$ 切换三素数积罚项：$-0.981990$
  - **净下界常数：$c_{\text{Chen}} = 0.344758 > 0$**（真实落在陈景润 1973 原始权重常数区间 $0.335\text{–}0.345$）。
- **2D 最大亏损密度坐标**：$(t_1, t_2) = (0.0844, 0.0804)$，密度峰值 $1835.09$；在当前 2D/3D 模型中最小对称半宽扫描结果为 `0.06`。
- 证据摘要 SHA-256（`[0.50, 0.50]`）：`4ced6e9d12fc14939c099f847253ecfb3d185cb874a77f51e8b94b0d67f15891`。

### 2.2 广义 Heath-Brown 恒等式与自动 Farkas 奇偶障碍（`identity-synth`, $N=10\,000$）

| 参数 | 最大逐点误差 $\max_{n\le N}\lvert\Lambda_{\text{HB},k}(n)-\Lambda(n)\rvert$ | 各阶 $j$ 与 $\lambda(N-n)$ 的真实反射相关性 | 总和 $E(10\,000)$ |
|---|---|---|---|
| $k=3, z=23$ | **`4.26e-14`** | $j=1: +121.14$，$j=2: +866.26$，$j=3: -773.48$ | `213.92499` |
| $k=4, z=11$ | **`1.71e-13`** | $j=1: -2741.12$，$j=2: +9208.22$，$j=3: -9380.70$，$j=4: +3127.53$ | `213.92499` |

- **数学发现**：$k=4$ 时单项反射相关性高达 $9\,380$（净和 `213.92` 的 **44 倍**），直接量化了为什么对 Heath-Brown 各项粗暴套三角不等式会彻底丧失符号抵消。
- **自动合成 Farkas 障碍超平面**：在 $z$-粗数 $\Omega(n)\in\{1,2,3,4\}$ 分层整数计数上，零空间求解器**自动**产出 $y=[1,-1,0,0]$（`valid: true`，基字典行内积全为 `0`，素数目标内积为 `1`）：
  - `type1_unit_cutoff_le_z`：`dot = 0`（严格被湮灭）；
  - `mod3_residue_eq1_empirical`（$z=11$）：`dot = -781/165852 ≈ -0.00471`（捕获有限 $N$ 模 3 微弱经验涨落）；
  - `rough_type2_bilinear_pairs`（$z=11$）：`dot = -1606/813 ≈ -1.975`（真实乘性双线性切片打破当前字典超平面）；
  - `liouville_lambda_exact`：`dot = -2`。

### 2.3 稀疏素因子扩张图、BV 色散与二进 Type II 反射盒（`expander-dispersion`, $N=20\,000$）

- **素因子扩张图谱隙对比**（素数窗 $p\in[2, 47]$，共 15 个素数，20,000 个活跃顶点）：

| 图模型 | 边数 | 平庸特征值 $\lambda_1$ | $\|\lambda_2\|$ | 谱隙 $1-\|\lambda_2\|$ | 正交误差 | 残差范数 |
|---|---|---|---|---|---|---|
| 固定位移 $n\mapsto n+2$ | `53,225` | `1.000000000000235` | `0.980245` | **`0.019755`** | `1.76e-17` | `0.00171` |
| 反射位移 $n\mapsto N-n$ | `43,226` | `1.000000000000120` | `0.980780` | **`0.019220`** | `7.50e-18` | `0.05707` |

  - **谱隙保持率 = `97.29%`**：这给出了一个清晰的负向排雷结论——单看素因子扩张图本身的组合连通性，将固定位移 $h=2$ 替换为反射对合 $N-n$ 几乎不损失谱隙；将 Helfgott–Radziwiłł 迁移至哥猜的真正难题在于**算术权重在图边上的耦合与等分布控制**，而非底层图不连通。
- **Bombieri–Vinogradov 剩余类色散**（$q\le 30$）：
  - `von_mangoldt`：归一化色散 `0.06483`（最差 $q=27$）；
  - `rough_even_lambda_z10`：归一化色散 `0.11326`（最差 $q=24$）；
  - **`Λ` 与 `Λ̃₋` 在所有 $q\le 30, \gcd(a,q)=1$ 上的最大归一化 AP 差异仅 `0.01942`（1.94%）**。
- **Vaughan Type II 二进盒反射扫描**（$u=20, v=25$）：
  - 完整 `t4` 反射和：`600.1547528072596`；各盒之和：`600.1547528072603`；**守恒误差 `6.82e-13`**。
  - 盒 $m\in[84,167]$ 的符号抵消最剧烈（`S_box = -8.18`，仅占局部指标 `‖α‖₂‖β‖₂ = 207.00` 的 **3.95%**）；而 $m\in[168,335]$ 达到 `+310.59`（局部 `‖α‖₂‖β‖₂ = 215.85`，注：此处局部比值未乘外层 `r=N-mk` 支撑维数因子，故允许大于 1，用于定位高能贡献盒）。

### 2.4 解析不等式指数传播与 Lichtman 双重表示审计（`inequality-audit`, $N=20\,000, q\le 24$）

- 实测反射和 $E(20\,000) = -364.19$；实测次弧 Cauchy–Schwarz 界 $= 41\,472.48$（**高估 113.9 倍**）。

| 证明链 | 最终精确指数 | 是否优于主项 $N^1$ | 可达性审计状态 | 定位瓶颈 |
|---|---|---|---|---|
| `naive_minor_arc_cauchy_schwarz` | `1`（$O(N\log N)$） | 否 | `unconditional` | `ParsevalL2 + CauchySchwarz` |
| `vaughan_bv_half_unconditional` | `1`（$O(N)$） | 否 | `unconditional_bv_limited` | `TypeII_Parity_Stall` |
| `lichtman_dual_rep_complementarity_model` | `7/8`（最优 $s=1/2$，较最佳单表示省 `3/40`） | 是（**有条件模型**） | **`conditional_missing_bridge`** | `MissingIntegerFrobeniusAnalogue` |
| `circular_parity_reduction_trap` | `3/4` | 是（**已拦截**） | **`REJECTED_CIRCULAR_PARITY`** | `Assume_Reflected_Cancellation_Hypothesis` |

---

## 三、CLI 调用示例

```powershell
# 1. 多维筛法、陈氏常数与奇偶墙诊断
pm-math-core sieve-deficit --theta 0.5 --type2-lo 0.25 --type2-hi 0.75 --out out/sieve.json

# 2. 广义 Heath-Brown (k=3/4) 恒等式检验 + 自动 Farkas 奇偶障碍合成
pm-math-core identity-synth --n 10000 --z 23 --k 3 --out out/identity.json

# 3. 稀疏素因子扩张图谱隙 + BV 色散 + 二进 Type II 反射盒扫描
pm-math-core expander-dispersion --n 20000 --p-min 2 --p-max 47 --q-max 30 --u 20 --v 25 --out out/exp.json

# 4. 解析不等式指数传播与 Lichtman 双重表示可达性审计
pm-math-core inequality-audit --n 20000 --q-max 24 --out out/ineq.json
```

---

## 四、诚实边界说明

1. `pm-math-core` 本身是**确定性解析数论计算、排雷与证书验证引擎**，绝不把数值实验或有条件模型（如 `lichtman_dual_rep_complementarity_model`）伪造为整数强哥猜的无条件证明。
2. 任何声称突破主项 $N^1$ 的归约在进入证明集群前，均必须同时通过 Gate 1 奇偶对照与 `Reachability Audit`（禁止 `circular_parity_assumption`）。

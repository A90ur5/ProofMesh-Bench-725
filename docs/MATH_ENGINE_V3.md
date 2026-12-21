# `pm-math-core` 数学引擎 v3（Math Engine v3）说明与实算报告

> 分支：`feat/v42-math-engine-v3-discovery-and-largesieve`（堆叠于 PR `#21` 之上；**零修改 `bench.json`、4 个遗留 crate 与 PR `#19` 涉及文件**）
> 依赖约束：**零新增第三方 crate**

---

## 一、本轮新增的两大解析数论引擎

### 1.1 `operator_discovery.rs`（`operator-discovery`）
**自主算子文法扩展 + 无硬编码恒等式自动重发现 + 两轮 Farkas 障碍驱动闭环（CEGIS）**

- **无硬编码系数自动重发现**（正规方程高斯消元求解 + 全区间逐点残差验证，`N=4,000, z=17, u=15, v=20`）：
  - `vaughan_four_term`：自动解出精确整数系数 **`[1, 1, -1, 1]`**，最大逐点残差 **`3.55e-15`**；
  - `heath_brown_k3`：自动解出精确整数系数 **`[3, -3, 1]`**，最大逐点残差 **`2.84e-14`**。
- **文法生成与指纹去重**：`8` 个原始算子 → 去重为 **`7`** 个（自动剔除 `rough_unit_dup_alias`）。
- **两轮障碍驱动闭环（真实 `z=17`-粗数 $\Omega(n)$ 计数：`[543, 176, 0, 0]`）**：
  - Round 0 精确 `i128` 有理零空间维数 = **`2`**，自动分离超平面 `y₀ = [1, -1, 0, 0]`；
  - `rough_unit_type1`、`small_factor_blind_c7` → **`blocked_by_round0_farkas`**（`dot = 0`）；
  - `mod5_twist_goodhart_decoy` → **`rejected_goodhart_artifact`**（`mod5_leak = 1.000`）；
  - `rough_type2_bilinear_slice`、`rough_omega2_semiprime_ind` → **`rejected_weak_holdout_signal`**（因 $17^4 > 4\,000$，此时粗偶集合恰好等于 $\Omega=2$ 层，诚实识别无额外分离信号！）；
  - **`hb_k3_j2_conv3_term`**（$\mu_{\le z}^2 * \mathbf{1} * \log$）→ **`admitted_round1_operator`**（`train=0.0244`, `holdout=0.0275`, `mod5_leak=0.00547`, `dot = -380625863/47784000`）；
  - **Round 1 更新后零空间维数严格下降**：`2 → 1`（`obstruction_dim_reduced: true`）。

### 1.2 `large_sieve.rs`（`large-sieve`）
**Montgomery–Vaughan 加性大筛法 + 素模 Dirichlet 特征乘性大筛法**

在 `N=4,000, Q=32 (324 个 Farey 分数), q_split=8, Q_char=47 (14 个奇素数)` 上的真实计算：

| 序列 | 加性 MV 锐度比 | 小模主弧占比 | 大模次弧占比 | 乘性 MV 锐度比 | 特征 Parseval 最大相对误差 |
|---|---|---|---|---|---|
| `von_mangoldt` ($\Lambda$) | `0.5212` | `71.42%` | `28.58%` | `0.00797` | **`8.10e-16`** |
| `mobius_mu` ($\mu$) | `0.0811` | `6.05%` | **`93.95%`** | `0.04573` | **`3.53e-16`** |
| `rough_even_lambda` ($\tilde{\Lambda}_-$) | `0.3574` | `65.60%` | `34.40%` | `0.01334` | **`1.05e-15`** |
| `vaughan_type2_lambda4` ($\Lambda_4$) | `0.3509` | `28.81%` | **`71.19%`** | `0.01383` | **`6.64e-16`** |

- 关键解析观察：
  - $\mu(n)$ 的加性频谱能量 **93.95%** 集中在次弧大模；Vaughan Type II 项 $\Lambda_4$ 同样有 **71.19%** 集中在次弧；
  - 全部 14 个奇素数模的 Dirichlet 特征 Parseval 恒等式误差均在 $10^{-16}\text{–}10^{-15}$ 机器精度量级；
  - $\Lambda$ 相对 $\tilde{\Lambda}_-$ 的非主原特征总能量比值为 **`0.3720`**（粗偶对照在素模特征空间中的色散能量约为 $\Lambda$ 的 2.69 倍）。

---

## 二、Lean 4.36.0 代数套件升级（7 项定理全部零 `sorry`、零自定义公理）

`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean` 本机实编译 `LEAN_EXIT_CODE=0`：
- `vaughan_four_term_identity`：零公理
- `heath_brown_k2_identity`：零公理
- `heath_brown_k3_identity`：零公理
- **`heath_brown_k4_identity`**（新增）：仅 `[propext]`
- `selberg_farkas_obstruction`：`[propext, Quot.sound]`
- **`bilinear_breaks_obstruction`**（新增，障碍分离辅助引理：若 `dot y a_new ≠ 0`，则不存在将该候选与原基线性组合零化的非零见证向量 `y`）：零公理
- **`intDirichletRing`**（新增，具体 `Int` 实例见证公理自洽）：仅 `[propext]`

源码 SHA-256：`56a133dca0dbb0389943070035ac146d977310b2f7fd5b8cd4ee114d28526325`
编译回执 SHA-256：`23a0ad84f3acaff164ea56ec4e7f95d6c3bae9b0ed78ebd4ce0e1828ef1aab64`

---

## 三、诚实边界与独立对抗审计修复

### 3.1 数学边界说明
- 在 Heath-Brown `k=3` 生效区间 $n < z^3$（本例 `n=4000, z=17`）内，$z$-粗数不可能具有 $\Omega(n) \ge 3$（因为 $(z+1)^3 > z^3 > n$），因此统计桶 `Ω ∈ {3, 4}` 恒为空；Round 1 剩余的 `1` 维零空间 `[0, 0, -1, 1]` 落在这两个空坐标上，属于有限窗口截断效应，不代表存在新的解析障碍或无条件突破。
- `small_factor_blind_c7` 使用 `SmallFactorBlind { cutoff: z.min(7) }`，用于检验小素因子盲区对照，避免随 `z` 无界膨胀。
- Round 1 仅允许 `multiplicative_bilinear` / `heath_brown_higher` 族进入准入评估；所有数值指标均不能作为强哥猜无条件证明的公理依据。
- `HeathBrownAlgebraicKit.lean` 采用无外部 Mathlib 冷构建依赖的独立 `DirichletRing` 抽象代数层，仅验证代数恒等式、障碍线性分离辅助引理与 `Int` 具体实例自洽性，不包含解析数论误差界。

### 3.2 对抗审计已修复项（P0/P1/P2）
- **P0**：`large_sieve.rs` 与 `math_engine_v2_dispatch.py` 严格约束 `2 <= q_max <= min(256, n)`、`3 <= q_char <= min(256, n)` 及 `n == 0` 保护；`_is_strict_number` 捕获 `(OverflowError, ValueError)` 并在计算 `z**k` 前校验上界。
- **P1**：`operator_discovery.rs` 补全内层循环 `deadline.check`、全区间量化 `fingerprint_vec`（移除步长采样）、高斯消元与剖面有限值校验（`is_finite` / 幅值上限）；`math_engine_v2_dispatch.py` 加固 `\Z` + `fullmatch`、严格 `schema_version` 整数检查、未知 `resource_limits` 拒绝、子进程超时/输出字节上限、严格 JSON 解析与敏感环境变量过滤（`DATABASE_URL`、`*_API_KEY`、`*_ACCESS_KEY`、`*_PRIVATE_KEY`、`*_DATABASE_URL`）。
- **P2**：修正 `HeathBrownAlgebraicKit.lean` 文件头与 `bilinear_breaks_obstruction` 注释，避免过度宣称。

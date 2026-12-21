# `pm-math-core` 数学引擎 v4（Math Engine v4）说明与实算报告

> 分支：`feat/v42-math-engine-v4-exceptional-and-harman-opt`（堆叠于 PR `#22` 之上；**零修改 `bench.json`、4 个遗留 crate 与 PR `#19` 涉及文件**）
> 依赖约束：**零新增第三方 crate**

---

## 一、本轮新增的两大解析数论引擎

### 1.1 `exceptional_set.rs`（`exceptional-set`）
**Hardy–Littlewood 例外集 $L^2$ 方差、离散四阶矩 Parseval 校验与奇数目标 Linnik 短移位 2-幂方差分解**

在 `N=50,000, rough_z=17, linnik_k=12`（`24,999` 个偶数，`fft_size=131,072`）上的实算结果：
- 孪生素数常数部分乘积：$C_2(50\,000) = 0.6601629382$（相对基准误差 **`1.12e-6`**）；
- 离散四阶矩 Parseval 恒等式：$\frac{1}{M}\sum_k |S_\Lambda(k/M)|^4$ vs $\sum_t R_2(t)^2$ 相对误差 **`1.695e-12`**（`parseval_fourth_holds: true`，在 `131,072` 点 Radix-2 `f64` FFT 舍入容限 `< 1e-11` 内）；
- 平均相对误差 $\mathbb{E}[|R_2(2m)-M(2m)|/M(2m)] = 2.25\%$；`rough_even_lambda` 的 $L^2$ 误差方差是 $\Lambda$ 的 **`105.61` 倍**（因小素因子模偏置显著）：

| 相对误差阈值 $\delta$ | $\Lambda$ 经验例外数 / 占比 | $\Lambda$ Chebyshev 上界 | 粗偶对照 $\tilde{\Lambda}_-$ 例外数 | 粗偶 Chebyshev 上界 |
|---|---|---|---|---|
| `0.10` | `234` (`0.94%`) | `2753.33`（成立） | `20,687` | `497,510.46`（成立） |
| `0.25` | `15` (`0.06%`) | `440.53`（成立） | `13,858` | `79,601.67`（成立） |
| `0.50` | `7` (`0.03%`) | `110.13`（成立） | `6,706` | `19,900.42`（成立） |

- **Linnik 短移位 2-幂奇数窗口**（经独立审计修复奇偶退化后，改用奇数目标 $2m+1 \in (25\,000, 50\,000]$，共 `12,500` 个奇数，$k \in \{1,\dots,12\}$，`effective_power_count = 12`）：
  - 非零命中 **`28,645` 次（命中率 `19.10%`）**，首移位 $k=1$ 对角能量占比 **`8.35%`**（与均匀 `1/12 = 8.33%` 高度一致，彻底消除原偶数目标 `99.998%` 退化）；
  - `mean_r = 23.9646`（每移位均值 **`1.9970`**）、`diag_sum = 3,139,036.25`、`offdiag_sum = 7,265,769.26`、`variance_sum = 3,226,041.67`；
  - 精确方差恒等式误差 **`3.96e-8`**（`variance_identity_holds: true`）。

### 1.2 `harman_optimizer.rs`（`harman-optimize`）
**陈氏 `1+2` 切换筛严谨域优化、Harman 奇偶墙临界前沿与固定宽度非对称窗口密格扫描**

在 `theta_base=0.5, grid_steps=16, bisection_iters=16, fixed_width=0.40` 下的实算结果：
- **陈氏 `1+2` 切换筛严谨优化**（强制 $y^3 \ge N \iff v \le 3.0$，并直接在 `ChenPointSummary` 上标注 `reachability_tier`）：
  - Chen 1973 基准 `(u=10.0, v=3.0)`：**`0.344758`**（`unconditional_bv`）；
  - 优化最优 `(u=10.8867, v=3.0)`：**`0.369830`**（`unconditional_bv`，增量 **`+0.025072`**，共评估 `179` 个合法格点）。
- **Harman 奇偶墙临界 Type II 半宽前沿**（`frontier_monotone_nonincreasing: true`，注：底层 `sieve_integral.rs` 采用 `48×48` 离散网格与阶跃覆盖指示，`θ=0.52/0.54` 落于同一平台属分辨率限制）：

| $\theta$ | 可达性分级 | 临界半宽 $\delta_{\text{crit}}$ | 临界处净下界 |
|---|---|---|---|
| `0.50` | `unconditional_bv` | `0.05360` | `+0.00017` |
| `0.52` | `conditional_eh_exceeding_bv` | `0.04607` | `+0.00050` |
| `0.54` | `conditional_eh_exceeding_bv` | `0.04607` | `+0.00050` |
| `0.56` | `conditional_eh_exceeding_bv` | `0.00500` | `+0.02340` |
| `0.58` | `conditional_eh_exceeding_bv` | `0.00500` | `+0.11507` |

- **固定宽度 `0.40` 非对称窗口确定性密格扫描（`49` 个格点）**：
  - 扫描最优 `[0.02, 0.42]`（`best_net_lower = 1.0`）相对对称 `[0.30, 0.70]`（`0.5371`）差值 `+0.4629`，但已触发 **`saturates_proxy_ceiling: true`**——因底层 `sieve_integral.rs` 截断 `t_min = 0.08`，任何覆盖 `[0.16, 0.50]` 的窗口均会打满代理上限 `1.0`，该增益属截断代理饱和现象，**并非**真实筛法常数提升。

---

## 二、第二套 Lean 4.36.0 独立验证套件（5/5 零警告、零 `sorry`、零自定义公理）

`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/CircleMethodSieveKit.lean` 本机实编译 `LEAN_EXIT_CODE=0`（零警告）：
1. `variance_identity_int`（`[propext, Quot.sound]`）：有限整数平移方差精确展开；
2. `short2_finite_variance_transfer_int`（`[propext, Quot.sound]`）：`docs/research/short2_finite_variance_transfer.signature` 对应的**清分母自由标量整数代数引理**（已收紧 `0 < d`；注：**不是**绑定显式 `Finset ℕ`/`ℝ` 求和的完整形式化）；
3. `chebyshev_exceptional_set_bound`（`[propext, Classical.choice, Quot.sound]`）：离散 Markov/Chebyshev 例外集基数上界；
4. `harman_decomposition_lower_bound`（`[propext, Quot.sound]`）：轻量算术可靠性引理（未形式化 Buchstab 恒等式本身）；
5. `parity_symmetric_functional_vanishes`（`[propext, Quot.sound]`）：轻量奇偶符号抵消算术恒等式（`w * 1 + w * (-1) = 0`）。

- `source_sha256`：`b94553c95892d5f590b531983939b6206877ed3d13d15c07c0de964fdbb65c31`
- `consumer_receipt_sha256`：`a3a24c66af50ef1ad82f16e714920d293eb1e8889e7cd19b797af4cad52dffaa`

---

## 三、冷复跑回执与 `val_12` 验证集
- v3/v4 四作业冷复跑回执（审计修复后重生成）：`research/math_engine_v2/repro_receipt_v3_v4_2026-12-21.json`（4/4 比特一致，`receipt_sha256 = 7ea950e29ecbef1113642f9e162ae32027aef4925a97099fbdad850b2504fd28`）；
- KB `draft` 数据分片：`kb/entries/auto_data.d/2026-12-21-306d09b9-math-engine-v3-v4-repro.json`；
- 新增冻结验证集：`research/ab_benchmark/benchmarks/val_12.json`（12 题：4 `strict_error` / 4 `missing_input` / 4 `valid_local`，与 12-19 种子及 `pilot_6.json` 零重叠；当前仅含 `oracle_smoke` 评分自检，尚无真实模型对照实跑分）。

## 四、独立对抗审计修复清单（无 P0，4 P1 + 5 P2 全部闭环）
- **P1-1**：`exceptional_set.rs` 修复 Linnik 偶数目标奇偶退化，改为奇数目标 `2m+1` + `k ≥ 1`，新增命中率与首移位占比守卫。
- **P1-2**：`circle-method-sieve-meta.json` 移除补零 `commit_sha`，对齐 `proofmesh-bench-725.json` 快照 commit `f6e5c15f5346f7752667002b376e76f48df41314`。
- **P1-3**：`CircleMethodSieveKit.lean` 收紧 `hd : 0 < d`，在 `.lean`/meta/`val_12.json (v12-09)`/文档中诚实限定为自由标量整数代数引理。
- **P1-4**：`harman_optimizer.rs` 将黄金分割改为 49 点确定性密格扫描并补 `is_finite()` 校验，显式导出 `saturates_proxy_ceiling`。
- **P2**：修复前沿 `Some → None` 单调性检查；在 `ChenPointSummary` 显式加 `reachability_tier`；dispatcher 区分 `harman_opt_infeasible_domain` 并校验 `v <= 3.0`、`isfinite`、`len(thresholds) == 3`、`rough_chebyshev_bound_holds` 与 `nonzero_hit_rate`；`exceptional_set.rs` 改用 `effective_power_count` 并补 `deadline.check` 与粗偶 Chebyshev 上界；诚实弱化 Lean 两条轻量引理措辞。

## 五、诚实边界说明
- `exceptional-set` 与 `harman-optimize` 均为确定性有限计算与参数优化工具；$\theta > 1/2$ 明确标注为 `conditional_eh_exceeding_bv`，**绝不**将有限 $N$ 数值方差、Parseval 恒等式、截断代理饱和或有条件 EH 前沿冒充为强哥德巴赫猜想无条件证明。

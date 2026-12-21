# 独立研究记分板（`SCOREBOARD.md`）

> 工程验收（契约、校验器、可复现阴性结果）与数学突破 KPI **分两本账**。本文件只记录冻结测量结果，不以单次探索或已知答案基准充当新突破。

## 1. 评测口径要求

- 数据切分：`explore` / `val` / `blind_holdout` / `regression_seed` 严格互斥；12-19 公测种子（A1/A2/B1/B2）仅属于 `regression_seed`，**绝不混入 `blind_holdout`**。
- 统计报告：必须报 `n/N`、置信区间、逐条错配与简单基线对照（废除在小样本上承诺 `FP=0%` / `recall>=90%`）。
- 资源计量：实际 `tokens_used` 与估算 `tokens_estimated` 分列；暖缓存 Rust 单测与首次单 Lean 模块冷编译（`~300 秒` 量级）分列。

## 2. 冻结基准与外部参考

| 基准 | 数据切分 | 本地快照 / 摘要 | 当前状态 |
| :--- | :--- | :--- | :--- |
| `reflection_small.v02.json` | `regression_seed` | `sha256:820f66619a2f0fdf94a934d4c3fd8c2aa7caa6f56d21c855d893798a18db3ad3` | Phase 1a `runner-v1` 闭环基线 |
| `lichtman_2612_01398v1.json` | `regression_seed` | `sha256:ca64653c62a6608cda227a95f3fbba4181abd30e42c9ebcfcb3b02e31a53b2e3` | 已知答案双迹基准（待 Phase 3 盲题扩展） |
| 12-19 A1 / A2 / B1 / B2 | `regression_seed` | `kb/entries/reviewed.d/`（4 条种子） | 已归档，严禁混充盲留出集 |

## 3. 实验记录（按 `runner-v1` `result_sha256` 追踪）

| 日期 | 轨道/模块 | 数据切分 | 指标 (`n/N`) | `tokens_used` / `estimated` | `result_sha256` | 结论 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 2026-12-20 | Track-B / `pm-parity-lab` 冒烟 | `regression_seed` | `4/4` 样本复现 | `N/A`（纯本地 Rust） | `5577ae35cdafec6c18e965824e52661ddabf81afe867a93613b1661c2c98cc73` | 仅工程链路冒烟（`negative_finding`） |
| 2026-12-20 | Track-I / `pm-math-core::harman` | `regression_seed` | `α=0.25, β=0.4` | `N/A`（纯本地 Rust） | `8bcc841a0df4e56ab10b648b70b102e43c0550f68b59b165a612f35febba778d` | `ω(10)` 误差 `7.69e-8`，确定性 Buchstab 积分基线 |
| 2026-12-20 | Track-F / `research/swarm` 案例包 | `regression_seed` | `4/4` 步骤回放 | `N/A`（离线确定性） | `4339c16ca0ad75266dfbee4b3d1764d6eb2df5e48eb6481c1347067d8479b46b` | `v1 strict_counterexample → v2 inapplicable → ablation strict_counterexample` |
| 2026-12-20 | 受控 A/B 试点协议 (`pilot_6.json`) | `val` | `6` 题（`2/2/2`） | 待实测分列 | `protocol: ab-pilot-6-v1` | 描述性试点就绪（严禁混入 12-19 种子） |
| 2026-12-20 | Track-B / `front2_cegis` (`selberg_9cell`) | `regression_seed` | `1/4` 可采纳（拦 `1` Goodhart + `1` Gate-3） | `N/A`（精确有理数） | `48acbbc061162f914278f49acfcef676c09699b27a55ea7f204fdb7b3c55cc06` | 有限投影精确 Farkas/RREF 证书冒烟（非解析证明） |
| 2026-12-20 | Track-R / `front2_dual_rep` (`lichtman`) | `regression_seed` | $\mathbb{F}_q[T]$ `3/5` vs $\mathbb{Z}$ `9/10` | `N/A`（精确有理数） | `2c543c63157bcaee63c7a3f2b106d57fbf0253919e1a6de2e0bb777fc654ad5a` | 已知答案函数域回归 + 定位整数域 3 条缺失定理（缺口 `3/10`） |
| 2026-12-20 | Track-B / `front2_tensor_sandbox` (`lite`) | `explore` | `worst_sep=0.081989 < 0.15` | `N/A`（纯本地 Python） | `13fcfb1d1deeaece078600dd4aa8c4cbd4b15055fbc6b497b9f8cf6d29482951` | 诚实阴性结项（`negative_result`，`382-1/382-2` 反射切片未破奇偶对抗） |
| 2026-12-21 | Math Engine v2 / 4 黄金作业冷复跑 | `regression_seed` | `4/4` 比特一致 | `N/A`（纯本地 Rust） | `receipt:2e78fedc5c2e82f25efe56cabb43705125f3f73373e2390252b9f32db0e177b6` | `draft` 待第三方独立复现；`c_Chen=0.344758`，`HB k=3@50k` 误差 `6.39e-14`，`BV@50k` 最大 AP 差异 `1.51%` |
| 2026-12-21 | Lean 4.36.0 / `HeathBrownAlgebraicKit` | `regression_seed` | `4/4` 定理零 `sorry` | `N/A`（本机 Lean 4.36） | `receipt:c2a55d8a53eba3581b9ea2f86c4d682337082d685ad7f48fcf1d082b18d678e5` | `machine_verified_statement_pending`；Vaughan/HB-`k=2,3` 零公理，Farkas 仅 `[propext, Quot.sound]` |
| 2026-12-21 | Math Engine v3 / `operator-discovery` (`N=4k`) | `regression_seed` | `2/2` 恒等式重发现 + 维数 `2→1` | `N/A`（纯本地 Rust） | `sha256:ad66a27604cad36db107dfa3efa246265cb4ccabc3c46068a857b7028fde08bc` | 自动解出 Vaughan `[1,1,-1,1]` / HB-`k=3` `[3,-3,1]`，留出集准入 `hb_k3_j2_conv3_term`，拦 `mod5` 伪影 |
| 2026-12-21 | Math Engine v3 / `large-sieve` (`N=4k,Q=32,Qc=47`) | `regression_seed` | `4/4` 加/乘性 MV 上界全过 | `N/A`（纯本地 Rust） | `sha256:57b283e887e119bb232e87afcaa1dafe16c91424e60675d82211bfcdd1b43d19` | Parseval 相对误差 `≤1.05e-15`；`μ` 次弧占比 `93.95%`，`Λ₄` 次弧 `71.19%` |
| 2026-12-21 | Lean 4.36.0 / `HeathBrownAlgebraicKit` v2 | `regression_seed` | `7/7` 声明零 `sorry` | `N/A`（本机 Lean 4.36） | `receipt:23a0ad84f3acaff164ea56ec4e7f95d6c3bae9b0ed78ebd4ce0e1828ef1aab64` | 新增 `heath_brown_k4_identity`、`bilinear_breaks_obstruction` 辅助引理与 `intDirichletRing` 自洽见证 |
| 2026-12-21 | Math Engine v4 / `exceptional-set` (`N=50k, K=12`) | `regression_seed` | 四阶 Parseval `1.695e-12`；奇数 Linnik 命中 `19.10%` | `N/A`（纯本地 Rust） | `sha256:fba1bb998a72fb94686223622f74285e5d95c0894f2cb5d82eda01ea7802ae30` | 平均相对误差 `2.25%`；粗偶 $L^2$ 方差比 `105.61x`；奇数窗口方差恒等式误差 `3.96e-8` |
| 2026-12-21 | Math Engine v4 / `harman-optimize` (`θ=0.5`) | `regression_seed` | Chen 最优 `0.369830` (`+0.025072`) | `N/A`（纯本地 Rust） | `sha256:7160a3b63a85c11fd166ccb0854e690ee6a1ad1b40a876d97021766eada81516` | 严守 $v\le 3.0$；密格扫描标出 `saturates_proxy_ceiling=true`；显式 `reachability_tier` |
| 2026-12-21 | Lean 4.36.0 / `CircleMethodSieveKit` | `regression_seed` | `5/5` 声明零警告零 `sorry` | `N/A`（本机 Lean 4.36） | `receipt:a3a24c66af50ef1ad82f16e714920d293eb1e8889e7cd19b797af4cad52dffaa` | 清分母自由标量整数引理（`0 < d`）+ 离散 Chebyshev 界 + 两条轻量算术引理 |
| 2026-12-21 | Math Engine v3+v4 / 4 黄金作业冷复跑 | `regression_seed` | `4/4` 比特一致 | `N/A`（纯本地 Rust） | `receipt:7ea950e29ecbef1113642f9e162ae32027aef4925a97099fbdad850b2504fd28` | `draft` 待第三方独立复现（`kb/entries/auto_data.d/2026-12-21-306d09b9-...`） |

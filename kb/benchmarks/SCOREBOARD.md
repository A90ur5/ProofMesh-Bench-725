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
| 2026-12-20 | 战线 II / `cegis-eval` | `regression_seed` | `n=4000, z=10` | `N/A`（纯本地 Rust） | `2b4f7f6bf5e93ebbcf039c93a979216fbe15419bb963a87466e8b9bc0d27d7cf` | 认证障碍 `3` / 拦截 Goodhart `3` |
| 2026-12-20 | 战线 II / `dual-rep-eval` | `regression_seed` | `n=2000, q<=12` | `N/A`（纯本地 Rust） | `bd96036d98ca87b1530e882ef07ec9a80b141c68be39e5eb32f01372a805fdd5` | 三套等价误差 `<1e-8`，瓶颈 `fourier_major_minor_cs` |
| 2026-12-20 | 战线 II / `tensor-sandbox` | `regression_seed` | `n=4096, d=48` | `N/A`（纯本地 Rust） | `143292a0c3efe8f6892022ad40456546adce9ae42b79085f697852d89d8aeda7` | Hankel 秩差 `0.7855` / Bilinear `0.1579` |

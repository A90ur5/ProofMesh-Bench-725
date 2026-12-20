# MathSwarm（`#11`）模块化融合边界说明

1. **定位**：以 v4.2 主干（PM v4 `/api/v4/projects` + `runner-v1` + `pm-math-core` + `kb/`）为主，MathSwarm 仅作为 `research/swarm/` 下的**可选逻辑子模块**（非 Git submodule，不自建账号/积分/调度中心）。
2. **契约对齐**：
   - `runner-v1` 使用独立 `runner_kind = "swarm_check"`（不污染 `parity_725` 或 `probe_report` 11 键固定面）；
   - 反驳关系使用独立字段 `refutes`（不混用墓碑/升级字段 `supersedes`）；
   - `kb/scripts/validate_kb.py` 已补悬空引用校验、`excluded_parties` / `author_holder` / `reviewer_holder` 回避校验与 F4 `gap_bounds` 显式字段。
3. **关闭/卸载保证**：`pm-math-core` 与 `contracts/pm-bridge/` 均不导入 `research/swarm/`；若 `research/swarm/` 未安装，仅 `runner_kind="swarm_check"` 返回结构化 `infra_fault/environment`，其余全部模块零影响。

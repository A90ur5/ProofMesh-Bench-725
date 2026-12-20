# `research/` — 轻量 Python 数学研究原型入口

本目录承接 v4.2 规划中的轻量 Python 数学探索与实验编排脚本（不强求零 Python 教条），严格遵守以下边界：

1. **统一契约出口**：所有可复现实验一律经 [`contracts/runner-v1/adapter.py`](../contracts/runner-v1/adapter.py) 或标准 `runner-v1` JSON 契约产出，不直接读写 ProofMesh 数据库或持有管理凭据。
2. **不侵入 L0/L1**：研究脚本只写本地产物或提交 `kb/entries/` 分片 PR，不改动 ProofMesh 主仓内核或验证器生产链 CI。
3. **数值与证明分离**：一切 Python 原型产出默认 `evidence_level: "numerical"` 或 `"heuristic"`，须通过门 1–3 与 `kb/entries/lean_kits.d/` 下 `#828` 式 Lean 4 下游消费验证后才允许进入正式证明路径。
4. **先审计后扩展**：新增原型前先查阅 [`docs/PROTOTYPE_AUDIT.md`](../docs/PROTOTYPE_AUDIT.md)，避免重复实现已有的 6 个 Rust 原型（`harman_opt.rs`、`cegis_v12.rs`、`dual_rep.rs`、`ineq_tracker.rs`、`operator_grammar.rs`、`benchmarks_v11.rs`）。

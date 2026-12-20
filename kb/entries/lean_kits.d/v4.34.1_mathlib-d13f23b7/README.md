# `lean_kits.d/v4.34.1_mathlib-d13f23b7/` — `openai/math` 分槽

本目录严格隔离 `openai/math`（`leanprover/lean4:v4.34.1`，Mathlib `d13f23b723b8a846827a245b89c10fc7d3f11612`），绝不与 `goldbach-proofs`（`v4.36.0_mathlib-fc4f59e5`）混放。

## 状态红线
- 即使上游报告了多内核独立验证，完成精确 `module@commit` 的 `statement_scope_audit` 与 `#828` 式下游消费回执前，状态一律保持 **`machine_verified_statement_pending`**；
- 一切调用本槽强定理（`EffectiveABC`、`ClassicalABC`、`SharpHigherABC`、`ERH`）的下游产物必须标注 **`dependency_tier: "conditional_strong_theorem"`**，由 `kb/scripts/check_lean_kit.py` 执行常量依赖可达性检查拦截降级。

# `lean_kits.d/v4.36.0_mathlib-fc4f59e5/` — `#828` 式下游消费复用槽位

本目录按 **`slot_id = <lean_ver>_mathlib-<rev8>`** 隔离固定工具链版本（对应 `kb/snapshots/goldbach-proofs.json`），避免同 Lean 版本但不同 Mathlib commit 互相污染。

## 复用验收硬门槛（沿用 `ProofMesh#828` 样板）

任何外部 Lean 模块（包括 `goldbach-proofs` 与 `openai/math`）晋升为一级复用资产前，必须满足：
1. 固定 `upstream_repo`、`commit_sha`、`slot_id`、`declaration` 全限定名与 `statement_sha256`；
2. 独立下游 Lean 消费者 `import` 并**实际调用**目标声明（仅编译提供者模块不算通过）；
3. **`#print axioms` 公理审计**（仅标准公理 `[propext, Classical.choice, Quot.sound]`）；
4. **常量依赖可达性检查**（核查目标声明的传递常量依赖闭包，防止以“已证定理”形式导入的 `EffectiveABC` / `ERH` 绕过 `#print axioms` 伪装为 `unconditional`）；
5. 补齐绑定精确 `module@commit` 的 `statement_scope_audit`；完成前状态一律保持 **`machine_verified_statement_pending`**。

> 耗时口径：带 Mathlib 缓存的首次单 Lean 模块冷编译约 `~300 秒` 量级，与暖缓存 Rust 单测 `<2 分钟` 分开计账。

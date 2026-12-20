# `openai/math` Family 383（ABC）声明语义核对工作表（`statement_scope_audit`）

> **当前状态**：`machine_verified_statement_pending` · `dependency_tier: "conditional_strong_theorem"`  
> **上游固定快照**：`openai/math@25d68c071b4859f800ddbe07a3d51f37830104d2` · 槽位 `v4.34.1_mathlib-d13f23b7`  
> **实查源文件**：`lean/OAI/NumberTheory/ABC/Main.lean`（blob SHA `fe9a60fa35e0bef290d18abef6be023a296c2cd2`）

## 1. 实查声明清单（原文摘录）

| 声明全限定名 | 形式化量词 / 陈述 | 关键依赖模块 |
| :--- | :--- | :--- |
| `OAI.NumberTheory.ABC.quality` | `noncomputable def quality (a b c : ℕ) : ℝ := log c / log (radical (a * b * c))` | `OAI.NumberTheory.ABC.Basic` |
| `OAI.NumberTheory.ABC.abc.variants.lt_constant_mul` | `∀ ε > 0, ∃ K, ∀ a b c > 0, Pairwise Coprime {a,b,c} → a+b=c → c < K * (radical (a*b*c))^(1+ε)` | `Rational.reduction finite_obstruction` |
| `OAI.NumberTheory.ABC.abc` | `∀ ε > 0, {(a,b,c) | ... ∧ (radical (a*b*c))^(1+ε) < c}.Finite` | 由 `lt_constant_mul (ε/2)` 导出 |
| `OAI.NumberTheory.ABC.abc.variants.quality` | `∀ ε > 0, {(a,b,c) | ... ∧ quality a b c > 1+ε}.Finite` | 由 `abc ε hε` 导出 |

## 2. 人类数学家签核必查点（完成前禁止升格！）

- [ ] **存在性 vs 显式有效性**：`abc.variants.lt_constant_mul` 的顶层签名是 `∃ K`，**不等同于显式可计算的 Effective ABC `K(ε)`**。必须继续审计 `OAI.NumberTheory.ABC.Rational.Reduction` 是否真的给出可计算界。
- [ ] **`radical` 定义等价性**：必须打开 `OAI.NumberTheory.ABC.Basic` 逐行核对 `radical (a * b * c)` 与标准数论 $\operatorname{rad}(abc) = \prod_{p \mid abc} p$ 完全等价（不含异常退化值如 `radical 0` 或 `radical 1`）。
- [ ] **`Pairwise Nat.Coprime` 边界**：`Main.lean` 注释已提示 `{a, b, c}` 在 `a = b` 时可能合并为双元素集，但在 `a = b = 1, c = 2` 下需确认证明路径无漏网。
- [ ] **独立 `#828` 式下游消费回执**：必须在 `v4.34.1_mathlib-d13f23b7` 独立容器内实际 `import` 并调用上述声明，跑完 `#print axioms` 与传递常量依赖检查后方可签核。

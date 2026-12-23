# 补证：`neg_add_distrib` 用于 `heath_brown_k4_identity`

查询 `open:0`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.HeathBrownKit.heath_brown_k4_identity`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:393`）
- 候选：`Parity725.HeathBrownKit.neg_add_distrib`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:75`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- `/after_rewrite`：`lam = D.add (D.add (D.add (D.add (D.add (D.mul mu_le bigL) (D.mul mu_le bigL)) (D.add (D.mul mu_le bigL) (D.mul mu_le bigL))) (D.add (D.neg (D.add (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL)) (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL)))) (D.neg (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL))))) (D.add (D.add (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL) (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL)) (D.add (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL) (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL)))) (D.neg (D.mul (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) mu_le) (D.mul (D.mul zeta zeta) zeta)) bigL))`（premise_unproved）

## 已试方法

- 候选等式可以把目标改写一次，之后仍有未决部分。（`open_after_rewrite`）
- 除目标自身假设外，允许使用 38 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "open:0", "origin": "real_corpus", "goal": {"kind": "decl_type", "name": "Parity725.HeathBrownKit.heath_brown_k4_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.CircleMethodSieveKit.chebyshev_exceptional_set_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.harman_decomposition_lower_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.parity_symmetric_functional_vanishes", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.short2_finite_variance_transfer_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.variance_identity_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.ConsumerSample.vaughan_identity_shape", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.one_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.zero_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_cancel_left", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_sub_swap", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.bilinear_breaks_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_from_add_neg_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k2_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_one", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.selberg_farkas_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_eq_zero_iff", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.vaughan_four_term_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.zero_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}], "hidden": [], "budget": {"max_depth": 1, "max_heartbeats_k": 20000}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 在 `evidence` 中加入新的可见声明后，同一目标与候选返回 `supported`。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`neg_add_distrib` 用于 `eq_of_one_sub_sq_mul_zero`

查询 `open:1`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:131`）
- 候选：`Parity725.HeathBrownKit.neg_add_distrib`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:75`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- 候选结论 `D.neg (D.add a b) = D.add (D.neg a) (D.neg b)` 不能推进目标 `lam = Parity725.HeathBrownKit.sub D (D.add (D.mul x lam) (D.mul x lam)) (D.mul (D.mul x x) lam)`

## 已试方法

- 直接匹配（含 iff 两个方向和等式换边）与单次改写都不适用。（`conclusion_mismatch`）
- 除目标自身假设外，允许使用 37 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "open:1", "origin": "real_corpus", "goal": {"kind": "decl_type", "name": "Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.CircleMethodSieveKit.chebyshev_exceptional_set_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.harman_decomposition_lower_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.parity_symmetric_functional_vanishes", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.short2_finite_variance_transfer_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.variance_identity_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.ConsumerSample.vaughan_identity_shape", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.one_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.zero_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_cancel_left", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_sub_swap", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.bilinear_breaks_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_from_add_neg_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k4_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_one", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.selberg_farkas_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_eq_zero_iff", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.vaughan_four_term_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.zero_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}], "hidden": [], "budget": {"max_depth": 1, "max_heartbeats_k": 20000}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 换用另一条可见声明作候选，同一目标返回 `supported`。只向 `evidence` 添加声明不会改变本条结果。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`neg_add_distrib` 用于 `heath_brown_k3_identity`

查询 `open:2`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.HeathBrownKit.heath_brown_k3_identity`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:222`）
- 候选：`Parity725.HeathBrownKit.neg_add_distrib`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:75`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- `/after_rewrite`：`lam = D.add (D.add (D.add (D.add (D.mul mu_le bigL) (D.mul mu_le bigL)) (D.mul mu_le bigL)) (D.add (D.neg (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL))) (D.neg (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL)))) (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL)`（premise_unproved）

## 已试方法

- 候选等式可以把目标改写一次，之后仍有未决部分。（`open_after_rewrite`）
- 除目标自身假设外，允许使用 38 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "open:2", "origin": "real_corpus", "goal": {"kind": "decl_type", "name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.CircleMethodSieveKit.chebyshev_exceptional_set_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.harman_decomposition_lower_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.parity_symmetric_functional_vanishes", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.short2_finite_variance_transfer_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.variance_identity_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.ConsumerSample.vaughan_identity_shape", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.one_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.zero_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_cancel_left", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_sub_swap", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.bilinear_breaks_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_from_add_neg_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k2_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k4_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_one", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.selberg_farkas_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_eq_zero_iff", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.vaughan_four_term_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.zero_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}], "hidden": [], "budget": {"max_depth": 1, "max_heartbeats_k": 20000}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 在 `evidence` 中加入新的可见声明后，同一目标与候选返回 `supported`。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`sub_right_distrib` 用于 `heath_brown_k4_identity`

查询 `open:3`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.HeathBrownKit.heath_brown_k4_identity`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:393`）
- 候选：`Parity725.HeathBrownKit.sub_right_distrib`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:116`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- 候选结论 `D.mul (Parity725.HeathBrownKit.sub D a b) c = Parity725.HeathBrownKit.sub D (D.mul a c) (D.mul b c)` 不能推进目标 `lam = Parity725.HeathBrownKit.sub D (D.add (Parity725.HeathBrownKit.sub D (D.add (D.add (D.mul mu_le bigL) (D.mul mu_le bigL)) (D.add (D.mul mu_le bigL) (D.mul mu_le bigL))) (D.add (D.add (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL)) (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL))) (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL)))) (D.add (D.add (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL) (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL)) (D.add (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL) (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL)))) (D.mul (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) mu_le) (D.mul (D.mul zeta zeta) zeta)) bigL)`

## 已试方法

- 直接匹配（含 iff 两个方向和等式换边）与单次改写都不适用。（`conclusion_mismatch`）
- 除目标自身假设外，允许使用 38 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "open:3", "origin": "real_corpus", "goal": {"kind": "decl_type", "name": "Parity725.HeathBrownKit.heath_brown_k4_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.sub_right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.CircleMethodSieveKit.chebyshev_exceptional_set_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.harman_decomposition_lower_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.parity_symmetric_functional_vanishes", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.short2_finite_variance_transfer_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.variance_identity_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.ConsumerSample.vaughan_identity_shape", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.one_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.zero_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_cancel_left", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_sub_swap", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.bilinear_breaks_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_from_add_neg_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k2_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_one", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.selberg_farkas_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_eq_zero_iff", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.vaughan_four_term_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.zero_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}], "hidden": [], "budget": {"max_depth": 1, "max_heartbeats_k": 20000}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 换用另一条可见声明作候选，同一目标返回 `supported`。只向 `evidence` 添加声明不会改变本条结果。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`sub_right_distrib` 用于 `eq_of_one_sub_sq_mul_zero`

查询 `open:4`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:131`）
- 候选：`Parity725.HeathBrownKit.sub_right_distrib`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:116`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- 候选结论 `D.mul (Parity725.HeathBrownKit.sub D a b) c = Parity725.HeathBrownKit.sub D (D.mul a c) (D.mul b c)` 不能推进目标 `lam = Parity725.HeathBrownKit.sub D (D.add (D.mul x lam) (D.mul x lam)) (D.mul (D.mul x x) lam)`

## 已试方法

- 直接匹配（含 iff 两个方向和等式换边）与单次改写都不适用。（`conclusion_mismatch`）
- 除目标自身假设外，允许使用 37 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "open:4", "origin": "real_corpus", "goal": {"kind": "decl_type", "name": "Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.sub_right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.CircleMethodSieveKit.chebyshev_exceptional_set_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.harman_decomposition_lower_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.parity_symmetric_functional_vanishes", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.short2_finite_variance_transfer_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.variance_identity_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.ConsumerSample.vaughan_identity_shape", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.one_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.zero_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_cancel_left", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_sub_swap", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.bilinear_breaks_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_from_add_neg_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k4_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_one", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.selberg_farkas_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_eq_zero_iff", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.vaughan_four_term_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.zero_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}], "hidden": [], "budget": {"max_depth": 1, "max_heartbeats_k": 20000}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 换用另一条可见声明作候选，同一目标返回 `supported`。只向 `evidence` 添加声明不会改变本条结果。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`sub_right_distrib` 用于 `heath_brown_k3_identity`

查询 `open:5`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.HeathBrownKit.heath_brown_k3_identity`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:222`）
- 候选：`Parity725.HeathBrownKit.sub_right_distrib`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:116`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- 候选结论 `D.mul (Parity725.HeathBrownKit.sub D a b) c = Parity725.HeathBrownKit.sub D (D.mul a c) (D.mul b c)` 不能推进目标 `lam = D.add (Parity725.HeathBrownKit.sub D (D.add (D.add (D.mul mu_le bigL) (D.mul mu_le bigL)) (D.mul mu_le bigL)) (D.add (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL)) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL))) (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL)`

## 已试方法

- 直接匹配（含 iff 两个方向和等式换边）与单次改写都不适用。（`conclusion_mismatch`）
- 除目标自身假设外，允许使用 38 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "open:5", "origin": "real_corpus", "goal": {"kind": "decl_type", "name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.sub_right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.CircleMethodSieveKit.chebyshev_exceptional_set_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.harman_decomposition_lower_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.parity_symmetric_functional_vanishes", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.short2_finite_variance_transfer_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.variance_identity_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.ConsumerSample.vaughan_identity_shape", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.one_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.zero_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_cancel_left", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_sub_swap", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.bilinear_breaks_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_from_add_neg_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k2_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k4_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_one", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.selberg_farkas_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_eq_zero_iff", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.vaughan_four_term_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.zero_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}], "hidden": [], "budget": {"max_depth": 1, "max_heartbeats_k": 20000}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 换用另一条可见声明作候选，同一目标返回 `supported`。只向 `evidence` 添加声明不会改变本条结果。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`neg_neg` 用于 `heath_brown_k4_identity`

查询 `open:7`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.HeathBrownKit.heath_brown_k4_identity`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:393`）
- 候选：`Parity725.HeathBrownKit.neg_neg`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:69`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- 候选结论 `D.neg (D.neg a) = a` 不能推进目标 `lam = Parity725.HeathBrownKit.sub D (D.add (Parity725.HeathBrownKit.sub D (D.add (D.add (D.mul mu_le bigL) (D.mul mu_le bigL)) (D.add (D.mul mu_le bigL) (D.mul mu_le bigL))) (D.add (D.add (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL)) (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL))) (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL)))) (D.add (D.add (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL) (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL)) (D.add (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL) (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL)))) (D.mul (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) mu_le) (D.mul (D.mul zeta zeta) zeta)) bigL)`

## 已试方法

- 直接匹配（含 iff 两个方向和等式换边）与单次改写都不适用。（`conclusion_mismatch`）
- 除目标自身假设外，允许使用 38 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "open:7", "origin": "real_corpus", "goal": {"kind": "decl_type", "name": "Parity725.HeathBrownKit.heath_brown_k4_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.CircleMethodSieveKit.chebyshev_exceptional_set_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.harman_decomposition_lower_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.parity_symmetric_functional_vanishes", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.short2_finite_variance_transfer_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.variance_identity_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.ConsumerSample.vaughan_identity_shape", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.one_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.zero_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_cancel_left", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_sub_swap", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.bilinear_breaks_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_from_add_neg_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k2_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_one", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.selberg_farkas_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_eq_zero_iff", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.vaughan_four_term_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.zero_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}], "hidden": [], "budget": {"max_depth": 1, "max_heartbeats_k": 20000}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 换用另一条可见声明作候选，同一目标返回 `supported`。只向 `evidence` 添加声明不会改变本条结果。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`neg_neg` 用于 `eq_of_one_sub_sq_mul_zero`

查询 `open:8`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:131`）
- 候选：`Parity725.HeathBrownKit.neg_neg`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:69`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- 候选结论 `D.neg (D.neg a) = a` 不能推进目标 `lam = Parity725.HeathBrownKit.sub D (D.add (D.mul x lam) (D.mul x lam)) (D.mul (D.mul x x) lam)`

## 已试方法

- 直接匹配（含 iff 两个方向和等式换边）与单次改写都不适用。（`conclusion_mismatch`）
- 除目标自身假设外，允许使用 37 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "open:8", "origin": "real_corpus", "goal": {"kind": "decl_type", "name": "Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.CircleMethodSieveKit.chebyshev_exceptional_set_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.harman_decomposition_lower_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.parity_symmetric_functional_vanishes", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.short2_finite_variance_transfer_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.variance_identity_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.ConsumerSample.vaughan_identity_shape", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.one_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.zero_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_cancel_left", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_sub_swap", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.bilinear_breaks_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_from_add_neg_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k4_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_one", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.selberg_farkas_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_eq_zero_iff", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.vaughan_four_term_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.zero_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}], "hidden": [], "budget": {"max_depth": 1, "max_heartbeats_k": 20000}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 换用另一条可见声明作候选，同一目标返回 `supported`。只向 `evidence` 添加声明不会改变本条结果。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`neg_neg` 用于 `heath_brown_k3_identity`

查询 `open:9`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.HeathBrownKit.heath_brown_k3_identity`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:222`）
- 候选：`Parity725.HeathBrownKit.neg_neg`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:69`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- 候选结论 `D.neg (D.neg a) = a` 不能推进目标 `lam = D.add (Parity725.HeathBrownKit.sub D (D.add (D.add (D.mul mu_le bigL) (D.mul mu_le bigL)) (D.mul mu_le bigL)) (D.add (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL)) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL))) (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL)`

## 已试方法

- 直接匹配（含 iff 两个方向和等式换边）与单次改写都不适用。（`conclusion_mismatch`）
- 除目标自身假设外，允许使用 38 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "open:9", "origin": "real_corpus", "goal": {"kind": "decl_type", "name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.CircleMethodSieveKit.chebyshev_exceptional_set_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.harman_decomposition_lower_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.parity_symmetric_functional_vanishes", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.short2_finite_variance_transfer_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.variance_identity_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.ConsumerSample.vaughan_identity_shape", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.one_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.zero_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_cancel_left", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_sub_swap", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.bilinear_breaks_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_from_add_neg_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k2_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k4_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_one", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.selberg_farkas_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_eq_zero_iff", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.vaughan_four_term_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.zero_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}], "hidden": [], "budget": {"max_depth": 1, "max_heartbeats_k": 20000}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 换用另一条可见声明作候选，同一目标返回 `supported`。只向 `evidence` 添加声明不会改变本条结果。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`eq_of_sub_eq_zero` 用于 `heath_brown_k4_identity`

查询 `open:10`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.HeathBrownKit.heath_brown_k4_identity`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:393`）
- 候选：`Parity725.HeathBrownKit.eq_of_sub_eq_zero`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:105`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- `/h`：`Parity725.HeathBrownKit.sub D lam (Parity725.HeathBrownKit.sub D (D.add (Parity725.HeathBrownKit.sub D (D.add (D.add (D.mul mu_le bigL) (D.mul mu_le bigL)) (D.add (D.mul mu_le bigL) (D.mul mu_le bigL))) (D.add (D.add (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL)) (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL))) (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL)))) (D.add (D.add (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL) (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL)) (D.add (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL) (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL)))) (D.mul (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) mu_le) (D.mul (D.mul zeta zeta) zeta)) bigL)) = D.zero`（premise_unproved）

## 已试方法

- 结论可以匹配，但有前提没有来源。（`open_premises`）
- 除目标自身假设外，允许使用 38 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "open:10", "origin": "real_corpus", "goal": {"kind": "decl_type", "name": "Parity725.HeathBrownKit.heath_brown_k4_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.CircleMethodSieveKit.chebyshev_exceptional_set_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.harman_decomposition_lower_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.parity_symmetric_functional_vanishes", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.short2_finite_variance_transfer_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.variance_identity_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.ConsumerSample.vaughan_identity_shape", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.one_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.zero_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_cancel_left", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_sub_swap", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.bilinear_breaks_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_from_add_neg_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k2_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_one", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.selberg_farkas_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_eq_zero_iff", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.vaughan_four_term_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.zero_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}], "hidden": [], "budget": {"max_depth": 1, "max_heartbeats_k": 20000}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 在 `evidence` 中加入新的可见声明后，同一目标与候选返回 `supported`。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`eq_of_sub_eq_zero` 用于 `eq_of_one_sub_sq_mul_zero`

查询 `open:12`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:131`）
- 候选：`Parity725.HeathBrownKit.eq_of_sub_eq_zero`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:105`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- `/h`：`Parity725.HeathBrownKit.sub D lam (Parity725.HeathBrownKit.sub D (D.add (D.mul x lam) (D.mul x lam)) (D.mul (D.mul x x) lam)) = D.zero`（premise_unproved）

## 已试方法

- 结论可以匹配，但有前提没有来源。（`open_premises`）
- 除目标自身假设外，允许使用 37 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "open:12", "origin": "real_corpus", "goal": {"kind": "decl_type", "name": "Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.CircleMethodSieveKit.chebyshev_exceptional_set_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.harman_decomposition_lower_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.parity_symmetric_functional_vanishes", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.short2_finite_variance_transfer_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.variance_identity_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.ConsumerSample.vaughan_identity_shape", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.one_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.zero_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_cancel_left", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_sub_swap", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.bilinear_breaks_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_from_add_neg_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k4_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_one", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.selberg_farkas_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_eq_zero_iff", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.vaughan_four_term_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.zero_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}], "hidden": [], "budget": {"max_depth": 1, "max_heartbeats_k": 20000}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 在 `evidence` 中加入新的可见声明后，同一目标与候选返回 `supported`。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`eq_of_sub_eq_zero` 用于 `heath_brown_k3_identity`

查询 `open:13`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.HeathBrownKit.heath_brown_k3_identity`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:222`）
- 候选：`Parity725.HeathBrownKit.eq_of_sub_eq_zero`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:105`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- `/h`：`Parity725.HeathBrownKit.sub D lam (D.add (Parity725.HeathBrownKit.sub D (D.add (D.add (D.mul mu_le bigL) (D.mul mu_le bigL)) (D.mul mu_le bigL)) (D.add (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL)) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL))) (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL)) = D.zero`（premise_unproved）

## 已试方法

- 结论可以匹配，但有前提没有来源。（`open_premises`）
- 除目标自身假设外，允许使用 38 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "open:13", "origin": "real_corpus", "goal": {"kind": "decl_type", "name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.CircleMethodSieveKit.chebyshev_exceptional_set_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.harman_decomposition_lower_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.parity_symmetric_functional_vanishes", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.short2_finite_variance_transfer_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.variance_identity_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.ConsumerSample.vaughan_identity_shape", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.one_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.zero_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_cancel_left", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_sub_swap", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.bilinear_breaks_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_from_add_neg_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k2_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k4_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_one", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.selberg_farkas_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_eq_zero_iff", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.vaughan_four_term_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.zero_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}], "hidden": [], "budget": {"max_depth": 1, "max_heartbeats_k": 20000}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 在 `evidence` 中加入新的可见声明后，同一目标与候选返回 `supported`。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`eq_of_one_sub_sq_mul_zero` 用于 `heath_brown_k2_identity`

查询 `open:14`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.HeathBrownKit.heath_brown_k2_identity`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:195`）
- 候选：`Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:131`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- 候选结论 `lam = Parity725.HeathBrownKit.sub D (D.add (D.mul x lam) (D.mul x lam)) (D.mul (D.mul x x) lam)` 不能推进目标 `lam = Parity725.HeathBrownKit.sub D (D.add (D.mul mu_le bigL) (D.mul mu_le bigL)) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL)`

## 已试方法

- 直接匹配（含 iff 两个方向和等式换边）与单次改写都不适用。（`conclusion_mismatch`）
- 除目标自身假设外，允许使用 38 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "open:14", "origin": "real_corpus", "goal": {"kind": "decl_type", "name": "Parity725.HeathBrownKit.heath_brown_k2_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.CircleMethodSieveKit.chebyshev_exceptional_set_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.harman_decomposition_lower_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.parity_symmetric_functional_vanishes", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.short2_finite_variance_transfer_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.variance_identity_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.ConsumerSample.vaughan_identity_shape", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.one_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.zero_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_cancel_left", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_sub_swap", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.bilinear_breaks_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_from_add_neg_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k4_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_one", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.selberg_farkas_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_eq_zero_iff", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.vaughan_four_term_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.zero_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}], "hidden": [], "budget": {"max_depth": 1, "max_heartbeats_k": 20000}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 换用另一条可见声明作候选，同一目标返回 `supported`。只向 `evidence` 添加声明不会改变本条结果。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`mul_zero` 用于 `zero_mul`

查询 `open:16`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.HeathBrownKit.zero_mul`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:56`）
- 候选：`Parity725.HeathBrownKit.mul_zero`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:49`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- 候选结论 `D.mul a D.zero = D.zero` 不能推进目标 `D.mul D.zero a = D.zero`

## 已试方法

- 直接匹配（含 iff 两个方向和等式换边）与单次改写都不适用。（`conclusion_mismatch`）
- 除目标自身假设外，允许使用 38 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "open:16", "origin": "real_corpus", "goal": {"kind": "decl_type", "name": "Parity725.HeathBrownKit.zero_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.CircleMethodSieveKit.chebyshev_exceptional_set_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.harman_decomposition_lower_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.parity_symmetric_functional_vanishes", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.short2_finite_variance_transfer_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.variance_identity_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.ConsumerSample.vaughan_identity_shape", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.one_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.zero_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_cancel_left", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_sub_swap", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.bilinear_breaks_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_from_add_neg_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k2_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k4_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_one", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.selberg_farkas_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_eq_zero_iff", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.vaughan_four_term_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}], "hidden": [], "budget": {"max_depth": 1, "max_heartbeats_k": 20000}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 换用另一条可见声明作候选，同一目标返回 `supported`。只向 `evidence` 添加声明不会改变本条结果。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`mul_zero` 用于 `mul_neg`

查询 `open:17`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.HeathBrownKit.mul_neg`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:59`）
- 候选：`Parity725.HeathBrownKit.mul_zero`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:49`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- 候选结论 `D.mul a D.zero = D.zero` 不能推进目标 `D.mul a (D.neg b) = D.neg (D.mul a b)`

## 已试方法

- 直接匹配（含 iff 两个方向和等式换边）与单次改写都不适用。（`conclusion_mismatch`）
- 除目标自身假设外，允许使用 31 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "open:17", "origin": "real_corpus", "goal": {"kind": "decl_type", "name": "Parity725.HeathBrownKit.mul_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.CircleMethodSieveKit.chebyshev_exceptional_set_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.harman_decomposition_lower_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.parity_symmetric_functional_vanishes", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.short2_finite_variance_transfer_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.variance_identity_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.ConsumerSample.vaughan_identity_shape", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.one_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.zero_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_cancel_left", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_sub_swap", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.bilinear_breaks_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_from_add_neg_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_one", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.selberg_farkas_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_eq_zero_iff", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.vaughan_four_term_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.zero_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}], "hidden": [], "budget": {"max_depth": 1, "max_heartbeats_k": 20000}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 换用另一条可见声明作候选，同一目标返回 `supported`。只向 `evidence` 添加声明不会改变本条结果。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`mul_neg` 用于 `neg_mul`

查询 `open:18`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.HeathBrownKit.neg_mul`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:66`）
- 候选：`Parity725.HeathBrownKit.mul_neg`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:59`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- `/after_rewrite`：`D.mul (D.neg a) b = D.mul a (D.neg b)`（premise_unproved）

## 已试方法

- 候选等式可以把目标改写一次，之后仍有未决部分。（`open_after_rewrite`）
- 除目标自身假设外，允许使用 33 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "open:18", "origin": "real_corpus", "goal": {"kind": "decl_type", "name": "Parity725.HeathBrownKit.neg_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.mul_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.CircleMethodSieveKit.chebyshev_exceptional_set_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.harman_decomposition_lower_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.parity_symmetric_functional_vanishes", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.short2_finite_variance_transfer_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.variance_identity_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.ConsumerSample.vaughan_identity_shape", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.one_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.zero_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_cancel_left", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_sub_swap", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.bilinear_breaks_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_from_add_neg_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_one", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.selberg_farkas_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_eq_zero_iff", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.vaughan_four_term_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.zero_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}], "hidden": [], "budget": {"max_depth": 1, "max_heartbeats_k": 20000}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 在 `evidence` 中加入新的可见声明后，同一目标与候选返回 `supported`。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`sub_left_distrib` 用于 `heath_brown_k4_identity`

查询 `open:20`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.HeathBrownKit.heath_brown_k4_identity`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:393`）
- 候选：`Parity725.HeathBrownKit.sub_left_distrib`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:121`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- 候选结论 `D.mul a (Parity725.HeathBrownKit.sub D b c) = Parity725.HeathBrownKit.sub D (D.mul a b) (D.mul a c)` 不能推进目标 `lam = Parity725.HeathBrownKit.sub D (D.add (Parity725.HeathBrownKit.sub D (D.add (D.add (D.mul mu_le bigL) (D.mul mu_le bigL)) (D.add (D.mul mu_le bigL) (D.mul mu_le bigL))) (D.add (D.add (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL)) (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL))) (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL)))) (D.add (D.add (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL) (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL)) (D.add (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL) (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL)))) (D.mul (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) mu_le) (D.mul (D.mul zeta zeta) zeta)) bigL)`

## 已试方法

- 直接匹配（含 iff 两个方向和等式换边）与单次改写都不适用。（`conclusion_mismatch`）
- 除目标自身假设外，允许使用 38 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "open:20", "origin": "real_corpus", "goal": {"kind": "decl_type", "name": "Parity725.HeathBrownKit.heath_brown_k4_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.CircleMethodSieveKit.chebyshev_exceptional_set_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.harman_decomposition_lower_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.parity_symmetric_functional_vanishes", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.short2_finite_variance_transfer_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.variance_identity_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.ConsumerSample.vaughan_identity_shape", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.one_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.zero_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_cancel_left", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_sub_swap", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.bilinear_breaks_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_from_add_neg_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k2_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_one", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.selberg_farkas_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_eq_zero_iff", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.vaughan_four_term_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.zero_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}], "hidden": [], "budget": {"max_depth": 1, "max_heartbeats_k": 20000}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 换用另一条可见声明作候选，同一目标返回 `supported`。只向 `evidence` 添加声明不会改变本条结果。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`sub_left_distrib` 用于 `eq_of_one_sub_sq_mul_zero`

查询 `open:21`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:131`）
- 候选：`Parity725.HeathBrownKit.sub_left_distrib`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:121`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- 候选结论 `D.mul a (Parity725.HeathBrownKit.sub D b c) = Parity725.HeathBrownKit.sub D (D.mul a b) (D.mul a c)` 不能推进目标 `lam = Parity725.HeathBrownKit.sub D (D.add (D.mul x lam) (D.mul x lam)) (D.mul (D.mul x x) lam)`

## 已试方法

- 直接匹配（含 iff 两个方向和等式换边）与单次改写都不适用。（`conclusion_mismatch`）
- 除目标自身假设外，允许使用 37 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "open:21", "origin": "real_corpus", "goal": {"kind": "decl_type", "name": "Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.CircleMethodSieveKit.chebyshev_exceptional_set_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.harman_decomposition_lower_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.parity_symmetric_functional_vanishes", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.short2_finite_variance_transfer_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.variance_identity_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.ConsumerSample.vaughan_identity_shape", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.one_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.zero_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_cancel_left", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_sub_swap", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.bilinear_breaks_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_from_add_neg_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k4_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_one", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.selberg_farkas_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_eq_zero_iff", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.vaughan_four_term_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.zero_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}], "hidden": [], "budget": {"max_depth": 1, "max_heartbeats_k": 20000}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 换用另一条可见声明作候选，同一目标返回 `supported`。只向 `evidence` 添加声明不会改变本条结果。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`sub_left_distrib` 用于 `heath_brown_k3_identity`

查询 `open:22`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.HeathBrownKit.heath_brown_k3_identity`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:222`）
- 候选：`Parity725.HeathBrownKit.sub_left_distrib`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:121`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- 候选结论 `D.mul a (Parity725.HeathBrownKit.sub D b c) = Parity725.HeathBrownKit.sub D (D.mul a b) (D.mul a c)` 不能推进目标 `lam = D.add (Parity725.HeathBrownKit.sub D (D.add (D.add (D.mul mu_le bigL) (D.mul mu_le bigL)) (D.mul mu_le bigL)) (D.add (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL)) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL))) (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL)`

## 已试方法

- 直接匹配（含 iff 两个方向和等式换边）与单次改写都不适用。（`conclusion_mismatch`）
- 除目标自身假设外，允许使用 38 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "open:22", "origin": "real_corpus", "goal": {"kind": "decl_type", "name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.CircleMethodSieveKit.chebyshev_exceptional_set_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.harman_decomposition_lower_bound", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.parity_symmetric_functional_vanishes", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.short2_finite_variance_transfer_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.CircleMethodSieveKit.variance_identity_int", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.ConsumerSample.vaughan_identity_shape", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.add_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_assoc", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.mul_comm", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.one_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.DirichletRing.zero_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_cancel_left", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_sub_swap", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.add_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.bilinear_breaks_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_from_add_neg_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_one_sub_sq_mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.eq_of_sub_eq_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k2_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.heath_brown_k4_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_one", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.mul_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_add_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.neg_zero", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.selberg_farkas_obstruction", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_eq_zero_iff", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_left_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.sub_right_distrib", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.vaughan_four_term_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, {"name": "Parity725.HeathBrownKit.zero_mul", "slot_id": "v4.36.0_mathlib-fc4f59e5"}], "hidden": [], "budget": {"max_depth": 1, "max_heartbeats_k": 20000}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 换用另一条可见声明作候选，同一目标返回 `supported`。只向 `evidence` 添加声明不会改变本条结果。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

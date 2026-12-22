# 补证：`heath_brown_k3_identity` 用于 `K3FromSquareTruncation`

查询 `k3-before-evidence`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.EvidenceCases.K3FromSquareTruncation`（`research/relation_evidence/lean/EvidenceCases.lean:12`）
- 候选：`Parity725.HeathBrownKit.heath_brown_k3_identity`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:222`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- `/h_trunc`：`D.mul (D.mul (Parity725.HeathBrownKit.sub D D.one (D.mul mu_le zeta)) (D.mul (Parity725.HeathBrownKit.sub D D.one (D.mul mu_le zeta)) (Parity725.HeathBrownKit.sub D D.one (D.mul mu_le zeta)))) lam = D.zero`（premise_unproved）

## 已试方法

- 结论可以匹配，但有前提没有来源。（`open_premises`）
- 除目标自身假设外，允许使用 0 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- `/h_lam_zeta`：local_hypothesis `_h_lam_zeta`

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "k3-before-evidence", "origin": "manual", "note": "删除必要补证：应指出缺 h_trunc", "goal": {"kind": "prop_def", "name": "Parity725.EvidenceCases.K3FromSquareTruncation", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 在 `evidence` 中加入新的可见声明后，同一目标与候选返回 `supported`。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`heath_brown_k3_identity` 用于 `K3WithoutLamZeta`

查询 `k3-premise-deleted`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.EvidenceCases.K3WithoutLamZeta`（`research/relation_evidence/lean/EvidenceCases.lean:22`）
- 候选：`Parity725.HeathBrownKit.heath_brown_k3_identity`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:222`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- `/h_lam_zeta`：`D.mul lam zeta = bigL`（premise_unproved）

## 已试方法

- 结论可以匹配，但有前提没有来源。（`open_premises`）
- 除目标自身假设外，允许使用 1 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- `/h_trunc`：visible_declaration `Parity725.EvidenceCases.cube_truncation_of_square`
- `/h_trunc/h_sq`：local_hypothesis `_h_sq`

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "k3-premise-deleted", "origin": "manual", "note": "目标中删去 h_lam_zeta", "goal": {"kind": "prop_def", "name": "Parity725.EvidenceCases.K3WithoutLamZeta", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.EvidenceCases.cube_truncation_of_square", "slot_id": "v4.36.0_mathlib-fc4f59e5"}]}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 在 `evidence` 中加入新的可见声明后，同一目标与候选返回 `supported`。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`heath_brown_k3_identity` 用于 `K3Reversed`

查询 `k3-reversed`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.EvidenceCases.K3Reversed`（`research/relation_evidence/lean/EvidenceCases.lean:41`）
- 候选：`Parity725.HeathBrownKit.heath_brown_k3_identity`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:222`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- 候选结论 `lam = D.add (Parity725.HeathBrownKit.sub D (D.add (D.add (D.mul mu_le bigL) (D.mul mu_le bigL)) (D.mul mu_le bigL)) (D.add (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL)) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL))) (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL)` 不能推进目标 `D.mul lam zeta = bigL`

## 已试方法

- 现有假设只匹配候选的结论，目标是候选的前提。单向定理不能反用。（`converse_only`）
- 除目标自身假设外，允许使用 1 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "k3-reversed", "origin": "manual", "note": "反向使用单向定理", "goal": {"kind": "prop_def", "name": "Parity725.EvidenceCases.K3Reversed", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.EvidenceCases.cube_truncation_of_square", "slot_id": "v4.36.0_mathlib-fc4f59e5"}]}]}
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

查询 `k3-reference-only`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.HeathBrownKit.heath_brown_k3_identity`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:222`）
- 候选：`Parity725.HeathBrownKit.neg_neg`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:69`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- 候选结论 `D.neg (D.neg a) = a` 不能推进目标 `lam = D.add (Parity725.HeathBrownKit.sub D (D.add (D.add (D.mul mu_le bigL) (D.mul mu_le bigL)) (D.mul mu_le bigL)) (D.add (D.add (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL)) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL))) (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL)`

## 已试方法

- 直接匹配（含 iff 两个方向和等式换边）与单次改写都不适用。（`conclusion_mismatch`）
- 除目标自身假设外，允许使用 0 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "k3-reference-only", "origin": "manual", "note": "证明引用了 neg_neg，但它的结论不能推进该目标", "goal": {"kind": "decl_type", "name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.neg_neg", "slot_id": "v4.36.0_mathlib-fc4f59e5"}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 换用另一条可见声明作候选，同一目标返回 `supported`。只向 `evidence` 添加声明不会改变本条结果。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

---

# 补证：`heath_brown_k3_identity` 用于 `K3FromSquareTruncation`

查询 `k3-budget`。证据不足不表示命题为假。

## 定位

- 目标：`Parity725.EvidenceCases.K3FromSquareTruncation`（`research/relation_evidence/lean/EvidenceCases.lean:12`）
- 候选：`Parity725.HeathBrownKit.heath_brown_k3_identity`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5/HeathBrownAlgebraicKit.lean:222`）
- 槽位：`v4.36.0_mathlib-fc4f59e5`，Lean 4.36.0

## 缺失的证据

- 超出搜索预算，未得出结论。

## 已试方法

- 超出搜索预算，未得出结论。（`budget_exhausted`）
- 除目标自身假设外，允许使用 1 条补证声明，见复现请求的 `evidence`。

已有来源的前提：

- 无

## 复现

把以下内容存为 `request.json`：

```json
{"schema": "pm725.relation-evidence.request/v1", "slot_id": "v4.36.0_mathlib-fc4f59e5", "queries": [{"id": "k3-budget", "origin": "manual", "note": "预算不足只能是证据不足", "goal": {"kind": "prop_def", "name": "Parity725.EvidenceCases.K3FromSquareTruncation", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "candidate": {"name": "Parity725.HeathBrownKit.heath_brown_k3_identity", "slot_id": "v4.36.0_mathlib-fc4f59e5"}, "evidence": [{"name": "Parity725.EvidenceCases.cube_truncation_of_square", "slot_id": "v4.36.0_mathlib-fc4f59e5"}], "budget": {"max_heartbeats_k": 1}}]}
```

```sh
python3 -m research.relation_evidence.cli check --request request.json --out-dir out
```

## 验收

- 提高 `budget` 后得到确定结论。在此之前不作任何数学判断。
- 不得依赖被隐藏的声明或目标自身，公理仅限 `propext`、`Classical.choice`、`Quot.sound`。
- 若该步在数学上不成立，提交反例或前提的否定，并说明适用范围。

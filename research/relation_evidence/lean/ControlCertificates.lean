import HeathBrownAlgebraicKit
import CircleMethodSieveKit

/-!
#45 对照变异体的证书。每条陈述由核验器从原定理机械生成，再与这里的定理类型比对：
证明了该陈述的记 `certified_true`，证明了其否定的记 `certified_invalid`。本文件不自报类别。

命名：`<算子>__<原定理>__<被改的前提>`。`converse` 把该前提与结论对调，`drop_premise` 删去该前提。
-/

namespace Parity725.ControlCertificates

open Parity725.HeathBrownKit Parity725.CircleMethodSieveKit

/-! ## 可证的变异体 -/

section
variable {R : Type} (D : DirichletRing R)

theorem converse__add_cancel_left__h {a b c : R} (h : b = c) : D.add a b = D.add a c := by rw [h]

theorem converse__eq_of_sub_eq_zero__h {a b : R} (h : a = b) : sub D a b = D.zero :=
  (sub_eq_zero_iff D a b).mpr h

theorem converse__eq_from_add_neg_eq_zero__h {a b : R} (h : a = b) : D.add a (D.neg b) = D.zero :=
  (sub_eq_zero_iff D a b).mpr h

private instance : Std.Associative D.add := ⟨D.add_assoc⟩
private instance : Std.Commutative D.add := ⟨D.add_comm⟩

/-- `(1 - x) z = z - x z`。 -/
private theorem one_sub_mul (x z : R) : D.mul (sub D D.one x) z = sub D z (D.mul x z) := by
  rw [sub_right_distrib, D.one_mul]

theorem converse__eq_of_one_sub_sq_mul_zero__h {x lam : R}
    (h : lam = sub D (D.add (D.mul x lam) (D.mul x lam)) (D.mul (D.mul x x) lam)) :
    D.mul (D.mul (sub D D.one x) (sub D D.one x)) lam = D.zero := by
  have key : D.mul (D.mul (sub D D.one x) (sub D D.one x)) lam =
      sub D lam (sub D (D.add (D.mul x lam) (D.mul x lam)) (D.mul (D.mul x x) lam)) := by
    rw [D.mul_assoc, one_sub_mul, one_sub_mul, sub_left_distrib, D.mul_assoc]
    simp only [sub, neg_add_distrib, neg_neg, D.add_assoc]
  rw [key]
  exact (sub_eq_zero_iff D _ _).mpr h

private theorem step (mu_le zeta bigL m z : R) :
    D.mul (D.mul mu_le zeta) (D.mul (D.mul m z) bigL) = D.mul (D.mul (D.mul m mu_le) (D.mul z zeta)) bigL := by
  rw [← D.mul_assoc]
  congr 1
  rw [D.mul_assoc, ← D.mul_assoc zeta, D.mul_comm zeta m, D.mul_assoc m, ← D.mul_assoc mu_le, D.mul_comm mu_le m,
    D.mul_comm zeta z]

private theorem third_step (mu_le zeta bigL : R) :
    D.mul (D.mul mu_le zeta) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) =
      D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL := step D ..

private theorem fourth_step (mu_le zeta bigL : R) :
    D.mul (D.mul mu_le zeta) (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL) =
      D.mul (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) mu_le) (D.mul (D.mul zeta zeta) zeta)) bigL := step D ..

private theorem first_step {mu_le lam zeta bigL : R} (h : D.mul lam zeta = bigL) :
    D.mul (D.mul mu_le zeta) lam = D.mul mu_le bigL := by
  rw [D.mul_assoc, D.mul_comm zeta lam, h]

private theorem second_step (mu_le zeta bigL : R) :
    D.mul (D.mul mu_le zeta) (D.mul mu_le bigL) = D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL := by
  rw [← D.mul_assoc, D.mul_assoc mu_le zeta mu_le, D.mul_comm zeta mu_le, ← D.mul_assoc mu_le mu_le zeta]

/-- 以 `x·lam = t1`、`x·t1 = t2`、`x·t2 = t3` 展开 `(1 - x)³ lam`。 -/
private theorem cube_expand {x lam t1 t2 t3 : R}
    (h1 : D.mul x lam = t1) (h2 : D.mul x t1 = t2) (h3 : D.mul x t2 = t3) :
    D.mul (D.mul (sub D D.one x) (D.mul (sub D D.one x) (sub D D.one x))) lam =
      sub D lam (D.add (sub D (D.add (D.add t1 t1) t1) (D.add (D.add t2 t2) t2)) t3) := by
  rw [D.mul_assoc, D.mul_assoc]
  simp only [one_sub_mul, sub_left_distrib, h1, h2, h3]
  simp only [sub, neg_add_distrib, neg_neg]
  ac_rfl

/-- 再乘一次 `1 - x`，得到 `(1 - x)⁴ lam`。 -/
private theorem fourth_expand {x lam t1 t2 t3 t4 : R}
    (h1 : D.mul x lam = t1) (h2 : D.mul x t1 = t2) (h3 : D.mul x t2 = t3) (h4 : D.mul x t3 = t4) :
    D.mul (D.mul (sub D D.one x) (D.mul (sub D D.one x) (D.mul (sub D D.one x) (sub D D.one x)))) lam =
      sub D lam (sub D (D.add
        (sub D (D.add (D.add t1 t1) (D.add t1 t1))
          (D.add (D.add (D.add t2 t2) (D.add t2 t2)) (D.add t2 t2)))
        (D.add (D.add t3 t3) (D.add t3 t3))) t4) := by
  rw [D.mul_assoc, cube_expand D h1 h2 h3, one_sub_mul]
  simp only [sub_left_distrib, D.left_distrib, h1, h2, h3, h4]
  simp only [sub, neg_add_distrib, neg_neg]
  ac_rfl

theorem converse__heath_brown_k2_identity__h_trunc (mu_le lam zeta bigL : R)
    (h_lam_zeta : D.mul lam zeta = bigL)
    (h : lam = sub D (D.add (D.mul mu_le bigL) (D.mul mu_le bigL)) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL)) :
    D.mul (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))) lam = D.zero := by
  apply converse__eq_of_one_sub_sq_mul_zero__h
  rw [D.mul_assoc (D.mul mu_le zeta) (D.mul mu_le zeta) lam, first_step D h_lam_zeta, second_step]
  exact h

theorem converse__heath_brown_k3_identity__h_trunc (mu_le lam zeta bigL : R)
    (h_lam_zeta : D.mul lam zeta = bigL)
    (h :
      let t1 := D.mul mu_le bigL
      let t2 := D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL
      let t3 := D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL
      lam = D.add (sub D (D.add (D.add t1 t1) t1) (D.add (D.add t2 t2) t2)) t3) :
    D.mul
      (D.mul (sub D D.one (D.mul mu_le zeta))
        (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))))
      lam = D.zero := by
  exact (cube_expand D (first_step D h_lam_zeta) (second_step D ..) (third_step D ..)).trans
    ((sub_eq_zero_iff D _ _).mpr h)

theorem converse__heath_brown_k4_identity__h_trunc (mu_le lam zeta bigL : R)
    (h_lam_zeta : D.mul lam zeta = bigL)
    (h :
      let t1 := D.mul mu_le bigL
      let t2 := D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL
      let t3 := D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL
      let t4 := D.mul (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) mu_le) (D.mul (D.mul zeta zeta) zeta)) bigL
      let two_t1 := D.add t1 t1
      let four_t1 := D.add two_t1 two_t1
      let two_t2 := D.add t2 t2
      let four_t2 := D.add two_t2 two_t2
      let six_t2 := D.add four_t2 two_t2
      let two_t3 := D.add t3 t3
      let four_t3 := D.add two_t3 two_t3
      lam = sub D (D.add (sub D four_t1 six_t2) four_t3) t4) :
    let w := sub D D.one (D.mul mu_le zeta)
    D.mul (D.mul w (D.mul w (D.mul w w))) lam = D.zero := by
  exact (fourth_expand D (first_step D h_lam_zeta) (second_step D ..) (third_step D ..) (fourth_step D ..)).trans
    ((sub_eq_zero_iff D _ _).mpr h)

end

theorem converse__harman_decomposition_lower_bound__hrec_le (main uncovered recovered target : Int)
    (_h_nn : 0 ≤ recovered) (_h_target : main - 2 * (uncovered - recovered) ≤ target)
    (h : main - 2 * uncovered ≤ target
      ∧ 0 ≤ uncovered - recovered
      ∧ main - 2 * (uncovered - recovered) ≤ main - 2 * uncovered + 2 * recovered
      ∧ (uncovered ≤ main / 2 → 0 ≤ target)) :
    recovered ≤ uncovered := by
  have := h.2.1
  omega

/-! ## 有反例的变异体 -/

local notation "Z" => intDirichletRing

theorem drop_premise__eq_of_sub_eq_zero__h :
    ¬ ∀ {R : Type} (_ : DirichletRing R) {a b : R}, a = b :=
  fun h => absurd (h Z (a := 0) (b := 1)) (by decide)

theorem drop_premise__eq_from_add_neg_eq_zero__h :
    ¬ ∀ {R : Type} (_ : DirichletRing R) {a b : R}, a = b :=
  fun h => absurd (h Z (a := 0) (b := 1)) (by decide)

theorem converse__heath_brown_k2_identity__h_lam_zeta :
    ¬ ∀ {R : Type} (D : DirichletRing R) (mu_le lam zeta bigL : R),
      D.mul (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))) lam = D.zero →
      lam = sub D (D.add (D.mul mu_le bigL) (D.mul mu_le bigL)) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) →
      D.mul lam zeta = bigL :=
  fun h => absurd (h Z 0 0 0 1 (by decide) (by decide)) (by decide)

theorem converse__heath_brown_k3_identity__h_lam_zeta :
    ¬ ∀ {R : Type} (D : DirichletRing R) (mu_le lam zeta bigL : R),
      D.mul
        (D.mul (sub D D.one (D.mul mu_le zeta))
          (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))))
        lam = D.zero →
      (let t1 := D.mul mu_le bigL
       let t2 := D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL
       let t3 := D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL
       lam = D.add (sub D (D.add (D.add t1 t1) t1) (D.add (D.add t2 t2) t2)) t3) →
      D.mul lam zeta = bigL :=
  fun h => absurd (h Z 0 0 0 1 (by decide) (by decide)) (by decide)

theorem converse__heath_brown_k4_identity__h_lam_zeta :
    ¬ ∀ {R : Type} (D : DirichletRing R) (mu_le lam zeta bigL : R),
      (let w := sub D D.one (D.mul mu_le zeta)
       D.mul (D.mul w (D.mul w (D.mul w w))) lam = D.zero) →
      (let t1 := D.mul mu_le bigL
       let t2 := D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL
       let t3 := D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL
       let t4 := D.mul (D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) mu_le) (D.mul (D.mul zeta zeta) zeta)) bigL
       let two_t1 := D.add t1 t1
       let four_t1 := D.add two_t1 two_t1
       let two_t2 := D.add t2 t2
       let four_t2 := D.add two_t2 two_t2
       let six_t2 := D.add four_t2 two_t2
       let two_t3 := D.add t3 t3
       let four_t3 := D.add two_t3 two_t3
       lam = sub D (D.add (sub D four_t1 six_t2) four_t3) t4) →
      D.mul lam zeta = bigL :=
  fun h => absurd (h Z 0 0 0 1 (by decide) (by decide)) (by decide)

section
/-- 四项 Vaughan 恒等式的结论。 -/
local macro "vaughan" D:ident : term => `(
  $(Lean.mkIdent `lam) = DirichletRing.add $D (sub $D (DirichletRing.add $D $(Lean.mkIdent `lam_le)
      (DirichletRing.mul $D $(Lean.mkIdent `mu_le) $(Lean.mkIdent `bigL)))
      (DirichletRing.mul $D (DirichletRing.mul $D $(Lean.mkIdent `lam_le) $(Lean.mkIdent `mu_le)) $(Lean.mkIdent `zeta)))
    (DirichletRing.mul $D (DirichletRing.mul $D $(Lean.mkIdent `lam_gt) $(Lean.mkIdent `mu_gt)) $(Lean.mkIdent `zeta)))

theorem converse__vaughan_four_term_identity__h_mu_split :
    ¬ ∀ {R : Type} (D : DirichletRing R) (mu mu_le mu_gt lam lam_le lam_gt zeta bigL : R),
      D.add lam_le lam_gt = lam → D.mul mu zeta = D.one → D.mul lam zeta = bigL → vaughan D →
      D.add mu_le mu_gt = mu :=
  fun h => absurd (h Z 1 0 0 0 0 0 1 0 (by decide) (by decide) (by decide) (by decide)) (by decide)

theorem converse__vaughan_four_term_identity__h_lam_split :
    ¬ ∀ {R : Type} (D : DirichletRing R) (mu mu_le mu_gt lam lam_le lam_gt zeta bigL : R),
      D.add mu_le mu_gt = mu → D.mul mu zeta = D.one → D.mul lam zeta = bigL → vaughan D →
      D.add lam_le lam_gt = lam :=
  fun h => absurd (h Z 1 1 0 0 1 0 1 0 (by decide) (by decide) (by decide) (by decide)) (by decide)

theorem converse__vaughan_four_term_identity__h_mu_inv :
    ¬ ∀ {R : Type} (D : DirichletRing R) (mu mu_le mu_gt lam lam_le lam_gt zeta bigL : R),
      D.add mu_le mu_gt = mu → D.add lam_le lam_gt = lam → D.mul lam zeta = bigL → vaughan D →
      D.mul mu zeta = D.one :=
  fun h => absurd (h Z 0 0 0 0 0 0 0 0 (by decide) (by decide) (by decide) (by decide)) (by decide)

theorem converse__vaughan_four_term_identity__h_lam_zeta :
    ¬ ∀ {R : Type} (D : DirichletRing R) (mu mu_le mu_gt lam lam_le lam_gt zeta bigL : R),
      D.add mu_le mu_gt = mu → D.add lam_le lam_gt = lam → D.mul mu zeta = D.one → vaughan D →
      D.mul lam zeta = bigL :=
  fun h => absurd (h Z 1 0 1 0 0 0 1 1 (by decide) (by decide) (by decide) (by decide)) (by decide)
end

theorem converse__bilinear_breaks_obstruction__h_break :
    ¬ ∀ {V : Type} (phi : V → Int) (dict : List V) (a_new : V),
      (¬ (∀ a ∈ a_new :: dict, phi a = 0)) → phi a_new ≠ 0 :=
  fun h => h (V := Int) id [1] 0 (fun k => absurd (k 1 (by simp)) (by decide)) rfl

/-! 以下三个缩写只为缩短 `selberg_farkas_obstruction` 各变异体的写法。 -/

abbrev Additive {V : Type} (add : V → V → V) (phi : V → Int) : Prop := ∀ a b, phi (add a b) = phi a + phi b
abbrev Homogeneous {V : Type} (smul : Int → V → V) (phi : V → Int) : Prop := ∀ c v, phi (smul c v) = c * phi v
abbrev Annihilates {V : Type} (phi : V → Int) (terms : List (Int × V)) : Prop := ∀ p ∈ terms, phi p.2 = 0

theorem converse__selberg_farkas_obstruction__h_zero :
    ¬ ∀ {V : Type} (zero : V) (add : V → V → V) (smul : Int → V → V) (phi : V → Int),
      Additive add phi → Homogeneous smul phi → ∀ (target : V), phi target ≠ 0 → ∀ (terms : List (Int × V)),
      Annihilates phi terms → linearCombo zero add smul terms ≠ target → phi zero = 0 :=
  fun h => absurd (h (V := Int) 1 (· + ·) (· * ·) id (fun _ _ => rfl) (fun _ _ => rfl) 2 (by decide) []
    (by simp [Annihilates]) (by simp [linearCombo])) (by decide)

theorem converse__selberg_farkas_obstruction__h_add :
    ¬ ∀ {V : Type} (zero : V) (add : V → V → V) (smul : Int → V → V) (phi : V → Int),
      phi zero = 0 → Homogeneous smul phi → ∀ (target : V), phi target ≠ 0 → ∀ (terms : List (Int × V)),
      Annihilates phi terms → linearCombo zero add smul terms ≠ target → Additive add phi :=
  fun h => absurd (h (V := Int) 0 (fun _ _ => 0) (· * ·) id rfl (fun _ _ => rfl) 1 (by decide) []
    (by simp [Annihilates]) (by simp [linearCombo]) 0 1) (by decide)

theorem converse__selberg_farkas_obstruction__h_smul :
    ¬ ∀ {V : Type} (zero : V) (add : V → V → V) (smul : Int → V → V) (phi : V → Int),
      phi zero = 0 → Additive add phi → ∀ (target : V), phi target ≠ 0 → ∀ (terms : List (Int × V)),
      Annihilates phi terms → linearCombo zero add smul terms ≠ target → Homogeneous smul phi :=
  fun h => absurd (h (V := Int) 0 (· + ·) (fun _ _ => 1) id rfl (fun _ _ => rfl) 1 (by decide) []
    (by simp [Annihilates]) (by simp [linearCombo]) 0 0) (by decide)

theorem converse__selberg_farkas_obstruction__h_target :
    ¬ ∀ {V : Type} (zero : V) (add : V → V → V) (smul : Int → V → V) (phi : V → Int),
      phi zero = 0 → Additive add phi → Homogeneous smul phi → ∀ (target : V) (terms : List (Int × V)),
      Annihilates phi terms → linearCombo zero add smul terms ≠ target → phi target ≠ 0 :=
  fun h => h (V := Int) 0 (· + ·) (· * ·) (fun _ => 0) rfl (fun _ _ => rfl) (fun _ _ => by simp) 1 []
    (by simp [Annihilates]) (by simp [linearCombo]) rfl

theorem converse__selberg_farkas_obstruction__h_annih :
    ¬ ∀ {V : Type} (zero : V) (add : V → V → V) (smul : Int → V → V) (phi : V → Int),
      phi zero = 0 → Additive add phi → Homogeneous smul phi → ∀ (target : V), phi target ≠ 0 →
      ∀ (terms : List (Int × V)), linearCombo zero add smul terms ≠ target → Annihilates phi terms :=
  fun h => absurd (h (V := Int) 0 (· + ·) (· * ·) id rfl (fun _ _ => rfl) (fun _ _ => rfl) 2 (by decide) [(1, 1)]
    (by simp [linearCombo]) (1, 1) (by simp)) (by decide)

theorem converse__chebyshev_exceptional_set_bound__hd :
    ¬ ∀ (delta : Int) (xs : List Int), delta * delta * countExceeding delta xs ≤ sumSqList xs → 0 ≤ delta :=
  fun h => absurd (h (-1) [] (by decide)) (by decide)

theorem converse__harman_decomposition_lower_bound__hrec_nn :
    ¬ ∀ (main uncovered recovered target : Int), recovered ≤ uncovered →
      main - 2 * (uncovered - recovered) ≤ target →
      (main - 2 * uncovered ≤ target
        ∧ 0 ≤ uncovered - recovered
        ∧ main - 2 * (uncovered - recovered) ≤ main - 2 * uncovered + 2 * recovered
        ∧ (uncovered ≤ main / 2 → 0 ≤ target)) → 0 ≤ recovered :=
  fun h => absurd (h 0 0 (-1) 0 (by decide) (by decide) (by decide)) (by decide)

theorem converse__harman_decomposition_lower_bound__htarget :
    ¬ ∀ (main uncovered recovered target : Int), 0 ≤ recovered → recovered ≤ uncovered →
      (main - 2 * uncovered ≤ target
        ∧ 0 ≤ uncovered - recovered
        ∧ main - 2 * (uncovered - recovered) ≤ main - 2 * uncovered + 2 * recovered
        ∧ (uncovered ≤ main / 2 → 0 ≤ target)) → main - 2 * (uncovered - recovered) ≤ target :=
  fun h => absurd (h 0 1 1 (-1) (by decide) (by decide) (by decide)) (by decide)

theorem converse__short2_finite_variance_transfer_int__hd :
    ¬ ∀ (N d uCount sumR sumDiag sumOffDiag kappa : Int),
      2 * uCount ≤ N → (10 - kappa) * N * d ≤ 10 * sumR → 10 * sumDiag ≤ kappa * N * (d * d) →
      sumOffDiag ≤ (4 - kappa) * N * (d * d) →
      10 * (sumDiag + sumOffDiag - 4 * d * sumR + 4 * (d * d) * uCount) ≤ (20 - 5 * kappa) * N * (d * d) → 0 < d :=
  fun h => absurd (h 0 0 0 0 0 0 0 (by decide) (by decide) (by decide) (by decide) (by decide)) (by decide)

theorem converse__short2_finite_variance_transfer_int__hu :
    ¬ ∀ (N d uCount sumR sumDiag sumOffDiag kappa : Int),
      0 < d → (10 - kappa) * N * d ≤ 10 * sumR → 10 * sumDiag ≤ kappa * N * (d * d) →
      sumOffDiag ≤ (4 - kappa) * N * (d * d) →
      10 * (sumDiag + sumOffDiag - 4 * d * sumR + 4 * (d * d) * uCount) ≤ (20 - 5 * kappa) * N * (d * d) →
      2 * uCount ≤ N :=
  fun h => absurd (h 0 1 1 1 0 0 0 (by decide) (by decide) (by decide) (by decide) (by decide)) (by decide)

theorem converse__short2_finite_variance_transfer_int__hmean :
    ¬ ∀ (N d uCount sumR sumDiag sumOffDiag kappa : Int),
      0 < d → 2 * uCount ≤ N → 10 * sumDiag ≤ kappa * N * (d * d) → sumOffDiag ≤ (4 - kappa) * N * (d * d) →
      10 * (sumDiag + sumOffDiag - 4 * d * sumR + 4 * (d * d) * uCount) ≤ (20 - 5 * kappa) * N * (d * d) →
      (10 - kappa) * N * d ≤ 10 * sumR :=
  fun h => absurd (h 1 1 0 0 0 0 0 (by decide) (by decide) (by decide) (by decide) (by decide)) (by decide)

theorem converse__short2_finite_variance_transfer_int__hdiag :
    ¬ ∀ (N d uCount sumR sumDiag sumOffDiag kappa : Int),
      0 < d → 2 * uCount ≤ N → (10 - kappa) * N * d ≤ 10 * sumR → sumOffDiag ≤ (4 - kappa) * N * (d * d) →
      10 * (sumDiag + sumOffDiag - 4 * d * sumR + 4 * (d * d) * uCount) ≤ (20 - 5 * kappa) * N * (d * d) →
      10 * sumDiag ≤ kappa * N * (d * d) :=
  fun h => absurd (h 1 1 0 1 1 0 0 (by decide) (by decide) (by decide) (by decide) (by decide)) (by decide)

theorem converse__short2_finite_variance_transfer_int__hoff :
    ¬ ∀ (N d uCount sumR sumDiag sumOffDiag kappa : Int),
      0 < d → 2 * uCount ≤ N → (10 - kappa) * N * d ≤ 10 * sumR → 10 * sumDiag ≤ kappa * N * (d * d) →
      10 * (sumDiag + sumOffDiag - 4 * d * sumR + 4 * (d * d) * uCount) ≤ (20 - 5 * kappa) * N * (d * d) →
      sumOffDiag ≤ (4 - kappa) * N * (d * d) :=
  fun h => absurd (h 1 1 0 2 0 5 0 (by decide) (by decide) (by decide) (by decide) (by decide)) (by decide)

end Parity725.ControlCertificates

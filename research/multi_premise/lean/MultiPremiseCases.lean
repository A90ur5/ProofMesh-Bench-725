import HeathBrownAlgebraicKit
import EvidenceCases

/-!
#59（INT-1）的人工对照声明：替代来源、互为前提的补证、引用目标的补证、引用被隐藏声明的补证、对调 `h_trunc` 的目标。
全部为人工编写的公开开发材料，不计入真实语料的自动增益，也不是任何题目的答案。
-/

namespace Parity725.MultiPremiseCases

open Parity725.HeathBrownKit

/-- 替代来源：陈述与 `EvidenceCases.cube_truncation_of_square` 相同，证明不引用它。 -/
theorem cube_truncation_alt {R : Type} (D : DirichletRing R) (mu_le lam zeta : R)
    (h_sq : D.mul (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))) lam = D.zero) :
    D.mul
      (D.mul (sub D D.one (D.mul mu_le zeta))
        (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))))
      lam = D.zero := by
  rw [D.mul_assoc, h_sq, mul_zero]

/-- 循环对照（一）：由左结合的三次截断推出右结合的三次截断。 -/
theorem cube_truncation_from_left_assoc {R : Type} (D : DirichletRing R) (mu_le lam zeta : R)
    (h_left :
      D.mul
        (D.mul (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta)))
          (sub D D.one (D.mul mu_le zeta)))
        lam = D.zero) :
    D.mul
      (D.mul (sub D D.one (D.mul mu_le zeta))
        (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))))
      lam = D.zero := by
  rw [← D.mul_assoc (sub D D.one (D.mul mu_le zeta))]
  exact h_left

/-- 循环对照（二）：反过来，由右结合的三次截断推出左结合的。两条互为前提，都没有独立来源。 -/
theorem left_assoc_from_cube_truncation {R : Type} (D : DirichletRing R) (mu_le lam zeta : R)
    (h_right :
      D.mul
        (D.mul (sub D D.one (D.mul mu_le zeta))
          (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))))
        lam = D.zero) :
    D.mul
      (D.mul (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta)))
        (sub D D.one (D.mul mu_le zeta)))
      lam = D.zero := by
  rw [D.mul_assoc (sub D D.one (D.mul mu_le zeta))]
  exact h_right

/-- 循环对照（三）：补证的证明里引用了目标定理 `EvidenceCases.goal_restated`。 -/
theorem cube_truncation_via_goal {R : Type} (D : DirichletRing R) (mu_le lam zeta bigL : R)
    (h_lam_zeta : D.mul lam zeta = bigL)
    (h_sq : D.mul (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))) lam = D.zero) :
    D.mul
      (D.mul (sub D D.one (D.mul mu_le zeta))
        (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))))
      lam = D.zero :=
  have _used_goal := Parity725.EvidenceCases.goal_restated D mu_le lam zeta bigL h_lam_zeta h_sq
  Parity725.EvidenceCases.cube_truncation_of_square D mu_le lam zeta h_sq

/-- 对调 `h_trunc`：保留 `h_lam_zeta`，由 k = 3 恒等式的结论反推三次截断。 -/
def K3ReversedTrunc : Prop :=
  ∀ {R : Type} (D : DirichletRing R) (mu_le lam zeta bigL : R)
    (_h_lam_zeta : D.mul lam zeta = bigL)
    (_h_identity :
      let t1 := D.mul mu_le bigL
      let t2 := D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL
      let t3 := D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL
      lam = D.add (sub D (D.add (D.add t1 t1) t1) (D.add (D.add t2 t2) t2)) t3),
    D.mul
      (D.mul (sub D D.one (D.mul mu_le zeta))
        (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))))
      lam = D.zero

/-- 隐藏来源对照：陈述与 `cube_truncation_alt` 相同，但证明里引用了 k = 3 恒等式本身。
k = 3 恒等式被遮蔽时，这条声明不能充当 `h_trunc` 的来源。 -/
theorem cube_truncation_via_hidden {R : Type} (D : DirichletRing R) (mu_le lam zeta : R)
    (h_sq : D.mul (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))) lam = D.zero) :
    D.mul
      (D.mul (sub D D.one (D.mul mu_le zeta))
        (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))))
      lam = D.zero :=
  have _used_hidden := @heath_brown_k3_identity R D mu_le lam zeta
  Parity725.EvidenceCases.cube_truncation_of_square D mu_le lam zeta h_sq

end Parity725.MultiPremiseCases

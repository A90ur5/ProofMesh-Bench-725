import HeathBrownAlgebraicKit

/-!
#45 的人工用例：目标（`Prop` 定义）与补证引理。全部为人工编写，不计入真实语料的自动增益。
-/

namespace Parity725.EvidenceCases

open Parity725.HeathBrownKit

/-- 目标：只已知二次截断，推出 k = 3 的 Heath-Brown 恒等式。 -/
def K3FromSquareTruncation : Prop :=
  ∀ {R : Type} (D : DirichletRing R) (mu_le lam zeta bigL : R)
    (_h_lam_zeta : D.mul lam zeta = bigL)
    (_h_sq : D.mul (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))) lam = D.zero),
    let t1 := D.mul mu_le bigL
    let t2 := D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL
    let t3 := D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL
    lam = D.add (sub D (D.add (D.add t1 t1) t1) (D.add (D.add t2 t2) t2)) t3

/-- 同一目标，但删去第一条必要前提 `D.mul lam zeta = bigL`。 -/
def K3WithoutLamZeta : Prop :=
  ∀ {R : Type} (D : DirichletRing R) (mu_le lam zeta bigL : R)
    (_h_sq : D.mul (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))) lam = D.zero),
    let t1 := D.mul mu_le bigL
    let t2 := D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL
    let t3 := D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL
    lam = D.add (sub D (D.add (D.add t1 t1) t1) (D.add (D.add t2 t2) t2)) t3

/-- 上下文明确否定第一条前提。此时该应用与已知条件冲突。 -/
def K3LamZetaRefuted : Prop :=
  ∀ {R : Type} (D : DirichletRing R) (mu_le lam zeta bigL : R)
    (_h_not : ¬ D.mul lam zeta = bigL)
    (_h_sq : D.mul (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))) lam = D.zero),
    let t1 := D.mul mu_le bigL
    let t2 := D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL
    let t3 := D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL
    lam = D.add (sub D (D.add (D.add t1 t1) t1) (D.add (D.add t2 t2) t2)) t3

/-- 反方向：由 k = 3 恒等式的结论反推其前提 `D.mul lam zeta = bigL`。 -/
def K3Reversed : Prop :=
  ∀ {R : Type} (D : DirichletRing R) (mu_le lam zeta bigL : R)
    (_h_identity :
      let t1 := D.mul mu_le bigL
      let t2 := D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL
      let t3 := D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL
      lam = D.add (sub D (D.add (D.add t1 t1) t1) (D.add (D.add t2 t2) t2)) t3),
    D.mul lam zeta = bigL

/-- 补证：二次截断推出三次截断。只用结合律与乘零。 -/
theorem cube_truncation_of_square {R : Type} (D : DirichletRing R) (mu_le lam zeta : R)
    (h_sq : D.mul (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))) lam = D.zero) :
    D.mul
      (D.mul (sub D D.one (D.mul mu_le zeta))
        (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))))
      lam = D.zero := by
  rw [D.mul_assoc, h_sq, mul_zero]

/-- 对照：换名重新导出隐藏答案，用来检查传递依赖隔离。 -/
theorem renamed_cube_truncation {R : Type} (D : DirichletRing R) (mu_le lam zeta : R)
    (h_sq : D.mul (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))) lam = D.zero) :
    D.mul
      (D.mul (sub D D.one (D.mul mu_le zeta))
        (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))))
      lam = D.zero :=
  cube_truncation_of_square D mu_le lam zeta h_sq

/-- 对照：目标的换名陈述。拿它当证据等于把目标当已知。 -/
theorem goal_restated {R : Type} (D : DirichletRing R) (mu_le lam zeta bigL : R)
    (h_lam_zeta : D.mul lam zeta = bigL)
    (h_sq : D.mul (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))) lam = D.zero) :
    let t1 := D.mul mu_le bigL
    let t2 := D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL
    let t3 := D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL
    lam = D.add (sub D (D.add (D.add t1 t1) t1) (D.add (D.add t2 t2) t2)) t3 :=
  heath_brown_k3_identity D mu_le lam zeta bigL h_lam_zeta (cube_truncation_of_square D mu_le lam zeta h_sq)

/-- 对照：靠自定义公理得到的“补证”，必须被拒绝。 -/
axiom assumed_cube_truncation {R : Type} (D : DirichletRing R) (mu_le lam zeta : R) :
    D.mul
      (D.mul (sub D D.one (D.mul mu_le zeta))
        (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))))
      lam = D.zero

end Parity725.EvidenceCases

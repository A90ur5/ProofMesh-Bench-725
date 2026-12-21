-- ProofMesh-Bench-725 Lean 4.36.0 Algebraic Kit (unconditional, zero sorry, zero custom axioms).
--
-- Proves four foundational algebraic identities used by `pm-math-core`:
--   1. `vaughan_four_term_identity` (exact four-term Vaughan split)
--   2. `heath_brown_k2_identity`    (generalized Heath-Brown identity, k = 2)
--   3. `heath_brown_k3_identity`    (generalized Heath-Brown identity, k = 3)
--   4. `selberg_farkas_obstruction` (exact linear-span parity obstruction certificate)
--
-- Stated over an abstract commutative ring `DirichletRing` (zero Mathlib cold-build
-- dependency); downstream Mathlib users instantiate it directly with `ArithmeticFunction`.

namespace Parity725.HeathBrownKit

/-- Minimal commutative ring capturing Dirichlet convolution algebra. -/
structure DirichletRing (R : Type) where
  zero : R
  one : R
  add : R → R → R
  neg : R → R
  mul : R → R → R
  add_assoc : ∀ a b c, add (add a b) c = add a (add b c)
  add_comm : ∀ a b, add a b = add b a
  zero_add : ∀ a, add zero a = a
  add_neg : ∀ a, add a (neg a) = zero
  mul_assoc : ∀ a b c, mul (mul a b) c = mul a (mul b c)
  mul_comm : ∀ a b, mul a b = mul b a
  one_mul : ∀ a, mul one a = a
  left_distrib : ∀ a b c, mul a (add b c) = add (mul a b) (mul a c)

variable {R : Type} (D : DirichletRing R)

def sub (a b : R) : R := D.add a (D.neg b)

theorem add_zero (a : R) : D.add a D.zero = a := by
  rw [D.add_comm, D.zero_add]

theorem neg_add (a : R) : D.add (D.neg a) a = D.zero := by
  rw [D.add_comm, D.add_neg]

theorem mul_one (a : R) : D.mul a D.one = a := by
  rw [D.mul_comm, D.one_mul]

theorem right_distrib (a b c : R) : D.mul (D.add a b) c = D.add (D.mul a c) (D.mul b c) := by
  rw [D.mul_comm, D.left_distrib, D.mul_comm c a, D.mul_comm c b]

theorem mul_zero (a : R) : D.mul a D.zero = D.zero := by
  have h1 : D.add (D.mul a D.zero) (D.mul a D.zero) = D.mul a D.zero := by
    rw [← D.left_distrib, D.zero_add]
  have h2 := congrArg (fun x => D.add x (D.neg (D.mul a D.zero))) h1
  rw [D.add_assoc, D.add_neg, add_zero] at h2
  exact h2

theorem zero_mul (a : R) : D.mul D.zero a = D.zero := by
  rw [D.mul_comm, mul_zero]

theorem mul_neg (a b : R) : D.mul a (D.neg b) = D.neg (D.mul a b) := by
  have h : D.add (D.mul a b) (D.mul a (D.neg b)) = D.zero := by
    rw [← D.left_distrib, D.add_neg, mul_zero]
  have h2 := congrArg (fun x => D.add (D.neg (D.mul a b)) x) h
  rw [← D.add_assoc, neg_add, D.zero_add, add_zero] at h2
  exact h2

theorem neg_mul (a b : R) : D.mul (D.neg a) b = D.neg (D.mul a b) := by
  rw [D.mul_comm, mul_neg, D.mul_comm]

theorem neg_neg (a : R) : D.neg (D.neg a) = a := by
  have h := D.add_neg (D.neg a)
  have h2 := congrArg (fun x => D.add a x) h
  rw [← D.add_assoc, D.add_neg, D.zero_add, add_zero] at h2
  exact h2

theorem neg_add_distrib (a b : R) : D.neg (D.add a b) = D.add (D.neg a) (D.neg b) := by
  have h : D.add (D.add a b) (D.add (D.neg a) (D.neg b)) = D.zero := by
    calc
      D.add (D.add a b) (D.add (D.neg a) (D.neg b))
          = D.add a (D.add b (D.add (D.neg a) (D.neg b))) := D.add_assoc ..
      _ = D.add a (D.add (D.add b (D.neg b)) (D.neg a)) := by
            congr 1
            rw [D.add_comm (D.neg a) (D.neg b), ← D.add_assoc]
      _ = D.add a (D.neg a) := by rw [D.add_neg, D.zero_add]
      _ = D.zero := D.add_neg a
  have h2 := congrArg (fun x => D.add (D.neg (D.add a b)) x) h
  rw [← D.add_assoc, neg_add, D.zero_add, add_zero] at h2
  exact h2.symm

theorem neg_zero : D.neg D.zero = D.zero := by
  have h := D.add_neg D.zero
  rw [D.zero_add] at h
  exact h

theorem sub_eq_zero_iff (a b : R) : sub D a b = D.zero ↔ a = b := by
  constructor
  · intro h
    have h2 := congrArg (fun x => D.add x b) h
    simp only [sub] at h2
    rw [D.add_assoc, neg_add, add_zero, D.zero_add] at h2
    exact h2
  · intro h
    rw [h]
    exact D.add_neg b

theorem eq_of_sub_eq_zero {a b : R} (h : sub D a b = D.zero) : a = b :=
  (sub_eq_zero_iff D a b).mp h

theorem add_cancel_left {a b c : R} (h : D.add a b = D.add a c) : b = c := by
  have h2 := congrArg (fun x => D.add (D.neg a) x) h
  rw [← D.add_assoc, ← D.add_assoc, neg_add, D.zero_add, D.zero_add] at h2
  exact h2

theorem eq_from_add_neg_eq_zero {a b : R} (h : D.add a (D.neg b) = D.zero) : a = b :=
  eq_of_sub_eq_zero D h

theorem sub_right_distrib (a b c : R) :
    D.mul (sub D a b) c = sub D (D.mul a c) (D.mul b c) := by
  simp only [sub]
  rw [right_distrib, neg_mul]

theorem sub_left_distrib (a b c : R) :
    D.mul a (sub D b c) = sub D (D.mul a b) (D.mul a c) := by
  simp only [sub]
  rw [D.left_distrib, mul_neg]

theorem add_sub_swap (a b c : R) :
    D.add (sub D a b) c = sub D (D.add a c) b := by
  simp only [sub]
  rw [D.add_assoc, D.add_comm (D.neg b) c, ← D.add_assoc]

theorem eq_of_one_sub_sq_mul_zero {x lam : R}
    (h : D.mul (D.mul (sub D D.one x) (sub D D.one x)) lam = D.zero) :
    lam = sub D (D.add (D.mul x lam) (D.mul x lam)) (D.mul (D.mul x x) lam) := by
  -- Expand (1 - x) * (1 - x) * lam = lam - (x*lam + x*lam) + x*x*lam = 0
  have expand :
      D.mul (D.mul (sub D D.one x) (sub D D.one x)) lam =
        sub D lam (sub D (D.add (D.mul x lam) (D.mul x lam)) (D.mul (D.mul x x) lam)) := by
    calc
      D.mul (D.mul (sub D D.one x) (sub D D.one x)) lam
          = D.mul (sub D D.one x) (D.mul (sub D D.one x) lam) := D.mul_assoc ..
      _ = D.mul (sub D D.one x) (sub D lam (D.mul x lam)) := by
            rw [sub_right_distrib D D.one x lam, D.one_mul]
      _ = sub D (sub D lam (D.mul x lam)) (D.mul x (sub D lam (D.mul x lam))) := by
            rw [sub_right_distrib D D.one x (sub D lam (D.mul x lam)), D.one_mul]
      _ = sub D (sub D lam (D.mul x lam)) (sub D (D.mul x lam) (D.mul x (D.mul x lam))) := by
            rw [sub_left_distrib]
      _ = sub D lam (sub D (D.add (D.mul x lam) (D.mul x lam)) (D.mul (D.mul x x) lam)) := by
            simp only [sub]
            rw [neg_add_distrib, neg_neg, ← D.mul_assoc x x lam, neg_add_distrib, neg_neg]
            rw [D.add_assoc lam]
            congr 1
            rw [← D.add_assoc (D.neg (D.mul x lam)) (D.neg (D.mul x lam)) (D.mul (D.mul x x) lam)]
            rw [neg_add_distrib]
  rw [expand] at h
  exact eq_of_sub_eq_zero D h

/-- Theorem 1: Exact algebraic four-term Vaughan identity. -/
theorem vaughan_four_term_identity
    (mu mu_le mu_gt lam lam_le lam_gt zeta bigL : R)
    (h_mu_split : D.add mu_le mu_gt = mu)
    (h_lam_split : D.add lam_le lam_gt = lam)
    (h_mu_inv : D.mul mu zeta = D.one)
    (h_lam_zeta : D.mul lam zeta = bigL) :
    lam = D.add (sub D (D.add lam_le (D.mul mu_le bigL)) (D.mul (D.mul lam_le mu_le) zeta))
                (D.mul (D.mul lam_gt mu_gt) zeta) := by
  have h1 : D.mul mu_le bigL = D.mul lam (D.mul mu_le zeta) := by
    calc
      D.mul mu_le bigL = D.mul mu_le (D.mul lam zeta) := by rw [← h_lam_zeta]
      _ = D.mul (D.mul mu_le lam) zeta := (D.mul_assoc ..).symm
      _ = D.mul (D.mul lam mu_le) zeta := by rw [D.mul_comm mu_le lam]
      _ = D.mul lam (D.mul mu_le zeta) := D.mul_assoc ..
  have h_sub_t :
      sub D (D.mul mu_le bigL) (D.mul (D.mul lam_le mu_le) zeta) =
        D.mul lam_gt (D.mul mu_le zeta) := by
    rw [h1, ← h_lam_split, right_distrib, D.mul_assoc lam_le mu_le zeta]
    simp only [sub]
    rw [D.add_comm (D.mul lam_le (D.mul mu_le zeta)), D.add_assoc, D.add_neg, add_zero]
  have h_tail :
      D.add (D.mul lam_gt (D.mul mu_le zeta)) (D.mul (D.mul lam_gt mu_gt) zeta) = lam_gt := by
    rw [D.mul_assoc lam_gt mu_gt zeta, ← D.left_distrib, ← right_distrib, h_mu_split, h_mu_inv, mul_one]
  calc
    lam = D.add lam_le lam_gt := h_lam_split.symm
    _ = D.add lam_le (D.add (D.mul lam_gt (D.mul mu_le zeta)) (D.mul (D.mul lam_gt mu_gt) zeta)) := by
          rw [h_tail]
    _ = D.add (D.add lam_le (D.mul lam_gt (D.mul mu_le zeta))) (D.mul (D.mul lam_gt mu_gt) zeta) :=
          (D.add_assoc ..).symm
    _ = D.add (D.add lam_le (sub D (D.mul mu_le bigL) (D.mul (D.mul lam_le mu_le) zeta)))
              (D.mul (D.mul lam_gt mu_gt) zeta) := by rw [← h_sub_t]
    _ = D.add (sub D (D.add lam_le (D.mul mu_le bigL)) (D.mul (D.mul lam_le mu_le) zeta))
              (D.mul (D.mul lam_gt mu_gt) zeta) := by
          simp only [sub]
          rw [← D.add_assoc lam_le (D.mul mu_le bigL)]

/-- Theorem 2: Exact generalized Heath-Brown identity for `k = 2` on `n < z^2`. -/
theorem heath_brown_k2_identity
    (mu_le lam zeta bigL : R)
    (h_lam_zeta : D.mul lam zeta = bigL)
    (h_trunc :
      D.mul (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))) lam = D.zero) :
    lam =
      sub D
        (D.add (D.mul mu_le bigL) (D.mul mu_le bigL))
        (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) := by
  have h := eq_of_one_sub_sq_mul_zero D h_trunc
  have h_xl : D.mul (D.mul mu_le zeta) lam = D.mul mu_le bigL := by
    rw [D.mul_assoc, D.mul_comm zeta lam, h_lam_zeta]
  have h_xxl :
      D.mul (D.mul (D.mul mu_le zeta) (D.mul mu_le zeta)) lam =
        D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL := by
    calc
      D.mul (D.mul (D.mul mu_le zeta) (D.mul mu_le zeta)) lam
          = D.mul (D.mul mu_le zeta) (D.mul (D.mul mu_le zeta) lam) := D.mul_assoc ..
      _ = D.mul (D.mul mu_le zeta) (D.mul mu_le bigL) := by rw [h_xl]
      _ = D.mul (D.mul (D.mul mu_le zeta) mu_le) bigL := (D.mul_assoc ..).symm
      _ = D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL := by
            congr 1
            rw [D.mul_assoc, D.mul_comm zeta mu_le, ← D.mul_assoc]
  rw [h_xl, h_xxl] at h
  exact h

/-- Theorem 3: Exact generalized Heath-Brown identity for `k = 3` on `n < z^3`. -/
theorem heath_brown_k3_identity
    (mu_le lam zeta bigL : R)
    (h_lam_zeta : D.mul lam zeta = bigL)
    (h_trunc :
      D.mul
        (D.mul (sub D D.one (D.mul mu_le zeta))
          (D.mul (sub D D.one (D.mul mu_le zeta)) (sub D D.one (D.mul mu_le zeta))))
        lam = D.zero) :
    let t1 := D.mul mu_le bigL
    let t2 := D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL
    let t3 := D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL
    lam = D.add (sub D (D.add (D.add t1 t1) t1) (D.add (D.add t2 t2) t2)) t3 := by
  intro t1 t2 t3
  let x := D.mul mu_le zeta
  have hx1 : D.mul x lam = t1 := by
    change D.mul (D.mul mu_le zeta) lam = D.mul mu_le bigL
    rw [D.mul_assoc, D.mul_comm zeta lam, h_lam_zeta]
  have hx2 : D.mul x t1 = t2 := by
    change D.mul (D.mul mu_le zeta) (D.mul mu_le bigL) =
      D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL
    rw [← D.mul_assoc, D.mul_assoc mu_le zeta mu_le, D.mul_comm zeta mu_le, ← D.mul_assoc mu_le mu_le zeta]
  have hx3 : D.mul x t2 = t3 := by
    change D.mul (D.mul mu_le zeta) (D.mul (D.mul (D.mul mu_le mu_le) zeta) bigL) =
      D.mul (D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta)) bigL
    rw [← D.mul_assoc]
    congr 1
    calc
      D.mul (D.mul mu_le zeta) (D.mul (D.mul mu_le mu_le) zeta)
          = D.mul mu_le (D.mul zeta (D.mul (D.mul mu_le mu_le) zeta)) := D.mul_assoc ..
      _ = D.mul mu_le (D.mul (D.mul mu_le mu_le) (D.mul zeta zeta)) := by
            congr 1
            rw [← D.mul_assoc zeta, D.mul_comm zeta (D.mul mu_le mu_le), D.mul_assoc]
      _ = D.mul (D.mul mu_le (D.mul mu_le mu_le)) (D.mul zeta zeta) := (D.mul_assoc ..).symm
      _ = D.mul (D.mul (D.mul mu_le mu_le) mu_le) (D.mul zeta zeta) := by
            congr 1
            rw [← D.mul_assoc]
  -- Expand (1 - x) * (1 - x) * lam = lam - 2*t1 + t2
  let y := sub D lam (sub D (D.add t1 t1) t2)
  have hy_eq : D.mul (D.mul (sub D D.one x) (sub D D.one x)) lam = y := by
    calc
      D.mul (D.mul (sub D D.one x) (sub D D.one x)) lam
          = D.mul (sub D D.one x) (sub D lam (D.mul x lam)) := by
              rw [D.mul_assoc, sub_right_distrib D D.one x lam, D.one_mul]
      _ = D.mul (sub D D.one x) (sub D lam t1) := by rw [hx1]
      _ = sub D (sub D lam t1) (D.mul x (sub D lam t1)) := by
            rw [sub_right_distrib D D.one x (sub D lam t1), D.one_mul]
      _ = sub D (sub D lam t1) (sub D (D.mul x lam) (D.mul x t1)) := by
            rw [sub_left_distrib]
      _ = sub D (sub D lam t1) (sub D t1 t2) := by rw [hx1, hx2]
      _ = y := by
            simp only [y, sub]
            rw [neg_add_distrib, neg_neg, neg_add_distrib, neg_neg]
            rw [D.add_assoc lam]
            congr 1
            rw [← D.add_assoc (D.neg t1) (D.neg t1) t2]
            rw [neg_add_distrib]
  -- Apply (1 - x) * y = 0
  have hxy : D.mul (sub D D.one x) y = D.zero := by
    calc
      D.mul (sub D D.one x) y
          = D.mul (sub D D.one x) (D.mul (D.mul (sub D D.one x) (sub D D.one x)) lam) := by
              rw [hy_eq]
      _ = D.mul (D.mul (sub D D.one x) (D.mul (sub D D.one x) (sub D D.one x))) lam := by
              rw [← D.mul_assoc (sub D D.one x), ← D.mul_assoc (sub D D.one x), D.mul_assoc (sub D D.one x)]
      _ = D.zero := h_trunc
  rw [sub_right_distrib, D.one_mul] at hxy
  have h_y_eq_xy : y = D.mul x y := eq_of_sub_eq_zero D hxy
  have h_xy_val : D.mul x y = sub D t1 (sub D (D.add t2 t2) t3) := by
    calc
      D.mul x y = D.mul x (sub D lam (sub D (D.add t1 t1) t2)) := rfl
      _ = sub D (D.mul x lam) (D.mul x (sub D (D.add t1 t1) t2)) := sub_left_distrib ..
      _ = sub D t1 (sub D (D.mul x (D.add t1 t1)) (D.mul x t2)) := by
            rw [hx1, sub_left_distrib]
      _ = sub D t1 (sub D (D.add (D.mul x t1) (D.mul x t1)) t3) := by
            rw [D.left_distrib, hx2, hx3]
      _ = sub D t1 (sub D (D.add t2 t2) t3) := by rw [hx2]
  rw [h_xy_val] at h_y_eq_xy
  -- From `lam - (2*t1 - t2) = t1 - (2*t2 - t3)`, isolate `lam`.
  have h_final :
      sub D lam (D.add (sub D (D.add (D.add t1 t1) t1) (D.add (D.add t2 t2) t2)) t3) = D.zero := by
    have hdiff : sub D y (sub D t1 (sub D (D.add t2 t2) t3)) = D.zero :=
      (sub_eq_zero_iff D _ _).mpr h_y_eq_xy
    rw [← hdiff]
    simp only [y, sub]
    repeat rw [neg_add_distrib]
    repeat rw [neg_neg]
    -- Rearrange commutative-associative abelian group terms cleanly.
    let a1 := D.neg t1
    let a2 := D.neg t2
    have l1 :
        D.add (D.add lam (D.add (D.add a1 a1) t2))
              (D.add a1 (D.add (D.add t2 t2) (D.neg t3))) =
          D.add (D.add lam (D.add (D.add a1 a1) a1))
                (D.add (D.add (D.add t2 t2) t2) (D.neg t3)) := by
      calc
        D.add (D.add lam (D.add (D.add a1 a1) t2))
              (D.add a1 (D.add (D.add t2 t2) (D.neg t3)))
            = D.add lam (D.add (D.add (D.add a1 a1) t2)
                               (D.add a1 (D.add (D.add t2 t2) (D.neg t3)))) := D.add_assoc ..
        _ = D.add lam (D.add (D.add (D.add a1 a1) a1)
                             (D.add (D.add (D.add t2 t2) t2) (D.neg t3))) := by
              congr 1
              calc
                D.add (D.add (D.add a1 a1) t2)
                      (D.add a1 (D.add (D.add t2 t2) (D.neg t3)))
                    = D.add (D.add a1 a1)
                            (D.add t2 (D.add a1 (D.add (D.add t2 t2) (D.neg t3)))) := D.add_assoc ..
                _ = D.add (D.add a1 a1)
                          (D.add a1 (D.add t2 (D.add (D.add t2 t2) (D.neg t3)))) := by
                      congr 1
                      rw [← D.add_assoc t2 a1, D.add_comm t2 a1, D.add_assoc]
                _ = D.add (D.add (D.add a1 a1) a1)
                          (D.add t2 (D.add (D.add t2 t2) (D.neg t3))) :=
                      (D.add_assoc ..).symm
                _ = D.add (D.add (D.add a1 a1) a1)
                          (D.add (D.add (D.add t2 t2) t2) (D.neg t3)) := by
                      congr 1
                      rw [← D.add_assoc t2, D.add_comm t2 (D.add t2 t2)]
        _ = D.add (D.add lam (D.add (D.add a1 a1) a1))
                  (D.add (D.add (D.add t2 t2) t2) (D.neg t3)) := (D.add_assoc ..).symm
    have l2 :
        D.add lam (D.add (D.add (D.add (D.add a1 a1) a1) (D.add (D.add t2 t2) t2)) (D.neg t3)) =
          D.add (D.add lam (D.add (D.add a1 a1) a1))
                (D.add (D.add (D.add t2 t2) t2) (D.neg t3)) := by
      rw [D.add_assoc (D.add (D.add a1 a1) a1), ← D.add_assoc lam]
    exact l2.trans l1.symm
  exact eq_of_sub_eq_zero D h_final

/-- Theorem 4: Exact linear-span Farkas obstruction certificate.
    Any functional `phi` vanishing on every basis element `a_i` annihilates
    every finite linear combination `Σ c_i a_i`, hence cannot match any target
    with `phi target ≠ 0`. -/
def linearCombo {V : Type} (zero : V) (add : V → V → V) (smul : Int → V → V) :
    List (Int × V) → V
  | [] => zero
  | (c, v) :: rest => add (smul c v) (linearCombo zero add smul rest)

theorem selberg_farkas_obstruction
    {V : Type} (zero : V) (add : V → V → V) (smul : Int → V → V)
    (phi : V → Int)
    (h_zero : phi zero = 0)
    (h_add : ∀ a b, phi (add a b) = phi a + phi b)
    (h_smul : ∀ c v, phi (smul c v) = c * phi v)
    (target : V)
    (h_target : phi target ≠ 0)
    (terms : List (Int × V))
    (h_annih : ∀ p ∈ terms, phi p.2 = 0) :
    linearCombo zero add smul terms ≠ target := by
  have vanish : ∀ ts : List (Int × V), (∀ p ∈ ts, phi p.2 = 0) →
      phi (linearCombo zero add smul ts) = 0 := by
    intro ts
    induction ts with
    | nil =>
      intro _
      exact h_zero
    | cons hd tl ih =>
      intro h
      simp only [linearCombo]
      rw [h_add, h_smul]
      have h_hd : phi hd.2 = 0 := h hd (List.mem_cons_self ..)
      have h_tl : phi (linearCombo zero add smul tl) = 0 :=
        ih (fun p hp => h p (List.mem_cons_of_mem _ hp))
      rw [h_hd, h_tl]
      omega
  intro heq
  apply h_target
  rw [← heq]
  exact vanish terms h_annih

#print axioms vaughan_four_term_identity
#print axioms heath_brown_k2_identity
#print axioms heath_brown_k3_identity
#print axioms selberg_farkas_obstruction

end Parity725.HeathBrownKit

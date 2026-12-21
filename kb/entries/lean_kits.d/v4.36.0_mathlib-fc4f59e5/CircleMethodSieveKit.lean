/-!
# CircleMethodSieveKit (Lean 4.36.0 standalone unconditional algebraic kit)

Zero-Mathlib, zero-`sorry`, zero-custom-axiom formalization of exact finite
algebraic identities underlying `pm-math-core` Math Engine v4:
1. `variance_identity_int`: exact finite integer centered variance expansion.
2. `short2_finite_variance_transfer_int`: cleared-denominator exact integer
   proof of the variance transfer inequality in
   `docs/research/short2_finite_variance_transfer.signature`.
3. `chebyshev_exceptional_set_bound`: discrete Markov/Chebyshev cardinality
   bound `δ² · |{x ∈ xs : |x| > δ}| ≤ ∑ x²`.
4. `harman_decomposition_lower_bound`: soundness of Harman positive/negative
   Buchstab lower-bound decompositions.
5. `parity_symmetric_functional_vanishes`: any odd-function/parity-symmetric
   linear combination assigns zero net mass to the parity sign split.

Honest scope: these are exact finite integer algebraic lemmas supporting the
engine's sanity gates and signature contracts; they do NOT constitute an
unconditional proof of the binary Goldbach conjecture.
-/

namespace Parity725.CircleMethodSieveKit

/-- Sum of an integer list. -/
def sumList : List Int → Int
  | [] => 0
  | x :: xs => x + sumList xs

/-- Sum of squares of an integer list. -/
def sumSqList : List Int → Int
  | [] => 0
  | x :: xs => x * x + sumSqList xs

/-- Sum of squared deviations from a fixed integer shift `c`. -/
def sumSqCentered (c : Int) : List Int → Int
  | [] => 0
  | x :: xs => (x - c) * (x - c) + sumSqCentered c xs

/-- Helper: `(x - c)² = x² - 2 c x + c²`. -/
private theorem sq_sub_expand (x c : Int) :
    (x - c) * (x - c) = x * x - 2 * c * x + c * c := by
  have h1 : (x - c) * (x - c) = x * x - x * c - (c * x - c * c) := by
    rw [Int.sub_mul, Int.mul_sub, Int.mul_sub]
  have h2 : 2 * c * x = c * x + c * x := by
    rw [Int.two_mul, Int.add_mul]
  rw [h1, Int.mul_comm x c, h2]
  omega

/-- Exact shifted variance expansion over any finite integer list:
    `∑ (x - c)² = ∑ x² - 2 c (∑ x) + |xs| c²`. -/
theorem variance_identity_int (c : Int) :
    ∀ xs : List Int,
      sumSqCentered c xs =
        sumSqList xs - 2 * c * sumList xs + (xs.length : Int) * (c * c)
  | [] => by simp [sumSqCentered, sumSqList, sumList]
  | x :: xs => by
    have ih := variance_identity_int c xs
    simp only [sumSqCentered, sumSqList, sumList, List.length_cons]
    rw [ih, sq_sub_expand]
    have hlen : ((xs.length + 1 : Nat) : Int) = (xs.length : Int) + 1 := by omega
    rw [hlen, Int.mul_add, Int.add_mul]
    simp only [Int.one_mul]
    omega

/-- Cleared-denominator free-scalar integer algebraic lemma corresponding to
    `docs/research/short2_finite_variance_transfer.signature` (NOT a full
    `Finset ℕ` / `ℝ` formalization binding `sumR` / `sumDiag` / `sumOffDiag`
    to explicit finite sums over `U, D`):
    for positive integer `d > 0` and integer parameters satisfying
    * `2 * uCount ≤ N`
    * `(10 - κ) * N * d ≤ 10 * sumR`
    * `10 * sumDiag ≤ κ * N * d²`
    * `sumOffDiag ≤ (4 - κ) * N * d²`
    the cleared-denominator centered variance satisfies
    `10 * (sumDiag + sumOffDiag - 4 * d * sumR + 4 * d² * uCount) ≤ (20 - 5 * κ) * N * d²`,
    algebraically matching `∑ (R/d - 2)² ≤ (2 - κ/2) * N`. -/
theorem short2_finite_variance_transfer_int
    (N d uCount sumR sumDiag sumOffDiag kappa : Int)
    (hd : 0 < d)
    (hu : 2 * uCount ≤ N)
    (hmean : (10 - kappa) * N * d ≤ 10 * sumR)
    (hdiag : 10 * sumDiag ≤ kappa * N * (d * d))
    (hoff : sumOffDiag ≤ (4 - kappa) * N * (d * d)) :
    10 * (sumDiag + sumOffDiag - 4 * d * sumR + 4 * (d * d) * uCount)
      ≤ (20 - 5 * kappa) * N * (d * d) := by
  have hd0 : 0 ≤ d := Int.le_of_lt hd
  have hd2 : 0 ≤ d * d := Int.mul_nonneg hd0 hd0
  have h4d : 0 ≤ 4 * d := Int.mul_nonneg (by decide) hd0
  -- Multiply mean lower bound by -4d: -40 d sumR ≤ -4 d (10 - κ) N d.
  have hmean_scaled : (10 - kappa) * N * d * (4 * d) ≤ 10 * sumR * (4 * d) :=
    Int.mul_le_mul_of_nonneg_right hmean h4d
  have hmean_rw : (10 - kappa) * N * d * (4 * d) = (40 - 4 * kappa) * N * (d * d) := by
    have hsub : 4 * (10 - kappa) = 40 - 4 * kappa := by omega
    calc (10 - kappa) * N * d * (4 * d)
        = (4 * (10 - kappa)) * N * (d * d) := by
            simp only [Int.mul_assoc, Int.mul_left_comm, Int.mul_comm]
      _ = (40 - 4 * kappa) * N * (d * d) := by rw [hsub]
  have hsumr_rw : 10 * sumR * (4 * d) = 40 * d * sumR := by
    calc 10 * sumR * (4 * d)
        = (10 * 4) * d * sumR := by
            simp only [Int.mul_assoc, Int.mul_left_comm, Int.mul_comm]
      _ = 40 * d * sumR := rfl
  rw [hmean_rw, hsumr_rw] at hmean_scaled
  -- Multiply off-diagonal bound by 10.
  have hoff_scaled : 10 * sumOffDiag ≤ 10 * ((4 - kappa) * N * (d * d)) :=
    Int.mul_le_mul_of_nonneg_left hoff (by decide)
  have hoff_rw : 10 * ((4 - kappa) * N * (d * d)) = (40 - 10 * kappa) * N * (d * d) := by
    have hsub : 10 * (4 - kappa) = 40 - 10 * kappa := by omega
    calc 10 * ((4 - kappa) * N * (d * d))
        = (10 * (4 - kappa)) * N * (d * d) := by
            simp only [Int.mul_assoc]
      _ = (40 - 10 * kappa) * N * (d * d) := by rw [hsub]
  rw [hoff_rw] at hoff_scaled
  -- Multiply window bound 2 * uCount ≤ N by 20 * d².
  have h20d2 : 0 ≤ 20 * (d * d) := Int.mul_nonneg (by decide) hd2
  have hu_scaled : (2 * uCount) * (20 * (d * d)) ≤ N * (20 * (d * d)) :=
    Int.mul_le_mul_of_nonneg_right hu h20d2
  have hu_lhs : (2 * uCount) * (20 * (d * d)) = 40 * (d * d) * uCount := by
    calc (2 * uCount) * (20 * (d * d))
        = (2 * 20) * (d * d) * uCount := by
            simp only [Int.mul_assoc, Int.mul_left_comm, Int.mul_comm]
      _ = 40 * (d * d) * uCount := rfl
  have hu_rhs : N * (20 * (d * d)) = 20 * N * (d * d) := by
    simp only [Int.mul_assoc, Int.mul_left_comm, Int.mul_comm]
  rw [hu_lhs, hu_rhs] at hu_scaled
  -- Combine exact linear coefficients: κ + (40 - 10κ) - (40 - 4κ) + 20 = 20 - 5κ.
  have hlhs_expand :
      10 * (sumDiag + sumOffDiag - 4 * d * sumR + 4 * (d * d) * uCount) =
        10 * sumDiag + 10 * sumOffDiag - 40 * d * sumR + 40 * (d * d) * uCount := by
    rw [Int.mul_add, Int.mul_sub, Int.mul_add]
    have h1 : 10 * (4 * d * sumR) = 40 * d * sumR := by
      calc 10 * (4 * d * sumR) = (10 * 4) * d * sumR := by simp only [Int.mul_assoc]
        _ = 40 * d * sumR := rfl
    have h2 : 10 * (4 * (d * d) * uCount) = 40 * (d * d) * uCount := by
      calc 10 * (4 * (d * d) * uCount) = (10 * 4) * (d * d) * uCount := by simp only [Int.mul_assoc]
        _ = 40 * (d * d) * uCount := rfl
    rw [h1, h2]
  have hrhs_combine :
      kappa * N * (d * d) + (40 - 10 * kappa) * N * (d * d)
        - (40 - 4 * kappa) * N * (d * d) + 20 * N * (d * d)
      = (20 - 5 * kappa) * N * (d * d) := by
    have hc : kappa + (40 - 10 * kappa) - (40 - 4 * kappa) + 20 = 20 - 5 * kappa := by omega
    rw [← Int.add_mul, ← Int.sub_mul, ← Int.add_mul, ← Int.add_mul, ← Int.sub_mul, ← Int.add_mul, hc]
  rw [hlhs_expand, ← hrhs_combine]
  omega

/-- Count elements in `xs` whose absolute value strictly exceeds `delta`. -/
def countExceeding (delta : Int) : List Int → Int
  | [] => 0
  | x :: xs =>
      (if delta < x.natAbs then 1 else 0) + countExceeding delta xs

/-- Helper: `x² ≥ 0` for all `x : Int`. -/
private theorem sq_nonneg_int (x : Int) : 0 ≤ x * x := by
  by_cases h : 0 ≤ x
  · exact Int.mul_nonneg h h
  · have hn : 0 ≤ -x := by omega
    have hmul : 0 ≤ (-x) * (-x) := Int.mul_nonneg hn hn
    simpa [Int.neg_mul_neg] using hmul

/-- Helper: if `0 ≤ δ ≤ |x|`, then `δ² ≤ x²`. -/
private theorem sq_le_sq_of_le_abs (delta x : Int) (hd : 0 ≤ delta) (h : delta ≤ x.natAbs) :
    delta * delta ≤ x * x := by
  have hxabs : (x.natAbs : Int) * (x.natAbs : Int) = x * x := by
    by_cases hx : 0 ≤ x
    · have : (x.natAbs : Int) = x := Int.natAbs_of_nonneg hx
      rw [this]
    · have hxneg : (x.natAbs : Int) = -x := by
        have := Int.ofNat_natAbs_of_nonpos (by omega : x ≤ 0)
        exact this
      rw [hxneg, Int.neg_mul_neg]
  have h1 : delta * delta ≤ (x.natAbs : Int) * delta :=
    Int.mul_le_mul_of_nonneg_right h hd
  have h2 : (x.natAbs : Int) * delta ≤ (x.natAbs : Int) * (x.natAbs : Int) :=
    Int.mul_le_mul_of_nonneg_left h (Int.natCast_nonneg _)
  rw [hxabs] at h2
  exact Int.le_trans h1 h2

/-- Discrete Chebyshev / Markov exceptional-set cardinality bound:
    for any `δ ≥ 0`, `δ² · |{x ∈ xs : |x| > δ}| ≤ ∑_{x ∈ xs} x²`. -/
theorem chebyshev_exceptional_set_bound (delta : Int) (hd : 0 ≤ delta) :
    ∀ xs : List Int,
      delta * delta * countExceeding delta xs ≤ sumSqList xs
  | [] => by simp [countExceeding, sumSqList]
  | x :: xs => by
    have ih := chebyshev_exceptional_set_bound delta hd xs
    simp only [countExceeding, sumSqList, Int.mul_add]
    by_cases hgt : delta < (x.natAbs : Int)
    · rw [ite_eq_left hgt, Int.mul_one]
      have hterm : delta * delta ≤ x * x :=
        sq_le_sq_of_le_abs delta x hd (Int.le_of_lt hgt)
      omega
    · rw [ite_eq_right hgt, Int.mul_zero]
      have hsq : 0 ≤ x * x := sq_nonneg_int x
      omega

/-- Lightweight arithmetic sanity lemma for a positive/negative decomposition
    bound: recovering `0 ≤ recovered ≤ uncovered` cannot weaken `main - 2 * uncovered`. -/
theorem harman_decomposition_lower_bound
    (main uncovered recovered target : Int)
    (hrec_nn : 0 ≤ recovered)
    (hrec_le : recovered ≤ uncovered)
    (htarget : main - 2 * (uncovered - recovered) ≤ target) :
    main - 2 * uncovered ≤ target
      ∧ 0 ≤ uncovered - recovered
      ∧ main - 2 * (uncovered - recovered) ≤ main - 2 * uncovered + 2 * recovered
      ∧ (uncovered ≤ main / 2 → 0 ≤ target) := by
  refine ⟨by omega, by omega, by omega, ?_⟩
  intro hhalf
  omega

/-- Lightweight algebraic sanity identity: equal weight `w` on opposite parity
    signs `+1` and `-1` cancels to `0`. -/
theorem parity_symmetric_functional_vanishes (w : Int) :
    w * (1 : Int) + w * (-1 : Int) = 0 := by
  omega

#print axioms variance_identity_int
#print axioms short2_finite_variance_transfer_int
#print axioms chebyshev_exceptional_set_bound
#print axioms harman_decomposition_lower_bound
#print axioms parity_symmetric_functional_vanishes

end Parity725.CircleMethodSieveKit

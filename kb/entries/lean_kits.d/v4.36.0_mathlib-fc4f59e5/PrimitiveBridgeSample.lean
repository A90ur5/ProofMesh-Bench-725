import Mathlib.Data.Nat.Prime.Basic
import Mathlib.Basic.Real.Basic

/-!
# PrimitiveBridgeSample (Lean 4.36.0 + Mathlib fc4f59e5, cross-slot primitive bridge template)

Minimal downstream consumer template for cross-slot (V5) assembly.  Its public
interface deliberately exposes ONLY the stable primitive layer
`Nat` / `Int` / `Rat` / `Real` / `Nat.Prime`:

* no `ArithmeticFunction.vonMangoldt`, `DirichletCharacter`, `LSeries`,
  `WeierstrassCurve` or any other version-drifting Mathlib definition appears
  in any statement below;
* zero `sorry`, zero custom axioms, zero conditional hypotheses
  (no ERH / GRH / ABC / BSD inputs).

Honest scope: these are elementary bookkeeping facts about a primitive-layer
Goldbach witness predicate (casting a decomposition `N = p + q` into
`Int` / `Rat` / `Real` and the trivial bound `4 ≤ N`).  They are an interface
template for cross-slot assembly and do NOT prove any case of Goldbach beyond
the explicit witness `4 = 2 + 2`.
-/
namespace Parity725.PrimitiveBridgeSample

/-- Primitive-layer binary Goldbach witness: `N = p + q` with `p`, `q` prime. -/
def GoldbachWitness (N p q : Nat) : Prop :=
  Nat.Prime p ∧ Nat.Prime q ∧ N = p + q

/-- The explicit witness `4 = 2 + 2`. -/
theorem goldbach_witness_four : GoldbachWitness 4 2 2 :=
  ⟨Nat.prime_two, Nat.prime_two, rfl⟩

/-- Any witnessed `N` is at least `4` (both primes are at least `2`). -/
theorem witness_ge_four {N p q : Nat} (h : GoldbachWitness N p q) : 4 ≤ N := by
  obtain ⟨hp, hq, hN⟩ := h
  have h2p := hp.two_le
  have h2q := hq.two_le
  omega

/-- Transport of the decomposition to `Int`. -/
theorem witness_cast_int {N p q : Nat} (h : GoldbachWitness N p q) :
    (N : Int) = (p : Int) + (q : Int) := by
  obtain ⟨_, _, hN⟩ := h
  subst hN
  push_cast
  rfl

/-- Transport of the decomposition to `Rat`. -/
theorem witness_cast_rat {N p q : Nat} (h : GoldbachWitness N p q) :
    (N : Rat) = (p : Rat) + (q : Rat) := by
  obtain ⟨_, _, hN⟩ := h
  subst hN
  push_cast
  rfl

/-- Transport of the decomposition to `Real`, routed through the `Int` bridge. -/
theorem witness_cast_real {N p q : Nat} (h : GoldbachWitness N p q) :
    (N : Real) = (p : Real) + (q : Real) := by
  have hz := witness_cast_int h
  exact_mod_cast hz

/-- Real-valued lower bound consumed downstream: `(4 : Real) ≤ N`. -/
theorem witness_real_ge_four {N p q : Nat} (h : GoldbachWitness N p q) : (4 : Real) ≤ (N : Real) := by
  have h4 := witness_ge_four h
  exact_mod_cast h4

end Parity725.PrimitiveBridgeSample

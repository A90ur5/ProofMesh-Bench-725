import Mathlib.Data.Nat.Prime.Basic

namespace Parity725.AnTTControls.Rename

def GoldbachWitness (N p q : Nat) : Prop :=
  Nat.Prime p ∧ Nat.Prime q ∧ N = p + q

theorem original {N p q : Nat} (h : GoldbachWitness N p q) : 4 ≤ N := by
  obtain ⟨hp, hq, hN⟩ := h
  have h2p := hp.two_le
  have h2q := hq.two_le
  omega

theorem renamed {N p q : Nat} (h : GoldbachWitness N p q) : 4 ≤ N := by
  obtain ⟨hp, hq, hN⟩ := h
  have h2p := hp.two_le
  have h2q := hq.two_le
  omega

/-- Declaration renaming does not change this proposition. -/
theorem type_equivalence :
    (∀ {N p q : Nat}, GoldbachWitness N p q → 4 ≤ N) ↔
      (∀ {N p q : Nat}, GoldbachWitness N p q → 4 ≤ N) := Iff.rfl

#print axioms original
#print axioms renamed
#print axioms type_equivalence

end Parity725.AnTTControls.Rename

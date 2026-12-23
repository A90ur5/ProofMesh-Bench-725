import Mathlib.Data.Nat.Prime.Basic

namespace Parity725.AnTTControls.MissingPremise

def GoldbachWitness (N p q : Nat) : Prop :=
  Nat.Prime p ∧ Nat.Prime q ∧ N = p + q

theorem with_premise {N p q : Nat} (h : GoldbachWitness N p q) : 4 ≤ N := by
  obtain ⟨hp, hq, hN⟩ := h
  have h2p := hp.two_le
  have h2q := hq.two_le
  omega

/-- NEGATIVE CONTROL: this file must fail here after the necessary premise is removed. -/
theorem without_premise {N p q : Nat} : 4 ≤ N := by
  omega

end Parity725.AnTTControls.MissingPremise

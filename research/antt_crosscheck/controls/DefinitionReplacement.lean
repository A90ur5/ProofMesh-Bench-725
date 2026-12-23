import Mathlib.Data.Nat.Prime.Basic

namespace Parity725.AnTTControls.DefinitionReplacement

namespace Original

def Witness (N p q : Nat) : Prop :=
  Nat.Prime p ∧ Nat.Prime q ∧ N = p + q

theorem headline : Witness 4 2 2 := ⟨Nat.prime_two, Nat.prime_two, rfl⟩

theorem not_one_three : ¬ Witness 4 1 3 := by
  intro h
  exact Nat.not_prime_one h.1

end Original

namespace Replaced

/-- Same constant name and headline type, but the prime requirements were removed. -/
def Witness (N p q : Nat) : Prop := N = p + q

theorem headline : Witness 4 2 2 := rfl

theorem one_three : Witness 4 1 3 := rfl

end Replaced

/-- A formal counterexample to equivalence of the two underlying definitions. -/
theorem definitions_differ :
    ¬ (∀ N p q : Nat, Original.Witness N p q ↔ Replaced.Witness N p q) := by
  intro h
  exact Original.not_one_three ((h 4 1 3).mpr Replaced.one_three)

#print axioms Original.headline
#print axioms Replaced.headline
#print axioms definitions_differ

end Parity725.AnTTControls.DefinitionReplacement

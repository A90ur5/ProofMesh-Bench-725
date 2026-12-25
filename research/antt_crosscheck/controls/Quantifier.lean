namespace Parity725.AnTTControls.Quantifier

def PositiveDouble (n : Nat) : Prop := 0 < n → 0 < 2 * n

theorem universal : ∀ n : Nat, PositiveDouble n := by
  intro n
  unfold PositiveDouble
  intro h
  omega

/-- Both declarations compile, but changing ∀ to ∃ is a semantic difference. -/
theorem existential : ∃ n : Nat, PositiveDouble n := by
  refine ⟨1, ?_⟩
  unfold PositiveDouble
  intro h
  omega

#print axioms universal
#print axioms existential

end Parity725.AnTTControls.Quantifier

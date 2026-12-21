-- Minimal #828-pattern downstream consumer sample fixture (unconditional).
-- Referenced by vaughan-consumer-meta.json for static reachability & axiom checks.
-- Actual Lean 4.36.0 cold compilation (~300s with Mathlib cache) is tracked separately.

namespace Parity725.ConsumerSample

def vaughanSplitWitness (lam1 lam2 lam3 lam4 : Int) : Int :=
  lam1 + lam2 - lam3 + lam4

theorem vaughan_identity_shape (lam1 lam2 lam3 lam4 : Int) :
    vaughanSplitWitness lam1 lam2 lam3 lam4 = lam1 + lam2 - lam3 + lam4 := rfl

end Parity725.ConsumerSample

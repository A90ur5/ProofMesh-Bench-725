-- Minimal brand-new Lean 4.35.0 module (outside upstream run.sh's fixed target/module lists).
-- Public, sorry-free, written solely inside the isolated test directory.
def myIdNat (n : Nat) : Nat := n

theorem myIdNat_eq (n : Nat) : myIdNat n = n := rfl

theorem myAddCommPos (a b : Nat) : a + b = b + a := Nat.add_comm a b

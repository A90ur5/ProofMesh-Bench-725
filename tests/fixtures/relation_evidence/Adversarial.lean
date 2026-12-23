/-! #45 关系补证模块的对抗夹具。仅供测试，不属于语料，也不代表任何数学主张。 -/

namespace Adv

opaque P : Nat → Prop
opaque Q : Nat → Prop
opaque QQ : Prop

-- 1. 冲突必须来自目标本身，不能来自搜索时猜的代换。
theorem ltTrans (a b c : Nat) (h1 : a < b) (h2 : b < c) : a < c := Nat.lt_trans h1 h2
theorem ltOfLeNe (b c : Nat) (h : b ≤ c ∧ b ≠ c) : b < c := Nat.lt_of_le_of_ne h.1 h.2
def GuessedMiddle : Prop :=
  ∀ (a b₁ b₂ c : Nat) (_h1 : a < b₁) (_h2 : a < b₂) (_h3 : ¬ (b₁ < c)) (_h4 : b₂ ≤ c ∧ b₂ ≠ c), a < c

-- 2. 全局实例携带的数学内容必须先获允许。
theorem hiddenMul (n : Nat) (_h : P 0) : n * 0 = 0 := rfl
class Carrier : Prop where out : ∀ (n : Nat) (_h : P 0), n * 0 = 0
instance carrier : Carrier := ⟨fun n _ => Nat.mul_zero n⟩
theorem useCarrier [h : Carrier] (n : Nat) (hp : P 0) : Nat.succ (n * 0) = Nat.succ 0 := by rw [h.out n hp]
def CarrierGoal : Prop := ∀ (n : Nat) (_h1 : Q 0) (_h : P 0), Nat.succ (n * 0) = Nat.succ 0

-- 3. 条件改写要列出真正缺的那条前提。
theorem condRewrite (n : Nat) (h : n = 0) : n + n = 0 := by rw [h]
def CondMissing : Prop := ∀ (n : Nat) (_h : Q 0), Q (n + n)
def CondReady : Prop := ∀ (n : Nat) (_h : Q 0) (_h2 : n = 0), Q (n + n)

-- 4. 记录的前提类型不得残留未定变量。
theorem ltOfSucc (x y : Nat) (h : x + 1 ≤ y) : x < y := h
def NestedGoal : Prop := ∀ (a b c : Nat) (_h1 : a + 1 ≤ b) (_h2 : b < c), a < c

-- 5. 宇宙多态目标。
theorem polyStep.{u} {α : Type u} (a b c : α) (h : a = b) (h2 : c = b) : a = c := h.trans h2.symm
theorem PolyGoal.{u} {α : Type u} (a b c : α) (h : a = b) (h2 : c = b) (_h3 : c = a) : a = c := h.trans h2.symm

-- 6. 由后续前提才能确定的实例参数。
class Good (α : Type) where pt : α
theorem lateInstance {α : Type} [Good α] (l : List α) (_h : l.length = 3) : True ∨ QQ := .inl trivial
def LateGoal : Prop := ∀ (β : Type) [Good β] (xs : List β) (_h : xs.length = 3) (_k : QQ), True ∨ QQ

-- 7. 未定变量要如实列出。
theorem freeVariable (n : Nat) (_h : n ≤ n + 1) : True ∨ QQ := .inl trivial
theorem leSucc (n : Nat) : n ≤ n + 1 := Nat.le_succ n
def FreeGoal : Prop := ∀ (a b : Nat) (_h : Q a), True ∨ QQ

-- 8. `let` 之后的假设仍是前提。
theorem letStep (n : Nat) : let m := n; ∀ (_h : Q m), (True ∨ m = 7) := fun _ => .inl trivial
def LetGoal : Prop := ∀ (n : Nat), let m := n; ∀ (_h : Q m) (_k : QQ), (True ∨ m = 7)

-- 9. 匿名假设要有可对照的名字。
theorem doubleZero (n : Nat) (h : n = 0) : n + n = 0 := by rw [h]
def AnonymousGoal : Prop := ∀ (n k : Nat), k = 1 → n = 0 → n + n = 0

-- 9b. 变异体证书：陈述正确，但一条依赖自定义公理，不得采信。
axiom assumedZero (n : Nat) (h : n + n = 0) : n = 0
theorem converseByAxiom (n : Nat) (h : n + n = 0) : n = 0 := assumedZero n h
theorem converseProved (n : Nat) (h : n + n = 0) : n = 0 := Nat.eq_zero_of_add_eq_zero_left h

-- 10. 补证直接就是目标时，候选没有贡献。
theorem strong (n m : Nat) (h : n = 0) : n * m = 0 * (m + n) := by rw [h, Nat.zero_mul, Nat.zero_mul]
theorem eqTrans (a b c : Nat) (h1 : a = b) (h2 : b = c) : a = c := h1.trans h2
def NoProgressGoal : Prop := ∀ (m n _k : Nat) (_h : n = 0), n * m = 0 * (m + n)

-- 11. 写在隐藏证明内部的辅助引理。
theorem hiddenWhere (a b : Nat) (h : a = b) : b + 0 = a ∧ True := ⟨key a b h, trivial⟩
where
  key (a b : Nat) (h : a = b) : b = a := h.symm
theorem addRight (a b c : Nat) (h : b = a) : b + c = a + c := by rw [h]
def WhereGoal : Prop := ∀ (a b c : Nat) (_h : a = b), b + c = a + c

-- 12. 隐藏陈述的各种改头换面。
theorem hiddenTrans (a b c : Nat) (h1 : a = b) (h2 : b = c) : a = c := h1.trans h2
theorem copySwapped (a b c : Nat) (h2 : b = c) (h1 : a = b) : a = c := h1.trans h2
theorem copySymm (a b c : Nat) (h1 : a = b) (h2 : b = c) : c = a := (h1.trans h2).symm
theorem copyExtra (a b c : Nat) (h1 : a = b) (h2 : b = c) (_h : 0 = 0) : a = c := h1.trans h2
theorem useTrans (a b c : Nat) (h : a = c) : a + b = c + b := by rw [h]
def TransGoal : Prop := ∀ (a b c : Nat) (_h1 : a = b) (_h2 : b = c), a + b = c + b

end Adv

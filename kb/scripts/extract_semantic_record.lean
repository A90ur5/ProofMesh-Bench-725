import Lean

open Lean Meta

/-- #35 Tier-2 语义抽签：在可信、已编译（已通过内核）的工具链槽位上读取单个声明的类型，
    输出绑定变量、前提、let 绑定、量词、结论与关系类别（JSON）。

    与 `extract_signature_triple.lean` 同为只读脚本：不修改环境，不展开证明体。
    角色判定（前提 / 参数 / 实例约束）来自内核类型上的 `Meta.isProp`，
    不依赖命名习惯，也不猜方向；调用方应把本输出与 Tier-1 静态抽取逐条对照。

    注意：结论必须在局部上下文仍打开时 pretty print，否则 fvar 会变成 “unknown free variable”。 -/

def binderInfoStr : BinderInfo → String
  | .default => "explicit"
  | .implicit => "implicit"
  | .strictImplicit => "strict_implicit"
  | .instImplicit => "instance"

structure Binder where
  name : String
  typeText : String
  binderInfo : String
  isProp : Bool
  usedInRest : Bool
  role : String
  valueText : String
  deriving Inhabited

def Binder.json (b : Binder) : Json :=
  Json.mkObj [
    ("name", Lean.toJson b.name),
    ("type", Lean.toJson b.typeText),
    ("binder_info", Lean.toJson b.binderInfo),
    ("is_prop", Lean.toJson b.isProp),
    ("used_in_rest", Lean.toJson b.usedInRest),
    ("role", Lean.toJson b.role),
    ("value", Lean.toJson b.valueText)]

def conclusionHead (e : Expr) : String :=
  if e.isAppOfArity ``Iff 2 then "iff"
  else if e.isAppOfArity ``Eq 3 then "eq"
  else if e.isAppOfArity ``Ne 3 then "ne"
  else if e.isAppOfArity ``And 2 then "and"
  else if e.isAppOfArity ``Or 2 then "or"
  else if e.isAppOfArity ``Not 1 then "not"
  else if e.isAppOfArity ``Exists 2 then "exists"
  else "other"

def roleOf (isProp dep : Bool) : String :=
  if isProp then (if dep then "hypothesis_dependent" else "hypothesis")
  else (if dep then "parameter" else "arrow_parameter")

/-- 沿类型 telescope 逐层展开：`forallE` 记为绑定变量，`letE` 记为 let 绑定，
    其余部分即结论（在当前局部上下文内立即 pretty print）。
    let 变量按普通局部声明引入（`withLocalDeclD`），结论里保留 `t1` 这类名字而不展开值；
    `withLocalDecl` 产生实现细节声明，pretty printer 只显示 `_fvar.N`。 -/
partial def walk (e : Expr) (acc : Array Binder) : MetaM (Array Binder × String × String) := do
  match e with
  | .forallE n d b bi =>
    let dep := b.hasLooseBVar 0
    let dp ← isProp d
    let t ← ppExpr d
    let acc := acc.push {
      name := n.toString, typeText := t.pretty, binderInfo := binderInfoStr bi,
      isProp := dp, usedInRest := dep, role := roleOf dp dep, valueText := "" }
    withLocalDeclD n d fun f => walk (b.instantiate1 f) acc
  | .letE n t v b _ =>
    let tp ← isProp t
    let tText ← ppExpr t
    let vText ← ppExpr v
    let dep := b.hasLooseBVar 0
    let acc := acc.push {
      name := n.toString, typeText := tText.pretty, binderInfo := "let",
      isProp := tp, usedInRest := dep, role := "let_binding", valueText := vText.pretty }
    withLocalDeclD n t fun f => walk (b.instantiate1 f) acc
  | _ =>
    let c ← ppExpr e
    pure (acc, c.pretty, conclusionHead e)

def premiseJson (b : Binder) (form : String) : Json :=
  Json.mkObj [
    ("name", Lean.toJson b.name),
    ("type", Lean.toJson b.typeText),
    ("form", Lean.toJson form),
    ("binder_info", Lean.toJson b.binderInfo)]

def constKind : ConstantInfo → String
  | .axiomInfo _ => "axiom"
  | .defnInfo _ => "def"
  | .thmInfo _ => "theorem"
  | .opaqueInfo _ => "opaque"
  | .quotInfo _ => "quot"
  | .inductInfo _ => "inductive"
  | .ctorInfo _ => "ctor"
  | .recInfo _ => "rec"

def main (args : List String) : IO Unit := do
  let [modName, decl] := args | throw <| IO.userError "expected module and declaration names"
  initSearchPath (← findSysroot)
  let env ← importModules #[{ module := modName.toName }] {}
  let root := decl.toName
  let some idx := env.getModuleIdxFor? root | throw <| IO.userError s!"unknown declaration: {root}"
  unless env.header.moduleNames[idx.toNat]! == modName.toName do
    throw <| IO.userError "declaration does not belong to requested module"
  let some rootInfo := env.find? root | throw <| IO.userError s!"missing constant info: {root}"
  let kind := constKind rootInfo

  let (rec, _) ← (Meta.MetaM.run' do
    let wholeIsProp ← isProp rootInfo.type
    let r ← walk rootInfo.type #[]
    pure (r.1, wholeIsProp, r.2.1, r.2.2)).toIO
      { fileName := "<extract_semantic_record>", fileMap := default } { env := env }
  let binders := rec.1
  let wholeIsProp := rec.2.1
  let conclText := rec.2.2.1
  let conclHead := rec.2.2.2

  let binderJson : Array Json := binders.map Binder.json
  let premiseJsonArr : Array Json := binders.filter (fun b => b.role == "hypothesis" || b.role == "hypothesis_dependent")
    |>.map (fun b => premiseJson b (if b.role == "hypothesis" then "binder" else "dependent_binder"))
  let letJson : Array Json := binders.filter (fun b => b.role == "let_binding")
    |>.map (fun b => Json.mkObj [("name", Lean.toJson b.name), ("type", Lean.toJson b.typeText), ("value", Lean.toJson b.valueText)])
  let quantJson : Array Json :=
    (binders.filter (fun b => b.role != "let_binding")).map (fun b =>
      Json.mkObj [("kind", Lean.toJson "forall"), ("name", Lean.toJson b.name), ("type", Lean.toJson b.typeText), ("where", Lean.toJson "type")])
    ++ (if conclHead == "exists" then
          #[Json.mkObj [("kind", Lean.toJson "exists"), ("name", Lean.toJson ""), ("type", Lean.toJson ""), ("where", Lean.toJson "conclusion")]]
        else #[])

  -- 遍历完整类型与证明体可达依赖闭包，列出公理。
  let mut todo := #[root]
  let mut seen : NameSet := {}
  let mut axioms : Array String := #[]
  while !todo.isEmpty do
    let n := todo.back!
    todo := todo.pop
    if seen.contains n then continue
    seen := seen.insert n
    let some ci := env.find? n | throw <| IO.userError s!"missing dependency: {n}"
    if ci matches .axiomInfo _ then
      axioms := axioms.push n.toString
    for dep in ci.getUsedConstantsAsSet do
      todo := todo.push dep
  let deps := (seen.toList.map Name.toString).toArray.qsort (· < ·)
  let sortedAxioms := axioms.qsort (· < ·)

  let premiseCount := premiseJsonArr.size
  let (relation, reason) :=
    if kind != "theorem" && kind != "axiom" then ("unknown", s!"kind_{kind}_not_a_statement")
    else if !wholeIsProp then ("unknown", "type_is_not_a_proposition")
    else if conclHead == "iff" then ("equivalence", "conclusion_head_is_iff")
    else if premiseCount > 0 then ("explicit_implication", "premises_imply_conclusion")
    else ("unknown", "no_premises_plain_statement")

  IO.println <| Json.compress <| Json.mkObj [
    ("schema", Lean.toJson "pm-atlas/semantic-kernel-record/v1"),
    ("source", Lean.toJson "lean_kernel"),
    ("module", Lean.toJson modName),
    ("decl", Lean.toJson decl),
    ("kind", Lean.toJson kind),
    ("is_prop", Lean.toJson wholeIsProp),
    ("binders", Lean.toJson binderJson),
    ("premises", Lean.toJson premiseJsonArr),
    ("let_bindings", Lean.toJson letJson),
    ("quantifiers", Lean.toJson quantJson),
    ("conclusion", Json.mkObj [("text", Lean.toJson conclText), ("head", Lean.toJson conclHead)]),
    ("relation", Lean.toJson relation),
    ("relation_reason", Lean.toJson reason),
    ("dependencies", Lean.toJson deps),
    ("axioms", Lean.toJson sortedAxioms)]

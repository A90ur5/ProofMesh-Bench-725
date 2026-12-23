import Lean

/-!
#45 关系补证核验器（方案 B）。

由 `lean_slot.py` 编译并调用 `RelationEvidence.run`，语料模块须已在 `LEAN_PATH` 中编译完成。

- `export`：导出模块内声明的绑定变量、逐条前提、完整结论、源码行号与真实依赖。
- `queries`：在目标自己的变量与假设下，用指定声明做一次**局部应用**：匹配结论、逐条填前提、
  把所得证明项交内核检查，再对证明项的传递依赖复查隔离规则。

只输出三种结论：`supported` / `conflict` / `insufficient`。搜索失败、缺前提、超预算一律是
`insufficient`，从不推断命题为假。
-/

open Lean Meta

namespace RelationEvidence

def allowedAxioms : List Name := [``propext, ``Classical.choice, ``Quot.sound]

structure Query where
  id : String
  /-- `decl_type`：目标是该声明的类型（其证明不可用）；`prop_def`：目标是该 `Prop` 定义的内容。 -/
  goalKind : String
  goal : Name
  candidate : Name
  /-- 允许用来填前提的声明。目标的局部假设总是可用。 -/
  evidence : Array Name := #[]
  hidden : Array Name := #[]
  /-- 仅供对照实验：从目标中删去这些假设；`converse_control` 时改为与结论对调。 -/
  omitHyps : Array Name := #[]
  maxDepth : Nat := 2
  /-- 单次查询的 Lean 心跳预算（千）。 -/
  maxHeartbeatsK : Nat := 20000

/-! ## 依赖闭包 -/

partial def closure (env : Environment) (roots : Array Name) : NameSet := Id.run do
  let mut todo := roots
  let mut seen : NameSet := {}
  while !todo.isEmpty do
    let n := todo.back!
    todo := todo.pop
    if seen.contains n then continue
    seen := seen.insert n
    if let some ci := env.find? n then
      for dep in ci.getUsedConstantsAsSet do
        todo := todo.push dep
  return seen

def sortedStrings (ns : Array Name) : Array String :=
  (ns.map (·.toString)).qsort (· < ·)

/-! ## 表达式导出（供方案 A 的 Python 匹配使用；宇宙层级不导出） -/

partial def exprJson (fvars : Array Expr) (e : Expr) : Json :=
  let go := exprJson fvars
  match e with
  | .fvar _ => match fvars.idxOf? e with
    | some i => toJson #[toJson "v", toJson i]
    | none => toJson #[toJson "?", toJson "fvar"]
  | .bvar i => toJson #[toJson "b", toJson i]
  | .const n _ => toJson #[toJson "c", toJson n.toString]
  | .sort _ => toJson #[toJson "s"]
  | .app .. => toJson (#[toJson "a", go e.getAppFn] ++ e.getAppArgs.map go)
  | .lam _ t b _ => toJson #[toJson "lam", go t, go b]
  | .forallE _ t b _ => toJson #[toJson "pi", go t, go b]
  | .letE _ t v b _ => toJson #[toJson "let", go t, go v, go b]
  | .lit (.natVal n) => toJson #[toJson "n", toJson (toString n)]
  | .lit (.strVal s) => toJson #[toJson "str", toJson s]
  | .mdata _ b => go b
  | .proj s i b => toJson #[toJson "proj", toJson s.toString, toJson i, go b]
  | .mvar _ => toJson #[toJson "?", toJson "mvar"]

def binderKind : BinderInfo → String
  | .default => "explicit"
  | .implicit => "implicit"
  | .strictImplicit => "strict_implicit"
  | .instImplicit => "instance"

def ppStr (e : Expr) : MetaM String := do
  return (← ppExpr e).pretty (width := 100000)

def kindOf (env : Environment) (n : Name) : ConstantInfo → String
  | .thmInfo _ => "theorem"
  | .axiomInfo _ => "axiom"
  | .defnInfo _ => if env.isProjectionFn n then "projection" else "def"
  | .inductInfo _ => if isStructure env n then "structure" else "inductive"
  | .ctorInfo _ => "constructor"
  | _ => "other"

/-- 目标表达式：`decl_type` 取类型，`prop_def` 取定义内容。 -/
def goalExpr (kind : String) (n : Name) : MetaM Expr := do
  let some ci := (← getEnv).find? n | throwError "unknown goal {n}"
  match kind with
  | "decl_type" | "converse_control" =>
    unless (← isProp ci.type) do throwError "goal {n} is not a proposition"
    return ci.type
  | "prop_def" =>
    let some v := ci.value? | throwError "goal {n} has no value"
    unless (← isDefEq ci.type (.sort .zero)) do throwError "goal {n} is not a closed Prop definition"
    return v
  | k => throwError "unknown goal kind {k}"

def telescopeJson (type : Expr) : MetaM (List (String × Json)) := do
  let type ← zetaReduce type
  forallTelescope type fun xs c => do
    let mut binders := #[]
    for x in xs do
      let d ← x.fvarId!.getDecl
      let isPremise ← isProp d.type
      binders := binders.push <| Json.mkObj [
        ("name", toJson d.userName.toString), ("binder", toJson (binderKind d.binderInfo)),
        ("role", toJson (if isPremise then "premise" else "variable")),
        ("type", toJson (← ppStr d.type)), ("tree", exprJson xs d.type)]
    let shape := if c.isAppOfArity ``Iff 2 then "iff" else if c.isAppOfArity ``Eq 3 then "eq" else "other"
    return [("binders", toJson binders), ("conclusion", toJson (← ppStr c)),
      ("conclusion_shape", toJson shape), ("conclusion_tree", exprJson xs c)]

def exportDecl (n : Name) (ci : ConstantInfo) (moduleNames : NameSet) : MetaM Json := do
  let env ← getEnv
  let prop ← isProp ci.type
  let direct := ci.getUsedConstantsAsSet.toList.toArray
  let cl := closure env #[n]
  let axioms := cl.toList.toArray.filter fun d => (env.find? d).any (· matches .axiomInfo _)
  let inModule := cl.toList.toArray.filter fun d => moduleNames.contains d && d != n
  let line : Json := match (← findDeclarationRanges? n) with
    | some r => toJson r.selectionRange.pos.line
    | none => Json.null
  -- 命题取类型；`def X : Prop := …` 形式的目标取定义内容。
  let propDef := !prop && ci.type.isProp && ci.value?.isSome
  let tele ← if prop then telescopeJson ci.type
    else if propDef then telescopeJson ci.value?.get! else pure []
  return Json.mkObj <| [
    ("name", toJson n.toString), ("kind", toJson (kindOf env n ci)), ("is_prop", toJson prop),
    ("is_prop_def", toJson propDef),
    ("line", line), ("type", toJson (← ppStr ci.type)),
    ("direct_constants", toJson (sortedStrings direct)),
    ("module_closure", toJson (sortedStrings inModule)),
    ("axioms", toJson (sortedStrings axioms))] ++ tele

/-! ## 局部应用 -/

/-- 声明结论的可用方向。iff 的两个方向和等式的对称方向都如实标记，供下游判断是否只是等价改写。 -/
inductive Direction where | direct | iffMp | iffMpr | eqSymm

def Direction.toString : Direction → String
  | .direct => "direct" | .iffMp => "iff_mp" | .iffMpr => "iff_mpr" | .eqSymm => "eq_symm"

/-- 待定参数：显示名、绑定方式、元变量。 -/
structure Arg where
  name : String
  bi : BinderInfo
  mvar : Expr

def Arg.value (a : Arg) : MetaM Expr := instantiateMVars a.mvar
def Arg.type (a : Arg) : MetaM Expr := do instantiateMVars (← inferType a.mvar)

/-- 声明的一次待匹配实例：`proof` 的类型是 `conclusion`，`args` 为尚待确定的参数。 -/
structure Instance where
  proof : Expr
  conclusion : Expr
  args : Array Arg

/-- 只保留可读名：去掉宏作用域，重名加序号，使记录与证明项用同一个名字。 -/
def cleanName (used : NameSet) (n : Name) : Name := Id.run do
  let base := n.eraseMacroScopes
  let base := if base.isAnonymous || base.hasMacroScopes then `x else base
  let mut out := base
  let mut i := 1
  while used.contains out do
    out := base.appendAfter s!"_{i}"
    i := i + 1
  return out

partial def cleanBinders (e : Expr) (used : NameSet := {}) : Expr :=
  match e with
  | .forallE n t b bi =>
    let n := cleanName used n
    .forallE n t (cleanBinders b (used.insert n)) bi
  | .mdata _ b => cleanBinders b used
  | e => e

/-- 陈述的规范形：先消去 `let`，再统一绑定变量名；与原陈述定义相等。 -/
def normalizeStatement (type : Expr) : MetaM Expr := return cleanBinders (← zetaReduce type)

def conclusionOf : Expr → Expr
  | .forallE _ _ b _ | .mdata _ b => conclusionOf b
  | e => e

/-- 只尝试与结论形状相符的方向，避免无谓实例化。 -/
def directionsOf (type : Expr) : List Direction :=
  let b := conclusionOf type
  if b.isAppOfArity ``Iff 2 then [.direct, .iffMp, .iffMpr]
  else if b.isAppOfArity ``Eq 3 then [.direct, .eqSymm] else [.direct]

def instantiateProof (pf type : Expr) (dir : Direction) : MetaM (Option Instance) := do
  let rec names : Expr → List Name
    | .forallE n _ b _ => n :: names b
    | _ => []
  let ns := (names type).toArray
  let (ms, bis, body) ← forallMetaTelescope type
  let mut args := #[]
  for h : i in [0:ms.size] do
    args := args.push { name := ns[i]!.toString, bi := bis[i]!, mvar := ms[i] : Arg }
  let pf := mkAppN pf ms
  match dir with
  | .direct => return some { proof := pf, conclusion := body, args }
  | .eqSymm =>
    let some (_, a, b) := body.eq? | return none
    return some { proof := ← mkEqSymm pf, conclusion := ← mkEq b a, args }
  | .iffMp | .iffMpr =>
    let some (a, b) := body.iff? | return none
    let mp := dir matches .iffMp
    let hyp ← mkFreshExprMVar (some (if mp then a else b))
    let side := if mp then "iff_lhs" else "iff_rhs"
    let proof := mkApp4 (mkConst (if mp then ``Iff.mp else ``Iff.mpr)) a b pf hyp
    return some { proof, conclusion := if mp then b else a, args := args.push ⟨side, .default, hyp⟩ }

def declStatement (n : Name) : MetaM (Expr × Expr) := do
  let c ← mkConstWithFreshMVarLevels n
  return (c, ← normalizeStatement (← inferType c))

/-- 一条前提的来源。类型保存为表达式，全部变量确定后才输出。 -/
structure Discharge where
  path : String
  type : Expr
  source : String
  name : String := ""
  value : Option Expr := none

abbrev Trace := Array Discharge

def Discharge.toJson (d : Discharge) : MetaM Json := do
  let name ← match d.value with
    | some v => ppStr (← instantiateMVars v)
    | none => pure d.name
  return Json.mkObj [("premise", d.path), ("type", ← ppStr (← instantiateMVars d.type)),
    ("source", d.source), ("name", name)]

structure Open where
  path : String
  type : Expr
  reason : String

def Open.toJson (o : Open) : MetaM Json := do
  return Json.mkObj [("premise", o.path), ("type", ← ppStr (← instantiateMVars o.type)), ("reason", o.reason)]

/-- 搜索时允许使用的材料。`modules` 是槽位自己的模块，其中的声明必须先列入 `evidence` 才能用。 -/
structure Allowed where
  evidence : Array Name := #[]
  modules : Array Name := #[]

def inModules (env : Environment) (modules : Array Name) (n : Name) : Bool :=
  (env.getModuleIdxFor? n).any fun i => modules.contains env.header.moduleNames[i.toNat]!

/-- 类型类搜索会查遍全局实例；用到槽位模块中未获允许的声明时不采用。 -/
def synthAllowed (al : Allowed) (type : Expr) : MetaM (Option Expr) := do
  if type.hasExprMVar then return none
  let some inst ← (try synthInstance? type catch _ => pure none) | return none
  let inst ← instantiateMVars inst
  let env ← getEnv
  let given := type.getUsedConstants
  let foreign := inst.getUsedConstants.any fun c =>
    inModules env al.modules c && !given.contains c && !al.evidence.contains c && !env.isProjectionFn c
  return if foreign then none else some inst

mutual

/-- 用局部假设、自反性或允许的声明证明 `m`。`k` 是后续前提的求解，失败时回溯。 -/
partial def solveOne {α} (al : Allowed) (depth : Nat) (path : String) (m : Expr) (tr : Trace)
    (k : Trace → MetaM (Option α)) : MetaM (Option α) := do
  let s ← saveState
  for d in ← getLCtx do
    if d.isImplementationDetail then continue
    unless ← isProp d.type do continue
    if ← isDefEq (← inferType m) d.type then
      if ← isDefEq m d.toExpr then
        if let some r ← k (tr.push { path, type := d.type, source := "local_hypothesis", name := d.userName.toString }) then
          return some r
    s.restore
  let target ← instantiateMVars (← inferType m)
  if let some (_, a, b) := target.eq? then
    if !target.hasExprMVar then
      if ← withReducible (isDefEq a b) then
        if ← isDefEq m (← mkEqRefl a) then
          if let some r ← k (tr.push { path, type := target, source := "reflexivity" }) then
            return some r
      s.restore
  if depth == 0 then return none
  for e in al.evidence do
    let (c, type) ← declStatement e
    for dir in directionsOf type do
      if let some inst ← instantiateProof c type dir then
        if ← isDefEq (← inferType m) inst.conclusion then
          if ← isDefEq m inst.proof then
            let tr' := tr.push { path, type := inst.conclusion, source := "visible_declaration", name := e.toString }
            if let some r ← solveArgs al (depth - 1) path inst.args tr' k then
              return some r
      s.restore
  return none

/-- 依次求解全部参数。类型类参数放到最后，此时其余前提可能已确定它的类型。 -/
partial def solveArgs {α} (al : Allowed) (depth : Nat) (path : String)
    (args : Array Arg) (tr : Trace) (k : Trace → MetaM (Option α)) : MetaM (Option α) :=
  let ordered := args.filter (!·.bi.isInstImplicit) ++ args.filter (·.bi.isInstImplicit)
  go ordered.toList tr
where
  go : List Arg → Trace → MetaM (Option α)
  | [], tr => k tr
  | a :: rest, tr => do
    let path := s!"{path}/{a.name}"
    let type ← a.type
    let prop ← isProp type
    let v ← a.value
    if !v.getAppFn.isMVar then
      -- 前提也可能在匹配结论时就被确定，同样记下来源。
      if prop then return ← go rest (tr.push { path, type, source := "determined_by_matching", value := some v })
      return ← go rest tr
    if prop then
      let s ← saveState
      if let some r ← solveOne al depth path a.mvar tr (go rest) then return some r
      s.restore
    if a.bi.isInstImplicit then
      let some inst ← synthAllowed al type | return none
      unless ← isDefEq a.mvar inst do return none
      return ← go rest (tr.push { path, type, source := "instance", value := some inst })
    if prop then return none
    -- 数据参数只能由匹配确定；先求解其余前提，末尾统一检查是否仍未确定。
    go rest tr

end

/-- 匹配未能确定的数据参数：仅当上下文里恰有一个同类型变量时才代入，否则保持未定。 -/
def fillFromContext (args : Array Arg) : MetaM Unit := do
  for a in args do
    let v ← a.value
    if a.bi.isInstImplicit || !v.isMVar then continue
    let type ← a.type
    if type.hasExprMVar || (← isProp type) then continue
    let mut hits := #[]
    for d in ← getLCtx do
      if d.isImplementationDetail then continue
      if ← withReducible (withNewMCtxDepth (isDefEq d.type type)) then hits := hits.push d.toExpr
    if h : hits.size = 1 then discard <| isDefEq v hits[0]

/-- 搜索结束时的统一验收：没有未定变量，也没有哪条前提就是目标本身（等式换边也算）。 -/
def accept (args : Array Arg) (proof goal : Expr) (tr : Trace) : MetaM (Option Trace) := do
  fillFromContext args
  if (← instantiateMVars proof).hasExprMVar then return none
  let swapped ← match goal.eq? with
    | some (_, a, b) => pure (some (← mkEq b a))
    | none => pure none
  for d in tr do
    let t ← instantiateMVars d.type
    for g in #[goal] ++ swapped.toArray do
      if ← withReducible (withNewMCtxDepth (isDefEq t g)) then return none
  return some tr

/-- 未能全部填满时，逐条独立尝试，列出仍缺的前提。结果只用于诊断。 -/
def openPremises (al : Allowed) (depth : Nat) (args : Array Arg) : MetaM (Trace × Array Open) := do
  let mut tr := #[]
  let mut opens := #[]
  let attempt (a : Arg) (tr : Trace) : MetaM (Option Trace) := do
    let s ← saveState
    match ← solveArgs al depth "" #[a] tr (fun t => return some t) with
    | some t => return some t
    | none => s.restore; return none
  let isOpen (a : Arg) : MetaM Bool := return (← a.value).getAppFn.isMVar
  -- 第一轮让假设帮忙确定变量，再从上下文补唯一变量，最后统计缺口。
  let premises ← args.filterM fun a => do isProp (← a.type)
  for a in premises do
    if let some t ← attempt a tr then tr := t
  fillFromContext args
  for a in premises do
    if ← isOpen a then
      if let some t ← attempt a tr then tr := t
      else opens := opens.push { path := s!"/{a.name}", type := ← a.type, reason := "premise_unproved" }
  for a in args do
    let type ← a.type
    if ← isProp type then continue
    if a.bi.isInstImplicit && (← isOpen a) then
      if let some t ← attempt a tr then tr := t
      else opens := opens.push { path := s!"/{a.name}", type, reason := "instance_not_available" }
    else if (← a.value).hasExprMVar then
      opens := opens.push { path := s!"/{a.name}", type, reason := "variable_undetermined" }
  return (tr, opens)

structure Outcome where
  verdict : String
  reason : String
  fields : List (String × Json) := []

def Outcome.toJson (o : Outcome) (id : String) (hb : Nat) : Json :=
  Json.mkObj <| [("id", Json.str id), ("verdict", Json.str o.verdict), ("reason", Json.str o.reason),
    ("heartbeats", Lean.toJson hb)] ++ o.fields

def policyConflict (reason : String) (detail : Array String) : Outcome :=
  ⟨"conflict", reason, [("conflict_kind", "policy"), ("detail", toJson detail)]⟩

def substitutionJson (args : Array Arg) : MetaM Json := do
  let mut out := #[]
  for a in args do
    let type ← a.type
    if ← isProp type then continue
    let v ← a.value
    let value ← if v.hasExprMVar then pure Json.null else pure (toJson (← ppStr v))
    out := out.push <| Json.mkObj [("parameter", toJson a.name), ("binder", toJson (binderKind a.bi)),
      ("type", toJson (← ppStr type)), ("value", value)]
  return toJson out

/-! ## 隔离 -/

/-- 同一批查询会反复检查相同声明。环境在进程内不变，缓存不会过期。 -/
structure Caches where
  closures : IO.Ref (NameMap NameSet)
  parts : IO.Ref (NameMap (Array Name))
  restated : IO.Ref (Std.HashMap (Name × Name) Bool)

def closureOf (cache : Caches) (env : Environment) (n : Name) : BaseIO NameSet := do
  if let some c := (← cache.closures.get).find? n then return c
  let c := closure env #[n]
  cache.closures.modify (·.insert n c)
  return c

/-- 受保护声明连同写在它证明内部的部分（`where` 辅助引理、编译器拆出的 `_proof_1` 等）。 -/
def partsOf (cache : Caches) (env : Environment) (n : Name) : BaseIO (Array Name) := do
  if let some ps := (← cache.parts.get).find? n then return ps
  let ps := match env.getModuleIdxFor? n with
    | some i => env.header.moduleData[i.toNat]!.constNames.filter fun d => n.isPrefixOf (privateToUserName d)
    | none => #[]
  let ps := if ps.contains n then ps else ps.push n
  cache.parts.modify (·.insert n ps)
  return ps

/-- 返回第一条违规（被隐藏声明、目标自身或非允许公理）。 -/
def isolationViolation (cache : Caches) (env : Environment) (q : Query) (roots : Array Name) :
    BaseIO (Option Outcome) := do
  let cls ← roots.mapM (closureOf cache env)
  let reaches (n : Name) : BaseIO Bool := do
    let ps ← partsOf cache env n
    return cls.any fun cl => ps.any cl.contains
  let hit ← q.hidden.filterM reaches
  if !hit.isEmpty then return some (policyConflict "hidden_dependency" (sortedStrings hit))
  if q.goalKind != "converse_control" && (← reaches q.goal) then
    return some (policyConflict "goal_used_as_evidence" #[q.goal.toString])
  let bad := cls.foldl (init := ({} : NameSet)) fun acc cl => cl.foldl (init := acc) fun acc d =>
    if (env.find? d).any (· matches .axiomInfo _) && !allowedAxioms.contains d then acc.insert d else acc
  if bad.isEmpty then return none
  return some (policyConflict "disallowed_axiom" (sortedStrings bad.toList.toArray))

/-- 仅凭 `pf : source` 和 `target` 自己的假设，能否直接得到 `target`。 -/
def immediate (pf source target : Expr) : MetaM Bool :=
  withoutModifyingState <| withReducible <| forallTelescope target fun _ body => do
    for dir in directionsOf source do
      let s ← saveState
      if let some inst ← instantiateProof pf source dir then
        if ← isDefEq inst.conclusion body then
          let r ← solveArgs {} 0 "" inst.args #[] fun _ => do
            fillFromContext inst.args
            return if (← instantiateMVars inst.proof).hasExprMVar then none else some ()
          if r.isSome then return true
      s.restore
    return false

/-- 声明与 `target` 互相一步可得时视为同一陈述：换名、调换前提、等式换边、加平凡前提都算。
严格更一般的定理不算重述。 -/
def restates (n : Name) (target : Expr) (levels : List Name) : MetaM Bool := do
  let some ci := (← getEnv).find? n | return false
  let (c, source) ← declStatement n
  unless ← immediate c source target do return false
  let us := levels.map Level.param
  let fixed ← if ci.levelParams.length == us.length then
      normalizeStatement (ci.type.instantiateLevelParams ci.levelParams us)
    else instantiateMVars source
  withLocalDeclD `target target fun t => immediate t target fixed

def restatesCached (cache : Caches) (n key : Name) (target : Expr) (levels : List Name) : MetaM Bool := do
  if let some b := (← cache.restated.get).get? (n, key) then return b
  let b ← restates n target levels
  cache.restated.modify (·.insert (n, key) b)
  return b

/-- 展开语料自己的（非命题、非投影）定义，例如 `sub a b` 变为 `a + (-b)`。 -/
def unfoldCorpus (modules : Array Name) (e : Expr) : MetaM Expr := do
  let env ← getEnv
  let ok (n : Name) : Bool :=
    !env.isProjectionFn n && (env.find? n).any (· matches .defnInfo _) && inModules env modules n
  return (← deltaExpand e ok).headBeta

/-- 用候选等式把目标改写一次。返回实例、改写后的新目标与证明项骨架；模式不出现时返回 `none`。 -/
def rewriteOnce (candidate : Name) (body : Expr) (symm : Bool) : MetaM (Option (Instance × Expr × Expr)) := do
  let (c, type) ← declStatement candidate
  let some inst ← instantiateProof c type .direct | return none
  unless inst.conclusion.isAppOfArity ``Eq 3 do return none
  let g ← mkFreshExprMVar body
  let r ← try g.mvarId!.rewrite body inst.proof symm catch _ => return none
  let rest ← mkFreshExprMVar r.eNew
  return some (inst, rest, ← mkEqMPR r.eqProof rest)

/-- 对照实验用的目标变形：删去假设，或把某条前提与结论对调。 -/
def controlGoal (q : Query) (goal : Expr) : MetaM Expr := do
  if q.omitHyps.isEmpty then return goal
  forallTelescope goal fun xs body => do
    let named ← xs.filterM fun x => return q.omitHyps.contains (← x.fvarId!.getUserName)
    let keep := xs.filter (!named.contains ·)
    unless named.size == q.omitHyps.size do throwError "hypothesis to change not found"
    let out ← if q.goalKind == "converse_control" then
        withLocalDeclD `h_converse body fun c => do mkForallFVars (keep.push c) (← inferType named[0]!)
      else mkForallFVars keep body
    if out.hasFVar then throwError "hypothesis is used by the statement"
    return out

def runQuery (cache : Caches) (q : Query) (modules : Array Name) : MetaM Outcome := do
  let env ← getEnv
  let cited := #[q.candidate] ++ q.evidence
  for n in #[q.goal] ++ cited ++ q.hidden do
    unless env.contains n do
      return ⟨"insufficient", "unknown_declaration", [("detail", toJson #[n.toString])]⟩
  -- 被隐藏的候选：陈述不可见，不能读取其类型。
  if q.hidden.contains q.candidate then
    return ⟨"insufficient", "candidate_statement_withheld", []⟩
  if let some o ← isolationViolation cache env q cited then return o
  let original ← goalExpr q.goalKind q.goal
  let changed := !q.omitHyps.isEmpty
  let goal ← normalizeStatement (← controlGoal q (← normalizeStatement original))
  let goalType := if changed then goal else original
  let levels := (env.find? q.goal).get!.levelParams
  for n in cited do
    let t := (env.find? n).get!.type
    -- 证据中允许列出类型类实例，它们只用于实例参数。
    unless (← isProp t) || (n != q.candidate && (← isClass? t).isSome) do
      return ⟨"insufficient", "not_a_proposition", [("detail", toJson #[n.toString])]⟩
  -- 与目标或隐藏声明同一陈述的声明，等于把答案当已知。
  for n in cited do
    let goalRestated ← if changed then restates n goal levels else restatesCached cache n q.goal goal levels
    if goalRestated then return policyConflict "goal_restated_as_evidence" #[n.toString]
    for h in q.hidden do
      let hi := (env.find? h).get!
      if ← isProp hi.type then
        if ← restatesCached cache n h (← normalizeStatement hi.type) hi.levelParams then
          return policyConflict "hidden_statement_restated" #[n.toString]
  let al : Allowed := { evidence := q.evidence, modules }
  let (_, candidateType) ← declStatement q.candidate
  let directions := directionsOf candidateType
  let finish (xs : Array Expr) (body : Expr) (args : Array Arg) (tr : Trace) (proof : Expr)
      (dir : String) (unfold : Bool) (method : String) : MetaM Outcome := do
    let proof ← mkLambdaFVars xs (← instantiateMVars proof)
    if proof.hasLevelMVar then return ⟨"insufficient", "universe_undetermined", []⟩
    let name := `RelationEvidence.Checked ++ q.goal
    let decl := Declaration.thmDecl { name, levelParams := levels, type := goalType, value := proof }
    match env.addDeclCore 0 0 decl none with
    | .error _ => return ⟨"insufficient", "kernel_rejected", []⟩
    | .ok _ => pure ()
    let used := proof.getUsedConstants
    -- 对最终证明项再查一次隔离与授权，而不是只相信事前过滤。
    if let some o ← isolationViolation cache env q used then return o
    unless used.contains q.candidate do return ⟨"insufficient", "candidate_unused", []⟩
    let given := goalType.getUsedConstants
    let undeclared := used.filter fun c => inModules env modules c && !cited.contains c && !given.contains c &&
      (env.find? c).any (· matches .thmInfo _)
    unless undeclared.isEmpty do
      return ⟨"insufficient", "undeclared_dependency", [("detail", toJson (sortedStrings undeclared))]⟩
    let cl := closure env used
    let axioms := cl.toList.toArray.filter fun d => (env.find? d).any (· matches .axiomInfo _)
    let term ← withOptions (fun o => o
        |>.setBool `pp.explicit true |>.setBool `pp.fullNames true |>.setBool `pp.proofs true
        |>.setBool `pp.deepTerms true |>.setBool `pp.funBinderTypes true |>.setBool `pp.notation false
        |>.setBool `pp.fieldNotation false |>.setBool `pp.universes (!levels.isEmpty)
        |>.set `pp.maxSteps (1000000 : Nat)) (ppStr proof)
    return ⟨"supported", "kernel_checked", [
      ("method", toJson method), ("direction", toJson dir), ("requires_unfolding", toJson unfold),
      ("conclusion", toJson (← ppStr body)), ("level_params", toJson (levels.map (·.toString))),
      ("substitution", ← substitutionJson args), ("premises", toJson (← tr.mapM Discharge.toJson)),
      ("open_premises", toJson (#[] : Array Json)),
      ("direct_constants", toJson (sortedStrings used)),
      ("dependencies", toJson (sortedStrings cl.toList.toArray)),
      ("axioms", toJson (sortedStrings axioms)), ("proof_term", toJson term)]⟩
  let unsolved (args : Array Arg) (reason dir : String) (unfold : Bool) : MetaM (Nat × Outcome) := do
    let (tr, opens) ← openPremises al q.maxDepth args
    -- 全部可填却未被接受，只可能是补证本身就是目标。
    let reason := if opens.isEmpty then "premise_restates_goal" else reason
    return (if opens.isEmpty then 1000 else opens.size, ⟨"insufficient", reason, [
      ("direction", toJson dir), ("requires_unfolding", toJson unfold),
      ("substitution", ← substitutionJson args), ("premises", toJson (← tr.mapM Discharge.toJson)),
      ("open_premises", toJson (← opens.mapM Open.toJson))]⟩)
  forallTelescope goal fun xs body => do
    for x in xs do
      let t ← inferType x
      if ← isProp t then
        if ← withReducible (isDefEq t body) then
          return policyConflict "goal_already_assumed" #[(← x.fvarId!.getUserName).toString]
    let base ← saveState
    let modes := [(false, TransparencyMode.reducible), (true, TransparencyMode.default)]
    let matched (dir : Direction) : MetaM (Option Instance) := do
      let (c, type) ← declStatement q.candidate
      let some inst ← instantiateProof c type dir | return none
      return if ← isDefEq inst.conclusion body then some inst else none
    -- 先只用可约展开匹配；不成再允许展开定义，并如实标注。
    for (unfold, tm) in modes do
      for dir in directions do
        base.restore
        let r ← withTransparency tm do
          let some inst ← matched dir | return none
          let some tr ← solveArgs al q.maxDepth "" inst.args #[] (accept inst.args inst.proof body) | return none
          return some (inst, tr)
        let some (inst, tr) := r | continue
        return ← finish xs body inst.args tr inst.proof dir.toString unfold "apply"
    -- 结论对不上时，再试一次等式改写；余下目标须由假设、自反性或允许的声明补上。
    let mut residual : Option (Nat × Outcome) := none
    for unfold in [false, true] do
      let target ← if unfold then unfoldCorpus modules body else pure body
      if unfold && target == body then continue
      for symm in [false, true] do
        base.restore
        let some (inst, rest, proof) ← rewriteOnce q.candidate target symm | continue
        let name := if symm then "rewrite_right_to_left" else "rewrite_left_to_right"
        let args := inst.args.push ⟨"after_rewrite", .default, rest⟩
        let s ← saveState
        if let some tr ← withReducible <| solveArgs al q.maxDepth "" args #[] (accept args proof body) then
          return ← finish xs body inst.args tr proof name unfold "rewrite"
        s.restore
        -- 含未定变量的残余目标不是可用的下一步，不报告。
        if (← instantiateMVars (← inferType rest)).hasExprMVar then continue
        let o ← withReducible <| unsolved args "open_after_rewrite" name unfold
        if residual.all fun (m, _) => o.1 < m then residual := some o
    -- 没有完整应用：找缺口最少的一次匹配。
    let mut best : Option (Nat × Outcome) := none
    for (unfold, tm) in modes do
      for dir in directions do
        base.restore
        let r ← withTransparency tm do
          let some inst ← matched dir | return none
          -- 只有结论匹配已完全确定、且上下文含其否定的前提才算冲突；搜索中猜的代换不算。
          for a in inst.args do
            let t ← a.type
            unless (← isProp t) && !t.hasExprMVar && (← a.value).isMVar do continue
            for d in ← getLCtx do
              if d.isImplementationDetail then continue
              let some p := (← instantiateMVars d.type).not? | continue
              if ← withReducible (withNewMCtxDepth (isDefEq p t)) then
                let o : Open := { path := s!"/{a.name}", type := t, reason := "refuted_by_context" }
                return some (0, ⟨"conflict", "premise_refuted_by_context", [("conflict_kind", "mathematical"),
                  ("detail", toJson #[d.userName.toString]), ("direction", toJson dir.toString),
                  ("open_premises", toJson #[← o.toJson])]⟩)
          return some (← unsolved inst.args "open_premises" dir.toString unfold)
        if let some (n, o) := r then
          if best.all (fun (m, _) => n < m) then best := some (n, o)
    if let some (_, o) := best then return o
    if let some (_, o) := residual then return o
    -- 结论对不上。若已有假设匹配候选结论，且目标正是候选的某条前提，说明只有反方向可用。
    base.restore
    let converse ← do
      let (c, type) ← declStatement q.candidate
      let some inst ← instantiateProof c type .direct | pure false
      let s ← saveState
      let mut found := false
      for x in xs do
        s.restore
        let t ← inferType x
        unless ← isProp t do continue
        unless ← isDefEq inst.conclusion t do continue
        for a in inst.args do
          let mt ← a.type
          if (← isProp mt) && (← withoutModifyingState (isDefEq mt body)) then found := true
      pure found
    base.restore
    let shape ← forallTelescope candidateType fun _ c => ppStr c
    return ⟨"insufficient", if converse then "converse_only" else "conclusion_mismatch", [
      ("goal_conclusion", toJson (← ppStr body)), ("candidate_conclusion", toJson shape)]⟩

/-! ## 变异体证书 -/

/-- 机械生成变异后的陈述 S，再看 `q.candidate` 这条定理证明的是 S 还是 ¬S。
类别由内核检查得出，不采信证书的命名或任何自报标签。 -/
def certify (q : Query) : MetaM Json := do
  let env ← getEnv
  let goal ← normalizeStatement (← controlGoal q (← normalizeStatement (← goalExpr q.goalKind q.goal)))
  let out (cls : String) (extra : List (String × Json)) : MetaM Json := do
    return Json.mkObj <| [("id", Json.str q.id), ("class", Json.str cls), ("statement", toJson (← ppStr goal))] ++ extra
  let some (.thmInfo cert) := env.find? q.candidate | return ← out "uncertified" [("reason", "no_certificate")]
  let axioms := (closure env #[q.candidate]).toList.toArray.filter fun d =>
    (env.find? d).any (· matches .axiomInfo _)
  unless axioms.all allowedAxioms.contains do return ← out "uncertified" [("reason", "disallowed_axiom")]
  let levels := (env.find? q.goal).get!.levelParams
  unless cert.levelParams.length == levels.length do return ← out "uncertified" [("reason", "statement_mismatch")]
  let proof := mkConst q.candidate (levels.map Level.param)
  for (cls, type) in [("certified_true", goal), ("certified_invalid", mkNot goal)] do
    let decl := Declaration.thmDecl
      { name := `RelationEvidence.Certified ++ q.candidate, levelParams := levels, type, value := proof }
    if (env.addDeclCore 0 0 decl none) matches .ok _ then
      return ← out cls [("certificate", toJson q.candidate.toString), ("axioms", toJson (sortedStrings axioms))]
  out "uncertified" [("reason", "statement_mismatch")]

/-! ## 输入输出 -/

def getStr (j : Json) (k : String) : Except String String := j.getObjValAs? String k
def getNames (j : Json) (k : String) : Except String (Array Name) := do
  match j.getObjVal? k with
  | .error _ => return #[]
  | .ok v => return ((← fromJson? v : Array String)).map String.toName

def Query.parse (j : Json) : Except String Query := do
  let nat (k : String) (d : Nat) : Except String Nat :=
    match j.getObjVal? k with | .error _ => .ok d | .ok v => fromJson? v
  return {
    id := ← getStr j "id", goalKind := ← getStr j "goal_kind", goal := (← getStr j "goal").toName,
    candidate := (← getStr j "candidate").toName, evidence := ← getNames j "evidence",
    omitHyps := ← getNames j "omit_hypotheses",
    hidden := ← getNames j "hidden", maxDepth := ← nat "max_depth" 2,
    maxHeartbeatsK := ← nat "max_heartbeats_k" 20000 }

def runBudgeted (cache : Caches) (modules : Array Name) (q : Query) : CoreM Json := do
  let start ← IO.getNumHeartbeats
  let act : CoreM Outcome :=
    withTheReader Core.Context (fun c => { c with
      maxHeartbeats := q.maxHeartbeatsK * 1000, initHeartbeats := start }) (runQuery cache q modules).run'
  let out ← tryCatchRuntimeEx act fun ex => do
    if ex.isRuntime then return ⟨"insufficient", "budget_exhausted", []⟩
    return ⟨"insufficient", "checker_error", [("detail", toJson (← ex.toMessageData.toString))]⟩
  return out.toJson q.id ((← IO.getNumHeartbeats) - start)

def process (req : Json) (modules : Array Name) : CoreM Json := do
  let env ← getEnv
  let mut decls := #[]
  if (req.getObjValAs? Bool "export").toOption.getD false then
    let mut perModule := #[]
    let mut set : NameSet := {}
    for m in modules do
      let some idx := env.getModuleIdx? m | throwError "module {m} not loaded"
      let names := env.header.moduleData[idx.toNat]!.constNames
      perModule := perModule.push (m, names)
      set := names.foldl (fun s n => s.insert n) set
    for (m, names) in perModule do
      for n in names do
        if n.isInternalDetail then continue
        let some ci := env.find? n | continue
        if ci matches .recInfo _ | .quotInfo _ then continue
        let j ← (exportDecl n ci set).run'
        decls := decls.push (j.setObjVal! "module" (toJson m.toString))
  let mut results := #[]
  let cache : Caches := { closures := ← IO.mkRef {}, parts := ← IO.mkRef {}, restated := ← IO.mkRef {} }
  let qs := ((req.getObjVal? "queries").toOption.bind (·.getArr?.toOption)).getD #[]
  for q in qs do
    match Query.parse q with
    | .error e => throwError "invalid query: {e}"
    | .ok q => results := results.push (← runBudgeted cache modules q)
  let mut certified := #[]
  for q in ((req.getObjVal? "certify").toOption.bind (·.getArr?.toOption)).getD #[] do
    match Query.parse q with
    | .error e => throwError "invalid certificate query: {e}"
    | .ok q => certified := certified.push (← (certify q).run')
  return Json.mkObj [("certified", toJson certified), ("lean_version", toJson Lean.versionString), ("lean_githash", toJson Lean.githash),
    ("declarations", toJson decls), ("results", toJson results)]

unsafe def run (args : List String) : IO UInt32 := do
  let [inp, out] := args | throw <| IO.userError "usage: <request.json> <response.json>"
  let req ← IO.ofExcept (Json.parse (← IO.FS.readFile inp))
  let modules ← IO.ofExcept (getNames req "modules")
  initSearchPath (← findSysroot)
  enableInitializersExecution
  let env ← importModules (loadExts := true) (#[{ module := `Init }] ++ modules.map ({ module := · })) {}
  let (res, _) ← (process req modules).toIO
    { fileName := "<relation-evidence>", fileMap := default, maxRecDepth := 4096, maxHeartbeats := 0 } { env }
  IO.FS.writeFile out (res.compress ++ "\n")
  return 0

end RelationEvidence

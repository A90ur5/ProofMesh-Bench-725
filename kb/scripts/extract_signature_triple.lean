import Lean

open Lean

/-- 在可信、已编译的工具链槽位中抽取单个定理的权威签名三元组与传递依赖闭包。 -/
def main (args : List String) : IO Unit := do
  let [modName, decl] := args | throw <| IO.userError "expected module and theorem names"
  initSearchPath (← findSysroot)
  let env ← importModules #[{ module := modName.toName }] {}
  let root := decl.toName
  let some idx := env.getModuleIdxFor? root | throw <| IO.userError s!"unknown declaration: {root}"
  unless env.header.moduleNames[idx.toNat]! == modName.toName do
    throw <| IO.userError "declaration does not belong to requested module"
  let some rootInfo := env.find? root | throw <| IO.userError s!"missing constant info: {root}"
  unless rootInfo matches .thmInfo _ do
    throw <| IO.userError "expected a theorem"

  -- 使用 MetaM 渲染完整展开类型签名。
  let (typeFmt, _) ← (Meta.MetaM.run' do
    let fmt ← PrettyPrinter.ppExpr rootInfo.type
    pure fmt.pretty).toIO { fileName := "<extract_signature_triple>", fileMap := default }
    { env := env }

  -- 仅类型表达式直接引用的常量（用于 V5 底层原语层精准判定）。
  let typeConsts := (rootInfo.type.getUsedConstantsAsSet.toList.map Name.toString).toArray.qsort (· < ·)

  -- 遍历完整类型与证明体可达依赖闭包。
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
  IO.println <| Json.compress <| Json.mkObj [
    ("module", toJson modName),
    ("root", toJson decl),
    ("type_pretty", toJson typeFmt),
    ("type_constants", toJson typeConsts),
    ("dependencies", toJson deps),
    ("axioms", toJson sortedAxioms)]

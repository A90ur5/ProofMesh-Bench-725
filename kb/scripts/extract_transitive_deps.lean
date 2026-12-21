import Lean

open Lean

/-- Inspect an already-built module in a trusted toolchain slot. -/
def main (args : List String) : IO Unit := do
  let [modName, decl] := args | throw <| IO.userError "expected module and theorem names"
  initSearchPath (← findSysroot)
  let env ← importModules #[{ module := modName.toName }] {}
  let root := decl.toName
  let some idx := env.getModuleIdxFor? root | throw <| IO.userError s!"unknown declaration: {root}"
  unless env.header.moduleNames[idx.toNat]! == modName.toName do
    throw <| IO.userError "declaration does not belong to requested module"
  unless (env.find? root).any (fun ci => ci matches .thmInfo _) do
    throw <| IO.userError "expected a theorem"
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
  IO.println <| Json.compress <| Json.mkObj [
    ("module", toJson modName), ("root", toJson decl),
    ("dependencies", toJson deps), ("axioms", toJson (axioms.qsort (· < ·)))]

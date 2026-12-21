"""Tier-2 `.olean` 签名三元组抽签与 `V5` 跨槽原语边界核验。"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
ALLOWED_AXIOMS = {"propext", "Classical.choice", "Quot.sound"}
DEFAULT_CONDITIONAL_CONSTANTS = ("EffectiveABC", "ClassicalABC", "SharpHigherABC", "ERH", "GRH")

# 稳定原语层前缀/名称：跨工具链（如 v4.34.1 <-> v4.36.0）桥接仅允许落在这一层。
PRIMITIVE_TYPE_PREFIXES = (
    "Nat",
    "Int",
    "Rat",
    "Real",
    "Complex",
    "Bool",
    "Prop",
    "Type",
    "Sort",
    "Eq",
    "Ne",
    "HEq",
    "And",
    "Or",
    "Not",
    "Iff",
    "Exists",
    "LT",
    "LE",
    "GT",
    "GE",
    "True",
    "False",
    "Add",
    "Sub",
    "Mul",
    "Div",
    "Pow",
    "Even",
    "Odd",
    "Prime",
    "Dvd",
    "Finset",
    "Set",
    "List",
    "Array",
    "Fin",
    "ZMod",
    "OfNat",
)

KNOWN_DRIFT_SYMBOLS = (
    "vonMangoldt",
    "ArithmeticFunction",
    "DirichletCharacter",
    "LSeries",
    "completedLFunction",
    "riemannZeta",
    "RiemannZeta",
    "WeierstrassCurve",
    "EllipticCurve",
    "ModularForm",
    "CuspForm",
    "HeckeOperator",
    "SelmerGroup",
    "TateShafarevich",
    "PretentiousDistance",
)

SENSITIVE_ENV_EXACT = frozenset({
    "PM_BRIDGE_TOKEN",
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "GH_ENTERPRISE_TOKEN",
    "PROOFMESH_TOKEN",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
})


def _clean_env() -> dict[str, str]:
    return {
        k: v
        for k, v in os.environ.items()
        if k not in SENSITIVE_ENV_EXACT and not k.startswith(("DATABASE_URL", "PROOFMESH_DATABASE_URL", "PG"))
    }


def _is_primitive_constant(name: str) -> bool:
    last = name.rsplit(".", 1)[-1]
    if any(sym in name or sym == last for sym in KNOWN_DRIFT_SYMBOLS):
        return False
    if name in PRIMITIVE_TYPE_PREFIXES or last in PRIMITIVE_TYPE_PREFIXES:
        return True
    head = name.split(".", 1)[0]
    return head in ("Nat", "Int", "Rat", "Real", "Finset", "Set", "List", "Array", "Eq")


def extract_tier2_signature_triple(
    lean_bin: str,
    module: str,
    theorem: str,
    *,
    forbidden: set[str] | None = None,
    timeout_secs: int = 180,
) -> dict[str, Any]:
    """在可信、已构建的 Lean 工具链槽位内调用 `extract_signature_triple.lean`。"""
    script = REPO_ROOT / "kb" / "scripts" / "extract_signature_triple.lean"
    proc = subprocess.run(
        [lean_bin, "--run", str(script), module, theorem],
        check=True,
        capture_output=True,
        encoding="utf-8",
        env=_clean_env(),
        timeout=timeout_secs,
    )
    data = json.loads(proc.stdout)
    deps = data.get("dependencies", [])
    axioms = data.get("axioms", [])
    type_consts = data.get("type_constants", [])
    if data.get("module") != module or data.get("root") != theorem or theorem not in deps:
        raise ValueError("invalid Tier-2 signature triple report")

    forbid = set(DEFAULT_CONDITIONAL_CONSTANTS) | set(forbidden or ())
    non_prim = sorted(c for c in type_consts if not _is_primitive_constant(c))
    data["unexpected_axioms"] = sorted(set(axioms) - ALLOWED_AXIOMS)
    data["conditional_hits"] = sorted(
        n for n in deps if any(f".{c}." in f".{n}." for c in forbid)
    )
    data["primitive_only"] = len(non_prim) == 0
    data["non_primitive_symbols"] = non_prim
    data["closure_sha256"] = hashlib.sha256(
        json.dumps(sorted(deps), separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return data


def _extract_non_primitive_symbols(entry: dict[str, Any]) -> list[str]:
    if isinstance(entry.get("non_primitive_symbols"), list) and entry["non_primitive_symbols"]:
        return sorted({str(x) for x in entry["non_primitive_symbols"]})
    triple = entry.get("triple")
    if isinstance(triple, dict) and isinstance(triple.get("non_primitive_symbols"), list):
        if triple["non_primitive_symbols"]:
            return sorted({str(x) for x in triple["non_primitive_symbols"]})
    if isinstance(entry.get("type_constants"), list):
        return sorted({str(c) for c in entry["type_constants"] if not _is_primitive_constant(str(c))})
    if entry.get("primitive_only") is False:
        return ["<unspecified_non_primitive>"]
    return []


def check_cross_slot_bridge(entry_a: dict[str, Any], entry_b: dict[str, Any]) -> dict[str, Any]:
    """`V5` 跨槽原语边界核验。

    规则：
    - 同一工具链槽位（`slot_id` 相同）：返回 `same_slot_aligned`，不阻断组合。
    - 跨工具链槽位（如 `openai_math_v4.34.1` <-> `goldbach_proofs_v4.36.0`）：
      仅当双方接口符号全部落在稳定原语层（`Nat`/`Int`/`Rat`/`Real`/`Nat.Prime`）时允许桥接；
      否则强制打标 `cross_slot_unaligned = True` 且 `auto_assembly_blocked = True`。
    """
    slot_a = str(entry_a.get("slot_id") or entry_a.get("toolchain_slot") or "").strip()
    slot_b = str(entry_b.get("slot_id") or entry_b.get("toolchain_slot") or "").strip()
    if not slot_a or not slot_b:
        raise ValueError("both entries must specify slot_id")

    if slot_a == slot_b:
        return {
            "status": "same_slot_aligned",
            "slot_a": slot_a,
            "slot_b": slot_b,
            "cross_slot_unaligned": False,
            "auto_assembly_blocked": False,
            "blocking_symbols": [],
            "reason": "同一工具链槽位内可直接组合，无跨版本定义漂移风险",
        }

    non_prim_a = _extract_non_primitive_symbols(entry_a)
    non_prim_b = _extract_non_primitive_symbols(entry_b)
    blocking = sorted(set(non_prim_a) | set(non_prim_b))
    if blocking:
        return {
            "status": "cross_slot_unaligned",
            "slot_a": slot_a,
            "slot_b": slot_b,
            "cross_slot_unaligned": True,
            "auto_assembly_blocked": True,
            "blocking_symbols": blocking,
            "reason": "跨槽接口含非原语定义，存在版本定义漂移风险，必须改写至 Nat/Int/Rat/Real/Nat.Prime 原语层",
        }

    return {
        "status": "cross_slot_primitive_aligned",
        "slot_a": slot_a,
        "slot_b": slot_b,
        "cross_slot_unaligned": False,
        "auto_assembly_blocked": False,
        "blocking_symbols": [],
        "reason": "跨槽接口均落在稳定原语层，建议配套双槽等价烟测后放行装配",
    }

"""题集分布、去重与隔离规则（按 profile）。

`formal-30` 是 #36 的正式题集口径：10 隐藏真实引理或中间步 / 10 迁移题 / 10 负例，
负例覆盖缺前提、等价绕行、循环、跨版本、不成立的推广；每题须有第二人复核；
按来源族去重（同一声明在同一子类下只用一次）并限制单一来源族占比，避免一套语料主导结果。
"""

from __future__ import annotations

from typing import Any

from .canonical import BlindError
from .validate import FAMILIES, FAMILY_SUBTYPES, validate_master

PROFILES: dict[str, dict[str, Any]] = {
    # 仓内合成示例：只用于演示流程，不要求复核，也不要求 10/10/10。
    "synthetic-demo": {
        "split": "synthetic",
        "family_counts": None,
        "require_review": False,
        "min_source_families": 1,
        "max_items_per_source_family": None,
        "require_negative_subtype_coverage": False,
    },
    # 公开案例校准集（如公开 ATG 案例）：须复核，但分布由校准目的决定。
    "calibration": {
        "split": "calibration",
        "family_counts": None,
        "require_review": True,
        "min_source_families": 1,
        "max_items_per_source_family": None,
        "require_negative_subtype_coverage": False,
    },
    # 正式盲测集：30 题，10/10/10。
    "formal-30": {
        "split": "formal",
        "family_counts": {"hidden_step": 10, "transfer": 10, "negative": 10},
        "require_review": True,
        "min_source_families": 5,
        "max_items_per_source_family": 6,
        "require_negative_subtype_coverage": True,
    },
}


def _qualified(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [it for it in items if it.get("status") != "unqualified"]


def check_profile(master: Any, profile: str | None = None) -> dict[str, list[str]]:
    """返回 `{"errors": [...], "warnings": [...]}`（errors 非空即不合格）。"""
    if not isinstance(master, dict):
        raise BlindError("master must be a JSON object")
    name = profile or master.get("profile")
    if name not in PROFILES:
        raise BlindError(f"unknown profile {name!r}; known: {sorted(PROFILES)}")
    spec = PROFILES[name]
    errors = validate_master(master)
    warnings: list[str] = []
    if errors:
        return {"errors": errors, "warnings": warnings}
    if master["profile"] != name:
        errors.append(f"master.profile {master['profile']!r} != requested profile {name!r}")
    if master["split"] != spec["split"]:
        errors.append(f"profile {name} requires split {spec['split']!r}, master has {master['split']!r}")
    items = master["items"]
    qualified = _qualified(items)
    unqualified = [it["item_id"] for it in items if it["status"] == "unqualified"]
    if unqualified:
        warnings.append(f"{len(unqualified)} 题无法定性，已单列且不计分：{unqualified}")

    fam_counts = {f: sum(1 for it in qualified if it["family"] == f) for f in FAMILIES}
    if spec["family_counts"] is not None and fam_counts != spec["family_counts"]:
        errors.append(f"qualified family counts {fam_counts} != required {spec['family_counts']}")
    if spec["require_negative_subtype_coverage"]:
        for sub in FAMILY_SUBTYPES["negative"]:
            if not any(it["subtype"] == sub for it in qualified):
                errors.append(f"negative subtype {sub!r} is not covered by any qualified item")
    for fam in FAMILIES:
        if fam_counts[fam] and not any(it["family"] == fam for it in qualified):
            errors.append(f"family {fam!r} has no qualified item")

    if spec["require_review"]:
        for it in qualified:
            if it["status"] != "reviewed":
                errors.append(f"{it['item_id']}: qualified item must have status='reviewed' (second review approved)")
            if it["verification"]["method"] == "not_verified":
                errors.append(f"{it['item_id']}: qualified item must have a verification method other than 'not_verified'")

    # 去重：同一来源声明在同一子类下只用一次；同一来源族不得跨 split（见 check_split_isolation）。
    seen: dict[tuple[str, str, str, str, str], str] = {}
    decl_use: dict[tuple[str, str, str, str], list[str]] = {}
    for it in qualified:
        src = it["source"]
        key = (src["repo"], src["commit"], src["path"], src["decl"], it["subtype"])
        if key in seen:
            errors.append(f"duplicate source for subtype: {it['item_id']} and {seen[key]} share {key[2]}::{key[3]} ({it['subtype']})")
        seen[key] = it["item_id"]
        decl_use.setdefault(key[:4], []).append(it["item_id"])
    for key, users in sorted(decl_use.items()):
        if len(users) > 1:
            warnings.append(f"declaration {key[2]}::{key[3]} is used by {len(users)} items {users} (different subtypes)")

    fam_ids = [it["source"]["family_id"] for it in qualified]
    distinct = sorted(set(fam_ids))
    if len(distinct) < spec["min_source_families"]:
        errors.append(f"only {len(distinct)} source families {distinct}, need >= {spec['min_source_families']}")
    cap = spec["max_items_per_source_family"]
    if cap is not None:
        for fid in distinct:
            n = fam_ids.count(fid)
            if n > cap:
                errors.append(f"source family {fid!r} contributes {n} items, cap is {cap}")
    return {"errors": errors, "warnings": warnings}


def require_profile(master: Any, profile: str | None = None) -> dict[str, list[str]]:
    result = check_profile(master, profile)
    if result["errors"]:
        raise BlindError(f"profile check failed: " + "; ".join(result["errors"][:12]))
    return result


def check_split_isolation(masters: list[dict[str, Any]]) -> list[str]:
    """来源族隔离：同一 `source.family_id` 不得同时出现在多个 split（例如校准集与正式集）。"""
    by_family: dict[str, set[str]] = {}
    for m in masters:
        for it in m.get("items", []):
            by_family.setdefault(it["source"]["family_id"], set()).add(m["split"])
    return [f"source family {fid!r} appears in multiple splits {sorted(splits)}" for fid, splits in sorted(by_family.items()) if len(splits) > 1]

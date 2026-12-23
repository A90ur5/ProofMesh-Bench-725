"""封存：给每题生成随机盐，输出公开承诺（只含摘要）与保管端封存包（题目 + 答案 + 盐）。

- 每题承诺 = `sha256(salt || "\\n" || canonical(item))`；集合承诺 = 全部单题承诺排序后的摘要。
  256 位随机盐使低熵答案无法被暴力反推；公开承诺里只有盐的摘要，没有盐本身。
- 顺序种子 `order_seed` 决定候选可见包的题序，其摘要单独承诺（防止按题号位置推断题型）。
- 正式题集（`split == "formal"`）的封存包禁止写入任何 Git 工作树。
"""

from __future__ import annotations

import secrets
from pathlib import Path
from typing import Any

from .canonical import BlindError, TOOL_VERSION, canonical_bytes, digest_obj, sha256_hex, utc_now
from .profiles import require_profile
from .validate import require_valid

SALT_BYTES = 32


def item_commitment(item: dict[str, Any], salt: str) -> str:
    return sha256_hex(salt.encode("ascii") + b"\n" + canonical_bytes(item))


def set_commitment(commitments: list[str]) -> str:
    return digest_obj(sorted(commitments))


def order_commitment(order_seed: str, item_ids: list[str]) -> str:
    return sha256_hex(order_seed.encode("ascii") + b"\n" + canonical_bytes(sorted(item_ids)))


def new_salt() -> str:
    return secrets.token_hex(SALT_BYTES)


def _demo_salt(item_id: str) -> str:
    """仅供合成示例复现用的确定性“盐”（非保密）；正式/校准题集禁止使用。"""
    return sha256_hex(("pm-blind-demo-salt:" + item_id).encode("utf-8"))


def is_inside_git_tree(path: str | Path) -> bool:
    cur = Path(path).resolve()
    if cur.is_file():
        cur = cur.parent
    for candidate in [cur, *cur.parents]:
        if (candidate / ".git").exists():
            return True
    return False


def assert_not_in_git(path: str | Path) -> None:
    if is_inside_git_tree(path):
        raise BlindError(f"refusing to write a sealed bundle inside a Git working tree: {path}")


def build_bundle(
    master: dict[str, Any],
    *,
    now: str | None = None,
    order_seed: str | None = None,
    salts: dict[str, str] | None = None,
    deterministic_salts: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """由母版生成 `(封存包, 公开承诺)`。"""
    require_profile(master)
    split = master["split"]
    if deterministic_salts and split != "synthetic":
        raise BlindError("deterministic demo salts are only allowed for split='synthetic'")
    if salts is not None and split != "synthetic":
        raise BlindError("caller-supplied salts are only allowed for split='synthetic'")
    items = master["items"]
    ids = [it["item_id"] for it in items]
    if salts is not None:
        missing = [i for i in ids if i not in salts]
        if missing:
            raise BlindError(f"salts missing for items: {missing}")
    seed = order_seed or new_salt()
    if not (isinstance(seed, str) and len(seed) == 64 and all(c in "0123456789abcdef" for c in seed)):
        raise BlindError("order_seed must be 64 lowercase hex chars")
    created = now or utc_now()
    bundle_items: list[dict[str, Any]] = []
    commitments: list[dict[str, Any]] = []
    for it in items:
        if deterministic_salts:
            salt = _demo_salt(it["item_id"])
        elif salts is not None:
            salt = salts[it["item_id"]]
        else:
            salt = new_salt()
        if not (isinstance(salt, str) and len(salt) == 64 and all(c in "0123456789abcdef" for c in salt)):
            raise BlindError(f"salt for {it['item_id']} must be 64 lowercase hex chars")
        bundle_items.append({"item": it, "salt": salt})
        commitments.append(
            {
                "item_id": it["item_id"],
                "status": it["status"],
                "salt_sha256": sha256_hex(salt.encode("ascii")),
                "commitment_sha256": item_commitment(it, salt),
            }
        )
    qualified = [it for it in items if it["status"] != "unqualified"]
    commitment = {
        "schema": "pm-blind/commitment/v1",
        "set_id": master["set_id"],
        "split": split,
        "profile": master["profile"],
        "created_at": created,
        "tool_version": TOOL_VERSION,
        "item_count": len(items),
        "qualified_count": len(qualified),
        "unqualified_count": len(items) - len(qualified),
        "family_counts": {f: sum(1 for it in qualified if it["family"] == f) for f in ("hidden_step", "transfer", "negative")},
        "subtype_counts": _count(it["subtype"] for it in qualified),
        "set_commitment_sha256": set_commitment([c["commitment_sha256"] for c in commitments]),
        "order_commitment_sha256": order_commitment(seed, ids),
        "item_commitments": sorted(commitments, key=lambda c: c["item_id"]),
    }
    bundle = {
        "schema": "pm-blind/sealed-bundle/v1",
        "set_id": master["set_id"],
        "split": split,
        "profile": master["profile"],
        "created_at": created,
        "tool_version": TOOL_VERSION,
        "order_seed": seed,
        "items": bundle_items,
    }
    require_valid(bundle, "documents.schema.json", "sealed bundle", "#/$defs/SealedBundle")
    require_valid(commitment, "commitment.schema.json", "commitment")
    return bundle, commitment


def _count(values: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return dict(sorted(out.items()))


def check_bundle_against_commitment(bundle: dict[str, Any], commitment: dict[str, Any]) -> list[dict[str, str]]:
    """逐题重算承诺；返回不一致项（空 = 全部一致）。"""
    require_valid(bundle, "documents.schema.json", "sealed bundle", "#/$defs/SealedBundle")
    require_valid(commitment, "commitment.schema.json", "commitment")
    issues: list[dict[str, str]] = []
    declared = {c["item_id"]: c for c in commitment["item_commitments"]}
    seen: set[str] = set()
    for entry in bundle["items"]:
        item, salt = entry["item"], entry["salt"]
        iid = item["item_id"]
        seen.add(iid)
        want = declared.get(iid)
        if want is None:
            issues.append({"item_id": iid, "issue": "item_not_declared_in_commitment"})
            continue
        if sha256_hex(salt.encode("ascii")) != want["salt_sha256"]:
            issues.append({"item_id": iid, "issue": "salt_mismatch"})
        if item_commitment(item, salt) != want["commitment_sha256"]:
            issues.append({"item_id": iid, "issue": "item_commitment_mismatch"})
        if item["status"] != want["status"]:
            issues.append({"item_id": iid, "issue": "status_mismatch"})
    for iid in sorted(set(declared) - seen):
        issues.append({"item_id": iid, "issue": "declared_item_missing_from_bundle"})
    recomputed_set = set_commitment([item_commitment(e["item"], e["salt"]) for e in bundle["items"]])
    if recomputed_set != commitment["set_commitment_sha256"]:
        issues.append({"item_id": "*", "issue": "set_commitment_mismatch"})
    ids = [e["item"]["item_id"] for e in bundle["items"]]
    if order_commitment(bundle["order_seed"], ids) != commitment["order_commitment_sha256"]:
        issues.append({"item_id": "*", "issue": "order_commitment_mismatch"})
    for key in ("set_id", "split", "profile"):
        if bundle[key] != commitment[key]:
            issues.append({"item_id": "*", "issue": f"{key}_mismatch"})
    return issues

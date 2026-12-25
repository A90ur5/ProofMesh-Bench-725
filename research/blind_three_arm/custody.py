"""保管端的发布步骤：匿名题号、发布策略、三组可见包与发布回执。

封存与候选可见包由 pm-blind 的 `seal.build_bundle`、`publish.build_public_pack` 生成；这里只做一件事：
把可见包换成匿名题号后交给三组。

- 匿名题号 = `"q-" + HMAC-SHA256(key, 域标签 ‖ 集合承诺 ‖ 原题号)` 的前 20 位十六进制。
  密钥只在保管端；没有密钥无法由题号反推，也无法验证猜测。
- 呈现顺序 = 匿名题号升序，与母版顺序、pm-blind 的发布顺序都无关。
- 映射承诺 = `HMAC-SHA256(key, canonical(映射对))`，公开；映射本身不公开。
- 三组不拿 `pack_sha256`：原题号熵低，带原题号的包摘要可被用来验证猜测。公开侧改用
  集合承诺、顺序承诺和发布策略绑定母版，`pack_sha256` 只写在保管端。
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from typing import Any

from benchmarks.blind.blindlib import publish as blind_publish
from benchmarks.blind.blindlib import seal as blind_seal

from . import int2_binding
from .common import (
    ARMS,
    SIMULATION_STATUS,
    Int3Error,
    canonical_bytes,
    digest_obj,
    is_hex64,
    json_bytes,
    require_keys,
    sha256_hex,
    with_digest,
)
from .runconfig import cache_namespace, model_version_digest, run_config_digest, validate_run_config

ANON_ID_DOMAIN = "pm-int3/anon-id/v1"
ANON_MAP_DOMAIN = "pm-int3/anon-map-commitment/v1"
ANON_ID_RE = re.compile(r"^q-[0-9a-f]{20}$")  # 落在 pm-blind 题号正则 ^[a-z0-9][a-z0-9-]{3,63}$ 之内
PUBLIC_FILES = ("arm_pack.json", "release.json", "run_config.json")
ARM_ITEM_KEYS = {"schema", "anon_id", "license", "source_version", "task"}


def demo_anon_key(set_id: str) -> str:
    """合成样例专用的确定性“密钥”（公开、不保密），只为让样例可逐字节复现。"""
    return sha256_hex(("pm-int3-demo-anon-key:" + set_id).encode("utf-8"))


def new_anon_key() -> str:
    return secrets.token_hex(32)


def _hmac_hex(key_hex: str, message: bytes) -> str:
    if not is_hex64(key_hex):
        raise Int3Error("anon_key_invalid", "anon key must be 64 lowercase hex chars")
    return hmac.new(bytes.fromhex(key_hex), message, hashlib.sha256).hexdigest()


def anon_id(key_hex: str, set_commitment_sha256: str, item_id: str) -> str:
    message = f"{ANON_ID_DOMAIN}\n{set_commitment_sha256}\n{item_id}".encode("utf-8")
    return "q-" + _hmac_hex(key_hex, message)[:20]


def release_policy(include_unqualified: bool) -> dict[str, Any]:
    """发布策略。`include_unqualified` 是 pm-blind 唯一的发布开关；其余三项是本适配层固定的做法。"""
    if not isinstance(include_unqualified, bool):
        raise Int3Error("release_policy_schema", "include_unqualified must be a boolean")
    return {
        "schema": "pm-int3/release-policy/v1",
        "include_unqualified": include_unqualified,
        "item_id_policy": "hmac_sha256_anon_id",
        "presentation_order": "anon_id_ascending",
        "arm_visible_item_fields": sorted(ARM_ITEM_KEYS),
    }


def build_anon_map(key_hex: str, pack: dict[str, Any], commitment: dict[str, Any], key_kind: str) -> dict[str, Any]:
    pairs = [
        {"item_id": iid, "anon_id": anon_id(key_hex, commitment["set_commitment_sha256"], iid)}
        for iid in sorted(it["item_id"] for it in pack["items"])
    ]
    anon_ids = [p["anon_id"] for p in pairs]
    if len(set(anon_ids)) != len(anon_ids):
        raise Int3Error("anon_id_collision", "two items map to the same anonymous id; use another key")
    return {
        "schema": "pm-int3/anon-map/v1",
        "set_id": pack["set_id"],
        "key_kind": key_kind,
        "key_sha256": sha256_hex(key_hex.encode("ascii")),
        "pairs": pairs,
        "anon_map_commitment_sha256": _hmac_hex(key_hex, ANON_MAP_DOMAIN.encode("utf-8") + b"\n" + canonical_bytes(pairs)),
    }


def build_arm_pack(pack: dict[str, Any], anon_map: dict[str, Any]) -> dict[str, Any]:
    """pm-blind 可见包的匿名投影：逐题只换题号，题面字段原样；按匿名题号升序排列。"""
    to_anon = {p["item_id"]: p["anon_id"] for p in anon_map["pairs"]}
    items = []
    for pub in pack["items"]:
        items.append(
            {
                "schema": "pm-int3/arm-item/v1",
                "anon_id": to_anon[pub["item_id"]],
                "license": pub["license"],
                "source_version": pub["source_version"],
                "task": pub["task"],
            }
        )
    items.sort(key=lambda it: it["anon_id"])
    body = {
        "schema": "pm-int3/arm-pack/v1",
        "split": pack["split"],
        "question_count": len(items),
        "items": items,
    }
    return with_digest(body, "arm_pack_sha256")


def build_release(
    *,
    split: str,
    commitment: dict[str, Any],
    policy: dict[str, Any],
    anon_map: dict[str, Any],
    arm_pack: dict[str, Any],
    run_config: dict[str, Any],
) -> dict[str, Any]:
    config_sha = run_config_digest(run_config)
    body = {
        "schema": "pm-int3/release/v1",
        "split": split,
        "status": SIMULATION_STATUS if split == "synthetic" else "sealed_run",
        "release_policy": policy,
        "release_policy_sha256": digest_obj(policy),
        "blind_commitment": {
            "set_commitment_sha256": commitment["set_commitment_sha256"],
            "order_commitment_sha256": commitment["order_commitment_sha256"],
        },
        "anon_map_commitment_sha256": anon_map["anon_map_commitment_sha256"],
        "arm_pack_sha256": arm_pack["arm_pack_sha256"],
        "question_count": arm_pack["question_count"],
        "run_config_sha256": config_sha,
        "arms": {
            arm: {
                "cache_namespace": cache_namespace(config_sha, arm),
                "model_version_sha256": model_version_digest(run_config, arm),
            }
            for arm in ARMS
        },
    }
    return with_digest(body, "release_sha256")


_RELEASE_KEYS = {
    "schema",
    "split",
    "status",
    "release_policy",
    "release_policy_sha256",
    "blind_commitment",
    "anon_map_commitment_sha256",
    "arm_pack_sha256",
    "question_count",
    "run_config_sha256",
    "arms",
    "release_sha256",
}


def validate_release(release: Any) -> dict[str, Any]:
    """发布回执的外形检查（评测方读 `public/release.json` 时用）：键是封闭的，三组条目齐全。"""
    require_keys(release, _RELEASE_KEYS, set(), "release_schema", "release")
    if release["schema"] != "pm-int3/release/v1":
        raise Int3Error("release_schema", "schema must be pm-int3/release/v1")
    if not isinstance(release["release_policy"], dict) or not isinstance(release["status"], str):
        raise Int3Error("release_schema", "release_policy must be an object and status a string")
    arms = release["arms"]
    if not isinstance(arms, dict) or tuple(sorted(arms)) != ARMS:
        raise Int3Error("release_schema", f"arms must be exactly {list(ARMS)}")
    for arm in ARMS:
        require_keys(arms[arm], {"cache_namespace", "model_version_sha256"}, set(), "release_schema", f"release.arms.{arm}")
    return release


def arm_input_digest(public_bytes: dict[str, bytes]) -> str:
    """三组输入目录的摘要：`文件名 -> 原始字节 SHA-256` 的规范化摘要。"""
    return digest_obj({name: hashlib.sha256(data).hexdigest() for name, data in sorted(public_bytes.items())})


def derive_publication(
    bundle: dict[str, Any],
    commitment: dict[str, Any],
    *,
    policy: dict[str, Any],
    run_config: dict[str, Any],
    anon_key: str,
    key_kind: str,
) -> dict[str, Any]:
    """由保管端持有的材料重建全部发布产物。发布与复算走同一个函数，保证复算只依赖保管端输入。"""
    validate_run_config(run_config)
    if policy != release_policy(policy.get("include_unqualified") if isinstance(policy, dict) else None):
        raise Int3Error("release_policy_schema", "release policy is not one this adapter produces")
    split = bundle["split"]
    if key_kind == "demo_deterministic":
        if split != "synthetic":
            raise Int3Error("demo_key_forbidden", "the deterministic demo key is only allowed for split='synthetic'")
        if anon_key != demo_anon_key(bundle["set_id"]):
            raise Int3Error("anon_key_invalid", "key_kind says demo but the key is not the demo key")
    elif key_kind != "random":
        raise Int3Error("anon_key_invalid", f"unknown key_kind {key_kind!r}")
    pack = blind_publish.build_public_pack(bundle, commitment, include_unqualified=policy["include_unqualified"])
    anon_map = build_anon_map(anon_key, pack, commitment, key_kind)
    arm_pack = build_arm_pack(pack, anon_map)
    release = build_release(
        split=split, commitment=commitment, policy=policy, anon_map=anon_map, arm_pack=arm_pack, run_config=run_config
    )
    public_bytes = {
        "arm_pack.json": json_bytes(arm_pack),
        "release.json": json_bytes(release),
        "run_config.json": json_bytes(run_config),
    }
    # INT-2 冻结格式要的题包视图。保管端在发布时就由自己的材料算出并记下它的摘要，
    # 不依赖评测方冻结时写出的那一份。
    int2_pack_view = int2_binding.build_pack_view(arm_pack, run_config, release)
    record = with_digest(
        {
            "schema": "pm-int3/custody-record/v1",
            "set_id": bundle["set_id"],
            "split": split,
            "sealed_at": bundle["created_at"],
            "key_kind": key_kind,
            "anon_key_sha256": anon_map["key_sha256"],
            "anon_map_commitment_sha256": anon_map["anon_map_commitment_sha256"],
            "set_commitment_sha256": commitment["set_commitment_sha256"],
            "pack_sha256": pack["pack_sha256"],
            "arm_pack_sha256": arm_pack["arm_pack_sha256"],
            "release_policy_sha256": release["release_policy_sha256"],
            "run_config_sha256": release["run_config_sha256"],
            "release_sha256": release["release_sha256"],
            "arm_input_sha256": arm_input_digest(public_bytes),
            "int2_pack_sha256": digest_obj(int2_pack_view),
        },
        "custody_record_sha256",
    )
    return {
        "pack": pack,
        "anon_map": anon_map,
        "arm_pack": arm_pack,
        "release": release,
        "public_bytes": public_bytes,
        "int2_pack_view": int2_pack_view,
        "custody_record": record,
    }


def seal_master(
    master: dict[str, Any], *, now: str | None, order_seed: str | None, deterministic_salts: bool
) -> tuple[dict[str, Any], dict[str, Any]]:
    """封存：直接调用 pm-blind 的 `build_bundle`（含 profile 校验与盐的规则），不另写一套。"""
    return blind_seal.build_bundle(master, now=now, order_seed=order_seed, deterministic_salts=deterministic_salts)


def describe_arm_pack_difference(expected: dict[str, Any], actual: Any) -> list[str]:
    """把“三组可见包与保管端重建的投影不一致”细分为换题、换序、增删题。"""
    if not isinstance(actual, dict) or not isinstance(actual.get("items"), list):
        return ["question_set_changed: arm pack is not a readable pm-int3 arm pack"]
    want = {it["anon_id"]: it for it in expected["items"]}
    got_ids = [it.get("anon_id") if isinstance(it, dict) else None for it in actual["items"]]
    out: list[str] = []
    missing = sorted(set(want) - set(got_ids))
    extra = sorted(str(i) for i in set(got_ids) - set(want))
    if missing or extra:
        out.append(f"question_set_changed: missing={missing} extra={extra}")
    elif got_ids != [it["anon_id"] for it in expected["items"]]:
        out.append("question_order_changed: presentation order differs from anon_id ascending")
    for it in actual["items"]:
        if isinstance(it, dict) and it.get("anon_id") in want and it != want[it["anon_id"]]:
            out.append(f"question_changed: {it['anon_id']}")
    return out

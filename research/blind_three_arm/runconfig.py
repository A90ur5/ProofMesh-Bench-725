"""运行配置：预算字段名沿用 #47 的 `three_arm_replay.CONFIG`，另加每组的系统与模型标识、k 和候选上限。

运行配置在发布时写入三组输入，并以 `run_config_sha256` 进入发布回执、冻结回执和两份报告。
"""

from __future__ import annotations

from typing import Any

from research.three_arm_replay import CONFIG as THREE_ARM_CONFIG

from .common import ARMS, Int3Error, digest_obj, is_int, require_keys, sha256_hex

SCHEMA = "pm-int3/run-config/v1"
BILLING_RULE = "pm-int3/billing/v1"
# 与 #47 完全同名的预算字段；CONFIG 若改名，这里在导入时就会报错，而不是悄悄脱钩。
BUDGET_FIELDS = ("per_case_token_cap", "per_case_time_cap_ms", "total_arm_token_cap", "total_arm_time_cap_ms")
SHARED_FIELDS = BUDGET_FIELDS + ("parallelism", "seed")
_missing = [name for name in SHARED_FIELDS if name not in THREE_ARM_CONFIG]
if _missing:  # pragma: no cover - 只在 #47 改字段名时触发
    raise ImportError(f"three_arm_replay.CONFIG no longer has fields: {_missing}")

_REQUIRED = {
    "schema",
    "study_id",
    "status",
    "paid_model_calls",
    "three_arm_config_schema",
    "billing_rule",
    "k",
    "max_candidates",
    "arms",
    *SHARED_FIELDS,
}
_ARM_KEYS = {"system_id", "model_id", "description"}


def validate_run_config(config: Any) -> dict[str, Any]:
    require_keys(config, _REQUIRED, set(), "run_config_schema", "run config")
    if config["schema"] != SCHEMA:
        raise Int3Error("run_config_schema", f"schema must be {SCHEMA}")
    if config["billing_rule"] != BILLING_RULE:
        raise Int3Error("run_config_schema", f"billing_rule must be {BILLING_RULE}")
    if config["three_arm_config_schema"] != THREE_ARM_CONFIG["schema"]:
        raise Int3Error("run_config_schema", "three_arm_config_schema must name the #47 config schema")
    for key in ("study_id", "status"):
        if not isinstance(config[key], str) or not config[key].strip():
            raise Int3Error("run_config_schema", f"{key} must be a non-empty string")
    if config["paid_model_calls"] is not False:
        # 付费三组运行需要另获预算授权（#40）；本适配层不发起任何模型调用，也不接受声明要付费的配置。
        raise Int3Error("paid_run_not_authorized", "paid_model_calls must be false")
    for key in (*SHARED_FIELDS, "k", "max_candidates"):
        if not is_int(config[key]) or config[key] < 1:
            raise Int3Error("run_config_schema", f"{key} must be a positive integer")
    if config["k"] > config["max_candidates"]:
        raise Int3Error("run_config_schema", "k must not exceed max_candidates")
    arms = config["arms"]
    if not isinstance(arms, dict) or tuple(sorted(arms)) != ARMS:
        raise Int3Error("run_config_schema", f"arms must be exactly {list(ARMS)}")
    for arm in ARMS:
        require_keys(arms[arm], _ARM_KEYS, set(), "run_config_schema", f"arms.{arm}")
        for key in sorted(_ARM_KEYS):
            if not isinstance(arms[arm][key], str) or not arms[arm][key].strip():
                raise Int3Error("run_config_schema", f"arms.{arm}.{key} must be a non-empty string")
    if len({arms[arm]["system_id"] for arm in ARMS}) != len(ARMS):
        raise Int3Error("run_config_schema", "each arm needs its own system_id")
    return config


def run_config_digest(config: dict[str, Any]) -> str:
    return digest_obj(config)


def model_version_digest(config: dict[str, Any], arm: str) -> str:
    """模型与版本摘要：组标签、系统标识、模型标识三者一起取摘要。"""
    entry = config["arms"][arm]
    return digest_obj({"arm": arm, "system_id": entry["system_id"], "model_id": entry["model_id"]})


def cache_namespace(config_sha256: str, arm: str) -> str:
    """每组一个缓存命名空间，由运行配置摘要和组标签派生，三组互不相同。"""
    return "int3-cache-" + sha256_hex(f"pm-int3/cache-namespace/v1\n{config_sha256}\n{arm}".encode("utf-8"))[:16]


def three_arm_budget_config(config: dict[str, Any]) -> dict[str, Any]:
    """交给 `three_arm_replay.validate_budgets` 的预算视图（字段同名，直接取值）。"""
    return {name: config[name] for name in BUDGET_FIELDS}

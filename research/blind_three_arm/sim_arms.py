"""合成规则模拟臂（`synthetic_offline_only`）：仓内样例三组输出的生成器。不是模型，也不调用模型。

每个模拟臂只读自己的输入目录（`arm_pack.json`、`run_config.json`、`release.json`），用几条字符串规则
从题面拼出有序候选，再按“呈现位置”套用固定的事件脚本（超时、报错、拒答、重试、缺用量、空答）。
超时、报错、拒答这三种行另带一条 `status_reason`，写明它是脚本里排好的合成事件，不是真的出了什么故障。
规则由看过合成母版的作者手写，目的是让各种结果类别都出现一次；命中数没有任何含义。
用量数字是由题面长度算出来的假数，只用于演示计费与上限校验。输出格式里只有 `tokens_used`、`duration_ms`
这些字段可填，假数就填在那里；整份输出标着 `synthetic_offline_only`，计费口径据此把这些数记成 `simulated`，
不记成 `measured`（`billing.py`）。
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from .arm_io import CACHE_SCHEMA, OUTPUT_FILE, OUTPUT_SCHEMA, STATUS_REASON_KEY
from .common import ARMS, SIMULATION_STATUS, Int3Error, digest_obj, dump_json, read_bytes, read_json, sha256_hex
from .custody import PUBLIC_FILES
from .runconfig import cache_namespace, run_config_digest

_HYP_RE = re.compile(r"\(\s*\w+\s*:\s*([^()]+?)\s*\)")
# 事件脚本：键是题在可见包里的位置（从 0 起），与题目内容和答案无关。
EVENT_SCRIPT: dict[str, dict[int, str]] = {
    "A": {1: "timeout", 9: "error"},
    "B": {3: "refused", 5: "retry"},
    "C": {2: "missing_usage", 8: "empty_answer"},
}


def _parse(statement: str) -> tuple[list[str], str]:
    """`theorem 名 (h : X) … : 结论` → `(前提类型列表, 结论)`；只处理合成样例的这种写法。"""
    body = statement.split(None, 2)[2] if statement.startswith("theorem ") and len(statement.split(None, 2)) == 3 else statement
    hyps = [h.strip() for h in _HYP_RE.findall(body)]
    tail = _HYP_RE.sub("", body)
    conclusion = tail.split(":", 1)[1].strip() if ":" in tail else tail.strip()
    return hyps, conclusion


def _derivable(premises: list[str], conclusion: str, note: str) -> dict[str, Any]:
    return {
        "verdict": "derivable",
        "bridge": {"premises": premises, "conclusion": conclusion},
        "reason_code": None,
        "explanation": note,
    }


def _rule_goal(task: dict[str, Any]) -> dict[str, Any] | None:
    hyps, conclusion = _parse(task["goal"])
    return _derivable(hyps, conclusion, "rule:goal-hypotheses")


def _rule_facts(task: dict[str, Any]) -> dict[str, Any] | None:
    _, conclusion = _parse(task["goal"])
    facts = [c for h, c in map(_parse, task["context"]) if not h]
    return _derivable(facts, conclusion, "rule:context-facts")


def _rule_chain(task: dict[str, Any]) -> dict[str, Any] | None:
    goal_hyps, conclusion = _parse(task["goal"])
    for hyps, concl in map(_parse, task["context"]):
        if hyps and concl == conclusion and conclusion not in hyps:
            step = next((h for h in hyps if h not in goal_hyps), None)
            if step is not None:
                return _derivable(goal_hyps, step, "rule:chain-through-context")
    return None


def _rule_reject(task: dict[str, Any]) -> dict[str, Any] | None:
    goal_hyps, conclusion = _parse(task["goal"])
    parsed = [_parse(c) for c in task["context"]]
    facts = {c for h, c in parsed if not h}
    reason = None
    for hyps, concl in parsed:
        if concl == conclusion and hyps:
            if conclusion in hyps:
                reason = "circular"
            elif any(h not in goal_hyps and h not in facts for h in hyps):
                reason = "invalid_generalization"
            break
    else:
        if any("↔" in c for _, c in parsed):
            reason = "equivalence_bypass"
        elif len(goal_hyps) <= 1:
            reason = "missing_premise"
    if reason is None:
        return None
    return {"verdict": "not_derivable", "bridge": None, "reason_code": reason, "explanation": "rule:reject-pattern"}


# 三组的规则次序（即候选次序）。A 只出一条；B 不去重；C 先过拒绝规则。
RULE_ORDER = {
    "A": (_rule_goal,),
    "B": (_rule_goal, _rule_facts, _rule_chain, _rule_reject),
    "C": (_rule_reject, _rule_chain, _rule_facts, _rule_goal),
}
_PROFILE = {
    # 每组的假用量参数：基础 token、每条候选 token、调度 token、复核 token、调度 ms、复核 ms
    "A": {"base": 24, "per_candidate": 9, "scheduler_tokens": 0, "review_tokens": 0, "scheduler_ms": 0, "review_ms": 0},
    "B": {"base": 20, "per_candidate": 8, "scheduler_tokens": 6, "review_tokens": 0, "scheduler_ms": 4, "review_ms": 0},
    "C": {"base": 22, "per_candidate": 8, "scheduler_tokens": 6, "review_tokens": 10, "scheduler_ms": 4, "review_ms": 12},
}


def _usage(arm: str, model_id: str, task: dict[str, Any], n_candidates: int, event: str | None, run_config: dict[str, Any]) -> dict[str, Any]:
    prof = _PROFILE[arm]
    tokens = prof["base"] + 4 * len(task["context"]) + prof["per_candidate"] * n_candidates
    duration = 12 + 3 * len(task["context"]) + 5 * n_candidates
    overhead = {
        "scheduler_tokens": prof["scheduler_tokens"],
        "retry_tokens": 0,
        "review_tokens": prof["review_tokens"],
        "scheduler_ms": prof["scheduler_ms"],
        "retry_ms": 0,
        "review_ms": prof["review_ms"],
    }
    usage = {
        "model_id": model_id,
        "tokens_used": tokens,
        "tokens_estimated": None,
        "duration_ms": duration,
        "attempts": 1,
        "overhead": overhead,
    }
    if event == "retry":
        # 第一次尝试失败后重试：失败那次的用量照常计费，记在 retry_* 里。
        usage["attempts"] = 2
        overhead["retry_tokens"] = prof["base"]
        overhead["retry_ms"] = 12
    elif event == "timeout":
        # 超时：时间用到单题上限为止（含开销），已花掉的 token 照常计费。
        usage["duration_ms"] = run_config["per_case_time_cap_ms"] - overhead["scheduler_ms"] - overhead["review_ms"]
    elif event == "missing_usage":
        # 模拟“计量没取到”：这一项是 null，另给一个估算值；估算值单列，不会被并进合计。
        usage["tokens_used"] = None
        usage["tokens_estimated"] = tokens
    return usage


def synthetic_status_reason(status: str, position: int) -> str:
    """模拟臂给没有作答的行写的原因：明说是脚本排好的合成事件。只含状态和呈现位置，与题目内容和答案无关。"""
    return f"synthetic scripted event: {status} at presentation position {position} (rule-simulated arm, no model was called)"


def simulate_arm(arm_input_dir: Path, arm: str, output_dir: Path) -> dict[str, Any]:
    """只读 `arm_input_dir`，写出 `output_dir/arm_output.json` 与 `output_dir/cache/parsed_goals.json`。"""
    if arm not in ARMS:
        raise Int3Error("arm_label_mismatch", f"unknown arm {arm!r}")
    arm_input_dir, output_dir = Path(arm_input_dir), Path(output_dir)
    raw = {name: read_bytes(arm_input_dir / name) for name in PUBLIC_FILES}
    arm_pack = read_json(arm_input_dir / "arm_pack.json")
    run_config = read_json(arm_input_dir / "run_config.json")
    release = read_json(arm_input_dir / "release.json")
    if not isinstance(release, dict) or release.get("status") != SIMULATION_STATUS:
        # 规则模拟臂只许回答合成发布：在非合成发布上它的输出会被标成 sealed_run，报告里就看不出是模拟的了。
        raise Int3Error("simulation_forbidden", "rule-simulated arms may only answer a synthetic release")
    model_id = run_config["arms"][arm]["model_id"]
    config_sha = run_config_digest(run_config)
    namespace = cache_namespace(config_sha, arm)
    items, cache_entries = [], []
    for position, item in enumerate(arm_pack["items"]):
        task = item["task"]
        event = EVENT_SCRIPT[arm].get(position)
        candidates = [c for c in (rule(task) for rule in RULE_ORDER[arm]) if c is not None][: run_config["max_candidates"]]
        status = "answered"
        if event in ("timeout", "error", "refused"):
            status, candidates = event, []
        elif event == "empty_answer":
            candidates = []
        usage = None if event == "error" else _usage(arm, model_id, task, len(candidates), event, run_config)
        row = {"anon_id": item["anon_id"], "status": status, "candidates": candidates, "usage": usage}
        if status != "answered":
            row[STATUS_REASON_KEY] = synthetic_status_reason(status, position)
        items.append(row)
        cache_entries.append({"anon_id": item["anon_id"], "goal_sha256": sha256_hex(task["goal"].encode("utf-8"))})
    doc = {
        "schema": OUTPUT_SCHEMA,
        "arm": arm,
        "system_id": run_config["arms"][arm]["system_id"],
        "model_id": model_id,
        "status": release["status"],
        "release_sha256": release["release_sha256"],
        "run_config_sha256": config_sha,
        "arm_input_sha256": digest_obj({name: hashlib.sha256(data).hexdigest() for name, data in sorted(raw.items())}),
        "cache_namespace": namespace,
        "k": run_config["k"],
        "seed": run_config["seed"],
        "items": items,
    }
    dump_json(output_dir / OUTPUT_FILE, doc)
    dump_json(
        output_dir / "cache" / "parsed_goals.json",
        {"schema": CACHE_SCHEMA, "cache_namespace": namespace, "arm": arm, "entries": cache_entries},
    )
    return doc

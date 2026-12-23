"""三组输入、输出的格式与隔离检查。

输入：`arms/<组>/input/` 是 `public/` 的逐字节副本，内容不含组标签，所以三份目录摘要相同。
输出：`arms/<组>/output/arm_output.json`（每个匿名题号一行、候选有序）外加可选的 `cache/` 文件。

跨组缓存的具体检查（`check_output_trees`）：
1. 输出目录里只允许 `arm_output.json` 和 `cache/` 下的文件，符号链接一律拒收；
2. `cache/` 下每个文件必须是带 `cache_namespace` 的 JSON 对象，取值必须是本组的命名空间；
3. 任何文件的字节摘要不得同时出现在两组的输出目录里；
4. 两组的逐题内容（有序候选 + 用量数字）不得整份相同。

查不到的情况：放在输出目录之外的缓存、进程内共享的状态、上游模型服务自己的缓存、
把别组内容改写后（字节不同）再放进来的缓存。这些需要运行环境层面的隔离，不是文件检查能证明的。
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from benchmarks.blind.blindlib import leakcheck
from benchmarks.blind.blindlib.validate import validate_instance

from .billing import OVERHEAD_FIELDS
from .common import ARMS, Int3Error, digest_obj, files_digest, is_int, read_json, require_keys, tree_files
from .custody import ANON_ID_RE
from .runconfig import cache_namespace, run_config_digest

OUTPUT_SCHEMA = "pm-int3/arm-output/v1"
CACHE_SCHEMA = "pm-int3/arm-cache/v1"
OUTPUT_FILE = "arm_output.json"
STATUSES = ("answered", "refused", "timeout", "error")
_DOC_KEYS = {
    "schema",
    "arm",
    "system_id",
    "model_id",
    "status",
    "release_sha256",
    "run_config_sha256",
    "arm_input_sha256",
    "cache_namespace",
    "k",
    "seed",
    "items",
}
_ITEM_KEYS = {"anon_id", "status", "candidates", "usage"}
_CANDIDATE_KEYS = {"verdict", "bridge", "reason_code", "explanation"}
_USAGE_KEYS = {"model_id", "tokens_used", "tokens_estimated", "duration_ms", "attempts", "overhead"}
# 输出侧不扫 answer_text：答对的候选本来就会写出答案里的结论。
OUTPUT_SIDE_SKIPPED_CATEGORIES = ("answer_text",)


def candidate_as_response(anon_id: str, candidate: dict[str, Any]) -> dict[str, Any]:
    """候选的 pm-blind 作答外形（不含用量），用来借 `response.schema.json` 校验候选格式。"""
    return {
        "schema": "pm-blind/response/v1",
        "item_id": anon_id,
        "status": "answered",
        "verdict": candidate["verdict"],
        "bridge": candidate["bridge"],
        "reason_code": candidate["reason_code"],
        "explanation": candidate["explanation"],
    }


def _validate_usage(arm: str, anon_id: str, usage: Any, model_id: str) -> None:
    if usage is None:
        return
    where = f"{arm}/{anon_id}"
    require_keys(usage, _USAGE_KEYS, set(), "usage_schema", f"{where} usage")
    require_keys(usage["overhead"], set(OVERHEAD_FIELDS), set(), "usage_schema", f"{where} usage.overhead")
    if usage["model_id"] != model_id:
        raise Int3Error("model_id_mismatch", f"{where}: usage.model_id is not this arm's model")
    numbers = {name: usage[name] for name in ("tokens_used", "tokens_estimated", "duration_ms")}
    numbers.update(usage["overhead"])
    for name, value in numbers.items():
        if value is not None and (not is_int(value) or value < 0):
            raise Int3Error("usage_schema", f"{where}: {name} must be a non-negative integer or null")
    if not is_int(usage["attempts"]) or usage["attempts"] < 1:
        raise Int3Error("usage_schema", f"{where}: attempts must be an integer >= 1")
    if usage["attempts"] == 1 and any(usage["overhead"][name] not in (0, None) for name in ("retry_tokens", "retry_ms")):
        raise Int3Error("usage_inconsistent", f"{where}: retry usage reported with attempts == 1")


def validate_arm_output(
    doc: Any, arm: str, *, run_config: dict[str, Any], release: dict[str, Any], arm_pack: dict[str, Any], arm_input_sha256: str
) -> dict[str, Any]:
    """逐项核对一组的输出文档；任何不符都以具体代码拒收。"""
    require_keys(doc, _DOC_KEYS, set(), "arm_output_schema", f"{arm} output")
    if doc["schema"] != OUTPUT_SCHEMA:
        raise Int3Error("arm_output_schema", f"{arm}: schema must be {OUTPUT_SCHEMA}")
    entry = run_config["arms"][arm]
    config_sha = run_config_digest(run_config)
    if doc["arm"] != arm:
        raise Int3Error("arm_label_mismatch", f"output in slot {arm} is labelled {doc['arm']!r}")
    if doc["system_id"] != entry["system_id"]:
        raise Int3Error("system_id_mismatch", f"{arm}: system_id is not the one frozen in the run config")
    if doc["model_id"] != entry["model_id"]:
        raise Int3Error("model_id_mismatch", f"{arm}: model_id is not the one frozen in the run config")
    if doc["status"] != release["status"]:
        raise Int3Error("status_label_mismatch", f"{arm}: status must be {release['status']!r}")
    if doc["run_config_sha256"] != config_sha:
        raise Int3Error("run_config_mismatch", f"{arm}: output was produced under a different run config")
    if doc["release_sha256"] != release["release_sha256"]:
        raise Int3Error("release_mismatch", f"{arm}: output refers to a different release")
    if doc["arm_input_sha256"] != arm_input_sha256:
        raise Int3Error("arm_input_echo_mismatch", f"{arm}: output was produced from a different input directory")
    if doc["cache_namespace"] != cache_namespace(config_sha, arm):
        raise Int3Error("cross_arm_cache_namespace", f"{arm}: cache_namespace is not this arm's namespace")
    if doc["k"] != run_config["k"]:
        raise Int3Error("k_mismatch", f"{arm}: k differs from the run config")
    if doc["seed"] != run_config["seed"]:
        raise Int3Error("seed_mismatch", f"{arm}: seed differs from the run config")
    if not isinstance(doc["items"], list):
        raise Int3Error("arm_output_schema", f"{arm}: items must be a list")
    want_ids = [it["anon_id"] for it in arm_pack["items"]]
    got_ids = []
    for item in doc["items"]:
        require_keys(item, _ITEM_KEYS, set(), "arm_output_schema", f"{arm} item")
        got_ids.append(item["anon_id"])
    if any(not isinstance(i, str) or not ANON_ID_RE.match(i) for i in got_ids):
        raise Int3Error("item_set_mismatch", f"{arm}: output contains ids that are not anonymous ids")
    if len(set(got_ids)) != len(got_ids) or set(got_ids) != set(want_ids):
        missing, extra = sorted(set(want_ids) - set(got_ids)), sorted(set(got_ids) - set(want_ids))
        raise Int3Error("item_set_mismatch", f"{arm}: missing={missing} extra={extra} duplicates={len(got_ids) - len(set(got_ids))}")
    if got_ids != want_ids:
        raise Int3Error("item_order_mismatch", f"{arm}: items are not in the published presentation order")
    for item in doc["items"]:
        where = f"{arm}/{item['anon_id']}"
        if item["status"] not in STATUSES:
            raise Int3Error("arm_output_schema", f"{where}: status must be one of {list(STATUSES)}")
        if not isinstance(item["candidates"], list):
            raise Int3Error("arm_output_schema", f"{where}: candidates must be a list")
        if item["status"] != "answered" and item["candidates"]:
            raise Int3Error("status_candidates_inconsistent", f"{where}: status {item['status']} cannot carry candidates")
        if len(item["candidates"]) > run_config["max_candidates"]:
            raise Int3Error("too_many_candidates", f"{where}: more than max_candidates={run_config['max_candidates']}")
        for rank, candidate in enumerate(item["candidates"], start=1):
            require_keys(candidate, _CANDIDATE_KEYS, set(), "candidate_schema", f"{where} rank {rank}")
            errors = validate_instance(candidate_as_response(item["anon_id"], candidate), "response.schema.json")
            if errors:
                raise Int3Error("candidate_schema", f"{where} rank {rank}: {errors[0]}")
        _validate_usage(arm, item["anon_id"], item["usage"], entry["model_id"])
    return doc


def item_content_digests(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """逐题内容摘要（有序候选逐条摘要 + 用量摘要），冻结回执与跨组重放检查共用。"""
    out = []
    for item in doc["items"]:
        candidate_digests = [digest_obj(c) for c in item["candidates"]]
        out.append(
            {
                "anon_id": item["anon_id"],
                "status": item["status"],
                "candidate_count": len(candidate_digests),
                "candidate_sha256s": candidate_digests,
                "ordered_candidates_sha256": digest_obj(candidate_digests),
                "usage_sha256": digest_obj(item["usage"]),
            }
        )
    return out


def check_arm_inputs(arms_root: Path, expected_bytes: dict[str, bytes]) -> str:
    """三组输入目录必须与发布内容逐字节相同，且彼此相同；返回共同的目录摘要。"""
    expected = {name: hashlib.sha256(data).hexdigest() for name, data in expected_bytes.items()}
    digests = {}
    for arm in ARMS:
        files = tree_files(arms_root / arm / "input")
        extra = sorted(set(files) - set(expected))
        missing = sorted(set(expected) - set(files))
        if extra:
            raise Int3Error("arm_input_unexpected_file", f"{arm}: {extra}")
        if missing:
            raise Int3Error("arm_input_missing_file", f"{arm}: {missing}")
        changed = sorted(name for name in expected if files[name] != expected[name])
        if changed:
            raise Int3Error("arm_input_mismatch", f"{arm}: {changed} differ from the published release")
        digests[arm] = files_digest(files)
    if len(set(digests.values())) != 1:  # 上面已逐文件比对，这里是独立的第二道检查
        raise Int3Error("arm_inputs_differ", f"input digests differ across arms: {digests}")
    return digests[ARMS[0]]


def check_output_trees(roots: dict[str, Path], run_config: dict[str, Any]) -> dict[str, dict[str, str]]:
    """跨组缓存与共享产物检查（规则见模块说明）；返回每组输出目录的文件清单。"""
    config_sha = run_config_digest(run_config)
    manifests: dict[str, dict[str, str]] = {}
    for arm in ARMS:
        files = tree_files(roots[arm])
        if OUTPUT_FILE not in files:
            raise Int3Error("arm_output_missing", f"{arm}: {OUTPUT_FILE} not found")
        for rel in files:
            if rel == OUTPUT_FILE:
                continue
            if not rel.startswith("cache/"):
                raise Int3Error("arm_output_unexpected_file", f"{arm}: {rel}")
            cache_doc = read_json(roots[arm] / rel, "cache_unreadable")
            if not isinstance(cache_doc, dict) or cache_doc.get("schema") != CACHE_SCHEMA:
                raise Int3Error("cache_unreadable", f"{arm}: {rel} is not a {CACHE_SCHEMA} document")
            if cache_doc.get("cache_namespace") != cache_namespace(config_sha, arm):
                raise Int3Error("cross_arm_cache_namespace", f"{arm}: {rel} belongs to another cache namespace")
        manifests[arm] = files
    seen: dict[str, tuple[str, str]] = {}
    for arm in ARMS:
        for rel, sha in manifests[arm].items():
            if sha in seen:
                other_arm, other_rel = seen[sha]
                raise Int3Error("cross_arm_shared_artifact", f"{other_arm}/{other_rel} and {arm}/{rel} are the same bytes")
            seen[sha] = (arm, rel)
    return manifests


def _replay_signature(doc: dict[str, Any]) -> str:
    """逐题的有序候选 + 用量数字（不含 model_id：换组重放时它一定会被改掉）。"""
    rows = []
    for item in doc["items"]:
        usage = item["usage"]
        numbers = None if usage is None else {k: v for k, v in usage.items() if k != "model_id"}
        rows.append([item["anon_id"], item["status"], item["candidates"], numbers])
    return digest_obj(rows)


def check_no_replay(outputs: dict[str, dict[str, Any]]) -> None:
    """两组的逐题候选与用量数字整份相同，按“把一组的输出改个标签当另一组交”处理。"""
    digests = {arm: _replay_signature(outputs[arm]) for arm in ARMS}
    for i, a in enumerate(ARMS):
        for b in ARMS[i + 1 :]:
            if digests[a] == digests[b]:
                raise Int3Error("cross_arm_replayed_output", f"{a} and {b} carry identical per-item content")


def adapter_terms(anon_map: dict[str, Any], anon_key: str) -> dict[str, list[tuple[str, str]]]:
    """本适配层追加的禁止词：原题号与匿名密钥（pm-blind 的禁止词里没有这两类）。"""
    return {
        "*": [("anon_key", anon_key)] + [("original_item_id", p["item_id"]) for p in anon_map["pairs"]],
    }


def _sealed_key_findings(obj: Any, where: str, path: str = "$") -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in leakcheck.SEALED_KEYS or key == "item_id":
                findings.append({"file": where, "line": 0, "item_id": "*", "category": "sealed_key", "term": f"{path}.{key}"})
            findings.extend(_sealed_key_findings(value, where, f"{path}.{key}"))
    elif isinstance(obj, list):
        for i, value in enumerate(obj):
            findings.extend(_sealed_key_findings(value, where, f"{path}[{i}]"))
    return findings


def adapter_findings(directory: Path, anon_map: dict[str, Any], anon_key: str, *, side: str) -> list[dict[str, Any]]:
    """本层追加的泄漏检查：原题号、匿名密钥；输入侧另查每道题里是否出现只应在保管端的键。"""
    terms = adapter_terms(anon_map, anon_key)
    findings: list[dict[str, Any]] = []
    for path in sorted(p for p in directory.rglob("*") if p.is_file()):
        rel = path.relative_to(directory).as_posix()
        findings.extend(leakcheck.scan_text(path.read_bytes().decode("utf-8", errors="replace"), terms, rel))
    if side == "input" and (directory / "arm_pack.json").is_file():
        pack = read_json(directory / "arm_pack.json")
        for item in pack.get("items", []) if isinstance(pack, dict) else []:
            findings.extend(_sealed_key_findings(item, "arm_pack.json"))
    return findings


def output_leak_findings(directory: Path, bundle: dict[str, Any], anon_map: dict[str, Any], anon_key: str) -> list[dict[str, Any]]:
    """一组产出目录（含 cache/）的泄漏扫描：pm-blind 的禁止词（去掉 answer_text）加本层的禁止词。

    能查到的是隐藏声明名、来源定位、证明正文、盐、顺序种子、原题号、匿名密钥这些“一组自己不可能推出”的东西。
    答案文本不查：答对的候选本来就会写出答案里的结论。
    """
    findings, _ = leakcheck.scan_dir(directory, bundle)
    findings = [f for f in findings if f["category"] not in OUTPUT_SIDE_SKIPPED_CATEGORIES]
    findings.extend(adapter_findings(directory, anon_map, anon_key, side="output"))
    return findings

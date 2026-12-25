"""三组输入、输出的格式与隔离检查。

输入：`arms/<组>/input/` 是 `public/` 的逐字节副本，内容不含组标签，所以三份目录摘要相同。
输出：`arms/<组>/output/arm_output.json`（每个匿名题号一行、候选有序）外加可选的 `cache/` 文件。
没有作答的行（超时、报错、拒答）可以带一项 `status_reason`：这一组自己写的原因，原样保留，不参与判分和计费。

目录布局（`check_arms_layout`）：`arms/` 下只能有三个组目录，每个组目录下只能有 `input/` 与 `output/`。

跨组缓存的具体检查（冻结时由评测方做一次，评分与复算时保管端对冻结目录再做一次）：
1. 输出目录里只允许 `arm_output.json` 和 `cache/` 下的文件，符号链接一律拒收；
2. `cache/` 下每个文件必须是带 `cache_namespace` 的 JSON 对象，取值必须是本组的命名空间；
3. 任何文件的字节摘要不得同时出现在两组的输出目录里（同一组内两个相同的文件不算）；
4. 两组的逐题内容（有序候选 + 用量数字）不得整份相同。

另有一项只计数、不拒收的信号（`cross_arm_overlap`）：两组在同一题上给出相同的有序候选。
诚实的两组在容易的题上本来就可能写出相同的候选，所以它不能当作拒收依据，只交给复核人看。

查不到的情况：放在 `arms/` 之外的缓存、进程内共享的状态、上游模型服务自己的缓存、
把别组内容改写后（字节不同）再放进来的缓存或候选。这些需要运行环境层面的隔离，不是文件检查能证明的。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from benchmarks.blind.blindlib import leakcheck
from benchmarks.blind.blindlib.validate import validate_instance

from .billing import OVERHEAD_FIELDS
from .common import ARMS, Int3Error, digest_obj, encodable, files_digest, is_int, read_json, require_keys, tree_files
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
# 可选键：没有作答的行（`timeout` / `error` / `refused`）自报的原因。不给就不写这个键，或写 `null`；两种写法等价。
STATUS_REASON_KEY = "status_reason"
_ITEM_OPTIONAL_KEYS = {STATUS_REASON_KEY}
# 原因是一组自己写的自由文本，要有上限：按 UTF-8 编码后的字节数算。
STATUS_REASON_MAX_BYTES = 1024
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
    # 3.0 == 3 在 Python 里成立，但写进回执后摘要不同；k 与种子必须是整数。
    if not is_int(doc["k"]) or doc["k"] != run_config["k"]:
        raise Int3Error("k_mismatch", f"{arm}: k differs from the run config")
    if not is_int(doc["seed"]) or doc["seed"] != run_config["seed"]:
        raise Int3Error("seed_mismatch", f"{arm}: seed differs from the run config")
    if not isinstance(doc["items"], list):
        raise Int3Error("arm_output_schema", f"{arm}: items must be a list")
    want_ids = [it["anon_id"] for it in arm_pack["items"]]
    got_ids = []
    for item in doc["items"]:
        require_keys(item, _ITEM_KEYS, _ITEM_OPTIONAL_KEYS, "arm_output_schema", f"{arm} item")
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
        # JSON 允许把孤立代理项写成转义（反斜杠 u 加 d800），读进来之后编不成 UTF-8，后面每一处求摘要都会抛错。
        # 一组写出这样的字符串，拒收的是这一组的这一题，不是让三组的冻结一起以回溯结束。
        if not encodable(item):
            raise Int3Error("arm_output_not_encodable", f"{where}: the row holds text that cannot be encoded as UTF-8")
        if item["status"] not in STATUSES:
            raise Int3Error("arm_output_schema", f"{where}: status must be one of {list(STATUSES)}")
        if not isinstance(item["candidates"], list):
            raise Int3Error("arm_output_schema", f"{where}: candidates must be a list")
        if item["status"] != "answered" and item["candidates"]:
            raise Int3Error("status_candidates_inconsistent", f"{where}: status {item['status']} cannot carry candidates")
        if len(item["candidates"]) > run_config["max_candidates"]:
            raise Int3Error("too_many_candidates", f"{where}: more than max_candidates={run_config['max_candidates']}")
        _validate_status_reason(where, item)
        for rank, candidate in enumerate(item["candidates"], start=1):
            require_keys(candidate, _CANDIDATE_KEYS, set(), "candidate_schema", f"{where} rank {rank}")
            errors = validate_instance(candidate_as_response(item["anon_id"], candidate), "response.schema.json")
            if errors:
                raise Int3Error("candidate_schema", f"{where} rank {rank}: {errors[0]}")
        _validate_usage(arm, item["anon_id"], item["usage"], entry["model_id"])
    return doc


def status_reason_of(item: dict[str, Any]) -> str | None:
    """这一行自报的原因；没有这个键和写成 `null` 是一回事，都返回 `None`。"""
    return item.get(STATUS_REASON_KEY)


def _validate_status_reason(where: str, item: dict[str, Any]) -> None:
    """`status_reason`：只许出现在没有作答的行上；非空白的字符串，UTF-8 编码后不超过 `STATUS_REASON_MAX_BYTES` 字节。

    调用前这一行已经过了“编得成 UTF-8”的检查（`arm_output_not_encodable`），所以这里编码不会失败。
    不许空白串：没有原因就不写这个键（或写 `null`），不拿空串充数。
    """
    reason = status_reason_of(item)
    if reason is None:
        return
    if not isinstance(reason, str) or not reason.strip():
        raise Int3Error("arm_output_schema", f"{where}: {STATUS_REASON_KEY} must be a non-blank string or null")
    if len(reason.encode("utf-8")) > STATUS_REASON_MAX_BYTES:
        raise Int3Error("arm_output_schema", f"{where}: {STATUS_REASON_KEY} is longer than {STATUS_REASON_MAX_BYTES} UTF-8 bytes")
    if item["status"] == "answered":
        raise Int3Error("status_reason_inconsistent", f"{where}: an answered row cannot carry {STATUS_REASON_KEY}")


def item_content_digests(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """逐题内容摘要（有序候选逐条摘要 + 用量摘要 + 自报原因的摘要），冻结回执用。

    `status_reason_sha256` 每行都有：没给原因的行是 `null` 的摘要，这样“冻结后加上一条原因”和“改掉、去掉原因”都对不上。
    """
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
                "status_reason_sha256": digest_obj(status_reason_of(item)),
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


def check_arms_layout(arms_root: Path) -> None:
    """`arms/` 下只能有三个组目录，每个组目录下只能有 `input/` 与 `output/`；符号链接一律拒收。

    放在组目录里、但不在 `input/` 或 `output/` 下的文件，其余检查都不会去看，所以这里直接拒收。
    """
    if not arms_root.is_dir():
        raise Int3Error("directory_missing", arms_root.name)
    for entry in sorted(arms_root.iterdir(), key=lambda p: p.name):
        if entry.is_symlink():
            raise Int3Error("symlink_rejected", f"arms/{entry.name}")
        if entry.name not in ARMS or not entry.is_dir():
            raise Int3Error("arms_unexpected_entry", f"arms/{entry.name}")
    for arm in ARMS:
        arm_dir = arms_root / arm
        if not arm_dir.is_dir():
            raise Int3Error("directory_missing", f"arms/{arm}")
        for entry in sorted(arm_dir.iterdir(), key=lambda p: p.name):
            if entry.is_symlink():
                raise Int3Error("symlink_rejected", f"arms/{arm}/{entry.name}")
            if entry.name not in ("input", "output") or not entry.is_dir():
                raise Int3Error("arm_dir_unexpected_entry", f"arms/{arm}/{entry.name}")


def check_arm_output_tree(root: Path, arm: str, run_config: dict[str, Any]) -> dict[str, str]:
    """一组输出目录（或它的冻结副本）的单组检查：文件种类与缓存命名空间；返回文件清单。"""
    config_sha = run_config_digest(run_config)
    files = tree_files(root)
    if OUTPUT_FILE not in files:
        raise Int3Error("arm_output_missing", f"{arm}: {OUTPUT_FILE} not found")
    for rel in files:
        if rel == OUTPUT_FILE:
            continue
        if not rel.startswith("cache/"):
            raise Int3Error("arm_output_unexpected_file", f"{arm}: {rel}")
        cache_doc = read_json(root / rel, "cache_unreadable")
        if not isinstance(cache_doc, dict) or cache_doc.get("schema") != CACHE_SCHEMA:
            raise Int3Error("cache_unreadable", f"{arm}: {rel} is not a {CACHE_SCHEMA} document")
        if cache_doc.get("cache_namespace") != cache_namespace(config_sha, arm):
            raise Int3Error("cross_arm_cache_namespace", f"{arm}: {rel} belongs to another cache namespace")
    return files


def shared_artifacts(manifests: dict[str, dict[str, str]]) -> list[tuple[str, str, str, str]]:
    """字节摘要同时出现在两组里的文件：`(组, 路径, 另一组, 另一组的路径)`。同一组内的重复文件不算。"""
    seen: dict[str, list[tuple[str, str]]] = {}
    pairs = []
    for arm in sorted(manifests):
        for rel, sha in sorted(manifests[arm].items()):
            for other_arm, other_rel in seen.get(sha, []):
                if other_arm != arm:
                    pairs.append((other_arm, other_rel, arm, rel))
            seen.setdefault(sha, []).append((arm, rel))
    return pairs


def check_output_trees(roots: dict[str, Path], run_config: dict[str, Any]) -> dict[str, dict[str, str]]:
    """跨组缓存与共享产物检查（规则见模块说明）；返回每组输出目录的文件清单。"""
    manifests = {arm: check_arm_output_tree(roots[arm], arm, run_config) for arm in ARMS}
    for other_arm, other_rel, arm, rel in shared_artifacts(manifests):
        raise Int3Error("cross_arm_shared_artifact", f"{other_arm}/{other_rel} and {arm}/{rel} are the same bytes")
    return manifests


def _replay_signature(doc: dict[str, Any]) -> str:
    """逐题的有序候选 + 用量数字（不含 model_id：换组重放时它一定会被改掉）。"""
    rows = []
    for item in doc["items"]:
        usage = item["usage"]
        numbers = None if usage is None else {k: v for k, v in usage.items() if k != "model_id"}
        rows.append([item["anon_id"], item["status"], item["candidates"], numbers])
    return digest_obj(rows)


def replayed_pairs(outputs: dict[str, dict[str, Any]]) -> list[tuple[str, str]]:
    """逐题候选与用量数字整份相同的每一对组。`outputs` 可以只含一部分组。

    编不成 UTF-8 的输出求不了摘要：它不参加这项比较（其余的组照比），由 `validate_arm_output` 点名拒收。
    """
    digests: dict[str, str | None] = {}
    for arm in ARMS:
        if arm not in outputs:
            continue
        try:
            digests[arm] = _replay_signature(outputs[arm])
        except UnicodeError:
            digests[arm] = None
    present = [arm for arm in ARMS if digests.get(arm) is not None]
    return [(a, b) for i, a in enumerate(present) for b in present[i + 1 :] if digests[a] == digests[b]]


def replay_comparable(doc: Any) -> bool:
    """一份没有通过格式校验的输出文档（被拒收的组留作证据的那一份）能不能参加重放比较：形状够算出逐题内容摘要才行。"""
    try:
        _replay_signature(doc)
    except (KeyError, TypeError, AttributeError, IndexError, UnicodeError):
        return False
    return True


def check_no_replay(outputs: dict[str, dict[str, Any]]) -> None:
    """两组的逐题候选与用量数字整份相同，按“把一组的输出改个标签当另一组交”处理。"""
    for a, b in replayed_pairs(outputs):
        raise Int3Error("cross_arm_replayed_output", f"{a} and {b} carry identical per-item content")


def _content_only(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """候选的内容部分（判定、陈述、原因代码），不含 `explanation`：改一个空格的说明不该让两条候选变成“不同”。"""
    return [{"verdict": c["verdict"], "bridge": c["bridge"], "reason_code": c["reason_code"]} for c in candidates]


def cross_arm_overlap(outputs: dict[str, dict[str, Any] | None]) -> dict[str, Any]:
    """只计数、不拒收的信号：两组在同一题上给出相同的有序候选（候选为空的行不算）。

    - `identical_ordered_candidates`：有序候选的内容（不含 `explanation`、不含用量）相同的题数；
    - `identical_candidates_and_usage_numbers`：连 `explanation` 与用量数字（不含 `model_id`）都相同的题数，
      这在两次独立运行之间很难碰巧出现；
    - `all_answered_in_both_identical`：两组都给了候选的题，内容全部相同（至少一题）。
    任一组的输出读不了或格式不对时，该对记 `None`。
    """
    pairs: dict[str, Any] = {}
    for i, a in enumerate(ARMS):
        for b in ARMS[i + 1 :]:
            name = f"{a}_vs_{b}"
            try:
                rows_a = {it["anon_id"]: it for it in outputs[a]["items"]}
                rows_b = {it["anon_id"]: it for it in outputs[b]["items"]}
                both = same_content = same_all = 0
                for anon in sorted(set(rows_a) & set(rows_b)):
                    x, y = rows_a[anon], rows_b[anon]
                    if not x["candidates"] or not y["candidates"]:
                        continue
                    both += 1
                    if digest_obj(_content_only(x["candidates"])) != digest_obj(_content_only(y["candidates"])):
                        continue
                    same_content += 1
                    numbers = [None if u is None else {k: v for k, v in u.items() if k != "model_id"} for u in (x["usage"], y["usage"])]
                    if x["candidates"] == y["candidates"] and numbers[0] is not None and numbers[0] == numbers[1]:
                        same_all += 1
            except (KeyError, TypeError, AttributeError):
                pairs[name] = None
                continue
            pairs[name] = {
                "items_with_candidates_in_both": both,
                "identical_ordered_candidates": same_content,
                "identical_candidates_and_usage_numbers": same_all,
                "all_answered_in_both_identical": bool(both) and same_content == both,
            }
    return {
        "role": "review_signal_not_a_rejection",
        "note": "两组在同一题上的有序候选相同的题数。容易的题上诚实的两组也会相同，所以只供复核人参考，不影响完整性结论。",
        "pairs": pairs,
    }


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
        raw = path.read_bytes()
        findings.extend(leakcheck.scan_text(raw.decode("utf-8", errors="replace"), terms, rel))
        if side == "output":
            findings.extend(leakcheck.scan_text(decoded_json_text(raw), terms, rel))
    if side == "input" and (directory / "arm_pack.json").is_file():
        pack = read_json(directory / "arm_pack.json")
        for item in pack.get("items", []) if isinstance(pack, dict) else []:
            findings.extend(_sealed_key_findings(item, "arm_pack.json"))
    return findings


def _strings(obj: Any):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for key, value in obj.items():
            yield key
            yield from _strings(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from _strings(value)


def decoded_json_text(raw: bytes) -> str:
    """文件是 JSON 时，返回其中全部字符串（键与值）解码后的文本，一条一行；不是 JSON 时返回空串。

    一组写出的 JSON 可以把非 ASCII 字符写成 `\\uXXXX`（Python `json.dumps` 的默认行为），
    字节层面的子串匹配看不到其中的证明正文。解码后再扫一遍才看得到。
    """
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return ""
    return "\n".join(_strings(doc))


def output_leak_findings(directory: Path, bundle: dict[str, Any], anon_map: dict[str, Any], anon_key: str) -> list[dict[str, Any]]:
    """一组产出目录（含 cache/）的泄漏扫描：pm-blind 的禁止词（去掉 answer_text）加本层的禁止词。

    能查到的是隐藏声明名、来源定位、证明正文、盐、顺序种子、原题号、匿名密钥这些“一组自己不可能推出”的东西。
    答案文本不查：答对的候选本来就会写出答案里的结论。
    每个文件扫两遍：原始字节一遍（pm-blind 的 `scan_dir`），JSON 解码后的字符串一遍；同一处发现只记一次。
    """
    findings, _ = leakcheck.scan_dir(directory, bundle)
    terms = leakcheck.bundle_terms(bundle)
    for path in sorted(p for p in directory.rglob("*") if p.is_file()):
        rel = path.relative_to(directory).as_posix()
        findings.extend(leakcheck.scan_text(decoded_json_text(path.read_bytes()), terms, rel))
    findings = [f for f in findings if f["category"] not in OUTPUT_SIDE_SKIPPED_CATEGORIES]
    findings.extend(adapter_findings(directory, anon_map, anon_key, side="output"))
    unique: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for finding in findings:
        # 行号在两遍扫描里含义不同（文件行 / 解码后第几个字符串），去重时不看它，也不写进报告。
        key = (finding["file"], finding["item_id"], finding["category"], finding["term"])
        unique.setdefault(key, {"file": finding["file"], "item_id": finding["item_id"], "category": finding["category"], "term": finding["term"]})
    return [unique[key] for key in sorted(unique)]


def leak_counts(findings: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for finding in findings:
        counts[finding["category"]] = counts.get(finding["category"], 0) + 1
    return dict(sorted(counts.items()))

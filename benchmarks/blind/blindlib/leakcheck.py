"""泄漏检查：候选可见包与候选可见目录（提示、证明正文、声明名、检索索引、缓存）不得透露答案。

检查项（每题从封存包派生禁止词，再扫描候选可见文件）：
- `decl_name` / `decl_name_token`：被隐藏声明的全名，以及未在该题可见文本中出现的名字词元；
- `source_locator`：`路径:行号`、源文件路径与文件名；
- `answer_text`：答案结论（若不等于题面已给出的目标）、反例、判据说明的长句；
- `proof_body`：被隐藏证明正文的逐行文本；
- `salt` / `order_seed`：任何盐或顺序种子；
- `sealed_key`：候选可见题里出现答案、判据、复核、来源定位等只应存在于保管端的键。
可见包本身还必须与封存包的投影逐题相等（题面、题序、题集都不能被改）。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .canonical import BlindError, TOOL_VERSION
from .publish import QUESTION_TEMPLATES, pack_digest, public_item, published_order
from .seal import check_bundle_against_commitment
from .validate import require_valid, validate_instance

GENERIC_NAME_TOKENS = frozenset(
    {
        # 常见数学/Lean 词
        "theorem", "lemma", "proof", "identity", "kit", "lean", "mathlib", "algebraic", "algebra",
        "math", "number", "theory", "the", "and", "for", "with", "from", "that", "this", "basic",
        "data", "list", "int", "nat", "real", "ring", "sum", "bound", "lower", "upper", "left", "right",
        # 本工具自身的词表（题型、状态、字段名）：出现在承诺/可见包里不代表泄漏声明名
        "hidden", "step", "bridge", "intermediate", "transfer", "negative", "change", "condition",
        "parameter", "range", "missing", "premise", "equivalence", "bypass", "circular", "cross",
        "version", "invalid", "generalization", "reviewed", "draft", "unreviewed", "unqualified",
        "synthetic", "calibration", "formal", "status", "family", "subtype", "item", "commitment",
        "public", "answer", "question", "context", "goal", "task", "source", "license", "line",
        "path", "decl", "repo", "commit", "slot", "derivable", "reason", "code", "true", "false",
        "null", "schema", "split", "profile", "salt", "order", "seed",
    }
)
MIN_TOKEN_LEN = 4
MIN_LINE_CHARS = 16
MAX_SCAN_BYTES = 16 * 1024 * 1024
SEALED_KEYS = ("answer", "criterion", "verification", "review", "source", "status", "family", "subtype", "proof_body", "rationale", "salt", "order_seed")


def name_tokens(decl: str) -> set[str]:
    out: set[str] = set()
    for part in re.split(r"[._]+", decl):
        for tok in re.findall(r"[A-Z]+(?![a-z])|[A-Z][a-z0-9]*|[a-z0-9]+", part):
            if len(tok) >= MIN_TOKEN_LEN and tok.lower() not in GENERIC_NAME_TOKENS:
                out.add(tok)
    return out


def visible_text(item: dict[str, Any]) -> str:
    task = item["task"]
    return "\n".join([task["goal"], *task["context"], QUESTION_TEMPLATES[task["question_id"]]])


def _long_lines(text: str | None) -> list[str]:
    if not text:
        return []
    return [ln.strip() for ln in str(text).splitlines() if len(ln.strip()) >= MIN_LINE_CHARS]


def forbidden_terms(item: dict[str, Any]) -> list[tuple[str, str]]:
    """单题的禁止词 `(类别, 词)`；题面已给出的文本不算泄漏。"""
    src, ans = item["source"], item["answer"]
    visible = visible_text(item)
    vis_lower = visible.lower()
    terms: list[tuple[str, str]] = [("decl_name", src["decl"])]
    for tok in sorted(name_tokens(src["decl"])):
        if tok.lower() not in vis_lower:
            terms.append(("decl_name_token", tok))
    base = src["path"].rsplit("/", 1)[-1]
    for loc in (f"{src['path']}:{src['line']}", src["path"], base):
        if loc.lower() not in vis_lower:
            terms.append(("source_locator", loc))
    bridge = ans.get("bridge")
    if isinstance(bridge, dict) and bridge.get("conclusion") and bridge["conclusion"] not in visible:
        terms.append(("answer_text", bridge["conclusion"]))
    if ans.get("counterexample"):
        terms.append(("answer_text", ans["counterexample"]))
    for ln in _long_lines(ans.get("rationale")):
        terms.append(("answer_text", ln))
    for ln in _long_lines(ans.get("proof_body")):
        terms.append(("proof_body", ln))
    seen: set[tuple[str, str]] = set()
    return [t for t in terms if not (t in seen or seen.add(t))]


def bundle_terms(bundle: dict[str, Any]) -> dict[str, list[tuple[str, str]]]:
    out = {e["item"]["item_id"]: forbidden_terms(e["item"]) for e in bundle["items"]}
    out["*"] = [("salt", e["salt"]) for e in bundle["items"]] + [("order_seed", bundle["order_seed"])]
    return out


def scan_text(text: str, terms: dict[str, list[tuple[str, str]]], where: str) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for item_id, pairs in terms.items():
            for category, term in pairs:
                if term and term in line:
                    findings.append({"file": where, "line": line_no, "item_id": item_id, "category": category, "term": term})
    return findings


def _sealed_key_findings(obj: Any, item_id: str, where: str, path: str = "$") -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in SEALED_KEYS:
                findings.append({"file": where, "line": 0, "item_id": item_id, "category": "sealed_key", "term": f"{path}.{key}"})
            findings.extend(_sealed_key_findings(value, item_id, where, f"{path}.{key}"))
    elif isinstance(obj, list):
        for i, value in enumerate(obj):
            findings.extend(_sealed_key_findings(value, item_id, where, f"{path}[{i}]"))
    return findings


def check_public_pack(
    pack: dict[str, Any], bundle: dict[str, Any], commitment: dict[str, Any], *, include_unqualified: bool = False
) -> list[dict[str, Any]]:
    """可见包与封存包/承诺的一致性 + 文本扫描；返回发现列表（空 = 干净）。"""
    findings: list[dict[str, Any]] = []
    where = "public_pack.json"
    for err in validate_instance(pack, "documents.schema.json", "#/$defs/PublicPack"):
        findings.append({"file": where, "line": 0, "item_id": "*", "category": "schema", "term": err})
    issues = check_bundle_against_commitment(bundle, commitment)
    if issues:
        raise BlindError("bundle does not match commitment: " + "; ".join(f"{i['item_id']}:{i['issue']}" for i in issues[:6]))
    if pack["commitment_sha256"] != commitment["set_commitment_sha256"]:
        findings.append({"file": where, "line": 0, "item_id": "*", "category": "commitment", "term": "commitment_sha256 mismatch"})
    if pack["pack_sha256"] != pack_digest(pack):
        findings.append({"file": where, "line": 0, "item_id": "*", "category": "pack_digest", "term": "pack_sha256 mismatch"})
    by_id = {e["item"]["item_id"]: e["item"] for e in bundle["items"]}
    expected_ids = [i for i, it in by_id.items() if include_unqualified or it["status"] != "unqualified"]
    got_ids = [it["item_id"] for it in pack["items"]]
    if got_ids != published_order(bundle["order_seed"], expected_ids):
        findings.append({"file": where, "line": 0, "item_id": "*", "category": "item_set_or_order", "term": f"expected order {published_order(bundle['order_seed'], expected_ids)}, got {got_ids}"})
    for pub in pack["items"]:
        iid = pub["item_id"]
        if iid in by_id and pub != public_item(by_id[iid]):
            findings.append({"file": where, "line": 0, "item_id": iid, "category": "projection", "term": "public item differs from the sealed projection"})
        findings.extend(_sealed_key_findings(pub, iid, where))
    import json

    findings.extend(scan_text(json.dumps(pack, ensure_ascii=False, sort_keys=True), bundle_terms(bundle), where))
    return findings


def scan_dir(directory: str | Path, bundle: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """扫描候选可见目录（检索索引、缓存等）；返回 `(发现, 已扫描文件列表)`。"""
    root = Path(directory)
    if not root.is_dir():
        raise BlindError(f"not a directory: {root}")
    terms = bundle_terms(bundle)
    findings: list[dict[str, Any]] = []
    scanned: list[str] = []
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        rel = path.relative_to(root).as_posix()
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise BlindError(f"cannot read {rel}: {exc.__class__.__name__}") from exc
        if len(raw) > MAX_SCAN_BYTES or b"\x00" in raw[:8192]:
            findings.append({"file": rel, "line": 0, "item_id": "*", "category": "unscannable", "term": "binary or oversized file in candidate-facing directory"})
            continue
        scanned.append(rel)
        findings.extend(scan_text(raw.decode("utf-8", errors="replace"), terms, rel))
    return findings, scanned


def leak_report(
    pack: dict[str, Any],
    bundle: dict[str, Any],
    commitment: dict[str, Any],
    *,
    directory: str | Path | None = None,
    include_unqualified: bool = False,
) -> dict[str, Any]:
    findings = check_public_pack(pack, bundle, commitment, include_unqualified=include_unqualified)
    scanned: list[str] = ["public_pack.json"]
    if directory is not None:
        dir_findings, dir_scanned = scan_dir(directory, bundle)
        findings.extend(dir_findings)
        scanned.extend(f"{Path(directory).name}/{s}" for s in dir_scanned)
    counts: dict[str, int] = {}
    for f in findings:
        counts[f["category"]] = counts.get(f["category"], 0) + 1
    return {
        "schema": "pm-blind/leak-report/v1",
        "tool_version": TOOL_VERSION,
        "set_id": bundle["set_id"],
        "split": bundle["split"],
        "pack_sha256": pack["pack_sha256"],
        "ok": not findings,
        "files_scanned": scanned,
        "findings": findings,
        "counts_by_category": dict(sorted(counts.items())),
    }

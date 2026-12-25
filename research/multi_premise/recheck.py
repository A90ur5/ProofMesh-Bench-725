"""第 2 跳：固定源复核。没有 **必过项全过** 的复核回执，候选不得晋升为通过。

在 `dev` 上可做的部分（#58 的 `recheck_from_source` 尚未合入，为它留了具名空位）：

1. `slot_binding`：记录的槽位、模块、路径与槽位文件一致；
2. `source_file_sha256`：仓库里这份源码的 SHA-256 等于记录里的 `file_sha256`；
3. `slot_pin`：槽位文件对该模块的固定摘要也等于它；
4. `declaration_header_line`：`line_no` 那一行确实是该声明的声明头；
5. `kernel_declaration` / `kernel_premise_names`：与 #49 的 Lean 内核导出对照声明位置、
   前提名、个数与顺序（导出来自证据包；现场或已提交两种取法见 evidence.py）；
6. `kernel_text_bridge`：记录里的前提与结论文本，经两条**精确**改写后与内核打印文本逐字相等。

第 6 项的改写只有两条：把记录里的 let 绑定名整词替换成带括号的取值；把内核文本里声明自身
命名空间的前缀去掉。之后做字符串全等比较。对不上不代表记录有错，只代表本复核确认不了，
状态记 `failed`，候选停在未知。前提在各跳之间仍然只按名字对齐，这里的文本比较不参与对齐。

回执的 `binding` 写下被复核的那条陈述的摘要、来源、版本与关系标签。评分入口按内容把候选与隐藏记录
同它比较，而不是只看候选自己登记的回执编号。

内核导出从哪里来（现场 Lean，还是已提交的证据包）不写进回执：回执只由记录、槽位与导出内容决定，
两种取法得到同一份回执。取法由调用方另行标注（`cli recheck` 的输出与退出码，`cli run` 的 run-status）。

回执的整体状态不许说得比实际执行的多。必过项之外还有两个附加项（`ADDITIONAL_CHECKS`）：

- `atlas_entries_binding`：记录声称的图谱摘要与 pm-atlas 重新索引是否一致。调用方给了重新索引的摘要才算执行；
- `upstream_recheck_from_source`：留给 #58 的 `recheck_from_source`，在 `dev` 上执行不了，恒为 `not_available`。

状态取值（`execution_summary`，生成与校验共用同一个函数）：

- `failed`：任何一项执行了且没过（含附加项）；
- `not_run`：没有失败，但必过项里有没执行的；
- `required_checks_passed`：必过项全过，但还有附加项没执行。**这不是整体通过**，没执行的列在 `unexecuted_checks`；
- `passed`：每一项都执行了且通过（附加项对该记录不适用的除外）。只要有一项没执行，就不会是这个值。

回执顶层同时列出 `executed_checks`、`unexecuted_checks`（带状态与原因）、`not_applicable_checks`，
三者与状态一样都在 `receipt_sha256` 的覆盖范围内，并且必须能由逐项结果重新推出。

两个附加项自己的状态还要与同一份回执的其余内容相符（`validate_receipt`）：

- 被复核的记录带图谱摘要（`binding.version.atlas_entries_sha256` 不为空）时，`atlas_entries_binding` 不得记 `not_applicable`；
  记 `passed` / `failed` 时，`detail` 必须写着重新索引得到的摘要与记录的摘要，后者等于 `binding` 里的那个，两者相同才是 `passed`；
- 记录不带图谱摘要时只有两种写法：`not_applicable`；或者槽位级的 `failed`——调用方本次重新索引这个槽位得到的摘要，
  与同槽位带图谱摘要的记录（公开样例）声称的不同，`detail` 写着这两个摘要且两者不同。`passed` / `not_run` 都不接受。
  槽位级这一种只会把回执变成 `failed`，放宽不了任何结论；
- `upstream_recheck_from_source` 在本版本里只接受 `not_available`（两个摘要为空）：本版本没有任何代码能执行它，
  声称它执行过的回执不是本版本产生的，按契约错误拒收。所以**本版本校验得过的回执不会是 `passed`**。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from research.relation_evidence.contract import load_slot

from .candidate import TOOLCHAIN_KEYS, inline_lets, statement_sha256, version_for
from .common import (
    RECHECK_SCHEMA, REPO_ROOT, SHA256, SOURCE_RECORD_SCHEMA, ContractError, digest, exact_keys, file_sha256, seal, sealed,
)
from .evidence import SLOT

REQUIRED_CHECKS = (
    "slot_binding", "source_file_sha256", "slot_pin", "declaration_header_line",
    "kernel_declaration", "kernel_premise_names", "kernel_text_bridge",
)
# 必过项之外的附加项：不计入必过，但执行了且失败时回执整体为 failed；没执行时回执不得写成 `passed`。
ADDITIONAL_CHECKS = ("atlas_entries_binding", "upstream_recheck_from_source")
STATUS_ALL_PASSED = "passed"
STATUS_REQUIRED_PASSED = "required_checks_passed"
RECEIPT_STATUSES = (STATUS_ALL_PASSED, STATUS_REQUIRED_PASSED, "failed", "not_run")
# 可以支持晋升的回执状态。`required_checks_passed` 的回执仍可支持晋升，评分结果会原样带出未执行项。
PROMOTABLE_STATUSES = (STATUS_ALL_PASSED, STATUS_REQUIRED_PASSED)
_ADDITIONAL_STATUSES = {
    "atlas_entries_binding": ("passed", "failed", "not_run", "not_applicable"),
    "upstream_recheck_from_source": ("passed", "failed", "not_run", "not_available"),
}
_UNEXECUTED = ("not_run", "not_available")
# 本版本执行不了 `upstream_recheck_from_source`，校验时只接受这个状态。#58 合入并接上之后再放开（见文档「#58 合入后的重新验收」）。
UPSTREAM_STATUS_IN_THIS_VERSION = "not_available"
_ATLAS_EXECUTED_DETAIL = re.compile(r"re-index ([0-9a-f]{64}), record ([0-9a-f]{64})")
# 记录自身不带图谱摘要、但本次重新索引与同槽位参照摘要不一致时的写法。只可能是 failed。
_ATLAS_SLOT_LEVEL_DETAIL = re.compile(
    r"slot re-index ([0-9a-f]{64}), slot reference ([0-9a-f]{64}); the record itself carries no atlas digest")
_KIT_ROOT = "kb/entries/lean_kits.d"
_SPACE = re.compile(r"\s+")


def _squash(text: str) -> str:
    return _SPACE.sub(" ", text).strip()


def bridge_static(text: str, let_bindings: list[dict[str, str]]) -> str:
    """记录文本 → 比较形：let 绑定名整词替换为 `(取值)`，后声明的先替换。与评分入口的自足形态同一函数。"""
    return inline_lets(text, let_bindings)


def bridge_kernel(text: str, declaration: str) -> str:
    """内核打印文本 → 比较形：去掉声明自身命名空间的前缀。"""
    namespace = declaration.rsplit(".", 1)[0] if "." in declaration else ""
    if namespace:
        text = re.sub(rf"(?<![\w.'])" + re.escape(namespace + "."), "", text)
    return _squash(text)


def execution_summary(checks: list[dict[str, Any]], atlas: dict[str, Any], upstream: dict[str, Any]) -> dict[str, Any]:
    """由逐项结果推出回执顶层的四个字段：状态、已执行项、未执行项、不适用项。

    只要有一项没执行（`not_run` / `not_available`），状态就不会是 `passed`。
    """
    items = [(c["id"], c["status"], c["detail"]) for c in checks]
    items.append((ADDITIONAL_CHECKS[0], atlas["status"], atlas["detail"]))
    items.append((ADDITIONAL_CHECKS[1], upstream["status"], upstream["reason"]))
    unexecuted = [{"id": i, "status": s, "reason": r} for i, s, r in items if s in _UNEXECUTED]
    blocking = {u["id"] for u in unexecuted} & set(REQUIRED_CHECKS)
    if any(s == "failed" for _i, s, _r in items):
        status = "failed"
    elif blocking or not set(REQUIRED_CHECKS) <= {i for i, _s, _r in items}:
        status = "not_run"
    elif unexecuted:
        status = STATUS_REQUIRED_PASSED
    else:
        status = STATUS_ALL_PASSED
    return {
        "status": status,
        "executed_checks": [i for i, s, _r in items if s in ("passed", "failed")],
        "unexecuted_checks": unexecuted,
        "not_applicable_checks": [i for i, s, _r in items if s == "not_applicable"],
    }


def repo_path_of(record: dict[str, Any]) -> str:
    """记录指向的源码文件在仓库里的路径。#58 样例的 `rel_path` 相对槽位根目录。"""
    source = record["source"]
    if source.get("path_base") == "repo":
        return source["rel_path"]
    return f"{_KIT_ROOT}/{record['slot_id']}/{source['rel_path']}"


def recheck_fixed_source(
    record: dict[str, Any], *, kernel_card: dict[str, Any] | None, slot_path: Path = SLOT,
    repo_root: Path = REPO_ROOT, atlas_entries_sha256: str | None = None,
    slot_atlas_reference_sha256: str | None = None,
) -> dict[str, Any]:
    """对一条固定源记录做复核，返回回执。`kernel_card` 为 None 时内核三项记 `not_run`，整体不算通过。

    `atlas_entries_sha256` 是调用方用 pm-atlas 重新索引得到的摘要：给了才算执行了 `atlas_entries_binding`，
    与记录不符时回执整体为 `failed`；不给则该项记 `not_run`，回执至多是 `required_checks_passed`。

    `slot_atlas_reference_sha256` 只对自身不带图谱摘要的记录（取自内核导出的那些）有用：它是同一槽位里带图谱摘要的
    记录（公开样例）声称的摘要。与 `atlas_entries_sha256` 一起给出且两者不同，说明本次重新索引与这个槽位的参照
    对不上，回执同样为 `failed`。两者相同、或只给了其中一个时，该项仍记 `not_applicable`：这个参数只能收紧。
    """
    if not isinstance(record, dict) or record.get("schema") != SOURCE_RECORD_SCHEMA or not sealed(record, "record_sha256"):
        raise ContractError("source record: schema or self-digest mismatch")
    slot = load_slot(slot_path)
    checks: list[dict[str, Any]] = []

    def add(check_id: str, ok: bool | None, detail: str) -> None:
        checks.append({"id": check_id, "status": "not_run" if ok is None else "passed" if ok else "failed", "detail": detail})

    source, declaration = record["source"], record["declaration"]
    path = repo_path_of(record)
    module = next((m for m in slot["modules"] if m["module"] == source["module"]), None)
    bound = record["slot_id"] == slot["slot_id"] and module is not None and module["path"] == path
    add("slot_binding", bound, f"slot {record['slot_id']}, module {source['module']}, path {path}")

    file = repo_root / path
    actual = file_sha256(file) if bound and file.is_file() and not file.is_symlink() else None
    add("source_file_sha256", actual == source["file_sha256"], f"file {actual}, record {source['file_sha256']}")
    add("slot_pin", bool(module) and module["sha256"] == source["file_sha256"],
        f"slot pin {module['sha256'] if module else None}, record {source['file_sha256']}")

    short = declaration.rsplit(".", 1)[-1]
    header = None
    if actual is not None:
        lines = file.read_text(encoding="utf-8").splitlines()
        header = lines[source["line_no"] - 1] if source["line_no"] <= len(lines) else None
    # 两种声明头：`theorem/lemma/def/axiom 名字`，或结构体字段 `名字 :`（如 DirichletRing 的各条公理）。
    header_ok = header is not None and re.match(
        rf"\s*(?:(?:(?:private|protected|noncomputable)\s+)*(?:theorem|lemma|def|axiom)\s+{re.escape(short)}(?![\w'.])"
        rf"|{re.escape(short)}\s*:)", header
    ) is not None
    add("declaration_header_line", header_ok, f"line {source['line_no']}: {header.strip() if header else None}")

    names = [p["name"] for p in record["premises"]]
    forms: dict[str, Any] = {"premises": [], "conclusion": None}
    if kernel_card is None:
        for check_id in ("kernel_declaration", "kernel_premise_names", "kernel_text_bridge"):
            add(check_id, None, "no Lean export available")
    else:
        exact_keys(kernel_card, "kernel card",
                   {"name", "kind", "module", "line", "is_prop", "is_prop_def", "variables", "premises", "conclusion", "conclusion_shape"},
                   {"depends_on"})
        located = (kernel_card["name"], kernel_card["module"], kernel_card["line"]) == (declaration, source["module"], source["line_no"])
        add("kernel_declaration", located and (kernel_card["is_prop"] or kernel_card["is_prop_def"]),
            f"kernel: {kernel_card['kind']} {kernel_card['name']} at {kernel_card['module']}:{kernel_card['line']}")
        kernel_names = [p["name"] for p in kernel_card["premises"]]
        add("kernel_premise_names", kernel_names == names, f"kernel {kernel_names}, record {names}")
        same = kernel_names == names
        kernel_form = record["text_form"] == "kernel_pp"

        def agree(record_text: str, kernel_text: str | None) -> bool:
            if kernel_text is None:
                return False
            if kernel_form:  # 记录本身就是内核打印文本：直接比较，不做改写
                return _squash(record_text) == _squash(kernel_text)
            return bridge_static(record_text, record["let_bindings"]) == bridge_kernel(kernel_text, declaration)

        for p in record["premises"]:
            kp = next((k for k in kernel_card["premises"] if k["name"] == p["name"]), None)
            equal = agree(p["text"], kp["type"] if kp else None)
            forms["premises"].append({"name": p["name"], "record_text": p["text"],
                                      "kernel_text": kp["type"] if kp else None, "bridge_equal": equal})
            same = same and equal
        conclusion_equal = agree(record["conclusion"]["text"], kernel_card["conclusion"])
        forms["conclusion"] = {"record_text": record["conclusion"]["text"], "kernel_text": kernel_card["conclusion"],
                               "bridge_equal": conclusion_equal}
        add("kernel_text_bridge", same and conclusion_equal,
            "direct equality (record is kernel text)" if kernel_form
            else "exact equality after let-substitution and own-namespace prefix removal")

    expected_atlas = record["version"].get("atlas_entries_sha256")
    if expected_atlas is None:
        atlas = {"status": "not_applicable", "detail": "the record carries no atlas binding"}
        if None not in (atlas_entries_sha256, slot_atlas_reference_sha256) and atlas_entries_sha256 != slot_atlas_reference_sha256:
            for value in (atlas_entries_sha256, slot_atlas_reference_sha256):
                if not isinstance(value, str) or not SHA256.fullmatch(value):
                    raise ContractError("slot-level atlas digests must be lowercase SHA-256")
            atlas = {"status": "failed", "detail": f"slot re-index {atlas_entries_sha256}, slot reference "
                                                   f"{slot_atlas_reference_sha256}; the record itself carries no atlas digest"}
    elif atlas_entries_sha256 is None:
        atlas = {"status": "not_run", "detail": "no pm-atlas re-index was supplied to this receipt; the command line executes "
                                               "it per run when pm-atlas is available and reports the result in its own output"}
    else:
        atlas = {"status": "passed" if atlas_entries_sha256 == expected_atlas else "failed",
                 "detail": f"re-index {atlas_entries_sha256}, record {expected_atlas}"}
    # 留给 #58 合入后的 `semantic_adapter.recheck_from_source`：届时填入两个摘要并纳入必过项。
    upstream = {"status": UPSTREAM_STATUS_IN_THIS_VERSION, "reason": "PR #58 未合入 dev，pm-atlas 尚无 --semantic-out",
                "atlas_entries_sha256": None, "records_sha256": None}
    summary = execution_summary(checks, atlas, upstream)

    body = {
        "schema": RECHECK_SCHEMA,
        "record_sha256": record["record_sha256"],
        "declaration": declaration,
        "slot_id": record["slot_id"],
        "text_form": record["text_form"],
        # 整体状态与它的覆盖范围。`required_checks_passed` 不是整体通过：没执行的项列在 `unexecuted_checks`。
        "status": summary["status"],
        "executed_checks": summary["executed_checks"],
        "unexecuted_checks": summary["unexecuted_checks"],
        "not_applicable_checks": summary["not_applicable_checks"],
        "required_checks": list(REQUIRED_CHECKS),
        "checks": checks,
        "premise_names": names,
        # 被复核的陈述及其出处。评分入口要求隐藏记录与候选的内容与这里逐项相同，才可能晋升。
        "binding": {
            "statement_sha256": statement_sha256({
                "text_form": record["text_form"], "premises": record["premises"],
                "conclusion": record["conclusion"]["text"], "let_bindings": record["let_bindings"]}),
            "source": dict(source),
            "version": version_for(slot, record["origin"], record["version"]),
            "relation": record["relation"],
        },
        # 记录取自内核导出时，内核对照与记录同源，不构成独立核对。
        "kernel_independence": None if kernel_card is None else (
            "same_origin" if record["origin"] == "relation_evidence_export" else "independent_of_record"),
        "text_forms": forms,
        # 附加项，不计入必过：记录声称的图谱摘要与 pm-atlas 重新索引是否一致。执行了且不一致时整体为 failed。
        "atlas_entries_binding": atlas,
        "upstream_recheck_from_source": upstream,
        "digests": {"source_file_sha256": actual, "slot_file_sha256": file_sha256(Path(slot_path)),
                    "kernel_card_sha256": digest(kernel_card) if kernel_card is not None else None},
    }
    return seal(body, "receipt_sha256")


def validate_receipt(receipt: Any) -> dict[str, Any]:
    exact_keys(receipt, "source recheck receipt", {
        "schema", "record_sha256", "declaration", "slot_id", "text_form", "status", "executed_checks", "unexecuted_checks",
        "not_applicable_checks", "required_checks", "checks",
        "premise_names", "binding", "kernel_independence", "text_forms", "atlas_entries_binding",
        "upstream_recheck_from_source", "digests", "receipt_sha256",
    })
    if receipt["schema"] != RECHECK_SCHEMA or not sealed(receipt, "receipt_sha256"):
        raise ContractError("source recheck receipt: schema or self-digest mismatch")
    if receipt["status"] not in RECEIPT_STATUSES:
        raise ContractError("source recheck receipt: unknown status")
    if receipt["kernel_independence"] not in (None, "same_origin", "independent_of_record"):
        raise ContractError("source recheck receipt: unknown kernel_independence")
    if not isinstance(receipt["premise_names"], list) or not all(isinstance(n, str) and n for n in receipt["premise_names"]):
        raise ContractError("source recheck receipt: premise_names must be a list of names")
    binding = exact_keys(receipt["binding"], "source recheck receipt.binding", {"statement_sha256", "source", "version", "relation"})
    if not isinstance(binding["statement_sha256"], str) or not SHA256.fullmatch(binding["statement_sha256"]):
        raise ContractError("source recheck receipt.binding.statement_sha256 must be a lowercase SHA-256")
    if not isinstance(binding["source"], dict) or not isinstance(binding["version"], dict) or not set(TOOLCHAIN_KEYS) <= set(binding["version"]):
        raise ContractError("source recheck receipt.binding: source and version must be objects with the toolchain fields")
    digests = exact_keys(receipt["digests"], "source recheck receipt.digests",
                         {"source_file_sha256", "slot_file_sha256", "kernel_card_sha256"})
    for k, v in digests.items():
        if v is not None and (not isinstance(v, str) or not SHA256.fullmatch(v)):
            raise ContractError(f"source recheck receipt.digests.{k} must be null or a lowercase SHA-256")
    if not isinstance(receipt["checks"], list):
        raise ContractError("source recheck receipt: checks must be a list")
    for i, c in enumerate(receipt["checks"]):
        exact_keys(c, f"source recheck receipt.checks[{i}]", {"id", "status", "detail"})
        if c["status"] not in ("passed", "failed", "not_run") or not isinstance(c["id"], str):
            raise ContractError(f"source recheck receipt.checks[{i}]: unknown id or status")
        if not isinstance(c["detail"], str):
            raise ContractError(f"source recheck receipt.checks[{i}]: detail must be a string")
    atlas = exact_keys(receipt["atlas_entries_binding"], "source recheck receipt.atlas_entries_binding", {"status", "detail"})
    upstream = exact_keys(receipt["upstream_recheck_from_source"], "source recheck receipt.upstream_recheck_from_source",
                          {"status", "reason", "atlas_entries_sha256", "records_sha256"})
    for name, item, text in ((ADDITIONAL_CHECKS[0], atlas, "detail"), (ADDITIONAL_CHECKS[1], upstream, "reason")):
        if item["status"] not in _ADDITIONAL_STATUSES[name] or not isinstance(item[text], str):
            raise ContractError(f"source recheck receipt.{name}: unknown status or missing {text}")
    # 附加项的状态要与同一份回执的其余内容相符，否则“改一个附加项的状态再重推清单”就能得到一份自洽的 passed。
    expected_atlas = binding["version"].get("atlas_entries_sha256")
    if expected_atlas is not None and (not isinstance(expected_atlas, str) or not SHA256.fullmatch(expected_atlas)):
        raise ContractError("source recheck receipt.binding.version.atlas_entries_sha256 must be null or a lowercase SHA-256")
    if expected_atlas is None:
        # 没有图谱摘要的记录：不适用；或者槽位级的 failed（本次重新索引与同槽位的参照摘要不同）。别的写法都不接受。
        slot_level = _ATLAS_SLOT_LEVEL_DETAIL.fullmatch(atlas["detail"]) if atlas["status"] == "failed" else None
        if atlas["status"] != "not_applicable" and (slot_level is None or slot_level.group(1) == slot_level.group(2)):
            raise ContractError("source recheck receipt.atlas_entries_binding: a record without atlas_entries_sha256 is "
                                "not_applicable, or failed with a slot re-index that differs from the slot reference digest")
    elif atlas["status"] == "not_applicable":
        raise ContractError("source recheck receipt.atlas_entries_binding: not_applicable only if the rechecked "
                            "record carries no atlas_entries_sha256")
    elif atlas["status"] in ("passed", "failed"):
        shown = _ATLAS_EXECUTED_DETAIL.fullmatch(atlas["detail"])
        if shown is None or shown.group(2) != expected_atlas or (atlas["status"] == "passed") != (shown.group(1) == shown.group(2)):
            raise ContractError("source recheck receipt.atlas_entries_binding: an executed item must state the re-indexed digest "
                                "and the record's digest, and its status must follow from comparing them")
    if upstream["status"] != UPSTREAM_STATUS_IN_THIS_VERSION or (upstream["atlas_entries_sha256"], upstream["records_sha256"]) != (None, None):
        raise ContractError("source recheck receipt.upstream_recheck_from_source: this version cannot execute it, so the only "
                            f"status it accepts is {UPSTREAM_STATUS_IN_THIS_VERSION!r} with no digests")
    # 状态与三张清单必须能由逐项结果重新推出：只改状态字段、或把没执行的项从清单里拿掉，都会被发现。
    # 连同逐项结果一起改并重算自摘要则发现不了，回执是保管方提供的受信输入，自摘要只防无意的改动
    # （见 docs/INT1_MULTI_PREMISE_E1.md「信任边界」）。
    ids = [c["id"] for c in receipt["checks"]]
    required = receipt["required_checks"]
    if not isinstance(required, list) or tuple(required) != REQUIRED_CHECKS or ids != list(REQUIRED_CHECKS):
        raise ContractError("source recheck receipt: checks must be exactly the required checks, in order")
    derived = execution_summary(receipt["checks"], atlas, upstream)
    if derived["status"] != receipt["status"]:
        raise ContractError("source recheck receipt: status does not follow from its checks")
    for key in ("executed_checks", "unexecuted_checks", "not_applicable_checks"):
        if receipt[key] != derived[key]:
            raise ContractError(f"source recheck receipt: {key} does not follow from its checks")
    return receipt

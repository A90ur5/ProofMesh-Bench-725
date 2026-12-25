"""分阶段流程：发布 → 三组作答 → 冻结 → 评分 → 保管端复算。每个阶段只读自己这个角色该有的目录。

| 阶段 | 角色 | 读 | 写 |
| --- | --- | --- | --- |
| `publish_phase` | 保管端 | 母版、运行配置 | `custodian/`、`public/`、`arms/<组>/input/`（泄漏检查先过，才写后两处） |
| （三组作答） | 各组 | 仅 `arms/<组>/input/` | `arms/<组>/output/` |
| `freeze_phase` | 评测方 | `public/`、`arms/` | `frozen/`，并把回执交存 `custodian/freeze_receipt.json` |
| `score_phase` | 保管端 | `custodian/`、`frozen/` | `custodian/blind/`、`custodian/custodian_report.json`、`report/` |
| `verify_phase` | 保管端 | `custodian/`、`frozen/` 作输入，`report/` 作比对对象（默认另核对 `public/`、`arms/`） | 两份复算报告 |

单机上这些目录在同一棵树里，角色隔离靠“各阶段不读别人的目录”来体现；真实运行时它们在不同机器上。

冻结、评分、复算三个阶段写完自己的产物之后，各自另写一份环境记录 `environment/<阶段>.json`（`envrecord.py`）：
这一阶段用的是哪套 INT-2 结构校验。它随环境而变，不进任何摘要，也没有哪个阶段读它；上表因此没有列它。
动手写产物之前先把本阶段上一次的记录删掉，免得一份旧记录留在重写过的产物旁边（删不掉时它仍会留下，见 `envrecord.py`）。
"""

from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path
from typing import Any

from benchmarks.blind.blindlib import leakcheck
from benchmarks.blind.blindlib import seal as blind_seal
from benchmarks.blind.blindlib.verify import verify_run

from . import arm_io, envrecord, int2_binding
from .billing import arm_billing
from .common import (
    ARMS,
    TOOL_VERSION,
    BlindError,
    Int3Error,
    coded,
    digest_obj,
    digest_ok,
    dump_json,
    encodable,
    issue_code,
    json_bytes,
    read_bytes,
    read_json,
    require_iso_utc,
    tree_files,
    utc_now,
    write_bytes,
)
from .custody import (
    PUBLIC_FILES,
    demo_anon_key,
    derive_publication,
    describe_arm_pack_difference,
    new_anon_key,
    release_policy,
    seal_master,
    validate_release,
)
from .freeze import build_arm_freeze, build_arm_rejection, build_receipt, receipt_self_issues, rejected_arms
from .runconfig import run_config_digest, validate_run_config
from .scoring import blind_run_id, derive_scores


# ---------------------------------------------------------------- 发布（保管端）


@coded
def publish_phase(
    out_dir: str | Path,
    *,
    master: dict[str, Any],
    run_config: dict[str, Any],
    include_unqualified: bool,
    now: str | None = None,
    order_seed: str | None = None,
    demo: bool = False,
) -> dict[str, Any]:
    """封存 + 承诺 + 按显式发布策略发布 + 生成三份隔离输入。`demo=True` 只允许合成题集。

    泄漏检查在写出任何三组可见文件之前做：先把待发布的三个文件放进临时目录扫描，
    有发现就只留下 `custodian/leak_report.json` 并拒绝发布，`public/` 与 `arms/` 不会出现。
    """
    out = Path(out_dir)
    if out.exists() and any(out.iterdir()):
        raise Int3Error("out_dir_not_empty", "publish needs a new or empty run directory")
    split = master.get("split") if isinstance(master, dict) else None
    if split != "synthetic":
        if demo:
            raise Int3Error("demo_key_forbidden", "demo salts and the demo anon key are only allowed for split='synthetic'")
        # 非合成题集的保管端目录里有答案、盐和匿名密钥，不得落在任何 Git 工作树内。
        try:
            blind_seal.assert_not_in_git(out)
        except BlindError as exc:
            raise Int3Error("custodian_dir_in_git", str(exc)) from exc
    validate_run_config(run_config)
    if split == "synthetic" and run_config["status"] != "synthetic_offline_only":
        raise Int3Error("status_label_mismatch", "a synthetic run must be labelled synthetic_offline_only in the run config")
    if now is not None:
        require_iso_utc(now, "now")
    bundle, commitment = seal_master(master, now=now, order_seed=order_seed, deterministic_salts=demo)
    key = demo_anon_key(bundle["set_id"]) if demo else new_anon_key()
    key_kind = "demo_deterministic" if demo else "random"
    policy = release_policy(include_unqualified)
    pub = derive_publication(bundle, commitment, policy=policy, run_config=run_config, anon_key=key, key_kind=key_kind)

    custodian = out / "custodian"
    staged = staged_input_leak_report(bundle, commitment, pub, key)
    if not staged["ok"]:
        dump_json(custodian / "leak_report.json", staged)
        raise Int3Error("leak_detected", f"the release failed the leak check; nothing was published: {staged['counts_by_category']}")
    dump_json(custodian / "sealed_bundle.json", bundle)
    dump_json(custodian / "commitment.json", commitment)
    dump_json(custodian / "public_pack.json", pub["pack"])
    dump_json(
        custodian / "anon_key.json",
        {
            "schema": "pm-int3/anon-key/v1",
            "key_kind": key_kind,
            "anon_key": key,
            "note": "保管端专用。demo_deterministic 是合成样例的公开演示值；random 是真密钥，不得离开保管端。",
        },
    )
    dump_json(custodian / "anon_map.json", pub["anon_map"])
    dump_json(custodian / "release_policy.json", policy)
    dump_json(custodian / "run_config.json", run_config)
    dump_json(custodian / "custody_record.json", pub["custody_record"])
    for name, data in pub["public_bytes"].items():
        write_bytes(out / "public" / name, data)
        for arm in ARMS:
            write_bytes(out / "arms" / arm / "input" / name, data)
    for arm in ARMS:
        (out / "arms" / arm / "output").mkdir(parents=True, exist_ok=True)

    # 写出后再对三份真实的输入目录各扫一遍（与上面扫的是同样的字节，这里确认的是落盘后的目录）。
    leaks = input_leak_report(out, bundle, commitment, pub, key)
    dump_json(custodian / "leak_report.json", leaks)
    if not leaks["ok"]:  # pragma: no cover - 预检已过，落盘字节相同，正常到不了这里
        raise Int3Error("leak_detected", f"arm inputs failed the leak check: {leaks['counts_by_category']}")
    return {
        "release_sha256": pub["release"]["release_sha256"],
        "arm_input_sha256": pub["custody_record"]["arm_input_sha256"],
        "arm_pack_sha256": pub["arm_pack"]["arm_pack_sha256"],
        "run_config_sha256": pub["release"]["run_config_sha256"],
        "question_count": pub["release"]["question_count"],
        "leak_ok": leaks["ok"],
    }


def _leak_report(
    directories: dict[str, Path], scope: str, bundle: dict[str, Any], commitment: dict[str, Any], pub: dict[str, Any], anon_key: str
) -> dict[str, Any]:
    """对每个目录跑 pm-blind 的 `leak_report`，再加本层的禁止词与保管端键检查。"""
    include_unqualified = pub["release"]["release_policy"]["include_unqualified"]
    entries: dict[str, Any] = {}
    counts: dict[str, int] = {}
    for label, directory in directories.items():
        blind = leakcheck.leak_report(
            pub["pack"], bundle, commitment, directory=directory, include_unqualified=include_unqualified
        )
        extra = arm_io.adapter_findings(directory, pub["anon_map"], anon_key, side="input")
        for finding in [*blind["findings"], *extra]:
            counts[finding["category"]] = counts.get(finding["category"], 0) + 1
        entries[label] = {
            "blind_leak_report_ok": blind["ok"],
            "files_scanned": blind["files_scanned"],
            "blind_findings": blind["findings"],
            "adapter_findings": extra,
        }
    return {
        "schema": "pm-int3/leak-report/v1",
        "tool_version": TOOL_VERSION,
        "blind_tool_version": leakcheck.TOOL_VERSION,
        "scope": scope,
        "ok": not counts,
        "counts_by_category": dict(sorted(counts.items())),
        "arm_inputs": entries,
    }


def input_leak_report(
    out: Path, bundle: dict[str, Any], commitment: dict[str, Any], pub: dict[str, Any], anon_key: str
) -> dict[str, Any]:
    """三份真实输入目录 `arms/<组>/input/` 的泄漏检查。"""
    directories = {arm: out / "arms" / arm / "input" for arm in ARMS}
    return _leak_report(directories, "arm_input_directories", bundle, commitment, pub, anon_key)


def staged_input_leak_report(
    bundle: dict[str, Any], commitment: dict[str, Any], pub: dict[str, Any], anon_key: str
) -> dict[str, Any]:
    """发布内容本身的泄漏检查：把由保管端材料得到的三个可见文件放进临时目录，用同一套检查扫描。

    发布前用它把关；评分与复算时再用它确认一遍，所以结论不依赖 `public/`、`arms/` 是否还在，
    也不依赖发布当时留下的 `custodian/leak_report.json`。临时目录里只有本来就要公开的字节。
    """
    with tempfile.TemporaryDirectory(prefix="pm-int3-staged-") as tmp:
        staged = Path(tmp) / "input"
        for name, data in pub["public_bytes"].items():
            write_bytes(staged / name, data)
        return _leak_report({"staged": staged}, "release_staged_from_custody", bundle, commitment, pub, anon_key)


# ---------------------------------------------------------------- 导入三组输出


def import_outputs(out_dir: str | Path, source_dir: str | Path) -> dict[str, list[str]]:
    """把 `source_dir/<组>/` 下的文件逐字节放进 `arms/<组>/output/`（样例里这一步代替“三组各自运行”）。"""
    out, source = Path(out_dir), Path(source_dir)
    copied: dict[str, list[str]] = {}
    for arm in ARMS:
        files = tree_files(source / arm)
        for rel in files:
            write_bytes(out / "arms" / arm / "output" / rel, read_bytes(source / arm / rel))
        copied[arm] = sorted(files)
    return copied


# ---------------------------------------------------------------- 冻结（评测方）

INT2_PACK_FILE = "pack.json"


def _load_public(out: Path) -> dict[str, Any]:
    public = out / "public"
    files = tree_files(public)
    extra = sorted(set(files) - set(PUBLIC_FILES))
    missing = sorted(set(PUBLIC_FILES) - set(files))
    if extra:
        raise Int3Error("public_unexpected_file", str(extra))
    if missing:
        raise Int3Error("public_missing_file", str(missing))
    raw = {name: read_bytes(public / name) for name in PUBLIC_FILES}
    release = validate_release(read_json(public / "release.json"))
    arm_pack = read_json(public / "arm_pack.json")
    run_config = validate_run_config(read_json(public / "run_config.json"))
    if not digest_ok(release, "release_sha256"):
        raise Int3Error("release_digest_mismatch", "release.json does not match its own release_sha256")
    if not digest_ok(arm_pack, "arm_pack_sha256") or arm_pack.get("arm_pack_sha256") != release.get("arm_pack_sha256"):
        raise Int3Error("arm_pack_digest_mismatch", "arm_pack.json is not the pack named by release.json")
    if release.get("run_config_sha256") != run_config_digest(run_config):
        raise Int3Error("run_config_mismatch", "run_config.json is not the config named by release.json")
    return {"raw": raw, "release": release, "arm_pack": arm_pack, "run_config": run_config}


# 只牵涉一组（或跨组检查点名的两组）的冻结前检查会抛出的异常。带代码的是拒收；其余是读到形状不对的文档。
_ARM_CHECK_ERRORS = (Int3Error, KeyError, TypeError, AttributeError, IndexError, UnicodeError, OSError)
# 不是哪一组的问题、任何情况下都整次停下的代码。
RUN_LEVEL_CODES = frozenset({"int2_interface_drift"})


def _listing(root: Path) -> dict[str, str] | None:
    """一组输出目录的文件清单；列不出来、带符号链接或有读不了的文件时返回 `None`。"""
    try:
        return tree_files(root)
    except (Int3Error, OSError):
        return None


@coded
def freeze_phase(
    out_dir: str | Path,
    *,
    now: str | None = None,
    expected_release_sha256: str | None = None,
    record_arm_rejections: bool = False,
) -> dict[str, Any]:
    """评分前冻结。不读 `custodian/` 里的任何内容；最后把回执交存到 `custodian/freeze_receipt.json`。

    `expected_release_sha256` 是保管端在发布时另行告知的发布摘要。不给它时，评测方只能确认
    `public/` 自洽、三组输入与 `public/` 相同；连 `public/` 一起被换掉的情况要到保管端评分时才会暴露。

    一组的输出没过只看它自己的检查（输出目录、输出格式、预算上限、INT-2 快照能不能建），或者跨组检查点了它的名
    （两组同一份字节、整份重放）时：

    - 默认整次停下，什么都不冻结，三组都一样。抛出的 `Int3Error` 带 `rejectable_arms`，说明是哪一组（或哪两组）。
    - `record_arm_rejections=True`：过了检查的组照常冻结；没过的组在回执里记一条拒收（检测代码 + 它那份输出的
      文件清单），文件原样留在 `frozen/arms/<组>/` 作证据，不建 INT-2 快照。返回值的 `arm_rejections` 列出这些组。
      这样要把另两组做完，不需要动没过的那一组的输出；它被拒收这件事和原因都钉在回执里。

    `public/`、`arms/` 的布局、三组输入这几项检查，以及 INT-2 接口变了（`int2_interface_drift`），不属于哪一组的输出，
    两种做法下都整次停下。没有一组被拒收时，两种做法写出的东西逐字节相同。
    """
    out = Path(out_dir)
    int2_calls_before = int2_binding.structural_check_calls()
    if (out / "frozen").exists() and any((out / "frozen").iterdir()):
        raise Int3Error("already_frozen", "frozen/ is not empty; a run is frozen exactly once")
    pub = _load_public(out)
    release, run_config = pub["release"], pub["run_config"]
    if expected_release_sha256 is not None and release["release_sha256"] != expected_release_sha256:
        raise Int3Error("expected_release_digest_mismatch", "public/ is not the release the custodian announced")
    arm_io.check_arms_layout(out / "arms")
    arm_input_sha256 = arm_io.check_arm_inputs(out / "arms", pub["raw"])
    roots = {arm: out / "arms" / arm / "output" for arm in ARMS}
    rejected: dict[str, dict[str, str]] = {}

    def settle(arms: tuple[str, ...], exc: Exception) -> None:
        """一项点了某一组（或某两组）名的检查没过：默认照原样抛出，整次停下；要求记录时记到这几组头上。"""
        if isinstance(exc, Int3Error):
            code = exc.code
        else:
            code = "file_unreadable" if isinstance(exc, OSError) else "malformed_document"
        if code in RUN_LEVEL_CODES:
            raise exc
        if not record_arm_rejections:
            if isinstance(exc, Int3Error):
                exc.rejectable_arms = arms
            raise exc  # 不带代码的异常照原样往外抛（文档形状不对的由 @coded 转成 malformed_document），与原先相同
        detail = exc.detail if isinstance(exc, Int3Error) else exc.__class__.__name__
        for arm in arms:
            rejected.setdefault(arm, {"code": code, "detail": detail})  # 一组只记它第一个没过的检查

    # 1. 每组的输出目录：文件种类与缓存命名空间。
    manifests: dict[str, dict[str, str]] = {}
    for arm in ARMS:
        try:
            manifests[arm] = arm_io.check_arm_output_tree(roots[arm], arm, run_config)
        except _ARM_CHECK_ERRORS as exc:
            settle((arm,), exc)
    # 2. 同一份字节出现在两组的输出目录里。其中一组已经因为自己目录里的东西被点名时，这份字节算在它头上；
    #    两组各自的目录都挑不出毛病时，无从判断是谁拿了谁的，两组都记（与保管端评分时的规矩相同）。
    listed = {arm: manifests[arm] if arm in manifests else _listing(roots[arm]) for arm in ARMS}
    # 被拒收的组留作证据的文件清单：列不出来，或文件名写不进回执（编不成 UTF-8）时留不了。
    evidence = {arm: files if files is not None and encodable(files) else None for arm, files in listed.items()}
    already = set(rejected)
    for other_arm, other_rel, arm, rel in arm_io.shared_artifacts({a: f for a, f in listed.items() if f is not None}):
        if other_arm not in already and arm not in already:
            settle((other_arm, arm), Int3Error("cross_arm_shared_artifact", f"{other_arm}/{other_rel} and {arm}/{rel} are the same bytes"))
    # 3. 每组的输出文档。
    outputs: dict[str, dict[str, Any]] = {}
    for arm in ARMS:
        if arm in rejected:
            continue
        try:
            doc = read_json(roots[arm] / arm_io.OUTPUT_FILE, "arm_output_unreadable")
            outputs[arm] = arm_io.validate_arm_output(
                doc, arm, run_config=run_config, release=release, arm_pack=pub["arm_pack"], arm_input_sha256=arm_input_sha256
            )
        except _ARM_CHECK_ERRORS as exc:
            settle((arm,), exc)
    # 4. 两组的逐题内容整份相同（改个标签重放）：分不出谁抄谁，两组都记。
    #    前面已被拒收的组，只要它的输出留得成证据、文档的形状够比，也参加比较：一组的内容与被拒收那组整份相同，
    #    同样分不出谁抄谁，这一组也记（已被拒收的那组保留它先记下的代码）。留不成证据的不比：不顺着它的目录去读，
    #    保管端也没有东西可以重做这项比较。默认做法走不到这里（前面已经整次停下）。
    comparable = {arm: doc for arm, doc in outputs.items() if arm not in rejected}
    for arm in sorted(rejected):
        doc = _read_or_none(roots[arm] / arm_io.OUTPUT_FILE) if evidence[arm] is not None else None
        if doc is not None and arm_io.replay_comparable(doc):
            comparable[arm] = doc
    for a, b in arm_io.replayed_pairs(comparable):
        settle((a, b), Int3Error("cross_arm_replayed_output", f"{a} and {b} carry identical per-item content"))
    # INT-2 冻结格式要的题包视图：评测方只由 public/ 算；保管端发布时已由自己的材料另算一份并记下摘要。
    pack_view = int2_binding.build_pack_view(pub["arm_pack"], run_config, release)
    # 5. 上限校验与冻结记录。超限在这里拒收，不进入冻结。
    freezes: dict[str, dict[str, Any]] = {}
    snapshots: dict[str, dict[str, Any]] = {}
    for arm in ARMS:
        if arm in rejected:
            continue
        try:
            arm_billing(arm, outputs[arm], run_config)
            freezes[arm], snapshots[arm] = build_arm_freeze(
                outputs[arm], run_config=run_config, release=release, output_files=manifests[arm], pack_view=pack_view
            )
        except _ARM_CHECK_ERRORS as exc:
            freezes.pop(arm, None)
            settle((arm,), exc)
    for arm in rejected:
        freezes[arm] = build_arm_rejection(
            arm, rejected[arm]["code"], run_config=run_config, release=release, output_files=evidence[arm]
        )
    frozen_at = require_iso_utc(now, "now") if now is not None else utc_now()
    receipt = build_receipt(freezes, frozen_at=frozen_at, release=release)
    receipt_bytes = json_bytes(receipt)
    held_path = out / "custodian" / "freeze_receipt.json"
    if held_path.exists() and read_bytes(held_path) != receipt_bytes:
        raise Int3Error("freeze_already_deposited", "the custodian already holds a different freeze receipt for this run")
    envrecord.drop_previous(out, envrecord.STAGE_FREEZE)  # 动手写产物之前先删掉本阶段上一次的环境记录，免得它过期留着
    for arm in ARMS:
        if arm in rejected:
            # 被拒收的组：只把它当时的输出原样留作证据（留不了时目录是空的），不建快照。
            (out / "frozen" / "arms" / arm).mkdir(parents=True, exist_ok=True)
            for rel in freezes[arm]["output_files"]:
                write_bytes(out / "frozen" / "arms" / arm / rel, read_bytes(roots[arm] / rel))
            continue
        for rel in manifests[arm]:
            write_bytes(out / "frozen" / "arms" / arm / rel, read_bytes(roots[arm] / rel))
        dump_json(out / "frozen" / "int2" / f"{arm}.json", snapshots[arm])
    dump_json(out / "frozen" / "int2" / INT2_PACK_FILE, pack_view)
    write_bytes(out / "frozen" / "freeze_receipt.json", receipt_bytes)
    write_bytes(held_path, receipt_bytes)
    # 环境记录（用了哪套 INT-2 结构校验）：最后写，不进任何摘要，写不出来也不影响冻结。
    # 返回值里只有“写在哪、写成没有”，不带随环境而变的内容：同一批输入的冻结结果在任何环境下都相同。
    environment_record = envrecord.record_stage(
        out, envrecord.STAGE_FREEZE, calls_before=int2_calls_before, freeze_receipt_sha256=receipt["freeze_receipt_sha256"]
    )
    return {
        "freeze_receipt_sha256": receipt["freeze_receipt_sha256"],
        "arm_freeze_sha256": receipt["arm_freeze_sha256"],
        "frozen_at": frozen_at,
        # 三份快照的摘要就是 INT-2 绑定元组的第一项；它们也在保管端留存的回执里。被拒收的组没有快照，记 null。
        "int2_pack_sha256": digest_obj(pack_view),
        "int2_frozen_sha256": {
            arm: None if arm in rejected else receipt["arms"][arm]["int2_binding"]["frozen_sha256"] for arm in ARMS
        },
        # 冻结时被拒收的组（只有 record_arm_rejections 时才可能非空）。报错原文只在这里，不进回执。
        "arm_rejections": {
            arm: {**rejected[arm], "evidence_copied": receipt["arms"][arm]["evidence_copied"]} for arm in ARMS if arm in rejected
        },
        "environment_record": environment_record,
    }


# ---------------------------------------------------------------- 评分与复算（保管端）


def load_custody(out: Path) -> dict[str, Any]:
    """读保管端持有的材料，并由它们重建全部发布产物。"""
    custodian = out / "custodian"
    bundle = read_json(custodian / "sealed_bundle.json", "custody_file_unreadable")
    commitment = read_json(custodian / "commitment.json", "custody_file_unreadable")
    key_doc = read_json(custodian / "anon_key.json", "custody_file_unreadable")
    policy = read_json(custodian / "release_policy.json", "custody_file_unreadable")
    run_config = read_json(custodian / "run_config.json", "custody_file_unreadable")
    stored_pack = read_json(custodian / "public_pack.json", "custody_file_unreadable")
    if not isinstance(key_doc, dict) or "anon_key" not in key_doc or "key_kind" not in key_doc:
        raise Int3Error("anon_key_invalid", "custodian/anon_key.json is not a pm-int3 anon key document")
    for name, doc in (("sealed_bundle.json", bundle), ("commitment.json", commitment), ("public_pack.json", stored_pack)):
        if not isinstance(doc, dict):
            raise Int3Error("custody_file_unreadable", f"{name}: not a JSON object")
    try:
        publication = derive_publication(
            bundle, commitment, policy=policy, run_config=run_config, anon_key=key_doc["anon_key"], key_kind=key_doc["key_kind"]
        )
        staged = staged_input_leak_report(bundle, commitment, publication, key_doc["anon_key"])
    except BlindError as exc:
        raise Int3Error("sealed_bundle_mismatch", str(exc)) from exc
    return {
        "bundle": bundle,
        "commitment": commitment,
        "anon_key": key_doc["anon_key"],
        "policy": policy,
        "run_config": run_config,
        "stored_pack": stored_pack,
        "publication": publication,
        "release_leak_counts": staged["counts_by_category"],
    }


def _output_precheck(root: Path, arm: str, run_config: dict[str, Any]) -> str | None:
    """评测方冻结时对一组输出目录做的头两步（目录检查、读输出文档），用同样的检测代码在冻结副本上重做。

    只对留存回执里记着“冻结时被拒收”的组做，供保管端核对那条拒收记录（`scoring._rejection_review`）。
    """
    try:
        arm_io.check_arm_output_tree(root, arm, run_config)
        read_json(root / arm_io.OUTPUT_FILE, "arm_output_unreadable")
    except Int3Error as exc:
        return exc.code
    except OSError:
        return "file_unreadable"
    return None


def load_frozen(out: Path, custody: dict[str, Any], rejected: tuple[str, ...] = ()) -> dict[str, Any]:
    """读冻结目录里的三组输出，对每组做输出侧泄漏扫描，并重做跨组缓存隔离检查。

    读不了的组带上错误代码，由评分记为 tampered。隔离检查与评测方冻结时做的是同一套
    （`arm_io.check_arm_output_tree`、`shared_artifacts`）：保管端不假定评测方做过。
    `frozen/int2/` 下的快照与题包视图是待检文件，原样读进来（读不了记 `None`），由评分拿保管端留存的摘要去比。
    返回值除三组各一项外，另有 `layout_issues`：冻结目录里多出来的东西和被重写过字节的快照。
    `rejected` 是留存回执里记着冻结时被拒收的组：它们的目录里是留作证据的原样输出（或者是空的），没有快照；
    对它们另记 `precheck`（冻结时头两步检查在证据上重做的结果）和 `int2_snapshot_present`（不该有的快照在不在）。
    """
    frozen: dict[str, Any] = {"layout_issues": frozen_layout_issues(out / "frozen")}
    int2_pack_view = _read_or_none(out / "frozen" / "int2" / INT2_PACK_FILE)
    for arm in ARMS:
        root = out / "frozen" / "arms" / arm
        entry: dict[str, Any] = {
            "doc": None,
            "files": {},
            "load_error": None,
            "isolation_error": None,
            "leaks": [],
            "int2_snapshot": _read_or_none(out / "frozen" / "int2" / f"{arm}.json"),
            "int2_pack_view": int2_pack_view,
            "precheck": None,
            "int2_snapshot_present": None,
        }
        if arm in rejected:
            snapshot_path = out / "frozen" / "int2" / f"{arm}.json"
            entry["int2_snapshot_present"] = snapshot_path.is_symlink() or snapshot_path.exists()
            entry["precheck"] = _output_precheck(root, arm, custody["run_config"])
        try:
            entry["files"] = tree_files(root)
            entry["doc"] = read_json(root / arm_io.OUTPUT_FILE, "frozen_output_unreadable")
            entry["leaks"] = arm_io.output_leak_findings(
                root, custody["bundle"], custody["publication"]["anon_map"], custody["anon_key"]
            )
        except (Int3Error, BlindError) as exc:
            code = exc.code if isinstance(exc, Int3Error) else "frozen_output_unreadable"
            entry["load_error"] = f"{code}: {arm}: frozen output cannot be read"
        if entry["load_error"] is None:
            try:
                arm_io.check_arm_output_tree(root, arm, custody["run_config"])
            except Int3Error as exc:
                entry["isolation_error"] = f"{exc.code}: {exc.detail}"
        frozen[arm] = entry
    # 同一份字节出现在两组的冻结目录里。若其中一组已经因为自己目录里的东西（别组命名空间的缓存等）
    # 被点名，这份字节就算在它头上；两组各自的目录都挑不出毛病时，无从判断是谁拿了谁的，两组都记。
    # 冻结时已被拒收的组：这件事在冻结时就算在它头上了（回执里有记录），不再牵连和它同字节的另一组；
    # 它的证据与别组同字节这一点，由保管端核对拒收记录时重做（`scoring._rejection_review`）。
    for other_arm, other_rel, arm, rel in arm_io.shared_artifacts({arm: frozen[arm]["files"] for arm in ARMS}):
        if other_arm in rejected or arm in rejected:
            continue
        if frozen[other_arm]["isolation_error"] is None and frozen[arm]["isolation_error"] is None:
            for owner in (other_arm, arm):
                frozen[owner]["isolation_error"] = (
                    f"cross_arm_shared_artifact: {owner}: {other_arm}/{other_rel} and {arm}/{rel} are the same bytes"
                )
    return frozen


FROZEN_TOP = ("arms", "int2", "freeze_receipt.json")
INT2_FILES = tuple(f"{arm}.json" for arm in ARMS) + (INT2_PACK_FILE,)


def frozen_layout_issues(frozen_root: Path) -> list[str]:
    """冻结目录是封闭的：`frozen/` 下只有 `arms/`、`int2/`、`freeze_receipt.json`；`arms/` 下只有三个组目录；
    `int2/` 下只有三份快照和题包视图，而且字节就是本层写盘的那种排版。

    三组输出的文件另由留存回执里的 `output_files` 逐个钉住字节，回执副本与留存的那份逐字节比对；
    这里补上其余部分。多出来的快照解析不到留存的锚、不改任何计数，但它会躺在元组所指的目录里，所以要报。
    符号链接不跟进，按多出来的东西报。
    """
    issues: list[str] = []

    def extras(directory: Path, allowed: tuple[str, ...], code: str, label: str) -> None:
        if not directory.is_dir():
            return
        for entry in sorted(directory.iterdir(), key=lambda p: p.name):
            if entry.is_symlink():
                issues.append(f"{code}: {label}/{entry.name} (symlink)")
            elif entry.name not in allowed:
                issues.append(f"{code}: {label}/{entry.name}")

    extras(frozen_root, FROZEN_TOP, "frozen_unexpected_file", "frozen")
    extras(frozen_root / "arms", ARMS, "frozen_unexpected_file", "frozen/arms")
    extras(frozen_root / "int2", INT2_FILES, "int2_unexpected_file", "frozen/int2")
    for name in INT2_FILES:
        path = frozen_root / "int2" / name
        if path.is_symlink() or not path.is_file():
            continue  # 缺文件由 int2_frozen_mismatch / int2_pack_mismatch 报
        try:
            if read_bytes(path) != json_bytes(read_json(path)):
                issues.append(f"int2_file_rewritten: frozen/int2/{name}")
        except Int3Error:
            continue  # 读不了的文件同样落到摘要比对那一步
    return issues


def _read_or_none(path: Path) -> Any:
    try:
        return read_json(path)
    except Int3Error:
        return None


def _load_held(out: Path) -> dict[str, Any]:
    return read_json(out / "custodian" / "freeze_receipt.json", "held_freeze_receipt_missing")


def anchor_state(expected: str | None, actual: Any) -> dict[str, Any]:
    """一个另行留存的摘要的核对结果：`matched` / `mismatch` / `not_supplied`。没给就是没核对，不当作通过。"""
    if expected is None:
        return {"state": "not_supplied", "expected": None}
    return {"state": "matched" if expected == actual else "mismatch", "expected": expected}


@coded
def score_phase(out_dir: str | Path, *, expected_freeze_sha256: str | None = None) -> dict[str, Any]:
    """保管端评分。只读 `custodian/` 与 `frozen/`；判分全部由 pm-blind 完成。

    `expected_freeze_sha256` 是冻结时另行留存的回执摘要。给了而对不上，不评分（`expected_freeze_digest_mismatch`）。
    没给时照常评分，返回值里 `out_of_band_freeze_digest = "not_supplied"`：这份报告只绑定了目录里那份留存回执，
    要由读报告的人拿自己留存的摘要去比报告里的 `bindings.freeze_receipt_sha256`。
    """
    out = Path(out_dir)
    int2_calls_before = int2_binding.structural_check_calls()
    custody = load_custody(out)
    held = _load_held(out)
    anchor = anchor_state(expected_freeze_sha256, held.get("freeze_receipt_sha256") if isinstance(held, dict) else None)
    if anchor["state"] == "mismatch":
        raise Int3Error("expected_freeze_digest_mismatch", "custodian-held receipt differs from the digest given out of band; nothing was scored")
    derived = derive_scores(custody, held, load_frozen(out, custody, rejected_arms(held)), anchored=anchor["state"] == "matched")
    envrecord.drop_previous(out, envrecord.STAGE_SCORE)  # 先删上一次的环境记录，再重写评分产物
    for rel, doc in derived["files"].items():
        dump_json(out / rel, doc)
    report = derived["report"]
    # 环境记录在评分产物之后写；评分的任何结论都不取自它（本函数和 `derive_scores` 都不读 `environment/`）。
    environment_record = envrecord.record_stage(
        out, envrecord.STAGE_SCORE, calls_before=int2_calls_before, freeze_receipt_sha256=held["freeze_receipt_sha256"]
    )
    return {
        "integrity_ok": report["integrity_ok"],
        # 完整文本（保管端用）；脱敏报告里只有代码与组/匿名题号。
        "integrity_issues": derived["issues"],
        "report_sha256": report["report_sha256"],
        "freeze_receipt_sha256": held["freeze_receipt_sha256"],
        "out_of_band_freeze_digest": anchor["state"],
        "files_written": len(derived["files"]),
        "environment_record": environment_record,
    }


def _compare_tree(base: Path, expected: dict[str, bytes], code: str, label: str) -> list[str]:
    issues = []
    try:
        actual = tree_files(base)
    except Int3Error as exc:
        return [f"{exc.code}: {label}"]
    for rel in sorted(set(actual) - set(expected)):
        issues.append(f"{code}_unexpected_file: {label}/{rel}")
    for rel, data in sorted(expected.items()):
        if rel not in actual:
            issues.append(f"{code}_missing_file: {label}/{rel}")
        elif actual[rel] != hashlib.sha256(data).hexdigest():
            issues.append(f"{code}_mismatch: {label}/{rel}")
    return issues


# 属于“跨组缓存隔离”的检测代码：复算时单独成一项检查。
ISOLATION_CODES = frozenset(
    {"cross_arm_cache_namespace", "cross_arm_shared_artifact", "cross_arm_replayed_output", "arm_output_unexpected_file", "cache_unreadable", "symlink_rejected"}
)
# 属于“INT-2 冻结快照绑定”的检测代码：同样单独成一项（`int2_binding_ok`）。
# 复算结论。`ok = true` 而没有对着另行留存的冻结摘要核对时，结论是“目录内自洽”，不是通过。
CONCLUSION_ANCHORED = "consistent_with_supplied_freeze_digest"
CONCLUSION_NOT_ANCHORED = "internally_consistent_only_not_anchored"
CONCLUSION_FAILED = "failed"
# 工具分辨不了调用方给的摘要是不是真的另行留存过：报告只记“给了没有、对上没有”和给的值，不替调用方担保。
# 一条命令的 `run` 里，摘要是同一个进程里发布、冻结两步刚返回的值；这一点只在 `run` 的标准输出里说明
# （`verify_anchor_origin`），不进复算报告，所以分阶段跑出来的目录与一条命令跑出来的逐字节相同。
ANCHOR_ORIGIN_SAME_PROCESS = "same_process_one_command_run"
INT2_CODES = frozenset(
    {"int2_frozen_mismatch", "int2_pack_mismatch", "int2_snapshot_invalid", "int2_binding_mismatch", "int2_unexpected_file", "int2_file_rewritten"}
)


@coded
def verify_phase(
    out_dir: str | Path,
    *,
    expected_freeze_sha256: str | None = None,
    expected_release_sha256: str | None = None,
    custody_only: bool = False,
    write: bool = True,
) -> dict[str, Any]:
    """保管端独立复算：只用 `custodian/` 与 `frozen/` 重建每一个摘要和每一份评分，再与现存文件逐字节比对。

    两个 `expected_*` 是另行留存的摘要（信任锚）。不给时各项检查照做，但那只说明目录内自洽：
    连保管端留存的回执一起被重做的运行同样自洽。所以报告里单列 `anchors`、`anchored`、`conclusion` 和
    `checks_skipped`，没核对的锚写 `not_supplied`，不写成通过。`anchored` 只看冻结摘要：
    留存回执里带着 `release_sha256`，它与重建的发布不符时另有 `release_mismatch`。

    输入是 `custodian/` 与 `frozen/`；`report/deidentified_report.json` 是比对对象，必须在。
    `custody_only=True` 时不看 `public/` 与 `arms/`（它们可以已经不在了）；默认还会核对这两处与重建结果一致。
    两种范围的复算报告写在不同的文件里，窄范围的结果不会盖掉全范围的。

    返回值是写盘的那份复算报告，外加一项 `environment_record`（环境记录写在哪、写成没有）。这一项只在返回值里，
    不在写盘的报告里：环境记录随环境而变，复算报告不引用它，复算也不读它。
    """
    out = Path(out_dir)
    int2_calls_before = int2_binding.structural_check_calls()
    issues: list[str] = []
    checks: dict[str, bool] = {}
    skipped: list[dict[str, str]] = []

    def record(name: str, found: list[str]) -> None:
        checks[name] = not found
        issues.extend(found)

    def skip(name: str, reason: str) -> None:
        skipped.append({"check": name, "reason": reason})

    custody = load_custody(out)
    pub = custody["publication"]
    commitment_issues = blind_seal.check_bundle_against_commitment(custody["bundle"], custody["commitment"])
    record("sealed_bundle_ok", [f"sealed_bundle_mismatch: {i['issue']}" for i in commitment_issues])

    found = []
    custodian = out / "custodian"
    if read_json(custodian / "anon_map.json", "custody_file_unreadable") != pub["anon_map"]:
        found.append("anon_map_mismatch: custodian/anon_map.json is not what the key and the bundle give")
    if read_json(custodian / "custody_record.json", "custody_file_unreadable") != pub["custody_record"]:
        found.append("custody_record_mismatch: custodian/custody_record.json differs from the recomputed record")
    if custody["stored_pack"] != pub["pack"]:
        found.append("blind_pack_mismatch: custodian/public_pack.json is not the sealed bundle's published projection")
    record("publication_recompute_ok", found)
    anchors: dict[str, Any] = {}
    anchors["release_sha256"] = anchor_state(expected_release_sha256, pub["release"]["release_sha256"])
    if expected_release_sha256 is None:
        skip("expected_release_digest_ok", "expected_release_sha256_not_supplied")
    else:
        mismatch = anchors["release_sha256"]["state"] == "mismatch"
        record(
            "expected_release_digest_ok",
            ["expected_release_digest_mismatch: recomputed release differs from the digest given out of band"] if mismatch else [],
        )
    # 发布内容本身有没有泄漏：由保管端材料重建后重扫，不看 public/、arms/，也不信发布时留下的报告。
    record(
        "release_leak_ok",
        [f"leak_in_arm_input: release as rebuilt from custody: {c} x{n}" for c, n in sorted(custody["release_leak_counts"].items())],
    )

    if not custody_only:
        found = _compare_tree(out / "public", pub["public_bytes"], "public_release", "public")
        if any("arm_pack.json" in f for f in found):
            try:
                found.extend(describe_arm_pack_difference(pub["arm_pack"], read_json(out / "public" / "arm_pack.json")))
            except Int3Error as exc:
                found.append(str(exc))
        record("public_release_ok", found)
        found = []
        try:
            arm_io.check_arms_layout(out / "arms")
        except Int3Error as exc:
            found.append(str(exc))
        record("arms_layout_ok", found)
        found = []
        digests = {}
        for arm in ARMS:
            arm_found = _compare_tree(out / "arms" / arm / "input", pub["public_bytes"], "arm_input", arm)
            if any("arm_pack.json" in f and "_mismatch" in f for f in arm_found):
                try:
                    actual_pack = read_json(out / "arms" / arm / "input" / "arm_pack.json")
                    arm_found.extend(f"{d} ({arm})" for d in describe_arm_pack_difference(pub["arm_pack"], actual_pack))
                except Int3Error as exc:
                    arm_found.append(str(exc))
            found.extend(arm_found)
            try:
                digests[arm] = digest_obj(tree_files(out / "arms" / arm / "input"))
            except Int3Error:
                digests[arm] = None
        if len(set(digests.values())) != 1:
            found.append("arm_inputs_differ: the three arm input directories do not have the same digest")
        record("arm_inputs_identical_ok", found)
        found = []
        try:
            leaks = input_leak_report(out, custody["bundle"], custody["commitment"], pub, custody["anon_key"])
            for category, count in leaks["counts_by_category"].items():
                found.append(f"leak_in_arm_input: {category} x{count}")
        except (BlindError, Int3Error, OSError) as exc:
            found.append(f"arm_input_unscannable: {exc.__class__.__name__}")
        record("arm_input_leak_ok", found)
        found = []
        for arm in ARMS:
            try:
                if tree_files(out / "arms" / arm / "output") != tree_files(out / "frozen" / "arms" / arm):
                    found.append(f"arm_output_changed_after_freeze: {arm}")
            except Int3Error as exc:
                found.append(f"{exc.code}: {arm}")
        record("arm_outputs_match_frozen_ok", found)
    else:
        for name in ("public_release_ok", "arms_layout_ok", "arm_inputs_identical_ok", "arm_input_leak_ok", "arm_outputs_match_frozen_ok"):
            skip(name, "custody_only_scope_does_not_read_public_or_arms")

    held = _load_held(out)
    self_issues = receipt_self_issues(held)
    if self_issues:
        # 保管端自己留存的回执不自洽：没有可比对的基准，复算到此为止。
        raise Int3Error("held_freeze_receipt_invalid", "; ".join(self_issues))
    found = []
    frozen_copy = out / "frozen" / "freeze_receipt.json"
    if not frozen_copy.is_file() or read_bytes(frozen_copy) != read_bytes(custodian / "freeze_receipt.json"):
        found.append("freeze_receipt_copy_mismatch: frozen/freeze_receipt.json differs from the custodian-held receipt")
    record("freeze_receipt_ok", found)
    anchors["freeze_receipt_sha256"] = anchor_state(expected_freeze_sha256, held["freeze_receipt_sha256"])
    if expected_freeze_sha256 is None:
        skip("expected_freeze_digest_ok", "expected_freeze_sha256_not_supplied")
    else:
        mismatch = anchors["freeze_receipt_sha256"]["state"] == "mismatch"
        record(
            "expected_freeze_digest_ok",
            ["expected_freeze_digest_mismatch: custodian-held receipt differs from the digest given out of band"] if mismatch else [],
        )

    frozen = load_frozen(out, custody, rejected_arms(held))
    derived = derive_scores(custody, held, frozen, anchored=anchors["freeze_receipt_sha256"]["state"] == "matched")
    isolation = [i for i in derived["issues"] if issue_code(i) in ISOLATION_CODES]
    int2_issues = [i for i in derived["issues"] if issue_code(i) in INT2_CODES]
    record("frozen_outputs_isolated_ok", isolation)
    record("frozen_outputs_untampered_ok", [i for i in derived["issues"] if i not in isolation and i not in int2_issues])

    found = []
    for rel, doc in sorted(derived["files"].items()):
        path = out / rel
        if not path.is_file():
            found.append(f"recompute_missing: {rel}")
        elif read_bytes(path) != json_bytes(doc):
            found.append(f"recompute_mismatch: {rel}")
    blind_root = custodian / "blind"
    if blind_root.is_dir():
        for rel in tree_files(blind_root):
            if f"custodian/blind/{rel}" not in derived["files"]:
                found.append(f"recompute_unexpected_file: custodian/blind/{rel}")
    record("score_recompute_ok", found)

    # INT-2 冻结快照的绑定：`frozen/int2/` 下的快照与题包视图是待检文件，信任锚是保管端留存回执里的
    # `frozen_sha256` 和保管记录里的 `int2_pack_sha256`。比对在 `derive_scores` 里做（评分时也做），这里只归类。
    record("int2_binding_ok", int2_issues)

    # 再用 pm-blind 自带的 verify_run 核一遍“盘上现存”的逐名次文档（上面比的是重算结果，这里验的是现存文件本身）。
    found = []
    stored_report = None
    try:
        stored_report = read_json(out / "report" / "deidentified_report.json", "report_unreadable")
    except Int3Error as exc:
        found.append(str(exc))
    if isinstance(stored_report, dict) and stored_report.get("bindings", {}).get("freeze_receipt_sha256") != held["freeze_receipt_sha256"]:
        found.append("report_freeze_binding_mismatch: the report does not embed the custodian-held freeze receipt digest")
    study_id = custody["run_config"]["study_id"]
    for arm in ARMS:
        arm_root = blind_root / arm
        if not arm_root.is_dir():
            continue
        for rank_dir in sorted(p for p in arm_root.iterdir() if p.is_dir()):
            where = f"{arm}/{rank_dir.name}"
            try:
                docs = {n: read_json(rank_dir / f"{n}.json") for n in ("responses", "frozen", "score_report")}
                result = verify_run(
                    custody["bundle"], custody["commitment"], custody["stored_pack"], docs["frozen"], docs["responses"], docs["score_report"]
                )
            except (Int3Error, BlindError, KeyError, TypeError) as exc:
                found.append(f"blind_verify_failed: {where}: {exc.__class__.__name__}")
                continue
            if not result["ok"]:
                found.append(f"blind_verify_failed: {where}: {'; '.join(result['issues'][:3])}")
            rank = rank_dir.name[4:]
            if not rank.isdigit() or docs["frozen"].get("run_id") != blind_run_id(study_id, arm, int(rank), held["freeze_receipt_sha256"]):
                found.append(f"score_not_bound_to_freeze: {where}: run_id does not embed the held freeze receipt digest")
    record("stored_blind_documents_ok", found)

    issues = sorted(set(issues))
    anchored = anchors["freeze_receipt_sha256"]["state"] == "matched"
    if issues:
        conclusion = CONCLUSION_FAILED
    else:
        conclusion = CONCLUSION_ANCHORED if anchored else CONCLUSION_NOT_ANCHORED
    report = {
        "schema": "pm-int3/verify-report/v1",
        "tool_version": TOOL_VERSION,
        "scope": "custodian_and_frozen_only" if custody_only else "custodian_frozen_public_arms",
        # `ok` 只说明“做了的检查都过了”。有没有对着另行留存的摘要核对，看 `anchored` 和 `conclusion`。
        "ok": not issues,
        "anchored": anchored,
        "conclusion": conclusion,
        "anchors": anchors,
        "checks": checks,
        "checks_executed": len(checks),
        "checks_skipped": skipped,
        "issues": issues,
        "recomputed": {
            "release_sha256": pub["release"]["release_sha256"],
            "arm_input_sha256": pub["custody_record"]["arm_input_sha256"],
            "freeze_receipt_sha256": held["freeze_receipt_sha256"],
            "report_sha256": derived["report"]["report_sha256"],
            "files_recomputed": len(derived["files"]),
        },
    }
    summary = {
        "schema": "pm-int3/verify-summary/v1",
        "tool_version": TOOL_VERSION,
        "scope": report["scope"],
        "ok": report["ok"],
        "anchored": anchored,
        "conclusion": conclusion,
        "anchors": anchors,
        "checks": checks,
        "checks_executed": len(checks),
        "checks_skipped": skipped,
        # 脱敏：只留检测代码，不带可能含原题号的细节。
        "issue_codes": sorted({issue_code(i) for i in issues}),
        "recomputed": report["recomputed"],
    }
    stage = envrecord.STAGE_VERIFY_CUSTODY_ONLY if custody_only else envrecord.STAGE_VERIFY
    if write:
        suffix = "_custody_only" if custody_only else ""
        envrecord.drop_previous(out, stage)  # 先删上一次的环境记录，再重写复算报告；不写盘时两样都不动
        dump_json(out / "custodian" / f"verify_report{suffix}.json", report)
        dump_json(out / "report" / f"verify_summary{suffix}.json", summary)
    environment_record = envrecord.record_stage(
        out,
        stage,
        calls_before=int2_calls_before,
        freeze_receipt_sha256=held["freeze_receipt_sha256"],
        write_record=write,
    )
    return {**report, "environment_record": environment_record}


# ---------------------------------------------------------------- 一条命令跑完（仅合成样例）


def run_all(
    out_dir: str | Path,
    *,
    master: dict[str, Any],
    run_config: dict[str, Any],
    arm_outputs_dir: str | Path,
    include_unqualified: bool,
    now: str,
    order_seed: str,
) -> dict[str, Any]:
    """发布 → 导入冻结的模拟输出 → 冻结 → 评分 → 复算。只接受合成题集。"""
    if not isinstance(master, dict) or master.get("split") != "synthetic":
        raise Int3Error("run_requires_synthetic", "the one-command run only accepts split='synthetic' masters")
    published = publish_phase(
        out_dir, master=master, run_config=run_config, include_unqualified=include_unqualified, now=now, order_seed=order_seed, demo=True
    )
    import_outputs(out_dir, arm_outputs_dir)
    frozen = freeze_phase(out_dir, now=now, expected_release_sha256=published["release_sha256"])
    scored = score_phase(out_dir, expected_freeze_sha256=frozen["freeze_receipt_sha256"])
    # 这里传的两个摘要是本进程里发布、冻结两步刚返回的值，只说明核对这条线是通的；
    # 真正另行留存的摘要要由操作者在冻结当时记到别处，复算时再给（`verify --expected-freeze-sha256`）。
    verified = verify_phase(
        out_dir, expected_freeze_sha256=frozen["freeze_receipt_sha256"], expected_release_sha256=published["release_sha256"]
    )
    return {
        "published": published,
        "frozen": frozen,
        "scored": scored,
        # 三个阶段各自的环境记录写在哪、写成没有。记录本身不进 tree_sha256。
        "environment_records": [frozen["environment_record"], scored["environment_record"], verified["environment_record"]],
        "verify_ok": verified["ok"],
        "verify_issues": verified["issues"],
        "verify_anchored": verified["anchored"],
        "verify_conclusion": verified["conclusion"],
        "verify_anchor_origin": ANCHOR_ORIGIN_SAME_PROCESS,
    }

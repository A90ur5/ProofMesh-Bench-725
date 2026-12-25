"""环境记录：冻结、评分、复算各自跑完后，把“这一阶段是在什么环境下跑的”写到运行目录的 `environment/<阶段>.json`。

现在只记一件事：INT-2 冻结快照的结构校验这一阶段用的是哪一套（本地镜像，还是 PR #63 的
`research.ranked_replay.freeze` 加本地镜像），两套各被调用了几次。此前这一项只打印在标准输出里，
只拿到运行目录的人无从得知。

这份记录随环境而变：同一份输入，在没有 `research.ranked_replay` 的 dev 上和在它可导入的检出上，
记录不同，其余产物逐字节相同。所以它与其余产物分开对待：

- **不进任何摘要。** 发布回执、冻结回执、两份报告、两份复算报告都不引用它；样例清单的 `tree_sha256`
  按 `ENVIRONMENT_FILES` 逐个路径把它排除在外（`sample.tree_manifest`；在求摘要之前就跳过，不打开）。否则仓内样例在 #63 合入前后
  就不能逐字节复现。排除的是这几个确切的路径，不是整个目录：`environment/` 下多出来的别的文件照样进清单。
- **没有哪个阶段读它。** 本模块只写、只删（删的是本阶段自己上一次的记录），没有读取；评分和复算的任何结论
  都不取自它。`run` 汇总时算样例清单的那一步也不打开它（上一条）。把它删掉、改掉、换成别的东西，判定、报告字节和退出码都不变（有测试守着）。
- **写不出来不算失败。** 路径被换成了符号链接、目录被换成了文件、磁盘写不进：不写，也不顺着符号链接写，
  在返回值里如实记 `written = false` 和原因，阶段本身照常结束。写的时候先写同目录下的临时文件再改名到位，
  不在原文件上就地改写（目标若是别的文件的硬链接，就地写会连那个文件一起改掉）。写到一半失败时把临时文件删掉，
  不留在目录里。
- **尽量不留过期的记录，但保证不了。** 记录不带时间，也不带运行标识（带了就随运行而变，产物里也不能有
  对应的东西去对），所以一份旧记录躺在一批新产物旁边，从目录里看不出来。为此阶段在动手写自己的产物之前，
  先把本阶段上一次的记录删掉（`drop_previous`），产物写完再写新的；写新记录失败时再删一次。只删普通文件，
  不顺着符号链接删，删不掉也不报错。删不掉的情况（例如 `environment/` 不可写）旧记录就留在原处，返回值里记
  `older_record = left_in_place`；这个提示只在返回值和标准输出里，目录里没有。`verify --no-write` 什么产物
  都不写，上一次的记录也不动。
- **它是自报的，没有摘要保护。** 谁能写运行目录谁就能改它。它回答“工具当时自己说用的是哪一套”，
  不是证据；要核实，在自己的环境里重跑复算（结论不取决于这份记录）。

不记时间（`recorded_at = not_recorded`）：时间同样随运行而变，而且本层没有可信时间戳。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from . import int2_binding
from .common import TOOL_VERSION, Int3Error, json_bytes

SCHEMA = "pm-int3/environment-record/v1"
ENVIRONMENT_DIR = "environment"
STAGE_FREEZE = "freeze"
STAGE_SCORE = "score"
STAGE_VERIFY = "verify"
STAGE_VERIFY_CUSTODY_ONLY = "verify_custody_only"
STAGES = (STAGE_FREEZE, STAGE_SCORE, STAGE_VERIFY, STAGE_VERIFY_CUSTODY_ONLY)
# 运行目录里不进 `tree_sha256` 的全部路径。只有这几个；别的任何文件都进。
ENVIRONMENT_FILES = tuple(f"{ENVIRONMENT_DIR}/{stage}.json" for stage in STAGES)
EXCLUSION_REASON = "environment_dependent_record_of_which_int2_structural_validator_ran"
NOT_AVAILABLE = "not_available"
NOT_RECORDED = "not_recorded"
REASON_NO_WRITE = "no_write_requested"
REASON_DIR_NOT_PLAIN = "environment_path_is_not_a_plain_directory"
REASON_FILE_NOT_PLAIN = "record_path_is_not_a_plain_file"
TEMPORARY_LEFT_SUFFIX = "_temporary_file_left"
# 返回值里的 `older_record`：这次调用之后，本阶段更早的一份记录怎样了。
OLDER_REPLACED = "replaced_or_absent"  # 新记录写成了：原来有的话已被换掉
OLDER_NOT_TOUCHED = "not_touched"  # 没要求写，或路径不是普通目录、普通文件：原处是什么就还是什么
OLDER_REMOVED = "removed_or_absent"  # 新记录没写成：原处没有留下更早的记录
OLDER_LEFT = "left_in_place"  # 新记录没写成，更早的那份也删不掉：它还在，说的是更早的一次运行


def relative_path(stage: str) -> str:
    return f"{ENVIRONMENT_DIR}/{stage}.json"


def current_validator() -> str:
    """这一刻用的是哪套结构校验；问不出来（接口变了）时写 `not_available`，不抛错。"""
    try:
        return int2_binding.validator_label()
    except Int3Error:
        return NOT_AVAILABLE


def build(stage: str, *, calls_before: dict[str, int], freeze_receipt_sha256: str | None) -> dict[str, Any]:
    """一个阶段的环境记录。`calls_before` 是阶段开始时 `int2_binding.structural_check_calls()` 的值。

    `int2_structural_check_calls` 是这一阶段里实际发生的调用次数（不是推断）：标签说“这个环境里选哪一套”，
    次数说“这一阶段真的跑了几次”。快照文件对不上留存的锚时不会走到结构校验，次数就会比干净的运行少。
    """
    calls_now = int2_binding.structural_check_calls()
    return {
        "schema": SCHEMA,
        "tool_version": TOOL_VERSION,
        "stage": stage,
        "int2_validator": current_validator(),
        "int2_validator_choices": [int2_binding.MIRROR_LABEL, int2_binding.REAL_LABEL],
        "int2_real_package_present": int2_binding.real_package_present(),
        "int2_structural_check_calls": {name: calls_now[name] - calls_before.get(name, 0) for name in sorted(calls_now)},
        "int2_interface_pin": dict(int2_binding.INTERFACE_PIN),
        # 这一阶段处理的是哪一份冻结回执。只为对上是哪一次运行，不是绑定：这份记录不在任何摘要里。
        "about_freeze_receipt_sha256": freeze_receipt_sha256,
        "recorded_at": NOT_RECORDED,
        "in_tree_sha256": False,
        "in_any_digest": False,
        "read_by_any_stage": False,
        "authenticated": False,
        "note": "环境记录，随环境而变。不进任何摘要，没有哪个阶段读它，没有摘要保护；评分和复算的结论不取自它。",
    }


def _status(stage: str, written: bool, reason: str | None, older_record: str) -> dict[str, Any]:
    return {"path": relative_path(stage), "written": written, "reason": reason, "older_record": older_record, "in_tree_sha256": False}


def not_written(stage: str, reason: str = REASON_NO_WRITE) -> dict[str, Any]:
    return _status(stage, False, reason, OLDER_NOT_TOUCHED)


def _remove_plain_record(directory: Path, target: Path) -> bool:
    """删掉 `target` 这份更早的记录。返回“原处现在没有更早的记录了”。从不抛错。

    只删普通文件：`environment` 是符号链接或不是目录时不碰；`target` 是符号链接或目录时也不碰
    （那不是本层写的记录）。删的是目录项，`target` 若是别的文件的硬链接，那个文件不受影响。
    """
    try:
        if directory.is_symlink() or target.is_symlink():
            return False
        if not directory.exists():
            return True
        if not directory.is_dir():
            return False
        if not target.exists():
            return True
        if not target.is_file():
            return False
        target.unlink()
        return True
    except OSError:
        return False


def drop_previous(out_dir: str | Path, stage: str) -> None:
    """阶段在动手写自己的产物之前调用：把本阶段上一次的记录删掉。尽力而为，从不抛错。

    这样盘上有一份记录，就说明它是在同阶段那批产物最后一次写完之后写的；产物写到一半阶段就中断了，
    留下的是“没有记录”，不是“上一次的记录”。删不掉时（目录不可写）旧记录留在原处，随后 `write`
    若也写不成，会在返回值里记 `older_record = left_in_place`。
    """
    directory = Path(out_dir) / ENVIRONMENT_DIR
    _remove_plain_record(directory, directory / f"{stage}.json")


def write(out_dir: str | Path, stage: str, record: dict[str, Any]) -> dict[str, Any]:
    """把记录写到 `environment/<阶段>.json`，覆盖本阶段上一次的记录。返回 `{path, written, reason, older_record, in_tree_sha256}`。

    从不抛错：环境记录写不出来不能改变一个阶段的结论。不顺着符号链接写（否则把这个路径换成指向保管端文件的
    链接，就能借本层的手改掉那个文件）；`environment` 不是普通目录、目标不是普通文件时都不写。
    也不在原文件上就地改写：先独占创建一个同目录的临时文件（已存在或是链接都会失败），写完再改名到位。
    改名换掉的是目录项，目标若是别的文件的硬链接，那个文件不受影响。

    写不成时收拾两样东西，都是尽力而为：本次创建的临时文件删掉（创建之后任何一步失败都删；别人留下的同名
    文件不是本次创建的，不删）；本阶段更早的那份记录也删掉，免得一份旧记录躺在刚重写过的产物旁边。
    删不掉就如实记在返回值里：`reason` 末尾加 `_temporary_file_left`，`older_record = left_in_place`。
    """
    directory = Path(out_dir) / ENVIRONMENT_DIR
    target = directory / f"{stage}.json"
    temporary = directory / f".{stage}.json.{os.getpid()}.tmp"
    created = False
    try:
        if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
            return _status(stage, False, REASON_DIR_NOT_PLAIN, OLDER_NOT_TOUCHED)
        if target.is_symlink() or (target.exists() and not target.is_file()):
            return _status(stage, False, REASON_FILE_NOT_PLAIN, OLDER_NOT_TOUCHED)
        data = json_bytes(record)
        directory.mkdir(exist_ok=True)
        with temporary.open("xb") as handle:
            created = True
            handle.write(data)
        os.replace(temporary, target)
        created = False
    except (OSError, Int3Error) as exc:
        reason = f"write_failed_{exc.__class__.__name__}"
        if created:
            try:
                temporary.unlink()
            except OSError:
                reason += TEMPORARY_LEFT_SUFFIX
        older = OLDER_REMOVED if _remove_plain_record(directory, target) else OLDER_LEFT
        return _status(stage, False, reason, older)
    return _status(stage, True, None, OLDER_REPLACED)


def record_stage(
    out_dir: str | Path, stage: str, *, calls_before: dict[str, int], freeze_receipt_sha256: str | None, write_record: bool = True
) -> dict[str, Any]:
    """阶段函数在自己的产物写完之后调用。`write_record = False`（`verify --no-write`）时什么都不写。"""
    if not write_record:
        return not_written(stage)
    return write(out_dir, stage, build(stage, calls_before=calls_before, freeze_receipt_sha256=freeze_receipt_sha256))

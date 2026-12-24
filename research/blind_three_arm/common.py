"""公共常量、错误类型与文件读写（规范化与摘要沿用 pm-blind 的 `canonical`）。"""

from __future__ import annotations

import functools
import hashlib
import os
from collections.abc import Collection
from pathlib import Path
from typing import Any

from benchmarks.blind.blindlib.canonical import (  # noqa: F401 - 统一从这里转出，避免各模块各写一套
    BlindError,
    canonical_bytes,
    digest_obj,
    dump_json,
    load_json,
    require_iso_utc,
    sha256_hex,
    utc_now,
)

TOOL_VERSION = "pm-int3-bridge/0.1.0"
SIMULATION_STATUS = "synthetic_offline_only"
ARMS = ("A", "B", "C")
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_INTEGRITY = 3
EXIT_NOT_ANCHORED = 4
HEX64 = frozenset("0123456789abcdef")


class Int3Error(ValueError):
    """适配层的拒收错误。`code` 是稳定的检测代码，测试与复算报告都按它断言。"""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}" if detail else code)


def issue(code: str, detail: str = "") -> str:
    return f"{code}: {detail}" if detail else code


def issue_code(text: str) -> str:
    return text.split(":", 1)[0].strip()


def is_hex64(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value) <= HEX64


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def require_keys(obj: Any, required: set[str], optional: set[str], code: str, what: str) -> None:
    """等价于 `additionalProperties: false`：多一个键或少一个键都拒收。"""
    if not isinstance(obj, dict):
        raise Int3Error(code, f"{what} must be an object")
    keys = set(obj)
    missing, extra = sorted(required - keys), sorted(keys - required - optional)
    if missing or extra:
        raise Int3Error(code, f"{what}: missing={missing} extra={extra}")


def json_bytes(obj: Any) -> bytes:
    """与 `dump_json` 写盘字节完全相同（键排序、缩进 2、LF、UTF-8），用于不落盘的逐字节比对。"""
    import json

    try:
        text = json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    except (TypeError, ValueError) as exc:
        raise Int3Error("not_serializable", str(exc)) from exc
    return text.encode("utf-8")


def write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def read_bytes(path: Path, code: str = "file_unreadable") -> bytes:
    if path.is_symlink():
        raise Int3Error("symlink_rejected", path.name)
    try:
        return path.read_bytes()
    except OSError as exc:
        raise Int3Error(code, f"{path.name}: {exc.__class__.__name__}") from exc


def read_json(path: Path, code: str = "file_unreadable") -> Any:
    """严格读取（拒绝重复键、NaN、符号链接）；读不到或不是合法 JSON 时给出本层的检测代码。

    报错文本里只留文件名：pm-blind 的原始报错带完整路径，写进复算报告后既不可移植，也会带出本机目录。
    """
    try:
        return load_json(path)
    except BlindError as exc:
        reason = str(exc).replace(str(path), path.name)
        raise Int3Error(code, reason if reason.startswith(path.name) else f"{path.name}: {reason}") from exc


def coded(fn):
    """阶段函数的兜底：文档缺键、类型不对这类 `KeyError` / `TypeError` 一律转成带代码的拒收。

    各处已有具体的格式检查；这里只保证“读到一份形状不对的文档”不会以 Python 回溯结束。
    `UnicodeError` 也在内：JSON 里可以把孤立代理项写成转义（反斜杠 u 加 d800），读进来之后求摘要时编不成 UTF-8。
    """

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except UnicodeError as exc:
            # 不回显 exc 的文本：里面带着那段编不了的字符串。
            raise Int3Error("malformed_document", f"{exc.__class__.__name__}: text that cannot be encoded as UTF-8") from exc
        except (KeyError, TypeError, AttributeError, IndexError) as exc:
            raise Int3Error("malformed_document", f"{exc.__class__.__name__}: {exc}") from exc

    return wrapper


def tree_files(root: Path, *, skip: Collection[str] = ()) -> dict[str, str]:
    """目录内全部文件的 `相对 POSIX 路径 -> 原始字节 SHA-256`；符号链接一律拒收。

    `skip` 里列的相对路径整条跳过：不打开、不求摘要，也不对它套符号链接那条规矩。
    对它只看目录项本身的类型（是不是一个真目录），不顺着符号链接去查另一头：另一头在哪、查不查得到，都不影响结果。
    比的是确切的路径：`skip` 里的路径若是个目录，目录下的文件不在 `skip` 里，照样进结果；
    它的上级目录是符号链接时也照样拒收。只有样例清单用这个参数（`sample.tree_manifest`），别的调用都不跳过任何路径。

    用 `os.scandir` 自己逐层列目录，不用 `Path.rglob`：Python 3.9 的 `rglob` 会顺着每个目录项查一次类型，
    符号链接的另一头查不了时，它不报错，而是把所在目录剩下的部分悄悄丢掉，于是同一棵目录在不同版本的解释器下清单不同。
    哪一层目录列不出来，就以 `directory_unreadable` 拒收，不当作“里面没有文件”。
    """
    if not root.is_dir():
        raise Int3Error("directory_missing", root.name)
    found: list[tuple[tuple[str, ...], str, bool, bool]] = []
    pending: list[tuple[tuple[str, ...], str]] = [((), os.fspath(root))]
    while pending:
        parts, directory = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    child = (*parts, entry.name)
                    is_link = entry.is_symlink()
                    if entry.is_dir(follow_symlinks=False):
                        pending.append((child, entry.path))
                    if "/".join(child) not in skip:
                        found.append((child, entry.path, is_link, entry.is_file(follow_symlinks=False)))
        except OSError as exc:
            raise Int3Error("directory_unreadable", f"{'/'.join(parts) or root.name}: {exc.__class__.__name__}") from exc
    out: dict[str, str] = {}
    for child, path, is_link, is_file in sorted(found):
        rel = "/".join(child)
        if is_link:
            raise Int3Error("symlink_rejected", rel)
        if is_file:
            out[rel] = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    return out


def files_digest(files: dict[str, str]) -> str:
    return digest_obj(files)


def encodable(obj: Any) -> bool:
    """对象能不能写成规范 UTF-8 JSON（孤立代理项、NaN 都不能）。求摘要之前先问这一句，免得半路抛错。"""
    try:
        canonical_bytes(obj)
    except (UnicodeError, BlindError):
        return False
    return True


def with_digest(doc: dict[str, Any], field: str) -> dict[str, Any]:
    out = {k: v for k, v in doc.items() if k != field}
    out[field] = digest_obj(out)
    return out


def digest_ok(doc: dict[str, Any], field: str) -> bool:
    return isinstance(doc, dict) and doc.get(field) == digest_obj({k: v for k, v in doc.items() if k != field})

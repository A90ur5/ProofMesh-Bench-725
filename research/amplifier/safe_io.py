"""#26 M3 复审 F4：CLI 输出的安全落盘（拒绝符号链接/联接点，独占创建或原子替换）。"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


class UnsafeOutputPath(OSError):
    """输出路径是符号链接/联接点，或独占创建时目标已存在。"""


def _is_link_like(p: Path) -> bool:
    try:
        if p.is_symlink():
            return True
        isj = getattr(os.path, "isjunction", None)
        return bool(isj and isj(p))
    except OSError:
        return True


def _check_parents(path: Path) -> None:
    parent = path.parent
    if _is_link_like(parent):
        raise UnsafeOutputPath(f"refusing to write through linked directory: {parent}")


def write_new_file_exclusive(path: Path, data: bytes) -> None:
    """独占创建新文件：目标已存在（含悬空符号链接/联接点）即拒绝；POSIX 上附加 O_NOFOLLOW。"""
    path = Path(path)
    _check_parents(path)
    if os.path.lexists(path) or _is_link_like(path):
        raise UnsafeOutputPath(f"refusing to overwrite or follow existing path: {path.name}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags, 0o644)
    try:
        with os.fdopen(fd, "wb") as fh:
            fd = -1
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
    finally:
        if fd != -1:
            os.close(fd)


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """原子替换写：目标若为符号链接/联接点则拒绝（不跟随）；临时文件独占创建于同目录后 os.replace。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    _check_parents(path)
    if _is_link_like(path):
        raise UnsafeOutputPath(f"refusing to write through symlink/junction: {path.name}")
    if path.exists() and not path.is_file():
        raise UnsafeOutputPath(f"refusing to replace non-regular file: {path.name}")
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise

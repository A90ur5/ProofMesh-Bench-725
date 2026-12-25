"""共用部分：规范 JSON 与摘要、原因代码的说明文字、子进程执行、本机信息过滤。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, NamedTuple

# 规范 JSON 与摘要沿用 #49 的实现：sort_keys、无空白分隔符、不转义非 ASCII。
from research.relation_evidence.contract import canonical, digest, utf8_console  # noqa: F401  (re-exported)

PKG = Path(__file__).resolve().parent
REPO_ROOT = PKG.parents[1]
SLOT_ID = "v4.36.0_mathlib-fc4f59e5"
KIT_DIR = f"kb/entries/lean_kits.d/{SLOT_ID}"
SLOT_JSON = "research/relation_evidence/slot.json"
FROZEN_CANDIDATES = "research/relation_evidence/data/e1-candidates-be00a46.json"
BINARY_ENVS = ("PM_ATLAS_BIN", "PM_MATH_CORE_BIN", "PM_PARITY_LAB_BIN")
STATUSES = ("passed", "failed", "skipped", "not_available")
NESTED_ENV = "PM_ASSEMBLY_ACTIVE"
DEFAULT_GIT_BASE = "origin/dev"  # 验收运行只认这个基线引用；换成别的（例如 HEAD）的报告，判定时算缺项
REDACTED = "<host-specific value removed>"

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_INCOMPLETE = 0, 1, 2, 3


class AssemblyError(Exception):
    """输入或用法不符合约定（退出码 2）。"""


class Completed(NamedTuple):
    exit_code: int | None  # None：进程没能启动或超时
    stdout: str
    stderr: str
    duration_ms: int
    problem: str | None  # None | "timeout" | "launch_failed"


_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def is_sha256(value: Any) -> bool:
    """64 位小写十六进制。None、空串、别的类型都不是摘要，两个“都没有”不算相等。"""
    return isinstance(value, str) and bool(_HEX64.match(value))


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.replace("\r\n", "\n").encode("utf-8"))  # 固定 LF；不依赖 3.10 才有的 newline 参数


def write_json(path: Path, obj: Any) -> None:
    write_text(path, json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True) + "\n")


def json_from_stdout(text: str) -> Any:
    """命令把一份 JSON 打在标准输出上；前后若夹着别的行，取最外层的花括号。"""
    try:
        return json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise
        return json.loads(text[start:end + 1])


def run_process(argv: list[str], *, cwd: Path, env: dict[str, str], timeout: float) -> Completed:
    """前台执行一条命令。不经过 shell，不访问网络；输出按 UTF-8 解码。"""
    start = time.monotonic()
    try:
        done = subprocess.run(argv, cwd=str(cwd), env=env, capture_output=True, timeout=timeout)
        out, err, code, problem = done.stdout, done.stderr, done.returncode, None
    except subprocess.TimeoutExpired as exc:
        out, err, code, problem = exc.stdout or b"", exc.stderr or b"", None, "timeout"
    except OSError as exc:
        out, err, code, problem = b"", f"{type(exc).__name__}: {exc}".encode("utf-8"), None, "launch_failed"
    elapsed = int((time.monotonic() - start) * 1000)
    return Completed(code, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"), elapsed, problem)


_REASON_TEXT = {
    "not_selected": "未被 --only 选中，本次没有执行",
    "nested_assembly_run": "当前进程本身由总装工具的测试步骤启动，不再嵌套运行测试步骤",
    "lean_unavailable": "没有与槽位匹配的 Lean（需要 leanprover/lean4:v4.36.0，githash 与 slot.json 一致）",
    "symlink_not_permitted": "本机不允许创建符号链接，无法构造该负例",
    "hardlink_not_supported": "本机的文件系统不支持硬链接，无法构造该负例",
    "platform_not_supported": "这条用例在本机的操作系统上不能执行（用例自己写明的平台限制）",
    "permission_bits_not_enforced": "本机的目录权限位挡不住读写（管理员账户或 Windows），无法构造该负例",
    "git_unavailable": "不在 Git 检出目录里，或 git 命令不可用，取不到 HEAD",
    "slot_source_digest_mismatch": "槽位固定的 Lean 源文件散列与 slot.json 不符",
    "timeout": "超过单步时间上限",
    "launch_failed": "命令没能启动",
    "candidate_set_changed": "重新导出的候选集与冻结集不同；共同样本与逐项差异见 outputs",
    "unexpected_success": "这条命令本应被拒绝，却以退出码 0 结束，或写出了报告",
    "refusal_not_recognised": "命令以非 0 退出，但不是约定的拒绝方式（退出码或报错文字不符），不能当作“被拒绝”",
    "unittest_summary_inconsistent": "unittest 汇总行的跳过次数与逐行读到的跳过次数对不上（或读到的被跳过用例比运行的还多），跳过清单不可信",
    "test_failure": "测试断言失败",
    "test_error": "测试报错",
    "test_not_on_this_sha": "该测试所在的文件不在当前检出的 SHA 上",
    "test_id_not_found": "测试文件在当前 SHA 上，但里面没有这个编号的用例（改名或删除）",
    "committed_file_missing": "测试依赖的已提交文件不在当前 SHA 上",
    "pm_atlas_output_outdated": "pm-atlas 在，但它产出的图谱缺少测试需要的字段（二进制版本过旧）",
    "skip_reason_unclassified": "测试自行跳过，原因未能归类（原文见 local 段）",
    "output_unparseable": "命令的输出不是预期的格式",
    "python_too_old": "解释器低于 3.10，这一步调用的仓内命令、这条用例导入的实现或它用到的标准库接口在这个版本上跑不起来",
}
_REASON_PREFIX = {
    "binary_missing": "环境变量 {} 未设置或指向的文件不存在",
    "module_not_on_this_sha": "{} 不在当前检出的 SHA 上（对应模块尚未合入）",
    "dependency_not_passed": "前置步骤 {} 没有通过，本步没有可用的输入",
    "checkout_dirty": "{}/ 下有未提交的改动，export_candidates 要求干净检出",
    "nonzero_exit": "命令退出码为 {}",
    "expectation_mismatch": "固定值 {} 与期望不符",
    "tests_skipped": "全量测试里有 {} 次跳过（unittest 汇总行的口径：一条用例的每个子测试各算一次；涉及的用例数与执行数见 outputs）",
    "skip_reasons_differ": "这条用例跳过了不止一次，各次的原因归不到同一个代码：{}（逐条原文见 local 段）",
    "tests_not_run": "有 {} 条测试没有执行（逐条原因见 outputs.tests）",
    "tests_failed": "有 {} 条测试失败或报错",
    "gated_catalogue_incomplete": "门控测试清单不完整：静态扫描 tests/ 发现 {} 处（清单外的带门控用例、清单没有声明的二进制或符号链接、"
                                  "文件里找不到的清单编号、读不了的测试文件），逐条见 outputs.catalogue_scan",
    "output_unreadable": "读不到或解析不了输出文件 {}",
    "chain_broken": "证据链在 {} 这一跳对不上，或这一跳的摘要缺失",
    "candidate_not_in_manifest": "导出的输入清单里没有候选 {}",
    "digest_missing": "{} 不是 64 位十六进制摘要（缺失或为空），无法比较",
    "unmet_list_unreadable": "模块输出里的 {} 不是列表（缺失、为空值或改了形状），读不出它报了哪些未过项",
    "silent_gate_unmet": "用例在缺 {} 时不跳过而是改走替身分支或提前返回；本机缺它，真实分支没有执行",
    "matrix_rows_deviate": "矩阵有 {} 行与预期不符，退回对应的责任模块",
    "matrix_rows_not_available": "矩阵有 {} 行取不到实际值",
}


def reason_text(code: str | None) -> str | None:
    """原因代码对应的固定说明。说明只由代码决定，因此可以进入确定性段。"""
    if code is None:
        return None
    if code in _REASON_TEXT:
        return _REASON_TEXT[code]
    head, _, tail = code.partition(":")
    return _REASON_PREFIX[head].format(tail) if head in _REASON_PREFIX else code


def host_needles(*extra: Path | str | None) -> list[str]:
    """本机特有的绝对路径（含用户名的家目录、临时目录、检出位置等），原样与 POSIX 写法各一份。"""
    raw: set[str] = set()
    for item in (REPO_ROOT, Path.home(), Path.cwd(), tempfile.gettempdir(), *extra):
        if not item:
            continue
        for text in {str(item), Path(item).as_posix()}:
            if len(text) > 3:  # 跳过 "/"、"C:\" 这类会误伤的根路径
                raw.add(text)
    return sorted(raw, key=len, reverse=True)


def needle_pattern(needles: list[str]) -> re.Pattern[str] | None:
    """只在路径边界上匹配：前面不是路径段里的字符，后面不是字母数字。

    这样临时目录是 `/data` 的机器不会把相对路径 `research/x/data/y.json` 当成本机路径，
    确定性段也就不随 TMPDIR、HOME 的取值变化。
    """
    if not needles:
        return None
    return re.compile(r"(?<![\w.~-])(?:" + "|".join(re.escape(n) for n in needles) + r")(?!\w)")


def scrub(obj: Any, needles: list[str], path: str = "$", hits: list[str] | None = None,
          _pattern: re.Pattern[str] | None = None) -> tuple[Any, list[str]]:
    """把含本机路径的字符串整条换成占位文字，并返回被替换的位置；确定性段落盘之前必须过这一遍。"""
    hits = [] if hits is None else hits
    pattern = _pattern or needle_pattern(needles)
    if isinstance(obj, dict):
        return {k: scrub(v, needles, f"{path}.{k}", hits, pattern)[0] for k, v in obj.items()}, hits
    if isinstance(obj, list):
        return [scrub(v, needles, f"{path}[{i}]", hits, pattern)[0] for i, v in enumerate(obj)], hits
    if isinstance(obj, str) and pattern is not None and pattern.search(obj):
        hits.append(path)
        return REDACTED, hits
    return obj, hits


def environment_summary() -> dict[str, Any]:
    """只记类别与版本，不记主机名和用户名。"""
    import platform

    return {"os_family": platform.system(), "os_release": platform.release(), "machine": platform.machine(),
            "python_version": platform.python_version(), "python_implementation": platform.python_implementation(),
            "os_name": os.name}

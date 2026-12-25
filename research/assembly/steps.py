"""清单步骤的定义与执行。每一步是一条已有命令，或由前面几步的输出推出的核对。

本文件不做数学判定：它启动命令、读回各工具自己写出的字段、与清单里的固定值比较，然后记下状态。
`passed` 只表示命令执行完且固定值对上。
"""

from __future__ import annotations

import ast
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import catalog, gate_scan
from .common import (BINARY_ENVS, DEFAULT_GIT_BASE, FROZEN_CANDIDATES, KIT_DIR, NESTED_ENV, PKG, REPO_ROOT, SLOT_ID, AssemblyError,
                     Completed, digest, is_sha256, json_from_stdout, load_json, reason_text, run_process, sha256_file, write_text)

GATED_TESTS = PKG / "gated_tests.json"
_PARSE_ERRORS = (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, StopIteration)
MIN_PYTHON = (3, 10)  # relation_evidence 与 INT-2 的命令行用到 3.10 才有的写法


# ---------------------------------------------------------------- 运行上下文


def module_entry(name: str, repo_root: Path) -> Path:
    """模块的入口源文件在检出里应在的位置（`research.x` 对应 `<检出>/research/x/<入口文件>`）。"""
    return repo_root.joinpath(*name.split("."), catalog.ENTRY_FILES.get(name, "__init__.py"))


def default_module_available(name: str, repo_root: Path = REPO_ROOT) -> bool:
    """模块在不在本 SHA 上，只看检出目录：入口源文件在检出里，并且解析之后仍在检出里，才算在。

    不看 `sys.path`。`research/` 没有 `__init__.py`，是命名空间包：`PYTHONPATH` 或已安装的包里另有一份
    `research/<模块>` 时，`find_spec` 会把那一份也算进来；那一份不是本 SHA 上的内容。
    切换分支后只剩 `__pycache__` 的残留目录没有入口文件，不算在；检出里的一个符号链接指到检出之外，也不算在。
    这里不导入模块。子进程会不会从检出之外导入 `research`，由 `child_import_roots` 在所有步骤之前另行核对。
    """
    entry = module_entry(name, repo_root)
    if not entry.is_file():
        return False
    try:
        entry.resolve().relative_to(repo_root.resolve())
    except (OSError, ValueError):
        return False
    return True


ROOT_PACKAGE = "research"  # 各步命令行 `-m` 启动的仓内模块都在这个包下面
# 会改变子进程导入路径的环境变量。只记名字（写在报告的 local 段），不记取值。
IMPORT_PATH_ENVS = ("PYTHONHOME", "PYTHONPATH", "PYTHONSAFEPATH")
# 在子进程里问：`research` 这个包会从哪些目录导入。只找 spec，不导入任何模块；每个目录解析成真实路径再打印。
IMPORT_PROBE = ("import importlib.util, json, os\n"
                f"spec = importlib.util.find_spec({ROOT_PACKAGE!r})\n"
                "where = [os.path.realpath(p) for p in (spec.submodule_search_locations or [])] if spec else []\n"
                f"print(json.dumps({{{ROOT_PACKAGE!r}: where}}))\n")


def _same_directory(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def child_import_roots(ctx: Context) -> list[str]:
    """核对子进程只会从本检出导入 `research`，返回它读到的目录（去重、排序）。不是这样就不执行任何步骤。

    用和各步完全相同的方式（`ctx.run`：同一个解释器、同一份环境变量、工作目录是检出根目录）启动一个子进程去问。
    `research` 是命名空间包，导入路径上每一处 `research/` 目录都会并进来：`PYTHONPATH` 指着另一份检出、
    装过一份同名的包、`.pth` 文件，都会让检出里没有的模块从别处导入并被执行，而报告记的是本检出的 HEAD。
    所以只要读到检出之外的目录，或者一个目录都读不到（子进程导入不到本检出，例如设置了 `PYTHONSAFEPATH`），
    或者问不出结果，就抛 `AssemblyError`（`run` 退出码 2），不出报告：这种环境下得不到一份可信的报告。
    """
    proc = ctx.run([sys.executable, "-c", IMPORT_PROBE])
    try:
        if proc.problem or proc.exit_code != 0:
            raise ValueError(proc.problem or f"exit code {proc.exit_code}")
        found = json_from_stdout(proc.stdout)[ROOT_PACKAGE]
        if not isinstance(found, list) or not all(isinstance(p, str) for p in found):
            raise TypeError("not a list of paths")
    except _PARSE_ERRORS as exc:
        raise AssemblyError(f"cannot tell where child processes would import `{ROOT_PACKAGE}` from "
                            f"({type(exc).__name__}: {exc}); nothing was run and no report was written") from exc
    own = ctx.repo_root / ROOT_PACKAGE
    locations = sorted(set(found))
    outside = [p for p in locations if not _same_directory(Path(p), own)]
    if outside:
        raise AssemblyError(f"child processes would import `{ROOT_PACKAGE}` from outside this checkout: {outside}. "
                            "Code from there is not on this SHA. Remove it from the import path "
                            "(PYTHONPATH, an installed copy, a .pth file) and run again; nothing was run and no report was written")
    if not locations:
        raise AssemblyError(f"child processes cannot import `{ROOT_PACKAGE}` from this checkout "
                            "(is PYTHONSAFEPATH set?); nothing was run and no report was written")
    return locations


def default_symlink_probe(directory: Path) -> bool:
    """本机能否创建符号链接（Windows 未开开发者模式时不能）。只在输出目录里试一次，试完删除。"""
    link = directory / ".symlink-probe"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        os.symlink(directory / ".symlink-probe-target", link)
    except (OSError, NotImplementedError, AttributeError):
        return False
    try:
        link.unlink()
    except OSError:
        pass
    return True


def default_lean_probe() -> tuple[bool, str]:
    """沿用 #49 的查找方式：PM_LEAN_BIN，否则 elan 里已装的槽位工具链；版本或 githash 不符即不可用。"""
    from research.relation_evidence.contract import load_slot
    from research.relation_evidence.lean_slot import DEFAULT_SLOT, LeanUnavailable, lean_command

    try:
        lean_command(load_slot(DEFAULT_SLOT))
    except LeanUnavailable as exc:
        return False, str(exc)
    return True, ""


class Context:
    def __init__(self, *, repo_root: Path, out_dir: Path, env: dict[str, str] | None = None, git_base: str = DEFAULT_GIT_BASE,
                 timeout: int = 1800, only: list[str] | None = None,
                 runner: Callable[..., Completed] = run_process,
                 module_available: Callable[[str], bool] | None = None,
                 lean_probe: Callable[[], tuple[bool, str]] = default_lean_probe,
                 symlink_probe: Callable[[Path], bool] = default_symlink_probe,
                 python_version: tuple[int, int] | None = None, tests_dir: Path | None = None) -> None:
        self.repo_root, self.out_dir = repo_root, out_dir
        # 门控清单完整性扫描读的测试目录：就是检出里的 tests/（第 4、11、25 步跑的也是它）。参数只供测试换成合成的目录。
        self.tests_dir = repo_root / "tests" if tests_dir is None else tests_dir
        self.env = dict(os.environ if env is None else env)
        self.timeout, self.only = timeout, only
        self.runner, self.lean_probe = runner, lean_probe
        self.module_available = module_available or (lambda name: default_module_available(name, repo_root))
        self.symlink_probe = symlink_probe
        self.python_version = tuple(sys.version_info[:2]) if python_version is None else python_version
        self.vars: dict[str, str] = {"git_base": git_base}
        self.done: dict[str, dict[str, Any]] = {}
        self.local: dict[str, dict[str, Any]] = {}
        self.environment: dict[str, Any] = {}  # 由 report.capture_environment 在所有步骤之前填入
        self.nested = bool(self.env.get(NESTED_ENV))

    def binary(self, name: str) -> Path | None:
        value = self.env.get(name)
        return Path(value) if value and Path(value).is_file() else None

    def out(self, rel: str) -> Path:
        return self.out_dir.joinpath(*rel.split("/"))

    def _vars(self, token: str) -> str:
        return re.sub(r"\{var:([\w.]+)\}", lambda m: self.vars.get(m.group(1), m.group(0)), token).replace("{slot}", SLOT_ID)

    def recorded(self, argv: tuple[str, ...]) -> list[str]:
        """写进报告的命令行：解释器、输出目录、二进制保持占位符，其余是实际取值。"""
        return [self._vars(t) for t in argv]

    def real(self, argv: tuple[str, ...]) -> list[str]:
        out = []
        for token in self.recorded(argv):
            if token == "{python}":
                token = sys.executable
            elif token.startswith("{out}"):
                rest = token[5:].lstrip("/")
                token = str(self.out(rest)) if rest else str(self.out_dir)
            elif token[1:-1] in BINARY_ENVS and token.startswith("{"):
                token = self.env.get(token[1:-1], token)
            out.append(token)
        return out

    def run(self, argv: list[str]) -> Completed:
        child = dict(self.env)
        child.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", NESTED_ENV: "1"})
        return self.runner(argv, cwd=self.repo_root, env=child, timeout=self.timeout)

    def passed(self, step: str) -> bool:
        return self.done.get(step, {}).get("status") == "passed"

    def outputs(self, step: str) -> dict[str, Any]:
        return self.done.get(step, {}).get("outputs", {})


def outcome(status: str, code: str | None = None, outputs: dict[str, Any] | None = None,
            expectations: list[dict[str, Any]] | None = None, local: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"status": status, "reason_code": code, "outputs": outputs or {}, "expectations": expectations or [], "local": local or {}}


def expect(field: str, expected: Any, actual: Any) -> dict[str, Any]:
    return {"field": field, "expected": expected, "actual": actual, "ok": expected == actual}


def expect_digest(field: str, expected: Any, actual: Any) -> dict[str, Any]:
    """两边都是 64 位十六进制摘要且相等才算对上；两个 None 或两个空串不算。"""
    return {"field": field, "expected": expected, "actual": actual,
            "ok": is_sha256(expected) and is_sha256(actual) and expected == actual}


def expect_same_text(field: str, expected: Any, actual: Any) -> dict[str, Any]:
    """两边都是非空字符串且相等才算对上；两个 None 不算（模块把这一项整个拿掉，不等于两处说法一致）。"""
    return {"field": field, "expected": expected, "actual": actual,
            "ok": isinstance(expected, str) and bool(expected) and isinstance(actual, str) and expected == actual}


def expect_one_of(field: str, allowed: tuple[str, ...], actual: Any) -> dict[str, Any]:
    """实际值必须是给定的几个词之一；缺失、不是字符串或别的词都不算。"""
    return {"field": field, "expected": {"one_of": list(allowed)}, "actual": actual, "ok": isinstance(actual, str) and actual in allowed}


def unreadable_lists(doc: dict[str, Any], fields: tuple[str, ...]) -> list[str]:
    """模块用来报未过项的字段必须在、并且是列表。缺失、`null` 或别的形状都读不出“报了几条”，不能当成“没有”。"""
    return [k for k in fields if not isinstance(doc.get(k), list)]


def broken(proc: Completed) -> dict[str, Any] | None:
    """进程没启动、超时或退出码非 0：直接给出失败结论。"""
    if proc.problem:
        return outcome("failed", proc.problem)
    if proc.exit_code != 0:
        return outcome("failed", f"nonzero_exit:{proc.exit_code}")
    return None


def settle(outputs: dict[str, Any], expectations: list[dict[str, Any]], local: dict[str, Any] | None = None) -> dict[str, Any]:
    bad = [e["field"] for e in expectations if not e["ok"]]
    return outcome("failed" if bad else "passed", f"expectation_mismatch:{bad[0]}" if bad else None, outputs, expectations, local)


# ---------------------------------------------------------------- 可单独测试的纯函数

_HEADER = re.compile(r"^(\w+) \(([\w.]+)\)")
_SUBTEST = re.compile(r"^  (\w+) \(([\w.]+)\) [\[(]")  # 3.11 起：子测试的结果各占一行，缩进两格，后面跟 `[消息]` 或 `(参数)`
# 3.10 及以前：有子测试失败或报错的用例什么结论都不打，下一条用例的开头行直接接在同一行的 ` ... ` 后面
_INLINE_HEADER = re.compile(r"(?<= \.\.\. )(\w+) \(([\w.]+)\)(?= \.\.\. |$)")
_SKIP = re.compile(r" \.\.\. skipped (.*)$")
_BARE_SKIP = re.compile(r"^skipped (.+)$")  # 3.10 及以前：同一条用例的第二次及以后的跳过，只有这半句，另起一行
_RAN = re.compile(r"^Ran (\d+) tests? in ", re.M)
_VERDICT = re.compile(r"^(OK|FAILED)(?: \((.*)\))?\s*$", re.M)
_BAD = re.compile(r"^(ERROR|FAIL): (\w+) \(([\w.]+)\)", re.M)
_FIXTURE_NAMES = ("setUpClass", "setUpModule", "tearDownClass", "tearDownModule")  # 类级、模块级夹具：不是用例，不在 `Ran N` 里


def _test_id(name: str, where: str) -> str:
    return where if where.endswith("." + name) else f"{where}.{name}"  # 3.11 起括号里是完整编号，之前只到类


def _skip_reason(raw: str) -> str:
    try:
        return str(ast.literal_eval(raw))
    except (ValueError, SyntaxError):
        return raw


def unittest_skip_events(listing: str) -> list[tuple[str, str, bool, bool]]:
    """从 `-v` 的逐条输出里读出每一次跳过：（编号，原文，是不是类级或模块级夹具，是不是读自光秃秃的一行），按出现的先后。

    unittest 的跳过是按次数报的，汇总行的 `skipped=N` 数的也是次数：一个测试方法里每个 `subTest` 各跳过一次，
    之后还可以整条再跳过一次。两种输出各认各的写法：

    - 3.11 及以后：`方法 (模块.类.方法) ... ` 一行开头，子测试各占一行 `  方法 (模块.类.方法) (参数) ... skipped '原因'`；
      子测试之后整条再跳过时，开头那一行重新打一遍，后面接 `skipped '原因'`。
    - 3.10 及以前：`方法 (模块.类) ... skipped '原因'`，同一条用例其余的跳过各是紧接着的一行 `skipped '原因'`。
      有子测试失败或报错的用例什么结论都不打，也不换行：下一条用例的开头行接在同一行的 ` ... ` 后面。
    - 两种写法里，用例有文档字符串时，开头行（和 3.11 起的子测试行）到括号为止就换行，下一行是文档字符串的第一行，
      ` ... ` 和结论接在文档后面。

    认一行跳过要有来由，一个来由只认一次：用例的开头行（含重打的那一行）、编号与当前用例相同的子测试行，
    各认它后面第一行以 ` ... skipped <原文>` 结尾的；旧写法的光秃秃的一行 `skipped '原因'` 只在紧跟着同一条用例的
    上一行跳过时才认，并且后半句必须是一个字符串字面量。`0.11.0` 之前是一个开头行只认一次、认完就不再认这条用例的；
    子测试行重新给一次来由、续行接着认，都是 `0.11.0` 加的。

    认开头行同样要有来由（`0.12.0` 起）：

    - 文档那一行不当开头行读，也不当子测试行读。它的位置是定的：括号后面什么都没有的开头行的下一行，
      以及带文档的用例的子测试行的下一行。文档第一行写成 `词 (带点的名字)` 的样子，不会再被认成另一条用例。
    - 旧写法里接在同一行的开头行只在这三条都成立时才认：当前用例是旧写法的；它的来由还没用掉（它还没有打过结论）；
      那段字紧跟在 ` ... ` 后面，后面是 ` ... ` 或行尾。认了只换“当前是哪条用例”，不多给来由，所以读到的次数不因此变化。

    分不清的情形（次数上的都靠调用方拿读到的次数与汇总行核对来兜底，一多一少正好抵消时核对也看不出；
    归属上的核对兜不住）：

    - 用例自己往标准错误上打的一行，若正好以 ` ... skipped <字>` 结尾并且排在它的结果之前，会被认成它的跳过（一直如此）；
      文档字符串的第一行里有这样的字，也一样。
    - 用例自己打的、照 unittest 的格式带自己编号的子测试行，会重新给一次来由（`0.11.0` 起；之前认过一次跳过就不再认）。
      多认出来的次数比汇总行多，调用方按对不上处理。
    - 用例自己另起一行打的 `词 (带点的名字)`，会被认成另一条用例的开头行，它之后的跳过记在那个不存在的编号名下（一直如此）。
    - 旧写法里，紧跟在一条用例的跳过行后面的 `skipped '原因'`，也可能是下一个类的 `setUpClass` 或下一个模块的 `setUpModule` 里的跳过：
      旧写法不给这种跳过打开头行，两者一字不差。这里记在前一条用例名下，次数对，归属可能不对；所以读自这种行的跳过另外标出来。
      这种跳过若排在一条没有跳过的用例后面，就认不出来，读到的次数比汇总行少，调用方按对不上处理。
    - 用例先往标准错误上打了换行、之后才跳过时，两种写法都只剩一行 `skipped '原因'`，认不出来，同样按对不上处理（一直如此）。
    - 一条用例只跳过了一部分子测试，和它的子测试全部跳过，输出是一样的：通过的子测试什么都不打。
    - 旧写法里，有子测试失败的用例若还往标准错误上打了不带换行的字，下一条用例的开头行就不紧跟在 ` ... ` 后面，认不出来：
      下一条用例的跳过记在失败的那条名下，次数对，归属不对。这时这一步因为有失败本来就是 `failed`。
    """
    events: list[tuple[str, str, bool, bool]] = []
    current: str | None = None
    full_id = fixture = armed = chained = has_doc = doc_follows = False
    for line in listing.splitlines():
        is_doc, doc_follows = doc_follows, False  # 这一行是不是文档字符串那一行：是的话不在行首找开头行、子测试行
        header = None if is_doc else _HEADER.match(line)
        if header:
            name, where = header.groups()
            current, full_id = _test_id(name, where), where.endswith("." + name)
            fixture, armed = (name in _FIXTURE_NAMES and not full_id), True
            has_doc = doc_follows = header.end() == len(line)
        elif current and full_id and not is_doc:
            sub = _SUBTEST.match(line)
            if sub and _test_id(*sub.groups()) == current:
                armed, doc_follows = True, has_doc
        skip = _SKIP.search(line)
        if current and armed and not full_id:
            for later in _INLINE_HEADER.finditer(line):
                name, where = later.groups()
                if where.endswith("." + name) or later.end() > (skip.start() if skip else len(line)):
                    break
                current, fixture = _test_id(name, where), name in _FIXTURE_NAMES
                has_doc = doc_follows = later.end() == len(line)
        if skip and current and armed:
            events.append((current, _skip_reason(skip.group(1)), fixture, False))
            armed, chained = False, True
            continue
        bare = _BARE_SKIP.match(line) if chained and current and not full_id and not fixture else None
        reason = None
        if bare:
            try:
                reason = ast.literal_eval(bare.group(1))
            except (ValueError, SyntaxError):
                reason = None
        if isinstance(reason, str):
            events.append((current, reason, fixture, True))
            continue
        chained = False
    return events


def parse_unittest_verbose(text: str) -> dict[str, Any]:
    """读 `python -m unittest -v` 写在标准错误上的输出。

    以最后一行 `Ran N tests` 和紧随其后的结论行为准：用例自己打印的 `OK`、嵌套运行留下的汇总都不会被当成结论。

    跳过的**次数**与被跳过的**用例数**分开报，两个数可以不同（见 `unittest_skip_events`）：

    - `skipped`：跳过次数，与汇总行 `skipped=N` 同一个口径；取汇总行与逐行读到的两者中较大的一个。
    - `skip_events_listed`：逐行读到的跳过次数。
    - `skipped_methods`：至少跳过过一次的测试方法数；编号在 `skipped_tests`。跳过不止一次的另列在 `tests_with_several_skips`（编号 → 次数）。
    - `skipped_fixtures`：在 `setUpClass` / `setUpModule` 里跳过的类或模块（3.11 及以后才读得出），它们管的用例没有运行，也不在 `Ran N` 里。
    - `executed`：`Ran N` 减去 `skipped_methods`，即**一次跳过都没有的测试方法数**。只跳过了一部分子测试的方法不算在内：
      输出里看不出它其余的子测试跑了几个。清单不可信时不给这个数（`None`），不拿一个算不准的数充数；它不会是负数。
    - `skip_list_complete`：逐行读到的次数等于汇总行的次数，并且读到的被跳过的方法不比运行的多。为假时调用方不得把这一步记为通过。
    - `skip_messages`：编号 → 这条用例每一次跳过的原文（列表，按出现的先后），一条不丢。
    - `skips_on_bare_lines`：编号 → 其中有几次读自旧写法的光秃秃的一行；这几次的归属可能不对（见 `unittest_skip_events`）。
      它随解释器的输出写法变化，和 `skip_messages` 一样只进报告的本机段。
    """
    runs = list(_RAN.finditer(text))
    verdict_match = _VERDICT.search(text, runs[-1].end()) if runs else None
    if not runs or not verdict_match:
        raise ValueError("no unittest summary found")
    ran, verdict, detail = int(runs[-1].group(1)), verdict_match.group(1), verdict_match.group(2) or ""
    counts = {k.strip().replace(" ", "_"): int(v) for k, v in (part.split("=") for part in detail.split(",") if "=" in part)}
    events = unittest_skip_events(text[:runs[-1].start()])
    messages: dict[str, list[str]] = {}
    bare: dict[str, int] = {}
    for ident, reason, _, on_bare_line in events:
        messages.setdefault(ident, []).append(reason)
        if on_bare_line:
            bare[ident] = bare.get(ident, 0) + 1
    fixtures = sorted({ident for ident, _, is_fixture, _ in events if is_fixture})
    methods = sorted(set(messages) - set(fixtures))
    summary_skipped = counts.get("skipped", 0)
    complete = len(events) == summary_skipped and len(methods) <= ran
    return {
        "result": verdict, "ran": ran, "skipped": max(summary_skipped, len(events)),
        "skip_events_listed": len(events), "skipped_methods": len(methods),
        "failures": counts.get("failures", 0), "errors": counts.get("errors", 0),
        "expected_failures": counts.get("expected_failures", 0), "unexpected_successes": counts.get("unexpected_successes", 0),
        "executed": ran - len(methods) if complete else None,
        "skipped_tests": methods, "skipped_fixtures": fixtures,
        "tests_with_several_skips": {ident: len(found) for ident, found in sorted(messages.items()) if len(found) > 1},
        "skip_list_complete": complete,
        "failed_tests": sorted({_test_id(n, w) for _, n, w in _BAD.findall(text)}),
        "skip_messages": messages, "skips_on_bare_lines": bare,
    }


def _strip_commit(doc: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in doc.items() if k not in ("amplifier_commit", "candidates_sha256")}


def _duplicates(values: list[Any]) -> list[Any]:
    seen: set[Any] = set()
    return sorted({v for v in values if v in seen or seen.add(v)})


def compare_candidate_sets(frozen: dict[str, Any], fresh: dict[str, Any]) -> dict[str, Any]:
    """冻结候选集与当前 SHA 重新导出的候选集逐条比较，给出共同样本和每一类差异。提交号不参与比较。

    候选在各例里的先后就是名次，所以顺序变了的例不进共同样本；例号重复或含有重复候选号的例也不进。
    重复的例号、候选号和有差异的顶层字段各自单列。
    """
    def index(doc: dict[str, Any]) -> tuple[dict[int, tuple[Any, ...]], dict[str, dict[str, Any]], dict[str, int], dict[int, list[str]]]:
        heads = {c["case_index"]: (c["case_index"], c["hidden"], c["goal"]) for c in doc["cases"]}
        cands = {x["candidate_id"]: x for c in doc["cases"] for x in c["candidates"]}
        owner = {x["candidate_id"]: c["case_index"] for c in doc["cases"] for x in c["candidates"]}
        order = {c["case_index"]: [x["candidate_id"] for x in c["candidates"]] for c in doc["cases"]}
        return heads, cands, owner, order

    def duplicates(doc: dict[str, Any]) -> dict[str, list[Any]]:
        return {"case_indexes": _duplicates([c["case_index"] for c in doc["cases"]]),
                "candidate_ids": _duplicates([x["candidate_id"] for c in doc["cases"] for x in c["candidates"]])}

    f_heads, f_cands, f_owner, f_order = index(frozen)
    n_heads, n_cands, n_owner, n_order = index(fresh)
    f_dup, n_dup = duplicates(frozen), duplicates(fresh)
    repeated_cands = set(f_dup["candidate_ids"]) | set(n_dup["candidate_ids"])
    repeated_cases = set(f_dup["case_indexes"]) | set(n_dup["case_indexes"]) | {
        c["case_index"] for doc in (frozen, fresh) for c in doc["cases"] if any(x["candidate_id"] in repeated_cands for x in c["candidates"])}
    same_head = {i for i in f_heads if n_heads.get(i) == f_heads[i]}
    reordered = sorted(i for i in same_head if f_order[i] != n_order[i] and sorted(f_order[i]) == sorted(n_order[i]))
    usable = same_head - set(reordered) - repeated_cases
    common = sorted(c for c in f_cands if c in n_cands and f_cands[c] == n_cands[c] and c not in repeated_cands
                    and f_owner[c] == n_owner[c] and f_owner[c] in usable)
    f_by_case = {c["case_index"]: c for c in frozen["cases"]}
    n_by_case = {c["case_index"]: c for c in fresh["cases"]}
    common_cases = sorted(i for i in usable if f_by_case[i] == n_by_case[i])
    f_rest, n_rest = _strip_commit(frozen), _strip_commit(fresh)
    other = sorted(k for k in set(f_rest) | set(n_rest) if k != "cases" and f_rest.get(k) != n_rest.get(k))
    return {
        "identical_to_frozen": f_rest == n_rest,
        "frozen": {"totals": frozen["totals"], "candidates_sha256": frozen["candidates_sha256"],
                   "amplifier_commit": frozen["amplifier_commit"], "content_sha256": digest(f_rest)},
        "regenerated": {"totals": fresh["totals"], "content_sha256": digest(n_rest),
                        "graph_sha256": fresh["graph_sha256"], "atlas_entries_sha256": fresh["atlas_entries_sha256"],
                        "parameters": fresh["parameters"]},
        "common_sample": {"cases": len(common_cases), "candidates": len(common), "case_indexes": common_cases,
                          "candidates_sha256": digest([f_cands[c] for c in common])},
        "only_in_frozen": sorted(set(f_cands) - set(n_cands)),
        "only_in_regenerated": sorted(set(n_cands) - set(f_cands)),
        "changed_candidates": sorted(c for c in f_cands if c in n_cands and (f_cands[c] != n_cands[c] or f_owner[c] != n_owner[c])),
        "changed_case_headers": sorted(set(f_heads) ^ set(n_heads) | {i for i in f_heads if i in n_heads and i not in same_head}),
        "reordered_cases": reordered,
        "duplicate_case_indexes": {"frozen": f_dup["case_indexes"], "regenerated": n_dup["case_indexes"]},
        "duplicate_candidate_ids": {"frozen": f_dup["candidate_ids"], "regenerated": n_dup["candidate_ids"]},
        "other_field_differences": other,
    }


_EXPLICIT = re.compile(r"^(binary_missing:\w+|lean_unavailable|module_not_on_this_sha:[\w.]+|symlink_not_permitted|checkout_dirty:\w+|python_too_old)")
# 顺序即优先级。硬链接那条排在最前：它的原文后面跟着操作系统的报错，里面有临时目录的路径，路径里碰巧有“Lean”“pm-atlas”
# 这类字样时不能被后面的关键词认走。接下来两条排在二进制之前：INT-1 那条跳过原因里也有“pm-atlas”字样，但它说的是平台，不是缺二进制。
# INT-3 的“不能创建符号链接或硬链接”仍按符号链接记（原文同时说了两种）；只说“不能创建硬链接”的那一条按硬链接记。
_KEYWORDS = (("lacks hard links", "hardlink_not_supported"), ("不能创建硬链接", "hardlink_not_supported"),
             ("不含 referenced_decls", "pm_atlas_output_outdated"),
             ("Windows 上不能直接执行", "platform_not_supported"),
             ("目录权限位挡不住", "permission_bits_not_enforced"),
             ("PM_ATLAS_BIN", "binary_missing:PM_ATLAS_BIN"), ("pm-atlas", "binary_missing:PM_ATLAS_BIN"),
             ("PM_MATH_CORE_BIN", "binary_missing:PM_MATH_CORE_BIN"), ("pm-math-core", "binary_missing:PM_MATH_CORE_BIN"),
             ("PM_PARITY_LAB_BIN", "binary_missing:PM_PARITY_LAB_BIN"), ("pm-parity-lab", "binary_missing:PM_PARITY_LAB_BIN"),
             ("符号链接", "symlink_not_permitted"), ("symlink", "symlink_not_permitted"),
             ("repro receipt not yet generated", "committed_file_missing"), ("report.json not present", "committed_file_missing"),
             ("Lean", "lean_unavailable"))
# `Path.hardlink_to` 是 3.10 才有的标准库接口。低于 3.10 的解释器上调用它的用例报这一句 AttributeError：
# 是解释器的原因，说明不了被测代码的对错。只认这一句原文、只认 `catalog.PY310_STDLIB_API_TESTS` 点名的用例，
# 不按测试文件整个放过，也不按这句话放过别的用例（被测代码里调用它而报错，是那段代码在旧解释器上跑不了）。
_PY310_ONLY_API = re.compile(r"^AttributeError: '\w*Path' object has no attribute 'hardlink_to'$")
# 探针在测试文件导入不了 INT-2 时写下的那一句（unittest_probe.run_ids：`ModuleNotFoundError: <缺的模块>`）。
_INT2_IMPORT_ERROR = f"ModuleNotFoundError: {catalog.INT2}"


def classify_skip_message(message: str) -> str:
    """一条跳过原文的原因代码：以代码开头的直接取，否则按关键词，都对不上是 `skip_reason_unclassified`。"""
    explicit = _EXPLICIT.match(message)
    if explicit:
        return explicit.group(1)
    return next((code for word, code in _KEYWORDS if word in message), "skip_reason_unclassified")


def classify_test(result: dict[str, Any], binaries_present: dict[str, bool],
                  python_version: tuple[int, int] | None = None,
                  modules_present: dict[str, bool] | None = None) -> tuple[str, str | None]:
    """把 unittest 自己的结论归成四种状态之一，并给出原因代码。这里不改判任何用例。"""
    kind, message = result["outcome"], result.get("message", "")
    if kind == "ok":
        return "passed", None
    if kind == "not_found":  # 测试文件不在本 SHA 上
        return "not_available", "test_not_on_this_sha"
    if kind == "id_not_found":  # 文件在，用例不在：多半是改了名，清单需要跟着改，不能当作“模块未合入”
        return "failed", "test_id_not_found"
    if kind == "skipped":
        # 一条用例可以跳过不止一次（各个子测试、之后整条），原因不必相同。每一条原文各归一次类：
        # 归到同一个代码就用它；归到不同的代码时不挑其中一个，全部写进 `skip_reasons_differ:<代码>+<代码>`。
        codes = sorted({classify_skip_message(text) for text in (result.get("skip_messages") or [message])})
        return "skipped", codes[0] if len(codes) == 1 else "skip_reasons_differ:" + "+".join(codes)
    if kind == "error" and "pm-atlas binary not found" in message and not binaries_present.get("PM_ATLAS_BIN"):
        return "not_available", "binary_missing:PM_ATLAS_BIN"  # 这两条用例找不到二进制时报错而不是跳过
    if (kind == "error" and python_version is not None and python_version < MIN_PYTHON
            and str(result.get("id", "")).split(".")[0] in catalog.MODERN_PYTHON_TEST_MODULES):
        return "not_available", "python_too_old"  # 被测实现在这个解释器上跑不起来；报错说明不了模块的对错
    if (kind == "error" and python_version is not None and python_version < MIN_PYTHON and _PY310_ONLY_API.match(message)
            and str(result.get("id", "")) in catalog.PY310_STDLIB_API_TESTS):
        return "not_available", "python_too_old"  # 清单点名的用例自己调用了 3.10 才有的标准库接口
    # INT-3 的测试文件导入时就要 INT-2。只认探针的这一句原文、只认清单点名的测试文件、只在 INT-2 确实不在本 SHA 上时认；
    # INT-2 在而仍然导入不了、别的导入错误、别的测试文件，照旧是 failed。没给 modules_present 时不认。
    if (kind == "error" and message == _INT2_IMPORT_ERROR and modules_present is not None
            and modules_present.get(catalog.INT2) is False
            and str(result.get("id", "")).split(".")[0] in catalog.INT2_DEPENDENT_TEST_MODULES):
        return "not_available", f"module_not_on_this_sha:{catalog.INT2}"
    return "failed", "test_failure" if kind in ("failure", "unexpected_success") else "test_error"


def silent_gate_unmet(entry: dict[str, Any], environment: dict[str, Any]) -> str | None:
    """清单里标了 silent_gates 的用例：缺这个条件时它不跳过，而是改走替身分支或提前返回，unittest 照样报 ok。"""
    for gate in entry.get("silent_gates", []):
        met = environment.get("symlinks_permitted") if gate == "symlink" else environment["binaries_present"].get(gate)
        if not met:
            return gate
    return None


def skip_messages_of(result: dict[str, Any]) -> list[str]:
    """探针记下的这条用例每一次跳过的原文；不是跳过的用例是空列表。旧形状的记录只有一条 `message`。"""
    if result.get("outcome") != "skipped":
        return []
    listed = result.get("skip_messages")
    return [str(x) for x in listed] if isinstance(listed, list) and listed else [str(result.get("message", ""))]


def message_text(result: dict[str, Any]) -> str:
    """写进本机段、显示在 Markdown“原文”一栏的文字：跳过不止一次时每一条都在，用 ` | ` 隔开。"""
    return " | ".join(skip_messages_of(result)) or str(result.get("message") or "")


def summarize_tests(tests: list[dict[str, Any]]) -> dict[str, int]:
    """按用例数：一条用例一行，跳过几次都只算一条（次数在各行的 `skip_events`）。"""
    count = {s: sum(t["status"] == s for t in tests) for s in ("passed", "failed", "skipped", "not_available")}
    return {"total": len(tests), "executed": count["passed"] + count["failed"], **count}


def tests_outcome(tests: list[dict[str, Any]], outputs: dict[str, Any], local: dict[str, Any]) -> dict[str, Any]:
    counts = outputs["counts"]
    if counts["failed"]:
        return outcome("failed", f"tests_failed:{counts['failed']}", outputs, local=local)
    missing = counts["skipped"] + counts["not_available"]
    if missing:
        return outcome("skipped", f"tests_not_run:{missing}", outputs, local=local)
    return outcome("passed", None, outputs, local=local)


def build_chain(ctx: Context) -> dict[str, Any]:
    """候选 ID 证据链：同一条候选在各跳留下的摘要必须逐跳相接。

    每一跳里参与比较的值都必须是 64 位十六进制摘要；缺失、为空或为 None 的一跳不算相接。
    """
    run, check, recheck = ctx.outputs("int1.run"), ctx.outputs("int1.atlas_check"), ctx.outputs("int1.recheck")
    export, replay, index = ctx.outputs("int1.export_inputs"), ctx.outputs("int1.score_replay"), ctx.outputs("atlas.index")
    scored, r1, r2 = run["chain_candidate"], run["chain_candidate"]["receipts"], replay["receipts"]
    # 同一份回执的状态，INT-1 在四处各说了一遍：现场回执、计分、导出清单、重放计分。四处必须是同一个词；
    # 哪一处缺了记 None，于是对不上。这里只比较 INT-1 自己写的字段。
    exported = export.get("recheck_receipt") or {}
    statuses = {"receipt_status": recheck["receipt_status"], "score_recheck_status": (scored.get("recheck") or {}).get("status"),
                "exported_recheck_status": exported.get("expected_recheck_status"),
                "score_replay_recheck_status": (replay.get("recheck") or {}).get("status")}

    def hop(name: str, groups: list[dict[str, Any]], extra: dict[str, Any], ok: bool = True) -> dict[str, Any]:
        """groups 里每组的摘要必须彼此相等；extra 是一并记录的非摘要字段。"""
        linked = all(all(is_sha256(v) for v in g.values()) and len(set(g.values())) == 1 for g in groups)
        digests = {k: v for g in groups for k, v in g.items()}
        return {"hop": name, "digests": {**digests, **extra}, "ok": bool(linked and ok)}

    hops = [
        hop("1_extraction_atlas", [{"claimed_by_sample": check["expected_atlas_entries_sha256"],
                                    "reindexed": check["reindexed_atlas_entries_sha256"], "atlas_index": index["entries_sha256"]}], {}),
        hop("2_semantic_record", [{"int1_run": run["semantic_record_sha256"], "score": r1["semantic_record_sha256"],
                                   "score_replay": r2["semantic_record_sha256"]}], {}),
        hop("3_candidate", [{"score": r1["candidate_sha256"], "score_replay": r2["candidate_sha256"]}], {}),
        hop("4_fixed_source_recheck", [{"live_receipt": recheck["receipt_sha256"], "score": r1["source_recheck_sha256"],
                                        "score_replay": r2["source_recheck_sha256"], "exported_inputs": exported.get("recheck_receipt_sha256")}],
            {"kernel_card_source": recheck["kernel_card_source"], **statuses},
            recheck["kernel_card_source"] == "live_kernel" and recheck["receipt_status"] in catalog.INT1_RECEIPT_STATUS.values()
            and len(set(statuses.values())) == 1),
        hop("5_kernel_evidence", [{"bundle_live": run["bundle_sha256"], "bundle_exported_inputs": export["bundle_sha256"]},
                                  {"evidence_score": r1["evidence_sha256"], "evidence_score_replay": r2["evidence_sha256"]}],
            {"evidence_mode": run["evidence_mode"]}, run["evidence_mode"] == "live_kernel" and run["bundle_matches_committed"] is True),
        hop("6_score_and_recompute", [{"score": scored["score_sha256"], "expected_by_export": export["expected_score_sha256"],
                                       "score_replay": replay["score_sha256"]}],
            {"final_class": replay["final_class"]}, scored["final_class"] == replay["final_class"] == "accepted"),
    ]
    return {"candidate_id": catalog.CHAIN_CANDIDATE, "hops": hops,
            "counts_as_search_success": scored.get("counts_as_search_success")}


def _matrix_actual(row: dict[str, Any], ctx: Context) -> dict[str, Any] | None:
    source = row["source"]
    # 供给步骤现场执行过（通过，或失败但留下了可读的输出）就读它的结论：模块自己报失败时，
    # 这一行照样要有“实际”并能退回责任模块。没有现场执行的（缺模块、缺 Lean、只有已提交产物）不读。
    # 来源是测试的行按逐条用例的状态读，不看 tests.matrix 整步的状态。
    if source["type"] != "unittest" and ctx.done.get(source["step"], {}).get("status") not in ("passed", "failed"):
        return None
    out = ctx.outputs(source["step"])
    if source["type"] == "int1_calibration_row":
        got = out.get("calibration_rows", {}).get(source["ref"])
        return got and {"final_class": got["final_class"], "reason_code": (got["reason_codes"] or [None])[0]}
    if source["type"] == "relation_evidence_query":
        got = out.get("queries", {}).get(source["ref"])
        return got and {"verdict": got["verdict"], "reason": got["reason"]}
    got = [t for t in out.get("tests", []) if t["id"] == source["ref"]]
    ran = bool(got) and got[0]["status"] in ("passed", "failed") and got[0]["unittest_outcome"] != "id_not_found"
    return {"unittest_outcome": got[0]["unittest_outcome"]} if ran else None


def build_matrix(ctx: Context) -> list[dict[str, Any]]:
    """公开样例矩阵：预期来自清单，实际来自各模块自己的输出或测试结论；偏离的行退回责任模块。"""
    rows = []
    for spec in catalog.MATRIX:
        source, expected = spec["source"], spec["expected"]
        actual = _matrix_actual(spec, ctx)
        row = {"row": spec["row"], "kind": spec["kind"], "kind_title": catalog.KINDS[spec["kind"]], "polarity": spec["polarity"],
               "responsible": catalog.RESPONSIBLE[spec["owner"]], "source": source, "expected": expected, "actual": actual,
               "outcome": "not_available", "deviation": None, "return_to": None, "reason_code": None, "supplier_reason_code": None}
        if actual is None:
            tests = ctx.outputs(source["step"]).get("tests", [])
            test = next((t for t in tests if t["id"] == source["ref"]), None)
            if test:
                row["reason_code"] = test["reason_code"]
            elif ctx.done.get(source["step"], {}).get("status") not in ("passed", "failed") or not ctx.outputs(source["step"]):
                row["reason_code"] = f"dependency_not_passed:{source['step']}"
                row["supplier_reason_code"] = ctx.done.get(source["step"], {}).get("reason_code")
            else:
                row["reason_code"] = f"output_unreadable:{source['ref']}"
        elif all(actual.get(k) == v for k, v in expected.items() if k != "asserts"):
            row["outcome"] = "as_expected"
        else:
            verdict = actual.get("final_class") or actual.get("verdict")
            row["outcome"], row["return_to"] = "deviates", row["responsible"]
            if spec["polarity"] == "positive":
                row["deviation"] = "positive_not_scored"
            else:
                row["deviation"] = "false_case_promoted" if verdict in catalog.ACCEPTING else "unexpected_outcome"
        rows.append(row)
    return rows


# ---------------------------------------------------------------- 各步的处理函数


def h_env(ctx: Context, proc: None) -> dict[str, Any]:
    env = ctx.environment
    outputs = {"head_sha": env["git"]["head_sha"], "dirty": env["git"]["dirty"],
               "slot_sources_ok": env["source"]["slot"]["sources_ok"], "kit_files": len(env["source"]["kit_files"]),
               "lean_available": env["lean"]["available"], "binaries_present": env["binaries_present"]}
    if env["git"]["head_sha"] is None:
        return outcome("failed", "git_unavailable", outputs)
    if not env["source"]["slot"]["sources_ok"]:
        return outcome("failed", "slot_source_digest_mismatch", outputs)
    return outcome("passed", None, outputs)


def h_dry_run(ctx: Context, proc: Completed) -> dict[str, Any]:
    doc = load_json(ctx.out("parity725-result.json"))
    outputs = {k: doc.get(k) for k in ("job_id", "ok", "verdict", "trusted_execution", "config_sha256", "result_sha256")}
    return broken(proc) or settle(outputs, [expect("verdict", "not_run", doc.get("verdict")), expect("ok", False, doc.get("ok")),
                                           expect("trusted_execution", False, doc.get("trusted_execution"))])


def h_validate_kb(ctx: Context, proc: Completed) -> dict[str, Any]:
    lines = [x.strip() for x in proc.stdout.splitlines() if x.strip()]
    last = lines[-1] if lines else ""
    return broken(proc) or settle({"last_line": last}, [expect("last_line", "OK kb validation passed", last)])


def h_unittest(ctx: Context, proc: Completed) -> dict[str, Any]:
    if proc.problem:
        return outcome("failed", proc.problem)
    try:
        parsed = parse_unittest_verbose(proc.stderr)  # unittest 只往标准错误写；标准输出是用例自己的打印，不参与
    except ValueError:
        return outcome("failed", f"nonzero_exit:{proc.exit_code}" if proc.exit_code else "output_unparseable")
    local = {"skip_messages": parsed.pop("skip_messages"), "skips_on_bare_lines": parsed.pop("skips_on_bare_lines")}
    if proc.exit_code != 0 or parsed["result"] != "OK":
        return outcome("failed", f"tests_failed:{parsed['failures'] + parsed['errors']}", parsed, local=local)
    if not parsed["skip_list_complete"]:
        return outcome("failed", "unittest_summary_inconsistent", parsed, local=local)
    if parsed["skipped"]:  # 跳过次数（汇总行的口径）；只要有一次跳过，这一步就不是通过
        return outcome("skipped", f"tests_skipped:{parsed['skipped']}", parsed, local=local)
    return outcome("passed", None, parsed, local=local)


_INDEXED = re.compile(r"indexed (\d+) files \((\d+) decls, (\d+) implicit-assumption, (\d+) primitive-only, (\d+) non-primitive\)"
                      r".*\[sha256=([0-9a-f]+)\]")


def h_atlas_index(ctx: Context, proc: Completed) -> dict[str, Any]:
    if broken(proc):
        return broken(proc)
    line = _INDEXED.search(proc.stderr + "\n" + proc.stdout)  # pm-atlas 把这行汇总打在标准错误上
    atlas = load_json(ctx.out("kb_atlas.json"))
    outputs = dict(zip(("files", "decls", "implicit_assumption", "primitive_only", "non_primitive"), map(int, line.groups()[:5])))
    outputs.update({"summary_sha256_prefix": line.group(6), "generator": atlas["generator"], "entries_sha256": atlas["entries_sha256"],
                    "entries": len(atlas["entries"]), "slots": atlas["slots"], "schema_version": atlas["schema_version"]})
    checks = [expect(k, v, outputs[k]) for k, v in catalog.EXPECT_ATLAS_INDEX.items()]
    checks.append(expect("summary_sha256_prefix", outputs["entries_sha256"][:len(line.group(6))], line.group(6)))
    return settle(outputs, checks)


def h_atlas_graph(ctx: Context, proc: Completed) -> dict[str, Any]:
    if broken(proc):
        return broken(proc)
    graph = load_json(ctx.out("graph.json"))
    outputs = {"nodes": len(graph["nodes"]), "edges": len(graph["edges"]), "graph_sha256": graph["graph_sha256"],
               "atlas_entries_sha256": graph["atlas_entries_sha256"], "degraded": graph["degraded"],
               "excluded_rel_paths": graph["excluded_rel_paths"]}
    return settle(outputs, [expect(k, v, outputs[k]) for k, v in catalog.EXPECT_ATLAS_GRAPH.items()])


def h_replay(ctx: Context, proc: Completed) -> dict[str, Any]:
    if proc.problem:
        return outcome("failed", proc.problem)
    report = load_json(ctx.out("replay.json"))
    e1, diag = report["levels"]["E1_real_atlas"], report["levels"]["E1_real_atlas"]["diagnostics"]
    outputs = {"seed": report["seed"], "report_sha256": report["report_sha256"],
               "pipeline_integrity_passed": report["pipeline_integrity_passed"], "run_mode": report["run_mode"],
               "tokens_used_actual": report["tokens_used_actual"]}
    for key in ("measurement_status", "not_measured_reason", "eligible_chains", "total_cases", "evaluable_cases", "rejected_chains",
                "reconstruction_rate_top1", "reconstruction_rate_any", "graph_sha256", "corpus_kind", "corpus_label", "criterion"):
        outputs[key] = e1[key]
    for key in ("bridge_candidates_total", "bridge_candidates_blocked", "bridge_candidates_scorable", "rebuilt_top1_evaluable",
                "rebuilt_any_evaluable", "full_reconstruction_candidates", "blocked_reason_counts", "hidden_arity_counts"):
        outputs[key] = diag[key]
    outputs["provenance_verified"] = e1["provenance"]["verified"]
    checks = [expect(k, v, outputs[k]) for k, v in catalog.EXPECT_E1_REAL_ATLAS.items()]
    return broken(proc) and outcome("failed", f"nonzero_exit:{proc.exit_code}", outputs, checks) or settle(outputs, checks)


def p_candidates(ctx: Context) -> str | None:
    if not ctx.vars.get("head"):
        return "git_unavailable"
    dirty = ctx.run(["git", "status", "--porcelain", "--", "research"])
    return "checkout_dirty:research" if dirty.exit_code != 0 or dirty.stdout.strip() else None


def h_candidates(ctx: Context, proc: Completed) -> dict[str, Any]:
    if broken(proc):
        return broken(proc)
    frozen = load_json(ctx.repo_root / FROZEN_CANDIDATES)
    outputs = compare_candidate_sets(frozen, load_json(ctx.out("e1-candidates.json")))
    checks = [expect("frozen.candidates_sha256", catalog.EXPECT_FROZEN_CANDIDATES["candidates_sha256"], frozen["candidates_sha256"]),
              expect("frozen.totals", catalog.EXPECT_FROZEN_CANDIDATES["totals"], frozen["totals"])]
    if not outputs["identical_to_frozen"]:
        return outcome("failed", "candidate_set_changed", outputs, checks)
    return settle(outputs, checks)


def _lean_step(proc: Completed) -> dict[str, Any] | None:
    if proc.problem:
        return outcome("failed", proc.problem)
    if proc.exit_code == 3:
        return outcome("not_available", "lean_unavailable")
    return broken(proc)


def h_corpus(ctx: Context, proc: Completed) -> dict[str, Any]:
    if _lean_step(proc):
        return _lean_step(proc)
    report = load_json(ctx.out("re-corpus/corpus-report.json"))
    committed = load_json(ctx.repo_root / "research/relation_evidence/data/corpus-report.json")
    blind, retrieval = report["after"]["original_blind"], report["after"]["goal_directed_blind"]
    outputs = {"report_sha256": report["report_sha256"], "candidates_sha256": report["candidates_sha256"], "before": report["before"],
               "masked_original": {"candidates": blind["candidates"], **blind["candidate_verdicts"]},
               "masked_retrieval": {"pairs": retrieval["pairs"]["total"], "supported": retrieval["pairs"]["supported"],
                                    "cases": retrieval["cases"], "cases_with_support": retrieval["cases_with_support"]},
               "reconstruction_successes": report["reconstruction_successes"], "v4_unchanged": report["v4_unchanged"],
               "lean_version": report["lean_version"]}
    return settle(outputs, [expect("report_sha256", committed["report_sha256"], report["report_sha256"]),
                            expect("before", catalog.EXPECT_CORPUS_BEFORE, report["before"]),
                            expect("masked_original.supported", 0, blind["candidate_verdicts"]["supported"]),
                            expect("reconstruction_successes", 0, report["reconstruction_successes"])])


def h_k3(ctx: Context, proc: Completed) -> dict[str, Any]:
    if _lean_step(proc):
        return _lean_step(proc)
    result = load_json(ctx.out("re-k3/result.json"))
    committed = load_json(ctx.repo_root / "research/relation_evidence/examples/heath-brown-k3.result.json")
    counts = {k: result["counts"][k] for k in catalog.EXPECT_K3_COUNTS}
    outputs = {"result_sha256": result["result_sha256"], "request_sha256": result["request_sha256"], "counts": counts,
               "queries": {r["id"]: {"verdict": r["verdict"], "reason": r["reason"]} for r in result["results"]}}
    return settle(outputs, [expect("result_sha256", committed["result_sha256"], result["result_sha256"]),
                            expect("counts", catalog.EXPECT_K3_COUNTS, counts)])


def _probe_results(ctx: Context, proc: Completed, json_name: str) -> list[dict[str, Any]] | dict[str, Any]:
    """探针的逐条结果：一条用例（测试方法）一条，跳过几次都在同一条里（`unittest_probe`）。"""
    return broken(proc) or load_json(ctx.out(json_name))["tests"]


def gated_catalogue() -> dict[str, Any]:
    return load_json(GATED_TESTS)


def h_gated(ctx: Context, proc: Completed) -> dict[str, Any]:
    """按编号补跑清单里的用例；同时静态扫描检出里的 `tests/`，核对清单是不是完整（`gate_scan`）。

    扫描结果进这一步的输出（确定性段）。清单不完整时这一步 `failed`（`gated_catalogue_incomplete:<数>`），
    即使清单里的用例全部通过：清单外的带门控用例，真实分支跑没跑，这一步没有逐条核对过。
    清单里的用例本身有失败时，原因代码仍是 `tests_failed:<数>`；扫描结果照样写在输出里。例外清单里对不上的条目只记录，不改状态。
    """
    catalogue = gated_catalogue()
    scan = gate_scan.check_catalogue(catalogue, ctx.tests_dir)
    results = _probe_results(ctx, proc, "gated-tests.json")
    if isinstance(results, dict):
        results["outputs"] = {"catalogue_scan": scan}
        return results
    spec = {t["id"]: t for t in catalogue["tests"]}
    present = ctx.environment["binaries_present"]
    tests, messages = [], {}
    for r in results:
        status, code = classify_test(r, present, ctx.python_version, ctx.environment.get("modules_present"))
        entry = spec[r["requested"]]
        unmet = silent_gate_unmet(entry, ctx.environment) if status == "passed" else None
        if unmet:
            status, code = "not_available", f"silent_gate_unmet:{unmet}"
        tests.append({"group": entry["group"], "gate": entry["gate"], "requested": r["requested"], "id": r["id"],
                      "unittest_outcome": r["outcome"], "status": status, "reason_code": code, "reason": reason_text(code),
                      "skip_events": len(skip_messages_of(r))})
        if message_text(r):
            messages[r["id"]] = message_text(r)
    groups = sorted({t["group"] for t in tests})
    outputs = {"tests": tests, "counts": summarize_tests(tests),
               "by_group": {g: summarize_tests([t for t in tests if t["group"] == g]) for g in groups}, "catalogue_scan": scan}
    result = tests_outcome(tests, outputs, {"messages": messages})
    if result["status"] != "failed" and not scan["complete"]:
        return outcome("failed", f"gated_catalogue_incomplete:{gate_scan.gap_count(scan)}", outputs, local={"messages": messages})
    return result


def h_matrix_tests(ctx: Context, proc: Completed) -> dict[str, Any]:
    results = _probe_results(ctx, proc, "matrix-tests.json")
    if isinstance(results, dict):
        return results
    present = ctx.environment["binaries_present"]
    tests, messages = [], {}
    for r in results:
        status, code = classify_test(r, present, ctx.python_version, ctx.environment.get("modules_present"))
        tests.append({"id": r["id"], "unittest_outcome": r["outcome"], "status": status, "reason_code": code, "reason": reason_text(code),
                      "skip_events": len(skip_messages_of(r))})
        if message_text(r):
            messages[r["id"]] = message_text(r)
    outputs = {"tests": tests, "counts": summarize_tests(tests)}
    return tests_outcome(tests, outputs, {"messages": messages})


INT1_UNMET_FIELDS = ("unmet_items", "issue_acceptance")  # INT-1 在 run-status.json 里报未过项的两个字段
INT3_UNMET_FIELDS = ("integrity_issues", "verify_issues")  # INT-3 的 `run` 在标准输出里报问题的两个字段


def scope_expectations(scope: Any, receipt_status: Any) -> list[dict[str, Any]]:
    """INT-1 输出的 `fixed_source_recheck` 与同一份输出里别处的说法对一下。只比较模块自己写的字段，不重做任何核对。

    - `fixed_source_recheck.receipt_status`：这一块转述的回执状态，要与回执本身（`run` 里是这条候选的计分所依据的回执）的状态是同一个词。
    - `fixed_source_recheck.atlas_entries_binding_this_run.status`：本次运行的图谱核对只能是通过或没有执行。
      INT-1 自己报 `failed`（或别的词）而命令仍以 0 退出时，转录它的这一步不能算通过。
    这一块缺失时两条都对不上：INT-1 @ 3afc29f 的 `run` 与 `recheck` 每次都写它。
    """
    scope = scope if isinstance(scope, dict) else {}
    atlas = scope.get("atlas_entries_binding_this_run")
    return [expect_same_text("fixed_source_recheck.receipt_status", receipt_status, scope.get("receipt_status")),
            expect_one_of("fixed_source_recheck.atlas_entries_binding_this_run.status", catalog.INT1_ATLAS_THIS_RUN_STATUSES,
                          atlas.get("status") if isinstance(atlas, dict) else None)]


def h_int1_run(ctx: Context, proc: Completed) -> dict[str, Any]:
    if proc.problem:
        return outcome("failed", proc.problem)
    if proc.exit_code == 2:
        return outcome("failed", "nonzero_exit:2")
    status = load_json(ctx.out("int1/run-status.json"))
    report = load_json(ctx.out("int1/int1-report.json"))
    scored = load_json(ctx.out("int1/int1-scores.json"))["scores"][catalog.CHAIN_CANDIDATE]
    outputs = {k: status[k] for k in ("evidence_mode", "bundle_sha256", "report_sha256", "bundle_matches_committed",
                                      "replay_matches_committed", "report_matches_committed", "calibration_checks_met",
                                      "candidates_scored", "findings")}
    outputs.update({k: status.get(k) for k in INT1_UNMET_FIELDS})  # 是不是列表在下面查；缺了记 None，不当成空列表
    outputs["scores_sha256"] = report["scores_sha256"]
    outputs["semantic_record_sha256"] = report["inputs"]["semantic_record"]["record_sha256"]
    outputs["calibration_rows"] = {
        r["candidate_id"]: {"group": r["group"], "final_class": r["actual"]["final_class"], "reason_codes": r["actual"]["reason_codes"],
                            "missing_items": r["actual"]["missing_items"], "matches_module_expectation": r["matches_expectation"]}
        for r in report["calibration"]["rows"]}
    outputs["chain_candidate"] = {k: scored[k] for k in ("candidate_id", "final_class", "reason_codes", "score_sha256", "receipts",
                                                         "counts_as_search_success")}
    # INT-1 自己写的两处“固定源复核执行到哪”：这条候选的计分所依据的回执，以及本次运行的范围。原样转录，工具不改判；
    # 只拿它与同一份输出里别处的说法对一下（scope_expectations）。
    outputs["chain_candidate"]["recheck"] = scored.get("recheck")
    outputs["fixed_source_recheck"] = status.get("fixed_source_recheck")
    checks = [expect("evidence_mode", "live_kernel", status["evidence_mode"]),
              expect("calibration_checks_met", True, status["calibration_checks_met"]),
              *(expect(k, True, status[k]) for k in ("bundle_matches_committed", "replay_matches_committed", "report_matches_committed")),
              *scope_expectations(outputs["fixed_source_recheck"], (outputs["chain_candidate"]["recheck"] or {}).get("status"))]
    if proc.exit_code == 3:  # 没有槽位 Lean：模块改用已提交的证据包出了同样的报告，但不是现场核验
        return outcome("not_available", "lean_unavailable", outputs, checks)
    if proc.exit_code != 0:
        return outcome("failed", f"nonzero_exit:{proc.exit_code}", outputs, checks)
    unreadable = unreadable_lists(outputs, INT1_UNMET_FIELDS)
    if unreadable:  # 未过项清单读不出来：不能当成“没有未过项”放行
        return outcome("failed", f"unmet_list_unreadable:{unreadable[0]}", outputs, checks)
    return settle(outputs, checks)


def h_int1_atlas_check(ctx: Context, proc: Completed) -> dict[str, Any]:
    if proc.problem:
        return outcome("failed", proc.problem)
    doc = json_from_stdout(proc.stdout)
    outputs = {k: doc[k] for k in ("expected_atlas_entries_sha256", "reindexed_atlas_entries_sha256", "status")}
    checks = [expect("status", "passed", doc["status"]),
              expect_digest("reindexed_atlas_entries_sha256", doc["expected_atlas_entries_sha256"], doc["reindexed_atlas_entries_sha256"])]
    # 退出码 3 是 INT-1 的“未运行”；走到这里时二进制已确认存在，所以按失败记，不归为缺二进制
    return broken(proc) and outcome("failed", f"nonzero_exit:{proc.exit_code}", outputs, checks) or settle(outputs, checks)


_RECEIPT_LISTS = ("required_checks", "executed_checks", "unexecuted_checks", "not_applicable_checks")


def receipt_items(receipt: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """回执里能逐项读到的全部子项，以及点了名却读不出状态的子项。原样读，不改判。

    子项有两种写法：`checks` 列表里的条目，和回执顶层按名字单列的对象（附加项）。顶层哪些名字算子项，有三个来源：
    清单固定的附加项（`catalog.INT1_ADDITIONAL_CHECKS`）、回执顶层四份清单里出现的编号、回执顶层任何带 `status` 的对象。
    点了名而回执里没有、不是对象、或状态不是字符串的，记进第二个返回值；`checks` 里不成形的条目也记在那里。
    读不出的不猜它的状态，也不当它不存在。

    两种写法各读各的：一个编号在 `checks` 里已经读到，顶层那一份照样读、照样算一项，不因为前面读到过就略过。
    这样同一个编号写了两处时，两处的状态都进入期望状态的推算，并由 `receipt_items_duplicated` 指出；
    `checks` 里写 `passed` 盖不住顶层写的 `not_run` 或 `failed`。顶层有这个名字却不是带状态的对象时，同样记为读不出。
    只在 `checks` 里出现、顶层没有这个名字的编号（必过项平时就是这样），读一次。
    """
    items: list[dict[str, Any]] = []
    unreadable: list[str] = []
    for index, c in enumerate(receipt.get("checks") or []):
        if isinstance(c, dict) and isinstance(c.get("id"), str) and isinstance(c.get("status"), str):
            items.append({"check": c["id"], "status": c["status"], "reason": c.get("detail") or c.get("reason")})
        else:
            unreadable.append(f"checks[{index}]")
    named = set(catalog.INT1_ADDITIONAL_CHECKS) | {k for k, v in receipt.items() if k != "checks" and isinstance(v, dict) and "status" in v}
    for key in _RECEIPT_LISTS:
        entries = receipt.get(key)
        for entry in entries if isinstance(entries, list) else []:
            name = entry.get("id") if isinstance(entry, dict) else entry
            if isinstance(name, str):
                named.add(name)
    in_checks = {x["check"] for x in items}
    for name in sorted(named):
        part = receipt.get(name)
        if isinstance(part, dict) and isinstance(part.get("status"), str):
            items.append({"check": name, "status": part["status"], "reason": part.get("detail") or part.get("reason")})
        elif name in receipt or name not in in_checks:
            unreadable.append(name)
    return items, unreadable


def receipt_sub_checks(receipt: dict[str, Any]) -> dict[str, Any]:
    """回执里逐项检查的执行数、逐项读到的状态不是 `passed` 的子项、点了名却读不出状态的子项，
    以及读到不止一次的编号（原样转录，不改判）。

    这是工具自己逐项读出来的一份；INT-1 在回执顶层另有它自己列的 `executed_checks` / `unexecuted_checks`，
    两份并列记进报告，由 `receipt_expectations` 核对它们说的是同一件事。
    """
    items, unreadable = receipt_items(receipt)
    listed = [c for c in receipt.get("checks") or [] if isinstance(c, dict)]
    return {"listed": len(listed), "passed": sum(c.get("status") == "passed" for c in listed),
            "not_passed": [x for x in items if x["status"] != "passed"], "unreadable": unreadable,
            "duplicated": _duplicates([x["check"] for x in items])}


def receipt_coverage(receipt: dict[str, Any]) -> dict[str, Any]:
    """INT-1 在回执顶层自己列的执行范围：必过项、已执行、未执行（带状态与原因）、不适用。原样转录。"""
    return {k: receipt[k] for k in _RECEIPT_LISTS}


def receipt_expectations(receipt: dict[str, Any]) -> list[dict[str, Any]]:
    """回执的状态说的不得比工具逐项读到的多，回执顶层的清单也要与逐项读到的是同一回事。
    这里只比较回执里的字段，不重做任何一项复核。

    - `receipt_status`：期望值由逐项读到的全部子项推出。每一项都是 `passed`、没有读不出的，才能是整体通过；
      只要有一项不是 `passed`（没有执行、不适用、别的词）或读不出，就只能是“必过项全过”。
      所以带着没执行的项却写 `passed` 的回执、`failed` 或 `not_run` 的回执，都在这一条上对不上；
      把顶层清单清空、把子项换个说法，也改不了这个期望值。
    - `required_checks_not_passed`：清单固定的必过项加上回执自己声明的必过项，逐项都要在回执里是 `passed`。
    - `receipt_items_failed`：逐项里不得有 `failed`。
    - `receipt_items_unknown_status`：逐项的状态只能是清单里的那几个词；`error`、`skipped`、`timeout` 之类不猜它算哪一类。
    - `receipt_items_unreadable`：点了名的子项都要读得出状态；清单固定的两个附加项必须在。
    - `receipt_items_duplicated`：同一个编号不得读到两次。`checks` 里写两遍算，`checks` 里一份、顶层单列一份也算：
      一个子项只能用两种写法中的一种。
    - `unexecuted_checks_listed` / `not_applicable_checks_listed` / `executed_checks_listed`：逐项读到的没有执行（连同状态）、
      不适用、已执行（通过或失败）的子项，要分别与回执顶层的 `unexecuted_checks`、`not_applicable_checks`、`executed_checks` 是同一批。
    """
    coverage = receipt_coverage(receipt)
    items, unreadable = receipt_items(receipt)
    ids = [x["check"] for x in items]
    known = (*catalog.INT1_EXECUTED_STATUSES, *catalog.INT1_UNEXECUTED_STATUSES, catalog.INT1_NOT_APPLICABLE_STATUS)
    clean = not unreadable and all(x["status"] == "passed" for x in items)
    want = catalog.INT1_RECEIPT_STATUS["all_executed" if clean else "required_only"]
    not_passed = {x["check"] for x in items if x["status"] != "passed"}
    passed = {c.get("id") for c in receipt.get("checks") or [] if isinstance(c, dict) and c.get("status") == "passed"} - not_passed
    required = sorted(set(catalog.INT1_REQUIRED_CHECKS) | {str(c) for c in coverage["required_checks"]})

    def read(words: tuple[str, ...], with_status: bool = False) -> list[str]:
        return sorted(f"{x['check']}={x['status']}" if with_status else x["check"] for x in items if x["status"] in words)

    return [
        expect("receipt_status", want, receipt["status"]),
        expect("required_checks_not_passed", [], [c for c in required if c not in passed]),
        expect("receipt_items_failed", [], read(("failed",))),
        expect("receipt_items_unknown_status", [], sorted(f"{x['check']}={x['status']}" for x in items if x["status"] not in known)),
        expect("receipt_items_unreadable", [], unreadable),
        expect("receipt_items_duplicated", [], _duplicates(ids)),
        expect("unexecuted_checks_listed", read(catalog.INT1_UNEXECUTED_STATUSES, with_status=True),
               sorted(f"{u.get('id')}={u.get('status')}" for u in coverage["unexecuted_checks"])),
        expect("not_applicable_checks_listed", read((catalog.INT1_NOT_APPLICABLE_STATUS,)), sorted(str(c) for c in coverage["not_applicable_checks"])),
        expect("executed_checks_listed", read(catalog.INT1_EXECUTED_STATUSES), sorted(str(c) for c in coverage["executed_checks"])),
    ]


def h_int1_recheck(ctx: Context, proc: Completed) -> dict[str, Any]:
    if proc.problem:
        return outcome("failed", proc.problem)
    doc = json_from_stdout(proc.stdout)
    receipt = doc["receipt"]
    outputs = {"kernel_card_source": doc["kernel_card_source"], "receipt_sha256": receipt["receipt_sha256"],
               "record_sha256": receipt["record_sha256"], "receipt_status": receipt["status"],
               "receipt_coverage": receipt_coverage(receipt), "receipt_checks": receipt_sub_checks(receipt),
               # 本次运行另外执行了什么（有 pm-atlas 时 INT-1 现场核对图谱摘要，结果不写进回执）。原样转录，工具不改判；
               # 只拿它与回执本身的说法对一下（scope_expectations）。
               "fixed_source_recheck": doc.get("fixed_source_recheck")}
    checks = [*receipt_expectations(receipt), expect("kernel_card_source", "live_kernel", doc["kernel_card_source"]),
              *scope_expectations(outputs["fixed_source_recheck"], receipt["status"])]
    # 退出码 3 有两种：内核导出取自证据包文件（没有槽位 Lean），或回执是 `not_run`。只有前一种是“不可用”；
    # 内核导出明明取自现场而命令仍以 3 退出，是必过项没有执行，按失败记。
    if proc.exit_code == 3 and doc["kernel_card_source"] != "live_kernel":
        return outcome("not_available", "lean_unavailable", outputs, checks)
    return broken(proc) and outcome("failed", f"nonzero_exit:{proc.exit_code}", outputs, checks) or settle(outputs, checks)


def h_int1_export(ctx: Context, proc: Completed) -> dict[str, Any]:
    if broken(proc):
        return broken(proc)
    manifest = load_json(ctx.out("int1-inputs/inputs-manifest.json"))
    entry = next((c for c in manifest["candidates"] if c["candidate_id"] == catalog.CHAIN_CANDIDATE), None)
    if entry is None:
        return outcome("failed", f"candidate_not_in_manifest:{catalog.CHAIN_CANDIDATE}",
                       {"bundle_sha256": manifest.get("bundle_sha256"), "candidate_ids": sorted(c["candidate_id"] for c in manifest["candidates"])})
    outputs = {"bundle_sha256": manifest["bundle_sha256"], "evidence_mode": manifest["evidence_mode"],
               "candidate_id": entry["candidate_id"], "expected_final_class": entry["expected_final_class"],
               "expected_score_sha256": entry["expected_score_sha256"], "score_arguments": entry["score_arguments"],
               # 这条候选导出的输入所依据的回执：编号、状态与没有执行的项，INT-1 写在清单里，原样转录。
               "recheck_receipt": {k: entry.get(k) for k in ("recheck_receipt", "recheck_receipt_sha256", "expected_recheck_status",
                                                             "expected_recheck_unexecuted_checks")}}
    checks = [expect("expected_final_class", "accepted", entry["expected_final_class"])]
    for field in ("bundle_sha256", "expected_score_sha256"):
        if not is_sha256(outputs[field]):
            return outcome("failed", f"digest_missing:{field}", outputs, checks)
    return settle(outputs, checks)


def h_int1_score(ctx: Context, proc: Completed) -> dict[str, Any]:
    if broken(proc):
        return broken(proc)
    doc = json_from_stdout(proc.stdout)
    outputs = {k: doc[k] for k in ("candidate_id", "final_class", "reason_codes", "score_sha256", "receipts")}
    outputs["recheck"] = doc.get("recheck")  # 计分所依据的回执状态与没有执行的项，INT-1 自己写的，原样转录
    want = ctx.outputs("int1.export_inputs")
    return settle(outputs, [expect("final_class", "accepted", doc["final_class"]),
                            expect_digest("score_sha256", want["expected_score_sha256"], doc["score_sha256"])])


def h_chain(ctx: Context, proc: None) -> dict[str, Any]:
    chain = build_chain(ctx)
    bad = [h["hop"] for h in chain["hops"] if not h["ok"]]
    return outcome("failed" if bad else "passed", f"chain_broken:{bad[0]}" if bad else None, chain)


_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def p_int2_dir(ctx: Context) -> str | None:
    ctx.out("int2").mkdir(parents=True, exist_ok=True)
    return None


def _digest_line(ctx: Context, proc: Completed, var: str, file_name: str) -> dict[str, Any]:
    if broken(proc):
        return broken(proc)
    value = proc.stdout.strip().splitlines()[-1].strip() if proc.stdout.strip() else ""
    outputs = {"printed_sha256": value, "file_sha256": sha256_file(ctx.out(f"int2/{file_name}"))}
    if not _HEX64.match(value):
        return outcome("failed", "output_unparseable", outputs)
    ctx.vars[var] = value  # 外部持有的摘要：留在本进程与报告里，之后作为命令行参数传给计分端
    return outcome("passed", None, outputs)


def h_int2_prepare(ctx: Context, proc: Completed) -> dict[str, Any]:
    return _digest_line(ctx, proc, "int2.K", "pack.json")


def h_int2_freeze(ctx: Context, proc: Completed) -> dict[str, Any]:
    return _digest_line(ctx, proc, "int2.F", "frozen.json")


def h_int2_unpinned(ctx: Context, proc: Completed) -> dict[str, Any]:
    """反例：只有按约定的方式被拒绝才算数。别的非 0 退出（用法错误、崩在别处）不是“被拒绝”。"""
    if proc.problem:
        return outcome("failed", proc.problem)
    written = ctx.out("int2/report-unpinned.json").exists()
    want = catalog.INT2_REFUSAL
    recognised = proc.exit_code == want["exit_code"] and want["stderr_contains"] in proc.stderr
    outputs = {"refused": bool(recognised and not written), "report_written": written,
               "refusal_signature": want["stderr_contains"] if recognised else None}
    if proc.exit_code == 0 or written:
        return outcome("failed", "unexpected_success", outputs)
    return outcome("passed", None, outputs) if recognised else outcome("failed", "refusal_not_recognised", outputs)


def h_int2_score(ctx: Context, proc: Completed) -> dict[str, Any]:
    if broken(proc):
        return broken(proc)
    doc = json_from_stdout(proc.stdout)
    outputs = {"primary": doc["primary"], "repeats": doc["repeats"], "pins": {"key_sha256": ctx.vars["int2.K"], "frozen_sha256": ctx.vars["int2.F"]}}
    return settle(outputs, [expect("primary.denominator", 3, doc["primary"]["denominator"])])


def h_int2_verify(ctx: Context, proc: Completed) -> dict[str, Any]:
    """INT-2 的最后一步：复算通过，并且 K、F、报告摘要就是清单钉住的三个值（`catalog.INT2_PINNED`）。

    K 与 F 是第 18、19 步读到、本步命令行里传进去的那两个值；报告摘要读自本步的标准输出。三个值放在这里一起核对，
    前面几步不因钉住的值过期而停下。对不上时本步 `failed`（`expectation_mismatch:<哪一个>`），实际值照样写在输出里。
    """
    if broken(proc):
        return broken(proc)
    words = proc.stdout.split()
    outputs = {"verified": words[:1] == ["verified"], "report_sha256": words[1] if len(words) > 1 else None,
               "pins": {"key_sha256": ctx.vars.get("int2.K"), "frozen_sha256": ctx.vars.get("int2.F")}}
    checks = [expect("verified", True, outputs["verified"])]
    if not is_sha256(outputs["report_sha256"]):
        return outcome("failed", "digest_missing:report_sha256", outputs, checks)
    want = catalog.INT2_PINNED
    checks += [expect_digest("key_sha256", want["key_sha256"], outputs["pins"]["key_sha256"]),
               expect_digest("frozen_sha256", want["frozen_sha256"], outputs["pins"]["frozen_sha256"]),
               expect_digest("report_sha256", want["report_sha256"], outputs["report_sha256"])]
    return settle(outputs, checks)


_ENV_RECORD_PATH = re.compile(r"^environment/[\w.-]+\.json$")
_ENV_RECORD_MAX_BYTES = 65536


def int3_environment_records(run_dir: Path, listed: Any) -> dict[str, Any] | None:
    """INT-3 写在运行目录里的环境记录（各阶段用了哪套 INT-2 结构校验、各调用几次），按它自己写的内容转录。

    INT-3 说明这些文件不进任何摘要、没有摘要保护、没有哪个阶段读它，不能当证据；所以这里只转录，
    任何一步的通过与否都不看它。只读 INT-3 的输出里点名、说已写成的那几个路径；不是普通文件、太大或读不出来的，
    记下读不到的原因，不猜内容。
    """
    if not isinstance(listed, list):
        return None
    out: dict[str, Any] = {}
    for item in listed:
        rel = item.get("path") if isinstance(item, dict) else None
        if not isinstance(rel, str) or not _ENV_RECORD_PATH.match(rel) or item.get("written") is not True:
            continue
        path = run_dir.joinpath(*rel.split("/"))
        try:
            if path.is_symlink() or not path.is_file():
                out[rel] = {"not_read": "not_a_plain_file"}
            elif path.stat().st_size > _ENV_RECORD_MAX_BYTES:
                out[rel] = {"not_read": f"larger_than_{_ENV_RECORD_MAX_BYTES}_bytes"}
            else:
                out[rel] = {"content": load_json(path)}
        except (OSError, ValueError) as exc:
            out[rel] = {"not_read": type(exc).__name__}
    return out


def h_int3_run(ctx: Context, proc: Completed) -> dict[str, Any]:
    if proc.problem:
        return outcome("failed", proc.problem)
    doc = json_from_stdout(proc.stdout)
    keys = ("ok", "status", "verify_ok", "matches_committed_sample", "release_sha256", "arm_input_sha256", "freeze_receipt_sha256",
            "report_sha256", "tree_sha256", "file_count", "integrity_issues", "verify_issues", "arms", "error_code",
            "verify_anchored", "verify_conclusion", "verify_anchor_origin", "int2_pack_sha256", "int2_frozen_sha256",
            "environment_records")
    outputs = {k: doc[k] for k in keys if k in doc}
    # INT-3 报出的结构校验标签，读自输出的 `int2_validator`；缺了记 None。走到这里时 INT-2 一定在本 SHA 上：
    # 它不在时这一步在 precheck 里就记了 not_available，不启动命令（见 build_steps 里这一步的 modules）。
    outputs["int2_validator"] = doc.get("int2_validator")
    outputs["environment_record_files"] = int3_environment_records(ctx.out("int3"), doc.get("environment_records"))
    checks = [expect(k, True, doc.get(k)) for k in ("ok", "verify_ok", "matches_committed_sample")]
    checks.append(expect("status", "synthetic_offline_only", doc.get("status")))
    checks.append(expect("verify_anchored", True, doc.get("verify_anchored")))
    # 标签必须是钉住的那一个字面值：读到别的值、或读不到，都对不上。标签是 INT-3 自己报的，对上只说明它报的还是这一套；
    # 真的调用了几次只写在它的环境记录里，那不是证据，这里不核对。
    checks.append(expect("int2_validator", catalog.INT3_VALIDATOR, outputs["int2_validator"]))
    if proc.exit_code != 0:
        return outcome("failed", f"nonzero_exit:{proc.exit_code}", outputs, checks)
    unreadable = unreadable_lists(outputs, INT3_UNMET_FIELDS)
    if unreadable:  # 问题清单缺失、为空值或改了名字：读不出 INT-3 报了几条，不能当成“没有问题”放行
        return outcome("failed", f"unmet_list_unreadable:{unreadable[0]}", outputs, checks)
    for field in ("freeze_receipt_sha256", "release_sha256", "report_sha256"):
        if not is_sha256(doc.get(field)):
            return outcome("failed", f"digest_missing:{field}", outputs, checks)
    ctx.vars["int3.freeze"], ctx.vars["int3.release"] = doc["freeze_receipt_sha256"], doc["release_sha256"]
    return settle(outputs, checks)


def h_int3_verify(ctx: Context, proc: Completed) -> dict[str, Any]:
    if proc.problem:
        return outcome("failed", proc.problem)
    doc = json_from_stdout(proc.stdout)
    keys = ("ok", "scope", "anchored", "conclusion", "anchors", "checks_executed", "checks_skipped", "checks", "issues", "recomputed",
            "error_code", "int2_validator", "environment_record")  # 末两项只转录：这次复算用的结构校验，以及带 --no-write 时没有写环境记录
    outputs = {k: doc[k] for k in keys if k in doc}
    # ok 只说目录内自洽；anchored 才说明两个外部摘要都给了并且对上。两项都要为真。
    checks = [expect("ok", True, doc.get("ok")), expect("anchored", True, doc.get("anchored"))]
    return broken(proc) and outcome("failed", f"nonzero_exit:{proc.exit_code}", outputs, checks) or settle(outputs, checks)


def h_matrix(ctx: Context, proc: None) -> dict[str, Any]:
    rows = build_matrix(ctx)
    count = {k: sum(r["outcome"] == k for r in rows) for k in ("as_expected", "deviates", "not_available")}
    kinds = {k: {o: sum(r["kind"] == k and r["outcome"] == o for r in rows) for o in count} for k in catalog.KINDS}
    outputs = {"rows": rows, "counts": {"rows": len(rows), **count}, "by_kind": kinds,
               "return_to": sorted({r["return_to"] for r in rows if r["return_to"]})}
    if count["deviates"]:
        return outcome("failed", f"matrix_rows_deviate:{count['deviates']}", outputs)
    if count["not_available"]:
        return outcome("not_available", f"matrix_rows_not_available:{count['not_available']}", outputs)
    return outcome("passed", None, outputs)


# ---------------------------------------------------------------- 步骤表（顺序即清单顺序）


@dataclass(frozen=True)
class Step:
    id: str
    title: str
    argv: tuple[str, ...] | None
    handler: Callable[[Context, Any], dict[str, Any]]
    modules: tuple[str, ...] = ()
    binaries: tuple[str, ...] = ()
    depends: tuple[str, ...] = ()
    prepare: Callable[[Context], str | None] | None = None
    always: bool = False
    runs_tests: bool = False
    needs_modern_python: bool = False


_ROOT = f"{SLOT_ID}={KIT_DIR}"
_PY = "{python}"
_I1 = (_PY, "-m", "research.multi_premise.cli")
_I1IN = "{out}/int1-inputs/" + catalog.CHAIN_CANDIDATE
_I2 = (_PY, "-B", "-m", "research.ranked_replay")
_I2IO = ("--pack", "{out}/int2/pack.json", "--key", "{out}/int2/key.json", "--frozen", "{out}/int2/frozen.json", "--key-sha256", "{var:int2.K}")
_I3 = (_PY, "-m", "research.blind_three_arm.cli")
_PROBE = (_PY, "-m", "research.assembly.unittest_probe", "--start-dir", "tests", "--json-out")


def build_steps() -> list[Step]:
    gated_ids = tuple(t["id"] for t in gated_catalogue()["tests"])
    return [
        Step("env.capture", "环境采集：HEAD、工作树、槽位与语料散列、Lean、三个二进制", None, h_env, always=True),
        Step("selfcheck.runner_dry_run", "AGENTS.md 自检 1：runner-v1 离线干跑",
             (_PY, "contracts/runner-v1/adapter.py", "--job", "contracts/runner-v1/examples/parity725-job.json",
              "--out", "{out}/parity725-result.json", "--dry-run"), h_dry_run),
        Step("selfcheck.validate_kb", "AGENTS.md 自检 2：KB 只读校验",
             (_PY, "kb/scripts/validate_kb.py", "--git-base", "{var:git_base}"), h_validate_kb),
        Step("selfcheck.unittest", "AGENTS.md 自检 3：全量 Python 单测",
             (_PY, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py", "-v"), h_unittest, runs_tests=True),
        Step("atlas.index", "pm-atlas 索引公开语料",
             ("{PM_ATLAS_BIN}", "index", "--root", _ROOT, "--out", "{out}/kb_atlas.json"), h_atlas_index, binaries=("PM_ATLAS_BIN",)),
        Step("atlas.graph", "图谱转定理图",
             (_PY, "-m", "research.amplifier.cli", "atlas-to-graph", "--atlas", "{out}/kb_atlas.json", "--out", "{out}/graph.json"),
             h_atlas_graph, depends=("atlas.index",)),
        Step("replay.real_atlas", "真实图谱回放：原始 23 例 115 候选",
             (_PY, "-m", "research.amplifier.cli", "run-replay-bench", "--real-atlas", "{out}/kb_atlas.json",
              "--real-atlas-label", "kb-lean-kits", "--corpus-kind", "real", "--corpus-root", _ROOT,
              "--pm-atlas-bin", "{PM_ATLAS_BIN}", "--out", "{out}/replay.json"),
             h_replay, binaries=("PM_ATLAS_BIN",), depends=("atlas.index",)),
        Step("candidates.compare", "重新导出候选集并与冻结集比较（共同样本）",
             (_PY, "-m", "research.relation_evidence.export_candidates", "--amplifier-root", ".", "--amplifier-commit", "{var:head}",
              "--atlas", "{out}/kb_atlas.json", "--out", "{out}/e1-candidates.json"),
             h_candidates, depends=("atlas.index",), prepare=p_candidates, needs_modern_python=True),
        Step("relation_evidence.corpus", "#49 公开语料前后对照（需要槽位 Lean）",
             (_PY, "-m", "research.relation_evidence.cli", "corpus", "--out-dir", "{out}/re-corpus"), h_corpus, needs_modern_python=True),
        Step("relation_evidence.k3", "#49 Heath-Brown k=3 人工用例（需要槽位 Lean）",
             (_PY, "-m", "research.relation_evidence.cli", "check", "--request",
              "research/relation_evidence/examples/heath-brown-k3.request.json", "--out-dir", "{out}/re-k3"), h_k3, needs_modern_python=True),
        Step("tests.gated", "按编号补跑全部门控测试", (*_PROBE, "{out}/gated-tests.json", *gated_ids), h_gated, runs_tests=True),
        Step("int1.run", "INT-1：校准矩阵、配对追踪、遮蔽正例（现场内核重跑）",
             (*_I1, "run", "--out-dir", "{out}/int1"), h_int1_run, modules=(catalog.INT1,)),
        Step("int1.atlas_check", "INT-1：用 pm-atlas 重新索引，核对样例的图谱摘要",
             (*_I1, "atlas-check"), h_int1_atlas_check, modules=(catalog.INT1,), binaries=("PM_ATLAS_BIN",)),
        Step("int1.recheck", "INT-1：固定源复核，写出回执",
             (*_I1, "recheck", "--out", "{out}/int1-recheck.json"), h_int1_recheck, modules=(catalog.INT1,)),
        Step("int1.export_inputs", "INT-1：导出候选 hb-full 的评分输入",
             (*_I1, "export-inputs", "--out-dir", "{out}/int1-inputs", "--candidate-id", catalog.CHAIN_CANDIDATE),
             h_int1_export, modules=(catalog.INT1,)),
        Step("int1.score_replay", "INT-1：用导出的输入与现场回执重放计分",
             (*_I1, "score", "--hidden", _I1IN + "/hidden.json", "--candidate", _I1IN + "/candidate.json",
              "--evidence", _I1IN + "/evidence.json", "--recheck", "{out}/int1-recheck.json"),
             h_int1_score, modules=(catalog.INT1,), depends=("int1.export_inputs", "int1.recheck")),
        Step("chain.candidate", "候选 ID 证据链：抽取 → 语义记录 → 候选 → 复核 → 内核证据 → 计分与复算", None, h_chain,
             modules=(catalog.INT1,),
             depends=("atlas.index", "int1.run", "int1.atlas_check", "int1.recheck", "int1.export_inputs", "int1.score_replay")),
        Step("int2.prepare", "INT-2：保管方生成公开题包与答案，输出答案摘要 K",
             (*_I2, "prepare", "--seeds", "200", "--pack", "{out}/int2/pack.json", "--key", "{out}/int2/key.json"),
             h_int2_prepare, modules=(catalog.INT2,), prepare=p_int2_dir, needs_modern_python=True),
        Step("int2.freeze", "INT-2：只读题包，冻结有序候选，输出冻结摘要 F",
             (*_I2, "freeze", "--pack", "{out}/int2/pack.json", "--k", "2", "--frozen", "{out}/int2/frozen.json"),
             h_int2_freeze, modules=(catalog.INT2,), depends=("int2.prepare",), needs_modern_python=True),
        Step("int2.score_without_freeze_pin", "INT-2 反例：不给正确的冻结摘要，计分必须被拒绝",
             (*_I2, "score", *_I2IO, "--expected-sha256", "0" * 64, "--report", "{out}/int2/report-unpinned.json"),
             h_int2_unpinned, modules=(catalog.INT2,), depends=("int2.prepare", "int2.freeze"), needs_modern_python=True),
        Step("int2.score", "INT-2：凭外部持有的 K、F 计分",
             (*_I2, "score", *_I2IO, "--expected-sha256", "{var:int2.F}", "--report", "{out}/int2/report.json"),
             h_int2_score, modules=(catalog.INT2,), depends=("int2.prepare", "int2.freeze"), needs_modern_python=True),
        Step("int2.verify", "INT-2：凭同样的 K、F 复算报告",
             (*_I2, "verify", *_I2IO, "--expected-sha256", "{var:int2.F}", "--report", "{out}/int2/report.json"),
             h_int2_verify, modules=(catalog.INT2,), depends=("int2.score",), needs_modern_python=True),
        # INT-3 的两条命令都直接调用 INT-2 的 `research.ranked_replay.freeze`（没有自带的第二套校验）。INT-2 不在本 SHA 上时
        # 它们以退出码 3 报 `int2_interface_drift`：那是这个 SHA 上缺前置模块，既不是通过，也不是 INT-3 在这个 SHA 上的失败。
        # 所以两个模块都列为前置：缺哪个，precheck 记 not_available（module_not_on_this_sha:<缺的那个>），不启动命令。
        # 先查 INT-3 自己，再查 INT-2。INT-2 在而 INT-3 仍报接口变了，命令照常启动，那是真失败（nonzero_exit:3）。
        Step("int3.run", "INT-3：合成样例全流程（发布 → 隔离输入 → 冻结 → 评分 → 复算）",
             (*_I3, "run", "--out-dir", "{out}/int3"), h_int3_run, modules=(catalog.INT3, catalog.INT2)),
        Step("int3.verify_custody", "INT-3：保管端凭外部留存的摘要独立复算",
             (*_I3, "verify", "--run-dir", "{out}/int3", "--custody-only", "--no-write",
              "--expected-freeze-sha256", "{var:int3.freeze}", "--expected-release-sha256", "{var:int3.release}"),
             h_int3_verify, modules=(catalog.INT3, catalog.INT2), depends=("int3.run",)),
        Step("tests.matrix", "按编号运行为矩阵提供实际值的测试",
             (*_PROBE, "{out}/matrix-tests.json", *catalog.matrix_test_ids()), h_matrix_tests, runs_tests=True),
        Step("matrix.public_cases", "公开样例矩阵：七类情形的预期与实际", None, h_matrix),
    ]


def precheck(ctx: Context, step: Step) -> tuple[str, str] | None:
    """能不能跑、为什么不能跑。顺序固定，因此同样的环境给出同样的原因代码。"""
    if ctx.only is not None and step.id not in ctx.only and not step.always:
        return "skipped", "not_selected"
    if step.runs_tests and ctx.nested:
        return "skipped", "nested_assembly_run"
    for module in step.modules:
        if not ctx.module_available(module):
            return "not_available", f"module_not_on_this_sha:{module}"
    if step.needs_modern_python and ctx.python_version < MIN_PYTHON:
        return "not_available", "python_too_old"
    for name in step.binaries:
        if ctx.binary(name) is None:
            return "not_available", f"binary_missing:{name}"
    for dep in step.depends:
        if not ctx.passed(dep):
            return "not_available", f"dependency_not_passed:{dep}"
    extra = step.prepare(ctx) if step.prepare else None
    return ("not_available", extra) if extra else None


def execute(ctx: Context, step: Step, order: int) -> None:
    record: dict[str, Any] = {"id": step.id, "order": order, "title": step.title,
                              "argv": ctx.recorded(step.argv) if step.argv else None,
                              "status": None, "reason_code": None, "reason": None, "exit_code": None, "expectations": [], "outputs": {}}
    local: dict[str, Any] = {"duration_ms": None}
    gap = precheck(ctx, step)
    if gap:
        result = outcome(*gap)
    else:
        proc = None
        if step.argv:
            record["argv"] = ctx.recorded(step.argv)  # prepare 可能刚填入变量
            proc = ctx.run(ctx.real(step.argv))
            record["exit_code"], local["duration_ms"] = proc.exit_code, proc.duration_ms
            stem = f"logs/{order:02d}-{step.id}"
            write_text(ctx.out(stem + ".stdout.txt"), proc.stdout)
            write_text(ctx.out(stem + ".stderr.txt"), proc.stderr)
            local["logs"] = [stem + ".stdout.txt", stem + ".stderr.txt"]
        try:
            result = step.handler(ctx, proc)
        except _PARSE_ERRORS as exc:  # 输出读不到或形状不对：如实记为失败，不猜
            code = f"nonzero_exit:{proc.exit_code}" if proc is not None and proc.exit_code else "output_unparseable"
            result = outcome("failed", code, local={"parse_error": f"{type(exc).__name__}: {exc}"})
    record.update({"status": result["status"], "reason_code": result["reason_code"], "reason": reason_text(result["reason_code"]),
                   "expectations": result["expectations"], "outputs": result["outputs"]})
    local.update(result["local"])
    ctx.done[step.id], ctx.local[step.id] = record, local

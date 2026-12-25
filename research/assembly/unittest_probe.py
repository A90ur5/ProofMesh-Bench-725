"""按编号运行 unittest 用例，逐条写出结果（JSON）。

    python3 -m research.assembly.unittest_probe --json-out OUT.json [--start-dir tests] ID [ID ...]

编号与 `python3 -m unittest discover -s tests` 的写法一致：`模块.类.方法`；只写到类则展开为该类全部用例。
结果是 unittest 自己的结论（ok / skipped / failure / error / expected_failure / unexpected_success），
本文件不做任何判定；测试模块不存在记 `not_found`，模块在而用例不在记 `id_not_found`。退出码恒为 0，结论只看输出文件。

**一条用例（测试方法）只写一条结果。** unittest 的跳过是按次数报的：一个方法里每个 `subTest` 各跳过一次，之后还可以整条再跳过一次，
每一次都调用一回 `addSkip`，子测试那几次带的编号是 `模块.类.方法 (参数)`。这里把它们都记在所属的方法名下：
`skip_messages` 按出现的先后列出每一次跳过的原文，`skip_events` 是次数，`message` 是其中第一条。
只要有一次跳过，这条用例的结论就是 `skipped`（包括只跳过了一部分子测试的情形：unittest 这时既不报 ok，也说不出其余子测试跑了几个）；
有失败或报错时以失败、报错为准。`setUpClass` / `setUpModule` 里的跳过或报错让它管的用例根本没有运行，
这些用例各记一条，结论与原文取自那个夹具；`tearDownClass` / `tearDownModule` 里的问题没有可以归属的用例，仍按夹具单记一条。
"""

from __future__ import annotations

import argparse
import importlib
import json
import re
import sys
import unittest
from pathlib import Path
from typing import Any


_FIXTURE = re.compile(r"^(setUpClass|setUpModule|tearDownClass|tearDownModule) \((.+)\)$")


class _Recorder(unittest.TestResult):
    def __init__(self) -> None:
        super().__init__()
        self.buffer = True  # 用例自己的打印不混进我们的输出
        self.records: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _ident(test: Any) -> str:
        owner = getattr(test, "test_case", None)  # 子测试：记在它所属的测试方法名下
        target = owner if owner is not None else test
        return target.id() if hasattr(target, "id") else str(target)

    def _put(self, test: Any, outcome: str, message: str = "") -> None:
        ident = self._ident(test)
        known = self.records.get(ident)
        if known and known["outcome"] in ("failure", "error"):
            return  # 子测试已经记过失败，不让后面的 addSuccess 或跳过盖掉
        if outcome == "skipped":
            reasons = (known["skip_messages"] if known and known["outcome"] == "skipped" else []) + [message]
            self.records[ident] = {"outcome": "skipped", "message": reasons[0], "skip_messages": reasons, "skip_events": len(reasons)}
            return
        if known and known["outcome"] == "skipped" and outcome == "ok":
            return  # 跳过过一部分的用例不改记成 ok
        self.records[ident] = {"outcome": outcome, "message": message}

    @staticmethod
    def _last_line(err: Any) -> str:
        kind, value, _ = err
        return f"{kind.__name__}: {value}".strip().splitlines()[0][:500] if str(value) else kind.__name__

    def addSuccess(self, test: Any) -> None:
        super().addSuccess(test)
        self._put(test, "ok")

    def addSkip(self, test: Any, reason: str) -> None:
        super().addSkip(test, reason)
        self._put(test, "skipped", reason)

    def addFailure(self, test: Any, err: Any) -> None:
        super().addFailure(test, err)
        self._put(test, "failure", self._last_line(err))

    def addError(self, test: Any, err: Any) -> None:
        super().addError(test, err)
        self._put(test, "error", self._last_line(err))

    def addExpectedFailure(self, test: Any, err: Any) -> None:
        super().addExpectedFailure(test, err)
        self._put(test, "expected_failure")

    def addUnexpectedSuccess(self, test: Any) -> None:
        super().addUnexpectedSuccess(test)
        self._put(test, "unexpected_success")

    def addSubTest(self, test: Any, subtest: Any, err: Any) -> None:
        super().addSubTest(test, subtest, err)
        if err is not None:
            outcome = "failure" if issubclass(err[0], test.failureException) else "error"
            self._put(test, outcome, self._last_line(err))


def _case_ids(suite: Any) -> list[str]:
    """这个编号展开出来的全部测试方法，按 unittest 的顺序。"""
    if isinstance(suite, unittest.TestSuite):
        return [ident for item in suite for ident in _case_ids(item)]
    return [suite.id()]


def per_method(expected: list[str], records: dict[str, dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """把记录整理成一条用例一条：没有自己的记录的用例取管它的 setUp 夹具的结论；归不到用例上的记录原样留着。"""
    fixtures = {}
    for ident, record in records.items():
        holder = _FIXTURE.match(ident)
        if holder and holder.group(1).startswith("setUp"):
            fixtures[holder.group(2) + "."] = record
    out, covered = [], set()
    for ident in expected:
        record = records.get(ident)
        if record is None:
            scope = next((s for s in sorted(fixtures, key=len, reverse=True) if ident.startswith(s)), None)
            if scope is None:
                record = {"outcome": "error", "message": "unittest recorded no result for this test"}
            else:
                record = dict(fixtures[scope])
                covered.add(scope)
        out.append((ident, record))
    known = set(expected)
    for ident in sorted(records):
        holder = _FIXTURE.match(ident)
        if ident in known or (holder and holder.group(1).startswith("setUp") and holder.group(2) + "." in covered):
            continue
        out.append((ident, records[ident]))
    return out


def run_ids(ids: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    loader = unittest.TestLoader()
    for requested in ids:
        module = requested.split(".")[0]
        try:
            importlib.import_module(module)
        except ModuleNotFoundError as exc:
            if exc.name == module:
                out.append({"requested": requested, "id": requested, "outcome": "not_found", "message": f"no test module {module}"})
                continue
            out.append({"requested": requested, "id": requested, "outcome": "error", "message": f"ModuleNotFoundError: {exc.name}"})
            continue
        except Exception as exc:  # 测试模块导入时报错，如实记录
            out.append({"requested": requested, "id": requested, "outcome": "error", "message": f"{type(exc).__name__} while importing {module}"})
            continue
        known_errors = len(loader.errors)
        try:
            suite = loader.loadTestsFromName(requested)
        except (AttributeError, ImportError):
            suite = None
        if suite is None or len(loader.errors) > known_errors:  # 较新的 unittest 不抛异常，而是返回一个占位的失败用例
            out.append({"requested": requested, "id": requested, "outcome": "id_not_found", "message": f"module {module} has no such test"})
            continue
        expected = _case_ids(suite)
        recorder = _Recorder()
        suite.run(recorder)
        if not expected and not recorder.records:
            out.append({"requested": requested, "id": requested, "outcome": "id_not_found", "message": "no tests collected"})
        for ident, record in sorted(per_method(expected, recorder.records), key=lambda pair: pair[0]):
            out.append({"requested": requested, "id": ident, **record})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m research.assembly.unittest_probe", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json-out", type=Path, required=True)
    ap.add_argument("--start-dir", default="tests", help="测试目录，加入 sys.path（与 discover -s 相同）")
    ap.add_argument("ids", nargs="+")
    args = ap.parse_args(argv)
    sys.path.insert(0, str(Path(args.start_dir).resolve()))
    results = run_ids(args.ids)
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps({"schema": "pm725.assembly.unittest-probe/v2", "tests": results}, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    args.json_out.write_bytes(text.encode("utf-8"))
    print(f"probed {len(args.ids)} ids -> {len(results)} results")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

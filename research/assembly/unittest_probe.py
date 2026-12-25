"""按编号运行 unittest 用例，逐条写出结果（JSON）。

    python3 -m research.assembly.unittest_probe --json-out OUT.json [--start-dir tests] ID [ID ...]

编号与 `python3 -m unittest discover -s tests` 的写法一致：`模块.类.方法`；只写到类则展开为该类全部用例。
结果是 unittest 自己的结论（ok / skipped / failure / error / expected_failure / unexpected_success），
本文件不做任何判定；测试模块不存在记 `not_found`，模块在而用例不在记 `id_not_found`。退出码恒为 0，结论只看输出文件。
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
import unittest
from pathlib import Path
from typing import Any


class _Recorder(unittest.TestResult):
    def __init__(self) -> None:
        super().__init__()
        self.buffer = True  # 用例自己的打印不混进我们的输出
        self.records: dict[str, dict[str, str]] = {}

    def _put(self, test: Any, outcome: str, message: str = "") -> None:
        ident = test.id() if hasattr(test, "id") else str(test)
        known = self.records.get(ident)
        if known and known["outcome"] in ("failure", "error"):
            return  # 子测试已经记过失败，不让后面的 addSuccess 盖掉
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


def run_ids(ids: list[str]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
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
        recorder = _Recorder()
        suite.run(recorder)
        if not recorder.records:
            out.append({"requested": requested, "id": requested, "outcome": "id_not_found", "message": "no tests collected"})
        for ident in sorted(recorder.records):
            out.append({"requested": requested, "id": ident, **recorder.records[ident]})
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
    text = json.dumps({"schema": "pm725.assembly.unittest-probe/v1", "tests": results}, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    args.json_out.write_bytes(text.encode("utf-8"))
    print(f"probed {len(args.ids)} ids -> {len(results)} results")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

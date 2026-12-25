"""命令行入口（在仓库根目录运行）。全程离线，不调用任何模型，不需要密钥。

    python3 -m research.assembly.cli list
    python3 -m research.assembly.cli run --out-dir <新目录> [--role assembler|rerunner] [--only 步骤 ...]
    python3 -m research.assembly.cli compare --a <总装报告> --b <复跑报告> [--same-binaries] [--out 文件]
    python3 -m research.assembly.cli decide --report <总装报告> --gates <门禁文件> [--rerun-report <复跑报告>] \\
        [--same-binaries] [--decision-date YYYY-MM-DD] [--out-dir 目录]
    python3 -m research.assembly.cli check-catalogue [--tests-dir 目录] [--catalogue 文件] [--json]

退出码：
- `run`：0 全部步骤 passed；1 有步骤 failed；3 没有失败，但有步骤 skipped 或 not_available；2 用法或输入不符合约定，
  或者子进程会从检出之外导入 `research`（`PYTHONPATH`、已安装的同名包等）：这时一步都不执行，也不出报告。
  **0 也只表示命令都执行完且与清单固定值一致，不表示任何数学结论已验证。**
- `compare`：0 全部确定性字段一致（结论 match 或 match_with_gaps，后者会逐条列出缺口）；1 有不一致；2 输入不可用。
- `decide`：0 已给出四个场次的结论（结论本身看输出）；2 输入不可用。对齐在 `decide` 里对两份报告现做，
  不读 `compare --out` 写出的文件。`--decision-date` 默认取本机今天的日期；给了别的日期，结论不会是 go。
- `check-catalogue`：0 门控清单完整；1 不完整（清单外的带门控用例、清单没有声明的门控、
  测试文件里找不到的清单编号、读不了的测试文件，逐条打印），或者没有东西可对：一个测试文件都没有扫描到，
  或清单里有编号所在的测试文件不在扫描的目录里（`NO-TEST-FILE`，多半是 `--tests-dir` 指错了，或清单没跟着删）；
  2 用法错误，或测试目录、清单文件不可用。只静态读测试文件的源码，不执行任何测试，不启动子进程，也不写报告；
  例外清单里对不上的条目只打印，不影响退出码。同一项检查在 `run` 的第 11 步里也做，结果写进报告。
  `--json` 打印的扫描结果里，退出码 0 对应 `complete` 为真、`files_scanned` 大于 0 且 `ids_without_test_file` 为空。
- `list`：0。
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path

from . import compare as compare_mod
from . import decide as decide_mod
from . import gate_scan
from .common import (DEFAULT_GIT_BASE, EXIT_FAILED, EXIT_OK, EXIT_USAGE, REPO_ROOT, AssemblyError, load_json, utf8_console,
                     write_json, write_text)
from .report import exit_code_for, render_markdown, run_all
from .steps import GATED_TESTS, Context, build_steps


def _list(args: argparse.Namespace) -> int:
    for order, step in enumerate(build_steps(), 1):
        print(f"{order:2d}. {step.id}  {step.title}")
        print("      " + (" ".join(step.argv) if step.argv else "(无命令：由前面步骤的输出推出)"))
    return EXIT_OK


def _run(args: argparse.Namespace) -> int:
    out_dir = args.out_dir.resolve()
    if out_dir.exists() and (not out_dir.is_dir() or any(out_dir.iterdir())):
        raise AssemblyError("--out-dir must be a new or empty directory")
    out_dir.mkdir(parents=True, exist_ok=True)
    ctx = Context(repo_root=REPO_ROOT, out_dir=out_dir, git_base=args.git_base, timeout=args.timeout, only=args.only)
    try:
        report = run_all(ctx, role=args.role)
    except ValueError as exc:
        raise AssemblyError(str(exc)) from exc
    write_json(out_dir / "assembly-report.json", report)
    write_text(out_dir / "assembly-report.md", render_markdown(report) + "\n")
    det = report["deterministic"]
    counts = {k: v for k, v in det["totals"]["steps"].items() if k != "not_passed"}
    print(json.dumps({"role": report["role"], "head_sha": det["git"]["head_sha"], "dirty": det["git"]["dirty"],
                      "base_ref": det["git"]["base_ref"], "base_sha": det["git"]["base_sha"], "head_on_base": det["git"]["head_on_base"],
                      "deterministic_sha256": report["deterministic_sha256"], "report_sha256": report["report_sha256"], "steps": counts,
                      "report": "assembly-report.json"}, ensure_ascii=False))
    if det["git"]["head_on_base"] is not True:
        print(f"NOT AN ACCEPTANCE RUN：HEAD 不是 {det['git']['base_ref']} 上的提交（合入前的分支、临时合并，或基线解析不到）。", file=sys.stderr)
    if det["git"]["base_ref"] != DEFAULT_GIT_BASE:
        print(f"NOT AN ACCEPTANCE RUN：--git-base 是 {det['git']['base_ref']}，不是默认的 {DEFAULT_GIT_BASE}；HEAD 是否在 dev 上没有核对。", file=sys.stderr)
    for step in det["totals"]["steps"]["not_passed"]:
        print(f"  {step['status']:13s} {step['id']}  {step['reason_code']}")
    code = exit_code_for(report)
    if code:
        print("NOT ALL PASSED：有步骤失败、被跳过或不可用，逐条原因见 assembly-report.md。", file=sys.stderr)
    return code


def _compare(args: argparse.Namespace) -> int:
    result = compare_mod.compare_reports(load_json(args.a), load_json(args.b), same_binaries=args.same_binaries)
    if args.out:
        write_json(args.out, result)
    print(compare_mod.render_text(result))
    return EXIT_FAILED if result["verdict"] == "mismatch" else EXIT_OK


def _decide(args: argparse.Namespace) -> int:
    rerun = load_json(args.rerun_report) if args.rerun_report else None
    today = datetime.date.today().isoformat()
    result = decide_mod.decide(load_json(args.report), load_json(args.gates), rerun, args.decision_date or today,
                               same_binaries=args.same_binaries, today=today)
    text = decide_mod.render_markdown(result)
    if args.out_dir:
        write_json(args.out_dir / "decision.json", result)
        write_text(args.out_dir / "decision.md", text + "\n")
    print(text)
    return EXIT_OK


def _check_catalogue(args: argparse.Namespace) -> int:
    tests_dir = args.tests_dir or REPO_ROOT / "tests"
    if not tests_dir.is_dir():
        raise AssemblyError(f"--tests-dir is not a directory: {tests_dir}")
    catalogue = load_json(args.catalogue or GATED_TESTS)
    if not isinstance(catalogue, dict) or not isinstance(catalogue.get("tests"), list):
        raise AssemblyError("the catalogue is not a gated-tests document (no 'tests' list)")
    scan = gate_scan.check_catalogue(catalogue, tests_dir)
    print(json.dumps(scan, ensure_ascii=False, indent=1, sort_keys=True) if args.json else gate_scan.render_text(scan, args.tests_dir))
    return EXIT_OK if gate_scan.confirmed_complete(scan) else EXIT_FAILED


def main(argv: list[str] | None = None) -> int:
    utf8_console()
    ap = argparse.ArgumentParser(prog="python3 -m research.assembly.cli", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="按顺序打印步骤与命令，不执行").set_defaults(func=_list)

    r = sub.add_parser("run", help="按清单顺序执行全部步骤，写出报告")
    r.add_argument("--out-dir", type=Path, required=True, help="新的或空的目录；放在仓库之外，否则工作树会变脏")
    r.add_argument("--role", choices=("assembler", "rerunner"), default="assembler")
    r.add_argument("--only", nargs="+", metavar="STEP", default=None, help="只跑这些步骤；这样的报告不能用于判定")
    r.add_argument("--git-base", default=DEFAULT_GIT_BASE,
                   help="KB 校验的基线，也是判断 HEAD 是否在 dev 上的引用（默认 origin/dev）；判定时它解析成的提交必须等于门禁文件确认的 dev SHA。"
                        "只供调试时改：不是默认值的报告判定时算缺项，不是验收运行")
    r.add_argument("--timeout", type=int, default=1800, help="单步秒数上限")
    r.set_defaults(func=_run)

    c = sub.add_parser("compare", help="逐字段对齐两份报告的确定性段")
    c.add_argument("--a", type=Path, required=True, help="总装负责人的 assembly-report.json")
    c.add_argument("--b", type=Path, required=True, help="独立复跑者的 assembly-report.json")
    c.add_argument("--same-binaries", action="store_true", help="双方用的是同一份二进制：把二进制散列也纳入比较")
    c.add_argument("--out", type=Path, default=None, help="把对齐结果写成 JSON，留档用；decide 不读它，自己重新对齐")
    c.set_defaults(func=_compare)

    d = sub.add_parser("decide", help="由报告与门禁文件给出四个场次的 go / conditional / no_go")
    d.add_argument("--report", type=Path, required=True)
    d.add_argument("--gates", type=Path, required=True)
    d.add_argument("--rerun-report", type=Path, default=None, help="独立复跑者的 assembly-report.json；对齐在这里现做")
    d.add_argument("--same-binaries", action="store_true", help="双方用的是同一份二进制：把二进制散列也纳入比较")
    d.add_argument("--decision-date", default=None, help="判定日期 YYYY-MM-DD，默认本机今天；用来检查门禁快照是否过期")
    d.add_argument("--out-dir", type=Path, default=None)
    d.set_defaults(func=_decide)

    k = sub.add_parser("check-catalogue", help="静态核对门控清单是否完整（只读测试源码，不执行测试）")
    k.add_argument("--tests-dir", type=Path, default=None, help="要扫描的测试目录，默认是本检出的 tests/")
    k.add_argument("--catalogue", type=Path, default=None, help="门控清单文件，默认是 research/assembly/gated_tests.json")
    k.add_argument("--json", action="store_true", help="打印完整的扫描结果（JSON），与报告第 11 步 outputs.catalogue_scan 同形")
    k.set_defaults(func=_check_catalogue)

    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except AssemblyError as exc:
        print(f"USAGE ERROR: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        if args.command not in ("compare", "decide", "check-catalogue"):
            raise
        print(f"USAGE ERROR: cannot use the input documents ({type(exc).__name__}: {exc})", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())

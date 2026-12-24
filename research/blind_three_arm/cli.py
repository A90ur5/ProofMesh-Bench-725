"""命令行入口（在仓库根目录运行）。全程离线，不调用任何模型，不需要密钥。

    python3 -m research.blind_three_arm.cli run --out-dir <新目录>

`run` 用仓内合成样例一次跑完 发布 → 三组隔离输入 → 导入三组有序输出 → 冻结 → 评分 → 保管端复算。
真实运行时三组作答发生在 `publish` 与 `freeze` 之间，所以各阶段另有单独的子命令。

退出码：
- 0：通过。
- 1：命令没有开始做事就被挡下。本入口的预检（运行目录或输入文件不存在、输出目录非空、开关搭配不对，
  `error_code` 以 `usage_` 开头），或 pm-blind 工具拒收了输入（母版不合规、时间标签格式不对，`error_code = blind_error`）。
- 2：参数写错（argparse 自己的退出码）。
- 3：本层拒收或完整性未过：任何带检测代码的拒收（`Int3Error`）、被判 `tampered`、复算不一致。
  这里面也包括“文档形状不对”（`malformed_document`）这类读到坏文件的情况；具体原因看 `error_code`。
- 4：只有 `verify` 会给。做了的检查都过了，但没有给冻结时另行留存的回执摘要（`--expected-freeze-sha256`），
  结论只是“目录内自洽”（`conclusion = internally_consistent_only_not_anchored`），不算通过：
  连保管端留存的回执一起被重做的运行，在目录内同样自洽。
  `--expected-freeze-sha256` 有意保持可选（PR #63 把它的预期摘要设成必填）：不给时仍是非零退出、不报通过，
  同时保管人看得到目录内自洽这一步的结果。`verify` 只有一条路给 0：做了的检查都过，而且给了的冻结摘要对上了。

`freeze` 因为某一组的输出没过检查而停下时（退出码 3，什么都没冻结），输出里多一项 `arm_level_rejection`，
写明是哪一组。`freeze --record-arm-rejections` 这时不停下：其余的组照常冻结，这一组作为“被拒收”连同检测代码
记进回执；退出码仍是 3（`error_code = arm_rejected_at_freeze`），输出里照常有回执摘要，另有 `arm_rejections`。
之后的 `score`、`verify` 照常出报告，被拒收的组不判分，退出码同样是 3。

`freeze`、`score`、`verify`、`run` 的输出里有 `int2_validator`（这次用的是哪套 INT-2 结构校验）和
`environment_record(s)`（同一件事写进了运行目录的哪个文件、写成没有）。那几个文件在 `environment/` 下，
随环境而变，不进任何摘要，也没有哪个阶段读它们（见 `envrecord.py`）；`run` 最后算 `tree_sha256`、与仓内样例比对时
同样不打开它们（`sample.tree_manifest` 在求摘要之前就按路径跳过）。

`run` 和 `freeze` 的输出里另有 `int2_validator_stdout_only`，值与 `int2_validator` 相同。这是加环境记录之前的
旧键名，留着是因为 INT-4（#62）的装配步骤读 `run` 输出里的这个键；键名里的“只打印”已不成立（同一个值现在
也写进了环境记录）。新代码读 `int2_validator`；#62 改读新键之后再删旧键。
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

from . import envrecord, int2_binding, pipeline, sample, sim_arms
from .common import ARMS, EXIT_ERROR, EXIT_INTEGRITY, EXIT_NOT_ANCHORED, EXIT_OK, SIMULATION_STATUS, BlindError, Int3Error, read_json
from .freeze import REJECTION_ISSUE


# 旧键名：加环境记录之前 `run` / `freeze` 用它打印校验标签。INT-4（#62）的装配步骤读 `run` 输出里的这个键，
# 所以与新键 `int2_validator` 并排保留、值相同；#62 改读新键之后再删。
LEGACY_VALIDATOR_KEY = "int2_validator_stdout_only"


def _validator_keys() -> dict[str, str]:
    """`run` / `freeze` 输出里的校验标签：新键和旧键各一份，取自同一次查询，值必然相同。"""
    label = envrecord.current_validator()
    return {"int2_validator": label, LEGACY_VALIDATOR_KEY: label}


class UsageError(Exception):
    """预检没过：还没有读写任何运行产物。退出码 1。"""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(f"{code}: {detail}")


def _require_run_dir(path: str) -> Path:
    run_dir = Path(path)
    if not run_dir.is_dir():
        raise UsageError("usage_run_dir_missing", "--run-dir is not an existing directory")
    return run_dir


def _require_file(path: str, option: str) -> Path:
    file = Path(path)
    if not file.is_file():
        raise UsageError("usage_input_file_missing", f"{option} is not an existing file")
    return file


def _require_new_dir(path: str, option: str) -> Path:
    out = Path(path)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise UsageError("usage_out_dir_not_empty", f"{option} must be a new or empty directory")
    return out


def _emit(obj: dict[str, Any]) -> None:
    # 只输出 ASCII，避免 Windows 控制台编码问题；中文内容都在产物文件里。
    print(json.dumps(obj, ensure_ascii=True, indent=2, sort_keys=True))


def _arm_lines(run_dir: Path) -> dict[str, Any]:
    report = read_json(run_dir / "report" / "deidentified_report.json")
    lines = {}
    for arm in ARMS:
        entry = report["arms"][arm]
        lines[arm] = {
            "top1_hits": entry["top1"]["hits"],
            "topk_hits": entry["topk"]["hits"],
            "denominator_fixed": entry["top1"]["denominator_fixed"],
            "top1_outcomes": entry["top1"]["outcomes"],
            "billed_tokens_total": entry["billing"]["billed_tokens_total"],
            "tokens_measurement_status": entry["billing"]["tokens_measurement_status"],
        }
    return lines


def _cmd_run(args: argparse.Namespace) -> int:
    started = time.monotonic()
    _require_new_dir(args.out_dir, "--out-dir")
    if args.run_config:
        _require_file(args.run_config, "--run-config")
    if args.arm_outputs and not Path(args.arm_outputs).is_dir():
        raise UsageError("usage_input_file_missing", "--arm-outputs is not an existing directory")
    if (args.exclude_unqualified or args.run_config) and not (args.simulate or args.arm_outputs):
        # 仓内冻结的三份输出只对得上默认的发布策略与运行配置；改了其中之一必须换输出，否则跑到一半才被拒。
        raise UsageError("usage_needs_simulate", "--exclude-unqualified / --run-config need --simulate or --arm-outputs")
    defaults = not (args.simulate or args.exclude_unqualified or args.run_config or args.arm_outputs or args.now or args.order_seed)
    # INT-2 接口是否还是钉住的那个：在写出任何东西之前先问一次，变了就此停下（int2_interface_drift）。
    int2_binding.real_freeze_module()
    result = sample.run_sample(
        args.out_dir,
        simulate=args.simulate,
        include_unqualified=False if args.exclude_unqualified else None,
        run_config=read_json(Path(args.run_config)) if args.run_config else None,
        arm_outputs_dir=args.arm_outputs,
        now=args.now or sample.SAMPLE_NOW,
        order_seed=args.order_seed or sample.SAMPLE_ORDER_SEED,
    )
    run_dir = Path(args.out_dir)
    manifest = sample.tree_manifest(run_dir)
    ok = result["verify_ok"] and result["scored"]["integrity_ok"]
    _emit(
        {
            "ok": ok,
            "status": SIMULATION_STATUS,
            "note": "frozen rule-simulated outputs; no model was called; numbers are not a capability measurement",
            "release_sha256": result["published"]["release_sha256"],
            "arm_input_sha256": result["published"]["arm_input_sha256"],
            "freeze_receipt_sha256": result["frozen"]["freeze_receipt_sha256"],
            # INT-2（PR #63 @ 353b662）绑定元组的第一项：三份冻结快照的摘要，另行留存用。
            "int2_frozen_sha256": result["frozen"]["int2_frozen_sha256"],
            "int2_pack_sha256": result["frozen"]["int2_pack_sha256"],
            # 用了哪套结构校验（#63 未合入时是本地镜像）；随环境而变。除了打印在这里，三个阶段各自把它写进了
            # environment/<阶段>.json（environment_records 说写在哪、写成没有）。那几个文件不进 tree_sha256，
            # 也没有哪个阶段读它们，下面算清单和比对样例时也不打开；file_count 数的是进了摘要的文件。
            # 旧键 int2_validator_stdout_only 同值并排给出。
            **_validator_keys(),
            "environment_records": result["environment_records"],
            "report_sha256": result["scored"]["report_sha256"],
            "integrity_issues": result["scored"]["integrity_issues"],
            "verify_ok": result["verify_ok"],
            "verify_issues": result["verify_issues"],
            # 复算时给的两个摘要来自本进程里刚做完的发布与冻结（origin 写明了这一点），不是另行留存的。
            "verify_anchored": result["verify_anchored"],
            "verify_conclusion": result["verify_conclusion"],
            "verify_anchor_origin": result["verify_anchor_origin"],
            "arms": _arm_lines(run_dir),
            "tree_sha256": manifest["tree_sha256"],
            "file_count": manifest["file_count"],
            # 只有全默认参数的运行才与仓内样例比对；改了参数就不比（null）。
            "matches_committed_sample": (not sample.compare_with_expected(run_dir)) if defaults else None,
            "elapsed_ms_stdout_only": int((time.monotonic() - started) * 1000),
        }
    )
    return EXIT_OK if ok else EXIT_INTEGRITY


def _cmd_publish(args: argparse.Namespace) -> int:
    _require_new_dir(args.run_dir, "--run-dir")
    result = pipeline.publish_phase(
        args.run_dir,
        master=read_json(_require_file(args.master, "--master")),
        run_config=read_json(_require_file(args.run_config, "--run-config")),
        include_unqualified=args.include_unqualified,
        now=args.now,
        order_seed=args.order_seed,
        demo=args.demo,
    )
    _emit(result)
    return EXIT_OK


def _cmd_simulate(args: argparse.Namespace) -> int:
    run_dir = _require_run_dir(args.run_dir)
    for arm in ARMS:  # 非合成发布由 simulate_arm 自己拒绝（simulation_forbidden）
        sim_arms.simulate_arm(run_dir / "arms" / arm / "input", arm, run_dir / "arms" / arm / "output")
    _emit({"status": SIMULATION_STATUS, "arms": list(ARMS)})
    return EXIT_OK


def _cmd_freeze(args: argparse.Namespace) -> int:
    _require_run_dir(args.run_dir)
    int2_binding.real_freeze_module()  # 接口变了就在写出任何东西之前停下
    result = pipeline.freeze_phase(
        args.run_dir,
        now=args.now,
        expected_release_sha256=args.expected_release_sha256,
        record_arm_rejections=args.record_arm_rejections,
    )
    if result["arm_rejections"]:
        # 冻结写成了，但有一组（或几组）是作为“被拒收”记进回执的：不算通过，退出码与拒收相同。
        _emit({**result, **_validator_keys(), "ok": False, "error_code": REJECTION_ISSUE})
        return EXIT_INTEGRITY
    _emit({**result, **_validator_keys()})
    return EXIT_OK


def _cmd_score(args: argparse.Namespace) -> int:
    _require_run_dir(args.run_dir)
    result = pipeline.score_phase(args.run_dir, expected_freeze_sha256=args.expected_freeze_sha256)
    _emit({**result, "int2_validator": envrecord.current_validator()})
    return EXIT_OK if result["integrity_ok"] else EXIT_INTEGRITY


def _cmd_verify(args: argparse.Namespace) -> int:
    _require_run_dir(args.run_dir)
    report = pipeline.verify_phase(
        args.run_dir,
        expected_freeze_sha256=args.expected_freeze_sha256,
        expected_release_sha256=args.expected_release_sha256,
        custody_only=args.custody_only,
        write=not args.no_write,
    )
    keys = ("ok", "anchored", "conclusion", "anchors", "scope", "checks", "checks_executed", "checks_skipped", "issues", "recomputed",
            "environment_record")
    _emit({**{k: report[k] for k in keys}, "int2_validator": envrecord.current_validator()})
    return verify_exit_code(report)


def verify_exit_code(report: dict[str, Any]) -> int:
    """`verify` 的退出码。给 0 的路只有一条：做了的检查都过（`ok`），而且对着调用方给的冻结摘要核对上了（`anchored`）。

    `anchored` 只在给了 `--expected-freeze-sha256` 且它等于留存回执的摘要时为真（`pipeline.anchor_state`）；
    没给就是 `not_supplied`，最好的结果是 4。这个参数有意不设成必填（PR #63 的做法是必填）：
    不给时仍是非零退出、不报通过，同时保管人看得到目录内自洽这一步的结果，并被明白告知它没有锚。
    """
    if report["ok"] is not True:
        return EXIT_INTEGRITY
    return EXIT_OK if report["anchored"] is True else EXIT_NOT_ANCHORED


def _cmd_refresh_sample(args: argparse.Namespace) -> int:
    _emit(sample.refresh_sample())
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python3 -m research.blind_three_arm.cli", description="INT-3：#56 盲测包与 #47 三组运行回执的适配")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("run", help="合成样例一条命令跑完全流程（发布→隔离输入→导入→冻结→评分→复算）")
    s.add_argument("--out-dir", required=True, help="新的或空的运行目录")
    s.add_argument("--simulate", action="store_true", help="不导入仓内冻结输出，改由规则模拟臂读各自输入现场生成")
    s.add_argument("--exclude-unqualified", action="store_true", help="发布策略改为不含未定题（需配合 --simulate 或 --arm-outputs）")
    s.add_argument("--run-config", default=None, help="另一份运行配置（需配合 --simulate 或 --arm-outputs）")
    s.add_argument("--arm-outputs", default=None, help="三组输出目录 <dir>/<组>/arm_output.json（默认用仓内样例）")
    s.add_argument("--now", default=None, help="时间标签 ISO UTC；默认用样例的固定值")
    s.add_argument("--order-seed", default=None, help="64 位十六进制顺序种子；默认用样例的固定值")
    s.set_defaults(func=_cmd_run)

    s = sub.add_parser("publish", help="保管端：封存、承诺、按发布策略发布并生成三份隔离输入")
    s.add_argument("--run-dir", required=True)
    s.add_argument("--master", required=True)
    s.add_argument("--run-config", required=True)
    s.add_argument("--include-unqualified", action="store_true", help="发布策略：是否含未定题（pm-blind 的同名开关）")
    s.add_argument("--now", default=None)
    s.add_argument("--order-seed", default=None)
    s.add_argument("--demo", action="store_true", help="仅合成题集：用演示盐与演示匿名密钥（可复现、不保密）")
    s.set_defaults(func=_cmd_publish)

    s = sub.add_parser("simulate", help="仅合成发布：让规则模拟臂读 arms/<组>/input 写 arms/<组>/output")
    s.add_argument("--run-dir", required=True)
    s.set_defaults(func=_cmd_simulate)

    s = sub.add_parser("freeze", help="评测方：检查隔离、校验三组输出与预算，冻结并把回执交存保管端")
    s.add_argument("--run-dir", required=True)
    s.add_argument("--now", default=None)
    s.add_argument("--expected-release-sha256", default=None, help="保管端另行告知的发布摘要")
    s.add_argument(
        "--record-arm-rejections",
        action="store_true",
        help="一组的输出没过冻结前的检查时不整次停下：照常冻结其余的组，把这一组作为“被拒收”连同检测代码记进回执（退出码 3）",
    )
    s.set_defaults(func=_cmd_freeze)

    s = sub.add_parser("score", help="保管端：按留存的冻结回执核对后，用 pm-blind 逐名次评分并出两份报告")
    s.add_argument("--run-dir", required=True)
    s.add_argument("--expected-freeze-sha256", default=None, help="冻结时另行留存的回执摘要；给了而对不上就不评分")
    s.set_defaults(func=_cmd_score)

    s = sub.add_parser("verify", help="保管端独立复算：只用 custodian/ 与 frozen/ 重建全部摘要与评分并比对")
    s.add_argument("--run-dir", required=True)
    s.add_argument("--expected-freeze-sha256", default=None, help="冻结时另行留存的回执摘要；不给时最好的结果是退出码 4（只是目录内自洽）")
    s.add_argument("--expected-release-sha256", default=None, help="发布时另行留存的发布摘要")
    s.add_argument("--custody-only", action="store_true", help="不核对 public/ 与 arms/（它们可以已不存在）；report/ 仍要在，它是比对对象")
    s.add_argument("--no-write", action="store_true", help="只输出结果，不写复算报告文件和环境记录（custody-only 的结果另写 *_custody_only.json）")
    s.set_defaults(func=_cmd_verify)

    s = sub.add_parser("refresh-sample", help="维护用：重新生成仓内样例的冻结输出与预期产物")
    s.set_defaults(func=_cmd_refresh_sample)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except UsageError as exc:
        _emit({"ok": False, "error_code": exc.code, "error": str(exc)})
        return EXIT_ERROR
    except Int3Error as exc:
        doc: dict[str, Any] = {"ok": False, "error_code": exc.code, "error": str(exc)}
        arms = getattr(exc, "rejectable_arms", None)
        if arms:
            # `freeze` 因为某一组（或跨组检查点名的两组）的输出而停下：什么都没有冻结。
            # 要把其余的组做完，不要去改这一组的输出，改用下面的开关把它的拒收记进回执。
            doc["arm_level_rejection"] = {"arms": list(arms), "nothing_frozen": True, "record_with": "freeze --record-arm-rejections"}
        _emit(doc)
        return EXIT_INTEGRITY
    except BlindError as exc:
        _emit({"ok": False, "error_code": "blind_error", "error": str(exc)})
        return EXIT_ERROR
    except UnicodeError as exc:
        _emit({"ok": False, "error_code": "malformed_document", "error": f"{exc.__class__.__name__}: text that cannot be encoded as UTF-8"})
        return EXIT_INTEGRITY
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        # 阶段函数已把这类错误转成 malformed_document；这里兜住阶段之外（例如汇总打印）读到坏文档的情况。
        _emit({"ok": False, "error_code": "malformed_document", "error": f"{exc.__class__.__name__}: {exc}"})
        return EXIT_INTEGRITY


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

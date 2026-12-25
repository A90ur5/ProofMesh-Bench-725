"""仓内合成样例：固定参数、整棵运行目录的摘要清单，以及刷新样例文件的维护入口。

样例只用 `benchmarks/blind/examples/synthetic/master.json`（#56 的 10 道合成题）和规则模拟臂的冻结输出。
固定的时间标签、顺序种子、演示盐和演示匿名密钥都是公开值，只为逐字节复现；它们不保密，也不能用于非合成题集。
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any

from . import envrecord, pipeline, sim_arms
from .common import ARMS, SIMULATION_STATUS, digest_obj, dump_json, read_bytes, read_json, sha256_hex, tree_files, write_bytes

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parents[1]
SAMPLE_DIR = PACKAGE_DIR / "sample"
SAMPLE_MASTER = REPO_ROOT / "benchmarks" / "blind" / "examples" / "synthetic" / "master.json"
SAMPLE_RUN_CONFIG = SAMPLE_DIR / "run_config.json"
SAMPLE_ARM_OUTPUTS = SAMPLE_DIR / "arm_outputs"
SAMPLE_EXPECTED = SAMPLE_DIR / "expected"
SAMPLE_NOW = "2026-12-23T00:00:00Z"  # 固定标签，不是墙上时间
SAMPLE_ORDER_SEED = sha256_hex(b"pm-int3-sample-order-seed/v1")
SAMPLE_INCLUDE_UNQUALIFIED = True
# 随仓提交、可直接打开看的文件；其余文件只在清单里留摘要。
EXPECTED_COPIES = (
    "public/arm_pack.json",
    "public/release.json",
    "public/run_config.json",
    "frozen/freeze_receipt.json",
    "frozen/int2/A.json",
    "frozen/int2/B.json",
    "frozen/int2/C.json",
    "frozen/int2/pack.json",
    "report/deidentified_report.json",
    "report/verify_summary.json",
    "custodian/custody_record.json",
    "custodian/custodian_report.json",
    "custodian/verify_report.json",
)


def tree_manifest(run_dir: Path) -> dict[str, Any]:
    """运行目录的摘要清单。环境记录（`envrecord.ENVIRONMENT_FILES` 列出的那几个确切路径）不进清单，也不进 `tree_sha256`：

    它们记的是这一次运行里 INT-2 结构校验的标签和实际调用次数，是自报的、没有摘要保护的记录，不是输入的函数
    （`envrecord.py`）；#63 合入之前它还随“有没有那个包”而变，那时放进来样例就不能在合入前后都逐字节复现。
    清单里的 `not_in_tree_sha256` 写明了排除的是哪几个路径和原因。排除按路径逐个比，`environment/` 下别的文件照样进清单。
    `file_count` 数的是进了摘要的文件。

    这几个路径是在求摘要之前跳过的，不是算完再丢：这一步不打开它们，也不顺着符号链接去查另一头；
    它们是普通文件、符号链接（另一头在不在、查不查得到都一样）还是读不了的文件，都不影响清单
    （`run` 汇总时的这一步和样例比对 `compare_with_expected` 都是这样，有测试守着）。
    跳过的只是这几个确切的路径：`environment` 本身若被换成符号链接，和树里别的符号链接一样拒收（`symlink_rejected`）；
    某个路径被换成目录时，目录里的文件照样进清单。
    """
    files = tree_files(run_dir, skip=envrecord.ENVIRONMENT_FILES)
    return {
        "schema": "pm-int3/sample-tree/v1",
        "status": SIMULATION_STATUS,
        "file_count": len(files),
        "files": files,
        "tree_sha256": digest_obj(files),
        "not_in_tree_sha256": {"paths": list(envrecord.ENVIRONMENT_FILES), "reason": envrecord.EXCLUSION_REASON},
    }


def run_sample(out_dir: str | Path, *, simulate: bool = False, include_unqualified: bool | None = None,
               run_config: dict[str, Any] | None = None, arm_outputs_dir: str | Path | None = None,
               master: dict[str, Any] | None = None, now: str = SAMPLE_NOW, order_seed: str = SAMPLE_ORDER_SEED) -> dict[str, Any]:
    """一条命令的实现。默认参数下的产物与 `sample/expected/` 逐字节相同。

    `simulate=True` 时不导入仓内冻结的输出，而是让规则模拟臂读各自的输入目录现场生成
    （改了发布策略或运行配置时，仓内那三份输出对不上新的发布，要用这个开关）。
    """
    out = Path(out_dir)
    master = master if master is not None else read_json(SAMPLE_MASTER)
    run_config = run_config if run_config is not None else read_json(SAMPLE_RUN_CONFIG)
    policy_flag = SAMPLE_INCLUDE_UNQUALIFIED if include_unqualified is None else include_unqualified
    if not simulate:
        return pipeline.run_all(
            out, master=master, run_config=run_config, arm_outputs_dir=arm_outputs_dir or SAMPLE_ARM_OUTPUTS,
            include_unqualified=policy_flag, now=now, order_seed=order_seed,
        )
    with tempfile.TemporaryDirectory() as tmp:
        staging = Path(tmp) / "published"
        published = pipeline.publish_phase(
            staging, master=master, run_config=run_config, include_unqualified=policy_flag, now=now, order_seed=order_seed, demo=True
        )
        del published
        generated = Path(tmp) / "arm_outputs"
        for arm in ARMS:
            sim_arms.simulate_arm(staging / "arms" / arm / "input", arm, generated / arm)
        return pipeline.run_all(
            out, master=master, run_config=run_config, arm_outputs_dir=generated,
            include_unqualified=policy_flag, now=now, order_seed=order_seed,
        )


def compare_with_expected(run_dir: Path) -> list[str]:
    """一次默认参数的运行与仓内样例的差异（空列表 = 逐字节一致）。"""
    want = read_json(SAMPLE_EXPECTED / "tree_manifest.json")
    got = tree_manifest(run_dir)
    diffs = [f"missing: {rel}" for rel in sorted(set(want["files"]) - set(got["files"]))]
    diffs += [f"unexpected: {rel}" for rel in sorted(set(got["files"]) - set(want["files"]))]
    diffs += [f"changed: {rel}" for rel in sorted(want["files"]) if rel in got["files"] and got["files"][rel] != want["files"][rel]]
    for rel in EXPECTED_COPIES:
        if read_bytes(SAMPLE_EXPECTED / rel) != read_bytes(run_dir / rel):
            diffs.append(f"committed copy differs: {rel}")
    return diffs


def refresh_sample() -> dict[str, Any]:
    """维护用：重新生成 `sample/arm_outputs/` 与 `sample/expected/`（合成数据，可入库）。"""
    with tempfile.TemporaryDirectory() as tmp:
        staging = Path(tmp) / "published"
        pipeline.publish_phase(
            staging, master=read_json(SAMPLE_MASTER), run_config=read_json(SAMPLE_RUN_CONFIG),
            include_unqualified=SAMPLE_INCLUDE_UNQUALIFIED, now=SAMPLE_NOW, order_seed=SAMPLE_ORDER_SEED, demo=True,
        )
        if SAMPLE_ARM_OUTPUTS.exists():
            shutil.rmtree(SAMPLE_ARM_OUTPUTS)
        for arm in ARMS:
            sim_arms.simulate_arm(staging / "arms" / arm / "input", arm, SAMPLE_ARM_OUTPUTS / arm)
        run_dir = Path(tmp) / "run"
        result = run_sample(run_dir)
        if SAMPLE_EXPECTED.exists():
            shutil.rmtree(SAMPLE_EXPECTED)
        manifest = tree_manifest(run_dir)
        dump_json(SAMPLE_EXPECTED / "tree_manifest.json", manifest)
        for rel in EXPECTED_COPIES:
            write_bytes(SAMPLE_EXPECTED / rel, read_bytes(run_dir / rel))
        return {"tree_sha256": manifest["tree_sha256"], "file_count": manifest["file_count"], "verify_ok": result["verify_ok"]}

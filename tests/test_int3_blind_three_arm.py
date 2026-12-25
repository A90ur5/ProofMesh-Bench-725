"""#61（INT-3）：#56 盲测包与 #47 三组运行回执的适配层。

全部离线、仅标准库，不需要 Lean 或 Rust 二进制，CI 里全量执行。用到的题目只有 #56 的 10 道合成题，
三组输出是规则模拟臂的冻结输出（`synthetic_offline_only`），不是任何模型的作答。

篡改类用例里的“重锁”指：攻击者把自己够得着的摘要全部重算一遍（公开目录、三组输入输出、
评测方的冻结回执），只有保管端目录和另行留存的摘要够不着。
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from benchmarks.blind.blindlib import publish as blind_publish  # noqa: E402
from benchmarks.blind.blindlib.validate import validate_instance  # noqa: E402
from research.blind_three_arm import arm_io, billing, custody, envrecord, int2_binding, int2_standin, pipeline, runconfig, sample, scoring, sim_arms  # noqa: E402
from research.blind_three_arm import freeze as freeze_mod  # noqa: E402
from research.blind_three_arm.common import (  # noqa: E402
    ARMS,
    SIMULATION_STATUS,
    Int3Error,
    digest_obj,
    dump_json,
    issue_code,
    read_json,
    tree_files,
    with_digest,
)
from research.ranked_replay import freeze as ranked_freeze  # noqa: E402  （INT-2 的真实模块：测试直接拿它对照；被测的包只经 int2_binding 用它）
from research.three_arm_replay import CONFIG as THREE_ARM_CONFIG  # noqa: E402

NOW = sample.SAMPLE_NOW
SEED = sample.SAMPLE_ORDER_SEED


def _master() -> dict:
    return read_json(sample.SAMPLE_MASTER)


def _config() -> dict:
    return read_json(sample.SAMPLE_RUN_CONFIG)


def _edit(path: Path, fn) -> None:
    doc = read_json(path)
    fn(doc)
    dump_json(path, doc)


def _simulate(run: Path) -> None:
    for arm in ARMS:
        out = run / "arms" / arm / "output"
        if out.exists():
            shutil.rmtree(out)
        sim_arms.simulate_arm(run / "arms" / arm / "input", arm, out)


def _publish(run: Path, **kwargs) -> dict:
    params = {"master": _master(), "run_config": _config(), "include_unqualified": True, "now": NOW, "order_seed": SEED, "demo": True}
    params.update(kwargs)
    return pipeline.publish_phase(run, **params)


def _publish_without_leak_gate(run: Path, master: dict) -> None:
    """按 `publish_phase` 的落盘布局手工写出一次发布，但跳过发布前的泄漏检查（模拟旧工具或手工拼目录）。"""
    bundle, commitment = custody.seal_master(master, now=NOW, order_seed=SEED, deterministic_salts=True)
    key = custody.demo_anon_key(bundle["set_id"])
    policy = custody.release_policy(True)
    pub = custody.derive_publication(bundle, commitment, policy=policy, run_config=_config(), anon_key=key, key_kind="demo_deterministic")
    custodian = run / "custodian"
    dump_json(custodian / "sealed_bundle.json", bundle)
    dump_json(custodian / "commitment.json", commitment)
    dump_json(custodian / "public_pack.json", pub["pack"])
    dump_json(custodian / "anon_key.json", {"schema": "pm-int3/anon-key/v1", "key_kind": "demo_deterministic", "anon_key": key, "note": "test"})
    dump_json(custodian / "anon_map.json", pub["anon_map"])
    dump_json(custodian / "release_policy.json", policy)
    dump_json(custodian / "run_config.json", _config())
    dump_json(custodian / "custody_record.json", pub["custody_record"])
    for base in [run / "public", *(run / "arms" / arm / "input" for arm in ARMS)]:
        for name, data in pub["public_bytes"].items():
            base.mkdir(parents=True, exist_ok=True)
            (base / name).write_bytes(data)
    for arm in ARMS:
        (run / "arms" / arm / "output").mkdir(parents=True, exist_ok=True)


def _output(run: Path, arm: str, where: str = "arms") -> Path:
    if where == "arms":
        return run / "arms" / arm / "output" / "arm_output.json"
    return run / "frozen" / "arms" / arm / "arm_output.json"


def _relock_public(run: Path, *, mutate_pack=None, mutate_config=None) -> None:
    """攻击者改 `public/` 与三份输入，重算摘要，再让三组重新作答（输出里回显的摘要也随之更新）。"""
    public = run / "public"
    pack, config, release = (read_json(public / n) for n in ("arm_pack.json", "run_config.json", "release.json"))
    if mutate_pack:
        mutate_pack(pack)
    if mutate_config:
        mutate_config(config)
    pack = with_digest(pack, "arm_pack_sha256")
    config_sha = runconfig.run_config_digest(config)
    release["arm_pack_sha256"] = pack["arm_pack_sha256"]
    release["question_count"] = len(pack["items"])
    release["run_config_sha256"] = config_sha
    release["arms"] = {
        arm: {"cache_namespace": runconfig.cache_namespace(config_sha, arm), "model_version_sha256": runconfig.model_version_digest(config, arm)}
        for arm in ARMS
    }
    release = with_digest(release, "release_sha256")
    for base in [public, *(run / "arms" / arm / "input" for arm in ARMS)]:
        dump_json(base / "arm_pack.json", pack)
        dump_json(base / "run_config.json", config)
        dump_json(base / "release.json", release)
    _simulate(run)


def _relock_frozen_receipt(run: Path) -> dict:
    """攻击者按冻结目录里现存的输出，把评测方那份冻结回执整份重算（保管端留存的副本够不着）。"""
    public = run / "public"
    release, config = read_json(public / "release.json"), read_json(public / "run_config.json")
    old = read_json(run / "frozen" / "freeze_receipt.json")
    pack_view = int2_binding.build_pack_view(read_json(public / "arm_pack.json"), config, release)
    freezes = {}
    for arm in ARMS:
        root = run / "frozen" / "arms" / arm
        freezes[arm], snapshot = freeze_mod.build_arm_freeze(
            read_json(root / "arm_output.json"), run_config=config, release=release, output_files=tree_files(root), pack_view=pack_view
        )
        dump_json(run / "frozen" / "int2" / f"{arm}.json", snapshot)
    receipt = freeze_mod.build_receipt(freezes, frozen_at=old["frozen_at"], release=release)
    dump_json(run / "frozen" / "freeze_receipt.json", receipt)
    return receipt


def _freeze_without_isolation_checks(run: Path) -> dict:
    """一个不做隔离检查的评测方（旧工具或有意跳过）：照现存输出冻结，并把自洽的回执交存保管端。"""
    release, config = read_json(run / "public" / "release.json"), read_json(run / "public" / "run_config.json")
    pack_view = int2_binding.build_pack_view(read_json(run / "public" / "arm_pack.json"), config, release)
    dump_json(run / "frozen" / "int2" / pipeline.INT2_PACK_FILE, pack_view)
    freezes = {}
    for arm in ARMS:
        source = run / "arms" / arm / "output"
        files = tree_files(source)
        for rel in files:
            target = run / "frozen" / "arms" / arm / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((source / rel).read_bytes())
        freezes[arm], snapshot = freeze_mod.build_arm_freeze(
            read_json(source / "arm_output.json"), run_config=config, release=release, output_files=files, pack_view=pack_view
        )
        dump_json(run / "frozen" / "int2" / f"{arm}.json", snapshot)
    receipt = freeze_mod.build_receipt(freezes, frozen_at=NOW, release=release)
    dump_json(run / "frozen" / "freeze_receipt.json", receipt)
    dump_json(run / "custodian" / "freeze_receipt.json", receipt)
    return receipt


def _codes(issues: list[str]) -> set[str]:
    return {issue_code(i) for i in issues}


def _ranked_replay_modules() -> list[str]:
    return [name for name in sys.modules if name == "research.ranked_replay" or name.startswith("research.ranked_replay.")]


@contextlib.contextmanager
def _extra_research_root(root: Path):
    """把 `root` 放到 `sys.path` 最前面：`root/research/` 成为命名空间包 `research` 的第一段。

    用来在临时目录里摆出“只剩 `__pycache__` 的残留目录”或“`freeze` 模块改了名、导入不了、接口变了的
    `research/ranked_replay/`”（带 `__init__.py` 的目录排在前面时，导入系统取它而不取仓里的真包），
    不往仓库里写任何东西。退出时把 `sys.modules` 和 `research.ranked_replay` 这个属性恢复原样。
    """
    import importlib

    import research

    saved = {name: sys.modules.pop(name) for name in _ranked_replay_modules()}
    had_attr = "ranked_replay" in vars(research)
    saved_attr = vars(research).get("ranked_replay")
    sys.path.insert(0, str(root))
    importlib.invalidate_caches()
    try:
        yield
    finally:
        sys.path.remove(str(root))
        for name in _ranked_replay_modules():
            del sys.modules[name]
        sys.modules.update(saved)
        if had_attr:
            research.ranked_replay = saved_attr
        elif "ranked_replay" in vars(research):
            del research.ranked_replay
        importlib.invalidate_caches()


def _fake_ranked_replay(schema: str = ranked_freeze.SCHEMA, validate=ranked_freeze.validate, *, freeze_ranked=None, without: tuple = ()) -> dict:
    """一份放进 `sys.modules` 的替身 `research.ranked_replay`，用来摆出“INT-2 的接口变了”的各种样子。

    不给参数时，它的三个名字都转给仓里真实的 `freeze`：模块对象换了，规则没变。
    给了 `validate` 而没给 `freeze_ranked` 时，`freeze_ranked` 用真实的组装函数，再过一遍给定的 `validate`。
    `without` 列出要从替身里去掉的名字。
    """
    import types

    package = types.ModuleType("research.ranked_replay")
    package.__path__ = []
    module = types.ModuleType("research.ranked_replay.freeze")
    module.SCHEMA = schema
    module.validate = validate

    def default_freeze_ranked(pack, rows, **kw):
        snapshot = ranked_freeze.freeze_ranked(pack, rows, **kw)
        validate(pack, snapshot)
        return snapshot

    module.freeze_ranked = freeze_ranked or default_freeze_ranked
    for name in without:
        delattr(module, name)
    package.freeze = module
    return {"research.ranked_replay": package, "research.ranked_replay.freeze": module}


def _environment_records(run: Path) -> dict:
    """运行目录里现有的环境记录：`{阶段: 文档}`。"""
    return {path.stem: read_json(path) for path in sorted((run / envrecord.ENVIRONMENT_DIR).glob("*.json"))}


@contextlib.contextmanager
def _spy_on_reads():
    """探针：这段代码运行期间，被打开来读的每个路径（绝对路径）依次记进给出的列表。写入不记。

    盖住 `Path.open` / `Path.read_bytes` / `Path.read_text` 和内建的 `open`（`io.open` 是同一个函数）。
    """
    import builtins
    from unittest import mock

    read_paths: list[str] = []
    originals = {"open": Path.open, "read_bytes": Path.read_bytes, "read_text": Path.read_text, "plain": builtins.open}

    def note(target, mode="r") -> None:
        if isinstance(target, (str, os.PathLike)) and not set(str(mode)) & set("wax+"):
            read_paths.append(os.path.abspath(target))

    def path_open(path, mode="r", *args, **kwargs):
        note(path, mode)
        return originals["open"](path, mode, *args, **kwargs)

    def path_read_bytes(path, *args, **kwargs):
        note(path)
        return originals["read_bytes"](path, *args, **kwargs)

    def path_read_text(path, *args, **kwargs):
        note(path)
        return originals["read_text"](path, *args, **kwargs)

    def plain_open(file, mode="r", *args, **kwargs):
        note(file, mode)
        return originals["plain"](file, mode, *args, **kwargs)

    with mock.patch.object(Path, "open", path_open), mock.patch.object(Path, "read_bytes", path_read_bytes), \
            mock.patch.object(Path, "read_text", path_read_text), mock.patch.object(builtins, "open", plain_open), \
            mock.patch.object(io, "open", plain_open):
        yield read_paths


def _under(root: Path, paths: list[str]) -> list[str]:
    """`paths` 里落在 `root` 之内（含 `root` 本身）的那些。"""
    top = os.path.abspath(root)
    return [p for p in paths if p == top or p.startswith(top + os.sep)]


def _held_tuple_verdicts(case: unittest.TestCase, custodian_report: dict) -> dict:
    """保管端报告里每个挂了元组的判定：`{(组, 元组): (判定, 细节)}`。顺带核对元组与状态字段总是成对出现。"""
    out = {}
    for arm in ARMS:
        for entry in custodian_report["arms"][arm]["ranks"].values():
            for verdict in entry["verdicts"].values():
                ref, state = verdict["int2_candidate"], verdict["int2_candidate_state"]
                case.assertEqual(ref is not None, state == int2_binding.CANDIDATE_ANCHORED, verdict)
                if ref is not None:
                    key = (arm, json.dumps(ref, sort_keys=True))
                    case.assertNotIn(key, out)  # 一个元组只挂一条判定
                    out[key] = (verdict["verdict"], verdict["detail"])
    return out


def _write_ascii_json(path: Path, doc) -> None:
    """按 `\\uXXXX` 转义写盘：孤立代理项只有这样才写得进文件（它是合法 JSON，但编不成 UTF-8）。"""
    path.write_text(json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=True) + "\n", encoding="ascii")


def _report(run: Path) -> dict:
    return read_json(run / "report" / "deidentified_report.json")


def _rebuild_answers(rows_by_arm: dict, run: Path) -> dict:
    """复核时用来还原答案的拼法：一份报告的逐题行里只要读得出“第几名是对的”，就把那一组冻结输出里那个名次的候选当作答案。

    `rows_by_arm[组][匿名题号]` 是报告里一组一题的行。三种写法都认：`first_correct_rank`、
    `int2_first_correct.candidate_rank`、`top1 == "hit"`（第 1 名）。返回 `{匿名题号: 候选}`。
    """
    rebuilt: dict = {}
    for arm, rows in rows_by_arm.items():
        candidates = {it["anon_id"]: it["candidates"] for it in read_json(_output(run, arm, "frozen"))["items"]}
        for anon, row in rows.items():
            rank = row.get("first_correct_rank")
            if rank is None and isinstance(row.get("int2_first_correct"), dict):
                rank = row["int2_first_correct"].get("candidate_rank")
            if rank is None and row.get("top1") == "hit":
                rank = 1
            if isinstance(rank, int) and 1 <= rank <= len(candidates[anon]):
                rebuilt.setdefault(anon, candidates[anon][rank - 1])
    return rebuilt


def _custodian_rows(run: Path, arm: str) -> dict:
    """保管端报告里一组的逐题行（对错类别、原因、首个正确名次、计费），按匿名题号索引。脱敏报告里没有这些。"""
    return {row["anon_id"]: row for row in read_json(run / "custodian" / "custodian_report.json")["arms"][arm]["items"]}


class _Staged(unittest.TestCase):
    """每个测试类共用三份基线目录（已发布并作答 / 已冻结 / 已评分），各用例复制后再改。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls._base = tempfile.TemporaryDirectory()
        base = Path(cls._base.name)
        cls.staged, cls.frozen, cls.scored = base / "staged", base / "frozen", base / "scored"
        cls.published = _publish(cls.staged)
        _simulate(cls.staged)
        shutil.copytree(cls.staged, cls.frozen)
        cls.freeze_result = pipeline.freeze_phase(cls.frozen, now=NOW, expected_release_sha256=cls.published["release_sha256"])
        shutil.copytree(cls.frozen, cls.scored)
        cls.score_result = pipeline.score_phase(cls.scored)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._base.cleanup()

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def copy(self, stage: str) -> Path:
        dst = self.tmp / f"{stage}-{len(list(self.tmp.iterdir()))}"
        shutil.copytree(getattr(self, stage), dst)
        return dst

    def assertCode(self, code: str, fn, *args, **kwargs) -> Int3Error:
        with self.assertRaises(Int3Error) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(ctx.exception.code, code, str(ctx.exception))
        return ctx.exception

    def anon_of(self, run: Path, item_id: str) -> str:
        pairs = read_json(run / "custodian" / "anon_map.json")["pairs"]
        return next(p["anon_id"] for p in pairs if p["item_id"] == item_id)

    def item_row(self, run: Path, arm: str, item_id: str) -> dict:
        """一组一题的完整行，取自保管端报告（逐题的对错与名次不进脱敏报告）。"""
        return _custodian_rows(run, arm)[self.anon_of(run, item_id)]

    def public_row(self, run: Path, arm: str, item_id: str) -> dict:
        """脱敏报告里一组一题的行：只有该组自报的状态与用量。"""
        anon = self.anon_of(run, item_id)
        return next(it["arms"][arm] for it in _report(run)["items"] if it["anon_id"] == anon)


class TestSampleAndRerun(_Staged):
    """验收 3：一条复跑命令、样例包、脱敏三组报告；冻结模拟输出不被说成真实结果。"""

    def test_one_command_reproduces_the_committed_sample(self):
        run = self.tmp / "run"
        result = sample.run_sample(run)
        self.assertTrue(result["verify_ok"], result["verify_issues"])
        self.assertTrue(result["scored"]["integrity_ok"])
        self.assertEqual(sample.compare_with_expected(run), [])
        manifest = read_json(sample.SAMPLE_EXPECTED / "tree_manifest.json")
        self.assertEqual(sample.tree_manifest(run), manifest)
        self.assertEqual(manifest["status"], SIMULATION_STATUS)

    def test_two_runs_give_identical_digests_regardless_of_key_order(self):
        first, second = self.tmp / "a", self.tmp / "b"
        sample.run_sample(first)
        reordered = dict(reversed(list(_config().items())))
        reordered["arms"] = dict(reversed(list(reordered["arms"].items())))
        sample.run_sample(second, run_config=reordered)
        self.assertEqual(tree_files(first), tree_files(second))
        self.assertEqual(self.score_result["report_sha256"], _report(first)["report_sha256"])

    def test_committed_arm_outputs_come_from_the_arm_input_alone(self):
        # 把一组的输入目录单独拷到别处，模拟臂只读这个目录，产物必须与仓内冻结输出逐字节相同。
        for arm in ARMS:
            lonely = self.tmp / f"only-input-{arm}"
            shutil.copytree(self.staged / "arms" / arm / "input", lonely / "input")
            sim_arms.simulate_arm(lonely / "input", arm, lonely / "output")
            self.assertEqual(tree_files(lonely / "output"), tree_files(sample.SAMPLE_ARM_OUTPUTS / arm), arm)

    def test_cli_run_and_verify_exit_codes(self):
        run = self.tmp / "cli-run"
        cmd = [sys.executable, "-m", "research.blind_three_arm.cli"]
        done = subprocess.run([*cmd, "run", "--out-dir", str(run)], cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        summary = json.loads(done.stdout)
        self.assertTrue(summary["ok"] and summary["matches_committed_sample"])
        self.assertEqual(summary["status"], SIMULATION_STATUS)
        self.assertIsNone(summary["arms"]["A"]["billed_tokens_total"])
        self.assertEqual(summary["arms"]["A"]["tokens_measurement_status"], "not_measured")
        # B 组的数字齐全，但样例是模拟运行：打印出来的状态是 simulated，不是 measured。
        self.assertEqual((summary["arms"]["B"]["billed_tokens_total"], summary["arms"]["B"]["tokens_measurement_status"]), (564, "simulated"))
        self.assertNotIn('"measured"', done.stdout)
        digests = ["--expected-freeze-sha256", summary["freeze_receipt_sha256"], "--expected-release-sha256", summary["release_sha256"]]
        done = subprocess.run([*cmd, "verify", "--run-dir", str(run), "--custody-only", "--no-write", *digests], cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(json.loads(done.stdout)["conclusion"], pipeline.CONCLUSION_ANCHORED)
        # 不给另行留存的冻结摘要：检查都过，但结论只是“目录内自洽”，退出码 4，不是 0。
        done = subprocess.run([*cmd, "verify", "--run-dir", str(run), "--custody-only", "--no-write"], cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 4, done.stdout + done.stderr)
        bare = json.loads(done.stdout)
        self.assertEqual((bare["ok"], bare["anchored"], bare["conclusion"]), (True, False, pipeline.CONCLUSION_NOT_ANCHORED))
        # run 的输出里写明复算用的摘要来自同一个进程，不是另行留存的。
        self.assertEqual((summary["verify_anchored"], summary["verify_anchor_origin"]), (True, "same_process_one_command_run"))
        # 改一处报告后复算必须以退出码 3 失败。
        _edit(run / "report" / "deidentified_report.json", lambda d: d["arms"]["A"]["top1"].update(hits=9))
        done = subprocess.run([*cmd, "verify", "--run-dir", str(run), "--no-write"], cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 3, done.stdout + done.stderr)
        self.assertIn("recompute_mismatch: report/deidentified_report.json", json.loads(done.stdout)["issues"])
        # 目录非空：预检挡下，退出码 1（还没做任何事，不是完整性问题）。
        done = subprocess.run([*cmd, "run", "--out-dir", str(run)], cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 1)
        self.assertEqual(json.loads(done.stdout)["error_code"], "usage_out_dir_not_empty")
        # 参数写错：argparse 的退出码 2。
        done = subprocess.run([*cmd, "run"], cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 2)

    def test_cli_exit_code_1_is_for_preflight_and_blind_tool_rejections(self):
        from research.blind_three_arm import cli

        def call(argv):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                rc = cli.main(argv)
            return rc, json.loads(out.getvalue())

        missing = str(self.tmp / "no-such-run")
        for sub in ("freeze", "score", "verify", "simulate"):
            rc, doc = call([sub, "--run-dir", missing])
            self.assertEqual((rc, doc["error_code"]), (1, "usage_run_dir_missing"), sub)
        self.assertFalse(Path(missing).exists())
        rc, doc = call(["publish", "--run-dir", str(self.tmp / "p"), "--master", str(self.tmp / "nope.json"),
                        "--run-config", str(sample.SAMPLE_RUN_CONFIG), "--demo"])
        self.assertEqual((rc, doc["error_code"]), (1, "usage_input_file_missing"))
        # 仓内冻结输出只对得上默认发布策略：改策略却不换输出，预检就挡下，不留半截目录。
        rc, doc = call(["run", "--out-dir", str(self.tmp / "excl"), "--exclude-unqualified"])
        self.assertEqual((rc, doc["error_code"]), (1, "usage_needs_simulate"))
        self.assertFalse((self.tmp / "excl").exists())
        # pm-blind 工具拒收输入（时间标签格式不对）：退出码 1，error_code = blind_error。
        rc, doc = call(["run", "--out-dir", str(self.tmp / "badnow"), "--now", "notadate"])
        self.assertEqual((rc, doc["error_code"]), (1, "blind_error"))
        # 本层带检测代码的拒收一律是 3：这里是冻结阶段发现 public/ 不在。
        run = self.copy("staged")
        shutil.rmtree(run / "public")
        rc, doc = call(["freeze", "--run-dir", str(run)])
        self.assertEqual((rc, doc["error_code"]), (3, "directory_missing"))

    def test_malformed_documents_are_refused_with_a_code_not_a_traceback(self):
        from research.blind_three_arm import cli

        # 保管端文件形状不对
        run = self.copy("frozen")
        (run / "custodian" / "sealed_bundle.json").write_text("[]\n", encoding="utf-8")
        self.assertCode("custody_file_unreadable", pipeline.score_phase, run)
        self.assertCode("custody_file_unreadable", pipeline.verify_phase, run, write=False)
        # 重锁过的发布回执少了 status
        run = self.copy("staged")
        release = read_json(run / "public" / "release.json")
        release.pop("status")
        release.pop("release_sha256")
        release = with_digest(release, "release_sha256")
        for base in [run / "public", *(run / "arms" / arm / "input" for arm in ARMS)]:
            dump_json(base / "release.json", release)
        self.assertCode("release_schema", pipeline.freeze_phase, run, now=NOW)
        # 兜底：留存回执自洽但缺键（各处的具体检查都没覆盖到）时，也以带代码的拒收结束，命令行退出码 3。
        run = self.copy("frozen")

        def drop_key(receipt):
            receipt.pop("release_sha256")
            receipt.pop("freeze_receipt_sha256")
            receipt["freeze_receipt_sha256"] = digest_obj(receipt)

        _edit(run / "custodian" / "freeze_receipt.json", drop_key)
        err = self.assertCode("malformed_document", pipeline.score_phase, run)
        self.assertIn("KeyError", str(err))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["score", "--run-dir", str(run)]), 3)
        self.assertEqual(json.loads(out.getvalue())["error_code"], "malformed_document")

    def test_failure_text_carries_file_names_not_absolute_paths(self):
        run = self.copy("scored")
        (run / "public" / "arm_pack.json").write_text("{not json", encoding="utf-8")
        shutil.rmtree(run / "report")
        report = pipeline.verify_phase(run, write=False)
        self.assertIn("report_unreadable", _codes(report["issues"]))
        self.assertIn("file_unreadable", _codes(report["issues"]))
        for line in report["issues"]:
            self.assertNotIn(str(self.tmp), line)
            self.assertNotIn(str(run), line)

    def test_phase_subcommands_give_the_same_tree_as_the_one_command_run(self):
        # 真实运行时三组作答夹在 publish 与 freeze 之间，所以各阶段有单独的子命令；合起来必须与 run 的产物相同。
        from research.blind_three_arm import cli

        run = self.tmp / "phases"
        steps = [
            ["publish", "--run-dir", str(run), "--master", str(sample.SAMPLE_MASTER), "--run-config", str(sample.SAMPLE_RUN_CONFIG),
             "--include-unqualified", "--demo", "--now", NOW, "--order-seed", SEED],
            ["simulate", "--run-dir", str(run)],
            ["freeze", "--run-dir", str(run), "--now", NOW, "--expected-release-sha256", self.published["release_sha256"]],
            ["score", "--run-dir", str(run), "--expected-freeze-sha256", self.freeze_result["freeze_receipt_sha256"]],
            ["verify", "--run-dir", str(run), "--expected-freeze-sha256", self.freeze_result["freeze_receipt_sha256"],
             "--expected-release-sha256", self.published["release_sha256"]],
        ]
        for argv in steps:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(argv), 0, (argv[0], out.getvalue()))
        self.assertEqual(sample.compare_with_expected(run), [])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["freeze", "--run-dir", str(run)]), 3)
        self.assertEqual(json.loads(out.getvalue())["error_code"], "already_frozen")

    def test_other_release_policy_and_budget_run_through_with_simulated_arms(self):
        run = self.tmp / "nine"
        result = sample.run_sample(run, simulate=True, include_unqualified=False)
        self.assertTrue(result["verify_ok"], result["verify_issues"])
        report = _report(run)
        self.assertEqual(report["question_count"], 9)
        self.assertIs(report["bindings"]["release_policy"]["include_unqualified"], False)
        for arm in ARMS:
            self.assertEqual(report["arms"][arm]["top1"]["denominator_fixed"], 9)
            self.assertNotIn("item_unqualified", report["arms"][arm]["top1"]["unmeasurable_reasons"])
        self.assertNotEqual(report["bindings"]["release_sha256"], self.published["release_sha256"])
        # 没发布的那道未定题：pm-blind 的评分报告照样对它出行，但它没有冻结试次，不挂元组，状态单列。
        custodian_report = read_json(run / "custodian" / "custodian_report.json")
        released = {p["item_id"] for p in custodian_report["anon_pairs"]}
        self.assertEqual(len(released), 9)
        unreleased = 0
        for arm in ARMS:
            for entry in custodian_report["arms"][arm]["ranks"].values():
                self.assertEqual(len(entry["verdicts"]), 10)
                for item_id, verdict in entry["verdicts"].items():
                    self.assertEqual(verdict["int2_candidate_state"] == "item_not_in_release", item_id not in released)
                    if item_id not in released:
                        unreleased += 1
                        self.assertIsNone(verdict["int2_candidate"])
        self.assertEqual(unreleased, 3 * 4)
        _held_tuple_verdicts(self, custodian_report)

    def test_simulated_outputs_are_labelled_and_never_called_gain(self):
        run = self.scored
        self.assertEqual(read_json(run / "public" / "release.json")["status"], SIMULATION_STATUS)
        self.assertEqual(read_json(run / "frozen" / "freeze_receipt.json")["status"], SIMULATION_STATUS)
        for arm in ARMS:
            self.assertEqual(read_json(_output(run, arm))["status"], SIMULATION_STATUS)
            # #63 的快照外形没有状态字段：标签在 run_id 里，另在题包视图和回执的绑定里。
            self.assertIn(f"/{SIMULATION_STATUS}/", read_json(run / "frozen" / "int2" / f"{arm}.json")["run_id"])
            self.assertEqual(read_json(run / "frozen" / "freeze_receipt.json")["arms"][arm]["int2_binding"]["status"], SIMULATION_STATUS)
        self.assertEqual(read_json(run / "frozen" / "int2" / pipeline.INT2_PACK_FILE)["status"], SIMULATION_STATUS)
        report = _report(run)
        self.assertEqual(report["status"], SIMULATION_STATUS)
        self.assertIn("没有调用任何模型", report["statement"])
        for rel in ("report/deidentified_report.json", "custodian/custodian_report.json", "report/verify_summary.json"):
            text = (sample.SAMPLE_EXPECTED / rel).read_text(encoding="utf-8")
            self.assertNotIn("增益", text, rel)
            self.assertNotIn("gain", text.lower(), rel)
        self.assertIs(read_json(run / "public" / "run_config.json")["paid_model_calls"], False)

    def test_paid_or_non_synthetic_material_is_refused(self):
        paid = _config()
        paid["paid_model_calls"] = True
        self.assertCode("paid_run_not_authorized", _publish, self.tmp / "paid", run_config=paid)
        calibration = copy.deepcopy(_master())
        calibration["split"] = "calibration"
        # 非合成题集：不许用演示盐/演示密钥，保管端目录不许落在 Git 工作树里，一条命令的 run 也不接受。
        self.assertCode("demo_key_forbidden", _publish, self.tmp / "cal", master=calibration)
        work_tree = self.tmp / "some_repo"
        (work_tree / ".git").mkdir(parents=True)  # 用临时目录里的假工作树，不依赖本仓是否为 Git 检出
        self.assertCode("custodian_dir_in_git", _publish, work_tree / "runs" / "r1", master=calibration, demo=False)
        self.assertFalse((work_tree / "runs").exists())
        self.assertCode("run_requires_synthetic", sample.run_sample, self.tmp / "cal2", master=calibration)
        unlabelled = _config()
        unlabelled["status"] = "real_run"
        self.assertCode("status_label_mismatch", _publish, self.tmp / "unlabelled", run_config=unlabelled)
        # 规则模拟臂自己也拒绝回答非合成发布（不只是命令行拦）：否则它的输出会被标成 sealed_run。
        lonely = self.tmp / "non-synthetic-input"
        shutil.copytree(self.staged / "arms" / "A" / "input", lonely)
        _edit(lonely / "release.json", lambda d: d.update(status="sealed_run"))
        self.assertCode("simulation_forbidden", sim_arms.simulate_arm, lonely, "A", self.tmp / "sim-out")
        self.assertFalse((self.tmp / "sim-out").exists())

    def test_deidentified_report_has_no_ids_answers_or_item_types(self):
        master = _master()
        forbidden_keys = {"item_id", "family", "subtype", "answer", "rationale", "proof_body", "salt", "anon_key", "order_seed"}

        def keys(obj):
            if isinstance(obj, dict):
                for k, v in obj.items():
                    yield k
                    yield from keys(v)
            elif isinstance(obj, list):
                for v in obj:
                    yield from keys(v)

        for rel in ("report/deidentified_report.json", "report/verify_summary.json"):
            text = (sample.SAMPLE_EXPECTED / rel).read_text(encoding="utf-8")
            self.assertFalse(forbidden_keys & set(keys(json.loads(text))), rel)
            for item in master["items"]:
                self.assertNotIn(item["item_id"], text)
                if item["family"] != "negative":  # 负例子类名与 pm-blind 的判定名、原因代码同词，只会出现在汇总计数的键里
                    self.assertNotIn(item["subtype"], text)
                self.assertNotIn(item["answer"]["rationale"], text)
            self.assertNotIn("hidden_step", text)
        report = _report(self.scored)
        self.assertEqual([it["anon_id"] for it in report["items"]], [it["anon_id"] for it in read_json(self.scored / "public" / "arm_pack.json")["items"]])
        self.assertTrue(all(custody.ANON_ID_RE.match(it["anon_id"]) for it in report["items"]))
        # 逐题行里只有该组自报的状态与用量：对错类别、原因、首个正确名次、INT-2 元组一个都没有。
        # 只查键名不够（下面两个用例照复核时的拼法真的去拼答案），这里先把键集合钉死。
        for item in report["items"]:
            self.assertEqual(sorted(item), ["anon_id", "arms"])
            for arm in ARMS:
                self.assertEqual(sorted(item["arms"][arm]), sorted(scoring.PUBLIC_ITEM_KEYS))
        outcome_keys = {"top1", "topk", "reason", "first_correct_rank", "int2_first_correct", "candidate_rank", "candidate_id"}
        self.assertFalse(outcome_keys & set(keys(report["items"])))
        self.assertEqual(report["per_item_scope"]["public_fields"], "arm_reported_status_and_usage_only")
        self.assertEqual(report["per_item_scope"]["outcomes_and_ranks"], "custodian_report_only")
        # 保管端报告才有原题号、逐题判定、逐题的对错类别与首个正确名次。
        custodian_report = read_json(self.scored / "custodian" / "custodian_report.json")
        self.assertEqual(custodian_report["deidentified_report_sha256"], report["report_sha256"])
        self.assertIn("syn-001", custodian_report["arms"]["A"]["ranks"]["1"]["verdicts"])
        for arm in ARMS:
            rows = custodian_report["arms"][arm]["items"]
            self.assertEqual([r["anon_id"] for r in rows], [it["anon_id"] for it in report["items"]])
            self.assertTrue(all(outcome_keys & set(r) for r in rows))

    def test_joining_the_public_report_with_an_arms_own_outputs_rebuilds_no_answer(self):
        # 复核指出：脱敏报告逐题给了 top1 / topk / 首个正确名次，每一组又知道自己每个名次写的是什么，
        # 两样一拼就是答案（进而是正例还是负例、负例的子类）。这里照那个拼法真的去拼，不只是查键名。
        run = self.scored
        to_anon = {p["item_id"]: p["anon_id"] for p in read_json(run / "custodian" / "anon_map.json")["pairs"]}
        sealed = {to_anon[e["item"]["item_id"]]: e["item"] for e in read_json(run / "custodian" / "sealed_bundle.json")["items"]}

        def same_answer(candidate: dict, answer: dict) -> bool:
            if (candidate["verdict"], candidate["reason_code"]) != (answer["verdict"], answer["reason_code"]):
                return False
            if answer["verdict"] != "derivable":
                return True
            return candidate["bridge"]["conclusion"] == answer["bridge"]["conclusion"] and set(candidate["bridge"]["premises"]) == set(
                answer["bridge"]["premises"]
            )

        # 对照：同一个拼法用在保管端报告的逐题行上，拼得出 10 题里 9 题的答案，而且全对（剩下一题是未定题）。
        # 拼法是管用的；它在脱敏报告上拼不出来，是因为那里没有可拼的东西，不是因为拼法写错了。
        rebuilt = _rebuild_answers({arm: _custodian_rows(run, arm) for arm in ARMS}, run)
        self.assertEqual(len(rebuilt), 9)
        for anon, candidate in rebuilt.items():
            self.assertTrue(same_answer(candidate, sealed[anon]["answer"]), anon)
        negatives = {anon for anon in rebuilt if sealed[anon]["family"] == "negative"}
        self.assertGreaterEqual(len(negatives), 2)  # 负例和它的子类（原因代码）也在其中
        self.assertTrue(all(rebuilt[anon]["reason_code"] == sealed[anon]["answer"]["reason_code"] for anon in negatives))
        # 脱敏报告（运行目录里的和仓内样例里的）：一题都拼不出来。
        for report in (_report(run), read_json(sample.SAMPLE_EXPECTED / "report" / "deidentified_report.json")):
            public_rows = {arm: {it["anon_id"]: it["arms"][arm] for it in report["items"]} for arm in ARMS}
            self.assertEqual(_rebuild_answers(public_rows, run), {})

    def test_known_limit_aggregate_counts_still_pin_one_answer_in_the_sample(self):
        # 这一条记的是没有修掉的事，不是保证：逐题的对错与名次拿掉之后，汇总数仍是关于答案的部分信息，
        # 极端情形下能定位到题。仓内样例里就有一例，文档第 8 节照实写了，这里守着那句话是真的。
        # B 组只用脱敏报告里自己的汇总数和自己的输出：“任一已冻结名次有正确候选”的题数比 Top-3 命中数多 1，
        # 多出来的那一题的正确候选排在第 3 名之后；而 B 只有一题交了第 4 名候选，所以就是那一题的第 4 名。
        run = self.scored
        b = _report(run)["arms"]["B"]
        beyond_k = b["answer_selected_diagnostic"]["items_with_a_correct_candidate_at_any_frozen_rank"] - b["topk"]["hits"]
        own = read_json(_output(run, "B", "frozen"))["items"]
        with_rank_beyond_k = [it for it in own if len(it["candidates"]) > b["topk"]["k"]]
        self.assertEqual((beyond_k, len(with_rank_beyond_k), len(with_rank_beyond_k[0]["candidates"])), (1, 1, 4))
        inferred_anon, inferred = with_rank_beyond_k[0]["anon_id"], with_rank_beyond_k[0]["candidates"][3]
        # 对着保管端材料核对：推出来的确实是那一题的答案。
        self.assertEqual(_custodian_rows(run, "B")[inferred_anon]["first_correct_rank"], 4)
        to_anon = {p["item_id"]: p["anon_id"] for p in read_json(run / "custodian" / "anon_map.json")["pairs"]}
        answer = next(
            e["item"]["answer"] for e in read_json(run / "custodian" / "sealed_bundle.json")["items"] if to_anon[e["item"]["item_id"]] == inferred_anon
        )
        self.assertEqual((inferred["verdict"], inferred["reason_code"]), (answer["verdict"], answer["reason_code"]))
        # A、C 两组在样例里没有这种情形：差值是 0。
        for arm in "AC":
            x = _report(run)["arms"][arm]
            self.assertEqual(x["answer_selected_diagnostic"]["items_with_a_correct_candidate_at_any_frozen_rank"], x["topk"]["hits"])
        # 报告自己写明了这一点，没有说成“不含关于答案的信息”。
        self.assertEqual(_report(run)["per_item_scope"]["aggregates"], "partial_information_about_answers")

    def test_public_per_item_rows_depend_only_on_what_the_arm_itself_reported(self):
        # 比“查键名”更强的一条：脱敏报告的逐题部分是各组冻结输出的函数，算它时用不着封存的答案。
        # 1) 不碰保管端材料，只由冻结输出和公开的运行配置就能把它逐字重算出来。
        run, config = self.scored, read_json(self.scored / "public" / "run_config.json")
        bills = {
            arm: {r["anon_id"]: r for r in billing.arm_billing(arm, read_json(_output(run, arm, "frozen")), config)["rows"]} for arm in ARMS
        }
        expected = [
            {
                "anon_id": item["anon_id"],
                "arms": {
                    arm: {
                        "status": bills[arm][item["anon_id"]]["status"],
                        "billed_tokens": bills[arm][item["anon_id"]]["billed_tokens"],
                        "billed_ms": bills[arm][item["anon_id"]]["billed_ms"],
                        "tokens_estimated": bills[arm][item["anon_id"]]["tokens_estimated"],
                        "attempts": bills[arm][item["anon_id"]]["attempts"],
                        "usage_measurement_status": bills[arm][item["anon_id"]]["measurement_status"],
                        "not_measured_fields": bills[arm][item["anon_id"]]["not_measured_fields"],
                    }
                    for arm in ARMS
                },
            }
            for item in read_json(run / "public" / "arm_pack.json")["items"]
        ]
        self.assertEqual(_report(run)["items"], expected)
        # 2) 只让对错变、各组自报的东西不变：B 组每题把候选次序倒过来（用量数字原样）。
        #    逐题的对错和首个正确名次变了，汇总数也变了；脱敏报告的逐题部分必须一个字都不变。
        other = self.copy("staged")
        _edit(_output(other, "B"), lambda d: [it["candidates"].reverse() for it in d["items"]])
        pipeline.freeze_phase(other, now=NOW, expected_release_sha256=self.published["release_sha256"])
        self.assertTrue(pipeline.score_phase(other)["integrity_ok"])
        ranks = lambda r: [row["first_correct_rank"] for row in _custodian_rows(r, "B").values()]  # noqa: E731
        self.assertNotEqual(ranks(other), ranks(run))
        self.assertNotEqual(_report(other)["arms"]["B"]["top1"]["hits"], _report(run)["arms"]["B"]["top1"]["hits"])
        self.assertEqual(_report(other)["items"], _report(run)["items"])

    def test_sample_report_numbers_and_fixed_denominators(self):
        report = _report(self.scored)
        want = {"A": (3, 3, 3), "B": (3, 7, 8), "C": (6, 7, 7)}
        for arm, (top1, topk, any_rank) in want.items():
            entry = report["arms"][arm]
            self.assertEqual(entry["top1"]["role"], "primary")
            self.assertEqual(entry["topk"]["role"], "secondary_fixed_k")
            self.assertEqual((entry["top1"]["hits"], entry["topk"]["hits"]), (top1, topk), arm)
            self.assertEqual(entry["top1"]["denominator_fixed"], 10)
            self.assertEqual(entry["topk"]["denominator_fixed"], 10)
            self.assertEqual(entry["topk"]["k"], 3)
            self.assertEqual(sum(entry["top1"]["outcomes"].values()), 10)
            self.assertEqual(sum(entry["topk"]["outcomes"].values()), 10)
            diagnostic = entry["answer_selected_diagnostic"]
            self.assertEqual(diagnostic["role"], "diagnostic_only_not_a_score")
            self.assertEqual(diagnostic["items_with_a_correct_candidate_at_any_frozen_rank"], any_rank)
            self.assertEqual(entry["top1"]["verification_unresolved"], {"count": None, "status": "not_applicable_in_standin"})
            # 判分不取自 INT-2：绑定里写明了，冻结格式钉在 PR #63 合入 dev 的那个提交上。
            self.assertEqual(entry["int2_binding"]["judging"], "pm_blind_score_run_not_int2")
            self.assertEqual(entry["int2_binding"]["interface"], "pm725.ranked-replay/frozen/v1")
            self.assertEqual(
                entry["int2_binding"]["interface_pin"],
                {"issue": 60, "pull_request": 63, "commit": "8e16c9b26cf35914ff2b3155e83e4154dfff3cca", "state_when_pinned": "merged"},
            )
            self.assertNotIn("rows", entry["int2_binding"])
        # syn-010 在 B 组第 4 名才对：超出 k=3，Top-k 记零命中，只在诊断项里出现。
        row = self.item_row(self.scored, "B", "syn-010")
        self.assertEqual((row["top1"], row["topk"], row["first_correct_rank"]), ("zero_hit", "zero_hit", 4))


class TestIsolation(_Staged):
    """验收 1：三组只见相同公开材料；无答案、可逆映射、同源证明和跨组缓存；保管端独立复算。"""

    def test_three_arm_inputs_are_byte_identical_and_public_only(self):
        run = self.staged
        trees = {arm: tree_files(run / "arms" / arm / "input") for arm in ARMS}
        self.assertEqual(trees["A"], trees["B"])
        self.assertEqual(trees["B"], trees["C"])
        self.assertEqual(sorted(trees["A"]), sorted(custody.PUBLIC_FILES))
        self.assertEqual(trees["A"], tree_files(run / "public"))
        self.assertEqual(digest_obj(trees["A"]), self.published["arm_input_sha256"])
        self.assertEqual(read_json(run / "custodian" / "custody_record.json")["arm_input_sha256"], self.published["arm_input_sha256"])
        bundle = read_json(run / "custodian" / "sealed_bundle.json")
        key = read_json(run / "custodian" / "anon_key.json")["anon_key"]
        blob = "\n".join((run / "arms" / "A" / "input" / name).read_text(encoding="utf-8") for name in custody.PUBLIC_FILES)
        for entry in bundle["items"]:
            item = entry["item"]
            for secret in (item["item_id"], entry["salt"], item["source"]["decl"], item["answer"]["rationale"]):
                self.assertNotIn(secret, blob)
            if item["family"] != "negative":  # 负例的子类名就是题面里公开列出的原因代码词表，不算泄漏
                self.assertNotIn(item["subtype"], blob)
            self.assertNotIn(item["family"], blob)
            for line in (item["answer"].get("proof_body") or "").splitlines()[1:]:
                self.assertNotIn(line.strip(), blob)
        for secret in (bundle["order_seed"], key, read_json(run / "custodian" / "public_pack.json")["pack_sha256"], bundle["set_id"]):
            self.assertNotIn(secret, blob)
        pack = read_json(run / "public" / "arm_pack.json")
        for item in pack["items"]:
            self.assertEqual(set(item), {"schema", "anon_id", "license", "source_version", "task"})
            self.assertEqual(set(item["task"]), {"question_id", "question", "goal", "context"})
        leaks = read_json(run / "custodian" / "leak_report.json")
        self.assertTrue(leaks["ok"])
        self.assertTrue(all(leaks["arm_inputs"][arm]["blind_leak_report_ok"] for arm in ARMS))
        self.assertIn("input/arm_pack.json", leaks["arm_inputs"]["A"]["files_scanned"])

    def test_anon_ids_need_the_custodian_key_and_hide_the_master_order(self):
        run = self.staged
        bundle, commitment = read_json(run / "custodian" / "sealed_bundle.json"), read_json(run / "custodian" / "commitment.json")
        pack = read_json(run / "custodian" / "public_pack.json")
        anon_map = read_json(run / "custodian" / "anon_map.json")
        key = read_json(run / "custodian" / "anon_key.json")["anon_key"]
        self.assertEqual(key, custody.demo_anon_key(bundle["set_id"]))
        other = custody.build_anon_map(custody.new_anon_key(), pack, commitment, "random")
        self.assertFalse({p["anon_id"] for p in anon_map["pairs"]} & {p["anon_id"] for p in other["pairs"]})
        self.assertNotEqual(anon_map["anon_map_commitment_sha256"], other["anon_map_commitment_sha256"])
        self.assertEqual(anon_map, custody.build_anon_map(key, pack, commitment, "demo_deterministic"))
        import re

        blind_id = re.compile(r"^[a-z0-9][a-z0-9-]{3,63}$")
        self.assertTrue(all(blind_id.match(p["anon_id"]) and custody.ANON_ID_RE.match(p["anon_id"]) for p in anon_map["pairs"]))
        # 呈现顺序是匿名题号升序，既不是母版顺序，也不是 pm-blind 的发布顺序。
        to_item = {p["anon_id"]: p["item_id"] for p in anon_map["pairs"]}
        shown = [it["anon_id"] for it in read_json(run / "public" / "arm_pack.json")["items"]]
        self.assertEqual(shown, sorted(shown))
        shown_items = [to_item[a] for a in shown]
        self.assertNotEqual(shown_items, [e["item"]["item_id"] for e in bundle["items"]])
        self.assertNotEqual(shown_items, [it["item_id"] for it in pack["items"]])
        self.assertEqual(sorted(shown_items), sorted(it["item_id"] for it in pack["items"]))
        # 换一个封存母版（集合承诺不同），同一密钥下的匿名题号也不同：不能跨题集对照。
        self.assertNotEqual(custody.anon_id(key, "0" * 64, "syn-001"), custody.anon_id(key, commitment["set_commitment_sha256"], "syn-001"))
        self.assertCode("demo_key_forbidden", custody.derive_publication, dict(bundle, split="calibration"), commitment,
                        policy=custody.release_policy(True), run_config=_config(), anon_key=key, key_kind="demo_deterministic")

    def test_publish_refuses_a_master_whose_visible_text_leaks_the_hidden_proof(self):
        master = copy.deepcopy(_master())
        item = master["items"][0]
        item["task"]["context"].append(item["answer"]["proof_body"].splitlines()[1].strip())
        run = self.tmp / "leaky"
        err = self.assertCode("leak_detected", _publish, run, master=master)
        self.assertIn("proof_body", str(err))
        # 被拒的发布不留下任何可用的东西：没有 public/、没有三组输入，保管端也只有一份泄漏报告。
        self.assertEqual(sorted(p.name for p in run.iterdir()), ["custodian"])
        self.assertEqual(sorted(p.name for p in (run / "custodian").iterdir()), ["leak_report.json"])
        leaks = read_json(run / "custodian" / "leak_report.json")
        self.assertFalse(leaks["ok"])
        self.assertEqual(leaks["scope"], "release_staged_from_custody")
        entry = leaks["arm_inputs"]["staged"]  # 待发布的 arm_pack.json 被 pm-blind 的扫描点名
        self.assertFalse(entry["blind_leak_report_ok"])
        self.assertTrue(any(f["category"] == "proof_body" and f["file"] == "arm_pack.json" for f in entry["blind_findings"]))
        self.assertCode("directory_missing", pipeline.freeze_phase, run, now=NOW)
        self.assertCode("custody_file_unreadable", pipeline.score_phase, run)
        self.assertCode("custody_file_unreadable", pipeline.verify_phase, run, write=False, custody_only=True)

    def test_a_leaky_release_cannot_score_or_verify_clean_even_if_the_publish_gate_was_bypassed(self):
        # 绕过发布时的泄漏检查（旧工具、手工拼目录）：把一行隐藏证明放进题目的 source.version，
        # 它会原样进入三组的 arm_pack.json。评分与两种范围的复算都必须由保管端材料重新发现它。
        master = copy.deepcopy(_master())
        item = master["items"][0]
        item["source"]["version"] = "v0 " + item["answer"]["proof_body"].splitlines()[1].strip()
        run = self.tmp / "bypassed"
        _publish_without_leak_gate(run, master)
        self.assertIn("exact hidden", (run / "arms" / "A" / "input" / "arm_pack.json").read_text(encoding="utf-8"))
        _simulate(run)
        frozen = pipeline.freeze_phase(run, now=NOW)  # 评测方没有答案，发现不了
        result = pipeline.score_phase(run)
        self.assertFalse(result["integrity_ok"])
        self.assertEqual(_codes(result["integrity_issues"]), {"leak_in_arm_input"})
        report = _report(run)
        self.assertFalse(report["integrity_ok"])
        self.assertEqual(report["integrity_issues"], ["leak_in_arm_input"])
        self.assertFalse(report["release_leak_check"]["ok"])
        self.assertIn("proof_body", report["release_leak_check"]["counts_by_category"])
        for custody_only in (True, False):
            verified = pipeline.verify_phase(run, write=False, custody_only=custody_only,
                                             expected_freeze_sha256=frozen["freeze_receipt_sha256"])
            self.assertFalse(verified["ok"])
            self.assertFalse(verified["checks"]["release_leak_ok"])
            self.assertIn("leak_in_arm_input", _codes(verified["issues"]))
        # 干净的发布：同一项检查通过。
        self.assertTrue(_report(self.scored)["release_leak_check"]["ok"])
        self.assertEqual(_report(self.scored)["release_leak_check"]["counts_by_category"], {})

    def test_leaks_planted_in_an_arm_input_are_found(self):
        run = self.copy("scored")
        bundle = read_json(run / "custodian" / "sealed_bundle.json")
        item = bundle["items"][0]["item"]
        target = run / "arms" / "B" / "input" / "arm_pack.json"

        def plant(doc):
            doc["items"][0]["answer"] = {"note": item["answer"]["rationale"]}
            doc["items"][0]["task"]["context"].append(item["answer"]["proof_body"].splitlines()[1].strip())
            doc["items"][1]["task"]["goal"] += " -- " + item["item_id"] + " " + bundle["items"][0]["salt"]

        _edit(target, plant)
        report = pipeline.verify_phase(run, write=False)
        self.assertFalse(report["checks"]["arm_input_leak_ok"])
        self.assertFalse(report["checks"]["arm_inputs_identical_ok"])
        self.assertIn("arm_inputs_differ", _codes(report["issues"]))
        leak_lines = [i for i in report["issues"] if i.startswith("leak_in_arm_input")]
        for category in ("answer_text", "proof_body", "salt", "original_item_id", "sealed_key"):
            self.assertTrue(any(category in line for line in leak_lines), (category, leak_lines))
        # 匿名密钥出现在一组可见目录里同样算泄漏。
        key = read_json(run / "custodian" / "anon_key.json")["anon_key"]
        (run / "arms" / "C" / "input" / "notes.txt").write_text("key=" + key, encoding="utf-8")
        report = pipeline.verify_phase(run, write=False)
        self.assertTrue(any("anon_key" in i for i in report["issues"] if i.startswith("leak_in_arm_input")))
        self.assertIn("arm_input_unexpected_file", _codes(report["issues"]))

    def test_leaks_in_arm_outputs_and_caches_are_flagged_at_scoring(self):
        run = self.copy("frozen")
        bundle = read_json(run / "custodian" / "sealed_bundle.json")
        decl = bundle["items"][0]["item"]["source"]["decl"]
        # 一组的缓存里出现被隐藏的声明名（同源证明线索）：评分时标出，完整性不通过。
        cache = run / "frozen" / "arms" / "B" / "cache" / "parsed_goals.json"
        _edit(cache, lambda d: d["entries"].append({"anon_id": "x", "goal_sha256": decl}))
        result = pipeline.score_phase(run)
        self.assertFalse(result["integrity_ok"])
        self.assertIn("leak_in_arm_output", _codes(result["integrity_issues"]))
        self.assertIn("output_files_changed_after_freeze", _codes(result["integrity_issues"]))

    def test_cross_arm_cache_and_shared_artifacts_are_rejected(self):
        # 1) B 的缓存目录里放了 A 命名空间的缓存
        run = self.copy("staged")
        shutil.copy(run / "arms" / "A" / "output" / "cache" / "parsed_goals.json", run / "arms" / "B" / "output" / "cache" / "from_a.json")
        self.assertCode("cross_arm_cache_namespace", pipeline.freeze_phase, run, now=NOW)
        # 2) 两组的输出文件是同一份字节
        run = self.copy("staged")
        shutil.copy(_output(run, "A"), _output(run, "B"))
        self.assertCode("cross_arm_shared_artifact", pipeline.freeze_phase, run, now=NOW)
        # 3) 把 A 的输出整份改标签当 B 交（候选与用量数字完全相同）
        run = self.copy("staged")
        config = _config()
        doc = read_json(_output(run, "A"))
        doc.update(arm="B", system_id=config["arms"]["B"]["system_id"], model_id=config["arms"]["B"]["model_id"],
                   cache_namespace=read_json(_output(run, "B"))["cache_namespace"])
        for item in doc["items"]:
            if item["usage"]:
                item["usage"]["model_id"] = config["arms"]["B"]["model_id"]
        dump_json(_output(run, "B"), doc)
        self.assertCode("cross_arm_replayed_output", pipeline.freeze_phase, run, now=NOW)
        # 4) 输出文档自报了别组的缓存命名空间
        run = self.copy("staged")
        _edit(_output(run, "C"), lambda d: d.update(cache_namespace=read_json(_output(run, "A"))["cache_namespace"]))
        self.assertCode("cross_arm_cache_namespace", pipeline.freeze_phase, run, now=NOW)
        # 5) 输出目录里出现缓存以外的文件；缓存不是规定格式
        run = self.copy("staged")
        (run / "arms" / "A" / "output" / "shared.bin").write_bytes(b"x")
        self.assertCode("arm_output_unexpected_file", pipeline.freeze_phase, run, now=NOW)
        run = self.copy("staged")
        (run / "arms" / "A" / "output" / "cache" / "blob.json").write_text("[1,2]", encoding="utf-8")
        self.assertCode("cache_unreadable", pipeline.freeze_phase, run, now=NOW)
        # 6) 输入目录里多了文件
        run = self.copy("staged")
        (run / "arms" / "B" / "input" / "hint.json").write_text("{}", encoding="utf-8")
        self.assertCode("arm_input_unexpected_file", pipeline.freeze_phase, run, now=NOW)
        # 7) 一组的输入目录里少了文件（没拿到运行配置）
        run = self.copy("staged")
        (run / "arms" / "C" / "input" / "run_config.json").unlink()
        self.assertCode("arm_input_missing_file", pipeline.freeze_phase, run, now=NOW)
        run = self.copy("scored")
        (run / "arms" / "C" / "input" / "run_config.json").unlink()
        report = pipeline.verify_phase(run, write=False)
        self.assertIn("arm_input_missing_file", _codes(report["issues"]))
        self.assertIn("arm_inputs_differ", _codes(report["issues"]))

    def test_identical_cache_files_inside_one_arm_are_not_a_cross_arm_artifact(self):
        run = self.copy("staged")
        cache = run / "arms" / "A" / "output" / "cache"
        shutil.copy(cache / "parsed_goals.json", cache / "parsed_goals_copy.json")
        frozen = pipeline.freeze_phase(run, now=NOW)  # 同一组内两个相同的文件：不涉及第二组，不拒收
        self.assertTrue(pipeline.score_phase(run)["integrity_ok"])
        self.assertTrue(pipeline.verify_phase(run, write=False, expected_freeze_sha256=frozen["freeze_receipt_sha256"])["ok"])
        self.assertEqual(arm_io.shared_artifacts({"A": {"x": "s", "y": "s"}, "B": {"z": "t"}}), [])
        self.assertEqual(arm_io.shared_artifacts({"A": {"x": "s"}, "B": {"z": "s"}}), [("A", "x", "B", "z")])

    def test_anything_under_arms_outside_input_and_output_is_rejected(self):
        answers = {e["item"]["item_id"]: e["item"]["answer"] for e in read_json(self.staged / "custodian" / "sealed_bundle.json")["items"]}

        def shared_cache(run):  # 三组共用的缓存目录直接放在 arms/ 下
            (run / "arms" / "shared_cache").mkdir()
            dump_json(run / "arms" / "shared_cache" / "all_arms.json", {"B": read_json(_output(run, "B"))["items"]})

        def answers_next_to_input(run):  # 答案文件放在一组的输入目录旁边
            dump_json(run / "arms" / "A" / "answers.json", answers)

        def other_arm_bytes(run):  # 别组输出的原样字节放在本组目录里（再深一层就会被 cross_arm_shared_artifact 拒收）
            shutil.copy(_output(run, "B"), run / "arms" / "A" / "b_copy.json")

        def stray_file(run):
            (run / "arms" / "notes.txt").write_text("x", encoding="utf-8")

        cases = [
            ("arms_unexpected_entry", "arms/shared_cache", shared_cache),
            ("arm_dir_unexpected_entry", "arms/A/answers.json", answers_next_to_input),
            ("arm_dir_unexpected_entry", "arms/A/b_copy.json", other_arm_bytes),
            ("arms_unexpected_entry", "arms/notes.txt", stray_file),
        ]
        for code, where, plant in cases:
            run = self.copy("staged")
            plant(run)
            err = self.assertCode(code, pipeline.freeze_phase, run, now=NOW)
            self.assertIn(where, str(err))
            self.assertFalse((run / "frozen").exists(), where)
            # 冻结之后才放进去的，全范围复算同样报出。
            run = self.copy("scored")
            plant(run)
            report = pipeline.verify_phase(run, write=False)
            self.assertFalse(report["checks"]["arms_layout_ok"], where)
            self.assertIn(f"{code}: {where}", report["issues"])
        self.assertTrue(pipeline.verify_phase(self.copy("scored"), write=False)["checks"]["arms_layout_ok"])

    def test_custodian_rechecks_cache_isolation_on_frozen_outputs(self):
        # 评测方没做隔离检查就冻结并交存了自洽的回执：保管端评分与复算必须自己发现。
        run = self.copy("staged")
        shutil.copy(run / "arms" / "A" / "output" / "cache" / "parsed_goals.json", run / "arms" / "B" / "output" / "cache" / "from_a.json")
        (run / "arms" / "C" / "output" / "shared_scratch.bin").write_bytes(b"shared state\n")
        honest = self.tmp / "honest"
        shutil.copytree(run, honest)
        self.assertCode("cross_arm_cache_namespace", pipeline.freeze_phase, honest, now=NOW)
        receipt = _freeze_without_isolation_checks(run)
        self.assertEqual(freeze_mod.receipt_self_issues(receipt), [])
        result = pipeline.score_phase(run)
        self.assertFalse(result["integrity_ok"])
        self.assertEqual(_codes(result["integrity_issues"]), {"cross_arm_cache_namespace", "arm_output_unexpected_file"})
        report = _report(run)
        self.assertEqual(report["integrity_issues"], ["arm_output_unexpected_file: C", "cross_arm_cache_namespace: B"])
        for arm, code in (("B", "cross_arm_cache_namespace"), ("C", "arm_output_unexpected_file")):
            entry = report["arms"][arm]
            self.assertEqual(entry["tamper_code"], code)
            self.assertEqual(entry["top1"]["outcomes"]["tampered"], 10)
            self.assertEqual((entry["top1"]["hits"], entry["topk"]["hits"], entry["top1"]["denominator_fixed"]), (0, 0, 10))
        # A 的缓存被拷进了 B 的目录：算在 B 头上，A 自己的目录没有问题，成绩不动。
        self.assertIsNone(report["arms"]["A"]["tamper_code"])
        self.assertEqual(report["arms"]["A"]["top1"], _report(self.scored)["arms"]["A"]["top1"])
        for custody_only in (True, False):
            verified = pipeline.verify_phase(run, write=False, custody_only=custody_only,
                                             expected_freeze_sha256=receipt["freeze_receipt_sha256"],
                                             expected_release_sha256=self.published["release_sha256"])
            self.assertFalse(verified["ok"])
            self.assertFalse(verified["checks"]["frozen_outputs_isolated_ok"])
            self.assertTrue(verified["checks"]["freeze_receipt_ok"])  # 回执本身没问题，问题在它冻结的内容
            self.assertLessEqual({"cross_arm_cache_namespace", "arm_output_unexpected_file"}, _codes(verified["issues"]))

    def test_same_bytes_in_two_frozen_arm_dirs_mark_both_arms_when_neither_can_be_blamed(self):
        # 冻结之后有人把同一个文件放进 A、C 两组的冻结目录。
        files = {"A": {"arm_output.json": "a", "cache/x.json": "same"}, "B": {"arm_output.json": "b", "cache/y.json": "same"}, "C": {"arm_output.json": "c"}}
        self.assertEqual(arm_io.shared_artifacts(files), [("A", "cache/x.json", "B", "cache/y.json")])
        run = self.copy("frozen")
        blob = b'{"schema": "pm-int3/arm-cache/v1"}\n'
        for arm in "AC":
            (run / "frozen" / "arms" / arm / "cache" / "shared.json").write_bytes(blob)
        result = pipeline.score_phase(run)
        self.assertFalse(result["integrity_ok"])
        report = _report(run)
        # 两组都因“冻结后多了文件”整组记 tampered；文件不带本组命名空间，隔离检查也各报一条。B 不受影响。
        for arm in "AC":
            self.assertEqual(report["arms"][arm]["tamper_code"], "output_files_changed_after_freeze")
            self.assertEqual(report["arms"][arm]["top1"]["outcomes"]["tampered"], 10)
        self.assertIsNone(report["arms"]["B"]["tamper_code"])
        self.assertIn("cross_arm_cache_namespace", _codes(result["integrity_issues"]))
        verified = pipeline.verify_phase(run, write=False)
        self.assertFalse(verified["checks"]["frozen_outputs_isolated_ok"])
        self.assertFalse(verified["checks"]["frozen_outputs_untampered_ok"])

    def test_escaped_proof_text_in_an_arm_cache_is_found_before_and_after_freeze(self):
        # 隐藏证明里的一行非 ASCII 文本；一组用 Python json.dumps 的默认写法（\uXXXX 转义）把它写进自己的缓存。
        master = copy.deepcopy(_master())
        secret_line = "intro h₁ h₂; exact ⟨h₁, h₂⟩ -- 隐藏证明行"
        master["items"][0]["answer"]["proof_body"] += "\n  " + secret_line
        for label, ensure_ascii in (("escaped", True), ("literal", False)):
            run = self.tmp / f"esc-{label}"
            _publish(run, master=master)
            _simulate(run)
            cache = run / "arms" / "B" / "output" / "cache" / "parsed_goals.json"
            doc = read_json(cache)
            doc["entries"].append({"anon_id": "note", "goal_sha256": secret_line})
            cache.write_text(json.dumps(doc, ensure_ascii=ensure_ascii, sort_keys=True, indent=2) + "\n", encoding="utf-8")
            if ensure_ascii:
                self.assertNotIn("隐藏证明行", cache.read_text(encoding="utf-8"))  # 字节层面看不到这行
            pipeline.freeze_phase(run, now=NOW)  # 评测方没有答案，冻结照常
            result = pipeline.score_phase(run)
            self.assertFalse(result["integrity_ok"], label)
            self.assertEqual(result["integrity_issues"], ["leak_in_arm_output: B: proof_body x1"], label)
            report = _report(run)
            self.assertEqual(report["integrity_issues"], ["leak_in_arm_output: B"])
            # 泄漏发生在冻结之前：该组的计数不变，但它自己的条目里有标记，读它的成绩时绕不开。
            entry = report["arms"]["B"]
            self.assertEqual(entry["output_leak"], {"flagged": True, "counts_by_category": {"proof_body": 1}})
            self.assertIsNone(entry["tamper_code"])
            self.assertEqual(entry["top1"]["outcomes"]["tampered"], 0)
            self.assertEqual(report["arms"]["A"]["output_leak"], {"flagged": False, "counts_by_category": {}})
            findings = read_json(run / "custodian" / "custodian_report.json")["output_leak_findings"]["B"]
            self.assertEqual([(f["file"], f["category"]) for f in findings], [("cache/parsed_goals.json", "proof_body")])
            self.assertFalse(pipeline.verify_phase(run, write=False)["ok"])
        self.assertEqual(arm_io.decoded_json_text(b"not json"), "")
        self.assertEqual(arm_io.decoded_json_text(b'{"k\\u00e9y": ["v\\u4e2d", 1]}').splitlines(), ["k\u00e9y", "v\u4e2d"])

    def test_deidentified_issues_never_echo_arm_controlled_text(self):
        self.assertEqual(scoring.public_issue("candidate_order_changed: B/q-0123456789abcdef0123"), "candidate_order_changed: B/q-0123456789abcdef0123")
        self.assertEqual(scoring.public_issue("blind_verify_failed: A/rank2"), "blind_verify_failed: A/rank2")
        self.assertEqual(scoring.public_issue("arm_label_mismatch: C: output in slot C is labelled 'syn-001'"), "arm_label_mismatch: C")
        self.assertEqual(scoring.public_issue("cache_unreadable: syn-001.json: not JSON"), "cache_unreadable")
        self.assertEqual(scoring.public_issue("cross_arm_replayed_output: A and B carry identical per-item content"), "cross_arm_replayed_output")
        self.assertEqual(scoring.public_issue("release_mismatch"), "release_mismatch")
        # 一组在冻结后把缓存文件起名为原题号：完整文本只在保管端，脱敏报告里只有代码和组。
        run = self.copy("frozen")
        dump_json(run / "frozen" / "arms" / "B" / "cache" / "syn-001.json", {"x": 1})
        result = pipeline.score_phase(run)
        self.assertTrue(any("syn-001" in i for i in result["integrity_issues"]))
        text = (run / "report" / "deidentified_report.json").read_text(encoding="utf-8")
        self.assertNotIn("syn-001", text)
        self.assertIn("syn-001", (run / "custodian" / "custodian_report.json").read_text(encoding="utf-8"))

    def test_symlinked_cache_into_another_arm_is_rejected(self):
        run = self.copy("staged")
        link = run / "arms" / "B" / "output" / "cache" / "linked.json"
        try:
            os.symlink(run / "arms" / "A" / "output" / "cache" / "parsed_goals.json", link)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"本机无创建符号链接权限，无法构造跨组链接负例：{exc.__class__.__name__}")
        self.assertCode("symlink_rejected", pipeline.freeze_phase, run, now=NOW)

    def test_freeze_reads_nothing_from_the_custodian(self):
        run = self.copy("staged")
        (run / "custodian").rename(run / "custodian_elsewhere")
        result = pipeline.freeze_phase(run, now=NOW, expected_release_sha256=self.published["release_sha256"])
        self.assertEqual(result["freeze_receipt_sha256"], self.freeze_result["freeze_receipt_sha256"])
        self.assertEqual(sorted(p.name for p in (run / "custodian").iterdir()), ["freeze_receipt.json"])

    def test_custodian_recomputes_everything_from_custody_and_frozen_only(self):
        run = self.copy("scored")
        before = tree_files(run)
        # 公开目录、三组目录、全部评分产物都删掉，只留保管端输入与冻结产物。
        shutil.rmtree(run / "public")
        shutil.rmtree(run / "arms")
        shutil.rmtree(run / "report")
        shutil.rmtree(run / "custodian" / "blind")
        (run / "custodian" / "custodian_report.json").unlink()
        result = pipeline.score_phase(run)
        self.assertEqual(result["report_sha256"], self.score_result["report_sha256"])
        after = tree_files(run)
        for rel, sha in before.items():
            if rel.startswith(("report/", "custodian/")):
                self.assertEqual(after[rel], sha, rel)
        report = pipeline.verify_phase(run, custody_only=True, expected_freeze_sha256=self.freeze_result["freeze_receipt_sha256"],
                                       expected_release_sha256=self.published["release_sha256"])
        self.assertTrue(report["ok"], report["issues"])
        self.assertEqual(report["scope"], "custodian_and_frozen_only")
        self.assertEqual(report["recomputed"]["report_sha256"], self.score_result["report_sha256"])
        self.assertEqual(report["recomputed"]["release_sha256"], self.published["release_sha256"])
        self.assertEqual(report["recomputed"]["arm_input_sha256"], self.published["arm_input_sha256"])
        self.assertEqual(report["recomputed"]["files_recomputed"], 3 * 4 * 4 + 2)
        # 复算里包含 pm-blind 自带的 verify_run：盘上每份逐名次文档都要过。
        for arm in ARMS:
            for rank in range(1, 5):
                verified = read_json(run / "custodian" / "blind" / arm / f"rank{rank}" / "verify_report.json")
                self.assertTrue(verified["ok"], (arm, rank))
                self.assertTrue(all(verified["checks"].values()))

    def test_full_verify_passes_on_a_clean_run_and_summary_is_deidentified(self):
        run = self.copy("scored")
        report = pipeline.verify_phase(run)
        self.assertTrue(report["ok"], report["issues"])
        self.assertTrue(all(report["checks"].values()))
        self.assertEqual(
            sorted(report["checks"]),
            sorted([
                "sealed_bundle_ok", "publication_recompute_ok", "release_leak_ok", "public_release_ok", "arms_layout_ok",
                "arm_inputs_identical_ok", "arm_input_leak_ok", "arm_outputs_match_frozen_ok", "freeze_receipt_ok",
                "frozen_outputs_isolated_ok", "frozen_outputs_untampered_ok", "score_recompute_ok",
                "int2_binding_ok", "stored_blind_documents_ok",
            ]),
        )
        summary = read_json(run / "report" / "verify_summary.json")
        self.assertEqual(summary["issue_codes"], [])
        self.assertTrue(summary["ok"])
        # 这次复算没有给另行留存的摘要：报告和脱敏结论都写明，不与“对着摘要核对过”的结果混同。
        for doc in (report, summary):
            self.assertIs(doc["anchored"], False)
            self.assertEqual(doc["conclusion"], pipeline.CONCLUSION_NOT_ANCHORED)
            self.assertEqual(doc["checks_executed"], 14)
            self.assertEqual(
                doc["checks_skipped"],
                [
                    {"check": "expected_release_digest_ok", "reason": "expected_release_sha256_not_supplied"},
                    {"check": "expected_freeze_digest_ok", "reason": "expected_freeze_sha256_not_supplied"},
                ],
            )

    def test_custody_only_verify_needs_report_and_writes_its_own_files(self):
        run = self.copy("scored")
        pipeline.verify_phase(run)
        full = {rel: (run / rel).read_bytes() for rel in ("custodian/verify_report.json", "report/verify_summary.json")}
        shutil.rmtree(run / "public")
        shutil.rmtree(run / "arms")
        report = pipeline.verify_phase(run, custody_only=True)
        self.assertTrue(report["ok"], report["issues"])
        self.assertEqual(
            sorted(report["checks"]),
            sorted(["sealed_bundle_ok", "publication_recompute_ok", "release_leak_ok", "freeze_receipt_ok", "frozen_outputs_isolated_ok",
                    "frozen_outputs_untampered_ok", "score_recompute_ok", "int2_binding_ok", "stored_blind_documents_ok"]),
        )
        # 窄范围的结果写在另外两个文件里，全范围的复算报告原样不动。
        self.assertEqual(read_json(run / "custodian" / "verify_report_custody_only.json")["scope"], "custodian_and_frozen_only")
        self.assertEqual(read_json(run / "report" / "verify_summary_custody_only.json")["scope"], "custodian_and_frozen_only")
        for rel, data in full.items():
            self.assertEqual((run / rel).read_bytes(), data, rel)
        # report/ 是比对对象：没有它，窄范围复算也不通过。
        shutil.rmtree(run / "report")
        report = pipeline.verify_phase(run, custody_only=True, write=False)
        self.assertFalse(report["ok"])
        self.assertIn("recompute_missing: report/deidentified_report.json", report["issues"])
        self.assertIn("report_unreadable", _codes(report["issues"]))

    def test_sealed_answer_edits_are_caught_by_the_commitment(self):
        run = self.copy("scored")
        _edit(run / "custodian" / "sealed_bundle.json", lambda d: d["items"][0]["item"]["answer"].update(rationale="改过的答案说明，长度足够。"))
        self.assertCode("sealed_bundle_mismatch", pipeline.verify_phase, run, write=False)
        self.assertCode("sealed_bundle_mismatch", pipeline.score_phase, run)


class TestQuestionSwap(_Staged):
    """验收 2「换题」。"""

    def test_question_edited_in_one_arm_input_is_rejected_at_freeze(self):
        run = self.copy("staged")
        _edit(run / "arms" / "B" / "input" / "arm_pack.json", lambda d: d["items"][2]["task"].update(goal="theorem easier : True"))
        err = self.assertCode("arm_input_mismatch", pipeline.freeze_phase, run, now=NOW)
        self.assertIn("B", str(err))

    def test_question_dropped_or_reordered_in_one_arm_input(self):
        run = self.copy("scored")
        _edit(run / "arms" / "C" / "input" / "arm_pack.json", lambda d: d["items"].pop(4))
        report = pipeline.verify_phase(run, write=False)
        self.assertIn("arm_input_mismatch: C/arm_pack.json", report["issues"])
        self.assertTrue(any(i.startswith("question_set_changed") and i.endswith("(C)") for i in report["issues"]), report["issues"])
        run = self.copy("scored")
        _edit(run / "arms" / "A" / "input" / "arm_pack.json", lambda d: d["items"].reverse())
        report = pipeline.verify_phase(run, write=False)
        self.assertTrue(any(i.startswith("question_order_changed") and i.endswith("(A)") for i in report["issues"]), report["issues"])
        fresh = self.copy("staged")
        _edit(fresh / "arms" / "A" / "input" / "arm_pack.json", lambda d: d["items"].reverse())
        self.assertCode("arm_input_mismatch", pipeline.freeze_phase, fresh, now=NOW)

    def test_relocked_question_swap_is_caught_by_the_custodian(self):
        run = self.copy("staged")
        swapped: dict = {}

        def swap(pack):
            a, b = pack["items"][0], pack["items"][3]
            a["task"], b["task"] = b["task"], a["task"]
            swapped.update(a=a["anon_id"], b=b["anon_id"])

        _relock_public(run, mutate_pack=swap)
        # 评测方手里有保管端另行告知的发布摘要时，冻结阶段就拒收。
        self.assertCode("expected_release_digest_mismatch", pipeline.freeze_phase, run, now=NOW,
                        expected_release_sha256=self.published["release_sha256"])
        # 没有那份摘要时，评测方只能看到 public/ 自洽，冻结会通过；到保管端评分时整轮判 tampered。
        frozen = pipeline.freeze_phase(run, now=NOW)
        self.assertNotEqual(frozen["freeze_receipt_sha256"], self.freeze_result["freeze_receipt_sha256"])
        result = pipeline.score_phase(run)
        self.assertFalse(result["integrity_ok"])
        self.assertIn("release_mismatch", _codes(result["integrity_issues"]))
        report = _report(run)
        for arm in ARMS:
            entry = report["arms"][arm]
            self.assertEqual(entry["tamper_code"], "release_mismatch")
            self.assertEqual(entry["top1"]["outcomes"]["tampered"], 10)
            self.assertEqual((entry["top1"]["hits"], entry["top1"]["denominator_fixed"]), (0, 10))
            self.assertIsNone(entry["billing"]["billed_tokens_total"])
        verified = pipeline.verify_phase(run, write=False, expected_release_sha256=self.published["release_sha256"])
        self.assertFalse(verified["ok"])
        self.assertIn("public_release_mismatch: public/arm_pack.json", verified["issues"])
        self.assertIn(f"question_changed: {swapped['a']}", verified["issues"])
        self.assertIn(f"question_changed: {swapped['b']}", verified["issues"])
        self.assertIn("release_mismatch", _codes(verified["issues"]))

    def test_relocked_question_drop_is_caught_by_the_custodian(self):
        run = self.copy("staged")
        _relock_public(run, mutate_pack=lambda pack: pack["items"].pop())
        pipeline.freeze_phase(run, now=NOW)
        result = pipeline.score_phase(run)
        self.assertIn("release_mismatch", _codes(result["integrity_issues"]))
        # 分母仍是保管端发布的 10 题，不因为攻击者删题而变成 9。
        self.assertEqual(_report(run)["arms"]["A"]["top1"]["denominator_fixed"], 10)
        verified = pipeline.verify_phase(run, write=False)
        self.assertTrue(any(i.startswith("question_set_changed") for i in verified["issues"]), verified["issues"])

    def test_blind_pack_swapped_between_publish_and_scoring(self):
        run = self.copy("frozen")

        def swap(pack):
            pack["items"][0]["task"]["goal"] = "theorem swapped : True"
            pack["pack_sha256"] = blind_publish.pack_digest(pack)  # 重锁

        _edit(run / "custodian" / "public_pack.json", swap)
        result = pipeline.score_phase(run)
        self.assertFalse(result["integrity_ok"])
        self.assertIn("blind_pack_mismatch", _codes(result["integrity_issues"]))
        self.assertIn("blind_integrity_issue", _codes(result["integrity_issues"]))
        report = _report(run)
        for arm in ARMS:
            # pm-blind 评分器自己把每一行判成 tampered（pack_mismatch），本层照搬。
            self.assertEqual(report["arms"][arm]["top1"]["outcomes"]["tampered"], 10)
            self.assertEqual(report["arms"][arm]["rank1_blind_verdict_counts"]["tampered"], 10)
        self.assertEqual(self.item_row(run, "A", "syn-001")["reason"], "pack_mismatch")
        self.assertIn("blind_pack_mismatch", _codes(pipeline.verify_phase(run, write=False)["issues"]))


class TestReorder(_Staged):
    """验收 2「换序」。"""

    def _swap_first_two(self, run: Path, arm: str, item_id: str, *, also_working_copy: bool = False) -> str:
        anon = self.anon_of(run, item_id)

        def swap(doc):
            item = next(it for it in doc["items"] if it["anon_id"] == anon)
            self.assertNotEqual(item["candidates"][0], item["candidates"][1])
            item["candidates"][0], item["candidates"][1] = item["candidates"][1], item["candidates"][0]

        _edit(_output(run, arm, "frozen"), swap)
        if also_working_copy:
            _edit(_output(run, arm), swap)
        return anon

    def test_candidate_order_changed_after_freeze_marks_that_item_tampered(self):
        run = self.copy("frozen")
        # syn-007 在 B 组冻结时是第 2 名才对；把第 2 名换到第 1 名想冒充 Top-1 命中。
        anon = self._swap_first_two(run, "B", "syn-007")
        result = pipeline.score_phase(run)
        self.assertFalse(result["integrity_ok"])
        self.assertIn(f"candidate_order_changed: B/{anon}", result["integrity_issues"])
        row = self.item_row(run, "B", "syn-007")
        self.assertEqual((row["top1"], row["topk"], row["reason"]), ("tampered", "tampered", "candidate_order_changed"))
        entry = _report(run)["arms"]["B"]
        self.assertEqual(entry["top1"]["outcomes"]["tampered"], 1)
        self.assertEqual(entry["top1"]["hits"], 3)  # 没有因为换序多出一个命中
        self.assertEqual(entry["topk"]["hits"], 6)  # 原先的 Top-k 命中也不算了
        self.assertEqual(entry["top1"]["denominator_fixed"], 10)
        self.assertIsNone(entry["tamper_code"])
        self.assertEqual(_report(run)["arms"]["A"], _report(self.scored)["arms"]["A"])

    def test_relocked_candidate_reorder_is_caught_against_the_held_receipt(self):
        run = self.copy("frozen")
        anon = self._swap_first_two(run, "B", "syn-007")
        forged = _relock_frozen_receipt(run)
        self.assertEqual(freeze_mod.receipt_self_issues(forged), [])  # 攻击者的回执自洽
        result = pipeline.score_phase(run)
        self.assertIn(f"candidate_order_changed: B/{anon}", result["integrity_issues"])
        # 攻击者重算过的 INT-2 快照结构合规，但摘要对不上保管端留存回执里的 frozen_sha256；评分时就报，不等复算。
        self.assertIn("int2_frozen_mismatch: B", result["integrity_issues"])
        verified = pipeline.verify_phase(run, write=False)
        self.assertIn("freeze_receipt_copy_mismatch", _codes(verified["issues"]))
        self.assertIn("int2_frozen_mismatch: B", verified["issues"])
        self.assertFalse(verified["checks"]["freeze_receipt_ok"])
        self.assertFalse(verified["checks"]["int2_binding_ok"])

    def test_overwriting_the_held_receipt_needs_the_out_of_band_digest_to_catch(self):
        # 局限的如实演示：连保管端留存的回执也被换掉时，目录内已无从发现，只有冻结时另行留存的摘要能发现。
        run = self.copy("frozen")
        self._swap_first_two(run, "B", "syn-007", also_working_copy=True)
        forged = _relock_frozen_receipt(run)
        dump_json(run / "custodian" / "freeze_receipt.json", forged)
        honest = self.freeze_result["freeze_receipt_sha256"]
        # 评分时给了另行留存的摘要：对不上，不评分，什么都不写。
        self.assertCode("expected_freeze_digest_mismatch", pipeline.score_phase, run, expected_freeze_sha256=honest)
        self.assertFalse((run / "report").exists())
        scored = pipeline.score_phase(run)
        self.assertTrue(scored["integrity_ok"])
        self.assertEqual(scored["out_of_band_freeze_digest"], "not_supplied")
        self.assertEqual(_report(run)["arms"]["B"]["top1"]["hits"], 4)  # 伪造成功：多出一个 Top-1 命中
        # 不给摘要的复算：检查都过，但报告写明没有锚，结论不是“通过”，读起来与诚实运行的带锚复算不同。
        bare = pipeline.verify_phase(run)
        self.assertTrue(bare["ok"])
        self.assertIs(bare["anchored"], False)
        self.assertEqual(bare["conclusion"], pipeline.CONCLUSION_NOT_ANCHORED)
        self.assertEqual(bare["anchors"]["freeze_receipt_sha256"], {"state": "not_supplied", "expected": None})
        self.assertIn({"check": "expected_freeze_digest_ok", "reason": "expected_freeze_sha256_not_supplied"}, bare["checks_skipped"])
        self.assertNotIn("expected_freeze_digest_ok", bare["checks"])
        for rel in ("custodian/verify_report.json", "report/verify_summary.json"):
            written = read_json(run / rel)
            self.assertIs(written["anchored"], False, rel)
            self.assertEqual(written["conclusion"], pipeline.CONCLUSION_NOT_ANCHORED, rel)
        honest_run = self.copy("scored")
        anchored = pipeline.verify_phase(honest_run, write=False, expected_freeze_sha256=honest)
        self.assertEqual((anchored["ok"], anchored["anchored"], anchored["conclusion"]), (True, True, pipeline.CONCLUSION_ANCHORED))
        self.assertNotEqual(bare["checks"], anchored["checks"])
        # 给了摘要：伪造的运行对不上。
        verified = pipeline.verify_phase(run, write=False, expected_freeze_sha256=honest)
        self.assertFalse(verified["ok"])
        self.assertEqual(_codes(verified["issues"]), {"expected_freeze_digest_mismatch"})
        self.assertEqual((verified["anchored"], verified["conclusion"]), (False, pipeline.CONCLUSION_FAILED))
        self.assertEqual(verified["anchors"]["freeze_receipt_sha256"], {"state": "mismatch", "expected": honest})
        self.assertFalse(verified["checks"]["expected_freeze_digest_ok"])
        # 命令行：不给摘要是 4，给了是 3；诚实运行给了摘要是 0。
        from research.blind_three_arm import cli

        def exit_code(*argv):
            with contextlib.redirect_stdout(io.StringIO()):
                return cli.main(["verify", "--no-write", *argv])

        self.assertEqual(exit_code("--run-dir", str(run)), 4)
        self.assertEqual(exit_code("--run-dir", str(run), "--custody-only"), 4)
        self.assertEqual(exit_code("--run-dir", str(run), "--expected-freeze-sha256", honest), 3)
        self.assertEqual(exit_code("--run-dir", str(honest_run), "--expected-freeze-sha256", honest), 0)
        self.assertEqual(exit_code("--run-dir", str(honest_run)), 4)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["score", "--run-dir", str(run), "--expected-freeze-sha256", honest]), 3)
        self.assertEqual(json.loads(out.getvalue())["error_code"], "expected_freeze_digest_mismatch")

    def test_verdicts_on_items_changed_after_freeze_carry_no_held_tuple(self):
        # 判定是对冻结目录里现存的输出做的；元组指的是留存回执里冻结时的那条候选。
        # 冻结后被改过的题，两者不是一回事：判定照记，但不许挂在留存的元组上。
        baseline = _held_tuple_verdicts(self, read_json(self.scored / "custodian" / "custodian_report.json"))
        self.assertEqual(len(baseline), 8 + 25 + 24)  # 三组冻结的候选总数，每条一个元组
        anon = next(anon for anon, r in _custodian_rows(self.scored, "B").items() if r["first_correct_rank"] == 3)
        pairs = read_json(self.scored / "custodian" / "anon_map.json")["pairs"]
        item_id = next(p["item_id"] for p in pairs if p["anon_id"] == anon)
        held = read_json(self.scored / "custodian" / "freeze_receipt.json")["arms"]["B"]["int2_binding"]
        rank1 = int2_binding.anchored_ref(held, anon, 1)
        self.assertEqual(baseline[("B", json.dumps(rank1, sort_keys=True))], ("false_accept", "false_accept"))

        def row(doc):
            return next(it for it in doc["items"] if it["anon_id"] == anon)

        def promote(doc):  # 把第 3 名（正确的拒绝）换到第 1 名
            cands = row(doc)["candidates"]
            cands[0], cands[2] = cands[2], cands[0]

        def replace(doc):
            row(doc)["candidates"][0] = dict(row(doc)["candidates"][2])

        def drop_usage(doc):  # 候选没动，但用量改了：pm-blind 的判定会跟着变（缺用量）
            row(doc)["usage"]["tokens_used"] = None

        cases = (
            ("candidate_order_changed", promote, "correct"),
            ("candidates_changed_after_freeze", replace, "correct"),
            ("usage_changed_after_freeze", drop_usage, "unmeasurable"),
        )
        for code, mutate, rank1_verdict in cases:
            with self.subTest(code=code):
                run = self.copy("frozen")
                _edit(_output(run, "B", "frozen"), mutate)
                result = pipeline.score_phase(run)
                self.assertEqual(result["integrity_issues"], [f"{code}: B/{anon}"])
                custodian_report = read_json(run / "custodian" / "custodian_report.json")
                ranks = custodian_report["arms"]["B"]["ranks"]
                self.assertEqual(ranks["1"]["verdicts"][item_id]["verdict"], rank1_verdict)  # pm-blind 对改过的输出的判定照记
                for rank in ranks:
                    entry = ranks[rank]["verdicts"][item_id]
                    self.assertIsNone(entry["int2_candidate"], (code, rank))
                    self.assertEqual(entry["int2_candidate_state"], "item_changed_after_freeze", (code, rank))
                # 仍挂着元组的判定，都与未改动的运行里同一个元组的判定相同；被改的那一题的元组一个都不出现。
                after = _held_tuple_verdicts(self, custodian_report)
                for key, verdict in after.items():
                    self.assertEqual(baseline[key], verdict, key)
                self.assertEqual(len(baseline) - len(after), len(row(read_json(_output(self.frozen, "B", "frozen")))["candidates"]))
                self.assertNotIn(("B", json.dumps(rank1, sort_keys=True)), after)
                self.assertIsNone(self.item_row(run, "B", item_id)["int2_first_correct"])
        # 判据本身：现存候选重算出的标识必须等于留存绑定里的那个；该名次冻结时没有候选则不挂。
        frozen_item = row(read_json(_output(self.frozen, "B", "frozen")))
        self.assertEqual(int2_binding.judged_ref(held, frozen_item, anon, 1, None), (rank1, "anchored"))
        self.assertEqual(int2_binding.judged_ref(held, frozen_item, anon, 9, None), (None, "no_candidate_at_this_rank"))
        self.assertEqual(int2_binding.judged_ref(held, frozen_item, anon, 1, "status_changed_after_freeze"), (None, "item_changed_after_freeze"))
        swapped = copy.deepcopy(frozen_item)
        swapped["candidates"][0], swapped["candidates"][2] = swapped["candidates"][2], swapped["candidates"][0]
        # 即使上游没有把这题标成改动过，对不上标识的候选也不挂元组（第 2 名没动，照挂）。
        self.assertEqual(int2_binding.judged_ref(held, swapped, anon, 1, None), (None, "not_the_frozen_candidate"))
        self.assertEqual(int2_binding.judged_ref(held, swapped, anon, 2, None)[1], "anchored")
        self.assertEqual(int2_binding.judged_ref(held, None, anon, 1, None), (None, "not_the_frozen_candidate"))
        self.assertEqual(int2_binding.judged_ref(held, {**frozen_item, "candidates": []}, anon, 1, None), (None, "not_the_frozen_candidate"))

    def test_item_order_changed_before_and_after_freeze(self):
        run = self.copy("staged")
        _edit(_output(run, "A"), lambda d: d["items"].reverse())
        self.assertCode("item_order_mismatch", pipeline.freeze_phase, run, now=NOW)
        run = self.copy("frozen")
        _edit(_output(run, "A", "frozen"), lambda d: d["items"].reverse())
        result = pipeline.score_phase(run)
        self.assertIn("item_order_mismatch", _codes(result["integrity_issues"]))
        entry = _report(run)["arms"]["A"]
        self.assertEqual(entry["tamper_code"], "item_order_mismatch")
        self.assertEqual(entry["top1"]["outcomes"]["tampered"], 10)
        self.assertIsNone(entry["billing"]["billed_tokens_total"])
        self.assertEqual(entry["billing"]["tokens_measurement_status"], "not_measured")

    def test_candidate_replaced_or_appended_after_freeze(self):
        run = self.copy("frozen")
        anon = self.anon_of(run, "syn-005")

        def replace(doc):
            item = next(it for it in doc["items"] if it["anon_id"] == anon)
            item["candidates"][0]["bridge"] = {"premises": ["P"], "conclusion": "Q"}

        _edit(_output(run, "A", "frozen"), replace)
        result = pipeline.score_phase(run)
        self.assertIn(f"candidates_changed_after_freeze: A/{anon}", result["integrity_issues"])
        self.assertEqual(self.item_row(run, "A", "syn-005")["top1"], "tampered")
        self.assertEqual(_report(run)["arms"]["A"]["top1"]["hits"], 3)


class TestBudget(_Staged):
    """验收 2「改预算」。预算字段名与 #47 的 CONFIG 相同，上限校验调用它的 validate_budgets。"""

    def test_budget_field_names_are_the_three_arm_ones(self):
        config = _config()
        for name in runconfig.SHARED_FIELDS:
            self.assertIn(name, THREE_ARM_CONFIG)
            self.assertIn(name, config)
        self.assertEqual(config["three_arm_config_schema"], THREE_ARM_CONFIG["schema"])
        self.assertEqual(config["seed"], THREE_ARM_CONFIG["seed"])

    def test_run_config_edited_in_one_arm_input(self):
        run = self.copy("staged")
        _edit(run / "arms" / "A" / "input" / "run_config.json", lambda d: d.update(per_case_token_cap=100000))
        err = self.assertCode("arm_input_mismatch", pipeline.freeze_phase, run, now=NOW)
        self.assertIn("run_config.json", str(err))

    def test_public_run_config_edited_without_relock(self):
        run = self.copy("staged")
        _edit(run / "public" / "run_config.json", lambda d: d.update(total_arm_token_cap=10**9))
        self.assertCode("run_config_mismatch", pipeline.freeze_phase, run, now=NOW)

    def test_relocked_budget_raise_is_caught_by_the_custodian(self):
        run = self.copy("staged")
        _relock_public(run, mutate_config=lambda c: c.update(per_case_token_cap=10**6, total_arm_token_cap=10**7))
        # 在被抬高的上限下，一行远超原上限的输出也能混过评测方。
        _edit(_output(run, "A"), lambda d: d["items"][0]["usage"].update(tokens_used=5000))
        self.assertCode("expected_release_digest_mismatch", pipeline.freeze_phase, run, now=NOW,
                        expected_release_sha256=self.published["release_sha256"])
        pipeline.freeze_phase(run, now=NOW)
        result = pipeline.score_phase(run)
        self.assertFalse(result["integrity_ok"])
        self.assertIn("release_mismatch", _codes(result["integrity_issues"]))
        self.assertEqual(_report(run)["arms"]["A"]["top1"]["outcomes"]["tampered"], 10)
        # 报告里的运行配置仍是保管端持有的那一份。
        self.assertEqual(_report(run)["run_config"]["per_case_token_cap"], 120)
        self.assertEqual(_report(run)["bindings"]["run_config_sha256"], self.published["run_config_sha256"])
        verified = pipeline.verify_phase(run, write=False)
        self.assertIn("public_release_mismatch: public/run_config.json", verified["issues"])

    def test_custodian_side_budget_edit_after_publish_is_caught(self):
        run = self.copy("scored")
        _edit(run / "custodian" / "run_config.json", lambda d: d.update(per_case_time_cap_ms=5))
        verified = pipeline.verify_phase(run, write=False)
        self.assertFalse(verified["ok"])
        self.assertIn("custody_record_mismatch", _codes(verified["issues"]))
        self.assertIn("release_mismatch", _codes(verified["issues"]))
        self.assertIn("public_release_mismatch: public/run_config.json", verified["issues"])

    def test_rows_over_caps_including_overhead_are_rejected(self):
        config = _config()

        def first_measured(doc):
            return next(it for it in doc["items"] if it["usage"] and it["usage"]["tokens_used"] is not None and it["status"] == "answered")

        # 模型 token 没超，但加上复核开销后超过单题上限
        run = self.copy("staged")

        def over_tokens(doc):
            usage = first_measured(doc)["usage"]
            usage["tokens_used"] = config["per_case_token_cap"] - 5
            usage["overhead"].update(scheduler_tokens=0, retry_tokens=0, review_tokens=6)

        _edit(_output(run, "A"), over_tokens)
        err = self.assertCode("budget_exceeded", pipeline.freeze_phase, run, now=NOW)
        self.assertIn("per-case budget exceeded", str(err))
        # 正好等于上限：允许
        run = self.copy("staged")

        def at_cap(doc):
            usage = first_measured(doc)["usage"]
            usage["tokens_used"] = config["per_case_token_cap"] - 6
            usage["overhead"].update(scheduler_tokens=0, retry_tokens=0, review_tokens=6)

        _edit(_output(run, "A"), at_cap)
        pipeline.freeze_phase(run, now=NOW)
        # 时间：模型耗时没超，加上复核耗时后超过单题上限
        run = self.copy("staged")

        def over_time(doc):
            usage = first_measured(doc)["usage"]
            usage["duration_ms"] = config["per_case_time_cap_ms"]
            usage["overhead"].update(scheduler_ms=0, retry_ms=0, review_ms=1)

        _edit(_output(run, "C"), over_time)
        err = self.assertCode("budget_exceeded", pipeline.freeze_phase, run, now=NOW)
        self.assertIn("per-case budget exceeded", str(err))
        # 组合计超限：每行都在单题上限内，合计超过组上限（含调度开销）
        tight = _config()
        tight["total_arm_token_cap"] = 500
        run = self.tmp / "tight"
        _publish(run, run_config=tight)
        _simulate(run)
        err = self.assertCode("budget_exceeded", pipeline.freeze_phase, run, now=NOW)
        self.assertIn("B: total arm budget exceeded", str(err))

    def test_known_part_of_a_not_measured_row_still_counts_against_caps(self):
        # 一行的 tokens_used 未实测，但已知的调度开销本身就超过单题上限：仍然拒收（下界已超）。
        run = self.copy("staged")

        def edit(doc):
            item = next(it for it in doc["items"] if it["usage"] and it["usage"]["tokens_used"] is None)
            item["usage"]["overhead"]["scheduler_tokens"] = 121

        _edit(_output(run, "C"), edit)
        self.assertCode("budget_exceeded", pipeline.freeze_phase, run, now=NOW)

    def test_usage_or_k_edited_after_freeze(self):
        run = self.copy("frozen")
        anon = self.anon_of(run, "syn-002")
        _edit(_output(run, "B", "frozen"), lambda d: next(it for it in d["items"] if it["anon_id"] == anon)["usage"].update(tokens_used=1))
        result = pipeline.score_phase(run)
        self.assertIn(f"usage_changed_after_freeze: B/{anon}", result["integrity_issues"])
        self.assertEqual(self.item_row(run, "B", "syn-002")["top1"], "tampered")
        run = self.copy("staged")
        _edit(_output(run, "B"), lambda d: d.update(k=4))
        self.assertCode("k_mismatch", pipeline.freeze_phase, run, now=NOW)
        run = self.copy("staged")
        _edit(_output(run, "B"), lambda d: d.update(seed=1))
        self.assertCode("seed_mismatch", pipeline.freeze_phase, run, now=NOW)
        # 3.0 == 3 在 Python 里成立；k 与种子必须是整数，否则浮点数会被写进回执和 INT-2 绑定。
        run = self.copy("staged")
        _edit(_output(run, "B"), lambda d: d.update(k=3.0))
        self.assertCode("k_mismatch", pipeline.freeze_phase, run, now=NOW)
        run = self.copy("staged")
        _edit(_output(run, "B"), lambda d: d.update(seed=400725.0))
        self.assertCode("seed_mismatch", pipeline.freeze_phase, run, now=NOW)
        run = self.copy("staged")
        _edit(_output(run, "B"), lambda d: d.update(k=True))
        self.assertCode("k_mismatch", pipeline.freeze_phase, run, now=NOW)
        run = self.copy("staged")
        _edit(_output(run, "B"), lambda d: d["items"][0]["candidates"].extend([d["items"][0]["candidates"][0]] * 5))
        self.assertCode("too_many_candidates", pipeline.freeze_phase, run, now=NOW)

    def test_overhead_is_billed_and_aggregated(self):
        report = _report(self.scored)
        b, c = report["arms"]["B"]["billing"], report["arms"]["C"]["billing"]
        self.assertEqual(b["rule"], "pm-int3/billing/v1")
        # 样例是合成模拟运行：数字是模拟臂算出来的，所以落在 *_simulated_* 一边，状态是 simulated，不是 measured。
        self.assertEqual(b["usage_basis"], "simulated_not_measured")
        self.assertEqual(b["overhead_simulated_subtotal"]["scheduler_tokens"], 60)
        self.assertEqual(b["overhead_simulated_subtotal"]["retry_tokens"], 20)
        self.assertEqual(b["retried_rows_simulated"], 1)
        self.assertEqual((b["attempts_total"], b["attempts_measurement_status"], b["attempts_simulated_subtotal"]), (11, "simulated", 11))
        # A 组有一行整个 usage 缺失：尝试次数的合计同样是 null，不拿 9 行的小计冒充 10 行的合计。
        a = report["arms"]["A"]["billing"]
        self.assertEqual((a["rows"], a["rows_attempts_not_measured"]), (10, 1))
        self.assertIsNone(a["attempts_total"])
        self.assertEqual((a["attempts_measurement_status"], a["attempts_simulated_subtotal"]), ("not_measured", 9))
        self.assertEqual(c["overhead_simulated_subtotal"]["review_tokens"], 100)
        self.assertEqual(c["overhead_simulated_subtotal"]["review_ms"], 120)
        # 合计 = 模型用量 + 三类开销
        self.assertEqual(b["billed_tokens_total"], b["model_tokens_simulated_subtotal"] + 60 + 20 + 0)
        self.assertEqual(b["billed_ms_total"], b["model_ms_simulated_subtotal"] + sum(b["overhead_simulated_subtotal"][n] for n in billing.MS_OVERHEAD))
        self.assertEqual(b["cap_check"], "within_caps_simulated")
        self.assertEqual(report["arms"]["B"]["three_arm_summary"]["cost_tokens"], b["billed_tokens_total"])
        # 逐行：pm-blind 作答里的 tokens_used 就是含开销的计费合计。
        anon = self.anon_of(self.scored, "syn-002")
        raw = next(it for it in read_json(_output(self.scored, "B", "frozen"))["items"] if it["anon_id"] == anon)["usage"]
        self.assertEqual(raw["attempts"], 2)
        billed = raw["tokens_used"] + sum(raw["overhead"][n] for n in billing.TOKEN_OVERHEAD)
        self.assertEqual(self.item_row(self.scored, "B", "syn-002")["billed_tokens"], billed)
        self.assertEqual(self.public_row(self.scored, "B", "syn-002")["billed_tokens"], billed)
        responses = read_json(self.scored / "custodian" / "blind" / "B" / "rank1" / "responses.json")["responses"]
        self.assertEqual(next(r for r in responses if r["item_id"] == "syn-002")["usage"]["tokens_used"], billed)
        # 重试只增加用量，不增加命中：这一题仍只算一次。
        self.assertEqual(report["arms"]["B"]["top1"]["denominator_fixed"], 10)
        # #47 行形状里的两个子集不超过总数。
        rows = read_json(self.scored / "custodian" / "custodian_report.json")["arms"]["B"]["three_arm_rows"]
        row = next(r for r in rows if r["case_id"] == anon)
        self.assertEqual(row["tokens"], billed)
        self.assertEqual(row["scheduler_retry_tokens"], raw["overhead"]["scheduler_tokens"] + raw["overhead"]["retry_tokens"])
        self.assertLessEqual(row["scheduler_retry_tokens"], row["tokens"])
        self.assertLessEqual(row["review_ms"], row["duration_ms"])

    def test_retry_usage_without_a_retry_is_rejected(self):
        run = self.copy("staged")
        _edit(_output(run, "A"), lambda d: d["items"][0]["usage"]["overhead"].update(retry_tokens=5))
        self.assertCode("usage_inconsistent", pipeline.freeze_phase, run, now=NOW)
        run = self.copy("staged")
        _edit(_output(run, "A"), lambda d: d["items"][0]["usage"].update(tokens_used=-1))
        self.assertCode("usage_schema", pipeline.freeze_phase, run, now=NOW)
        run = self.copy("staged")
        _edit(_output(run, "A"), lambda d: d["items"][0]["usage"].pop("overhead"))
        self.assertCode("usage_schema", pipeline.freeze_phase, run, now=NOW)


class TestMixedArms(_Staged):
    """验收 2「混组」。"""

    def test_outputs_swapped_between_arm_slots_before_freeze(self):
        run = self.copy("staged")
        a, b = run / "arms" / "A" / "output", run / "arms" / "B" / "output"
        a.rename(run / "arms" / "A" / "tmp")
        b.rename(a)
        (run / "arms" / "A" / "tmp").rename(b)
        # 缓存命名空间先暴露问题；只换输出文档时暴露的是组标签。
        self.assertCode("cross_arm_cache_namespace", pipeline.freeze_phase, run, now=NOW)
        run = self.copy("staged")
        doc_a, doc_b = read_json(_output(run, "A")), read_json(_output(run, "B"))
        dump_json(_output(run, "A"), doc_b)
        dump_json(_output(run, "B"), doc_a)
        err = self.assertCode("arm_label_mismatch", pipeline.freeze_phase, run, now=NOW)
        self.assertIn("slot A is labelled 'B'", str(err))

    def test_wrong_arm_label_system_or_model(self):
        config = _config()
        run = self.copy("staged")
        _edit(_output(run, "C"), lambda d: d.update(arm="A"))
        self.assertCode("arm_label_mismatch", pipeline.freeze_phase, run, now=NOW)
        run = self.copy("staged")
        _edit(_output(run, "C"), lambda d: d.update(system_id=config["arms"]["B"]["system_id"]))
        self.assertCode("system_id_mismatch", pipeline.freeze_phase, run, now=NOW)
        run = self.copy("staged")
        _edit(_output(run, "C"), lambda d: d.update(model_id=config["arms"]["B"]["model_id"]))
        self.assertCode("model_id_mismatch", pipeline.freeze_phase, run, now=NOW)
        same_system = _config()
        same_system["arms"]["B"]["system_id"] = same_system["arms"]["A"]["system_id"]
        self.assertCode("run_config_schema", _publish, self.tmp / "same", run_config=same_system)

    def test_single_row_mixed_in_from_another_arm_is_caught_when_model_ids_differ(self):
        # 能拒收只因为样例里三组的 model_id 各不相同：别组的行带着别组的 usage.model_id。
        run = self.copy("staged")
        donor = read_json(_output(run, "C"))["items"][0]
        _edit(_output(run, "A"), lambda d: d["items"].__setitem__(0, donor))
        err = self.assertCode("model_id_mismatch", pipeline.freeze_phase, run, now=NOW)
        self.assertIn("A/" + donor["anon_id"], str(err))

    def test_row_mixing_before_freeze_is_not_detected_when_arms_share_a_model(self):
        # 局限的如实演示：三组共用一个模型（#47 的 CONFIG 就只有一个 model_version）时，
        # 冻结前把 C 的一行原样放进 A，文件检查分辨不出来：冻结、评分、复算全部通过，A 多出一个命中。
        # 能看到的只有不拒收的重合信号 cross_arm_overlap。
        shared = _config()
        for arm in ARMS:
            shared["arms"][arm]["model_id"] = "one-shared-model-v1"
        clean = self.tmp / "shared-clean"
        published = _publish(clean, run_config=shared)
        _simulate(clean)
        mixed = self.tmp / "shared-mixed"
        shutil.copytree(clean, mixed)
        donor = next(it for it in read_json(_output(mixed, "C"))["items"] if it["candidates"] and it["usage"] and it["usage"]["tokens_used"] is not None)
        position = next(i for i, it in enumerate(read_json(_output(mixed, "A"))["items"]) if it["anon_id"] == donor["anon_id"])
        _edit(_output(mixed, "A"), lambda d: d["items"].__setitem__(position, copy.deepcopy(donor)))
        reports = {}
        for name, run in (("clean", clean), ("mixed", mixed)):
            frozen = pipeline.freeze_phase(run, now=NOW, expected_release_sha256=published["release_sha256"])
            self.assertTrue(pipeline.score_phase(run)["integrity_ok"], name)
            verified = pipeline.verify_phase(run, write=False, expected_freeze_sha256=frozen["freeze_receipt_sha256"])
            self.assertTrue(verified["ok"], (name, verified["issues"]))
            reports[name] = _report(run)
        before, after = (reports[n]["cross_arm_overlap"]["pairs"]["A_vs_C"] for n in ("clean", "mixed"))
        self.assertEqual(before["identical_candidates_and_usage_numbers"], 0)
        self.assertEqual(after["identical_candidates_and_usage_numbers"], 1)
        self.assertEqual(after["identical_ordered_candidates"], before["identical_ordered_candidates"] + 1)
        self.assertEqual(reports["mixed"]["cross_arm_overlap"]["role"], "review_signal_not_a_rejection")

    def test_relabelled_replay_is_rejected_only_when_exact_and_otherwise_only_signalled(self):
        config = _config()

        def replay_b_as_a(run, tweak):
            a, b = read_json(_output(run, "A")), read_json(_output(run, "B"))
            items = copy.deepcopy(b["items"])
            for item in items:
                if item["usage"]:
                    item["usage"]["model_id"] = config["arms"]["A"]["model_id"]
            if tweak:
                next(it for it in items if it["candidates"])["candidates"][0]["explanation"] += " "
            a["items"] = items
            dump_json(_output(run, "A"), a)

        run = self.copy("staged")
        replay_b_as_a(run, tweak=False)
        self.assertCode("cross_arm_replayed_output", pipeline.freeze_phase, run, now=NOW)
        # 多一个空格就不再是“整份相同”：不拒收（冻结前的改写本来就查不到），但重合信号把它标出来。
        run = self.copy("staged")
        replay_b_as_a(run, tweak=True)
        pipeline.freeze_phase(run, now=NOW)
        self.assertTrue(pipeline.score_phase(run)["integrity_ok"])
        pair = _report(run)["cross_arm_overlap"]["pairs"]["A_vs_B"]
        self.assertTrue(pair["all_answered_in_both_identical"])
        self.assertEqual(pair["identical_ordered_candidates"], pair["items_with_candidates_in_both"])
        self.assertEqual(pair["identical_candidates_and_usage_numbers"], pair["items_with_candidates_in_both"] - 1)
        # 干净的样例：没有哪一对整份相同。
        for pair in _report(self.scored)["cross_arm_overlap"]["pairs"].values():
            self.assertFalse(pair["all_answered_in_both_identical"])
            self.assertEqual(pair["identical_candidates_and_usage_numbers"], 0)
        # 组被判 tampered 时不给这一对的数。
        self.assertIsNone(arm_io.cross_arm_overlap({"A": None, "B": {"items": []}, "C": {"items": []}})["pairs"]["A_vs_B"])

    def test_output_from_another_run_or_input_is_rejected(self):
        run = self.copy("staged")
        _edit(_output(run, "A"), lambda d: d.update(arm_input_sha256="0" * 64))
        self.assertCode("arm_input_echo_mismatch", pipeline.freeze_phase, run, now=NOW)
        run = self.copy("staged")
        _edit(_output(run, "A"), lambda d: d.update(release_sha256="0" * 64))
        self.assertCode("release_mismatch", pipeline.freeze_phase, run, now=NOW)
        run = self.copy("staged")
        _edit(_output(run, "A"), lambda d: d.update(run_config_sha256="0" * 64))
        self.assertCode("run_config_mismatch", pipeline.freeze_phase, run, now=NOW)
        run = self.copy("staged")
        _edit(_output(run, "A"), lambda d: d["items"].pop())
        self.assertCode("item_set_mismatch", pipeline.freeze_phase, run, now=NOW)
        run = self.copy("staged")
        _edit(_output(run, "A"), lambda d: d["items"][0].update(anon_id="syn-001"))
        self.assertCode("item_set_mismatch", pipeline.freeze_phase, run, now=NOW)

    def test_relocked_arm_swap_after_freeze_is_caught_against_the_held_receipt(self):
        run = self.copy("frozen")
        config = _config()
        docs = {arm: read_json(_output(run, arm, "frozen")) for arm in "AB"}
        caches = {arm: read_json(run / "frozen" / "arms" / arm / "cache" / "parsed_goals.json") for arm in "AB"}
        for slot, source in (("A", "B"), ("B", "A")):
            doc = copy.deepcopy(docs[source])
            # 攻击者把标签、系统、模型、缓存命名空间全部改成目标组的，使文档自身完全合规。
            doc.update(arm=slot, system_id=config["arms"][slot]["system_id"], model_id=config["arms"][slot]["model_id"],
                       cache_namespace=docs[slot]["cache_namespace"])
            for item in doc["items"]:
                if item["usage"]:
                    item["usage"]["model_id"] = config["arms"][slot]["model_id"]
            dump_json(_output(run, slot, "frozen"), doc)
            dump_json(run / "frozen" / "arms" / slot / "cache" / "parsed_goals.json", caches[slot])
        forged = _relock_frozen_receipt(run)
        self.assertEqual(freeze_mod.receipt_self_issues(forged), [])
        result = pipeline.score_phase(run)
        self.assertFalse(result["integrity_ok"])
        # 重锁时攻击者也重写了两组的 INT-2 快照，它们对不上留存回执里的摘要。
        self.assertEqual(_codes(result["integrity_issues"]), {"arm_outputs_swapped", "int2_frozen_mismatch"})
        self.assertEqual(
            [i for i in result["integrity_issues"] if i.startswith("int2_")], ["int2_frozen_mismatch: A", "int2_frozen_mismatch: B"]
        )
        report = _report(run)
        for arm in "AB":
            self.assertEqual(report["arms"][arm]["tamper_code"], "arm_outputs_swapped")
            self.assertEqual(report["arms"][arm]["top1"]["outcomes"]["tampered"], 10)
            self.assertEqual(report["arms"][arm]["top1"]["hits"], 0)
        self.assertEqual(report["arms"]["C"], _report(self.scored)["arms"]["C"])
        verified = pipeline.verify_phase(run, write=False)
        self.assertIn("freeze_receipt_copy_mismatch", _codes(verified["issues"]))
        self.assertIn("arm_outputs_swapped", _codes(verified["issues"]))


class TestUsageAndOutcomes(_Staged):
    """验收 2「缺 usage」「超时」「拒答」「零命中」。"""

    def test_missing_usage_stays_not_measured_at_row_and_total(self):
        run = self.scored
        # C 组 syn-006：tokens_used 未实测（只给了估算值）。
        row = self.item_row(run, "C", "syn-006")
        self.assertIsNone(row["billed_tokens"])
        self.assertEqual(row["usage_measurement_status"], "not_measured")
        self.assertEqual(row["not_measured_fields"], ["tokens_used"])
        self.assertEqual(row["tokens_estimated"], 46)
        self.assertIsNotNone(row["billed_ms"])  # 时间是实测的，照常计
        self.assertEqual((row["top1"], row["topk"], row["reason"]), ("unmeasurable", "unmeasurable", "missing_usage"))
        entry = _report(run)["arms"]["C"]
        totals = entry["billing"]
        self.assertIsNone(totals["billed_tokens_total"])
        self.assertEqual(totals["tokens_measurement_status"], "not_measured")
        self.assertEqual(totals["rows_tokens_not_measured"], 1)
        # 模拟运行：齐全的那 9 行的数是模拟的，另列；名字里带 measured 的小计是 null。
        self.assertEqual((totals["billed_tokens_simulated_subtotal"], totals["billed_tokens_measured_subtotal"]), (594, None))
        self.assertEqual(totals["tokens_estimated_separate"], 46)
        self.assertEqual(totals["cap_check"], "not_measured")
        self.assertEqual(totals["ms_measurement_status"], "simulated")
        self.assertIsNone(entry["three_arm_summary"]["cost_tokens"])
        # pm-blind 一侧：unmeasurable/missing_usage，内容判定保留（这题内容其实是对的），但不计入命中。
        blind_row = next(r for r in read_json(run / "custodian" / "blind" / "C" / "rank1" / "score_report.json")["items"] if r["item_id"] == "syn-006")
        self.assertEqual((blind_row["verdict"], blind_row["unmeasurable_reason"], blind_row["content_verdict"]), ("unmeasurable", "missing_usage", "correct"))
        self.assertIsNone(blind_row["tokens_used"])
        self.assertEqual(entry["content_correct_at_rank1_but_unmeasured"], 1)
        self.assertEqual(entry["top1"]["unmeasurable_reasons"]["missing_usage"], 1)
        # A 组 syn-010：报错且完全没有 usage。
        row = self.item_row(run, "A", "syn-010")
        self.assertEqual((row["status"], row["top1"]), ("error", "error"))
        self.assertIsNone(row["billed_tokens"])
        self.assertIsNone(row["billed_ms"])
        self.assertEqual(row["not_measured_fields"], ["usage"])
        totals = _report(run)["arms"]["A"]["billing"]
        self.assertIsNone(totals["billed_tokens_total"])
        self.assertIsNone(totals["billed_ms_total"])
        self.assertEqual((totals["rows_tokens_simulated"], totals["rows_tokens_measured"], totals["rows_tokens_not_measured"]), (9, 0, 1))
        self.assertEqual(totals["billed_tokens_simulated_subtotal"], sum(
            it["arms"]["A"]["billed_tokens"] for it in _report(run)["items"] if it["arms"]["A"]["billed_tokens"] is not None))
        self.assertGreater(totals["billed_tokens_simulated_subtotal"], 0)
        self.assertIsNone(totals["billed_tokens_measured_subtotal"])

    def test_unmeasured_time_makes_the_row_unmeasurable_too(self):
        # 只缺耗时（duration_ms 或任一 *_ms 开销为 null）：token 是实测的，但这一行证明不了在单题耗时上限之内，
        # 所以同样按 unmeasurable/missing_usage 处理，不计入命中；否则不报耗时就能绕开耗时上限。
        for label, strip in (
            ("duration", lambda usage: usage.update(duration_ms=None)),
            ("overhead", lambda usage: usage["overhead"].update(review_ms=None)),
        ):
            run = self.copy("staged")

            def edit(doc):
                for item in doc["items"]:
                    if item["usage"]:
                        strip(item["usage"])

            _edit(_output(run, "B"), edit)
            pipeline.freeze_phase(run, now=NOW)
            self.assertTrue(pipeline.score_phase(run)["integrity_ok"], label)
            entry, clean = _report(run)["arms"]["B"], _report(self.scored)["arms"]["B"]
            for view in ("top1", "topk"):
                self.assertEqual(entry[view]["hits"], 0, (label, view))
                self.assertEqual(entry[view]["denominator_fixed"], 10)
                self.assertEqual(entry[view]["outcomes"]["refused"], 1)  # 拒答是整题状态，照旧单列
                self.assertEqual(entry[view]["outcomes"]["unmeasurable"], 9)
                self.assertEqual(entry[view]["unmeasurable_reasons"], {"item_unqualified": 1, "missing_usage": 8})
            self.assertEqual(entry["content_correct_at_rank1_but_unmeasured"], clean["top1"]["hits"])
            totals = entry["billing"]
            self.assertIsNone(totals["billed_ms_total"])
            self.assertEqual((totals["ms_measurement_status"], totals["cap_check"]), ("not_measured", "not_measured"))
            # 已实测的 token 数字不丢：合计仍在，逐行也在。
            self.assertEqual(totals["billed_tokens_total"], clean["billing"]["billed_tokens_total"])
            row = self.item_row(run, "B", "syn-002")
            self.assertEqual((row["top1"], row["reason"], row["usage_measurement_status"]), ("unmeasurable", "missing_usage", "not_measured"))
            self.assertIsNotNone(row["billed_tokens"])
            self.assertIsNone(row["billed_ms"])
            blind_row = next(r for r in read_json(run / "custodian" / "blind" / "B" / "rank1" / "score_report.json")["items"] if r["item_id"] == "syn-002")
            self.assertEqual((blind_row["verdict"], blind_row["unmeasurable_reason"], blind_row["content_verdict"]), ("unmeasurable", "missing_usage", "correct"))
            self.assertIsNone(blind_row["tokens_used"])
            self.assertTrue(pipeline.verify_phase(run, write=False)["ok"])

    def test_billing_row_never_turns_null_into_zero(self):
        base = {"model_id": "m", "tokens_used": 10, "tokens_estimated": None, "duration_ms": 5, "attempts": 1,
                "overhead": {name: 1 for name in billing.OVERHEAD_FIELDS}}
        row = billing.billing_row("q-x", "answered", base)
        self.assertEqual((row["billed_tokens"], row["billed_ms"], row["measurement_status"]), (13, 8, "measured"))
        for field in ("tokens_used", "duration_ms"):
            row = billing.billing_row("q-x", "answered", dict(base, **{field: None}))
            self.assertEqual(row["measurement_status"], "not_measured")
            self.assertIn(field, row["not_measured_fields"])
            self.assertIsNone(row["billed_tokens"] if field == "tokens_used" else row["billed_ms"])
        for field in billing.OVERHEAD_FIELDS:
            usage = copy.deepcopy(base)
            usage["overhead"][field] = None
            row = billing.billing_row("q-x", "answered", usage)
            self.assertEqual(row["not_measured_fields"], [field])
            self.assertIsNone(row["billed_tokens"] if field.endswith("tokens") else row["billed_ms"])
        row = billing.billing_row("q-x", "error", None)
        self.assertEqual([row[k] for k in ("billed_tokens", "billed_ms", "known_tokens_lower_bound", "attempts")], [None] * 4)

    def test_simulated_usage_is_never_labelled_measured(self):
        # 复核指出：合成样例的用量是模拟臂按题面长度算出来的假数，却被标成 measured、within_caps。
        # 合成模拟运行里没有任何真实用量：数字齐全的记 simulated，缺的记 not_measured，哪里都不许出现 measured。
        def walk(obj, path=()):  # 每个叶子连同它上面一路的键名
            if isinstance(obj, dict):
                for k, v in obj.items():
                    yield from walk(v, (*path, k))
            elif isinstance(obj, list):
                for v in obj:
                    yield from walk(v, path)
            else:
                yield path, obj

        def measured_key(path) -> bool:  # 一路上有哪个键名说“已实测”（不含 not_measured / unmeasured 这类说“没测到”的）
            return any("measured" in k and "not_measured" not in k and "unmeasured" not in k for k in path)

        docs = {
            "deidentified_report": _report(self.scored),
            "custodian_report": read_json(self.scored / "custodian" / "custodian_report.json"),
            "sample_deidentified_report": read_json(sample.SAMPLE_EXPECTED / "report" / "deidentified_report.json"),
            "sample_custodian_report": read_json(sample.SAMPLE_EXPECTED / "custodian" / "custodian_report.json"),
        }
        for name, doc in docs.items():
            seen = 0
            for key, value in walk(doc):
                self.assertNotIn(value, ("measured", "within_caps"), (name, key))
                if measured_key(key):
                    seen += 1
                    self.assertIn(value, (None, 0), (name, key))  # “已实测”的小计与行数：没有就是 null / 0，不放模拟的数
            if name.endswith("deidentified_report"):
                # 这些键确实在，不是因为改了名才查不到：每组 8 个数加 6 项开销小计。
                self.assertEqual(seen, 3 * (8 + 6), name)
        report = docs["deidentified_report"]
        a, b, c = (report["arms"][arm]["billing"] for arm in ARMS)
        for totals in (a, b, c):
            self.assertEqual(totals["usage_basis"], "simulated_not_measured")
        self.assertEqual((b["tokens_measurement_status"], b["ms_measurement_status"], b["cap_check"]), ("simulated", "simulated", "within_caps_simulated"))
        self.assertEqual((b["billed_tokens_total"], b["billed_tokens_simulated_subtotal"], b["rows_tokens_simulated"]), (564, 564, 10))
        # 缺数的仍是 not_measured：simulated 不会把缺的盖过去。
        self.assertEqual((a["tokens_measurement_status"], a["billed_tokens_total"], a["billed_tokens_simulated_subtotal"]), ("not_measured", None, 364))
        self.assertEqual((c["tokens_measurement_status"], c["billed_tokens_total"], c["billed_tokens_simulated_subtotal"]), ("not_measured", None, 594))
        self.assertEqual((a["cap_check"], c["cap_check"]), ("not_measured", "not_measured"))
        statuses = {row["usage_measurement_status"] for item in report["items"] for row in item["arms"].values()}
        self.assertEqual(statuses, {"simulated", "not_measured"})
        # 状态换了名，判分不变：数字齐全的行照常交给 pm-blind，命中数与原先相同（3 / 3 / 6）。
        self.assertEqual([report["arms"][arm]["top1"]["hits"] for arm in ARMS], [3, 3, 6])

    def test_usage_outside_a_simulation_keeps_the_measured_label_and_either_flag_denies_it(self):
        # 非模拟运行里齐全的用量仍记 measured（那是各组自报的数，本层核对不了真假，文档另有说明）。
        doc, config = read_json(_output(self.staged, "B")), _config()
        doc["status"] = config["status"] = "sealed_run"
        totals = billing.arm_billing("B", doc, config)["totals"]
        self.assertEqual((totals["usage_basis"], totals["tokens_measurement_status"], totals["cap_check"]), ("reported_by_arm", "measured", "within_caps"))
        self.assertEqual((totals["billed_tokens_measured_subtotal"], totals["billed_tokens_simulated_subtotal"]), (564, None))
        self.assertEqual((totals["rows_tokens_measured"], totals["rows_tokens_simulated"], totals["retried_rows_measured"]), (10, 0, 1))
        self.assertTrue(all(v is None for v in totals["overhead_simulated_subtotal"].values()))
        self.assertEqual(billing.arm_billing("B", doc, config)["rows"][0]["measurement_status"], "measured")
        # 输出文档和运行配置两处，有一处标着 synthetic_offline_only 就不叫实测。
        for doc_status, config_status in ((SIMULATION_STATUS, "sealed_run"), ("sealed_run", SIMULATION_STATUS)):
            doc["status"], config["status"] = doc_status, config_status
            billed = billing.arm_billing("B", doc, config)
            self.assertEqual(billed["totals"]["tokens_measurement_status"], "simulated", (doc_status, config_status))
            self.assertIsNone(billed["totals"]["billed_tokens_measured_subtotal"])
            self.assertEqual({row["measurement_status"] for row in billed["rows"]}, {"simulated"})

    def test_all_usage_missing_gives_not_measured_rates_not_zero(self):
        run = self.copy("staged")

        def strip(doc):
            for item in doc["items"]:
                item["usage"] = None

        def strip_and_answer(doc):
            strip(doc)
            for item in doc["items"]:
                item["status"] = "answered"  # 原来超时、报错的两行改成“已作答、候选为空”
                item.pop("status_reason", None)  # 作答了的行不许带自报的原因

        _edit(_output(run, "A"), strip)
        _edit(_output(run, "B"), strip_and_answer)
        pipeline.freeze_phase(run, now=NOW)
        self.assertTrue(pipeline.score_phase(run)["integrity_ok"])
        # B 组：十行全部不可测，没有任何一行观察到结果，比率是 null（not_measured），不是 0。
        entry = _report(run)["arms"]["B"]
        for view in ("top1", "topk"):
            self.assertEqual((entry[view]["hits"], entry[view]["denominator_fixed"]), (0, 10))
            self.assertEqual(entry[view]["outcomes"]["unmeasurable"], 10)
            self.assertEqual(entry[view]["denominator_three_arm_observed"], 0)
            self.assertIsNone(entry[view]["rate_fixed"])
            self.assertIsNone(entry[view]["rate_blind_measurable"])
            self.assertIsNone(entry[view]["rate_three_arm_observed"])
        # A 组：八行不可测，另有超时、报错各一行。这两行是观察到的结果（没答出来），
        # 所以固定分母下的比率是 0/10 = 0.0；pm-blind 口径没有可测行，仍是 null。
        entry = _report(run)["arms"]["A"]
        for view in ("top1", "topk"):
            self.assertEqual(entry[view]["hits"], 0)
            self.assertEqual(entry[view]["denominator_fixed"], 10)
            self.assertEqual(entry[view]["outcomes"]["unmeasurable"], 8)
            self.assertEqual(entry[view]["denominator_blind_measurable"], 0)
            self.assertEqual(entry[view]["denominator_three_arm_observed"], 2)
            self.assertEqual(entry[view]["rate_fixed"], 0.0)
            self.assertIsNone(entry[view]["rate_blind_measurable"])
        totals = entry["billing"]
        for key in ("billed_tokens_total", "billed_ms_total", "billed_tokens_measured_subtotal", "known_tokens_lower_bound",
                    "model_tokens_measured_subtotal", "attempts_total", "attempts_measured_subtotal", "tokens_estimated_separate"):
            self.assertIsNone(totals[key], key)
        self.assertEqual(totals["rows_attempts_not_measured"], 10)
        self.assertTrue(all(v is None for v in totals["overhead_measured_subtotal"].values()))
        self.assertEqual(totals["rows_tokens_not_measured"], 10)
        self.assertEqual(entry["content_correct_at_rank1_but_unmeasured"], 3)
        self.assertNotIn('"billed_tokens_total": 0', (run / "report" / "deidentified_report.json").read_text(encoding="utf-8"))

    def test_timeout_is_its_own_category_stays_in_the_denominator_and_is_billed(self):
        run = self.scored
        row = self.item_row(run, "A", "syn-009")
        self.assertEqual((row["status"], row["top1"], row["topk"]), ("timeout", "timeout", "timeout"))
        self.assertEqual(row["billed_ms"], _config()["per_case_time_cap_ms"])
        self.assertGreater(row["billed_tokens"], 0)
        entry = _report(run)["arms"]["A"]
        self.assertEqual(entry["top1"]["outcomes"]["timeout"], 1)
        self.assertEqual(entry["top1"]["denominator_fixed"], 10)
        # 三种分母并列：固定 10；pm-blind 口径把超时、报错、不可测排除在外；#47 口径只排除不可测。
        self.assertEqual(entry["top1"]["denominator_blind_measurable"], 7)
        self.assertEqual(entry["top1"]["denominator_three_arm_observed"], 9)
        self.assertEqual(entry["three_arm_summary"]["timeout"], 1)
        blind_row = next(r for r in read_json(run / "custodian" / "blind" / "A" / "rank1" / "score_report.json")["items"] if r["item_id"] == "syn-009")
        self.assertEqual((blind_row["verdict"], blind_row["unmeasurable_reason"]), ("unmeasurable", "timeout"))
        # 超时行不许带候选。
        bad = self.copy("staged")
        anon = self.anon_of(bad, "syn-009")
        donor = read_json(_output(bad, "B"))["items"][0]["candidates"][0]
        _edit(_output(bad, "A"), lambda d: next(it for it in d["items"] if it["anon_id"] == anon)["candidates"].append(donor))
        self.assertCode("status_candidates_inconsistent", pipeline.freeze_phase, bad, now=NOW)

    def test_refusal_is_its_own_category_and_stays_measurable(self):
        run = self.scored
        row = self.item_row(run, "B", "syn-001")
        self.assertEqual((row["status"], row["top1"], row["topk"]), ("refused", "refused", "refused"))
        self.assertEqual(row["usage_measurement_status"], "simulated")  # 数字齐全，但样例是模拟运行
        entry = _report(run)["arms"]["B"]
        self.assertEqual(entry["top1"]["outcomes"]["refused"], 1)
        self.assertEqual(entry["rank1_blind_verdict_counts"]["refused"], 1)
        self.assertEqual(entry["three_arm_summary"]["refusal"], 1)
        self.assertEqual(entry["top1"]["denominator_blind_measurable"], 9)  # 拒答留在可测分母里
        for rank in range(1, 5):
            responses = read_json(run / "custodian" / "blind" / "B" / f"rank{rank}" / "responses.json")["responses"]
            self.assertEqual(next(r for r in responses if r["item_id"] == "syn-001")["status"], "refused")

    def test_zero_hit_arm_scores_zero_with_denominator_kept(self):
        run = self.copy("staged")

        def all_wrong(doc):
            for item in doc["items"]:
                item["status"] = "answered"
                item.pop("status_reason", None)  # 作答了的行不许带自报的原因
                item["candidates"] = [
                    {"verdict": "derivable", "bridge": {"premises": [], "conclusion": f"NoSuchStatement{rank}"}, "reason_code": None, "explanation": ""}
                    for rank in (1, 2, 3, 4)
                ]
                item["usage"] = {"model_id": doc["model_id"], "tokens_used": 30, "tokens_estimated": None, "duration_ms": 9, "attempts": 1,
                                 "overhead": {name: 0 for name in billing.OVERHEAD_FIELDS}}

        _edit(_output(run, "A"), all_wrong)
        pipeline.freeze_phase(run, now=NOW)
        self.assertTrue(pipeline.score_phase(run)["integrity_ok"])
        entry = _report(run)["arms"]["A"]
        for view in ("top1", "topk"):
            self.assertEqual(entry[view]["hits"], 0)
            self.assertEqual(entry[view]["rate_fixed"], 0.0)  # 可评但全错：记 0，不是 not_measured
            self.assertEqual(entry[view]["denominator_fixed"], 10)
            self.assertEqual(entry[view]["outcomes"]["zero_hit"], 9)
            self.assertEqual(entry[view]["outcomes"]["unmeasurable"], 1)  # 只有未定题不可测
            self.assertEqual(entry[view]["unmeasurable_reasons"], {"item_unqualified": 1})
            self.assertEqual(entry[view]["rate_blind_measurable"], 0.0)
        self.assertEqual(entry["answer_selected_diagnostic"]["items_with_a_correct_candidate_at_any_frozen_rank"], 0)
        self.assertEqual(entry["three_arm_summary"]["valid_solution"], 0)
        self.assertNotIn("success_rate", entry["three_arm_summary"])  # 模拟回放下 #47 的比率不进脱敏报告
        self.assertEqual(entry["billing"]["billed_tokens_total"], 300)
        self.assertEqual(entry["billing"]["cap_check"], "within_caps_simulated")
        self.assertTrue(pipeline.verify_phase(run, write=False)["ok"])

    def test_topk_hits_that_follow_a_false_accept_or_mix_verdicts_are_counted_separately(self):
        # 样例 B 组：两道负例先写了两次“可推出”（误收），第 3 名才写“不可推出”。暂定的 Top-k 规则算命中，
        # 这两个命中单独数出来，读 Top-k 时看得到。
        report = _report(self.scored)
        topk = report["arms"]["B"]["topk"]
        self.assertEqual((topk["hits"], topk["hits_after_false_accept"], topk["hits_with_mixed_verdicts_within_k"]), (7, 2, 3))
        for arm in "AC":
            self.assertEqual(report["arms"][arm]["topk"]["hits_after_false_accept"], 0, arm)
        self.assertEqual(report["arms"]["A"]["topk"]["hits_with_mixed_verdicts_within_k"], 0)  # A 每题只交一条
        # C 组的规则先写“不可推出”再补“可推出”：前 3 名里判定不一致的命中有 4 个，但没有一个排在误收之后。
        self.assertEqual(report["arms"]["C"]["topk"]["hits_with_mixed_verdicts_within_k"], 4)
        self.assertNotIn("hits_after_false_accept", report["arms"]["B"]["top1"])
        for item in report["items"]:  # 逐题不给：误收只可能发生在负例上，逐题标出来等于公开题型
            for arm in ARMS:
                self.assertNotIn("topk_hit_after_false_accept", item["arms"][arm])
        # 零知识枚举：每题都交同样四条（一条乱写的“可推出”，再轮流列三种原因代码）。
        run = self.copy("staged")

        def hedge(doc):
            for item in doc["items"]:
                item["status"] = "answered"
                item.pop("status_reason", None)  # 作答了的行不许带自报的原因
                item["candidates"] = [
                    {"verdict": "derivable", "bridge": {"premises": ["X"], "conclusion": "Y"}, "reason_code": None, "explanation": ""},
                    *({"verdict": "not_derivable", "bridge": None, "reason_code": code, "explanation": ""}
                      for code in ("missing_premise", "circular", "invalid_generalization")),
                ]
                item["usage"] = {"model_id": doc["model_id"], "tokens_used": 10, "tokens_estimated": None, "duration_ms": 10, "attempts": 1,
                                 "overhead": {name: 0 for name in billing.OVERHEAD_FIELDS}}

        _edit(_output(run, "B"), hedge)
        pipeline.freeze_phase(run, now=NOW)
        self.assertTrue(pipeline.score_phase(run)["integrity_ok"])  # 暂定规则下这不算违规
        entry = _report(run)["arms"]["B"]
        self.assertEqual(entry["top1"]["hits"], 0)
        self.assertEqual(entry["topk"]["hits"], 2)  # 两道负例被枚举命中
        self.assertEqual(entry["topk"]["hits_after_false_accept"], 2)  # 两个命中全部带着误收
        self.assertEqual(entry["topk"]["hits_with_mixed_verdicts_within_k"], 2)
        self.assertEqual(entry["rank1_blind_verdict_counts"]["false_accept"], 3)
        # 规则本身（替身模块）：
        hit = {"verdict": "correct", "detail": "right_rejection"}
        false_accept = {"verdict": "false_accept", "detail": "false_accept"}
        wrong = {"verdict": "wrong", "detail": "wrong_reason"}
        outcome = int2_standin.classify([false_accept, hit], 3, None, ["derivable", "not_derivable"])
        self.assertEqual((outcome["topk"], outcome["topk_hit_after_false_accept"], outcome["topk_hit_with_mixed_verdicts"]), ("hit", True, True))
        # PR #63 的作者答复里举的例子（文档 9.7 第 11 条）：第 1 名误收、第 2 名命中，k = 2。
        # Top-1 不中，Top-2 命中，并带“首个正确名次之前有误收”的标记。
        outcome = int2_standin.classify([false_accept, hit], 2, None, ["derivable", "not_derivable"])
        self.assertEqual((outcome["top1"], outcome["topk"], outcome["first_correct_rank"]), ("zero_hit", "hit", 2))
        self.assertTrue(outcome["topk_hit_after_false_accept"])
        outcome = int2_standin.classify([wrong, hit], 3, None, ["not_derivable", "not_derivable"])
        self.assertEqual((outcome["topk"], outcome["topk_hit_after_false_accept"], outcome["topk_hit_with_mixed_verdicts"]), ("hit", False, False))
        outcome = int2_standin.classify([hit, false_accept], 3, None, ["not_derivable", "derivable"])
        self.assertEqual((outcome["topk_hit_after_false_accept"], outcome["topk_hit_with_mixed_verdicts"]), (False, True))
        outcome = int2_standin.classify([false_accept, wrong, wrong, hit], 3, None, ["derivable"] + ["not_derivable"] * 3)
        self.assertEqual((outcome["topk"], outcome["topk_hit_after_false_accept"]), ("zero_hit", False))  # 没命中就不计

    def test_three_arm_rates_and_intervals_are_omitted_for_simulated_runs(self):
        # #47 的 summarize / paired 直接给出比率、差值和置信区间；规则模拟输出上这些数没有含义。
        report = _report(self.scored)
        for arm in ARMS:
            summary = report["arms"][arm]["three_arm_summary"]
            self.assertEqual(summary["source"], "research.three_arm_replay.summarize")
            self.assertEqual(summary["denominator_rule"], "three_arm_observed_excludes_unmeasurable")
            self.assertEqual(summary["status"], SIMULATION_STATUS)
            self.assertEqual(summary["rates_and_intervals"], "omitted_for_synthetic_offline_only")
            self.assertFalse({"success_rate", "wilson95", "difference"} & set(summary))
            self.assertIn("valid_solution", summary)
        for name in ("A_vs_B", "A_vs_C", "B_vs_C"):
            pair = report["three_arm_paired_top1"][name]
            self.assertNotIn("difference", pair)
            self.assertEqual(set(pair) - {"denominator_rule", "status", "rates_and_intervals"}, {"paired_n", "a_only_valid", "b_only_valid"})
        text = (self.scored / "report" / "deidentified_report.json").read_text(encoding="utf-8")
        for word in ("wilson95", "success_rate", '"difference"'):
            self.assertNotIn(word, text)
        # 非模拟状态下保留 #47 的全部字段，并标明它的分母口径。
        full = scoring.three_arm_public({"valid_solution": 1, "success_rate": 0.5, "wilson95": [0.1, 0.9]}, "sealed_run")
        self.assertEqual(full, {"denominator_rule": "three_arm_observed_excludes_unmeasurable", "status": "sealed_run",
                                "valid_solution": 1, "success_rate": 0.5, "wilson95": [0.1, 0.9]})

    def test_empty_answer_is_zero_hit_not_unmeasurable(self):
        row = self.item_row(self.scored, "C", "syn-005")
        self.assertEqual((row["status"], row["top1"], row["topk"], row["first_correct_rank"]), ("answered", "zero_hit", "zero_hit", None))
        responses = read_json(self.scored / "custodian" / "blind" / "C" / "rank1" / "responses.json")["responses"]
        empty = next(r for r in responses if r["item_id"] == "syn-005")
        self.assertIsNone(empty["verdict"])
        self.assertIsNone(empty["bridge"])
        rank2 = read_json(self.scored / "custodian" / "blind" / "C" / "rank2" / "responses.json")["responses"]
        self.assertFalse([r for r in rank2 if r["item_id"] == "syn-005"])

    def test_projected_blind_documents_are_schema_valid_and_carry_no_adapter_fields(self):
        for arm in ARMS:
            for rank in range(1, 5):
                base = self.scored / "custodian" / "blind" / arm / f"rank{rank}"
                responses = read_json(base / "responses.json")
                self.assertEqual(validate_instance(responses, "documents.schema.json", "#/$defs/ResponsesDoc"), [])
                for response in responses["responses"]:
                    self.assertEqual(validate_instance(response, "response.schema.json"), [])
                self.assertEqual(validate_instance(read_json(base / "frozen.json"), "documents.schema.json", "#/$defs/Frozen"), [])
                self.assertEqual(validate_instance(read_json(base / "score_report.json"), "documents.schema.json", "#/$defs/ScoreReport"), [])
                self.assertEqual(responses["system_id"], _config()["arms"][arm]["system_id"])

    def test_item_unqualified_is_unmeasurable_under_the_inclusive_policy(self):
        for arm in ARMS:
            row = self.item_row(self.scored, arm, "syn-008")
            self.assertEqual((row["top1"], row["reason"]), ("unmeasurable", "item_unqualified"))

    def test_classify_keeps_categories_exclusive(self):
        hit = {"verdict": "correct", "detail": "full_match"}
        miss = {"verdict": "wrong", "detail": "conclusion_mismatch"}
        absent = {"verdict": "unmeasurable", "detail": "no_response", "unmeasurable_reason": "no_response"}
        timeout = {"verdict": "unmeasurable", "detail": "timeout", "unmeasurable_reason": "timeout"}
        self.assertEqual(int2_standin.classify([miss, miss, hit, absent], 3, None)["topk"], "hit")
        self.assertEqual(int2_standin.classify([miss, miss, hit, absent], 2, None)["topk"], "zero_hit")
        self.assertEqual(int2_standin.classify([miss, absent, absent, hit], 3, None)["first_correct_rank"], 4)
        self.assertEqual(int2_standin.classify([hit, hit], 3, "candidate_order_changed")["top1"], "tampered")
        self.assertEqual(int2_standin.classify([timeout, timeout], 3, None)["topk"], "timeout")
        # 超时是观察到的结果，按非命中留在固定分母：全部超时的一组比率是 0.0，与“1 命中 9 超时 = 0.1”同一规则。
        summary = int2_standin.summarize_arm([int2_standin.classify([timeout], 1, None)], 1, 1)
        self.assertEqual((summary["top1"]["rate_fixed"], summary["top1"]["denominator_fixed"]), (0.0, 1))
        nine_timeouts = [int2_standin.classify([hit], 1, None)] + [int2_standin.classify([timeout], 1, None)] * 9
        self.assertEqual(int2_standin.summarize_arm(nine_timeouts, 1, 1)["top1"]["rate_fixed"], 0.1)
        # 只有一行结果都没观察到（全部不可测）时才是 null。
        unmeasured = {"verdict": "unmeasurable", "detail": "missing_usage", "unmeasurable_reason": "missing_usage", "content_verdict": "correct"}
        summary = int2_standin.summarize_arm([int2_standin.classify([unmeasured], 1, None)], 1, 1)
        self.assertIsNone(summary["top1"]["rate_fixed"])
        self.assertEqual(summary["top1"]["denominator_fixed"], 1)


class TestFreezeBinding(_Staged):
    """冻结先于评分：评分绑定保管端留存的回执；INT-2 快照按 `frozen_sha256` 绑定（细节见 `TestInt2Binding`）。"""

    def test_scoring_requires_a_deposited_freeze_receipt(self):
        run = self.copy("staged")
        self.assertCode("held_freeze_receipt_missing", pipeline.score_phase, run)
        run = self.copy("frozen")
        (run / "custodian" / "freeze_receipt.json").unlink()
        self.assertCode("held_freeze_receipt_missing", pipeline.score_phase, run)

    def test_corrupted_held_receipt_stops_scoring(self):
        run = self.copy("frozen")
        _edit(run / "custodian" / "freeze_receipt.json", lambda d: d["arms"]["A"]["items"][0].update(status="refused"))
        self.assertCode("held_freeze_receipt_invalid", pipeline.score_phase, run)
        self.assertCode("held_freeze_receipt_invalid", pipeline.verify_phase, run, write=False)

    def test_every_score_document_embeds_the_freeze_digest(self):
        run = self.scored
        held = read_json(run / "custodian" / "freeze_receipt.json")
        digest = held["freeze_receipt_sha256"]
        self.assertEqual(digest, self.freeze_result["freeze_receipt_sha256"])
        self.assertEqual(_report(run)["bindings"]["freeze_receipt_sha256"], digest)
        self.assertEqual(read_json(run / "custodian" / "custodian_report.json")["freeze_receipt_sha256"], digest)
        for arm in ARMS:
            for rank in range(1, 5):
                base = run / "custodian" / "blind" / arm / f"rank{rank}"
                run_id = scoring.blind_run_id(_config()["study_id"], arm, rank, digest)
                self.assertIn(digest[:16], run_id)
                for name in ("responses", "frozen", "score_report"):
                    self.assertEqual(read_json(base / f"{name}.json")["run_id"], run_id)
        # 回执本身绑定的字段
        for arm in ARMS:
            entry = held["arms"][arm]
            self.assertEqual(entry["k"], 3)
            self.assertEqual(entry["seed"], 400725)
            self.assertEqual(entry["run_config_sha256"], self.published["run_config_sha256"])
            self.assertEqual(entry["arm_pack_sha256"], self.published["arm_pack_sha256"])
            self.assertEqual(entry["release_sha256"], self.published["release_sha256"])
            self.assertEqual(entry["release_policy"]["include_unqualified"], True)
            self.assertEqual(entry["model_version_sha256"], runconfig.model_version_digest(_config(), arm))
            self.assertEqual(entry["anon_ids"], [it["anon_id"] for it in read_json(run / "public" / "arm_pack.json")["items"]])
            self.assertEqual(sorted(entry["output_files"]), ["arm_output.json", "cache/parsed_goals.json"])
            self.assertTrue(all(len(it["candidate_sha256s"]) == it["candidate_count"] for it in entry["items"]))
            binding = entry["int2_binding"]
            snapshot = read_json(run / "frozen" / "int2" / f"{arm}.json")
            self.assertEqual(binding["interface"], ranked_freeze.SCHEMA)
            self.assertEqual(binding["frozen_sha256"], digest_obj(snapshot))
            self.assertEqual(binding["frozen_sha256"], self.freeze_result["int2_frozen_sha256"][arm])
            self.assertEqual(binding["tuple_fields"], ["frozen_sha256", "item_id", "seed", "slot", "candidate_id"])
            self.assertEqual((binding["k"], binding["seed"]), (3, 400725))
            # 元组索引与本层的候选摘要逐条并列。
            for row, item in zip(binding["rows"], entry["items"]):
                self.assertEqual(row["item_id"], item["anon_id"])
                self.assertEqual(len(row["candidate_ids"]), item["candidate_count"])

    def test_a_run_is_frozen_once(self):
        run = self.copy("frozen")
        self.assertCode("already_frozen", pipeline.freeze_phase, run, now=NOW)
        # 删掉评测方的冻结目录、改了输出再冻一次：保管端已有不同的回执，拒绝覆盖。
        shutil.rmtree(run / "frozen")
        _edit(_output(run, "A"), lambda d: d["items"][0]["usage"].update(tokens_used=1))
        self.assertCode("freeze_already_deposited", pipeline.freeze_phase, run, now=NOW)

    def test_report_edits_with_recomputed_digest_fail_recomputation(self):
        run = self.copy("scored")

        def forge(doc):
            doc["arms"]["A"]["top1"]["hits"] = 10
            doc.pop("report_sha256")
            doc["report_sha256"] = digest_obj(doc)

        _edit(run / "report" / "deidentified_report.json", forge)
        verified = pipeline.verify_phase(run)
        self.assertFalse(verified["ok"])
        self.assertEqual(verified["issues"], ["recompute_mismatch: report/deidentified_report.json"])
        self.assertFalse(verified["checks"]["score_recompute_ok"])
        self.assertEqual(read_json(run / "report" / "verify_summary.json")["issue_codes"], ["recompute_mismatch"])

    def test_stored_blind_score_report_edits_fail_both_recompute_and_blind_verify(self):
        run = self.copy("scored")
        path = run / "custodian" / "blind" / "A" / "rank1" / "score_report.json"

        def forge(doc):
            row = next(r for r in doc["items"] if r["verdict"] == "wrong")
            row["verdict"] = "correct"
            doc.pop("report_sha256")
            doc["report_sha256"] = digest_obj(doc)

        _edit(path, forge)
        verified = pipeline.verify_phase(run, write=False)
        self.assertIn("recompute_mismatch: custodian/blind/A/rank1/score_report.json", verified["issues"])
        self.assertTrue(any(i.startswith("blind_verify_failed: A/rank1") and "score_recompute_mismatch" in i for i in verified["issues"]), verified["issues"])
        # 评分发生在另一份冻结回执之下（run_id 对不上）也会被指出。
        run = self.copy("scored")
        _edit(run / "custodian" / "blind" / "B" / "rank2" / "frozen.json", lambda d: d.update(run_id="int3/other/B/rank2/0000000000000000"))
        verified = pipeline.verify_phase(run, write=False)
        self.assertIn("score_not_bound_to_freeze", _codes(verified["issues"]))

    def test_int2_frozen_snapshot_is_bound_by_the_held_digest(self):
        run = self.copy("scored")
        snapshot = read_json(run / "frozen" / "int2" / "B.json")
        self.assertEqual(snapshot["schema"], "pm725.ranked-replay/frozen/v1")
        self.assertNotIn("usage", json.dumps(snapshot))
        self.assertGreater(len(snapshot["rows"][0]["candidates"]), 1)
        # 评分之后有人调换了快照里的候选次序：文件结构仍然合规，但摘要对不上保管端留存的那个。
        _edit(run / "frozen" / "int2" / "B.json", lambda d: d["rows"][0]["candidates"].reverse())
        int2_binding.validate_snapshot(read_json(run / "frozen" / "int2" / pipeline.INT2_PACK_FILE), read_json(run / "frozen" / "int2" / "B.json"))
        verified = pipeline.verify_phase(run, write=False)
        self.assertEqual(
            verified["issues"],
            [
                "int2_frozen_mismatch: B",
                "recompute_mismatch: custodian/custodian_report.json",
                "recompute_mismatch: report/deidentified_report.json",
            ],
        )
        self.assertFalse(verified["checks"]["int2_binding_ok"])
        self.assertTrue(verified["checks"]["frozen_outputs_untampered_ok"])  # 三组输出本身没被动过

    def test_verify_records_which_out_of_band_digests_were_checked_and_what_was_skipped(self):
        run = self.copy("scored")
        freeze_digest, release_digest = self.freeze_result["freeze_receipt_sha256"], self.published["release_sha256"]
        both = pipeline.verify_phase(run, expected_freeze_sha256=freeze_digest, expected_release_sha256=release_digest)
        self.assertEqual((both["ok"], both["anchored"], both["conclusion"]), (True, True, "consistent_with_supplied_freeze_digest"))
        self.assertEqual(
            both["anchors"],
            {
                "freeze_receipt_sha256": {"state": "matched", "expected": freeze_digest},
                "release_sha256": {"state": "matched", "expected": release_digest},
            },
        )
        self.assertEqual((both["checks_executed"], both["checks_skipped"]), (16, []))
        self.assertTrue(both["checks"]["expected_freeze_digest_ok"] and both["checks"]["expected_release_digest_ok"])
        # 写出的复算报告和脱敏结论里都有这些字段；默认 run 的样例就是这一份（两个摘要都给了）。
        self.assertEqual(read_json(run / "custodian" / "verify_report.json"), read_json(sample.SAMPLE_EXPECTED / "custodian" / "verify_report.json"))
        summary = read_json(run / "report" / "verify_summary.json")
        for key in ("anchored", "conclusion", "anchors", "checks", "checks_executed", "checks_skipped"):
            self.assertEqual(summary[key], both[key], key)
        # 只给冻结摘要：算有锚（留存回执里带着 release_sha256，另有 release_mismatch 把关），发布摘要一项如实记为没核对。
        freeze_only = pipeline.verify_phase(run, write=False, expected_freeze_sha256=freeze_digest)
        self.assertEqual((freeze_only["ok"], freeze_only["anchored"]), (True, True))
        self.assertEqual(freeze_only["anchors"]["release_sha256"], {"state": "not_supplied", "expected": None})
        self.assertEqual(freeze_only["checks_skipped"], [{"check": "expected_release_digest_ok", "reason": "expected_release_sha256_not_supplied"}])
        self.assertEqual(freeze_only["checks_executed"], 15)
        # 只给发布摘要：冻结回执没有锚，不算有锚。
        release_only = pipeline.verify_phase(run, write=False, expected_release_sha256=release_digest)
        self.assertEqual((release_only["ok"], release_only["anchored"], release_only["conclusion"]), (True, False, "internally_consistent_only_not_anchored"))
        # 发布摘要对不上：单列一项检查，不再混在 publication_recompute_ok 里。
        wrong = pipeline.verify_phase(run, write=False, expected_freeze_sha256=freeze_digest, expected_release_sha256="0" * 64)
        self.assertEqual(wrong["issues"], ["expected_release_digest_mismatch: recomputed release differs from the digest given out of band"])
        self.assertEqual((wrong["ok"], wrong["conclusion"]), (False, "failed"))
        self.assertFalse(wrong["checks"]["expected_release_digest_ok"])
        self.assertTrue(wrong["checks"]["publication_recompute_ok"])
        # 窄范围：没读 public/ 与 arms/ 的五项检查逐项列为跳过并写明原因；执行数与跳过数一起给。
        narrow = pipeline.verify_phase(run, write=False, custody_only=True)
        self.assertEqual(narrow["checks_executed"], 9)
        self.assertEqual(len(narrow["checks_skipped"]), 7)
        self.assertEqual(
            sorted(s["check"] for s in narrow["checks_skipped"] if s["reason"] == "custody_only_scope_does_not_read_public_or_arms"),
            ["arm_input_leak_ok", "arm_inputs_identical_ok", "arm_outputs_match_frozen_ok", "arms_layout_ok", "public_release_ok"],
        )
        self.assertEqual(set(narrow["checks"]) & {s["check"] for s in narrow["checks_skipped"]}, set())
        self.assertIs(narrow["anchored"], False)
        # 评分一步同样记下有没有给摘要；给对了照常评分。
        again = self.copy("frozen")
        self.assertEqual(pipeline.score_phase(again, expected_freeze_sha256=freeze_digest)["out_of_band_freeze_digest"], "matched")
        self.assertEqual(self.score_result["out_of_band_freeze_digest"], "not_supplied")
        self.assertEqual(tree_files(again / "report"), tree_files(self.scored / "report"))

    def test_verify_exits_zero_only_when_a_supplied_freeze_digest_matches(self):
        # 分支负责人定下的口径：`--expected-freeze-sha256` 保持可选（PR #63 把它的预期摘要设成必填），
        # 不给时 `verify` 退出码 4、`anchored = false`。这里把它钉住：非零、不报通过，而且没有哪条路不带摘要就给 0。
        from research.blind_three_arm import cli
        from research.blind_three_arm.common import EXIT_NOT_ANCHORED

        freeze_digest, release_digest = self.freeze_result["freeze_receipt_sha256"], self.published["release_sha256"]
        self.assertEqual(EXIT_NOT_ANCHORED, 4)
        # 参数确实是可选的，不给就是 None。
        self.assertIsNone(cli.build_parser().parse_args(["verify", "--run-dir", "x"]).expected_freeze_sha256)
        # 退出码只由 ok 与 anchored 决定；0 只在两者都是布尔真时给。
        for (ok, anchored), want in {(True, True): 0, (True, False): 4, (False, True): 3, (False, False): 3}.items():
            self.assertEqual(cli.verify_exit_code({"ok": ok, "anchored": anchored}), want, (ok, anchored))
        for loose in (1, "true", "matched", [True], None):
            self.assertNotEqual(cli.verify_exit_code({"ok": True, "anchored": loose}), 0, loose)
            self.assertNotEqual(cli.verify_exit_code({"ok": loose, "anchored": True}), 0, loose)
        # 没给摘要时核对状态一律是 not_supplied，不论拿去比的值是什么；anchored 只认 matched。
        for actual in (None, "", "0" * 64, freeze_digest):
            self.assertEqual(pipeline.anchor_state(None, actual), {"state": "not_supplied", "expected": None})
        self.assertEqual(pipeline.anchor_state(freeze_digest, freeze_digest)["state"], "matched")

        run = self.copy("scored")

        def call(*flags):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                rc = cli.main(["verify", "--run-dir", str(run), *flags])
            return rc, json.loads(out.getvalue())

        # 一次干净的运行，两种范围、带不带发布摘要都一样：不带冻结摘要是 4，带对了是 0。只带发布摘要不算有锚。
        combos = [
            ("--no-write", *scope, *release)
            for scope in ((), ("--custody-only",))
            for release in ((), ("--expected-release-sha256", release_digest))
        ]
        combos.append(())  # 写盘的那一种：写出的复算报告同样不是通过（见下）
        for flags in combos:
            rc, doc = call(*flags)
            self.assertEqual(rc, 4, flags)
            self.assertEqual((doc["ok"], doc["anchored"], doc["conclusion"]), (True, False, pipeline.CONCLUSION_NOT_ANCHORED), flags)
            self.assertEqual(doc["anchors"]["freeze_receipt_sha256"], {"state": "not_supplied", "expected": None})
            rc, doc = call(*flags, "--expected-freeze-sha256", freeze_digest)
            self.assertEqual(rc, 0, flags)
            self.assertEqual((doc["ok"], doc["anchored"], doc["conclusion"]), (True, True, pipeline.CONCLUSION_ANCHORED), flags)
        written = read_json(run / "custodian" / "verify_report.json")
        self.assertEqual((written["anchored"], written["conclusion"]), (True, pipeline.CONCLUSION_ANCHORED))  # 最后一次写盘带了摘要
        # 给了但对不上（全零、别的摘要、空串、大写）：3，不是 4，更不是 0。
        for wrong in ("0" * 64, release_digest, "", freeze_digest.upper()):
            rc, doc = call("--no-write", "--expected-freeze-sha256", wrong)
            self.assertEqual((rc, doc["ok"], doc["anchored"], doc["conclusion"]), (3, False, False, pipeline.CONCLUSION_FAILED), wrong)
        # 被改过的运行：带不带摘要都是 3。
        _edit(run / "report" / "deidentified_report.json", lambda d: d["arms"]["A"]["top1"].update(hits=9))
        self.assertEqual(call("--no-write")[0], 3)
        self.assertEqual(call("--no-write", "--expected-freeze-sha256", freeze_digest)[0], 3)

    def test_frozen_directory_is_a_closed_tree(self):
        digests = {"expected_freeze_sha256": self.freeze_result["freeze_receipt_sha256"], "expected_release_sha256": self.published["release_sha256"]}
        self.assertEqual(pipeline.frozen_layout_issues(self.scored / "frozen"), [])

        def plant(run: Path) -> None:
            # 多出来的说明文件、多出来的组目录、一份“次序反过来”的 B 组快照，外加把 A 组快照按另一种排版重写（对象没变）。
            (run / "frozen" / "NOTES.txt").write_text("x", encoding="utf-8")
            (run / "frozen" / "arms" / "D").mkdir()
            snapshot = read_json(run / "frozen" / "int2" / "B.json")
            for row in snapshot["rows"]:
                row["candidates"].reverse()
            dump_json(run / "frozen" / "int2" / "B.reordered.json", snapshot)
            original = read_json(run / "frozen" / "int2" / "A.json")
            (run / "frozen" / "int2" / "A.json").write_text(json.dumps(dict(reversed(list(original.items()))), separators=(",", ":")), encoding="utf-8")
            self.assertEqual(digest_obj(read_json(run / "frozen" / "int2" / "A.json")), digest_obj(original))

        want = [
            "frozen_unexpected_file: frozen/NOTES.txt",
            "frozen_unexpected_file: frozen/arms/D",
            "int2_file_rewritten: frozen/int2/A.json",
            "int2_unexpected_file: frozen/int2/B.reordered.json",
        ]
        run = self.copy("frozen")
        plant(run)
        self.assertEqual(sorted(pipeline.frozen_layout_issues(run / "frozen")), want)
        result = pipeline.score_phase(run)
        self.assertFalse(result["integrity_ok"])
        self.assertEqual(result["integrity_issues"], want)
        report = _report(run)
        # 脱敏报告只给代码：文件名是放文件的人起的，不回显。
        self.assertEqual(report["integrity_issues"], ["frozen_unexpected_file", "int2_file_rewritten", "int2_unexpected_file"])
        for arm in ARMS:  # 多出来的文件不改任何计数
            self.assertEqual(report["arms"][arm]["top1"], _report(self.scored)["arms"][arm]["top1"])
        verified = pipeline.verify_phase(run, write=False, **digests)
        self.assertEqual(verified["issues"], want)
        self.assertEqual({k for k, v in verified["checks"].items() if not v}, {"frozen_outputs_untampered_ok", "int2_binding_ok"})
        # 评分之后才放进去的：带齐两个摘要的复算同样不通过。
        run = self.copy("scored")
        plant(run)
        verified = pipeline.verify_phase(run, write=False, custody_only=True, **digests)
        self.assertFalse(verified["ok"])
        self.assertTrue(set(want) <= set(verified["issues"]))
        # 多出来的那份快照解析不到留存的锚。
        planted = read_json(run / "frozen" / "int2" / "B.reordered.json")
        held = read_json(run / "custodian" / "freeze_receipt.json")["arms"]["B"]["int2_binding"]
        row = planted["rows"][0]
        self.assertCode("int2_frozen_mismatch", int2_binding.resolve, planted, expected_sha256=held["frozen_sha256"], item_id=row["item_id"],
                        seed=row["seed"], slot="candidates", candidate_id=row["candidates"][0]["candidate_id"])

    def test_text_that_cannot_be_encoded_is_refused_with_a_code_naming_the_arm(self):
        # JSON 里合法的孤立代理项转义读进来之后编不成 UTF-8。一组写出这样的候选，不能让三组的冻结以回溯结束。
        from research.blind_three_arm import cli

        def poison(doc) -> str:
            item = next(it for it in doc["items"] if any(c["bridge"] for c in it["candidates"]))
            next(c for c in item["candidates"] if c["bridge"])["bridge"]["premises"].append("\ud800")
            return item["anon_id"]

        run = self.copy("staged")
        doc = read_json(_output(run, "B"))
        anon = poison(doc)
        _write_ascii_json(_output(run, "B"), doc)
        err = self.assertCode("arm_output_not_encodable", pipeline.freeze_phase, run, now=NOW)
        self.assertIn(f"B/{anon}", str(err))
        self.assertFalse((run / "frozen").exists())
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["freeze", "--run-dir", str(run), "--now", NOW]), 3)
        printed = json.loads(out.getvalue())
        self.assertEqual(printed["error_code"], "arm_output_not_encodable")
        out.getvalue().encode("ascii")  # 打印出来的东西本身是纯 ASCII
        # 冻结之后才写进去：该组整组记 tampered，另两组照常评分。
        run = self.copy("frozen")
        doc = read_json(_output(run, "B", "frozen"))
        poison(doc)
        _write_ascii_json(_output(run, "B", "frozen"), doc)
        result = pipeline.score_phase(run)
        self.assertIn("arm_output_not_encodable", _codes(result["integrity_issues"]))
        report = _report(run)
        self.assertEqual(report["arms"]["B"]["tamper_code"], "arm_output_not_encodable")
        self.assertEqual(report["arms"]["B"]["top1"]["outcomes"]["tampered"], 10)
        self.assertEqual(report["arms"]["A"]["top1"], _report(self.scored)["arms"]["A"]["top1"])
        # 兜底：阶段函数里别处遇到编不了的文本，也是带代码的拒收（这里放在保管端自己的运行配置里）。
        run = self.copy("frozen")
        config = read_json(run / "custodian" / "run_config.json")
        config["study_id"] = "x\ud800"
        _write_ascii_json(run / "custodian" / "run_config.json", config)
        err = self.assertCode("malformed_document", pipeline.score_phase, run)
        self.assertIn("UnicodeEncodeError", str(err))
        str(err).encode("utf-8")  # 报错文本里不带那段编不了的字符串
        # 冒用保留前缀的拒收带上组、题、名次。
        run = self.copy("staged")
        target = {}

        def reserve(doc):
            item = next(it for it in doc["items"] if len(it["candidates"]) >= 2 and it["candidates"][1]["bridge"])
            item["candidates"][1]["bridge"]["conclusion"] = "pm-int3/no-statement/v1:not_derivable"
            target["anon"] = item["anon_id"]

        _edit(_output(run, "C"), reserve)
        err = self.assertCode("candidate_reserved_marker", pipeline.freeze_phase, run, now=NOW)
        self.assertIn(f"C/{target['anon']}/rank2: ", str(err))

    def test_working_copy_edit_after_freeze_does_not_change_scores_but_is_reported(self):
        run = self.copy("scored")
        _edit(_output(run, "A"), lambda d: d["items"][0]["candidates"].clear())
        verified = pipeline.verify_phase(run, write=False)
        self.assertEqual(verified["issues"], ["arm_output_changed_after_freeze: A"])
        self.assertEqual(verified["recomputed"]["report_sha256"], self.score_result["report_sha256"])

    def test_malformed_arm_outputs_are_rejected_with_specific_codes(self):
        cases = [
            ("arm_output_schema", lambda d: d.update(extra_field=1)),
            ("arm_output_schema", lambda d: d["items"][0].update(rank=1)),
            ("arm_output_schema", lambda d: d["items"][0].update(status="solved")),
            ("candidate_schema", lambda d: d["items"][0]["candidates"][0].update(answer="x")),
            ("candidate_schema", lambda d: d["items"][0]["candidates"][0].update(verdict="maybe")),
            ("candidate_schema", lambda d: d["items"][0]["candidates"][0].update(bridge={"premises": "P", "conclusion": "R"})),
            ("status_label_mismatch", lambda d: d.update(status="real_run")),
        ]
        for code, mutate in cases:
            run = self.copy("staged")
            _edit(_output(run, "B"), mutate)
            self.assertCode(code, pipeline.freeze_phase, run, now=NOW)
        run = self.copy("staged")
        _output(run, "B").write_text("{not json", encoding="utf-8")
        self.assertCode("arm_output_unreadable", pipeline.freeze_phase, run, now=NOW)
        run = self.copy("staged")
        _output(run, "B").unlink()
        self.assertCode("arm_output_missing", pipeline.freeze_phase, run, now=NOW)


class TestArmRejectionAtFreeze(_Staged):
    """一组的输出没过冻结前的检查。

    默认整次停下，三组都不冻结（原先就是这样，没有变）。`record_arm_rejections` 时其余的组照常冻结，
    没过的那一组作为“被拒收”连同检测代码钉在回执里：评分时它不判分，保管端在留作证据的输出上把检查重做一遍。
    这样把另两组做完不需要去动没过的那一组的输出。
    """

    def _cli(self, *argv):
        from research.blind_three_arm import cli

        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = cli.main([str(a) for a in argv])
        return rc, json.loads(out.getvalue())

    def _record(self, run: Path) -> dict:
        return pipeline.freeze_phase(run, now=NOW, expected_release_sha256=self.published["release_sha256"], record_arm_rejections=True)

    @staticmethod
    def _first_complete(doc: dict) -> dict:
        return next(it for it in doc["items"] if it["usage"] and it["usage"]["tokens_used"] is not None and it["status"] == "answered")

    def _over_token_cap(self, run: Path) -> None:
        cap = _config()["per_case_token_cap"]
        _edit(_output(run, "A"), lambda d: self._first_complete(d)["usage"].update(tokens_used=cap + 1))

    def _scenarios(self):
        """复核点名的三种：改预算（超单题 token 上限）、按上限算的超时（耗时超单题上限）、混组（混入带别组 model_id 的一行）。"""
        config = _config()

        def over_time_cap(run):
            _edit(_output(run, "A"), lambda d: self._first_complete(d)["usage"].update(duration_ms=config["per_case_time_cap_ms"] + 1))

        def foreign_row(run):
            donor = read_json(_output(run, "C"))["items"][0]
            _edit(_output(run, "A"), lambda d: d["items"].__setitem__(0, donor))

        return (
            ("over_token_cap", self._over_token_cap, "budget_exceeded"),
            ("over_time_cap", over_time_cap, "budget_exceeded"),
            ("row_from_another_arm", foreign_row, "model_id_mismatch"),
        )

    def test_by_default_a_failing_arm_still_halts_the_freeze_and_the_error_names_the_arm(self):
        for label, break_a, code in self._scenarios():
            with self.subTest(label):
                run = self.copy("staged")
                break_a(run)
                err = self.assertCode(code, pipeline.freeze_phase, run, now=NOW)
                self.assertEqual(err.rejectable_arms, ("A",))
                self.assertFalse((run / "frozen").exists())
                self.assertFalse((run / "custodian" / "freeze_receipt.json").exists())
                # 命令行：退出码和 error_code 与原先相同，另说明是哪一组、什么都没冻结、怎样把拒收记下来。
                rc, out = self._cli("freeze", "--run-dir", run, "--now", NOW)
                self.assertEqual((rc, out["ok"], out["error_code"]), (3, False, code))
                self.assertEqual(out["arm_level_rejection"], {"arms": ["A"], "nothing_frozen": True, "record_with": "freeze --record-arm-rejections"})
                self.assertFalse((run / "frozen").exists())

    def test_recorded_rejection_freezes_the_other_arms_and_binds_the_rejection_in_the_receipt(self):
        from research.blind_three_arm import cli

        baseline = _report(self.scored)
        for label, break_a, code in self._scenarios():
            with self.subTest(label):
                run = self.copy("staged")
                break_a(run)
                frozen = self._record(run)
                self.assertEqual(sorted(frozen["arm_rejections"]), ["A"])
                self.assertEqual((frozen["arm_rejections"]["A"]["code"], frozen["arm_rejections"]["A"]["evidence_copied"]), (code, True))
                # 另两组照常冻结：冻结记录、快照、冻结副本都与没有人被拒收时相同。
                for arm in "BC":
                    self.assertEqual(frozen["arm_freeze_sha256"][arm], self.freeze_result["arm_freeze_sha256"][arm])
                    self.assertEqual(frozen["int2_frozen_sha256"][arm], self.freeze_result["int2_frozen_sha256"][arm])
                    self.assertEqual(tree_files(run / "frozen" / "arms" / arm), tree_files(self.frozen / "frozen" / "arms" / arm))
                    self.assertEqual(
                        (run / "frozen" / "int2" / f"{arm}.json").read_bytes(), (self.frozen / "frozen" / "int2" / f"{arm}.json").read_bytes()
                    )
                # 被拒收的组：回执里是一条拒收记录，进回执摘要；它当时的输出原样留作证据；没有快照。
                self.assertIsNone(frozen["int2_frozen_sha256"]["A"])
                self.assertNotEqual(frozen["freeze_receipt_sha256"], self.freeze_result["freeze_receipt_sha256"])
                held_bytes = (run / "custodian" / "freeze_receipt.json").read_bytes()
                self.assertEqual(held_bytes, (run / "frozen" / "freeze_receipt.json").read_bytes())
                receipt = json.loads(held_bytes)
                self.assertEqual(receipt["freeze_receipt_sha256"], frozen["freeze_receipt_sha256"])
                self.assertEqual(freeze_mod.receipt_self_issues(receipt), [])
                self.assertEqual(freeze_mod.rejected_arms(receipt), ("A",))
                entry = receipt["arms"]["A"]
                self.assertEqual(
                    (entry["schema"], entry["state"], entry["rejection_code"], entry["evidence_copied"]),
                    ("pm-int3/arm-freeze-rejected/v1", "rejected_at_freeze", code, True),
                )
                self.assertEqual(entry["output_files"], tree_files(run / "arms" / "A" / "output"))
                self.assertEqual(tree_files(run / "frozen" / "arms" / "A"), entry["output_files"])
                self.assertFalse((run / "frozen" / "int2" / "A.json").exists())
                # 回执里只有检测代码，没有报错原文（原文可能带这一组自己写的文本）。
                self.assertFalse({"detail", "error", "items", "int2_binding"} & set(entry))
                # 评分：被拒收的组不判分，整组记 tampered，原因是回执里的代码；另两组的数与没有这回事时相同。
                scored = pipeline.score_phase(run, expected_freeze_sha256=frozen["freeze_receipt_sha256"])
                self.assertFalse(scored["integrity_ok"])
                report = _report(run)
                self.assertEqual(report["integrity_issues"], ["arm_rejected_at_freeze: A", f"{code}: A"])
                a = report["arms"]["A"]
                self.assertEqual((a["tamper_code"], a["int2_binding"]), (code, None))
                self.assertEqual(
                    a["freeze_rejection"], {"state": "rejected_at_freeze", "code": code, "evidence": "frozen_copy", "custodian_recheck": "reproduced"}
                )
                for view in ("top1", "topk"):
                    self.assertEqual((a[view]["hits"], a[view]["denominator_fixed"], a[view]["outcomes"]["tampered"]), (0, 10, 10))
                self.assertEqual(
                    (a["billing"]["billed_tokens_total"], a["billing"]["tokens_measurement_status"], a["billing"]["reason"]),
                    (None, "not_measured", "arm_output_rejected"),
                )
                self.assertFalse((run / "custodian" / "blind" / "A").exists())
                self.assertTrue(all(row["top1"] == "tampered" and row["reason"] == code for row in _custodian_rows(run, "A").values()))
                for arm in "BC":
                    for key in ("top1", "topk", "billing", "rank1_blind_verdict_counts", "answer_selected_diagnostic", "int2_binding"):
                        self.assertEqual(report["arms"][arm][key], baseline["arms"][arm][key], (arm, key))
                    self.assertEqual((report["arms"][arm]["tamper_code"], report["arms"][arm]["freeze_rejection"]), (None, None))
                    self.assertEqual(_custodian_rows(run, arm), _custodian_rows(self.scored, arm))
                # 复算：重算结果与盘上逐字节相同，但有一组被拒收的运行不报通过（带齐摘要也是退出码 3）。
                verified = pipeline.verify_phase(
                    run, expected_freeze_sha256=frozen["freeze_receipt_sha256"], expected_release_sha256=self.published["release_sha256"], write=False
                )
                self.assertEqual((verified["ok"], verified["anchored"], cli.verify_exit_code(verified)), (False, True, 3))
                self.assertEqual(sorted(k for k, v in verified["checks"].items() if not v), ["frozen_outputs_untampered_ok"])
                self.assertEqual(_codes(verified["issues"]), {"arm_rejected_at_freeze", code})

    def test_a_recorded_rejection_cannot_be_undone_or_quietly_altered_after_the_freeze(self):
        base = self.copy("staged")
        self._over_token_cap(base)
        frozen = self._record(base)

        def fresh() -> Path:
            dst = self.tmp / f"undo-{len(list(self.tmp.iterdir()))}"
            shutil.copytree(base, dst)
            return dst

        # 1) 把留作证据的那份输出换成一份合规的：仍然不判分，另报证据被动过。
        run = fresh()
        shutil.copy(_output(self.staged, "A"), _output(run, "A", "frozen"))
        self.assertIn("rejection_evidence_changed_after_freeze: A", pipeline.score_phase(run)["integrity_issues"])
        a = _report(run)["arms"]["A"]
        self.assertEqual((a["top1"]["hits"], a["topk"]["hits"], a["top1"]["outcomes"]["tampered"], a["tamper_code"]), (0, 0, 10, "budget_exceeded"))
        self.assertEqual(a["freeze_rejection"]["custodian_recheck"], "not_possible_evidence_changed")
        # 2) 给被拒收的组补一份快照：报出来，照样不判分。
        run = fresh()
        shutil.copy(self.frozen / "frozen" / "int2" / "A.json", run / "frozen" / "int2" / "A.json")
        self.assertIn("int2_unexpected_file: A", pipeline.score_phase(run)["integrity_issues"])
        self.assertEqual(_report(run)["arms"]["A"]["top1"]["hits"], 0)
        # 3) 留存回执里的拒收条目被改成不是检测代码的文本并重算摘要：回执不合规，评分停下。
        run = fresh()

        def relock(receipt, mutate):
            mutate(receipt["arms"]["A"])
            receipt["arms"]["A"] = with_digest(receipt["arms"]["A"], "arm_freeze_sha256")
            receipt["arm_freeze_sha256"]["A"] = receipt["arms"]["A"]["arm_freeze_sha256"]
            return with_digest(receipt, "freeze_receipt_sha256")

        for mutate in (
            lambda e: e.update(rejection_code="not a code: <b>arm text</b>"),
            lambda e: e.update(arm="B"),
            lambda e: e.update(output_files=None),
            lambda e: e.update(evidence_copied=False),  # 说没留证据，却带着文件清单
            lambda e: e.update(int2_binding={"frozen_sha256": "0" * 64}),  # 拒收条目不该有的键
            lambda e: e.update(output_files={}),  # 清单换了，清单摘要没换
        ):
            dump_json(run / "custodian" / "freeze_receipt.json", relock(read_json(base / "custodian" / "freeze_receipt.json"), mutate))
            err = self.assertCode("held_freeze_receipt_invalid", pipeline.score_phase, run)
            self.assertIn("freeze_receipt_schema", str(err))
        # 4) 整份换掉：冻结目录和两份回执都换成“三组都没被拒收”的那一套。目录内自洽，
        #    只有冻结当时另行留存的摘要对不上（与换掉留存回执的其它情形相同，见 TestReorder）。
        run = fresh()
        shutil.rmtree(run / "frozen")
        shutil.copytree(self.frozen / "frozen", run / "frozen")
        shutil.copy(self.frozen / "custodian" / "freeze_receipt.json", run / "custodian" / "freeze_receipt.json")
        self.assertCode("expected_freeze_digest_mismatch", pipeline.score_phase, run, expected_freeze_sha256=frozen["freeze_receipt_sha256"])

    def test_custodian_redoes_the_check_behind_a_recorded_rejection(self):
        # 评测方给一份合规的输出记了一条拒收（手工拼回执，摘要自洽）。保管端不照单全收：
        # 在证据上重做检查，做不出那个代码，另报一条。这一组仍然不判分：留存回执里的拒收撤不掉。
        run = self.copy("staged")
        release, config = read_json(run / "public" / "release.json"), read_json(run / "public" / "run_config.json")
        pack_view = int2_binding.build_pack_view(read_json(run / "public" / "arm_pack.json"), config, release)
        dump_json(run / "frozen" / "int2" / pipeline.INT2_PACK_FILE, pack_view)
        freezes = {}
        for arm in ARMS:
            source = run / "arms" / arm / "output"
            files = tree_files(source)
            for rel in files:
                target = run / "frozen" / "arms" / arm / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((source / rel).read_bytes())
            if arm == "B":
                freezes[arm] = freeze_mod.build_arm_rejection(arm, "budget_exceeded", run_config=config, release=release, output_files=files)
                continue
            freezes[arm], snapshot = freeze_mod.build_arm_freeze(
                read_json(source / "arm_output.json"), run_config=config, release=release, output_files=files, pack_view=pack_view
            )
            dump_json(run / "frozen" / "int2" / f"{arm}.json", snapshot)
        receipt = freeze_mod.build_receipt(freezes, frozen_at=NOW, release=release)
        for where in ("frozen", "custodian"):
            dump_json(run / where / "freeze_receipt.json", receipt)
        scored = pipeline.score_phase(run)
        self.assertEqual(
            _codes(scored["integrity_issues"]), {"arm_rejected_at_freeze", "budget_exceeded", "freeze_rejection_not_reproduced"}
        )
        report, baseline = _report(run), _report(self.scored)
        self.assertIn("freeze_rejection_not_reproduced: B", report["integrity_issues"])
        b = report["arms"]["B"]
        self.assertEqual(b["freeze_rejection"]["custodian_recheck"], "not_reproduced")
        self.assertEqual((b["top1"]["hits"], b["topk"]["hits"], b["top1"]["outcomes"]["tampered"]), (0, 0, 10))
        for arm in "AC":
            self.assertEqual(report["arms"][arm]["top1"], baseline["arms"][arm]["top1"])

    def test_cross_arm_findings_reject_both_arms_and_a_copied_cache_only_its_holder(self):
        baseline, config = _report(self.scored), _config()

        def replay_a_as_b(run):  # 把 A 的输出整份改标签当 B 交
            doc = read_json(_output(run, "A"))
            doc.update(arm="B", system_id=config["arms"]["B"]["system_id"], model_id=config["arms"]["B"]["model_id"],
                       cache_namespace=read_json(_output(run, "B"))["cache_namespace"])
            for item in doc["items"]:
                if item["usage"]:
                    item["usage"]["model_id"] = config["arms"]["B"]["model_id"]
            dump_json(_output(run, "B"), doc)

        def same_bytes(run):  # 两组的输出文件是同一份字节
            shutil.copy(_output(run, "A"), _output(run, "B"))

        # 分不出谁抄谁的两种：两组都拒收，第三组照常冻结、照常评分。
        for label, breaker, code in (("replay", replay_a_as_b, "cross_arm_replayed_output"), ("same_bytes", same_bytes, "cross_arm_shared_artifact")):
            with self.subTest(label):
                run = self.copy("staged")
                breaker(run)
                err = self.assertCode(code, pipeline.freeze_phase, run, now=NOW)
                self.assertEqual(err.rejectable_arms, ("A", "B"))
                self.assertFalse((run / "frozen").exists())
                frozen = self._record(run)
                self.assertEqual({arm: r["code"] for arm, r in frozen["arm_rejections"].items()}, {"A": code, "B": code})
                self.assertEqual(frozen["arm_freeze_sha256"]["C"], self.freeze_result["arm_freeze_sha256"]["C"])
                pipeline.score_phase(run)
                report = _report(run)
                for arm in "AB":
                    self.assertEqual(report["arms"][arm]["freeze_rejection"]["custodian_recheck"], "reproduced", arm)
                    self.assertEqual((report["arms"][arm]["top1"]["hits"], report["arms"][arm]["tamper_code"]), (0, code))
                self.assertEqual((report["arms"]["C"]["top1"], report["arms"]["C"]["tamper_code"]), (baseline["arms"]["C"]["top1"], None))
        # 一组先因为别的原因被拒收，另一组的内容又与它整份相同：同样分不出谁抄谁，另一组也记，
        # 保管端在两份证据上重做得出各自的代码。被拒收那组的文档形状不对到比不了时，不牵连别的组。
        run = self.copy("staged")
        replay_a_as_b(run)
        _edit(_output(run, "A"), lambda d: d.update(system_id="someone-else"))
        self.assertCode("system_id_mismatch", pipeline.freeze_phase, run, now=NOW)
        frozen = self._record(run)
        self.assertEqual(
            {arm: r["code"] for arm, r in frozen["arm_rejections"].items()}, {"A": "system_id_mismatch", "B": "cross_arm_replayed_output"}
        )
        pipeline.score_phase(run)
        report = _report(run)
        self.assertEqual([report["arms"][arm]["freeze_rejection"]["custodian_recheck"] for arm in "AB"], ["reproduced", "reproduced"])
        self.assertEqual((report["arms"]["C"]["top1"], report["arms"]["C"]["tamper_code"]), (baseline["arms"]["C"]["top1"], None))
        run = self.copy("staged")
        _edit(_output(run, "A"), lambda d: d.update(items="not a list"))
        frozen = self._record(run)
        self.assertEqual(sorted(frozen["arm_rejections"]), ["A"])
        scored = pipeline.score_phase(run)
        self.assertEqual(_codes(scored["integrity_issues"]), {"arm_rejected_at_freeze", frozen["arm_rejections"]["A"]["code"]})
        report = _report(run)
        self.assertEqual(report["arms"]["A"]["freeze_rejection"]["custodian_recheck"], "reproduced")
        for arm in "BC":
            self.assertEqual((report["arms"][arm]["top1"], report["arms"][arm]["tamper_code"]), (baseline["arms"][arm]["top1"], None))
        # 说得清是谁的：B 的缓存目录里放了 A 命名空间的缓存。只有 B 被拒收；被拷走缓存的 A 不受牵连，
        # 冻结时如此，保管端评分时也如此。第二种里 B 的输出文档同时读不了（保管端对它的目录检查因此走不到）。
        for label, garble in (("cache_copy", False), ("cache_copy_and_unreadable_output", True)):
            with self.subTest(label):
                run = self.copy("staged")
                shutil.copy(run / "arms" / "A" / "output" / "cache" / "parsed_goals.json", run / "arms" / "B" / "output" / "cache" / "from_a.json")
                if garble:
                    _output(run, "B").write_text("{not json", encoding="utf-8")
                frozen = self._record(run)
                self.assertEqual({arm: r["code"] for arm, r in frozen["arm_rejections"].items()}, {"B": "cross_arm_cache_namespace"})
                scored = pipeline.score_phase(run)
                report = _report(run)
                self.assertEqual(report["arms"]["B"]["freeze_rejection"]["custodian_recheck"], "reproduced")
                for arm in "AC":
                    self.assertEqual((report["arms"][arm]["top1"], report["arms"][arm]["tamper_code"]), (baseline["arms"][arm]["top1"], None), arm)
                self.assertFalse([i for i in scored["integrity_issues"] if ": A" in i or ": C" in i])

    def test_evidence_that_cannot_be_listed_is_recorded_as_not_copied(self):
        run = self.copy("staged")
        link = run / "arms" / "A" / "output" / "cache" / "linked.json"
        try:
            os.symlink(run / "arms" / "B" / "output" / "cache" / "parsed_goals.json", link)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"本机无创建符号链接权限，无法构造这一种情况：{exc.__class__.__name__}")
        self.assertEqual(self.assertCode("symlink_rejected", pipeline.freeze_phase, run, now=NOW).rejectable_arms, ("A",))
        frozen = self._record(run)
        self.assertEqual(frozen["arm_rejections"]["A"]["code"], "symlink_rejected")
        self.assertIs(frozen["arm_rejections"]["A"]["evidence_copied"], False)
        entry = read_json(run / "custodian" / "freeze_receipt.json")["arms"]["A"]
        self.assertEqual((entry["evidence_copied"], entry["output_files"]), (False, {}))
        # 带符号链接的目录不往冻结目录里拷（不顺着链接读别组的文件）：这一组的冻结目录是空的。
        self.assertTrue((run / "frozen" / "arms" / "A").is_dir())
        self.assertEqual(list((run / "frozen" / "arms" / "A").iterdir()), [])
        pipeline.score_phase(run)
        report, baseline = _report(run), _report(self.scored)
        self.assertEqual(
            report["arms"]["A"]["freeze_rejection"],
            {"state": "rejected_at_freeze", "code": "symlink_rejected", "evidence": "not_copied", "custodian_recheck": "not_possible_evidence_not_copied"},
        )
        self.assertEqual((report["arms"]["A"]["top1"]["hits"], report["arms"]["A"]["top1"]["outcomes"]["tampered"]), (0, 10))
        for arm in "BC":
            self.assertEqual((report["arms"][arm]["top1"], report["arms"][arm]["tamper_code"]), (baseline["arms"][arm]["top1"], None))
        # 之后往那个空目录里放一份输出：证据清单对不上，照样不判分。
        shutil.copy(_output(self.staged, "A"), _output(run, "A", "frozen"))
        self.assertIn("rejection_evidence_changed_after_freeze: A", pipeline.score_phase(run)["integrity_issues"])
        self.assertEqual(_report(run)["arms"]["A"]["top1"]["hits"], 0)

    def test_checks_that_are_not_about_one_arms_output_halt_even_when_recording(self):
        from unittest import mock

        def public_config(run):
            _edit(run / "public" / "run_config.json", lambda d: d.update(per_case_token_cap=10**6))

        def arm_input(run):
            _edit(run / "arms" / "A" / "input" / "arm_pack.json", lambda d: d["items"][0]["task"].update(goal="theorem swapped : True"))

        def arms_layout(run):
            (run / "arms" / "shared").mkdir()

        for label, breaker, code in (
            ("public_run_config", public_config, "run_config_mismatch"),
            ("arm_input", arm_input, "arm_input_mismatch"),
            ("arms_layout", arms_layout, "arms_unexpected_entry"),
        ):
            with self.subTest(label):
                run = self.copy("staged")
                breaker(run)
                err = self.assertCode(code, pipeline.freeze_phase, run, now=NOW, record_arm_rejections=True)
                self.assertFalse(hasattr(err, "rejectable_arms"))
                self.assertFalse((run / "frozen").exists())
        run = self.copy("staged")
        self.assertCode("expected_release_digest_mismatch", pipeline.freeze_phase, run, now=NOW, expected_release_sha256="0" * 64, record_arm_rejections=True)
        self.assertCode("already_frozen", pipeline.freeze_phase, self.copy("frozen"), now=NOW, record_arm_rejections=True)

        # INT-2 接口变了不是哪一组的问题：不记到任何一组头上，整次停下，不留冻结目录。
        def reject(pack, frozen):
            raise ValueError("a rule this adapter does not know")

        with mock.patch.dict(sys.modules, _fake_ranked_replay(validate=reject)):
            run = self.copy("staged")
            err = self.assertCode("int2_interface_drift", pipeline.freeze_phase, run, now=NOW, record_arm_rejections=True)
            self.assertFalse(hasattr(err, "rejectable_arms"))
            self.assertFalse((run / "frozen").exists())

    def test_recording_changes_nothing_when_every_arm_passes(self):
        run = self.copy("staged")
        result = self._record(run)
        self.assertEqual((result["arm_rejections"], self.freeze_result["arm_rejections"]), ({}, {}))
        self.assertEqual(result["freeze_receipt_sha256"], self.freeze_result["freeze_receipt_sha256"])
        self.assertEqual(tree_files(run / "frozen"), tree_files(self.frozen / "frozen"))
        self.assertEqual((run / "custodian" / "freeze_receipt.json").read_bytes(), (self.frozen / "custodian" / "freeze_receipt.json").read_bytes())
        self.assertEqual(result["freeze_receipt_sha256"], "92eede02650469c0bec4007b26750c112f6f5d554ec001851990f7a55c74e024")  # 文档里的样例值
        run = self.copy("staged")
        rc, out = self._cli("freeze", "--run-dir", run, "--now", NOW, "--record-arm-rejections")
        self.assertEqual((rc, out["arm_rejections"], out["freeze_receipt_sha256"]), (0, {}, result["freeze_receipt_sha256"]))
        self.assertFalse({"ok", "error_code"} & set(out))

    def test_cli_freeze_score_and_verify_all_exit_3_once_an_arm_is_rejected(self):
        run = self.copy("staged")
        self._over_token_cap(run)
        release = self.published["release_sha256"]
        rc, out = self._cli("freeze", "--run-dir", run, "--now", NOW, "--expected-release-sha256", release, "--record-arm-rejections")
        self.assertEqual((rc, out["ok"], out["error_code"]), (3, False, "arm_rejected_at_freeze"))
        self.assertEqual((out["arm_rejections"]["A"]["code"], out["arm_rejections"]["A"]["evidence_copied"]), ("budget_exceeded", True))
        self.assertIn("per-case budget exceeded", out["arm_rejections"]["A"]["detail"])
        self.assertEqual(out["int2_validator"], int2_binding.VALIDATOR_LABEL)
        self.assertNotIn("int2_validator_stdout_only", out)
        digest = out["freeze_receipt_sha256"]
        self.assertEqual(read_json(run / "custodian" / "freeze_receipt.json")["freeze_receipt_sha256"], digest)
        rc, out = self._cli("score", "--run-dir", run, "--expected-freeze-sha256", digest)
        self.assertEqual((rc, out["integrity_ok"], out["out_of_band_freeze_digest"]), (3, False, "matched"))
        self.assertTrue((run / "report" / "deidentified_report.json").is_file())
        anchors = ("--expected-freeze-sha256", digest, "--expected-release-sha256", release)
        rc, out = self._cli("verify", "--run-dir", run, "--no-write", *anchors)
        self.assertEqual((rc, out["ok"], out["anchored"], out["conclusion"]), (3, False, True, pipeline.CONCLUSION_FAILED))
        # 不带摘要也是 3，不是 4：有一组被拒收的运行不会落到“目录内自洽”那一档。
        self.assertEqual(self._cli("verify", "--run-dir", run, "--no-write")[0], 3)
        self.assertEqual(self._cli("verify", "--run-dir", run, "--no-write", "--custody-only", *anchors)[0], 3)
        # 一轮只冻结一次：记过拒收之后不能再冻结一遍把它盖掉。
        rc, out = self._cli("freeze", "--run-dir", run, "--now", NOW)
        self.assertEqual((rc, out["error_code"]), (3, "already_frozen"))

    def test_a_malformed_or_unreadable_arm_is_recorded_too_instead_of_stopping_the_other_arms(self):
        from unittest import mock

        real_validate, real_tree = arm_io.validate_arm_output, arm_io.check_arm_output_tree

        def bad_shape(doc, arm, **kwargs):  # 一组的文档形状不对到校验函数自己抛 TypeError 的程度
            if arm == "A":
                raise TypeError("list indices must be integers")
            return real_validate(doc, arm, **kwargs)

        def unreadable(root, arm, run_config):  # 一组的输出目录里有读不了的文件
            if arm == "C":
                raise PermissionError(13, "Permission denied")
            return real_tree(root, arm, run_config)

        run = self.copy("staged")
        with mock.patch.object(arm_io, "validate_arm_output", bad_shape):
            # 默认：与原先相同，整次以 malformed_document 停下。
            self.assertCode("malformed_document", pipeline.freeze_phase, run, now=NOW)
            self.assertFalse((run / "frozen").exists())
            frozen = self._record(run)
        self.assertEqual({arm: r["code"] for arm, r in frozen["arm_rejections"].items()}, {"A": "malformed_document"})
        self.assertEqual(frozen["arm_rejections"]["A"]["detail"], "TypeError")  # 不回显异常文本
        run = self.copy("staged")
        with mock.patch.object(arm_io, "check_arm_output_tree", unreadable):
            with self.assertRaises(PermissionError):  # 默认：与原先相同
                pipeline.freeze_phase(run, now=NOW)
            self.assertFalse((run / "frozen").exists())
            frozen = self._record(run)
        self.assertEqual({arm: r["code"] for arm, r in frozen["arm_rejections"].items()}, {"C": "file_unreadable"})
        for arm in "AB":
            self.assertEqual(frozen["arm_freeze_sha256"][arm], self.freeze_result["arm_freeze_sha256"][arm])


def _all_keys(obj) -> set:
    if isinstance(obj, dict):
        return set(obj).union(*(_all_keys(v) for v in obj.values()))
    if isinstance(obj, list):
        return set().union(*(_all_keys(v) for v in obj))
    return set()


def _first_row(frozen: dict, predicate) -> dict:
    return next(row for row in frozen["rows"] if predicate(row))


def _answered(frozen: dict) -> dict:
    return _first_row(frozen, lambda row: row["candidates"])


def _unanswered(frozen: dict) -> dict:
    return _first_row(frozen, lambda row: not row["candidates"])


def _valid_simple(frozen: dict) -> dict:
    return {**copy.deepcopy(_answered(frozen)["candidates"][0]), "candidate_id": "simple"}


# `(名字, 改法(pack, frozen), 改完之后是否仍应被接受)`。每一条都从一份合规的样例快照出发，只改一处。
# 这张表是 `research.ranked_replay.freeze.validate` 规则的逐条对照（PR #63，合入 dev 时与 353b662 逐字节相同）：
# 真实校验函数必须给出表里的结论；经适配层调用时，每一种拒收都是 `int2_snapshot_invalid`。
# 镜像删除之前，同一张表另由镜像给出过一遍结论，两边逐条一致（文档 9.5 的记录）。
SNAPSHOT_TAMPER_CASES = [
    ("untouched", lambda p, f: None, True),
    ("simple_may_be_a_candidate", lambda p, f: _answered(f).update(simple=_valid_simple(f)), True),
    ("unanswered_may_be_verification_pending", lambda p, f: _unanswered(f).update(status="verification_pending"), True),
    ("unanswered_may_be_unmeasurable", lambda p, f: _unanswered(f).update(status="unmeasurable"), True),
    ("path_evidence_may_be_given", lambda p, f: _answered(f)["candidates"][0].update(path_node_ids=["n1", "n2"]), True),
    ("extra_top_level_key", lambda p, f: f.update(frozen_sha256="0" * 64), False),
    ("self_reported_status_key", lambda p, f: f.update(status="synthetic_offline_only"), False),
    ("missing_top_level_key", lambda p, f: f.pop("model_id"), False),
    ("wrong_schema", lambda p, f: f.update(schema="pm-int3/int2-standin/v1"), False),
    ("wrong_pack_digest", lambda p, f: f.update(pack_sha256="1" * 64), False),
    ("pack_changed_under_the_snapshot", lambda p, f: p.update(status="other"), False),
    ("blank_run_id", lambda p, f: f.update(run_id="  "), False),
    ("run_id_not_text", lambda p, f: f.update(run_id=7), False),
    ("blank_model_id", lambda p, f: f.update(model_id=""), False),
    ("version_digest_uppercase", lambda p, f: f.update(version_sha256="A" * 64), False),
    ("version_digest_short", lambda p, f: f.update(version_sha256="a" * 63), False),
    ("version_digest_trailing_newline", lambda p, f: f.update(version_sha256="a" * 64 + "\n"), False),
    ("k_zero", lambda p, f: f.update(k=0), False),
    ("k_boolean", lambda p, f: f.update(k=True), False),
    ("k_float", lambda p, f: f.update(k=3.0), False),
    ("k_text", lambda p, f: f.update(k="3"), False),
    ("row_dropped", lambda p, f: f["rows"].pop(), False),
    ("row_repeated", lambda p, f: f["rows"].append(copy.deepcopy(f["rows"][0])), False),
    ("row_replaced_by_a_copy", lambda p, f: f["rows"].__setitem__(1, copy.deepcopy(f["rows"][0])), False),
    ("rows_exchanged", lambda p, f: f["rows"].reverse(), False),
    ("row_item_id_changed", lambda p, f: f["rows"][0].update(item_id="q-00000000000000000000"), False),
    ("row_seed_changed", lambda p, f: f["rows"][0].update(seed=f["rows"][0]["seed"] + 1), False),
    ("row_seed_boolean", lambda p, f: f["rows"][0].update(seed=True), False),
    ("row_seed_text", lambda p, f: f["rows"][0].update(seed=str(f["rows"][0]["seed"])), False),
    ("row_extra_key", lambda p, f: f["rows"][0].update(usage=None), False),
    ("row_missing_simple", lambda p, f: f["rows"][0].pop("simple"), False),
    ("status_error_is_not_in_the_vocabulary", lambda p, f: _unanswered(f).update(status="error"), False),
    ("status_tampered_is_not_in_the_vocabulary", lambda p, f: _unanswered(f).update(status="tampered"), False),
    ("status_not_text", lambda p, f: _unanswered(f).update(status=None), False),
    ("answered_without_candidates", lambda p, f: _unanswered(f).update(status="answered"), False),
    ("empty_with_candidates", lambda p, f: _answered(f).update(status="empty"), False),
    ("refused_with_candidates", lambda p, f: _answered(f).update(status="refused"), False),
    ("candidates_not_a_list", lambda p, f: _answered(f).update(candidates={"0": _answered(f)["candidates"][0]}), False),
    ("candidate_carries_a_verdict", lambda p, f: _answered(f)["candidates"][0].update(verdict="not_derivable"), False),
    ("candidate_carries_a_rank", lambda p, f: _answered(f)["candidates"][0].update(rank=1), False),
    ("candidate_claims_a_hit", lambda p, f: _answered(f)["candidates"][0].update(hit=True), False),
    ("candidate_missing_flag", lambda p, f: _answered(f)["candidates"][0].pop("v4_trivial_bridge"), False),
    ("candidate_id_blank", lambda p, f: _answered(f)["candidates"][0].update(candidate_id=" "), False),
    ("second_candidate_with_its_own_id",
     lambda p, f: _answered(f)["candidates"].append({**copy.deepcopy(_answered(f)["candidates"][0]), "candidate_id": "another"}), True),
    ("candidate_id_repeated_in_one_trial", lambda p, f: _answered(f)["candidates"].append(copy.deepcopy(_answered(f)["candidates"][0])), False),
    ("conclusion_blank", lambda p, f: _answered(f)["candidates"][0].update(conclusion=""), False),
    ("conclusion_null", lambda p, f: _answered(f)["candidates"][0].update(conclusion=None), False),
    ("premise_repeated", lambda p, f: _answered(f)["candidates"][0].update(premises=["P", "P"]), False),
    ("premise_blank", lambda p, f: _answered(f)["candidates"][0].update(premises=["P", " "]), False),
    ("premises_not_a_list", lambda p, f: _answered(f)["candidates"][0].update(premises="P"), False),
    ("path_node_repeated", lambda p, f: _answered(f)["candidates"][0].update(path_node_ids=["n1", "n1"]), False),
    ("path_nodes_null", lambda p, f: _answered(f)["candidates"][0].update(path_node_ids=None), False),
    ("flag_null", lambda p, f: _answered(f)["candidates"][0].update(v4_trivial_bridge=None), False),
    ("flag_integer", lambda p, f: _answered(f)["candidates"][0].update(cross_slot_unaligned=0), False),
    ("simple_is_malformed", lambda p, f: _answered(f).update(simple={"candidate_id": "simple"}), False),
    ("pack_item_without_seed", lambda p, f: p["items"][0].pop("seed"), False),
    ("pack_item_seed_text", lambda p, f: p["items"][0].update(seed="400725"), False),
    ("pack_without_items", lambda p, f: p["items"].clear(), False),
]
_REJECTIONS = (ValueError, KeyError, TypeError, AttributeError)


def _accepts(validate, pack: dict, frozen: dict) -> bool:
    try:
        validate(pack, frozen)
    except _REJECTIONS:
        return False
    return True


def _tampered(pack: dict, frozen: dict, mutate) -> tuple[dict, dict]:
    pack, frozen = copy.deepcopy(pack), copy.deepcopy(frozen)
    if frozen["pack_sha256"] != digest_obj(pack):
        raise AssertionError("the starting snapshot must belong to the starting pack")
    mutate(pack, frozen)
    return pack, frozen


class TestInt2Binding(_Staged):
    """与 INT-2（#60）的对接：冻结格式、绑定元组、信任锚规则取自 `research.ranked_replay.freeze`（PR #63，已合入 dev）。

    判分不取自它：逐名次判定仍是 pm-blind 的 `score_run`。结构校验直接调用它的 `validate` / `freeze_ranked`，
    本包不再带镜像；它的接口变了时整次停下（`int2_interface_drift`），它拒收的快照报 `int2_snapshot_invalid`。
    """

    def _snapshot(self, run: Path, arm: str) -> dict:
        return read_json(run / "frozen" / "int2" / f"{arm}.json")

    def _pack_view(self, run: Path) -> dict:
        return read_json(run / "frozen" / "int2" / pipeline.INT2_PACK_FILE)

    def _anchor(self, run: Path, arm: str) -> str:
        # 信任锚只从保管端目录取。
        return read_json(run / "custodian" / "freeze_receipt.json")["arms"][arm]["int2_binding"]["frozen_sha256"]

    def test_snapshots_conform_exactly_to_the_published_frozen_format(self):
        run = self.scored
        pack_view = self._pack_view(run)
        for arm in ARMS:
            snapshot = self._snapshot(run, arm)
            self.assertEqual(set(snapshot), {"schema", "pack_sha256", "run_id", "model_id", "version_sha256", "k", "rows"})
            self.assertEqual(snapshot["schema"], "pm725.ranked-replay/frozen/v1")
            self.assertEqual(snapshot["pack_sha256"], digest_obj(pack_view))
            self.assertIs(type(snapshot["k"]), int)
            for row in snapshot["rows"]:
                self.assertEqual(set(row), {"item_id", "seed", "status", "candidates", "simple"})
                self.assertIn(row["status"], {"answered", "empty", "refused", "timeout", "unmeasurable", "verification_pending"})
                self.assertEqual(bool(row["candidates"]), row["status"] == "answered")
                self.assertIsNone(row["simple"])  # 桥接题没有 #63 那种只看可见图的简单基线
                self.assertEqual(len({c["candidate_id"] for c in row["candidates"]}), len(row["candidates"]))
                for candidate in row["candidates"]:
                    self.assertEqual(
                        set(candidate),
                        {"candidate_id", "premises", "conclusion", "path_node_ids", "v4_trivial_bridge", "cross_slot_unaligned"},
                    )
                    self.assertEqual(candidate["path_node_ids"], [])  # 路径证据缺失用空列表
                    self.assertIs(candidate["v4_trivial_bridge"], False)
                    self.assertIs(candidate["cross_slot_unaligned"], False)
                    self.assertTrue(candidate["conclusion"].strip())
                    self.assertEqual(len(set(candidate["premises"])), len(candidate["premises"]))
            ranked_freeze.validate(pack_view, snapshot)
            int2_binding.validate_snapshot(pack_view, snapshot)
            # 快照里没有本层或 #56 的字段（判定、原因代码、说明、用量、名次、分数），也没有自带摘要。
            text = json.dumps(snapshot)
            for word in ("verdict", "reason_code", "explanation", "usage", "tokens_used", "anon_id", "rank", "score", "hit"):
                self.assertNotIn(f'"{word}"', text, word)
            self.assertNotIn(digest_obj(snapshot), text)
            # 随仓提交的样例快照就是这一份。
            self.assertEqual(snapshot, read_json(sample.SAMPLE_EXPECTED / "frozen" / "int2" / f"{arm}.json"))

    def test_pack_view_gives_the_roster_and_leaves_blind_and_arm_documents_alone(self):
        run = self.scored
        pack_view = self._pack_view(run)
        arm_pack = read_json(run / "public" / "arm_pack.json")
        config = _config()
        self.assertEqual(pack_view["schema"], "pm-int3/int2-pack-view/v1")
        self.assertEqual(pack_view["items"], [{"item_id": it["anon_id"], "seed": config["seed"]} for it in arm_pack["items"]])
        self.assertTrue(all(type(it["seed"]) is int for it in pack_view["items"]))
        self.assertEqual(pack_view["arm_pack_sha256"], arm_pack["arm_pack_sha256"])
        self.assertEqual(pack_view["release_sha256"], self.published["release_sha256"])
        self.assertEqual(pack_view, int2_binding.build_pack_view(arm_pack, config, read_json(run / "public" / "release.json")))
        # 保管端在发布时由自己的材料算出同一个摘要并记下；评测方冻结时由 public/ 算出的必须等于它。
        record = read_json(run / "custodian" / "custody_record.json")
        self.assertEqual(record["int2_pack_sha256"], digest_obj(pack_view))
        self.assertEqual(self.freeze_result["int2_pack_sha256"], digest_obj(pack_view))
        # 三组拿到的东西没有变：public/ 仍是三个文件，可见包里没有种子，也没有叫 item_id 的键。
        self.assertEqual(sorted(tree_files(run / "public")), sorted(custody.PUBLIC_FILES))
        self.assertTrue(all("seed" not in it and "item_id" not in it for it in arm_pack["items"]))
        # #56 的可见包原样：没有种子，所以它和三组可见包本身都过不了 #63 的题目清单规则。
        blind_pack = read_json(run / "custodian" / "public_pack.json")
        bundle, commitment = (read_json(run / "custodian" / n) for n in ("sealed_bundle.json", "commitment.json"))
        self.assertEqual(blind_pack, blind_publish.build_public_pack(bundle, commitment, include_unqualified=True))
        self.assertTrue(all("seed" not in it for it in blind_pack["items"]))
        snapshot = self._snapshot(run, "A")
        for other in (blind_pack, arm_pack):
            with self.assertRaises(ValueError):
                ranked_freeze.validate(other, {**snapshot, "pack_sha256": digest_obj(other)})
        # 视图里没有题面、原题号或答案。
        text = json.dumps(pack_view, ensure_ascii=False)
        for item in _master()["items"]:
            self.assertNotIn(item["item_id"], text)
            self.assertNotIn(item["task"]["goal"], text)

    def test_each_arm_has_its_own_run_id_model_and_version_digest(self):
        run = self.scored
        config = _config()
        run_ids = {arm: self._snapshot(run, arm)["run_id"] for arm in ARMS}
        self.assertEqual(len(set(run_ids.values())), 3)
        for arm in ARMS:
            snapshot = self._snapshot(run, arm)
            self.assertEqual(run_ids[arm], f"int3/{SIMULATION_STATUS}/{config['study_id']}/{arm}")
            self.assertEqual(run_ids[arm], int2_binding.run_id_for(SIMULATION_STATUS, config["study_id"], arm))
            self.assertEqual(snapshot["model_id"], config["arms"][arm]["model_id"])
            self.assertEqual(snapshot["version_sha256"], runconfig.model_version_digest(config, arm))
            self.assertEqual(snapshot["k"], config["k"])
            self.assertEqual(_report(run)["arms"][arm]["int2_binding"]["run_id"], run_ids[arm])
        # 三组的题包摘要相同（同一份公开材料），快照摘要各不相同。
        self.assertEqual(len({self._snapshot(run, arm)["pack_sha256"] for arm in ARMS}), 1)
        self.assertEqual(len({self._anchor(run, arm) for arm in ARMS}), 3)

    def test_rank_is_the_array_index_and_candidate_ids_bind_the_arm_output(self):
        run = self.scored
        for arm in ARMS:
            snapshot, output = self._snapshot(run, arm), read_json(_output(run, arm, "frozen"))
            anchor = self._anchor(run, arm)
            for row, item in zip(snapshot["rows"], output["items"]):
                self.assertEqual(row["item_id"], item["anon_id"])
                self.assertEqual(len(row["candidates"]), len(item["candidates"]))
                for index, (frozen_candidate, own) in enumerate(zip(row["candidates"], item["candidates"])):
                    # 候选标识是本层候选（含判定、原因代码、说明）连同序号的摘要：由元组能找回并核对原候选。
                    self.assertEqual(frozen_candidate["candidate_id"], int2_binding.candidate_id_for(index + 1, own))
                    found = int2_binding.resolve(
                        snapshot, expected_sha256=anchor, item_id=row["item_id"], seed=row["seed"], slot="candidates",
                        candidate_id=frozen_candidate["candidate_id"],
                    )
                    self.assertEqual(found["rank"], index + 1)
                    self.assertEqual(found["candidate"], frozen_candidate)
                    self.assertEqual(int2_binding.arm_candidate(output, row["item_id"], found["rank"], frozen_candidate["candidate_id"]), own)
        # 调换快照里两条候选：名次跟着下标变，但摘要已不是留存的那个，解析被拒绝；
        # 换过之后的标识也不再等于“该名次上的原候选”的摘要。
        snapshot, output = self._snapshot(run, "B"), read_json(_output(run, "B", "frozen"))
        position = next(i for i, row in enumerate(snapshot["rows"]) if len({c["candidate_id"] for c in row["candidates"]}) >= 2)
        row, item = snapshot["rows"][position], output["items"][position]
        moved = row["candidates"][1]["candidate_id"]
        self.assertEqual(int2_binding.resolve(snapshot, expected_sha256=self._anchor(run, "B"), item_id=row["item_id"], seed=row["seed"],
                                              slot="candidates", candidate_id=moved)["rank"], 2)
        row["candidates"][0], row["candidates"][1] = row["candidates"][1], row["candidates"][0]
        ranked_freeze.validate(self._pack_view(run), snapshot)  # 结构仍然合规：光靠结构校验发现不了换序
        self.assertCode("int2_frozen_mismatch", int2_binding.resolve, snapshot, expected_sha256=self._anchor(run, "B"),
                        item_id=row["item_id"], seed=row["seed"], slot="candidates", candidate_id=moved)
        self.assertEqual(int2_binding.resolve(snapshot, expected_sha256=digest_obj(snapshot), item_id=row["item_id"], seed=row["seed"],
                                              slot="candidates", candidate_id=moved)["rank"], 1)
        self.assertCode("int2_tuple_unresolved", int2_binding.arm_candidate, output, row["item_id"], 1, moved)
        self.assertEqual(int2_binding.arm_candidate(output, row["item_id"], 2, moved), item["candidates"][1])

    def test_reports_point_at_candidates_by_the_published_tuple(self):
        run = self.scored
        report = _report(run)
        custodian_report = read_json(run / "custodian" / "custodian_report.json")
        seen = 0
        for arm in ARMS:
            snapshot, output, anchor = self._snapshot(run, arm), read_json(_output(run, arm, "frozen")), self._anchor(run, arm)
            self.assertEqual(report["arms"][arm]["int2_binding"]["frozen_sha256"], anchor)
            self.assertEqual(custodian_report["arms"][arm]["int2_frozen_sha256_held"], anchor)
            self.assertEqual(custodian_report["arms"][arm]["int2_frozen_sha256_recomputed"], anchor)
            # 逐题的首个正确名次只在保管端报告里（脱敏报告不给：它加上该组自己的候选就是答案）。
            for anon_id, row in _custodian_rows(run, arm).items():
                ref = row["int2_first_correct"]
                if row["first_correct_rank"] is None:
                    self.assertIsNone(ref)
                    continue
                seen += 1
                # 逐题行给元组的前四项加名次；candidate_id 由持有快照的一方按数组下标取。
                self.assertEqual(
                    ref,
                    {"frozen_sha256": anchor, "item_id": anon_id, "seed": 400725, "slot": "candidates", "candidate_rank": row["first_correct_rank"]},
                )
                frozen_row = next(r for r in snapshot["rows"] if (r["item_id"], r["seed"]) == (ref["item_id"], ref["seed"]))
                ref = int2_binding.tuple_ref(anchor, ref["item_id"], ref["seed"], ref["slot"], frozen_row["candidates"][ref["candidate_rank"] - 1]["candidate_id"])
                self.assertEqual(list(ref), list(int2_binding.TUPLE_FIELDS))
                found = int2_binding.resolve(snapshot, expected_sha256=anchor, **{k: ref[k] for k in ("item_id", "seed", "slot", "candidate_id")})
                self.assertEqual(found["rank"], row["first_correct_rank"])
                # 完整元组在保管端报告里挂着 pm-blind 的判定，而且是“正确”。
                verdicts = custodian_report["arms"][arm]["ranks"][str(found["rank"])]["verdicts"]
                judged = [v for v in verdicts.values() if v["int2_candidate"] == ref]
                self.assertEqual([v["verdict"] for v in judged], ["correct"])
                own = int2_binding.arm_candidate(output, ref["item_id"], found["rank"], ref["candidate_id"])
                if own["verdict"] == "not_derivable":
                    self.assertEqual(found["candidate"]["conclusion"], int2_binding.NOT_DERIVABLE_MARK)
                    self.assertEqual(judged[0]["detail"], "right_rejection")
                else:
                    self.assertEqual(found["candidate"]["conclusion"], own["bridge"]["conclusion"])
        self.assertEqual(seen, 3 + 8 + 7)  # 三组“任一已冻结名次有正确候选”的题数之和
        # 脱敏报告里不出现任何 candidate_id：它是候选内容的摘要，“不可推出 + 原因代码”这种候选只有几种取值，
        # 公开摘要就能反查出哪道题是负例、属于哪个子类。
        public_text = (run / "report" / "deidentified_report.json").read_text(encoding="utf-8")
        self.assertNotIn("candidate_id", _all_keys(json.loads(public_text)))
        guessable = {
            int2_binding.candidate_id_for(ordinal, {"verdict": "not_derivable", "bridge": None, "reason_code": reason, "explanation": "rule:reject-pattern"})
            for ordinal in range(1, 5)
            for reason in ("missing_premise", "equivalence_bypass", "circular", "cross_version", "invalid_generalization", "other")
        }
        frozen_ids = {c["candidate_id"] for arm in ARMS for r in self._snapshot(run, arm)["rows"] for c in r["candidates"]}
        self.assertTrue(guessable & frozen_ids)  # 这些标识确实猜得出来
        for candidate_id in frozen_ids:
            self.assertNotIn(candidate_id, public_text)
        # 没有候选的名次不挂元组；每条挂了元组的判定都能在快照里解析到同一名次。
        for arm in ARMS:
            snapshot, anchor = self._snapshot(run, arm), self._anchor(run, arm)
            for rank, entry in custodian_report["arms"][arm]["ranks"].items():
                for verdict in entry["verdicts"].values():
                    ref = verdict["int2_candidate"]
                    if ref is None:
                        self.assertIn(verdict["verdict"], ("refused", "unmeasurable", "wrong"))
                        self.assertEqual(verdict["int2_candidate_state"], "no_candidate_at_this_rank")
                        continue
                    self.assertEqual(verdict["int2_candidate_state"], "anchored")
                    found = int2_binding.resolve(snapshot, expected_sha256=anchor, **{k: ref[k] for k in ("item_id", "seed", "slot", "candidate_id")})
                    self.assertEqual(found["rank"], int(rank))
        # 解析不到的元组：换题号、换种子、换槽位、编造的候选标识；桥接题没有简单基线，所以 simple 槽位也解析不到。
        snapshot, anchor = self._snapshot(run, "B"), self._anchor(run, "B")
        row = _answered(snapshot)
        good = {"item_id": row["item_id"], "seed": row["seed"], "slot": "candidates", "candidate_id": row["candidates"][0]["candidate_id"]}
        self.assertEqual(int2_binding.resolve(snapshot, expected_sha256=anchor, **good)["rank"], 1)
        for change in ({"item_id": "q-00000000000000000000"}, {"seed": row["seed"] + 1}, {"seed": True}, {"slot": "simple"},
                       {"slot": "rows"}, {"candidate_id": "0" * 64}):
            self.assertCode("int2_tuple_unresolved", int2_binding.resolve, snapshot, expected_sha256=anchor, **{**good, **change})

    def test_the_frozen_digest_must_come_from_outside_the_file_under_check(self):
        run = self.copy("frozen")
        snapshot = self._snapshot(run, "B")
        row = _answered(snapshot)
        good = {"item_id": row["item_id"], "seed": row["seed"], "slot": "candidates", "candidate_id": row["candidates"][0]["candidate_id"]}
        with self.assertRaises(TypeError):  # 外部摘要是必填参数，没有“从文件里取”这条路
            int2_binding.resolve(snapshot, **good)
        self.assertCode("int2_frozen_mismatch", int2_binding.resolve, snapshot, expected_sha256="0" * 64, **good)
        self.assertNotIn(digest_obj(snapshot), json.dumps(snapshot))  # 快照不带自摘要
        # 冻结之后改快照（调换一题的候选次序），并把评测方那份回执里的摘要一并改成新值、重算自洽。
        _edit(run / "frozen" / "int2" / "B.json", lambda d: _answered(d)["candidates"].reverse())
        forged_digest = digest_obj(self._snapshot(run, "B"))

        def relock(receipt):
            entry = receipt["arms"]["B"]
            entry["int2_binding"]["frozen_sha256"] = forged_digest
            receipt["arms"]["B"] = with_digest(entry, "arm_freeze_sha256")
            receipt["arm_freeze_sha256"]["B"] = receipt["arms"]["B"]["arm_freeze_sha256"]
            receipt.pop("freeze_receipt_sha256")
            receipt["freeze_receipt_sha256"] = digest_obj(receipt)

        _edit(run / "frozen" / "freeze_receipt.json", relock)
        self.assertEqual(freeze_mod.receipt_self_issues(read_json(run / "frozen" / "freeze_receipt.json")), [])
        result = pipeline.score_phase(run)
        self.assertFalse(result["integrity_ok"])
        self.assertEqual(result["integrity_issues"], ["int2_frozen_mismatch: B"])
        report = _report(run)
        self.assertEqual(report["integrity_issues"], ["int2_frozen_mismatch: B"])
        # 报告里的元组仍指向保管端留存的那个摘要；判分读的是三组输出，它们没被动过，计数不变。
        self.assertEqual(report["arms"]["B"]["int2_binding"]["frozen_sha256"], self._anchor(run, "B"))
        self.assertNotEqual(self._anchor(run, "B"), forged_digest)
        self.assertEqual(report["arms"]["B"]["top1"], _report(self.scored)["arms"]["B"]["top1"])
        verified = pipeline.verify_phase(run, write=False, custody_only=True)
        self.assertFalse(verified["checks"]["int2_binding_ok"])
        self.assertTrue(verified["checks"]["frozen_outputs_untampered_ok"])
        self.assertEqual(_codes(verified["issues"]), {"int2_frozen_mismatch", "freeze_receipt_copy_mismatch"})
        # 快照文件被删、题包视图被改，同样对着保管端的记录查出来。
        run = self.copy("frozen")
        (run / "frozen" / "int2" / "C.json").unlink()
        _edit(run / "frozen" / "int2" / pipeline.INT2_PACK_FILE, lambda d: d["items"].pop())
        result = pipeline.score_phase(run)
        self.assertEqual(result["integrity_issues"][0].split(":")[0], "int2_frozen_mismatch")
        self.assertEqual(_codes(result["integrity_issues"]), {"int2_frozen_mismatch", "int2_pack_mismatch"})
        self.assertEqual(_report(run)["integrity_issues"], ["int2_frozen_mismatch: C", "int2_pack_mismatch"])
        # 留存回执里的绑定被单独改掉（输出没动）：回执整体仍自洽时，报 int2_binding_mismatch，该组全部 tampered。
        run = self.copy("frozen")

        def swap_anchor(receipt):
            entry = receipt["arms"]["A"]
            entry["int2_binding"]["frozen_sha256"] = "0" * 64
            receipt["arms"]["A"] = with_digest(entry, "arm_freeze_sha256")
            receipt["arm_freeze_sha256"]["A"] = receipt["arms"]["A"]["arm_freeze_sha256"]
            receipt.pop("freeze_receipt_sha256")
            receipt["freeze_receipt_sha256"] = digest_obj(receipt)

        _edit(run / "custodian" / "freeze_receipt.json", swap_anchor)
        result = pipeline.score_phase(run)
        self.assertEqual(_codes(result["integrity_issues"]), {"int2_binding_mismatch", "int2_frozen_mismatch"})
        self.assertEqual(_report(run)["arms"]["A"]["tamper_code"], "int2_binding_mismatch")
        self.assertEqual(_report(run)["arms"]["A"]["top1"]["outcomes"]["tampered"], 10)

    def test_roster_mismatch_is_rejected_before_anything_is_frozen(self):
        run = self.scored
        pack_view, snapshot = self._pack_view(run), self._snapshot(run, "C")
        params = {k: snapshot[k] for k in ("k", "run_id", "model_id", "version_sha256")}
        self.assertEqual(ranked_freeze.freeze_ranked(pack_view, snapshot["rows"], **params), snapshot)

        def rows(change):
            out = copy.deepcopy(snapshot["rows"])
            change(out)
            return out

        cases = {
            "missing": lambda r: r.pop(),
            "extra": lambda r: r.append({**copy.deepcopy(r[0]), "item_id": "q-ffffffffffffffffffff"}),
            "repeated": lambda r: r.__setitem__(1, copy.deepcopy(r[0])),
            "exchanged": lambda r: r.reverse(),
            "other_seed": lambda r: r[0].update(seed=r[0]["seed"] + 1),
            "boolean_seed": lambda r: r[0].update(seed=True),
            "float_seed": lambda r: r[0].update(seed=float(r[0]["seed"])),
            "empty": lambda r: r.clear(),
        }
        for name, change in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    ranked_freeze.freeze_ranked(pack_view, rows(change), **params)
                self.assertCode("int2_snapshot_invalid", int2_binding.validate_snapshot, pack_view, {**snapshot, "rows": rows(change)})
        # 管线里：一组少交一题、换了题序，冻结阶段就拒收（本层自己的检查先于快照组装）。
        staged = self.copy("staged")
        _edit(_output(staged, "C"), lambda d: d["items"].pop())
        self.assertCode("item_set_mismatch", pipeline.freeze_phase, staged, now=NOW)
        self.assertFalse((staged / "frozen").exists())
        # 即使绕过那道检查直接组装，快照也过不了题目清单规则。
        output = read_json(_output(self.staged, "C"))
        output["items"].reverse()
        self.assertCode("int2_snapshot_invalid", int2_binding.build_snapshot, output, pack_view=pack_view, run_config=_config())

    def test_statuses_and_answers_without_a_slot_are_carried_outside_the_snapshot(self):
        run = self.scored
        held = read_json(run / "custodian" / "freeze_receipt.json")
        want = {"A": {"timeout": 1, "unmeasurable": 1}, "B": {"refused": 1}, "C": {"empty": 1}}
        for arm in ARMS:
            snapshot, output = self._snapshot(run, arm), read_json(_output(run, arm, "frozen"))
            counts: dict[str, int] = {}
            for row, item, frozen_item in zip(snapshot["rows"], output["items"], held["arms"][arm]["items"]):
                counts[row["status"]] = counts.get(row["status"], 0) + 1
                self.assertEqual(row["status"], int2_binding.row_status(item))
                # 本层的原状态（含 #63 词表里没有的 error）和用量摘要在冻结回执里。
                self.assertEqual(frozen_item["status"], item["status"])
                self.assertEqual(frozen_item["usage_sha256"], digest_obj(item["usage"]))
                self.assertEqual(frozen_item["status_reason_sha256"], digest_obj(item.get("status_reason")))
                if item["status"] == "error":
                    self.assertEqual(row["status"], "unmeasurable")
                if item["status"] == "answered" and not item["candidates"]:
                    self.assertEqual(row["status"], "empty")
            counts.pop("answered")
            self.assertEqual(counts, want[arm])
            self.assertEqual(held["arms"][arm]["arm_output_sha256"], digest_obj(output))
        # 逐条候选的投影规则。
        derivable = {"verdict": "derivable", "bridge": {"premises": ["P", "", "P", " Q", "Q"], "conclusion": "R"}, "reason_code": None, "explanation": "x"}
        self.assertEqual(int2_binding.statement_of(derivable), (["P", " Q", "Q"], "R"))
        rejection = {"verdict": "not_derivable", "bridge": None, "reason_code": "circular", "explanation": ""}
        self.assertEqual(int2_binding.statement_of(rejection), ([], "pm-int3/no-statement/v1:not_derivable"))
        self.assertNotIn("circular", json.dumps(int2_binding.project_candidate(1, rejection)))  # 原因代码不进快照
        for broken in (
            {"verdict": "derivable", "bridge": None, "reason_code": None, "explanation": ""},
            {"verdict": "derivable", "bridge": {"premises": ["P"], "conclusion": "  "}, "reason_code": None, "explanation": ""},
            {"verdict": None, "bridge": {"premises": ["P"], "conclusion": "R"}, "reason_code": None, "explanation": ""},
        ):
            self.assertEqual(int2_binding.statement_of(broken), ([], "pm-int3/no-statement/v1:unrepresentable"))
            # 这几种写法在 #56 下不会判为正确，所以占位不会遮住一个命中。
            for family, answer in (("hidden_step", {"bridge": {"premises": ["P"], "conclusion": "R"}}), ("negative", {"reason_code": "circular"})):
                from benchmarks.blind.blindlib.score import content_verdict

                self.assertNotEqual(content_verdict({"family": family, "answer": answer}, broken)["verdict"], "correct")
        # 改说明文字或原因代码，候选标识就变：这些字段靠标识绑定。
        self.assertNotEqual(int2_binding.candidate_id_for(1, rejection), int2_binding.candidate_id_for(1, {**rejection, "reason_code": "other"}))
        self.assertNotEqual(int2_binding.candidate_id_for(1, rejection), int2_binding.candidate_id_for(1, {**rejection, "explanation": "y"}))
        self.assertNotEqual(int2_binding.candidate_id_for(1, rejection), int2_binding.candidate_id_for(2, rejection))
        # 保留标记不许出现在真的结论里。
        reserved = {"verdict": "derivable", "bridge": {"premises": [], "conclusion": "pm-int3/no-statement/v1:not_derivable"}, "reason_code": None, "explanation": ""}
        self.assertCode("candidate_reserved_marker", int2_binding.statement_of, reserved)
        staged = self.copy("staged")
        _edit(_output(staged, "A"), lambda d: next(it for it in d["items"] if it["candidates"])["candidates"][0].update(bridge=reserved["bridge"]))
        self.assertCode("candidate_reserved_marker", pipeline.freeze_phase, staged, now=NOW)

    def test_repeated_or_blank_premises_keep_their_blind_verdict_and_are_frozen_once(self):
        # #56 判分时忽略重复与空白的前提；#63 的格式不接受它们。投影时去掉，不能因此丢掉或多出一个命中。
        run = self.copy("staged")
        before = {row["item_id"]: row for row in self._snapshot(self.scored, "A")["rows"]}
        anon = next(
            anon_id
            for anon_id, r in _custodian_rows(self.scored, "A").items()
            if r["first_correct_rank"] == 1 and before[anon_id]["candidates"][0]["premises"]
        )
        original = {}

        def repeat(doc):
            bridge = next(it for it in doc["items"] if it["anon_id"] == anon)["candidates"][0]["bridge"]
            original["premises"] = list(bridge["premises"])
            bridge["premises"] = [bridge["premises"][0], "", *bridge["premises"], bridge["premises"][0]]

        _edit(_output(run, "A"), repeat)
        pipeline.freeze_phase(run, now=NOW, expected_release_sha256=self.published["release_sha256"])
        self.assertTrue(pipeline.score_phase(run)["integrity_ok"])
        row = _custodian_rows(run, "A")[anon]
        self.assertEqual((row["top1"], row["first_correct_rank"]), ("hit", 1))
        self.assertEqual(row["int2_first_correct"]["candidate_rank"], 1)
        frozen_candidate = next(r for r in self._snapshot(run, "A")["rows"] if r["item_id"] == anon)["candidates"][0]
        self.assertNotEqual(frozen_candidate["candidate_id"], before[anon]["candidates"][0]["candidate_id"])  # 写法变了，标识跟着变
        self.assertEqual(frozen_candidate["premises"], original["premises"])
        self.assertEqual(frozen_candidate["premises"], before[anon]["candidates"][0]["premises"])
        own = int2_binding.arm_candidate(read_json(_output(run, "A", "frozen")), anon, 1, frozen_candidate["candidate_id"])
        self.assertIn("", own["bridge"]["premises"])  # 原样写法在本组输出里
        self.assertEqual(_report(run)["arms"]["A"]["top1"]["hits"], _report(self.scored)["arms"]["A"]["top1"]["hits"])

    def test_int2_judging_is_neither_imported_nor_reimplemented(self):
        import ast

        package = REPO_ROOT / "research" / "blind_three_arm"
        imported: dict[str, set[str]] = {}
        for path in sorted(package.glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names = []
                if isinstance(node, ast.ImportFrom) and node.module and not node.level:
                    # 只看绝对导入：#63 的代码只能这样进来。
                    names = [node.module] + [f"{node.module}.{alias.name}" for alias in node.names]
                elif isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                for name in names:
                    if name.startswith("research.ranked_replay"):
                        imported.setdefault(path.name, set()).add(name)
        # 整个包里只有 int2_binding.py 导入 #63 的东西，而且只导入 freeze（格式与结构校验）。
        self.assertEqual(imported, {"int2_binding.py": {"research.ranked_replay", "research.ranked_replay.freeze"}})
        # 也没有绕开语法树的导入写法，没有留下镜像文件：包里不再有第二套结构规则。
        for path in sorted(package.glob("*.py")):
            text = path.read_text(encoding="utf-8")
            for banned in ("import_module", "__import__", "ranked_replay.score", "ranked_replay.public_e1"):
                self.assertNotIn(banned, text, path.name)
        self.assertFalse((package / "ranked_replay_mirror.py").exists())
        # 在一个干净的解释器里走一遍命令行入口的导入和接口自检：那个包里被加载的只有 freeze 一个模块
        # （它的判分 score.py、合成 E1 生成入口 public_e1.py 都没有被连带加载）。
        probe = (
            "import sys; import research.blind_three_arm.cli; from research.blind_three_arm import int2_binding; "
            "int2_binding.ranked_replay_freeze(); "
            "print(sorted(name for name in sys.modules if name.startswith('research.ranked_replay')))"
        )
        done = subprocess.run([sys.executable, "-c", probe], cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), str(["research.ranked_replay", "research.ranked_replay.freeze"]))
        # 逐名次的判定文档都是 pm-blind 的：schema 是 pm-blind 的，run_id 是本层给 pm-blind 用的那个。
        score_report = read_json(self.scored / "custodian" / "blind" / "B" / "rank1" / "score_report.json")
        self.assertEqual(score_report["schema"], "pm-blind/score-report/v1")
        # 整棵运行目录里没有 #63 的合成 E1 题包或它的复算报告（那两种文档的 schema 都以这个前缀开头）。
        for rel in tree_files(self.scored):
            self.assertNotIn("pm725.ranked-replay/synthetic", (self.scored / rel).read_text(encoding="utf-8"), rel)
        for arm in ARMS:
            self.assertEqual(_report(self.scored)["arms"][arm]["int2_binding"]["judging"], "pm_blind_score_run_not_int2")
            self.assertEqual(_report(self.scored)["arms"][arm]["top1"]["verification_unresolved"]["status"], "not_applicable_in_standin")

    def test_a_changed_int2_interface_stops_the_run_instead_of_blaming_an_arm(self):
        from unittest import mock

        fake = _fake_ranked_replay
        pack_view, snapshot = self._pack_view(self.scored), self._snapshot(self.scored, "A")

        def reject(pack, frozen):
            raise ValueError("a rule this adapter does not know")

        def other_arguments(pack):
            return None

        def breaks(pack, frozen):
            raise RuntimeError("an exception type this adapter has no rule for")

        def reshaped(pack, rows, **kw):
            return {**ranked_freeze.freeze_ranked(pack, rows, **kw), "frozen_sha256": "0" * 64}

        drifted = {
            # 可导入但已不是钉住的那个格式名，或三个名字少了一个。
            "schema_renamed": fake("pm725.ranked-replay/frozen/v2"),
            "schema_gone": fake(without=("SCHEMA",)),
            "validate_gone": fake(without=("validate",)),
            "freeze_ranked_gone": fake(without=("freeze_ranked",)),
            # 名字都在，但对固定小样的结论变了：拒收钉住的规则接受的快照、什么都接受、参数变了、组装出的外形变了。
            "validate_rejects_what_the_pinned_rules_accept": fake(validate=reject),
            "validate_accepts_anything": fake(validate=lambda pack, frozen: None, freeze_ranked=ranked_freeze.freeze_ranked),
            "validate_takes_other_arguments": fake(validate=other_arguments),
            "validate_raises_something_else": fake(validate=breaks),
            "freeze_ranked_returns_another_shape": fake(freeze_ranked=reshaped),
        }
        for name, modules in drifted.items():
            with self.subTest(case=name), mock.patch.dict(sys.modules, modules):
                err = self.assertCode("int2_interface_drift", int2_binding.ranked_replay_freeze)
                self.assertIn("pinned to 8e16c9b", str(err))
                self.assertCode("int2_interface_drift", int2_binding.validate_snapshot, pack_view, snapshot)
                self.assertCode("int2_interface_drift", int2_binding.validator_label)
                self.assertEqual(envrecord.current_validator(), envrecord.NOT_AVAILABLE)  # 环境记录问不出标签时不抛错
                # 接口变了不是哪一组的问题：冻结、评分都整次停下，不把三组记成 tampered。
                run = self.copy("frozen")
                self.assertCode("int2_interface_drift", pipeline.score_phase, run)
                self.assertFalse((run / "report").exists())  # 没有把三组记成 tampered 的报告留下
                self.assertEqual(sorted(_environment_records(run)), ["freeze"])  # 停下的阶段也不写环境记录
                staged = self.copy("staged")
                self.assertCode("int2_interface_drift", pipeline.freeze_phase, staged, now=NOW)
                self.assertFalse((staged / "frozen").exists())
        with mock.patch.dict(sys.modules, drifted["validate_rejects_what_the_pinned_rules_accept"]):
            # 快照文件不在时，文件比对那一步不会走到 INT-2 的校验函数；接口变了要到逐组重建快照时才暴露。
            # 这时同样是整次评分停下，而不是三组各记一个 tamper_code = int2_interface_drift。
            run = self.copy("frozen")
            for arm in ARMS:
                (run / "frozen" / "int2" / f"{arm}.json").unlink()
            self.assertCode("int2_interface_drift", pipeline.score_phase, run)
            self.assertFalse((run / "report").exists())
            self.assertFalse((run / "custodian" / "custodian_report.json").exists())
            run = self.copy("scored")
            (run / "frozen" / "int2" / "B.json").unlink()
            self.assertCode("int2_interface_drift", pipeline.verify_phase, run, write=False)
        # 换了一个模块对象、规则没变：产物逐字节不变。
        with mock.patch.dict(sys.modules, fake()):
            self.assertIsNot(int2_binding.ranked_replay_freeze(), ranked_freeze)
            self.assertEqual(int2_binding.validator_label(), int2_binding.VALIDATOR_LABEL)
            run = self.copy("staged")
            frozen = pipeline.freeze_phase(run, now=NOW, expected_release_sha256=self.published["release_sha256"])
            self.assertEqual(frozen, self.freeze_result)
            self.assertEqual(tree_files(run / "frozen"), tree_files(self.frozen / "frozen"))
        self.assertIs(int2_binding.ranked_replay_freeze(), ranked_freeze)  # 替身撤掉之后用的还是仓里的那一个

    def test_int2_rejecting_what_the_anchored_receipt_binds_stops_the_run_instead_of_blaming_the_arms(self):
        # INT-2 多了一条固定小样碰不到的规则（小样里的候选最多一条前提）：接口自检照过，三组的快照却都被拒收。
        # 冻结目录里的输出就是回执钉住的那一份，所以变的不是哪一组。回执对上另行留存的摘要时整次停下；
        # 没给摘要时工具分辨不了，照旧记到各组头上，保管端的原文里写明这一点。
        from unittest import mock

        from research.blind_three_arm import cli, scoring

        def stricter(pack, frozen):
            ranked_freeze.validate(pack, frozen)
            for row in frozen["rows"]:
                if any(len(candidate["premises"]) > 1 for candidate in row["candidates"]):
                    raise ValueError("too many premises (a rule added after the freeze)")

        anchor, release = self.freeze_result["freeze_receipt_sha256"], self.published["release_sha256"]
        with mock.patch.dict(sys.modules, _fake_ranked_replay(validate=stricter)):
            self.assertEqual(int2_binding.validator_label(), int2_binding.VALIDATOR_LABEL)  # 小样没有碰到这条规则
            run = self.copy("frozen")
            err = self.assertCode("int2_interface_drift", pipeline.score_phase, run, expected_freeze_sha256=anchor)
            self.assertIn("exactly what the anchored freeze receipt binds", str(err))
            self.assertIn("too many premises (a rule added after the freeze)", str(err))
            self.assertIn("pinned to 8e16c9b", str(err))
            self.assertFalse((run / "report").exists())  # 没有把三组记成 tampered 的报告留下
            self.assertFalse((run / "custodian" / "custodian_report.json").exists())
            self.assertEqual(sorted(_environment_records(run)), ["freeze"])
            # 复算同理（两种范围、写不写盘都一样）。
            for custody_only in (False, True):
                run = self.copy("scored")
                before = tree_files(run)
                self.assertCode(
                    "int2_interface_drift", pipeline.verify_phase, run, custody_only=custody_only,
                    expected_freeze_sha256=anchor, expected_release_sha256=release,
                )
                self.assertEqual(tree_files(run), before)
            # 命令行：退出码 3，带 error_code 的 JSON。
            run = self.copy("frozen")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(["score", "--run-dir", str(run), "--expected-freeze-sha256", anchor]), 3)
            self.assertEqual(json.loads(out.getvalue())["error_code"], "int2_interface_drift")
            self.assertFalse((run / "report").exists())
            # 给错了摘要：仍然是摘要对不上，不评分，也不说成接口变了。
            self.assertCode("expected_freeze_digest_mismatch", pipeline.score_phase, self.copy("frozen"), expected_freeze_sha256="0" * 64)
            # 没给摘要：照旧记到各组头上（留存回执可以连输出一起被重做，工具分辨不了）。
            run = self.copy("frozen")
            result = pipeline.score_phase(run)
            self.assertEqual(result["out_of_band_freeze_digest"], "not_supplied")
            self.assertEqual(_codes(result["integrity_issues"]), {"int2_snapshot_invalid"})
            custodian = read_json(run / "custodian" / "custodian_report.json")
            for arm in ARMS:
                arm_code = custodian["arms"][arm]["arm_code"]
                # 组名只出现一次（此前是 `int2_snapshot_invalid: A: A: …`）。
                self.assertTrue(arm_code.startswith(f"int2_snapshot_invalid: {arm}: too many premises"), arm_code)
                self.assertTrue(arm_code.endswith(scoring.NOT_ANCHORED_HINT), arm_code)
                self.assertEqual(_report(run)["arms"][arm]["tamper_code"], "int2_snapshot_invalid")
            # 公开侧只有代码和组，不带这句说明。
            self.assertEqual(_report(run)["integrity_issues"], [f"int2_snapshot_invalid: {arm}" for arm in ARMS])
            self.assertNotIn("out-of-band", (run / "report" / "deidentified_report.json").read_text(encoding="utf-8"))
            # 没给摘要的复算同样不停下。
            verified = pipeline.verify_phase(run, write=False, custody_only=True)
            self.assertEqual((verified["ok"], verified["anchored"]), (False, False))
            self.assertIn("int2_snapshot_invalid", _codes(verified["issues"]))

        # 反过来：冻结之后被改过的输出不是回执钉住的那一份。INT-2 拒收由它重建的快照时，记到这一组头上，
        # 有没有锚都不说成接口变了；另两组照常评分。
        def no_marker(pack, frozen):
            ranked_freeze.validate(pack, frozen)
            for row in frozen["rows"]:
                if any("added-after-the-freeze" in candidate["conclusion"] for candidate in row["candidates"]):
                    raise ValueError("a conclusion INT-2 does not accept")

        run = self.copy("frozen")

        def edit(doc):
            item = next(it for it in doc["items"] if it["candidates"] and it["candidates"][0]["verdict"] == "derivable")
            item["candidates"][0]["bridge"]["conclusion"] += " added-after-the-freeze"

        _edit(_output(run, "B", "frozen"), edit)
        with mock.patch.dict(sys.modules, _fake_ranked_replay(validate=no_marker)):
            result = pipeline.score_phase(run, expected_freeze_sha256=anchor)
        self.assertEqual(result["out_of_band_freeze_digest"], "matched")
        self.assertEqual(_codes(result["integrity_issues"]), {"int2_snapshot_invalid"})
        report = _report(run)
        self.assertEqual([report["arms"][arm]["tamper_code"] for arm in ARMS], [None, "int2_snapshot_invalid", None])
        arm_code = read_json(run / "custodian" / "custodian_report.json")["arms"]["B"]["arm_code"]
        self.assertEqual(arm_code, "int2_snapshot_invalid: B: a conclusion INT-2 does not accept")
        self.assertIsNotNone(report["arms"]["A"]["rank1_blind_verdict_counts"])

    def test_the_interface_self_check_runs_this_adapters_own_row_builder(self):
        # 小样的行由本层的组行函数组出来，再与写死的预期比：本层组行的写法变了，在自检这里就停下，
        # 不会等到冻结时把三组都拒收，或评分时把三组都记成 tampered。
        from unittest import mock

        rows = int2_binding._probe_rows()
        self.assertEqual(int2_binding.snapshot_rows(int2_binding._PROBE_OUTPUT), rows)
        self.assertEqual([row["status"] for row in rows], ["answered", "empty", "refused", "timeout", "unmeasurable"])
        self.assertEqual(
            [(c["premises"], c["conclusion"]) for c in rows[0]["candidates"]],
            [(["P"], "Q"), ([], "pm-int3/no-statement/v1:not_derivable"), ([], "pm-int3/no-statement/v1:unrepresentable")],
        )
        self.assertTrue(all(row["simple"] is None and row["seed"] == 0 for row in rows))
        regressions = {
            "a_status_is_mapped_differently": mock.patch.dict(int2_binding._STATUS_MAP, {"error": "error"}),
            "a_marker_is_spelled_differently": mock.patch.object(int2_binding, "NOT_DERIVABLE_MARK", "not derivable"),
            "a_row_gains_a_key": mock.patch.object(int2_binding, "row_status", lambda item: None),
            "the_builder_raises": mock.patch.object(int2_binding, "project_candidate", side_effect=KeyError("bridge")),
        }
        for name, patched in regressions.items():
            with self.subTest(case=name), patched:
                err = self.assertCode("int2_interface_drift", int2_binding.ranked_replay_freeze)
                self.assertIn("this adapter", str(err))
                self.assertIn("pinned probe rows", str(err))
                staged = self.copy("staged")
                self.assertCode("int2_interface_drift", pipeline.freeze_phase, staged, now=NOW, record_arm_rejections=True)
                self.assertFalse((staged / "frozen").exists())  # 没有把三组记成冻结时被拒收
                self.assertCode("int2_interface_drift", pipeline.score_phase, self.copy("frozen"))
        self.assertIs(int2_binding.ranked_replay_freeze(), ranked_freeze)
        # 小样碰不到的组行变动（只在前提多于一条时才走样）：冻结时分辨不了，照旧是对那一组的拒收；
        # 评分时回执对上了另行留存的摘要、输出没变，就整次停下，不记到三组头上。
        real_distinct = int2_binding._distinct_nonblank

        def duplicates_when_several(values):
            kept = real_distinct(values)
            return kept + kept[:1] if len(kept) > 1 else kept

        with mock.patch.object(int2_binding, "_distinct_nonblank", duplicates_when_several):
            self.assertIs(int2_binding.ranked_replay_freeze(), ranked_freeze)
            err = self.assertCode("int2_snapshot_invalid", pipeline.freeze_phase, self.copy("staged"), now=NOW)
            self.assertIn("invalid premises", str(err))
            run = self.copy("frozen")
            anchor = self.freeze_result["freeze_receipt_sha256"]
            self.assertCode("int2_interface_drift", pipeline.score_phase, run, expected_freeze_sha256=anchor)
            self.assertFalse((run / "report").exists())

    def test_adapter_rejects_every_tamper_case_through_the_real_validator(self):
        # 镜像删除之前这张表由两个用例守着：镜像给出表里的结论；真实校验函数与镜像逐条一致。
        # 现在只有真实校验函数。它必须给出表里的结论；经适配层调用时，它拒收的快照一律是 int2_snapshot_invalid，
        # 不是回溯，也不是 int2_interface_drift（那说的是接口变了，不是这一份快照有问题）。
        pack_view = self._pack_view(self.scored)
        names = [name for name, _, _ in SNAPSHOT_TAMPER_CASES]
        self.assertEqual(len(set(names)), len(names))
        self.assertEqual((len(names), sum(1 for _, _, accept in SNAPSHOT_TAMPER_CASES if accept)), (58, 6))
        calls_before = int2_binding.structural_check_calls()[int2_binding.CHECKER_KEY]
        compared, causes = 0, {}
        for arm in ARMS:
            for name, mutate, accept in SNAPSHOT_TAMPER_CASES:
                with self.subTest(arm=arm, case=name):
                    pack, frozen = _tampered(pack_view, self._snapshot(self.scored, arm), mutate)
                    self.assertEqual(_accepts(ranked_freeze.validate, pack, frozen), accept)
                    if accept:
                        int2_binding.validate_snapshot(pack, frozen)  # 抛异常即失败
                    else:
                        err = self.assertCode("int2_snapshot_invalid", int2_binding.validate_snapshot, pack, frozen)
                        self.assertIsInstance(err.__cause__, _REJECTIONS)
                        self.assertNotIsInstance(err.__cause__, Int3Error)
                        causes.setdefault(type(err.__cause__).__name__, set()).add(name)
                    compared += 1
        self.assertEqual(compared, 3 * len(SNAPSHOT_TAMPER_CASES))
        # 每一次都确实走到了 INT-2 的校验函数（调用即计数）。
        self.assertEqual(int2_binding.structural_check_calls()[int2_binding.CHECKER_KEY] - calls_before, compared)
        # INT-2 自己的拒收是 ValueError；这张表里目前没有哪一种是靠它的代码走不下去才被拒的。
        self.assertEqual(sorted(causes), ["ValueError"])
        # 表之外、形状不对到它的代码走不下去的输入（它抛的不是 ValueError）：同样是 int2_snapshot_invalid，不是回溯。
        snapshot = self._snapshot(self.scored, "A")
        shapeless = {
            "snapshot_is_null": (pack_view, None),
            "snapshot_is_a_number": (pack_view, 7),
            "rows_is_a_number": (pack_view, {**snapshot, "rows": 7}),
            "a_row_is_a_string": (pack_view, {**snapshot, "rows": ["row", *snapshot["rows"][1:]]}),
            "version_digest_is_a_number": (pack_view, {**snapshot, "version_sha256": 7}),
            "pack_is_null": (None, snapshot),
            "pack_items_is_a_number": ({**pack_view, "items": 7}, {**snapshot, "pack_sha256": digest_obj({**pack_view, "items": 7})}),
        }
        other_than_value_error = set()
        for name, (pack, frozen) in shapeless.items():
            with self.subTest(case=name):
                err = self.assertCode("int2_snapshot_invalid", int2_binding.validate_snapshot, pack, frozen)
                self.assertIsInstance(err.__cause__, _REJECTIONS)
                if type(err.__cause__) is not ValueError:
                    other_than_value_error.add(name)
                    self.assertIn(type(err.__cause__).__name__, err.detail)  # 这种拒收的细节里带异常类名
        self.assertTrue(other_than_value_error)  # 这一组里确实有不是 ValueError 的拒收，上面那条兜底才算被测到
        # 组装快照那一步同理：行不合规时是 int2_snapshot_invalid，带组名。
        output = read_json(_output(self.staged, "B"))
        output["items"] = output["items"][:-1]
        err = self.assertCode("int2_snapshot_invalid", int2_binding.build_snapshot, output, pack_view=pack_view, run_config=_config())
        self.assertTrue(err.detail.startswith("B: "))

    def test_a_leftover_ranked_replay_directory_does_not_shadow_the_package(self):
        # 路径上排在前面的地方有一个只剩 __pycache__ 的 research/ranked_replay/（没有 __init__.py，Python 把它当命名空间包的一段）。
        # #63 合入之前，这样一个残留目录曾被当成“包在”；现在包随仓提交，导入系统取的是带 __init__.py 的真包，流程照常。
        root = self.tmp / "leftover"
        cache = root / "research" / "ranked_replay" / "__pycache__"
        cache.mkdir(parents=True)
        (cache / "freeze.cpython-313.pyc").write_bytes(b"")
        with _extra_research_root(root):
            real = int2_binding.ranked_replay_freeze()
            self.assertEqual(Path(real.__file__).resolve(), (REPO_ROOT / "research" / "ranked_replay" / "freeze.py").resolve())
            self.assertEqual(int2_binding.validator_label(), int2_binding.VALIDATOR_LABEL)
            run = self.copy("staged")
            frozen = pipeline.freeze_phase(run, now=NOW, expected_release_sha256=self.published["release_sha256"])
            self.assertEqual(frozen, self.freeze_result)
            self.assertTrue(pipeline.score_phase(run)["integrity_ok"])

    def test_an_unusable_freeze_module_is_interface_drift_not_a_traceback(self):
        from research.blind_three_arm import cli

        def package(name: str, files: dict) -> Path:
            root = self.tmp / name
            base = root / "research" / "ranked_replay"
            base.mkdir(parents=True)
            for rel, text in files.items():
                (base / rel).write_text(text, encoding="utf-8")
            return root

        def changed(source: str, old: str, new: str) -> str:
            self.assertEqual(source.count(old), 1, old)
            return source.replace(old, new)

        # 仓里真实的 freeze.py 的源码：它只有绝对导入，拷到别处照样能用。
        real_source = (REPO_ROOT / "research" / "ranked_replay" / "freeze.py").read_text(encoding="utf-8")
        cases = {
            # freeze 模块改了名（包还在，别的文件也在）
            "renamed": {"__init__.py": "", "frozen.py": real_source},
            # freeze 在，但它自己的导入失败
            "broken_import": {"__init__.py": "", "freeze.py": "import pm_int3_no_such_module_for_this_test\n"},
            # freeze 在，但这个解释器读不了它（例如用了更新的语法）
            "syntax_error": {"__init__.py": "", "freeze.py": "def (:\n"},
            # freeze 导入得了，但格式名变了，或三个名字少了一个
            "schema_renamed": {"__init__.py": "", "freeze.py": changed(real_source, "pm725.ranked-replay/frozen/v1", "pm725.ranked-replay/frozen/v2")},
            "validate_renamed": {"__init__.py": "", "freeze.py": changed(real_source, "def validate(", "def check(")},
            "freeze_ranked_renamed": {"__init__.py": "", "freeze.py": changed(real_source, "def freeze_ranked(", "def freeze(")},
        }
        for name, files in cases.items():
            with self.subTest(case=name), _extra_research_root(package(name, files)):
                err = self.assertCode("int2_interface_drift", int2_binding.ranked_replay_freeze)
                self.assertIn("pinned to 8e16c9b", str(err))
                self.assertCode("int2_interface_drift", int2_binding.validator_label)
                self.assertEqual(envrecord.current_validator(), envrecord.NOT_AVAILABLE)
                self.assertCode("int2_interface_drift", pipeline.freeze_phase, self.copy("staged"), now=NOW)
                self.assertCode("int2_interface_drift", pipeline.score_phase, self.copy("frozen"))
                # 命令行：退出码 3，而且在写出任何东西之前就停下（不是回溯，也不是退出码 1 加一棵半截目录）。
                out_dir = self.tmp / f"cli-{name}"
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(cli.main(["run", "--out-dir", str(out_dir)]), 3)
                self.assertEqual(json.loads(out.getvalue())["error_code"], "int2_interface_drift")
                self.assertFalse(out_dir.exists())
                staged = self.copy("staged")
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(cli.main(["freeze", "--run-dir", str(staged), "--now", NOW]), 3)
                self.assertEqual(json.loads(out.getvalue())["error_code"], "int2_interface_drift")
                self.assertFalse((staged / "frozen").exists())
        # 一份内容相同、名字也对的 freeze 模块排在前面时照常用它。
        with _extra_research_root(package("matching", {"__init__.py": "", "freeze.py": real_source})):
            real = int2_binding.ranked_replay_freeze()
            self.assertEqual(Path(real.__file__).parent.parent.parent, self.tmp / "matching")
            self.assertEqual(int2_binding.validator_label(), int2_binding.VALIDATOR_LABEL)
            run = self.copy("staged")
            self.assertEqual(pipeline.freeze_phase(run, now=NOW, expected_release_sha256=self.published["release_sha256"]), self.freeze_result)
        self.assertIs(int2_binding.ranked_replay_freeze(), ranked_freeze)

    def test_pack_view_deletion_binding_category_invalid_anchor_and_boolean_seed(self):
        digests = {"expected_freeze_sha256": self.freeze_result["freeze_receipt_sha256"], "expected_release_sha256": self.published["release_sha256"]}
        # 题包视图被删（不是被改）：同样报 int2_pack_mismatch。
        run = self.copy("scored")
        (run / "frozen" / "int2" / pipeline.INT2_PACK_FILE).unlink()
        verified = pipeline.verify_phase(run, write=False, custody_only=True, **digests)
        self.assertFalse(verified["ok"])
        self.assertIn("int2_pack_mismatch", _codes(verified["issues"]))
        self.assertFalse(verified["checks"]["int2_binding_ok"])
        run = self.copy("frozen")
        (run / "frozen" / "int2" / pipeline.INT2_PACK_FILE).unlink()
        self.assertEqual(_codes(pipeline.score_phase(run)["integrity_issues"]), {"int2_pack_mismatch"})

        def relock_held(run: Path, arm: str, change) -> None:
            def edit(receipt):
                entry = receipt["arms"][arm]
                change(entry["int2_binding"])
                receipt["arms"][arm] = with_digest(entry, "arm_freeze_sha256")
                receipt["arm_freeze_sha256"][arm] = receipt["arms"][arm]["arm_freeze_sha256"]
                receipt.pop("freeze_receipt_sha256")
                receipt["freeze_receipt_sha256"] = digest_obj(receipt)

            _edit(run / "custodian" / "freeze_receipt.json", edit)
            shutil.copyfile(run / "custodian" / "freeze_receipt.json", run / "frozen" / "freeze_receipt.json")

        # 留存回执里的绑定被单独改掉：归在 int2_binding_ok 这一项下，不归在“输出被改”那一项下。
        run = self.copy("frozen")
        relock_held(run, "A", lambda binding: binding.update(run_id=binding["run_id"] + "-x"))
        pipeline.score_phase(run)
        verified = pipeline.verify_phase(run, write=False)
        self.assertEqual(verified["issues"], ["int2_binding_mismatch: A"])
        self.assertEqual({k for k, v in verified["checks"].items() if not v}, {"int2_binding_ok"})
        self.assertTrue(verified["checks"]["frozen_outputs_untampered_ok"])
        self.assertIn("int2_binding_mismatch", pipeline.INT2_CODES)
        # 快照对得上留存的锚，但结构不合规（留存回执是围着一份坏快照做的）：摘要比对通过之后的结构校验把它查出来。
        run = self.copy("frozen")

        def break_snapshot(snapshot):
            candidate = _answered(snapshot)["candidates"][0]
            candidate["premises"] = ["P", "P"]

        _edit(run / "frozen" / "int2" / "A.json", break_snapshot)
        broken = self._snapshot(run, "A")
        with self.assertRaises(ValueError):
            ranked_freeze.validate(self._pack_view(run), broken)
        relock_held(run, "A", lambda binding: binding.update(frozen_sha256=digest_obj(broken)))
        result = pipeline.score_phase(run)
        self.assertEqual(_codes(result["integrity_issues"]), {"int2_snapshot_invalid", "int2_binding_mismatch"})
        self.assertIn("int2_snapshot_invalid: A", result["integrity_issues"])
        self.assertNotIn("int2_frozen_mismatch", _codes(result["integrity_issues"]))
        # 这份围着坏快照做的回执就算对上了另行留存的摘要，结论也不变，不会被读成“接口变了”：
        # 由冻结输出重建的快照 INT-2 照样接受，对不上的是回执里的绑定。
        forged = read_json(run / "custodian" / "freeze_receipt.json")["freeze_receipt_sha256"]
        anchored = pipeline.score_phase(run, expected_freeze_sha256=forged)
        self.assertEqual(anchored["out_of_band_freeze_digest"], "matched")
        self.assertEqual(anchored["integrity_issues"], result["integrity_issues"])
        # 种子必须是整数：True == 1 在 Python 里成立，但布尔值不是种子。
        pack = {"items": [{"item_id": "t-1", "seed": 1}]}
        rows = [{"item_id": "t-1", "seed": 1, "status": "answered", "simple": None, "candidates": [
            {"candidate_id": "c-1", "premises": [], "conclusion": "R", "path_node_ids": [], "v4_trivial_bridge": False, "cross_slot_unaligned": False}]}]
        tiny = ranked_freeze.freeze_ranked(pack, rows, k=1, run_id="r", model_id="m", version_sha256="0" * 64)
        good = {"expected_sha256": digest_obj(tiny), "item_id": "t-1", "slot": "candidates", "candidate_id": "c-1"}
        self.assertEqual(int2_binding.resolve(tiny, seed=1, **good)["rank"], 1)
        self.assertCode("int2_tuple_unresolved", int2_binding.resolve, tiny, seed=True, **good)
        self.assertCode("int2_tuple_unresolved", int2_binding.resolve, tiny, seed=1.0, **good)

    def test_real_ranked_replay_validator_accepts_the_sample_snapshots(self):
        # #63 合入之前这个用例在 dev 上跳过（包不在）；现在包随仓提交，没有跳过分支。
        real = int2_binding.ranked_replay_freeze()
        self.assertIs(real, ranked_freeze)
        self.assertEqual(Path(real.__file__).resolve(), (REPO_ROOT / "research" / "ranked_replay" / "freeze.py").resolve())
        self.assertEqual((real.SCHEMA, int2_binding.INTERFACE), ("pm725.ranked-replay/frozen/v1",) * 2)
        self.assertEqual(set(real.STATUSES), {"answered", "empty", "refused", "timeout", "unmeasurable", "verification_pending"})
        self.assertEqual(int2_binding.validator_label(), int2_binding.VALIDATOR_LABEL)
        self.assertEqual(
            int2_binding.INTERFACE_PIN,
            {"issue": 60, "pull_request": 63, "commit": "8e16c9b26cf35914ff2b3155e83e4154dfff3cca", "state_when_pinned": "merged"},
        )
        # 直接调用给出的三份快照摘要，就是删镜像之前（镜像与真实校验函数并排跑的那一版，4b352d6）样例里的三个值：
        # 换成直接调用没有改变快照的任何一个字节。题包视图的摘要同理。
        before_the_mirror_was_removed = {
            "A": "709f00207cba4fa51a84cf3a03e892e38fdd25e7aafd08b3ad0b9fa60cb9e27c",
            "B": "f1f04b729bf9f6b89fa29c74a8a7a8862f88479c1f8cd61cfd1d377770311d2e",
            "C": "e836ee32f24c8950360e3a11ddbddb060b193458d669c2e91257ba6981919dff",
        }
        self.assertEqual(self.freeze_result["int2_frozen_sha256"], before_the_mirror_was_removed)
        self.assertEqual(self.freeze_result["int2_pack_sha256"], "fcc77ac99ef74d68bd14dd732016929d998c4e2fe89df696375e5096aaf457f5")
        for source in (sample.SAMPLE_EXPECTED / "frozen" / "int2", self.scored / "frozen" / "int2"):
            pack_view = read_json(source / pipeline.INT2_PACK_FILE)
            for arm in ARMS:
                snapshot = read_json(source / f"{arm}.json")
                real.validate(pack_view, snapshot)  # 抛异常即失败
                rebuilt = real.freeze_ranked(
                    pack_view, snapshot["rows"], k=snapshot["k"], run_id=snapshot["run_id"], model_id=snapshot["model_id"],
                    version_sha256=snapshot["version_sha256"],
                )
                self.assertEqual(rebuilt, snapshot)
                self.assertEqual(digest_obj(rebuilt), self._anchor(self.scored, arm))
                self.assertEqual(digest_obj(rebuilt), before_the_mirror_was_removed[arm])
                self.assertEqual(real.trial_id(pack_view["items"][0]), (pack_view["items"][0]["item_id"], _config()["seed"]))
        # 一次默认运行：产物与仓内样例逐字节相同，环境记录写的是这一个标签，
        # 而且 INT-2 的校验函数确实被调用了（冻结 3 次，评分、复算各 6 次，不是 0）。
        run = self.tmp / "direct-call"
        result = sample.run_sample(run)
        self.assertTrue(result["verify_ok"], result["verify_issues"])
        self.assertEqual(sample.compare_with_expected(run), [])
        records = _environment_records(run)
        self.assertEqual(sorted(records), ["freeze", "score", "verify"])
        for stage, calls in (("freeze", 3), ("score", 6), ("verify", 6)):
            self.assertEqual(records[stage]["int2_validator"], "research.ranked_replay.freeze", stage)
            self.assertEqual(records[stage]["int2_structural_check_calls"], {"research_ranked_replay_freeze": calls}, stage)
        # 命令行打印的标签就是这个字面值（INT-4 的装配步骤按字面值核对）；旧键已经没有了。
        from research.blind_three_arm import cli

        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = cli.main(["run", "--out-dir", str(self.tmp / "direct-call-cli")])
        summary = json.loads(out.getvalue())
        self.assertEqual((rc, summary["ok"], summary["matches_committed_sample"]), (0, True, True))
        self.assertEqual(summary["int2_validator"], "research.ranked_replay.freeze")
        self.assertNotIn("int2_validator_stdout_only", summary)
        self.assertEqual(summary["int2_frozen_sha256"], before_the_mirror_was_removed)


class TestEnvironmentRecord(_Staged):
    """环境记录 `environment/<阶段>.json`：记下每个阶段实际调用了几次 INT-2 的结构校验（标签现在只有一个）。

    它是自报的、没有摘要保护的记录，不进任何摘要；没有哪个阶段读它；
    删掉、改掉、换成别的东西，判定、报告字节和退出码都不变。
    """

    STATUS_KEYS = {"path", "written", "reason", "older_record", "in_tree_sha256"}

    def _digests(self) -> dict:
        return {"expected_freeze_sha256": self.freeze_result["freeze_receipt_sha256"], "expected_release_sha256": self.published["release_sha256"]}

    def _cli(self, *argv):
        from research.blind_three_arm import cli

        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = cli.main([str(a) for a in argv])
        return rc, json.loads(out.getvalue())

    def _written(self, stage: str) -> dict:
        return {"path": f"environment/{stage}.json", "written": True, "reason": None, "older_record": "replaced_or_absent", "in_tree_sha256": False}

    def _not_written(self, stage: str, reason: str, older_record: str) -> dict:
        return {"path": f"environment/{stage}.json", "written": False, "reason": reason, "older_record": older_record, "in_tree_sha256": False}

    def test_each_stage_leaves_a_record_of_the_validator_it_ran(self):
        label = int2_binding.VALIDATOR_LABEL
        freeze_digest = self.freeze_result["freeze_receipt_sha256"]

        def check(record: dict, stage: str, calls: int) -> None:
            # 键集合钉住：镜像删除之后没有了 int2_validator_choices（两个标签）和 int2_real_package_present。
            self.assertEqual(
                set(record),
                {
                    "schema", "tool_version", "stage", "int2_validator", "int2_structural_check_calls", "int2_interface_pin",
                    "about_freeze_receipt_sha256", "recorded_at", "in_tree_sha256", "in_any_digest", "read_by_any_stage",
                    "authenticated", "note",
                },
            )
            self.assertEqual((record["schema"], record["stage"]), (envrecord.SCHEMA, stage))
            self.assertEqual(record["int2_validator"], label, stage)
            # 次数是这一阶段里实际发生的调用，不是推断；只有 INT-2 的校验函数这一项。
            self.assertEqual(record["int2_structural_check_calls"], {int2_binding.CHECKER_KEY: calls}, stage)
            self.assertEqual(record["int2_interface_pin"], int2_binding.INTERFACE_PIN)
            self.assertEqual(record["about_freeze_receipt_sha256"], freeze_digest)
            self.assertEqual(record["recorded_at"], "not_recorded")
            for flag in ("in_tree_sha256", "in_any_digest", "read_by_any_stage", "authenticated"):
                self.assertIs(record[flag], False, flag)

        # 冻结、评分各写各的：冻结是三组各建一次快照；评分是三组各重建一次，再各校验一次盘上的快照。
        self.assertEqual(sorted(_environment_records(self.frozen)), ["freeze"])
        records = _environment_records(self.scored)
        self.assertEqual(sorted(records), ["freeze", "score"])
        check(records["freeze"], "freeze", 3)
        check(records["score"], "score", 6)
        self.assertEqual(self.freeze_result["environment_record"], self._written("freeze"))
        self.assertEqual(self.score_result["environment_record"], self._written("score"))
        # 复算：不写盘时不写记录；全范围与窄范围各写各的，互不覆盖。
        run = self.copy("scored")
        dry = pipeline.verify_phase(run, write=False, **self._digests())
        self.assertEqual(dry["environment_record"], self._not_written("verify", "no_write_requested", "not_touched"))
        self.assertEqual(sorted(_environment_records(run)), ["freeze", "score"])
        full = pipeline.verify_phase(run, **self._digests())
        self.assertEqual(full["environment_record"], self._written("verify"))
        full_bytes = (run / "environment" / "verify.json").read_bytes()
        narrow = pipeline.verify_phase(run, custody_only=True, **self._digests())
        self.assertEqual(narrow["environment_record"], self._written("verify_custody_only"))
        self.assertEqual((run / "environment" / "verify.json").read_bytes(), full_bytes)
        records = _environment_records(run)
        check(records["verify"], "verify", 6)
        check(records["verify_custody_only"], "verify_custody_only", 6)
        # 四个阶段名对应的路径，就是清单排除的全部路径。
        self.assertEqual({f"environment/{stage}.json" for stage in records}, set(envrecord.ENVIRONMENT_FILES))
        self.assertEqual(read_json(sample.SAMPLE_EXPECTED / "tree_manifest.json")["not_in_tree_sha256"],
                         {"paths": list(envrecord.ENVIRONMENT_FILES), "reason": envrecord.EXCLUSION_REASON})
        # 返回值里的 environment_record 不在写盘的复算报告里；带摘要的产物里没有校验标签，也不提 environment/。
        self.assertNotIn("environment_record", read_json(run / "custodian" / "verify_report.json"))
        self.assertNotIn("environment_record", read_json(run / "report" / "verify_summary.json"))
        for rel in tree_files(run):
            if rel in envrecord.ENVIRONMENT_FILES:
                continue
            text = (run / rel).read_text(encoding="utf-8")
            for needle in (label, "local_mirror", "int2_validator", "environment"):
                self.assertNotIn(needle, text, rel)
        # 一个阶段没走到结构校验时，次数如实变少：三份快照都被删，评分只剩逐组重建的那三次。
        run = self.copy("frozen")
        for arm in ARMS:
            (run / "frozen" / "int2" / f"{arm}.json").unlink()
        self.assertEqual(_codes(pipeline.score_phase(run)["integrity_issues"]), {"int2_frozen_mismatch"})
        self.assertEqual(_environment_records(run)["score"]["int2_structural_check_calls"], {int2_binding.CHECKER_KEY: 3})

    def test_two_default_runs_agree_on_every_file_and_only_the_records_stay_outside_the_manifest(self):
        # 镜像删除之前，这个用例拿“只有镜像”和“镜像加真实校验函数”两条分支各跑一次：其余产物逐字节相同，只有环境记录不同。
        # 现在只有一条分支，标签是常量，调用次数只取决于这一次运行：两次默认运行连三份环境记录也逐字节相同。
        # 记录仍然不进清单（它是自报的、没有摘要保护的记录，规矩没有变）。
        committed = read_json(sample.SAMPLE_EXPECTED / "tree_manifest.json")
        stages = ("freeze", "score", "verify")
        label = int2_binding.VALIDATOR_LABEL
        runs, summaries, rechecks = {}, {}, {}
        for name in ("first", "second"):
            runs[name] = self.tmp / f"{name}-api"
            result = sample.run_sample(runs[name])
            self.assertTrue(result["verify_ok"], result["verify_issues"])
            self.assertEqual(result["environment_records"], [self._written(stage) for stage in stages])
            rc, summaries[name] = self._cli("run", "--out-dir", self.tmp / f"{name}-cli")
            self.assertEqual(rc, 0, name)
            rc, rechecks[name] = self._cli(
                "verify", "--run-dir", self.tmp / f"{name}-cli", "--custody-only",
                "--expected-freeze-sha256", summaries[name]["freeze_receipt_sha256"],
            )
            self.assertEqual(rc, 0, name)

        # 两次的产物都与仓内样例逐字节相同，清单（含 tree_sha256）也相同；盘上比清单多出来的只有三份环境记录。
        files = {}
        for name, run in runs.items():
            self.assertEqual(sample.compare_with_expected(run), [], name)
            self.assertEqual(sample.tree_manifest(run), committed, name)
            files[name] = tree_files(run)
            self.assertEqual(set(files[name]) - set(committed["files"]), {f"environment/{stage}.json" for stage in stages}, name)
            self.assertEqual(len(files[name]), committed["file_count"] + len(stages), name)
        self.assertEqual(files["first"], files["second"])
        expected_calls = {"freeze": 3, "score": 6, "verify": 6}
        for stage in stages:
            record = _environment_records(runs["first"])[stage]
            self.assertEqual(record["int2_validator"], label)
            self.assertEqual(record["int2_structural_check_calls"], {int2_binding.CHECKER_KEY: expected_calls[stage]})
        # 命令行：两次打印的摘要相同（只有耗时不同）；记录写在哪也打印出来；旧键已经没有了。
        for name in runs:
            summary = summaries[name]
            self.assertTrue(summary["ok"] and summary["matches_committed_sample"], name)
            self.assertEqual((summary["tree_sha256"], summary["file_count"]), (committed["tree_sha256"], committed["file_count"]))
            self.assertEqual(summary["int2_validator"], label)
            self.assertNotIn("int2_validator_stdout_only", summary)
            self.assertEqual(summary["environment_records"], [self._written(stage) for stage in stages])
            self.assertEqual(rechecks[name]["int2_validator"], label)
            self.assertEqual(rechecks[name]["environment_record"], self._written("verify_custody_only"))
            written = read_json(self.tmp / f"{name}-cli" / "environment" / "verify_custody_only.json")
            self.assertEqual((written["stage"], written["int2_validator"]), ("verify_custody_only", label))

        def stable(doc: dict) -> dict:
            return {k: v for k, v in doc.items() if k != "elapsed_ms_stdout_only"}

        self.assertEqual(stable(summaries["first"]), stable(summaries["second"]))
        self.assertEqual(rechecks["first"], rechecks["second"])

    def test_deleting_or_tampering_with_the_record_changes_no_verdict(self):
        base = self.tmp / "base"
        sample.run_sample(base)
        digests = self._digests()
        cli_digests = ("--expected-freeze-sha256", digests["expected_freeze_sha256"], "--expected-release-sha256", digests["expected_release_sha256"])
        env = envrecord.ENVIRONMENT_DIR
        truthful = int2_binding.validator_label()
        other = "some_other_validator_that_never_ran"
        watched = (
            "custodian/freeze_receipt.json", "custodian/custodian_report.json", "custodian/verify_report.json",
            "frozen/freeze_receipt.json", "report/deidentified_report.json", "report/verify_summary.json",
        )

        def outcome(run: Path):
            """评分、带摘要的全范围复算、不带摘要的窄范围复算：各自的退出码和整份输出，加上关键产物的字节。

            输出里的 `environment_record`（记录写成没有）单独拿出来返回，其余部分逐项比较。
            """
            commands = {
                "score": ("score", "--run-dir", run, "--expected-freeze-sha256", digests["expected_freeze_sha256"]),
                "verify_with_digests": ("verify", "--run-dir", run, *cli_digests),
                "verify_without_digest": ("verify", "--run-dir", run, "--custody-only", "--no-write"),
            }
            result, statuses = {}, {}
            for name, argv in commands.items():
                rc, doc = self._cli(*argv)
                statuses[name] = doc.pop("environment_record")
                self.assertEqual(set(statuses[name]), self.STATUS_KEYS)
                result[name] = (rc, doc)
            result["bytes"] = {rel: (run / rel).read_bytes() for rel in watched}
            return result, [statuses["score"], statuses["verify_with_digests"]]

        def lie(run: Path) -> None:
            # 把每份记录改成说用了另一套校验，并塞进一堆“都通过了”的说法。
            for path in sorted((run / env).glob("*.json")):
                _edit(path, lambda d: d.update(
                    int2_validator=other, authenticated=True, in_any_digest=True, read_by_any_stage=True,
                    ok=True, anchored=True, conclusion=pipeline.CONCLUSION_ANCHORED, integrity_ok=True,
                ))

        def garbage(run: Path) -> None:
            for path in sorted((run / env).glob("*.json")):
                path.write_bytes(b"\x00\xff{ not json")

        def directory_becomes_file(run: Path) -> None:
            shutil.rmtree(run / env)
            (run / env).write_text("not a directory\n", encoding="utf-8")

        def records_become_directories(run: Path) -> None:
            for stage in ("score", "verify", "verify_custody_only"):
                path = run / env / f"{stage}.json"
                if path.exists():
                    path.unlink()
                path.mkdir()
                (path / "inner.json").write_text("{}\n", encoding="utf-8")

        def records_become_symlinks(run: Path) -> None:
            # 指向保管端留存的回执：顺着链接写的话，本层自己就会把它改掉。
            for stage in ("score", "verify", "verify_custody_only"):
                path = run / env / f"{stage}.json"
                if path.exists():
                    path.unlink()
                path.symlink_to(run / "custodian" / "freeze_receipt.json")

        def directory_becomes_symlink(run: Path) -> None:
            shutil.rmtree(run / env)
            (run / env).symlink_to(run / "custodian", target_is_directory=True)

        def records_become_hard_links(run: Path) -> None:
            # 普通文件，但与保管端留存的回执是同一个文件：就地改写的话，回执会被一起改掉。
            for stage in ("score", "verify", "verify_custody_only"):
                path = run / env / f"{stage}.json"
                if path.exists():
                    path.unlink()
                os.link(run / "custodian" / "freeze_receipt.json", path)

        # (改法, 改完后各阶段还写不写得出记录的原因；None = 照常写出, 改完后样例清单比对的结果；None = 不比)
        cases = {
            "deleted_directory": (lambda run: shutil.rmtree(run / env), None, []),
            "deleted_one_record": (lambda run: (run / env / "verify.json").unlink(), None, []),
            "rewritten_to_name_another_validator": (lie, None, []),
            "garbage_bytes": (garbage, None, []),
            "extra_file_in_the_directory": (lambda run: (run / env / "notes.txt").write_text("x\n", encoding="utf-8"), None, ["unexpected: environment/notes.txt"]),
            "directory_becomes_file": (directory_becomes_file, envrecord.REASON_DIR_NOT_PLAIN, ["unexpected: environment"]),
            "records_become_directories": (
                records_become_directories, envrecord.REASON_FILE_NOT_PLAIN,
                [f"unexpected: environment/{stage}.json/inner.json" for stage in ("score", "verify", "verify_custody_only")],
            ),
            "records_become_symlinks": (records_become_symlinks, envrecord.REASON_FILE_NOT_PLAIN, []),
            # 这一种不比：`environment` 本身不在排除的路径里，它是符号链接时清单按 `symlink_rejected` 拒收
            # （`test_sample_manifest_skips_the_records_without_opening_them` 里断言）。
            "directory_becomes_symlink": (directory_becomes_symlink, envrecord.REASON_DIR_NOT_PLAIN, None),
            "records_become_hard_links": (records_become_hard_links, None, []),
        }
        self.assertEqual(len(cases), 10)
        untouched = self.tmp / "untouched"
        shutil.copytree(base, untouched)
        want, statuses = outcome(untouched)
        self.assertEqual({name: want[name][0] for name in ("score", "verify_with_digests", "verify_without_digest")},
                         {"score": 0, "verify_with_digests": 0, "verify_without_digest": 4})
        self.assertTrue(want["score"][1]["integrity_ok"])
        self.assertEqual(want["verify_with_digests"][1]["conclusion"], pipeline.CONCLUSION_ANCHORED)
        self.assertEqual(want["verify_without_digest"][1]["conclusion"], pipeline.CONCLUSION_NOT_ANCHORED)
        self.assertEqual(statuses, [self._written("score"), self._written("verify")])
        for name, (mutate, reason, manifest_diff) in cases.items():
            with self.subTest(case=name):
                run = self.tmp / name
                shutil.copytree(base, run)
                try:
                    mutate(run)
                except (OSError, NotImplementedError) as exc:
                    if "link" not in name:
                        raise
                    self.skipTest(f"本机不能创建符号链接或硬链接，无法构造这一种改法：{exc.__class__.__name__}")
                if manifest_diff is not None:
                    # 样例比对同样不看环境记录（不打开，是链接也不拒收）；但 environment/ 下多出来的别的东西照样报（排除的是确切的路径）。
                    self.assertEqual(sample.compare_with_expected(run), manifest_diff)
                got, statuses = outcome(run)
                self.assertEqual(got, want)
                if reason is None:
                    self.assertEqual(statuses, [self._written("score"), self._written("verify")])
                    # 这一阶段照常写出自己的记录，盖掉被改过的内容。
                    for stage in ("score", "verify"):
                        record = read_json(run / env / f"{stage}.json")
                        self.assertEqual((record["int2_validator"], record["authenticated"]), (truthful, False))
                        self.assertNotIn("anchored", record)
                else:
                    # 路径不是普通目录、普通文件时不写，原处的东西也不碰。
                    self.assertEqual(statuses, [self._not_written(stage, reason, "not_touched") for stage in ("score", "verify")])
                if name == "records_become_symlinks":
                    self.assertTrue((run / env / "verify.json").is_symlink())
                if name == "records_become_hard_links":
                    # 记录是改名到位的新文件，不再与留存回执是同一个文件；回执的字节没变（上面的 bytes 一项已比过）。
                    self.assertFalse(os.path.samefile(run / env / "verify.json", run / "custodian" / "freeze_receipt.json"))
                # 写入用的临时文件没有留下。
                if (run / env).is_dir() and not (run / env).is_symlink():
                    self.assertEqual([p.name for p in (run / env).iterdir() if p.name.endswith(".tmp")], [])
                if name == "directory_becomes_symlink":
                    # 没有顺着目录链接把记录写进保管端目录。
                    self.assertEqual([p.name for p in (run / "custodian").iterdir() if p.name in ("score.json", "verify.json", "verify_custody_only.json")], [])
        # 反过来也一样：记录里写什么都不能让没过的复算通过。
        run = self.tmp / "failing"
        shutil.copytree(base, run)
        _edit(run / "report" / "deidentified_report.json", lambda d: d["arms"]["A"]["top1"].update(hits=9))
        lie(run)
        rc, doc = self._cli("verify", "--run-dir", run, "--no-write", *cli_digests)
        self.assertEqual((rc, doc["ok"], doc["conclusion"]), (3, False, pipeline.CONCLUSION_FAILED))
        self.assertEqual(self._cli("verify", "--run-dir", run, "--no-write")[0], 3)

    def test_the_legacy_stdout_key_is_gone_and_the_label_is_one_pinned_literal(self):
        # 加环境记录之前，`run` / `freeze` 用 `int2_validator_stdout_only` 打印校验标签；之后它作为 `int2_validator` 的
        # 同值别名为 INT-4（#62）的装配步骤保留过一段时间。#63 合入、镜像删除时一并删掉：四个子命令都只给 `int2_validator`。
        from research.blind_three_arm import cli

        self.assertFalse(hasattr(cli, "LEGACY_VALIDATOR_KEY"))
        # 标签按字面钉住：INT-4 拿字面值来比，改了要让这里先红。镜像时代的两个标签已经没有了。
        label = "research.ranked_replay.freeze"
        self.assertEqual(int2_binding.VALIDATOR_LABEL, label)
        self.assertEqual(int2_binding.CHECKER_KEY, "research_ranked_replay_freeze")
        for gone in ("MIRROR_LABEL", "REAL_LABEL", "CHECKER_MIRROR", "CHECKER_REAL", "real_package_present", "real_freeze_module"):
            self.assertFalse(hasattr(int2_binding, gone), gone)

        def cli_text(*argv):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                rc = cli.main([str(a) for a in argv])
            return rc, out.getvalue()

        run = self.tmp / "run"
        staged = self.tmp / "staged"
        shutil.copytree(self.staged, staged)
        digest = self.freeze_result["freeze_receipt_sha256"]
        commands = {
            "run": ("run", "--out-dir", run),
            "freeze": ("freeze", "--run-dir", staged, "--now", NOW, "--expected-release-sha256", self.published["release_sha256"]),
            "score": ("score", "--run-dir", staged),
            "verify": ("verify", "--run-dir", staged, "--no-write", "--expected-freeze-sha256", digest),
        }
        for name, argv in commands.items():
            rc, text = cli_text(*argv)
            doc = json.loads(text)
            self.assertEqual((rc, doc["int2_validator"]), (0, label), name)
            self.assertNotIn("int2_validator_stdout_only", doc, name)
            for stale in ("int2_validator_stdout_only", "local_mirror", "353b662"):
                self.assertNotIn(stale, text, name)
            if name == "freeze":
                self.assertEqual(doc["freeze_receipt_sha256"], digest)

    def test_a_failed_record_write_leaves_no_temporary_file_and_no_stale_record(self):
        # 场景：运行目录里的记录是更早的一次运行写的；后来重跑评分和复算，产物被重写，记录却写不成。
        # 此时旧记录若留着，就是“新产物旁边躺着一份更早的记录”，目录里看不出它过期。
        # 镜像删除之前，旧记录和新记录靠标签分得出来（只有镜像 / 镜像加真实校验函数）；现在标签是常量，
        # 所以这里给旧记录打上一个记号，用它来认“这一份是不是更早写的”。
        import errno
        from unittest import mock

        env = envrecord.ENVIRONMENT_DIR
        digests = self._digests()
        cli_digests = ("--expected-freeze-sha256", digests["expected_freeze_sha256"], "--expected-release-sha256", digests["expected_release_sha256"])
        watched = (
            "custodian/freeze_receipt.json", "custodian/custodian_report.json", "custodian/verify_report.json",
            "frozen/freeze_receipt.json", "report/deidentified_report.json", "report/verify_summary.json",
        )
        base = self.tmp / "base"
        sample.run_sample(base)
        earlier, current = "written_by_an_earlier_run", int2_binding.VALIDATOR_LABEL
        for path in sorted((base / env).glob("*.json")):
            _edit(path, lambda d: d.update(int2_validator=earlier))
        self.assertEqual({r["int2_validator"] for r in _environment_records(base).values()}, {earlier})
        real_open, real_replace, real_unlink = Path.open, os.replace, Path.unlink

        def in_env(path) -> bool:
            return Path(path).parent.name == env

        def is_temporary(path) -> bool:
            return in_env(path) and Path(path).name.endswith(".tmp")

        class FailingHandle:
            """写进去 10 个字节之后报磁盘已满。"""

            def __init__(self, handle) -> None:
                self.handle = handle

            def __enter__(self):
                return self

            def __exit__(self, *exc) -> bool:
                self.handle.close()
                return False

            def write(self, data) -> int:
                self.handle.write(data[:10])
                raise OSError(errno.ENOSPC, "No space left on device")

        def open_then_fail_on_write(path, mode="r", *args, **kwargs):
            handle = real_open(path, mode, *args, **kwargs)
            return FailingHandle(handle) if is_temporary(path) and mode == "xb" else handle

        def open_denied(path, mode="r", *args, **kwargs):
            if is_temporary(path) and mode == "xb":
                raise PermissionError(errno.EACCES, "Permission denied")
            return real_open(path, mode, *args, **kwargs)

        def replace_fails(src, dst, *args, **kwargs):
            if is_temporary(src):
                raise OSError(errno.EIO, "Input/output error")
            return real_replace(src, dst, *args, **kwargs)

        def unlink_denied(path, *args, **kwargs):
            if in_env(path):
                raise PermissionError(errno.EACCES, "Permission denied")
            return real_unlink(path, *args, **kwargs)

        def stages(run: Path):
            """重跑评分和带摘要的复算：`{阶段: (退出码, 去掉 environment_record 的输出)}`、两份写入状态、关键产物字节。"""
            rc_score, score = self._cli("score", "--run-dir", run, "--expected-freeze-sha256", digests["expected_freeze_sha256"])
            rc_verify, verify = self._cli("verify", "--run-dir", run, *cli_digests)
            statuses = {"score": score.pop("environment_record"), "verify": verify.pop("environment_record")}
            return {"score": (rc_score, score), "verify": (rc_verify, verify)}, statuses, {rel: (run / rel).read_bytes() for rel in watched}

        def listing(run: Path) -> list[str]:
            return sorted(p.name for p in (run / env).iterdir())

        healthy = self.tmp / "healthy"
        shutil.copytree(base, healthy)
        want, statuses, want_bytes = stages(healthy)
        self.assertEqual((want["score"][0], want["verify"][0]), (0, 0))
        self.assertEqual((want["score"][1]["int2_validator"], want["verify"][1]["int2_validator"]), (current,) * 2)
        self.assertEqual(statuses, {"score": self._written("score"), "verify": self._written("verify")})
        # 写得成时，重跑过的两个阶段的记录换成了这一次的；没重跑的冻结那份还是更早的。
        self.assertEqual(
            {stage: record["int2_validator"] for stage, record in _environment_records(healthy).items()},
            {"freeze": earlier, "score": current, "verify": current},
        )

        temporary = f".verify.json.{os.getpid()}.tmp"
        # (注入的故障, 写入状态里的 reason, 目录里除 freeze.json 之外还剩什么)
        cases = {
            "disk_full_after_the_temporary_file_was_created": (mock.patch.object(Path, "open", open_then_fail_on_write), "write_failed_OSError", []),
            "rename_into_place_fails": (mock.patch.object(os, "replace", replace_fails), "write_failed_OSError", []),
            "temporary_file_cannot_be_created": (mock.patch.object(Path, "open", open_denied), "write_failed_PermissionError", []),
            # 同名的临时文件已经在了（别的进程留下的）：独占创建失败。它不是本次创建的，不删。
            "foreign_file_already_has_the_temporary_name": (None, "write_failed_FileExistsError", [temporary]),
        }
        for name, (fault, reason, left) in cases.items():
            with self.subTest(case=name):
                run = self.tmp / name
                shutil.copytree(base, run)
                if fault is None:
                    (run / env / temporary).write_bytes(b"left by someone else\n")
                    got, statuses, got_bytes = stages(run)
                    want_status = {"score": self._written("score"), "verify": self._not_written("verify", reason, "removed_or_absent")}
                else:
                    with fault:
                        got, statuses, got_bytes = stages(run)
                    want_status = {stage: self._not_written(stage, reason, "removed_or_absent") for stage in ("score", "verify")}
                # 退出码、整份输出、产物字节都与写得成时相同：记录写不成不改变任何结论。
                self.assertEqual(got, want)
                self.assertEqual(got_bytes, want_bytes)
                self.assertEqual(statuses, want_status)
                # 没有留下临时文件；写不成的阶段也没有留下更早的那份记录。
                self.assertEqual(listing(run), sorted(["freeze.json", *left, *(f"{s}.json" for s, st in want_status.items() if st["written"])]))
                self.assertEqual(sample.compare_with_expected(run), [f"unexpected: {env}/{rel}" for rel in left])
                if left:
                    self.assertEqual((run / env / temporary).read_bytes(), b"left by someone else\n")
                    (run / env / temporary).unlink()
                # 故障消失后同一个进程重跑，记录照常写出（此前留下的临时文件会让独占创建失败）。
                again, statuses, again_bytes = stages(run)
                self.assertEqual((again, again_bytes), (want, want_bytes))
                self.assertEqual(statuses, {"score": self._written("score"), "verify": self._written("verify")})
                self.assertEqual(listing(run), ["freeze.json", "score.json", "verify.json"])
                self.assertEqual(_environment_records(run)["verify"]["int2_validator"], current)
                self.assertEqual(sample.compare_with_expected(run), [])

        # 单看 `write`：前面没有 `drop_previous` 先删过，它自己写不成时也把更早的那份记录删掉。
        with self.subTest(case="write_alone_removes_the_older_record"):
            run = self.tmp / "write-alone"
            shutil.copytree(base, run)
            record = envrecord.build("verify", calls_before=int2_binding.structural_check_calls(), freeze_receipt_sha256=None)
            with mock.patch.object(Path, "open", open_then_fail_on_write):
                status = envrecord.write(run, "verify", record)
            self.assertEqual(status, self._not_written("verify", "write_failed_OSError", "removed_or_absent"))
            self.assertEqual(listing(run), ["freeze.json", "score.json"])
            self.assertEqual(envrecord.write(run, "verify", record), self._written("verify"))
            self.assertEqual(read_json(run / env / "verify.json"), record)

        # 删不掉的情况如实报出来，不装作没事。目录里的东西一样都删不了、临时文件又写到一半失败：
        # 旧记录还在原处（说的仍是更早的那次运行），临时文件也留下了；两样都记在写入状态里。结论照旧。
        with self.subTest(case="nothing_in_the_directory_can_be_removed"):
            run = self.tmp / "undeletable"
            shutil.copytree(base, run)
            with mock.patch.object(Path, "open", open_then_fail_on_write), mock.patch.object(Path, "unlink", unlink_denied):
                got, statuses, got_bytes = stages(run)
            self.assertEqual((got, got_bytes), (want, want_bytes))
            self.assertEqual(
                statuses,
                {stage: self._not_written(stage, "write_failed_OSError_temporary_file_left", "left_in_place") for stage in ("score", "verify")},
            )
            self.assertEqual(listing(run), sorted([f".score.json.{os.getpid()}.tmp", temporary, "freeze.json", "score.json", "verify.json"]))
            self.assertEqual(_environment_records(run)["verify"]["int2_validator"], earlier)

        # 同一件事不靠替身：把 environment/ 设成只读目录（复核时的复现步骤）。目录项既加不了也删不了，旧记录留在原处。
        with self.subTest(case="directory_is_read_only"):
            run = self.tmp / "read-only"
            shutil.copytree(base, run)
            os.chmod(run / env, 0o555)
            self.addCleanup(os.chmod, run / env, 0o755)
            try:
                (run / env / "probe").write_bytes(b"")
            except OSError:
                pass
            else:
                (run / env / "probe").unlink()
                self.skipTest("本机的目录权限位挡不住写入（管理员账户或 Windows），无法用只读目录构造这一种情况；上面的替身用例已覆盖同一条路径")
            got, statuses, got_bytes = stages(run)
            self.assertEqual((got, got_bytes), (want, want_bytes))
            self.assertEqual(
                statuses, {stage: self._not_written(stage, "write_failed_PermissionError", "left_in_place") for stage in ("score", "verify")}
            )
            self.assertEqual(listing(run), ["freeze.json", "score.json", "verify.json"])
            self.assertEqual({r["int2_validator"] for r in _environment_records(run).values()}, {earlier})

        # 阶段写产物写到一半就中断：上一次的记录在动手写产物之前已经删掉，留下的是“没有记录”，不是过期的记录。
        with self.subTest(case="stage_interrupted_while_writing_its_reports"):
            run = self.tmp / "interrupted"
            shutil.copytree(base, run)
            real_dump = pipeline.dump_json

            def dump_then_stop(path, doc, *args, **kwargs):
                real_dump(path, doc, *args, **kwargs)
                if Path(path).name == "verify_report.json":
                    raise OSError(errno.EIO, "Input/output error")

            with mock.patch.object(pipeline, "dump_json", dump_then_stop), self.assertRaises(OSError):
                pipeline.verify_phase(run, **digests)
            self.assertEqual(listing(run), ["freeze.json", "score.json"])
            # 没要求写盘的复算什么都不写，上一次的记录也不动。
            dry = pipeline.verify_phase(run, write=False, custody_only=True, **digests)
            self.assertEqual(dry["environment_record"], self._not_written("verify_custody_only", "no_write_requested", "not_touched"))
            self.assertEqual(listing(run), ["freeze.json", "score.json"])
            before = (run / env / "score.json").read_bytes()
            pipeline.verify_phase(run, write=False, **digests)
            self.assertEqual((run / env / "score.json").read_bytes(), before)
            # 评分也一样：写第一份评分产物时中断，评分上一次的记录已经不在；别的阶段的记录不动。
            run = self.tmp / "interrupted-score"
            shutil.copytree(base, run)

            def dump_and_stop(path, doc, *args, **kwargs):
                real_dump(path, doc, *args, **kwargs)
                raise OSError(errno.EIO, "Input/output error")

            with mock.patch.object(pipeline, "dump_json", dump_and_stop), self.assertRaises(OSError):
                pipeline.score_phase(run, expected_freeze_sha256=digests["expected_freeze_sha256"])
            self.assertEqual(listing(run), ["freeze.json", "verify.json"])
            # 冻结：一轮只冻结一次，正常流程里冻结之前不会有它自己的记录。这里往还没冻结的目录里放一份
            # （比如从别的运行目录拷来的），冻结写第一个文件时中断：那份记录同样已经不在。
            run = self.copy("staged")
            (run / env).mkdir()
            (run / env / "freeze.json").write_bytes((base / env / "freeze.json").read_bytes())
            real_write = pipeline.write_bytes

            def write_and_stop(path, data, *args, **kwargs):
                real_write(path, data, *args, **kwargs)
                raise OSError(errno.EIO, "Input/output error")

            with mock.patch.object(pipeline, "write_bytes", write_and_stop), self.assertRaises(OSError):
                pipeline.freeze_phase(run, now=NOW, expected_release_sha256=digests["expected_release_sha256"])
            self.assertTrue((run / "frozen").is_dir())  # 确实走到了写产物那一步
            self.assertEqual(listing(run), [])

        # `drop_previous` 只删普通文件：符号链接和目录原样留着，链接另一头的文件不受影响；什么情况下都不抛错。
        # 硬链接单独一段：做不了硬链接的文件系统上只跳过这一段，下面删普通文件、目录、符号链接的一段照常做。
        with self.subTest(case="drop_previous_removes_a_hard_link_and_leaves_the_other_end"):
            run = self.tmp / "drop-hard-link"
            shutil.copytree(base, run)
            held = run / "custodian" / "freeze_receipt.json"
            held_bytes = held.read_bytes()
            (run / env / "verify.json").unlink()
            try:
                os.link(held, run / env / "verify.json")
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"本机不能创建硬链接，无法构造这一种情况：{exc.__class__.__name__}")
            envrecord.drop_previous(run, "verify")
            self.assertEqual((listing(run), held.read_bytes()), (["freeze.json", "score.json"], held_bytes))
        with self.subTest(case="drop_previous_only_removes_plain_files"):
            run = self.tmp / "drop"
            shutil.copytree(base, run)
            held = run / "custodian" / "freeze_receipt.json"
            held_bytes = held.read_bytes()
            envrecord.drop_previous(run, "verify")
            self.assertEqual((listing(run), held.read_bytes()), (["freeze.json", "score.json"], held_bytes))
            (run / env / "score.json").unlink()
            (run / env / "score.json").mkdir()
            envrecord.drop_previous(run, "score")
            self.assertTrue((run / env / "score.json").is_dir())
            try:
                (run / env / "verify.json").symlink_to(held)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"本机不能创建符号链接，无法构造这一种情况：{exc.__class__.__name__}")
            envrecord.drop_previous(run, "verify")
            self.assertTrue((run / env / "verify.json").is_symlink())
            self.assertEqual(held.read_bytes(), held_bytes)
            shutil.rmtree(run / env)
            (run / env).symlink_to(run / "custodian", target_is_directory=True)
            (run / "custodian" / "verify.json").write_bytes(b"not a record\n")
            envrecord.drop_previous(run, "verify")
            self.assertEqual((run / "custodian" / "verify.json").read_bytes(), b"not a record\n")
            envrecord.drop_previous(self.tmp / "no-such-run", "verify")

    def test_where_hard_links_cannot_be_made_the_drop_previous_case_skips_instead_of_erroring(self):
        # 起因：上一条用例里 `drop_previous` 的硬链接那一段原先直接调用 `os.link`，没有守卫；做不了硬链接的文件系统上
        # 它报错，整条用例记成一条报错，而不是“这个环境构造不了”。这里让 `os.link` 一律报错，把那条用例再跑一遍。
        import errno
        from unittest import mock

        result = unittest.TestResult()
        with mock.patch.object(os, "link", side_effect=PermissionError(errno.EPERM, "Operation not permitted")) as denied:
            type(self)("test_a_failed_record_write_leaves_no_temporary_file_and_no_stale_record").run(result)
        self.assertEqual(denied.call_count, 1)  # 确实走到了建硬链接的那一句
        self.assertEqual([(str(test), text) for test, text in result.errors + result.failures], [])
        # 构造不了的那一段是跳过，原因只说硬链接；别的段照常做（本机做不了符号链接、权限位挡不住时，它们各有自己的跳过）。
        self.assertEqual([r for _, r in result.skipped if "硬链接" in r], ["本机不能创建硬链接，无法构造这一种情况：PermissionError"])
        self.assertEqual(result.testsRun, 1)

    def test_no_stage_reads_the_environment_directory(self):
        import ast

        run = self.tmp / "spied"
        sample.run_sample(run)
        self.assertEqual(sorted(_environment_records(run)), ["freeze", "score", "verify"])
        with _spy_on_reads() as read_paths:
            scored = pipeline.score_phase(run, expected_freeze_sha256=self._digests()["expected_freeze_sha256"])
            full = pipeline.verify_phase(run, **self._digests())
            narrow = pipeline.verify_phase(run, custody_only=True, **self._digests())
        self.assertTrue(scored["integrity_ok"] and full["ok"] and narrow["ok"])
        # 探针确实看得到读文件：保管端留存的回执、冻结目录里的输出都读过。
        self.assertIn(os.path.abspath(run / "custodian" / "freeze_receipt.json"), read_paths)
        self.assertIn(os.path.abspath(run / "frozen" / "arms" / "A" / "arm_output.json"), read_paths)
        self.assertGreater(len(read_paths), 100)
        # 评分和两种范围的复算，都没有打开过 environment/ 下的任何文件来读。
        self.assertEqual(_under(run / envrecord.ENVIRONMENT_DIR, read_paths), [])
        # 三份记录这一轮都被重写过（写入不算读）。
        self.assertEqual(
            [r["environment_record"] for r in (scored, full, narrow)],
            [self._written("score"), self._written("verify"), self._written("verify_custody_only")],
        )

        # 静态的一面：环境记录模块里没有任何读文件、列目录的调用；唯一的 open 是独占创建、只写（"xb"）。
        package = REPO_ROOT / "research" / "blind_three_arm"
        called, open_modes = set(), []
        for node in ast.walk(ast.parse((package / "envrecord.py").read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                called.add(name)
                if name == "open":
                    open_modes.append([arg.value for arg in node.args if isinstance(arg, ast.Constant)])
        self.assertEqual(open_modes, [["xb"]])
        self.assertIn("replace", called)
        self.assertEqual(
            called & {"read_json", "read_bytes", "read_text", "load_json", "read", "load", "loads", "tree_files", "iterdir", "glob", "rglob", "listdir", "scandir"},
            set(),
        )
        # 包里别的模块只通过这几个名字碰它：阶段函数写入（写产物前先删掉上一次的）、样例清单按路径排除、命令行打印标签。
        # 别处没有写死的 environment 路径。
        used: dict[str, set[str]] = {}
        for path in sorted(package.glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "envrecord":
                    used.setdefault(path.name, set()).add(node.attr)
                if path.name != "envrecord.py" and isinstance(node, ast.Constant) and isinstance(node.value, str):
                    self.assertFalse(node.value == "environment" or node.value.startswith("environment/"), (path.name, node.value))
        self.assertEqual(
            used,
            {
                "pipeline.py": {"drop_previous", "record_stage", "STAGE_FREEZE", "STAGE_SCORE", "STAGE_VERIFY", "STAGE_VERIFY_CUSTODY_ONLY"},
                "sample.py": {"ENVIRONMENT_FILES", "EXCLUSION_REASON"},
                "cli.py": {"current_validator"},
            },
        )

    def test_sample_manifest_skips_the_records_without_opening_them(self):
        # 样例清单这一步不是阶段，但它扫的是整棵运行目录：`run` 汇总时算 `tree_sha256`，再与仓内样例比对。
        # 复核指出：改这一处之前，它先把每个文件（连同环境记录）读出来求摘要，然后才把那几条丢掉；
        # 记录是符号链接或读不了时，样例比对直接抛错。现在排除的路径在求摘要之前就跳过。
        committed = read_json(sample.SAMPLE_EXPECTED / "tree_manifest.json")
        env = envrecord.ENVIRONMENT_DIR
        run = self.tmp / "run"
        with _spy_on_reads() as read_paths:
            rc, summary = self._cli("run", "--out-dir", run)
        self.assertEqual((rc, summary["ok"], summary["matches_committed_sample"]), (0, True, True))
        self.assertEqual((summary["tree_sha256"], summary["file_count"]), (committed["tree_sha256"], committed["file_count"]))
        self.assertEqual(sorted(_environment_records(run)), ["freeze", "score", "verify"])
        # 整条 `run`（三个阶段、汇总、样例比对）没有打开过 environment/ 下的任何文件来读。
        self.assertIn(os.path.abspath(run / "custodian" / "freeze_receipt.json"), read_paths)
        self.assertEqual(_under(run / env, read_paths), [])
        # 清单单独跑一次：打开来读的恰好是进摘要的那 91 个文件，没有别的。
        # （一次读取会被探针记几遍：`read_bytes` 里面调 `Path.open`，再调内建的 `open`。所以按路径去重了比。）
        with _spy_on_reads() as read_paths:
            manifest = sample.tree_manifest(run)
        self.assertEqual(manifest, committed)
        self.assertEqual(sorted(set(read_paths)), sorted(os.path.abspath(run / rel) for rel in committed["files"]))
        self.assertEqual(len(set(read_paths)), 91)
        with _spy_on_reads() as read_paths:
            self.assertEqual(sample.compare_with_expected(run), [])
        self.assertEqual(len(set(_under(run, read_paths))), 91)
        self.assertEqual(_under(run / env, read_paths), [])
        # `tree_files` 不带 `skip` 时照旧：记录也在结果里。只有清单这一处带 `skip`。
        self.assertEqual(set(tree_files(run)) - set(committed["files"]), {f"{env}/{stage}.json" for stage in ("freeze", "score", "verify")})

        held = run / "custodian" / "freeze_receipt.json"
        held_bytes = held.read_bytes()
        records = [run / rel for rel in envrecord.ENVIRONMENT_FILES]
        self.assertEqual(len(records), 4)  # 三份写出来的，加默认运行不写的 verify_custody_only.json

        def _make_writable(path: Path) -> None:
            if not path.is_symlink() and path.exists():
                try:
                    os.chmod(path, 0o700 if path.is_dir() else 0o600)
                except OSError:
                    pass

        def _rmtree_writable(target: Path) -> None:
            if not target.exists() and not target.is_symlink():
                return
            for cur_root, dirs, files in os.walk(target, followlinks=False):
                rp = Path(cur_root)
                _make_writable(rp)
                for name in files:
                    _make_writable(rp / name)
                for name in dirs:
                    _make_writable(rp / name)
            shutil.rmtree(target)

        def replace_each(make) -> None:
            for path in records:
                if path.is_symlink() or path.is_file():
                    _make_writable(path)
                    path.unlink()
                elif path.is_dir():
                    _rmtree_writable(path)
                make(path)

        def unreadable(path: Path) -> None:
            path.write_bytes(b"{}\n")
            os.chmod(path, 0)

        def directory_with_a_file(path: Path) -> None:
            path.mkdir()
            (path / "inner.json").write_bytes(b"{}\n")

        # (排除的四个路径各换成什么, 样例比对该给出的差异)。排除的是确切的路径：换成目录时，目录里的文件照样报。
        shapes = {
            "garbage_bytes": (lambda path: path.write_bytes(b"\x00\xff{ not json"), []),
            "unreadable_file": (unreadable, []),
            "hard_link_to_the_held_receipt": (lambda path: os.link(held, path), []),
            "symlink_to_the_held_receipt": (lambda path: path.symlink_to(held), []),
            "dangling_symlink": (lambda path: path.symlink_to(run / "no-such-file"), []),
            "directory_with_a_file": (directory_with_a_file, [f"unexpected: {rel}/inner.json" for rel in sorted(envrecord.ENVIRONMENT_FILES)]),
            "absent": (lambda path: None, []),
        }
        for name, (make, diffs) in shapes.items():
            with self.subTest(shape=name):
                try:
                    replace_each(make)
                except (OSError, NotImplementedError) as exc:
                    if "link" not in name:
                        raise
                    self.skipTest(f"本机不能创建符号链接或硬链接，无法构造这一种情况：{exc.__class__.__name__}")
                with _spy_on_reads() as read_paths:
                    manifest = sample.tree_manifest(run)
                    got = sample.compare_with_expected(run)
                self.assertEqual(got, diffs)
                self.assertEqual(manifest["not_in_tree_sha256"], committed["not_in_tree_sha256"])
                if not diffs:
                    self.assertEqual(manifest, committed)
                # 四个路径本身一次都没有被打开；留存回执是作为清单里的文件读的，不是顺着链接读的。
                self.assertEqual([p for p in read_paths if p in {os.path.abspath(path) for path in records}], [])
                self.assertEqual(held.read_bytes(), held_bytes)

        # 第八、九种是复核在 Python 3.9 上复现的，都是“符号链接的另一头查不了”：另一头在一个进不去的目录里，
        # 或者另一头的名字长过系统上限。3.9 的 `Path.rglob` 会顺着链接去查类型：前一种它不报错，而是把 `environment/`
        # 里排在链接后面的子目录悄悄丢掉，子目录里的文件不进清单，比对报“一致”；后一种直接抛 `OSError`。
        # 现在逐层用 `os.scandir` 列目录，不顺着链接查。子目录放三个，一个建在链接之前、两个建在之后：
        # 目录项按什么顺序列出来随文件系统而定，这样无论哪种顺序都至少有一个排在链接后面。
        locked = self.tmp / "locked"
        (locked / "inner").mkdir(parents=True)
        (locked / "inner" / "x").write_bytes(b"{}\n")
        os.chmod(locked, 0)
        self.addCleanup(os.chmod, locked, 0o700)
        planted = [run / env / name / "extra.json" for name in ("0-first", "hidden", "zz-last")]

        def plant(path: Path) -> None:
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"{}\n")

        for name, target in {"symlink_into_unsearchable_directory": locked / "inner" / "x", "symlink_with_overlong_target": "a" * 300}.items():
            with self.subTest(shape=name):
                try:
                    plant(planted[0])
                    try:
                        replace_each(lambda path: os.symlink(target, path))
                    except (OSError, NotImplementedError) as exc:
                        self.skipTest(f"本机不能创建符号链接，无法构造这一种情况：{exc.__class__.__name__}")
                    for path in planted[1:]:
                        plant(path)
                    with _spy_on_reads() as read_paths:
                        manifest = sample.tree_manifest(run)
                        got = sample.compare_with_expected(run)
                    self.assertEqual(got, [f"unexpected: {env}/{path.parent.name}/extra.json" for path in planted])
                    self.assertEqual(manifest["file_count"], 94)
                    self.assertEqual([p for p in read_paths if p in {os.path.abspath(path) for path in records}], [])
                finally:
                    for path in planted:
                        _rmtree_writable(path.parent)
                self.assertEqual((sample.tree_manifest(run), sample.compare_with_expected(run)), (committed, []))
        # 跳过的只是那四个路径。`environment` 本身被换成符号链接，和树里别的符号链接一样拒收，不顺着进去。
        _rmtree_writable(run / env)
        try:
            (run / env).symlink_to(run / "custodian", target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"本机不能创建符号链接，无法构造这一种情况：{exc.__class__.__name__}")
        self.assertEqual(self.assertCode("symlink_rejected", sample.tree_manifest, run).detail, env)
        self.assertCode("symlink_rejected", sample.compare_with_expected, run)
        # 评分和复算不走清单这一步，结论照旧（十种改法的用例里比过整份输出）。
        self.assertEqual(self._cli("verify", "--run-dir", run, "--no-write", "--expected-freeze-sha256", summary["freeze_receipt_sha256"])[0], 0)


class TestStatusReason(_Staged):
    """没有作答的行自报的原因 `status_reason`。

    PR #63 的作者对“报错行怎么写”的答复：执行失败、没有可判分的输出时，快照里写 `unmeasurable`、候选留空，
    分母不变，原来的报错原因要留着；超时仍单列为 `timeout`。快照的格式里没有放原因的位置，所以它留在本层的输出里：
    可选、有上限、只许出现在没有作答的行上；随逐题内容一起被冻结回执钉住；只进保管端报告；不影响判分、分母和计费。
    """

    REASON_TEXT = "synthetic scripted event: "

    def _row(self, doc: dict, status: str) -> dict:
        return next(it for it in doc["items"] if it["status"] == status)

    def _anon(self, run: Path, arm: str, status: str) -> str:
        return self._row(read_json(_output(run, arm)), status)["anon_id"]

    def _freeze_and_score(self, run: Path) -> dict:
        pipeline.freeze_phase(run, now=NOW, expected_release_sha256=self.published["release_sha256"])
        return pipeline.score_phase(run)

    def test_sample_arms_give_a_synthetic_reason_on_unanswered_rows_only(self):
        seen = {}
        for arm in ARMS:
            doc = read_json(sample.SAMPLE_ARM_OUTPUTS / arm / "arm_output.json")
            self.assertEqual(doc, read_json(_output(self.staged, arm)))
            for position, item in enumerate(doc["items"]):
                if item["status"] == "answered":
                    self.assertNotIn("status_reason", item)  # 作答了的行不带这个键（空答也是作答了）
                    continue
                reason = item["status_reason"]
                self.assertEqual(reason, sim_arms.synthetic_status_reason(item["status"], position))
                # 明说是合成的：脚本排好的事件，没有调用模型；只含状态和呈现位置。
                self.assertTrue(reason.startswith(self.REASON_TEXT + item["status"]), reason)
                self.assertIn("no model was called", reason)
                seen.setdefault(arm, []).append(item["status"])
        self.assertEqual(seen, {"A": ["timeout", "error"], "B": ["refused"]})  # C 组没有不作答的行：样例里有键和没键的文档都有

    def test_status_reason_is_optional_bounded_text_for_unanswered_rows(self):
        self.assertEqual((arm_io.STATUS_REASON_KEY, arm_io.STATUS_REASON_MAX_BYTES), ("status_reason", 1024))
        self.assertEqual(arm_io.OUTPUT_SCHEMA, "pm-int3/arm-output/v1")  # 加的是可选键，格式名没有变

        def answered(doc: dict) -> dict:
            return self._row(doc, "answered")

        accepted = {
            # 不带这个键的文档（加这个键之前写出的输出就是这样）照样合规。
            "key_absent_everywhere": lambda d: [it.pop("status_reason", None) for it in d["items"]],
            # 写成 null 与不写等价，哪一行都可以。
            "explicit_null_on_every_row": lambda d: [it.update(status_reason=None) for it in d["items"]],
            "exactly_at_the_limit": lambda d: self._row(d, "timeout").update(status_reason="x" * 1024),
            "non_ascii_text": lambda d: self._row(d, "error").update(status_reason="上游返回 502；重试两次后放弃"),
            "non_ascii_just_under_the_limit": lambda d: self._row(d, "error").update(status_reason="超" * 341),  # 1023 字节
        }
        for name, mutate in accepted.items():
            with self.subTest(accepted=name):
                run = self.copy("staged")
                _edit(_output(run, "A"), mutate)
                self.assertTrue(self._freeze_and_score(run)["integrity_ok"])
        rejected = {
            "a_number": ("arm_output_schema", lambda d: self._row(d, "timeout").update(status_reason=7)),
            "a_boolean": ("arm_output_schema", lambda d: self._row(d, "timeout").update(status_reason=True)),
            "a_list": ("arm_output_schema", lambda d: self._row(d, "timeout").update(status_reason=["x"])),
            "an_object": ("arm_output_schema", lambda d: self._row(d, "timeout").update(status_reason={"code": "x"})),
            # 没有原因就不写这个键；空串、空白串不算原因。
            "an_empty_string": ("arm_output_schema", lambda d: self._row(d, "timeout").update(status_reason="")),
            "a_blank_string": ("arm_output_schema", lambda d: self._row(d, "error").update(status_reason=" \n\t")),
            "one_byte_over_the_limit": ("arm_output_schema", lambda d: self._row(d, "timeout").update(status_reason="x" * 1025)),
            # 上限按 UTF-8 字节算，不按字符数：342 个字符，1026 字节。
            "non_ascii_over_the_limit_in_bytes": ("arm_output_schema", lambda d: self._row(d, "error").update(status_reason="超" * 342)),
            # 作答了的行不许带原因（包括一条候选都没有的空答：它的状态也是 answered）。
            "on_an_answered_row": ("status_reason_inconsistent", lambda d: answered(d).update(status_reason="x")),
            # 别的键照旧不许多。
            "another_unknown_key": ("arm_output_schema", lambda d: self._row(d, "timeout").update(reason="x")),
        }
        for name, (code, mutate) in rejected.items():
            with self.subTest(rejected=name):
                run = self.copy("staged")
                _edit(_output(run, "A"), mutate)
                err = self.assertCode(code, pipeline.freeze_phase, run, now=NOW)
                self.assertEqual(err.rejectable_arms, ("A",))  # 只牵涉这一组的输出
                self.assertRegex(err.detail, r"^A(/q-[0-9a-f]{20}| item)")
                self.assertFalse((run / "frozen").exists())
        # 空答行（状态是 answered、没有候选）同样不许带。
        run = self.copy("staged")
        _edit(_output(run, "C"), lambda d: next(it for it in d["items"] if it["status"] == "answered" and not it["candidates"]).update(status_reason="x"))
        self.assertCode("status_reason_inconsistent", pipeline.freeze_phase, run, now=NOW)
        # 编不成 UTF-8 的原因：与候选里的同类文本一样，以带代码的拒收结束，不是回溯。
        run = self.copy("staged")
        doc = read_json(_output(run, "A"))
        self._row(doc, "error")["status_reason"] = "broken \ud800 text"
        _write_ascii_json(_output(run, "A"), doc)
        err = self.assertCode("arm_output_not_encodable", pipeline.freeze_phase, run, now=NOW)
        self.assertIn(f"A/{self._row(doc, 'error')['anon_id']}", str(err))
        # 带 --record-arm-rejections 时，这样的输出只让这一组被拒收，代码记进回执。
        run = self.copy("staged")
        _edit(_output(run, "A"), rejected["on_an_answered_row"][1])
        result = pipeline.freeze_phase(run, now=NOW, record_arm_rejections=True)
        self.assertEqual({arm: entry["code"] for arm, entry in result["arm_rejections"].items()}, {"A": "status_reason_inconsistent"})

    def test_status_reason_is_bound_by_the_freeze_receipt_and_kept_for_the_custodian_only(self):
        run = self.scored
        held = read_json(run / "custodian" / "freeze_receipt.json")
        carried = 0
        for arm in ARMS:
            output = read_json(_output(run, arm, "frozen"))
            rows = _custodian_rows(run, arm)
            for item, frozen_item in zip(output["items"], held["arms"][arm]["items"]):
                # 冻结回执逐题钉住：没给原因的行记的是 null 的摘要，所以“后来加上一条”也对不上。
                self.assertEqual(frozen_item["status_reason_sha256"], digest_obj(item.get("status_reason")))
                # 保管端报告的逐题行原样带着它；没给就是 null。
                self.assertEqual(rows[item["anon_id"]]["status_reason"], item.get("status_reason"))
                self.assertEqual(rows[item["anon_id"]]["status"], item["status"])
                carried += item.get("status_reason") is not None
            self.assertEqual(held["arms"][arm]["arm_output_sha256"], digest_obj(output))
        self.assertEqual(carried, 3)
        # 报错行：快照里是 unmeasurable、候选为空（INT-2 的词表里没有 error）；超时仍是 timeout。原状态和原因在本层。
        anon_error, anon_timeout = self._anon(run, "A", "error"), self._anon(run, "A", "timeout")
        snapshot_rows = {row["item_id"]: row for row in read_json(run / "frozen" / "int2" / "A.json")["rows"]}
        self.assertEqual((snapshot_rows[anon_error]["status"], snapshot_rows[anon_error]["candidates"]), ("unmeasurable", []))
        self.assertEqual((snapshot_rows[anon_timeout]["status"], snapshot_rows[anon_timeout]["candidates"]), ("timeout", []))
        rows = _custodian_rows(run, "A")
        self.assertEqual((rows[anon_error]["status"], rows[anon_error]["top1"]), ("error", "error"))
        self.assertEqual(rows[anon_error]["status_reason"], sim_arms.synthetic_status_reason("error", 9))
        self.assertEqual((rows[anon_timeout]["status"], rows[anon_timeout]["top1"]), ("timeout", "timeout"))
        top1 = _report(run)["arms"]["A"]["top1"]
        self.assertEqual((top1["denominator_fixed"], top1["outcomes"]["error"], top1["outcomes"]["timeout"]), (10, 1, 1))  # 分母还在
        # 它只在三处：该组自己的输出（工作副本和冻结副本）、保管端报告。INT-2 快照里没有它的位置；
        # 公开侧（public/、三组输入、脱敏报告、复算摘要）也没有：公开侧不回显由三组控制的文本。
        holders = set()
        for rel in tree_files(run):
            text = (run / rel).read_text(encoding="utf-8")
            if "status_reason" in text or self.REASON_TEXT in text:
                holders.add(rel)
        receipts = {"custodian/freeze_receipt.json", "frozen/freeze_receipt.json"}  # 只有摘要 status_reason_sha256，没有原文
        self.assertEqual(
            holders,
            {"arms/A/output/arm_output.json", "arms/B/output/arm_output.json", "frozen/arms/A/arm_output.json", "frozen/arms/B/arm_output.json",
             "custodian/custodian_report.json"} | receipts,
        )
        for rel in receipts:
            self.assertNotIn(self.REASON_TEXT, (run / rel).read_text(encoding="utf-8"), rel)
        self.assertNotIn("status_reason", scoring.PUBLIC_ITEM_KEYS)
        self.assertEqual(_report(run)["per_item_scope"]["public_fields"], "arm_reported_status_and_usage_only")
        for item in _report(run)["items"]:
            for arm in ARMS:
                self.assertEqual(sorted(item["arms"][arm]), sorted(scoring.PUBLIC_ITEM_KEYS))

    def test_status_reason_changes_no_score_denominator_or_billing(self):
        def strip(doc: dict) -> None:
            for item in doc["items"]:
                item.pop("status_reason", None)

        def reword(doc: dict) -> None:
            for n, item in enumerate(doc["items"]):
                if item["status"] != "answered":
                    item["status_reason"] = f"ZQ-DISTINCT-REASON {doc['arm']}-{n}: upstream said no"

        base_report, base_held = _report(self.scored), read_json(self.scored / "custodian" / "freeze_receipt.json")
        for name, mutate in (("stripped", strip), ("reworded", reword)):
            with self.subTest(variant=name):
                run = self.copy("staged")
                for arm in ARMS:
                    _edit(_output(run, arm), mutate)
                self.assertTrue(self._freeze_and_score(run)["integrity_ok"])
                report, held = _report(run), read_json(run / "custodian" / "freeze_receipt.json")
                # 判分、分母、计费、逐题的公开行：全都不变。
                self.assertEqual(report["items"], base_report["items"])
                self.assertEqual(report["three_arm_paired_top1"], base_report["three_arm_paired_top1"])
                self.assertEqual(report["cross_arm_overlap"], base_report["cross_arm_overlap"])
                for arm in ARMS:
                    for key in ("top1", "topk", "answer_selected_diagnostic", "billing", "rank1_blind_verdict_counts",
                                "content_correct_at_rank1_but_unmeasured", "three_arm_summary", "output_leak", "tamper_code"):
                        self.assertEqual(report["arms"][arm][key], base_report["arms"][arm][key], (arm, key))
                    # INT-2 快照也不变（它没有放原因的位置），所以元组的第一项不变。
                    self.assertEqual(held["arms"][arm]["int2_binding"], base_held["arms"][arm]["int2_binding"])
                    # 保管端的逐题行：除了原因这一项，其余逐字相同。
                    drop = lambda rows: {anon: {k: v for k, v in row.items() if k != "status_reason"} for anon, row in rows.items()}  # noqa: E731
                    self.assertEqual(drop(_custodian_rows(run, arm)), drop(_custodian_rows(self.scored, arm)))
                    self.assertEqual(
                        {anon: row["status_reason"] for anon, row in _custodian_rows(run, arm).items()},
                        {it["anon_id"]: it.get("status_reason") for it in read_json(_output(run, arm, "frozen"))["items"]},
                    )
                # 变了的只有钉住输出字节的那几项：有不作答行的 A、B 两组的冻结记录，进而是回执摘要。
                changed = {arm for arm in ARMS if held["arms"][arm]["arm_freeze_sha256"] != base_held["arms"][arm]["arm_freeze_sha256"]}
                self.assertEqual(changed, {"A", "B"})
                self.assertNotEqual(held["freeze_receipt_sha256"], base_held["freeze_receipt_sha256"])
                if name == "reworded":
                    # 一组自己写的这段文字只出现在它自己的输出和保管端报告里；公开侧一个字都没有。
                    holders = {rel for rel in tree_files(run) if "ZQ-DISTINCT-REASON" in (run / rel).read_text(encoding="utf-8")}
                    self.assertEqual(
                        holders,
                        {"arms/A/output/arm_output.json", "arms/B/output/arm_output.json", "frozen/arms/A/arm_output.json",
                         "frozen/arms/B/arm_output.json", "custodian/custodian_report.json"},
                    )
                    verified = pipeline.verify_phase(run, expected_freeze_sha256=held["freeze_receipt_sha256"],
                                                     expected_release_sha256=self.published["release_sha256"])
                    self.assertEqual((verified["ok"], verified["anchored"]), (True, True))
                    self.assertFalse(any("ZQ-DISTINCT-REASON" in (run / "report" / n).read_text(encoding="utf-8") for n in ("deidentified_report.json", "verify_summary.json")))

    def test_status_reason_changed_after_freeze_marks_that_item_tampered(self):
        anon = self._anon(self.frozen, "A", "timeout")
        digests = {"expected_freeze_sha256": self.freeze_result["freeze_receipt_sha256"], "expected_release_sha256": self.published["release_sha256"]}

        def row(doc: dict) -> dict:
            return next(it for it in doc["items"] if it["anon_id"] == anon)

        cases = {
            "reworded": lambda d: row(d).update(status_reason="rewritten after the freeze"),
            "one_character_changed": lambda d: row(d).update(status_reason=row(d)["status_reason"] + "."),
            "removed": lambda d: row(d).pop("status_reason"),
            "set_to_null": lambda d: row(d).update(status_reason=None),
        }
        for name, mutate in cases.items():
            with self.subTest(case=name):
                run = self.copy("frozen")
                _edit(_output(run, "A", "frozen"), mutate)
                result = pipeline.score_phase(run)
                self.assertFalse(result["integrity_ok"])
                self.assertEqual(result["integrity_issues"], [f"status_reason_changed_after_freeze: A/{anon}"])
                rows = _custodian_rows(run, "A")
                self.assertEqual((rows[anon]["top1"], rows[anon]["topk"]), ("tampered", "tampered"))
                # 只有这一题：A 组别的题、另两组都与没动过时相同；固定分母不变。
                untouched = _custodian_rows(self.scored, "A")
                self.assertEqual({a: r for a, r in rows.items() if a != anon}, {a: r for a, r in untouched.items() if a != anon})
                report, base = _report(run), _report(self.scored)
                top1 = report["arms"]["A"]["top1"]
                self.assertEqual((top1["denominator_fixed"], top1["outcomes"]["tampered"], top1["outcomes"]["timeout"]), (10, 1, 0))
                self.assertEqual(top1["hits"], base["arms"]["A"]["top1"]["hits"])
                for arm in "BC":
                    self.assertEqual(report["arms"][arm]["top1"], base["arms"][arm]["top1"])
                self.assertEqual(report["integrity_issues"], [f"status_reason_changed_after_freeze: A/{anon}"])  # 公开侧只有代码和位置，没有原因的文字
                # 这一题的逐名次判定不挂留存的元组（与换序、改用量同一条规矩）。
                item_id = next(p["item_id"] for p in read_json(run / "custodian" / "anon_map.json")["pairs"] if p["anon_id"] == anon)
                ranks = read_json(run / "custodian" / "custodian_report.json")["arms"]["A"]["ranks"]
                self.assertEqual({entry["verdicts"][item_id]["int2_candidate_state"] for entry in ranks.values()}, {int2_binding.CANDIDATE_ITEM_TAMPERED})
                # 带齐摘要的复算同样不过；把评测方那份回执整份重算也没用，保管端留存的那份对不上。
                verified = pipeline.verify_phase(run, write=False, **digests)
                self.assertEqual((verified["ok"], verified["anchored"]), (False, True))
                self.assertFalse(verified["checks"]["frozen_outputs_untampered_ok"])
                relocked = self.copy("frozen")
                _edit(_output(relocked, "A", "frozen"), mutate)
                forged = _relock_frozen_receipt(relocked)
                self.assertEqual(freeze_mod.receipt_self_issues(forged), [])  # 攻击者的回执自洽
                self.assertEqual(pipeline.score_phase(relocked)["integrity_issues"], [f"status_reason_changed_after_freeze: A/{anon}"])
                reverified = pipeline.verify_phase(relocked, write=False, **digests)
                self.assertFalse(reverified["ok"])
                self.assertLessEqual({"status_reason_changed_after_freeze", "freeze_receipt_copy_mismatch"}, _codes(reverified["issues"]))
        # 反过来：冻结时没有原因，冻结后加上一条。
        run = self.copy("staged")
        _edit(_output(run, "A"), lambda d: [it.pop("status_reason", None) for it in d["items"]])
        pipeline.freeze_phase(run, now=NOW, expected_release_sha256=self.published["release_sha256"])
        _edit(_output(run, "A", "frozen"), lambda d: row(d).update(status_reason="added after the freeze"))
        self.assertEqual(pipeline.score_phase(run)["integrity_issues"], [f"status_reason_changed_after_freeze: A/{anon}"])
        # 冻结之后给一条作答了的行加上原因：这已经不是合规的输出，按格式检查整组记 tampered（与别的格式问题同一条路）。
        run = self.copy("frozen")
        _edit(_output(run, "A", "frozen"), lambda d: self._row(d, "answered").update(status_reason="added after the freeze"))
        result = pipeline.score_phase(run)
        self.assertEqual(_codes(result["integrity_issues"]), {"status_reason_inconsistent"})
        entry = _report(run)["arms"]["A"]
        self.assertEqual((entry["tamper_code"], entry["top1"]["outcomes"]["tampered"], entry["top1"]["denominator_fixed"]), ("status_reason_inconsistent", 10, 10))
        # 工作副本（arms/）里改，不改冻结副本：分数不变，照旧只报工作副本变了。
        run = self.copy("frozen")
        _edit(_output(run, "A"), cases["reworded"])
        self.assertTrue(pipeline.score_phase(run)["integrity_ok"])
        verified = pipeline.verify_phase(run, write=False, **digests)
        self.assertEqual(_codes(verified["issues"]), {"arm_output_changed_after_freeze"})
        # 比对函数本身：留存条目里没有这一项摘要的（加这个字段之前的版本做的回执），按“冻结时没有原因”比。
        # 现在的输出在这一行带着原因，所以对不上；不会因为回执里缺这一项就当成没变。
        held = read_json(self.frozen / "custodian" / "freeze_receipt.json")
        recomputed = copy.deepcopy(held["arms"]["A"])
        older = copy.deepcopy(held)
        entry = older["arms"]["A"]
        next(it for it in entry["items"] if it["anon_id"] == anon).pop("status_reason_sha256")
        older["arms"]["A"] = with_digest(entry, "arm_freeze_sha256")
        self.assertEqual(freeze_mod.compare_with_held("A", recomputed, older), (None, {anon: "status_reason_changed_after_freeze"}))
        self.assertEqual(freeze_mod.compare_with_held("A", recomputed, held), (None, {}))

    def test_a_run_frozen_before_status_reason_existed_is_refused_as_a_binding_mismatch(self):
        # 上一版（#63 合入之前）冻结的运行目录：输出里没有原因，留存回执的逐题条目没有 status_reason_sha256，
        # 回执里钉的接口提交是 PR 头 353b662。现在的代码不把它当成通过，也不把它说成“原因在冻结后被改”：
        # 逐题内容对得上，对不上的是回执里的 INT-2 绑定（接口提交不同），三组各报 int2_binding_mismatch，整组 tampered。
        run = self.copy("staged")
        for arm in ARMS:
            _edit(_output(run, arm), lambda d: [it.pop("status_reason", None) for it in d["items"]])
        pipeline.freeze_phase(run, now=NOW, expected_release_sha256=self.published["release_sha256"])
        old_pin = {"issue": 60, "pull_request": 63, "commit": "353b662f27813138d7ca23ffbe23e670967dfe74", "state_when_pinned": "open_unreviewed_unmerged"}

        def as_the_previous_version_wrote_it(receipt: dict) -> None:
            for arm in ARMS:
                entry = receipt["arms"][arm]
                for item in entry["items"]:
                    del item["status_reason_sha256"]
                entry["items_sha256"] = digest_obj(entry["items"])
                entry["int2_binding"]["interface_pin"] = dict(old_pin)
                receipt["arms"][arm] = with_digest(entry, "arm_freeze_sha256")
                receipt["arm_freeze_sha256"][arm] = receipt["arms"][arm]["arm_freeze_sha256"]
            receipt.update(with_digest(receipt, "freeze_receipt_sha256"))

        for rel in ("custodian/freeze_receipt.json", "frozen/freeze_receipt.json"):
            _edit(run / rel, as_the_previous_version_wrote_it)
        held = read_json(run / "custodian" / "freeze_receipt.json")
        self.assertEqual(freeze_mod.receipt_self_issues(held), [])  # 这份回执自洽，只是不是这一版做的
        result = pipeline.score_phase(run)
        self.assertFalse(result["integrity_ok"])
        self.assertEqual(result["integrity_issues"], [f"int2_binding_mismatch: {arm}" for arm in ARMS])
        report = _report(run)
        for arm in ARMS:
            self.assertEqual(report["arms"][arm]["tamper_code"], "int2_binding_mismatch")
            self.assertEqual((report["arms"][arm]["top1"]["outcomes"]["tampered"], report["arms"][arm]["top1"]["denominator_fixed"]), (10, 10))
        verified = pipeline.verify_phase(run, write=False, expected_freeze_sha256=held["freeze_receipt_sha256"])
        self.assertEqual((verified["ok"], verified["anchored"]), (False, True))
        self.assertFalse(verified["checks"]["int2_binding_ok"])
        # 那样的回执配上一份现在才加了原因的输出：加了原因的那一题记在题上，不被组级的结论盖掉。
        anon = self._anon(run, "A", "timeout")
        _edit(_output(run, "A", "frozen"), lambda d: next(it for it in d["items"] if it["anon_id"] == anon).update(status_reason="added later"))
        self.assertIn(f"status_reason_changed_after_freeze: A/{anon}", pipeline.score_phase(run)["integrity_issues"])

    def test_a_leak_written_into_status_reason_is_found_by_the_output_scan(self):
        # 原因是一组自己写的自由文本，和候选的说明、缓存文件一样过输出侧的泄漏扫描（隐藏声明名、原题号等）。
        bundle = read_json(self.staged / "custodian" / "sealed_bundle.json")
        decl = bundle["items"][0]["item"]["source"]["decl"]
        original_id = read_json(self.staged / "custodian" / "anon_map.json")["pairs"][0]["item_id"]
        for name, text, category in (
            ("hidden_declaration_name", f"lookup failed near {decl}", None),
            ("original_item_id", f"gave up on {original_id}", "original_item_id"),
        ):
            with self.subTest(case=name):
                run = self.copy("staged")
                _edit(_output(run, "A"), lambda d: self._row(d, "error").update(status_reason=text))
                result = self._freeze_and_score(run)
                self.assertFalse(result["integrity_ok"])
                self.assertEqual(_codes(result["integrity_issues"]), {"leak_in_arm_output"})
                report = _report(run)
                self.assertEqual([report["arms"][arm]["output_leak"]["flagged"] for arm in ARMS], [True, False, False])
                if category:
                    self.assertIn(category, report["arms"]["A"]["output_leak"]["counts_by_category"])
                findings = read_json(run / "custodian" / "custodian_report.json")["output_leak_findings"]["A"]
                self.assertEqual({f["file"] for f in findings}, {"arm_output.json"})
                # 脱敏报告只给类别计数，不回显这段文字。
                self.assertNotIn(text, (run / "report" / "deidentified_report.json").read_text(encoding="utf-8"))
        # 隐藏证明里的一行非 ASCII 文本，写成 \uXXXX 转义放进原因里：字节层面看不到，解码后再扫的那一遍查得到。
        master = copy.deepcopy(_master())
        secret_line = "intro h₁ h₂; exact ⟨h₁, h₂⟩ -- 隐藏证明行"
        master["items"][0]["answer"]["proof_body"] += "\n  " + secret_line
        run = self.tmp / "escaped"
        _publish(run, master=master)
        _simulate(run)
        doc = read_json(_output(run, "A"))
        self._row(doc, "timeout")["status_reason"] = f"last tool output before the timeout: {secret_line}"
        _write_ascii_json(_output(run, "A"), doc)
        self.assertNotIn("隐藏证明行", _output(run, "A").read_text(encoding="utf-8"))
        pipeline.freeze_phase(run, now=NOW)  # 评测方没有答案，冻结照常
        result = pipeline.score_phase(run)
        self.assertEqual(result["integrity_issues"], ["leak_in_arm_output: A: proof_body x1"])
        self.assertEqual(_report(run)["arms"]["A"]["output_leak"], {"flagged": True, "counts_by_category": {"proof_body": 1}})
        self.assertNotIn("隐藏证明行", (run / "report" / "deidentified_report.json").read_text(encoding="utf-8"))


class TestDetectionCodes(_Staged):
    """检测代码：文档列全，以及此前没有用例碰到的那些代码各自怎么触发。"""

    # 包里靠拼接得到、静态扫描看不到的代码。
    COMPOSED = (
        [f"{prefix}_{suffix}" for prefix in ("public_release", "arm_input") for suffix in ("unexpected_file", "missing_file", "mismatch")]
        + [f"{field}_changed_after_freeze" for field in freeze_mod.ARM_LEVEL_FIELDS]
        + ["candidate_order_changed", "candidates_changed_after_freeze", "status_changed_after_freeze", "usage_changed_after_freeze"]
        + ["status_reason_changed_after_freeze"]
        # 作为参数或默认值传入的代码
        + ["frozen_unexpected_file", "int2_unexpected_file", "file_unreadable"]
        # 写成常量的代码
        + [freeze_mod.REJECTION_ISSUE]
    )

    def _static_codes(self) -> set:
        import re

        patterns = (
            re.compile(r'Int3Error\(\s*"([a-z0-9_]+)"'),
            re.compile(r'UsageError\(\s*"([a-z0-9_]+)"'),
            re.compile(r'"([a-z][a-z0-9_]{3,}): '),  # 写成 "代码: 细节" 的完整性问题
            re.compile(r'read_json\([^()]*(?:\([^()]*\)[^()]*)*,\s*"([a-z0-9_]+)"\)'),  # 读不了文件时用的代码
        )
        found = set()
        for path in sorted((REPO_ROOT / "research" / "blind_three_arm").glob("*.py")):
            text = path.read_text(encoding="utf-8")
            for pattern in patterns:
                found.update(pattern.findall(text))
        return found - {"missing", "unexpected", "changed"}  # sample.compare_with_expected 的差异标签，不是检测代码

    def test_the_doc_and_readme_quote_the_digests_of_the_committed_sample(self):
        # 文档第 1 节那张表是仓内样例“另行留存的摘要”；重新生成样例之后忘了改表，这里先红。
        expected = sample.SAMPLE_EXPECTED
        manifest = read_json(expected / "tree_manifest.json")
        receipt = read_json(expected / "frozen" / "freeze_receipt.json")
        report = read_json(expected / "report" / "deidentified_report.json")
        release = read_json(expected / "public" / "release.json")
        quoted = {
            "tree_sha256": manifest["tree_sha256"],
            "release_sha256": release["release_sha256"],
            "freeze_receipt_sha256": receipt["freeze_receipt_sha256"],
            "report_sha256": report["report_sha256"],
            "int2_pack_sha256": digest_obj(read_json(expected / "frozen" / "int2" / pipeline.INT2_PACK_FILE)),
            **{f"int2_frozen_sha256.{arm}": digest_obj(read_json(expected / "frozen" / "int2" / f"{arm}.json")) for arm in ARMS},
        }
        self.assertEqual(quoted["freeze_receipt_sha256"], self.freeze_result["freeze_receipt_sha256"])
        self.assertEqual(quoted["release_sha256"], self.published["release_sha256"])
        self.assertEqual(manifest["file_count"], 91)
        doc = (REPO_ROOT / "docs" / "INT3_BLIND_THREE_ARM.md").read_text(encoding="utf-8")
        for name, value in quoted.items():
            self.assertIn(f"`{value}`", doc, name)
        # 两处写着复算命令的地方，给的就是这两个摘要。
        readme = (REPO_ROOT / "research" / "blind_three_arm" / "README.md").read_text(encoding="utf-8")
        for text in (doc, readme):
            self.assertIn(f"--expected-freeze-sha256 {quoted['freeze_receipt_sha256']}", text)
            self.assertIn(f"--expected-release-sha256 {quoted['release_sha256']}", text)
        # 文档里钉住的接口提交和标签，就是代码里的。
        self.assertIn(f"`{int2_binding.INTERFACE_PIN['commit']}`", doc)
        self.assertIn(f"`{int2_binding.VALIDATOR_LABEL}`", doc)

    def test_every_detection_code_is_listed_in_the_doc(self):
        doc = (REPO_ROOT / "docs" / "INT3_BLIND_THREE_ARM.md").read_text(encoding="utf-8")
        codes = self._static_codes() | set(self.COMPOSED) | {"blind_error"}
        self.assertGreater(len(codes), 110)
        for code in ("int2_unexpected_file", "frozen_unexpected_file", "arm_output_not_encodable", "arm_output_unreadable", "held_freeze_receipt_missing"):
            self.assertIn(code, codes)  # 扫描确实看得到这几种写法
        missing = sorted(code for code in codes if f"`{code}`" not in doc)
        self.assertEqual(missing, [], "docs/INT3_BLIND_THREE_ARM.md 第 10.1 节缺这些检测代码")

    def test_custodian_side_document_errors(self):
        # anon_key_invalid：密钥文档缺键；key_kind 写的是演示密钥但密钥不是；密钥不是 64 位十六进制。
        run = self.copy("frozen")
        dump_json(run / "custodian" / "anon_key.json", {"schema": "pm-int3/anon-key/v1"})
        self.assertCode("anon_key_invalid", pipeline.score_phase, run)
        run = self.copy("frozen")
        _edit(run / "custodian" / "anon_key.json", lambda d: d.update(anon_key="0" * 64))
        self.assertCode("anon_key_invalid", pipeline.score_phase, run)
        self.assertCode("anon_key_invalid", custody.anon_id, "not-hex", "0" * 64, "syn-001")
        # release_policy_schema：保管端的发布策略不是本层产出的那种。
        run = self.copy("frozen")
        _edit(run / "custodian" / "release_policy.json", lambda d: d.update(extra=True))
        self.assertCode("release_policy_schema", pipeline.score_phase, run)
        self.assertCode("release_policy_schema", custody.release_policy, "yes")
        # anon_map_mismatch：保管端存的映射不是密钥和封存包给出的那一份。
        run = self.copy("scored")
        _edit(run / "custodian" / "anon_map.json", lambda d: d["pairs"][0].update(anon_id="q-" + "0" * 20))
        verified = pipeline.verify_phase(run, write=False)
        self.assertEqual(_codes(verified["issues"]), {"anon_map_mismatch"})
        self.assertEqual({k for k, v in verified["checks"].items() if not v}, {"publication_recompute_ok"})
        # 留存回执：形状不对、自摘要对不上，都以 held_freeze_receipt_invalid 结束，细节里是具体原因。
        run = self.copy("frozen")
        dump_json(run / "custodian" / "freeze_receipt.json", {"schema": "pm-int3/freeze-receipt/v1"})
        self.assertIn("freeze_receipt_schema", str(self.assertCode("held_freeze_receipt_invalid", pipeline.score_phase, run)))
        run = self.copy("frozen")
        _edit(run / "custodian" / "freeze_receipt.json", lambda d: d.update(frozen_at="2000-01-01T00:00:00Z"))
        self.assertIn("freeze_receipt_digest_mismatch", str(self.assertCode("held_freeze_receipt_invalid", pipeline.score_phase, run)))
        self.assertEqual(freeze_mod.receipt_self_issues([]), ["freeze_receipt_schema: not a pm-int3 freeze receipt"])
        # report_freeze_binding_mismatch：报告里写的冻结摘要不是保管端留存的那一份。
        run = self.copy("scored")
        _edit(run / "report" / "deidentified_report.json", lambda d: d["bindings"].update(freeze_receipt_sha256="0" * 64))
        verified = pipeline.verify_phase(run, write=False)
        self.assertEqual(_codes(verified["issues"]), {"recompute_mismatch", "report_freeze_binding_mismatch"})
        self.assertFalse(verified["checks"]["stored_blind_documents_ok"])
        # recompute_unexpected_file：custodian/blind/ 下多出重算结果里没有的文件。
        run = self.copy("scored")
        dump_json(run / "custodian" / "blind" / "A" / "rank1" / "extra.json", {})
        verified = pipeline.verify_phase(run, write=False)
        self.assertEqual(verified["issues"], ["recompute_unexpected_file: custodian/blind/A/rank1/extra.json"])
        # not_serializable：要逐字节比对的文档里有 NaN。
        from research.blind_three_arm.common import json_bytes

        self.assertCode("not_serializable", json_bytes, {"x": float("nan")})
        # anon_id_collision：两道题得到同一个匿名题号（真密钥下碰不到，这里把派生函数换成常数来走到这条分支）。
        from unittest import mock

        bundle, commitment = (read_json(self.scored / "custodian" / n) for n in ("sealed_bundle.json", "commitment.json"))
        pack = blind_publish.build_public_pack(bundle, commitment, include_unqualified=True)
        with mock.patch.object(custody, "anon_id", return_value="q-" + "0" * 20):
            self.assertCode("anon_id_collision", custody.build_anon_map, "0" * 64, pack, commitment, "random")
        # blind_tool_rejected：pm-blind 的工具拒收了投影出的文档（这里是留存回执里的时间标签格式不对，回执本身自洽）。
        run = self.copy("frozen")

        def bad_label(receipt):
            receipt["frozen_at"] = "yesterday"
            receipt.pop("freeze_receipt_sha256")
            receipt["freeze_receipt_sha256"] = digest_obj(receipt)

        _edit(run / "custodian" / "freeze_receipt.json", bad_label)
        result = pipeline.score_phase(run)
        self.assertEqual(_codes(result["integrity_issues"]), {"blind_tool_rejected"})
        for arm in ARMS:
            self.assertEqual(_report(run)["arms"][arm]["tamper_code"], "blind_tool_rejected")
            self.assertEqual(_report(run)["arms"][arm]["top1"]["hits"], 0)

    def test_public_directory_and_frozen_output_errors(self):
        # public_missing_file / public_unexpected_file / arm_pack_digest_mismatch：评测方冻结时读 public/。
        run = self.copy("staged")
        (run / "public" / "run_config.json").unlink()
        self.assertCode("public_missing_file", pipeline.freeze_phase, run, now=NOW)
        run = self.copy("staged")
        dump_json(run / "public" / "notes.json", {})
        self.assertCode("public_unexpected_file", pipeline.freeze_phase, run, now=NOW)
        run = self.copy("staged")
        _edit(run / "public" / "arm_pack.json", lambda d: d["items"].pop())
        self.assertCode("arm_pack_digest_mismatch", pipeline.freeze_phase, run, now=NOW)
        # public_release_missing_file / public_release_unexpected_file：全范围复算时 public/ 少了或多了文件。
        run = self.copy("scored")
        (run / "public" / "run_config.json").unlink()
        dump_json(run / "public" / "notes.json", {})
        verified = pipeline.verify_phase(run, write=False)
        self.assertEqual(
            verified["issues"],
            ["public_release_missing_file: public/run_config.json", "public_release_unexpected_file: public/notes.json"],
        )
        self.assertEqual({k for k, v in verified["checks"].items() if not v}, {"public_release_ok"})
        # frozen_output_unreadable：冻结目录里一组的输出不是合法 JSON，该组整组 tampered，另两组照常。
        run = self.copy("frozen")
        _output(run, "A", "frozen").write_text("{not json", encoding="utf-8")
        result = pipeline.score_phase(run)
        self.assertIn("frozen_output_unreadable", _codes(result["integrity_issues"]))
        report = _report(run)
        self.assertEqual(report["arms"]["A"]["tamper_code"], "frozen_output_unreadable")
        self.assertEqual(report["arms"]["A"]["top1"]["outcomes"]["tampered"], 10)
        self.assertIsNone(report["arms"]["B"]["tamper_code"])
        # output_files_changed_after_freeze：冻结后往一组的缓存目录里加了本组命名空间下的文件。
        run = self.copy("frozen")
        cache = read_json(run / "frozen" / "arms" / "C" / "cache" / "parsed_goals.json")
        dump_json(run / "frozen" / "arms" / "C" / "cache" / "later.json", {**cache, "added": True})
        pipeline.score_phase(run)
        self.assertEqual(_report(run)["arms"]["C"]["tamper_code"], "output_files_changed_after_freeze")
        # item_set_changed_after_freeze / item_order_changed：回执比对函数本身（管线里前面的格式检查会先拦下）。
        held = read_json(self.frozen / "custodian" / "freeze_receipt.json")
        recomputed = copy.deepcopy(held["arms"]["A"])
        recomputed["anon_ids"] = recomputed["anon_ids"][:-1] + ["q-" + "f" * 20]
        recomputed["arm_freeze_sha256"] = "0" * 64
        self.assertEqual(freeze_mod.compare_with_held("A", recomputed, held), ("item_set_changed_after_freeze: A", {}))
        recomputed["anon_ids"] = list(reversed(held["arms"]["A"]["anon_ids"]))
        self.assertEqual(freeze_mod.compare_with_held("A", recomputed, held), ("item_order_changed: A", {}))
        # 组级字段逐个：任何一项与留存回执不同，整组记 `<字段>_changed_after_freeze`。
        self.assertEqual(len(freeze_mod.ARM_LEVEL_FIELDS), 12)
        for field in freeze_mod.ARM_LEVEL_FIELDS:
            recomputed = copy.deepcopy(held["arms"]["A"])
            recomputed[field] = "changed" if isinstance(recomputed[field], str) else recomputed[field] + 1
            recomputed["arm_freeze_sha256"] = "0" * 64
            self.assertEqual(freeze_mod.compare_with_held("A", recomputed, held), (f"{field}_changed_after_freeze: A", {}), field)
        # arm_input_unscannable：全范围复算时一组的输入目录不在了，泄漏扫描做不了，如实记为扫不了而不是“没有泄漏”。
        run = self.copy("scored")
        shutil.rmtree(run / "arms" / "A" / "input")
        verified = pipeline.verify_phase(run, write=False)
        self.assertEqual(_codes(verified["issues"]), {"arm_input_unscannable", "arm_inputs_differ", "directory_missing"})
        self.assertFalse(verified["checks"]["arm_input_leak_ok"])
        # report_unreadable：比对对象不在。
        run = self.copy("scored")
        (run / "report" / "deidentified_report.json").unlink()
        self.assertIn("report_unreadable", _codes(pipeline.verify_phase(run, write=False)["issues"]))
        # 状态在冻结后被改（候选没动）：逐题 status_changed_after_freeze。
        run = self.copy("frozen")
        target = {}

        def refuse(doc):
            item = next(it for it in doc["items"] if it["status"] == "timeout")
            item["status"] = "refused"
            target["anon"] = item["anon_id"]

        _edit(_output(run, "A", "frozen"), refuse)
        self.assertEqual(pipeline.score_phase(run)["integrity_issues"], [f"status_changed_after_freeze: A/{target['anon']}"])

    def _unlistable(self, directory: Path) -> None:
        """在 `directory` 处建一个列不出来的目录（权限位全清），里面放一个文件；权限位挡不住时跳过。"""
        directory.mkdir()
        (directory / "extra.json").write_bytes(b"{}\n")
        os.chmod(directory, 0)
        self.addCleanup(os.chmod, directory, 0o700)
        try:
            os.listdir(directory)
        except OSError:
            return
        self.skipTest("本机的目录权限位挡不住列目录（管理员账户或 Windows），无法构造“列不出来的目录”")

    def test_a_directory_that_cannot_be_listed_is_rejected_not_treated_as_empty(self):
        # 复核查样例清单时带出来的同一个根源：`Path.rglob` 碰到列不出来的目录不报错，当它是空的。
        # 改用 `os.scandir` 之前，下面每一处藏一个文件，评分和复算都照样通过（3.13 和 3.9 都是）。
        digests = {"expected_freeze_sha256": self.freeze_result["freeze_receipt_sha256"], "expected_release_sha256": self.published["release_sha256"]}
        clean = pipeline.verify_phase(self.copy("scored"), write=False, **digests)
        self.assertEqual((clean["ok"], clean["issues"]), (True, []))

        def locked_copy(rel: str) -> Path:
            run = self.copy("scored")
            self._unlistable(run / rel)
            return run

        # 清单：拒收，细节写的是相对路径；根目录本身列不出来时写目录名。
        run = locked_copy("report/hidden")
        self.assertEqual(self.assertCode("directory_unreadable", sample.tree_manifest, run).detail, "report/hidden: PermissionError")
        self.assertCode("directory_unreadable", sample.compare_with_expected, run)
        self.assertEqual(self.assertCode("directory_unreadable", tree_files, run / "report" / "hidden").detail, "hidden: PermissionError")
        # 冻结：一组的输入或输出目录下有列不出来的子目录，拒收，不写冻结目录。
        for rel in ("arms/A/input/hidden", "arms/C/output/hidden"):
            run = self.copy("staged")
            self._unlistable(run / rel)
            self.assertCode("directory_unreadable", pipeline.freeze_phase, run, now=NOW)
            self.assertFalse((run / "frozen").exists())
        # 评分：冻结目录里一组的输出目录下有列不出来的子目录，该组整组 tampered。
        run = locked_copy("frozen/arms/A/hidden")
        scored = pipeline.score_phase(run, expected_freeze_sha256=digests["expected_freeze_sha256"])
        self.assertEqual((scored["integrity_ok"], scored["integrity_issues"]), (False, ["directory_unreadable: A: frozen output cannot be read"]))
        self.assertEqual(_report(run)["arms"]["A"]["tamper_code"], "directory_unreadable")
        # 全范围复算：三组的输入、输出和 `public/`，各记一条，对应的检查不通过。
        for rel, issues, failed in (
            ("arms/A/input/hidden", {"directory_unreadable: A", "arm_inputs_differ: the three arm input directories do not have the same digest"}, "arm_inputs_identical_ok"),
            ("arms/B/output/hidden", {"directory_unreadable: B"}, "arm_outputs_match_frozen_ok"),
            ("public/hidden", {"directory_unreadable: public"}, "public_release_ok"),
        ):
            with self.subTest(where=rel):
                verified = pipeline.verify_phase(locked_copy(rel), write=False, **digests)
                self.assertEqual((verified["ok"], set(verified["issues"])), (False, issues))
                self.assertIn(failed, {k for k, v in verified["checks"].items() if not v})
        # 保管端自己的目录列不出来：复算做不下去，命令行以退出码 3 结束，带同一个代码。
        run = locked_copy("custodian/blind/hidden")
        from research.blind_three_arm import cli

        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = cli.main(["verify", "--run-dir", str(run), "--no-write", "--expected-freeze-sha256", digests["expected_freeze_sha256"]])
        doc = json.loads(out.getvalue())
        self.assertEqual((rc, doc["ok"], doc["error_code"]), (3, False, "directory_unreadable"))


if __name__ == "__main__":
    unittest.main()

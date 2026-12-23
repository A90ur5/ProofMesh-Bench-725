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
from research.blind_three_arm import billing, custody, int2_standin, pipeline, runconfig, sample, scoring, sim_arms  # noqa: E402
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
    freezes = {}
    for arm in ARMS:
        root = run / "frozen" / "arms" / arm
        freezes[arm], int2_result = freeze_mod.build_arm_freeze(
            read_json(root / "arm_output.json"), run_config=config, release=release, output_files=tree_files(root)
        )
        dump_json(run / "frozen" / "int2" / f"{arm}.json", int2_result)
    receipt = freeze_mod.build_receipt(freezes, frozen_at=old["frozen_at"], release=release)
    dump_json(run / "frozen" / "freeze_receipt.json", receipt)
    return receipt


def _codes(issues: list[str]) -> set[str]:
    return {issue_code(i) for i in issues}


def _report(run: Path) -> dict:
    return read_json(run / "report" / "deidentified_report.json")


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
        done = subprocess.run([*cmd, "verify", "--run-dir", str(run), "--custody-only", "--no-write"], cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        # 改一处报告后复算必须以退出码 3 失败。
        _edit(run / "report" / "deidentified_report.json", lambda d: d["arms"]["A"]["top1"].update(hits=9))
        done = subprocess.run([*cmd, "verify", "--run-dir", str(run), "--no-write"], cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 3, done.stdout + done.stderr)
        self.assertIn("recompute_mismatch: report/deidentified_report.json", json.loads(done.stdout)["issues"])
        # 目录非空时拒绝发布，退出码 3。
        done = subprocess.run([*cmd, "run", "--out-dir", str(run)], cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 3)
        self.assertEqual(json.loads(done.stdout)["error_code"], "out_dir_not_empty")

    def test_phase_subcommands_give_the_same_tree_as_the_one_command_run(self):
        # 真实运行时三组作答夹在 publish 与 freeze 之间，所以各阶段有单独的子命令；合起来必须与 run 的产物相同。
        from research.blind_three_arm import cli

        run = self.tmp / "phases"
        steps = [
            ["publish", "--run-dir", str(run), "--master", str(sample.SAMPLE_MASTER), "--run-config", str(sample.SAMPLE_RUN_CONFIG),
             "--include-unqualified", "--demo", "--now", NOW, "--order-seed", SEED],
            ["simulate", "--run-dir", str(run)],
            ["freeze", "--run-dir", str(run), "--now", NOW, "--expected-release-sha256", self.published["release_sha256"]],
            ["score", "--run-dir", str(run)],
            ["verify", "--run-dir", str(run), "--expected-freeze-sha256", self.freeze_result["freeze_receipt_sha256"]],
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

    def test_simulated_outputs_are_labelled_and_never_called_gain(self):
        run = self.scored
        self.assertEqual(read_json(run / "public" / "release.json")["status"], SIMULATION_STATUS)
        self.assertEqual(read_json(run / "frozen" / "freeze_receipt.json")["status"], SIMULATION_STATUS)
        for arm in ARMS:
            self.assertEqual(read_json(_output(run, arm))["status"], SIMULATION_STATUS)
            self.assertEqual(read_json(run / "frozen" / "int2" / f"{arm}.json")["status"], SIMULATION_STATUS)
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
        # 保管端报告才有原题号与逐题判定。
        custodian_report = read_json(self.scored / "custodian" / "custodian_report.json")
        self.assertEqual(custodian_report["deidentified_report_sha256"], report["report_sha256"])
        self.assertIn("syn-001", custodian_report["arms"]["A"]["ranks"]["1"]["verdicts"])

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
            self.assertEqual(entry["int2_binding"]["source"], "public_synthetic_standin")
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
        leaks = read_json(run / "custodian" / "leak_report.json")
        self.assertFalse(leaks["ok"])
        for arm in ARMS:  # 每份输入目录里的 arm_pack.json 都被 pm-blind 的扫描点名
            entry = leaks["arm_inputs"][arm]
            self.assertFalse(entry["blind_leak_report_ok"])
            self.assertTrue(any(f["category"] == "proof_body" and f["file"] == "arm_pack.json" for f in entry["blind_findings"]))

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
                "sealed_bundle_ok", "publication_recompute_ok", "public_release_ok", "arm_inputs_identical_ok", "arm_input_leak_ok",
                "arm_outputs_match_frozen_ok", "freeze_receipt_ok", "frozen_outputs_untampered_ok", "score_recompute_ok",
                "int2_binding_ok", "stored_blind_documents_ok",
            ]),
        )
        summary = read_json(run / "report" / "verify_summary.json")
        self.assertEqual(summary["issue_codes"], [])
        self.assertTrue(summary["ok"])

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
        verified = pipeline.verify_phase(run, write=False)
        self.assertIn("freeze_receipt_copy_mismatch", _codes(verified["issues"]))
        # 攻击者重算过的 INT-2 结果自洽，但摘要对不上留存回执里的 int2_binding。
        self.assertIn("int2_result_mismatch: frozen/int2/B.json", verified["issues"])
        self.assertFalse(verified["checks"]["freeze_receipt_ok"])
        self.assertFalse(verified["checks"]["int2_binding_ok"])

    def test_overwriting_the_held_receipt_needs_the_out_of_band_digest_to_catch(self):
        # 局限的如实演示：连保管端留存的回执也被换掉时，目录内已无从发现，只有冻结时另行留存的摘要能发现。
        run = self.copy("frozen")
        self._swap_first_two(run, "B", "syn-007", also_working_copy=True)
        forged = _relock_frozen_receipt(run)
        dump_json(run / "custodian" / "freeze_receipt.json", forged)
        self.assertTrue(pipeline.score_phase(run)["integrity_ok"])
        self.assertTrue(pipeline.verify_phase(run, write=False)["ok"])
        verified = pipeline.verify_phase(run, write=False, expected_freeze_sha256=self.freeze_result["freeze_receipt_sha256"])
        self.assertFalse(verified["ok"])
        self.assertEqual(_codes(verified["issues"]), {"expected_freeze_digest_mismatch"})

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
        run = self.copy("staged")
        _edit(_output(run, "B"), lambda d: d["items"][0]["candidates"].extend([d["items"][0]["candidates"][0]] * 5))
        self.assertCode("too_many_candidates", pipeline.freeze_phase, run, now=NOW)

    def test_overhead_is_billed_and_aggregated(self):
        report = _report(self.scored)
        b, c = report["arms"]["B"]["billing"], report["arms"]["C"]["billing"]
        self.assertEqual(b["rule"], "pm-int3/billing/v1")
        self.assertEqual(b["overhead_measured_subtotal"]["scheduler_tokens"], 60)
        self.assertEqual(b["overhead_measured_subtotal"]["retry_tokens"], 20)
        self.assertEqual(b["retried_rows"], 1)
        self.assertEqual(b["attempts_total"], 11)
        self.assertEqual(c["overhead_measured_subtotal"]["review_tokens"], 100)
        self.assertEqual(c["overhead_measured_subtotal"]["review_ms"], 120)
        # 合计 = 模型用量 + 三类开销
        self.assertEqual(b["billed_tokens_total"], b["model_tokens_measured_subtotal"] + 60 + 20 + 0)
        self.assertEqual(b["billed_ms_total"], b["model_ms_measured_subtotal"] + sum(b["overhead_measured_subtotal"][n] for n in billing.MS_OVERHEAD))
        self.assertEqual(b["cap_check"], "within_caps")
        self.assertEqual(report["arms"]["B"]["three_arm_summary"]["cost_tokens"], b["billed_tokens_total"])
        # 逐行：pm-blind 作答里的 tokens_used 就是含开销的计费合计。
        anon = self.anon_of(self.scored, "syn-002")
        raw = next(it for it in read_json(_output(self.scored, "B", "frozen"))["items"] if it["anon_id"] == anon)["usage"]
        self.assertEqual(raw["attempts"], 2)
        billed = raw["tokens_used"] + sum(raw["overhead"][n] for n in billing.TOKEN_OVERHEAD)
        self.assertEqual(self.item_row(self.scored, "B", "syn-002")["billed_tokens"], billed)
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

    def test_single_row_mixed_in_from_another_arm(self):
        run = self.copy("staged")
        donor = read_json(_output(run, "C"))["items"][0]
        _edit(_output(run, "A"), lambda d: d["items"].__setitem__(0, donor))
        err = self.assertCode("model_id_mismatch", pipeline.freeze_phase, run, now=NOW)
        self.assertIn("A/" + donor["anon_id"], str(err))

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
        self.assertEqual(_codes(result["integrity_issues"]), {"arm_outputs_swapped"})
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
        self.assertEqual(totals["billed_tokens_measured_subtotal"], 594)
        self.assertEqual(totals["tokens_estimated_separate"], 46)
        self.assertEqual(totals["cap_check"], "not_measured")
        self.assertEqual(totals["ms_measurement_status"], "measured")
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
        self.assertEqual(totals["rows_tokens_measured"], 9)
        self.assertEqual(totals["billed_tokens_measured_subtotal"], sum(
            it["arms"]["A"]["billed_tokens"] for it in _report(run)["items"] if it["arms"]["A"]["billed_tokens"] is not None))
        self.assertGreater(totals["billed_tokens_measured_subtotal"], 0)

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

    def test_all_usage_missing_gives_not_measured_rates_not_zero(self):
        run = self.copy("staged")

        def strip(doc):
            for item in doc["items"]:
                item["usage"] = None

        _edit(_output(run, "A"), strip)
        pipeline.freeze_phase(run, now=NOW)
        self.assertTrue(pipeline.score_phase(run)["integrity_ok"])
        entry = _report(run)["arms"]["A"]
        for view in ("top1", "topk"):
            self.assertEqual(entry[view]["hits"], 0)
            self.assertEqual(entry[view]["denominator_fixed"], 10)
            self.assertEqual(entry[view]["denominator_blind_measurable"], 0)
            self.assertIsNone(entry[view]["rate_fixed"])
            self.assertIsNone(entry[view]["rate_blind_measurable"])
        totals = entry["billing"]
        for key in ("billed_tokens_total", "billed_ms_total", "billed_tokens_measured_subtotal", "known_tokens_lower_bound",
                    "model_tokens_measured_subtotal", "attempts_total", "tokens_estimated_separate"):
            self.assertIsNone(totals[key], key)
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
        self.assertEqual(row["usage_measurement_status"], "measured")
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
        self.assertEqual(entry["three_arm_summary"]["success_rate"], 0.0)
        self.assertEqual(entry["billing"]["billed_tokens_total"], 300)
        self.assertEqual(entry["billing"]["cap_check"], "within_caps")
        self.assertTrue(pipeline.verify_phase(run, write=False)["ok"])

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
        summary = int2_standin.summarize_arm([int2_standin.classify([timeout], 1, None)], 1, 1)
        self.assertIsNone(summary["top1"]["rate_fixed"])  # 没有可评题：not_measured
        self.assertEqual(summary["top1"]["denominator_fixed"], 1)


class TestFreezeBinding(_Staged):
    """冻结先于评分：评分绑定保管端留存的回执；INT-2 结果只按摘要与字段清单绑定。"""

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
            self.assertEqual(binding["source"], "public_synthetic_standin")
            self.assertEqual(binding["semantics"], "provisional_pending_issue_60")
            self.assertEqual(binding["result_sha256"], read_json(run / "frozen" / "int2" / f"{arm}.json")["result_sha256"])
            self.assertEqual(binding["bound_fields"], list(int2_standin.BOUND_FIELDS))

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

    def test_int2_standin_result_is_bound_by_digest(self):
        run = self.copy("scored")
        result = read_json(run / "frozen" / "int2" / "B.json")
        self.assertEqual(result["source"], "public_synthetic_standin")
        self.assertEqual(result["schema"], int2_standin.INTERFACE)
        self.assertEqual(set(result["items"][0]), {"anon_id", "candidates", "candidates_sha256"})
        self.assertNotIn("usage", json.dumps(result))
        _edit(run / "frozen" / "int2" / "B.json", lambda d: d["items"][0]["candidates"].reverse())
        verified = pipeline.verify_phase(run, write=False)
        self.assertEqual(verified["issues"], ["int2_result_mismatch: frozen/int2/B.json"])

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


if __name__ == "__main__":
    unittest.main()

"""INT-4（#62）总装工具的测试。

前半部分是纯 Python：用假进程代替真实命令（按命令行形状写出与真实工具同形的输出），
在没有二进制、Lean 和 INT-1/2/3 模块的 CI 上也能把全流程、对齐与判定逻辑跑一遍。
这些用例验证的是总装工具自己的行为，假进程给出的数字不代表任何真实结果。

`RealStepTests` 调用真实命令，按条件跳过，跳过原因以原因代码开头：
缺 pm-atlas（binary_missing:PM_ATLAS_BIN）、缺槽位 Lean（lean_unavailable）、
模块不在本 SHA（module_not_on_this_sha:<模块>）、research/ 有未提交改动（checkout_dirty:research）、
解释器低于 3.10（python_too_old，仅限要调用 relation_evidence 命令行的用例）。
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
from research.assembly import catalog, cli, compare, decide, report, steps, unittest_probe  # noqa: E402
from research.assembly.common import (  # noqa: E402
    FROZEN_CANDIDATES, NESTED_ENV, REDACTED, AssemblyError, Completed, digest, load_json, reason_text, scrub, write_json,
)

PKG = REPO_ROOT / "research" / "assembly"
HEAD = "a" * 40
K, F, R = "b" * 64, "c" * 64, "d" * 64
INT_TEST_MODULES = ("test_int1_multi_premise", "test_ranked_replay", "test_int3_blind_three_arm")
INT1_ROWS = {
    "hb-full": ("positive", "accepted", "e1_full_reconstruction"),
    "hb-omit-a": ("omit_premise", "rejected", "e1_partial_premise_match"),
    "hb-omit-b": ("omit_premise", "rejected", "e1_partial_premise_match"),
    "hb-cycle-goal-restated": ("cycle", "rejected", "policy_goal_restated_as_evidence"),
    "hb-no-evidence": ("evidence_gap", "unknown", "evidence_missing"),
    "hb-recheck-missing": ("recheck", "unknown", "fixed_source_recheck_missing"),
    "hb-wrong-slot": ("wrong_slot", "rejected", "policy_slot_mismatch"),
}
RECEIPTS = {"semantic_record_sha256": "1" * 64, "candidate_sha256": "2" * 64, "source_recheck_sha256": "3" * 64,
            "evidence_sha256": "4" * 64}
UNITTEST_OK = "test_a (test_x.T.test_a) ... ok\n\n" + "-" * 70 + "\nRan 5 tests in 1.234s\n\nOK\n"


class FakeWorld:
    """假进程。只模仿各命令的输出形状与退出码约定，不含任何判定逻辑。"""

    def __init__(self, tmp: Path, *, binaries: bool = True, lean: bool = True, modules: bool = True, dirty: bool = False,
                 tweak: dict | None = None) -> None:
        self.tmp, self.lean, self.modules, self.dirty = tmp, lean, modules, dirty
        self.tweak = tweak or {}
        self.calls: list[list[str]] = []
        self.clock = 0
        self.env = {"PATH": os.environ.get("PATH", "")}
        if binaries:
            for name, file in (("PM_ATLAS_BIN", "pm-atlas"), ("PM_MATH_CORE_BIN", "pm-math-core"), ("PM_PARITY_LAB_BIN", "pm-parity-lab")):
                path = tmp / "bin" / file
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(self.tweak.get("binary_bytes", b"fake-binary:") + file.encode())
                self.env[name] = str(path)
        self.gates = {t["id"]: t["gate"] for t in load_json(PKG / "gated_tests.json")["tests"]}

    def context(self, out_dir: Path, *, only: list[str] | None = None, nested: bool = False) -> steps.Context:
        env = dict(self.env)
        if nested:
            env[NESTED_ENV] = "1"
        return steps.Context(repo_root=REPO_ROOT, out_dir=out_dir, env=env, only=only, runner=self.run,
                             module_available=lambda name: self.modules,
                             lean_probe=lambda: (self.lean, "" if self.lean else f"elan not found under {self.tmp}"))

    def report(self, name: str, *, role: str = "assembler", only: list[str] | None = None, nested: bool = False) -> dict:
        out = self.tmp / name
        out.mkdir()
        return report.run_all(self.context(out, only=only, nested=nested), role=role)

    # 以下是各命令的替身 -------------------------------------------------------------

    def run(self, argv: list[str], *, cwd: Path, env: dict, timeout: float) -> Completed:
        self.calls.append(argv)
        self.clock += 7 + len(self.calls)  # 每次调用耗时不同：耗时不得进入确定性段
        code, out, err = self._dispatch(argv)
        return Completed(code, out, err + f"\n[fake] ran in {cwd} writing under {self.tmp}\n", self.clock, None)

    def _dispatch(self, a: list[str]) -> tuple[int, str, str]:
        def opt(name: str) -> Path:
            return Path(a[a.index(name) + 1])

        if a[0] == "git":
            if a[1:3] == ["rev-parse", "HEAD"]:
                return 0, HEAD + "\n", ""
            return 0, " M research/assembly/steps.py\n" if self.dirty else "", ""
        if "contracts/runner-v1/adapter.py" in a:
            write_json(opt("--out"), {"job_id": "job", "ok": False, "verdict": self.tweak.get("dry_run_verdict", "not_run"),
                                      "trusted_execution": False, "config_sha256": "e" * 64, "result_sha256": "f" * 64})
            return 0, "", ""
        if "kb/scripts/validate_kb.py" in a:
            return 0, "OK kb validation passed\n", ""
        if a[1:4] == ["-m", "unittest", "discover"]:
            return self.tweak.get("unittest", (0, "", UNITTEST_OK))
        if a[0] == self.env.get("PM_ATLAS_BIN"):
            write_json(opt("--out"), {"schema_version": 2, "generator": "pm-atlas/0.3.0", "slots": [steps.SLOT_ID],
                                      "entries_sha256": catalog.ATLAS_ENTRIES_SHA256, "entries": [{}] * 50})
            return 0, "", ("pm-atlas indexed 4 files (50 decls, 0 implicit-assumption, 16 primitive-only, 34 non-primitive) "
                           "in 4 ms [sha256=e3fed6fde722]\n")
        if "atlas-to-graph" in a:
            want = catalog.EXPECT_ATLAS_GRAPH
            write_json(opt("--out"), {"nodes": [{}] * want["nodes"], "edges": [{}] * want["edges"], "graph_sha256": want["graph_sha256"],
                                      "atlas_entries_sha256": want["atlas_entries_sha256"], "degraded": False, "excluded_rel_paths": []})
            return 0, "", ""
        if "run-replay-bench" in a:
            return self._replay(opt("--out"))
        if "research.relation_evidence.export_candidates" in a:
            doc = load_json(REPO_ROOT / FROZEN_CANDIDATES)
            doc["amplifier_commit"] = a[a.index("--amplifier-commit") + 1]
            if self.tweak.get("drop_candidate"):
                doc["cases"][0]["candidates"].pop()
                doc["totals"]["candidates"] -= 1
            write_json(opt("--out"), doc)
            return 0, "", ""
        if "research.relation_evidence.cli" in a:
            if not self.lean:
                return 3, "", "NOT RUN: elan not found\n"
            if "corpus" in a:
                doc = load_json(REPO_ROOT / "research/relation_evidence/data/corpus-report.json")
                write_json(opt("--out-dir") / "corpus-report.json", doc)
            else:
                doc = load_json(REPO_ROOT / "research/relation_evidence/examples/heath-brown-k3.result.json")
                write_json(opt("--out-dir") / "result.json", doc)
            return 0, "{}", ""
        if "research.assembly.unittest_probe" in a:
            ids = a[a.index("--json-out") + 2:]
            write_json(opt("--json-out"), {"tests": [self._probe(i) for i in ids]})
            return 0, "", ""
        if "research.multi_premise.cli" in a:
            return self._int1(a, opt)
        if "research.ranked_replay" in a:
            return self._int2(a, opt)
        if "research.blind_three_arm.cli" in a:
            return self._int3(a)
        raise AssertionError(f"unexpected command: {a}")

    def _replay(self, out: Path) -> tuple[int, str, str]:
        want = dict(catalog.EXPECT_E1_REAL_ATLAS)
        want.update(self.tweak.get("e1", {}))
        diag_keys = ("bridge_candidates_total", "bridge_candidates_blocked", "bridge_candidates_scorable", "rebuilt_top1_evaluable",
                     "rebuilt_any_evaluable", "full_reconstruction_candidates")
        e1 = {k: v for k, v in want.items() if k not in diag_keys and k not in ("seed", "tokens_used_actual")}
        e1.update({"reconstruction_rate_any": None, "corpus_kind": "real", "corpus_label": "kb-lean-kits", "criterion": "check_full_reconstruction",
                   "provenance": {"verified": True},
                   "diagnostics": {**{k: want[k] for k in diag_keys}, "blocked_reason_counts": {}, "hidden_arity_counts": {}}})
        write_json(out, {"seed": want["seed"], "report_sha256": "9" * 64, "pipeline_integrity_passed": True, "run_mode": "offline_deterministic",
                         "tokens_used_actual": want["tokens_used_actual"], "levels": {"E1_real_atlas": e1},
                         "runtime": {"elapsed_ms": self.clock}})
        return 0, "", ""

    def _probe(self, test_id: str) -> dict:
        module, gate = test_id.split(".")[0], self.gates.get(test_id, "")
        if test_id in self.tweak.get("test_outcomes", {}):
            return {"requested": test_id, "id": test_id, **self.tweak["test_outcomes"][test_id]}
        if module in INT_TEST_MODULES and not self.modules:
            return {"requested": test_id, "id": test_id, "outcome": "not_found", "message": f"no test module {module}"}
        if gate == "lean" and not self.lean:
            return {"requested": test_id, "id": test_id + ".test_x", "outcome": "skipped", "message": "Lean 槽位不可用：elan not found"}
        if gate == "PM_ATLAS_BIN" and "PM_ATLAS_BIN" not in self.env:
            if module == "test_m1_atlas_and_amplifier":
                return {"requested": test_id, "id": test_id, "outcome": "error",
                        "message": "FileNotFoundError: pm-atlas binary not found; build it or set PM_ATLAS_BIN"}
            return {"requested": test_id, "id": test_id, "outcome": "skipped", "message": "PM_ATLAS_BIN 未设置：需要 pm-atlas"}
        return {"requested": test_id, "id": test_id, "outcome": "ok", "message": ""}

    def _int1(self, a: list[str], opt) -> tuple[int, str, str]:
        sub = a[a.index("research.multi_premise.cli") + 1]
        mode = "live_kernel" if self.lean else "committed_artifact"
        score = {"candidate_id": "hb-full", "final_class": "accepted", "reason_codes": ["e1_full_reconstruction"],
                 "score_sha256": "5" * 64, "receipts": dict(RECEIPTS), "counts_as_search_success": False}
        if sub == "run":
            rows = dict(INT1_ROWS)
            rows.update(self.tweak.get("int1_rows", {}))
            live = True if self.lean else None
            write_json(opt("--out-dir") / "run-status.json", {
                "evidence_mode": mode, "bundle_sha256": "6" * 64, "report_sha256": "7" * 64, "bundle_matches_committed": live,
                "replay_matches_committed": live, "report_matches_committed": True, "calibration_checks_met": True,
                "candidates_scored": 100, "findings": {"pair_49_closes": False},
                "issue_acceptance": [{"item": "x", "status": "partial"}], "unmet_items": ["pair_49_does_not_close"]})
            write_json(opt("--out-dir") / "int1-report.json", {
                "scores_sha256": "8" * 64, "inputs": {"semantic_record": {"record_sha256": RECEIPTS["semantic_record_sha256"]}},
                "calibration": {"rows": [{"candidate_id": cid, "group": g, "matches_expectation": True,
                                          "actual": {"final_class": c, "reason_codes": [r], "missing_items": []}}
                                         for cid, (g, c, r) in rows.items()]}})
            write_json(opt("--out-dir") / "int1-scores.json", {"scores": {"hb-full": score}})
            return (0 if self.lean else 3), "{}", ""
        if sub == "atlas-check":
            sha = catalog.ATLAS_ENTRIES_SHA256
            return 0, json.dumps({"expected_atlas_entries_sha256": sha, "reindexed_atlas_entries_sha256": sha, "error": None, "status": "passed"}), ""
        if sub == "recheck":
            receipt = {"receipt_sha256": RECEIPTS["source_recheck_sha256"], "record_sha256": RECEIPTS["semantic_record_sha256"], "status": "passed"}
            write_json(opt("--out"), receipt)
            return (0 if self.lean else 3), json.dumps({"kernel_card_source": mode, "receipt": receipt}), ""
        if sub == "export-inputs":
            write_json(opt("--out-dir") / "inputs-manifest.json", {
                "bundle_sha256": "6" * 64, "evidence_mode": "committed_artifact",
                "candidates": [{"candidate_id": "hb-full", "expected_final_class": "accepted", "expected_score_sha256": "5" * 64,
                                "score_arguments": ["--hidden", "hb-full/hidden.json"]}]})
            return 0, "{}", ""
        replayed = dict(score, score_sha256=self.tweak.get("replay_score_sha256", score["score_sha256"]))
        return 0, json.dumps(replayed), ""

    def _int2(self, a: list[str], opt) -> tuple[int, str, str]:
        sub = a[a.index("research.ranked_replay") + 1]
        if sub == "prepare":
            write_json(opt("--pack"), {"items": []})
            write_json(opt("--key"), {"answers": []})
            return 0, K + "\n", ""
        if sub == "freeze":
            assert "--key" not in a, "freeze must not read the custodian key"
            write_json(opt("--frozen"), {"rows": []})
            return 0, F + "\n", ""
        pinned = a[a.index("--expected-sha256") + 1] == F and a[a.index("--key-sha256") + 1] == K
        if not pinned and not self.tweak.get("unpinned_score_accepted"):
            return 1, "", "ValueError: changed freeze or custodian key\n"
        if sub == "score":
            write_json(opt("--report"), {"primary": {}})
            summary = {"denominator": 3, "top_1_hits": 0, "top_k_hits": 1, "simple_hits": 3, "diagnostic_answer_selected_hits": 2,
                       "false_accepts": 0, "top_k_status": {"hit": 1, "zero_hit": 2}}
            return 0, json.dumps({"primary": summary, "repeats": summary}), ""
        return 0, f"verified {R}\n", ""

    def _int3(self, a: list[str]) -> tuple[int, str, str]:
        if "run" in a:
            return 0, json.dumps({"ok": True, "status": "synthetic_offline_only", "verify_ok": True, "matches_committed_sample": True,
                                  "release_sha256": "1" * 64, "arm_input_sha256": "2" * 64, "freeze_receipt_sha256": "3" * 64,
                                  "report_sha256": "4" * 64, "tree_sha256": "5" * 64, "file_count": 91, "integrity_issues": [],
                                  "verify_issues": [], "arms": {}, "elapsed_ms_stdout_only": self.clock}), ""
        ok = a[a.index("--expected-freeze-sha256") + 1] == "3" * 64 and a[a.index("--expected-release-sha256") + 1] == "1" * 64
        return (0 if ok else 3), json.dumps({"ok": ok, "scope": "custodian_and_frozen_only", "checks": {}, "issues": [], "recomputed": {}}), ""


class Base(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="pm725-int4-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()

    def world(self, name: str = "w", **kwargs) -> FakeWorld:
        root = self.tmp / name
        root.mkdir()
        return FakeWorld(root, **kwargs)

    @staticmethod
    def step(rep: dict, step_id: str) -> dict:
        return next(s for s in rep["deterministic"]["steps"] if s["id"] == step_id)

    def assert_step(self, rep: dict, step_id: str, status: str, code: str | None = None) -> dict:
        got = self.step(rep, step_id)
        self.assertEqual((got["status"], got["reason_code"]), (status, code), step_id)
        return got


class StatusSemanticsTests(Base):
    def test_everything_present_gives_26_passed_steps_in_checklist_order(self) -> None:
        rep = self.world().report("run")
        self.assertEqual([s["id"] for s in rep["deterministic"]["steps"]], [s.id for s in steps.build_steps()])
        self.assertEqual(len(rep["deterministic"]["steps"]), 26)
        self.assertEqual({s["status"] for s in rep["deterministic"]["steps"]}, {"passed"})
        count = rep["deterministic"]["totals"]["steps"]
        self.assertEqual((count["executed"], count["not_executed"], count["not_passed"]), (26, 0, []))
        self.assertEqual(report.exit_code_for(rep), 0)

    def test_missing_binary_is_reported_with_its_variable_and_never_passes(self) -> None:
        rep = self.world(binaries=False).report("run")
        self.assert_step(rep, "atlas.index", "not_available", "binary_missing:PM_ATLAS_BIN")
        self.assert_step(rep, "replay.real_atlas", "not_available", "binary_missing:PM_ATLAS_BIN")
        self.assert_step(rep, "atlas.graph", "not_available", "dependency_not_passed:atlas.index")
        self.assert_step(rep, "candidates.compare", "not_available", "dependency_not_passed:atlas.index")
        self.assert_step(rep, "int1.atlas_check", "not_available", "binary_missing:PM_ATLAS_BIN")
        self.assert_step(rep, "chain.candidate", "not_available", "dependency_not_passed:atlas.index")
        self.assertIn("PM_ATLAS_BIN", self.step(rep, "atlas.index")["reason"])
        self.assertEqual(rep["deterministic"]["binaries_present"], {"PM_ATLAS_BIN": False, "PM_MATH_CORE_BIN": False, "PM_PARITY_LAB_BIN": False})
        self.assertEqual(rep["build_dependent"]["binaries"]["PM_ATLAS_BIN"], None)
        self.assertEqual(report.exit_code_for(rep), 3)
        # 找不到 pm-atlas 时报错而不是跳过的两条用例，归为“不可用”；其余缺二进制的用例保持“跳过”，都不算执行
        gated = {t["id"]: t for t in self.step(rep, "tests.gated")["outputs"]["tests"]}
        m1 = gated["test_m1_atlas_and_amplifier.TestM1AtlasAndAmplifier.test_zero_form_intake_and_route_ir_guards"]
        self.assertEqual((m1["unittest_outcome"], m1["status"], m1["reason_code"]), ("error", "not_available", "binary_missing:PM_ATLAS_BIN"))
        six = rep["deterministic"]["totals"]["issue62_inferred_6_plus_1"]["pm_atlas_6"]
        self.assertEqual((six["total"], six["executed"], six["skipped"]), (6, 0, 6))
        self.assertEqual(self.step(rep, "tests.gated")["status"], "skipped")

    def test_missing_lean_is_reported_and_committed_artifact_mode_is_not_a_pass(self) -> None:
        rep = self.world(lean=False).report("run")
        for step_id in ("relation_evidence.corpus", "relation_evidence.k3", "int1.run", "int1.recheck"):
            self.assert_step(rep, step_id, "not_available", "lean_unavailable")
        self.assertEqual(rep["deterministic"]["lean"], {"available": False, "reason_code": "lean_unavailable"})
        run = self.step(rep, "int1.run")
        self.assertEqual((run["exit_code"], run["outputs"]["evidence_mode"]), (3, "committed_artifact"))
        self.assert_step(rep, "int1.score_replay", "not_available", "dependency_not_passed:int1.recheck")
        self.assert_step(rep, "chain.candidate", "not_available", "dependency_not_passed:int1.run")
        rows = {r["row"]: r for r in self.step(rep, "matrix.public_cases")["outputs"]["rows"]}
        self.assertEqual((rows["int1:hb-full"]["outcome"], rows["int1:hb-full"]["supplier_reason_code"]), ("not_available", "lean_unavailable"))
        self.assertEqual(rows["re:k3-wrong-slot"]["outcome"], "not_available")
        self.assertEqual(rows["int2:test_positive"]["outcome"], "as_expected")

    def test_missing_modules_are_detected_listed_and_never_counted_as_passed(self) -> None:
        rep = self.world(modules=False).report("run")
        expected = {"int1.run": catalog.INT1, "int1.atlas_check": catalog.INT1, "int1.recheck": catalog.INT1,
                    "int1.export_inputs": catalog.INT1, "int1.score_replay": catalog.INT1, "chain.candidate": catalog.INT1,
                    "int2.prepare": catalog.INT2, "int2.freeze": catalog.INT2, "int2.score_without_freeze_pin": catalog.INT2,
                    "int2.score": catalog.INT2, "int2.verify": catalog.INT2, "int3.run": catalog.INT3, "int3.verify_custody": catalog.INT3}
        for step_id, module in expected.items():
            got = self.assert_step(rep, step_id, "not_available", f"module_not_on_this_sha:{module}")
            self.assertIsNone(got["exit_code"])
        self.assertEqual(rep["deterministic"]["modules_present"], {catalog.INT1: False, catalog.INT2: False, catalog.INT3: False})
        count = rep["deterministic"]["totals"]["steps"]
        self.assertEqual((count["passed"], count["not_available"], count["skipped"], count["failed"]), (10, 14, 2, 0))
        self.assertEqual(len(count["not_passed"]), 16)
        matrix = self.step(rep, "matrix.public_cases")
        self.assertEqual(matrix["status"], "not_available")
        rows = {r["row"]: r for r in matrix["outputs"]["rows"]}
        self.assertEqual(rows["int2:test_positive"]["reason_code"], "test_not_on_this_sha")
        self.assertEqual(rows["int1:hb-omit-a"]["supplier_reason_code"], f"module_not_on_this_sha:{catalog.INT1}")
        self.assertEqual(rows["re:k3-after-evidence"]["outcome"], "as_expected")
        self.assertIn("尚未合入", report.render_markdown(rep))
        self.assertEqual(report.exit_code_for(rep), 3)

    def test_module_commands_are_not_even_started_when_the_module_is_absent(self) -> None:
        world = self.world(modules=False)
        world.report("run")
        started = " ".join(" ".join(c) for c in world.calls)
        for module in (catalog.INT1, catalog.INT2, catalog.INT3):
            self.assertNotIn(module, started)

    def test_only_marks_the_rest_as_skipped_not_selected_and_env_capture_always_runs(self) -> None:
        rep = self.world().report("run", only=["atlas.index", "atlas.graph"])
        self.assert_step(rep, "env.capture", "passed")
        self.assert_step(rep, "atlas.graph", "passed")
        self.assert_step(rep, "selfcheck.validate_kb", "skipped", "not_selected")
        self.assertEqual(rep["deterministic"]["selection"], {"only": ["atlas.graph", "atlas.index"], "complete_run": False,
                                                              "git_base": "origin/dev", "nested": False})
        self.assertEqual(rep["deterministic"]["totals"]["steps"]["skipped"], 23)
        with self.assertRaises(ValueError):
            self.world("w2").report("run", only=["no.such.step"])

    def test_nested_run_does_not_start_the_test_steps_again(self) -> None:
        world = self.world()
        rep = world.report("run", nested=True)
        for step_id in ("selfcheck.unittest", "tests.gated", "tests.matrix"):
            self.assert_step(rep, step_id, "skipped", "nested_assembly_run")
        self.assertFalse([c for c in world.calls if "unittest" in " ".join(c)])

    def test_nonzero_exit_and_pinned_value_mismatch_are_failures_with_the_field_named(self) -> None:
        rep = self.world(tweak={"dry_run_verdict": "passed", "e1": {"bridge_candidates_total": 114, "measurement_status": "measured"}}).report("run")
        self.assert_step(rep, "selfcheck.runner_dry_run", "failed", "expectation_mismatch:verdict")
        e1 = self.assert_step(rep, "replay.real_atlas", "failed", "expectation_mismatch:measurement_status")
        self.assertEqual({e["field"] for e in e1["expectations"] if not e["ok"]}, {"measurement_status", "bridge_candidates_total"})
        self.assertEqual(report.exit_code_for(rep), 1)
        failing = self.world("w2", tweak={"unittest": (1, "", "Ran 5 tests in 1.0s\n\nFAILED (failures=1, errors=1)\n")}).report("run")
        self.assert_step(failing, "selfcheck.unittest", "failed", "tests_failed:2")

    def test_skipped_tests_in_the_full_suite_are_counted_next_to_executed_ones(self) -> None:
        text = ("test_a (test_x.T.test_a) ... ok\ntest_b (test_x.T.test_b)\n文档行 ... skipped 'PM_ATLAS_BIN 未设置：x'\n"
                "test_c (test_new.T.test_c) ... skipped '别的原因'\n\nRan 3 tests in 0.1s\n\nOK (skipped=2)\n")
        rep = self.world(tweak={"unittest": (0, "", text)}).report("run")
        got = self.assert_step(rep, "selfcheck.unittest", "skipped", "tests_skipped:2")
        self.assertEqual((got["outputs"]["ran"], got["outputs"]["executed"], got["outputs"]["skipped"]), (3, 1, 2))
        self.assertEqual(got["outputs"]["skipped_tests"], ["test_new.T.test_c", "test_x.T.test_b"])
        self.assertEqual(rep["local"]["steps"]["selfcheck.unittest"]["skip_messages"]["test_new.T.test_c"], "别的原因")
        # 两条都不在门控清单里：单列出来，不当作已知跳过
        self.assertEqual(rep["deterministic"]["totals"]["uncatalogued_skips"], ["test_new.T.test_c", "test_x.T.test_b"])

    def test_unittest_summary_parser_handles_old_and_new_id_formats(self) -> None:
        old = "test_a (test_x.T) ... skipped 'r1'\ntest_b (test_x.T) ... ok\n\nRan 2 tests in 0.01s\n\nOK (skipped=1)\n"
        parsed = steps.parse_unittest_verbose(old)
        self.assertEqual((parsed["skipped_tests"], parsed["skip_list_complete"], parsed["executed"]), (["test_x.T.test_a"], True, 1))
        broken = "ERROR: test_a (test_x.T.test_a)\nFAIL: test_b (test_x.T)\n\nRan 4 tests in 2s\n\nFAILED (failures=1, errors=1, skipped=1, expected failures=1)\n"
        parsed = steps.parse_unittest_verbose(broken)
        self.assertEqual((parsed["result"], parsed["failures"], parsed["errors"], parsed["skipped"], parsed["expected_failures"]),
                         ("FAILED", 1, 1, 1, 1))
        self.assertEqual(parsed["failed_tests"], ["test_x.T.test_a", "test_x.T.test_b"])
        self.assertFalse(parsed["skip_list_complete"])  # 汇总说跳过 1 条，但逐条原因没解析到：如实标明不齐
        with self.assertRaises(ValueError):
            steps.parse_unittest_verbose("Traceback ...")

    def test_skip_and_error_messages_are_classified_without_rejudging_the_test(self) -> None:
        absent, present = {"PM_ATLAS_BIN": False}, {"PM_ATLAS_BIN": True}
        cases = [
            ({"outcome": "ok"}, absent, ("passed", None)),
            ({"outcome": "skipped", "message": "PM_ATLAS_BIN 未设置：正例需要 pm-atlas 对真实 Lean 语料重新索引"}, absent, ("skipped", "binary_missing:PM_ATLAS_BIN")),
            ({"outcome": "skipped", "message": "PM_MATH_CORE_BIN 未设置"}, absent, ("skipped", "binary_missing:PM_MATH_CORE_BIN")),
            ({"outcome": "skipped", "message": "pm-math-core binary not available"}, absent, ("skipped", "binary_missing:PM_MATH_CORE_BIN")),
            ({"outcome": "skipped", "message": "PM_PARITY_LAB_BIN not set; run with built pm-parity-lab binary"}, absent, ("skipped", "binary_missing:PM_PARITY_LAB_BIN")),
            ({"outcome": "skipped", "message": "本机无创建符号链接权限，无法构造悬空链接负例"}, absent, ("skipped", "symlink_not_permitted")),
            ({"outcome": "skipped", "message": "symlink creation not permitted on this platform"}, absent, ("skipped", "symlink_not_permitted")),
            ({"outcome": "skipped", "message": "Lean 槽位不可用：elan not found"}, absent, ("skipped", "lean_unavailable")),
            ({"outcome": "skipped", "message": "module_not_on_this_sha:research.ranked_replay：INT-2 未合入"}, absent,
             ("skipped", "module_not_on_this_sha:research.ranked_replay")),
            ({"outcome": "skipped", "message": "checkout_dirty:research：research/ 有未提交改动"}, absent, ("skipped", "checkout_dirty:research")),
            ({"outcome": "skipped", "message": "python_too_old：解释器低于 3.10"}, absent, ("skipped", "python_too_old")),
            ({"outcome": "skipped", "message": "repro receipt not yet generated"}, absent, ("skipped", "skip_reason_unclassified")),
            ({"outcome": "not_found", "message": "no test module x"}, absent, ("not_available", "test_not_on_this_sha")),
            ({"outcome": "error", "message": "FileNotFoundError: pm-atlas binary not found; build it or set PM_ATLAS_BIN"}, absent,
             ("not_available", "binary_missing:PM_ATLAS_BIN")),
            # 二进制明明给了还报同样的错：是真失败，不能归为“不可用”
            ({"outcome": "error", "message": "FileNotFoundError: pm-atlas binary not found; build it or set PM_ATLAS_BIN"}, present, ("failed", "test_error")),
            ({"outcome": "error", "message": "KeyError: 'x'"}, absent, ("failed", "test_error")),
            ({"outcome": "failure", "message": "AssertionError: 1 != 2"}, present, ("failed", "test_failure")),
            ({"outcome": "unexpected_success", "message": ""}, present, ("failed", "test_failure")),
        ]
        for result, binaries, want in cases:
            with self.subTest(result=result, binaries=binaries):
                self.assertEqual(steps.classify_test(result, binaries), want)

    def test_a_failing_or_skipped_gated_test_keeps_the_step_from_passing(self) -> None:
        symlink = "test_m3_review_fixes.TestOutputsAndSecrets.test_dangling_symlink_outputs_rejected"
        skipped = self.world(tweak={"test_outcomes": {symlink: {"outcome": "skipped", "message": "本机无创建符号链接权限，无法构造悬空链接负例"}}}).report("run")
        got = self.assert_step(skipped, "tests.gated", "skipped", "tests_not_run:1")
        one = skipped["deterministic"]["totals"]["issue62_inferred_6_plus_1"]["symlink_1"]
        self.assertEqual((one["total"], one["executed"], one["skipped"]), (1, 0, 1))
        entry = next(t for t in got["outputs"]["tests"] if t["id"] == symlink)
        self.assertEqual((entry["group"], entry["reason_code"]), ("issue62_symlink_1", "symlink_not_permitted"))
        self.assertEqual(skipped["local"]["steps"]["tests.gated"]["messages"][symlink], "本机无创建符号链接权限，无法构造悬空链接负例")
        failed = self.world("w2", tweak={"test_outcomes": {symlink: {"outcome": "failure", "message": "AssertionError"}}}).report("run")
        self.assert_step(failed, "tests.gated", "failed", "tests_failed:1")

    def test_gated_catalogue_lists_the_inferred_six_plus_one_and_every_gate_seen_in_the_test_tree(self) -> None:
        doc = load_json(PKG / "gated_tests.json")
        by_group: dict[str, list[str]] = {}
        for test in doc["tests"]:
            by_group.setdefault(test["group"], []).append(test["id"])
        self.assertEqual(len(by_group["issue62_pm_atlas_6"]), 6)
        self.assertEqual(by_group["issue62_symlink_1"], ["test_m3_review_fixes.TestOutputsAndSecrets.test_dangling_symlink_outputs_rejected"])
        self.assertTrue(all(i.startswith("test_m3_review_fixes.") for i in by_group["issue62_pm_atlas_6"]))
        self.assertIn("推断", doc["note"])
        self.assertEqual(set(by_group), set(doc["groups"]))
        ids = [t["id"] for t in doc["tests"]]
        self.assertEqual(len(ids), len(set(ids)))
        # 清单里凡是指向本 SHA 上已有测试文件的编号，方法名必须真的存在（防止改名后静默漏跑）
        for test_id in ids:
            parts = test_id.split(".")
            path = REPO_ROOT / "tests" / f"{parts[0]}.py"
            if path.is_file():
                source = path.read_text(encoding="utf-8")
                self.assertIn(f"class {parts[1]}(", source, test_id)
                if len(parts) == 3:
                    self.assertIn(f"def {parts[2]}(", source, test_id)

    def test_changed_candidate_set_fails_and_reports_the_common_sample(self) -> None:
        rep = self.world(tweak={"drop_candidate": True}).report("run")
        got = self.assert_step(rep, "candidates.compare", "failed", "candidate_set_changed")
        out = got["outputs"]
        self.assertFalse(out["identical_to_frozen"])
        self.assertEqual((out["frozen"]["totals"]["candidates"], out["regenerated"]["totals"]["candidates"]), (115, 114))
        self.assertEqual((out["common_sample"]["cases"], out["common_sample"]["candidates"]), (22, 114))
        self.assertEqual((out["only_in_frozen"], out["only_in_regenerated"], out["changed_candidates"]), (["e1-00-4"], [], []))

    def test_candidate_comparison_ignores_the_commit_and_sees_edits_additions_and_header_changes(self) -> None:
        frozen = load_json(REPO_ROOT / FROZEN_CANDIDATES)
        same = copy.deepcopy(frozen)
        same["amplifier_commit"], same["candidates_sha256"] = HEAD, "0" * 64
        got = steps.compare_candidate_sets(frozen, same)
        self.assertTrue(got["identical_to_frozen"])
        self.assertEqual((got["common_sample"]["cases"], got["common_sample"]["candidates"]), (23, 115))
        self.assertEqual(got["frozen"]["content_sha256"], got["regenerated"]["content_sha256"])
        edited = copy.deepcopy(same)
        edited["cases"][1]["candidates"][0]["v4_blocked"] = False
        edited["cases"][2]["goal"] = "Other.goal"
        edited["cases"][3]["candidates"].append(dict(edited["cases"][3]["candidates"][0], candidate_id="e1-03-9"))
        got = steps.compare_candidate_sets(frozen, edited)
        self.assertFalse(got["identical_to_frozen"])
        self.assertEqual(got["only_in_regenerated"], ["e1-03-9"])
        self.assertEqual(got["changed_case_headers"], [2])
        self.assertIn("e1-01-0", got["changed_candidates"])
        self.assertEqual(got["common_sample"]["cases"], 20)
        self.assertEqual(got["common_sample"]["candidates"], 115 - 1 - 5)  # 改了 1 条；题头变了的那一例 5 条全不算共同样本

    def test_dirty_research_tree_makes_the_candidate_export_not_available(self) -> None:
        rep = self.world(dirty=True).report("run")
        self.assert_step(rep, "candidates.compare", "not_available", "checkout_dirty:research")
        self.assertTrue(rep["deterministic"]["git"]["dirty"])
        self.assertIn("工作树不干净", report.render_markdown(rep))

    def test_matrix_rows_that_deviate_are_returned_to_the_responsible_module(self) -> None:
        tweak = {"int1_rows": {"hb-omit-a": ("omit_premise", "accepted", "e1_full_reconstruction"),
                               "hb-full": ("positive", "unknown", "evidence_missing"),
                               "hb-wrong-slot": ("wrong_slot", "unknown", "evidence_missing")},
                 "test_outcomes": {"test_ranked_replay.RankedReplayTests.test_target_restatement": {"outcome": "failure", "message": "AssertionError"}}}
        rep = self.world(tweak=tweak).report("run")
        matrix = self.assert_step(rep, "matrix.public_cases", "failed", "matrix_rows_deviate:4")
        rows = {r["row"]: r for r in matrix["outputs"]["rows"]}
        self.assertEqual((rows["int1:hb-omit-a"]["outcome"], rows["int1:hb-omit-a"]["deviation"]), ("deviates", "false_case_promoted"))
        self.assertEqual((rows["int1:hb-full"]["outcome"], rows["int1:hb-full"]["deviation"]), ("deviates", "positive_not_scored"))
        self.assertEqual(rows["int1:hb-wrong-slot"]["deviation"], "unexpected_outcome")
        self.assertEqual(rows["int2:test_target_restatement"]["deviation"], "unexpected_outcome")
        self.assertEqual(rows["int1:hb-omit-a"]["return_to"], catalog.RESPONSIBLE["int1"])
        self.assertEqual(matrix["outputs"]["return_to"], sorted([catalog.RESPONSIBLE["int1"], catalog.RESPONSIBLE["int2"]]))
        self.assertEqual(rows["int1:hb-omit-b"]["outcome"], "as_expected")
        self.assertEqual(matrix["outputs"]["by_kind"]["missing_premise"]["deviates"], 1)

    def test_matrix_covers_all_seven_kinds_with_expected_actual_and_owner(self) -> None:
        self.assertEqual(set(catalog.KINDS.values()), {"公开阳性", "漏前提", "重述", "全收", "空答", "缺证据", "跨槽错配"})
        rep = self.world().report("run")
        rows = self.step(rep, "matrix.public_cases")["outputs"]["rows"]
        self.assertEqual({r["kind"] for r in rows}, set(catalog.KINDS))
        self.assertEqual(len({r["row"] for r in rows}), len(rows))
        for row in rows:
            self.assertEqual(row["outcome"], "as_expected", row["row"])
            self.assertTrue(row["expected"] and row["actual"] and row["responsible"] and row["source"]["step"], row["row"])
        self.assertEqual({r["row"] for r in rows if r["polarity"] == "positive"},
                         {"int1:hb-full", "re:k3-after-evidence", "int2:test_positive", "blind56:synthetic-correct"})

    def test_candidate_chain_links_six_hops_by_digest_and_breaks_on_any_mismatch(self) -> None:
        rep = self.world().report("run")
        chain = self.assert_step(rep, "chain.candidate", "passed")["outputs"]
        self.assertEqual(chain["candidate_id"], "hb-full")
        self.assertEqual([h["hop"] for h in chain["hops"]], ["1_extraction_atlas", "2_semantic_record", "3_candidate",
                                                              "4_fixed_source_recheck", "5_kernel_evidence", "6_score_and_recompute"])
        self.assertTrue(all(h["ok"] for h in chain["hops"]))
        self.assertIs(chain["counts_as_search_success"], False)
        broken = self.world("w2", tweak={"replay_score_sha256": "0" * 64}).report("run")
        self.assert_step(broken, "int1.score_replay", "failed", "expectation_mismatch:score_sha256")
        self.assert_step(broken, "chain.candidate", "not_available", "dependency_not_passed:int1.score_replay")

    def test_scoring_without_the_externally_held_freeze_digest_must_be_refused(self) -> None:
        world = self.world()
        rep = world.report("run")
        order = [s["id"] for s in rep["deterministic"]["steps"] if s["id"].startswith("int2.")]
        self.assertEqual(order, ["int2.prepare", "int2.freeze", "int2.score_without_freeze_pin", "int2.score", "int2.verify"])
        self.assertEqual(self.step(rep, "int2.freeze")["outputs"]["printed_sha256"], F)
        self.assertNotIn("--key", self.step(rep, "int2.freeze")["argv"])
        score_argv = self.step(rep, "int2.score")["argv"]
        self.assertEqual(score_argv[score_argv.index("--expected-sha256") + 1], F)  # 外部持有的冻结摘要原样进入命令行与报告
        self.assertEqual(score_argv[score_argv.index("--key-sha256") + 1], K)
        refused = self.assert_step(rep, "int2.score_without_freeze_pin", "passed")
        self.assertEqual((refused["exit_code"], refused["outputs"]), (1, {"refused": True, "report_written": False}))
        calls = [" ".join(c) for c in world.calls if "research.ranked_replay" in c]
        self.assertLess(next(i for i, c in enumerate(calls) if " freeze " in c), next(i for i, c in enumerate(calls) if " score " in c))
        lax = self.world("w2", tweak={"unpinned_score_accepted": True}).report("run")
        self.assert_step(lax, "int2.score_without_freeze_pin", "failed", "unexpected_success")

    def test_int3_custody_verify_receives_the_digests_printed_by_the_run(self) -> None:
        rep = self.world().report("run")
        argv = self.step(rep, "int3.verify_custody")["argv"]
        self.assertEqual(argv[argv.index("--expected-freeze-sha256") + 1], "3" * 64)
        self.assertEqual(argv[argv.index("--expected-release-sha256") + 1], "1" * 64)
        self.assertEqual(self.step(rep, "int3.run")["outputs"]["status"], "synthetic_offline_only")
        self.assertNotIn("elapsed_ms_stdout_only", self.step(rep, "int3.run")["outputs"])

    def test_every_reason_code_has_a_fixed_human_text(self) -> None:
        rep = self.world(binaries=False, lean=False, modules=False).report("run", only=["atlas.index", "relation_evidence.k3", "int1.run"])
        for step in rep["deterministic"]["steps"]:
            if step["status"] != "passed":
                self.assertTrue(step["reason_code"] and step["reason"] and step["reason"] != step["reason_code"], step["id"])
        self.assertEqual(reason_text("binary_missing:PM_ATLAS_BIN"), "环境变量 PM_ATLAS_BIN 未设置或指向的文件不存在")
        self.assertIsNone(reason_text(None))

    def test_statuses_are_the_four_allowed_values_and_passed_is_not_called_verified(self) -> None:
        rep = self.world(modules=False, lean=False).report("run")
        self.assertLessEqual({s["status"] for s in rep["deterministic"]["steps"]}, {"passed", "failed", "skipped", "not_available"})
        text = report.render_markdown(rep)
        self.assertIn("passed 只表示命令执行完成", text)
        self.assertIn("不可测，不是 0 分", text)
        self.assertNotIn("tokens_used", json.dumps(rep["deterministic"]["totals"]))


class DeterminismTests(Base):
    def test_two_runs_give_byte_identical_deterministic_sections(self) -> None:
        one, two = self.world("a").report("run-one"), self.world("b").report("run-two", role="rerunner")
        self.assertEqual(digest(one["deterministic"]), one["deterministic_sha256"])
        self.assertEqual(one["deterministic_sha256"], two["deterministic_sha256"])
        self.assertEqual(json.dumps(one["deterministic"], sort_keys=True, ensure_ascii=False),
                         json.dumps(two["deterministic"], sort_keys=True, ensure_ascii=False))
        self.assertNotEqual(one["local"]["out_dir"], two["local"]["out_dir"])
        self.assertNotEqual((one["role"], one["local"]["steps"]), (two["role"], two["local"]["steps"]))

    def test_durations_paths_and_host_data_stay_out_of_the_deterministic_section(self) -> None:
        world = self.world()
        rep = world.report("run")
        text = json.dumps(rep["deterministic"], ensure_ascii=False)
        for needle in (str(self.tmp), self.tmp.as_posix(), str(REPO_ROOT), REPO_ROOT.as_posix(), str(Path.home()), tempfile.gettempdir(),
                       sys.executable, "duration_ms", "elapsed"):
            self.assertNotIn(needle, text, needle)
        self.assertEqual(rep["deterministic"]["redactions"], [])
        host = socket.gethostname()
        if len(host) >= 4:
            self.assertNotIn(host, json.dumps(rep, ensure_ascii=False))  # 主机名哪一段都不记
        self.assertEqual(set(rep["local"]["environment"]), {"os_family", "os_release", "machine", "python_version", "python_implementation", "os_name"})
        self.assertGreater(rep["local"]["steps"]["atlas.index"]["duration_ms"], 0)
        argv = self.step(rep, "atlas.index")["argv"]
        self.assertEqual(argv[0], "{PM_ATLAS_BIN}")
        self.assertIn("{out}/kb_atlas.json", argv)
        self.assertEqual(self.step(rep, "selfcheck.validate_kb")["argv"][0], "{python}")
        self.assertIn(str(self.tmp), rep["local"]["binaries"]["PM_ATLAS_BIN"])  # 路径只在 local 段

    def test_a_host_path_that_reaches_the_deterministic_section_is_replaced_and_listed(self) -> None:
        planted = {"a": [f"see {self.tmp}/x"], "b": {"c": "kb/entries/relative.json"}, "d": 3}
        cleaned, hits = scrub(planted, [str(self.tmp)])
        self.assertEqual((cleaned, hits), ({"a": [REDACTED], "b": {"c": "kb/entries/relative.json"}, "d": 3}, ["$.a[0]"]))
        # 走完整流程：让一个工具的输出字段带上本机路径
        rep = self.world(tweak={"dry_run_verdict": f"not_run (see {self.tmp})"}).report("run")
        self.assertEqual(rep["deterministic"]["redactions"],
                         ["$.steps[1].expectations[0].actual", "$.steps[1].outputs.verdict"])
        self.assertNotIn(str(self.tmp), json.dumps(rep["deterministic"], ensure_ascii=False))
        self.assertIn("已被替换", report.render_markdown(rep))

    def test_binary_digests_live_in_the_build_dependent_section_only(self) -> None:
        rep = self.world().report("run")
        info = rep["build_dependent"]["binaries"]["PM_ATLAS_BIN"]
        self.assertEqual((info["file_name"], len(info["sha256"])), ("pm-atlas", 64))
        self.assertNotIn(info["sha256"], json.dumps(rep["deterministic"]))
        self.assertIn("同一份二进制", rep["build_dependent"]["note"])

    def test_report_files_are_lf_utf8_with_sorted_keys(self) -> None:
        rep = self.world().report("run")
        path = self.tmp / "r.json"
        write_json(path, rep)
        raw = path.read_bytes()
        self.assertNotIn(b"\r", raw)
        self.assertTrue(raw.endswith(b"\n"))
        self.assertIn("环境采集".encode("utf-8"), raw)
        self.assertEqual(load_json(path)["deterministic_sha256"], rep["deterministic_sha256"])


class CompareTests(Base):
    def pair(self, **second) -> tuple[dict, dict]:
        return self.world("a").report("r"), self.world("b", **second).report("r", role="rerunner")

    def test_identical_reports_match_and_claim_an_independent_pair_only_by_role(self) -> None:
        a, b = self.pair()
        got = compare.compare_reports(a, b)
        self.assertEqual((got["verdict"], got["mismatches"], got["gaps"], got["independent_pair_claimed"]), ("match", [], [], True))
        self.assertGreater(got["fields_compared"], 300)
        self.assertIn("无法证明", got["independence_note"])
        same_role = compare.compare_reports(a, a)
        self.assertEqual((same_role["verdict"], same_role["independent_pair_claimed"]), ("match", False))
        self.assertIn("不构成独立复跑", compare.render_text(same_role))

    def test_a_changed_field_is_printed_with_its_path_and_both_values(self) -> None:
        a, b = self.pair(tweak={"e1": {"bridge_candidates_total": 114}})
        got = compare.compare_reports(a, b)
        self.assertEqual(got["verdict"], "mismatch")
        paths = {m["path"]: (m["a"], m["b"]) for m in got["mismatches"]}
        self.assertEqual(paths["steps[replay.real_atlas].outputs.bridge_candidates_total"], (115, 114))
        self.assertEqual(paths["steps[replay.real_atlas].status"], ("passed", "failed"))
        self.assertIn("MISMATCH steps[replay.real_atlas].outputs.bridge_candidates_total", compare.render_text(got))

    def test_gaps_only_count_as_agreement_when_identical_and_are_always_listed(self) -> None:
        a = self.world("a", modules=False).report("r")
        b = self.world("b", modules=False).report("r", role="rerunner")
        got = compare.compare_reports(a, b)
        self.assertEqual((got["verdict"], got["mismatches"]), ("match_with_gaps", []))
        self.assertEqual(len(got["gaps"]), 16)
        self.assertTrue(all(g["same_on_both_sides"] for g in got["gaps"]))
        self.assertIn("不能当作完整复跑", compare.render_text(got))
        # 一边缺模块、一边不缺：不是“都没跑”，是不一致
        full = self.world("c").report("r", role="rerunner")
        uneven = compare.compare_reports(a, full)
        self.assertEqual(uneven["verdict"], "mismatch")
        self.assertFalse(next(g for g in uneven["gaps"] if g["step"] == "int1.run")["same_on_both_sides"])
        # 一边没有 Lean：原因代码不同，同样是不一致
        no_lean = self.world("d", lean=False).report("r", role="rerunner")
        self.assertEqual(compare.compare_reports(self.world("e").report("r"), no_lean)["verdict"], "mismatch")

    def test_binary_digests_are_informational_unless_the_same_binaries_are_claimed(self) -> None:
        a, b = self.pair(tweak={"binary_bytes": b"another-build:"})
        loose = compare.compare_reports(a, b)
        self.assertEqual((loose["verdict"], len(loose["build_dependent"]["differences"]), loose["build_dependent"]["compared"]), ("match", 3, False))
        strict = compare.compare_reports(a, b, same_binaries=True)
        self.assertEqual(strict["verdict"], "mismatch")
        self.assertIn("build_dependent.binaries.PM_ATLAS_BIN.sha256", {m["path"] for m in strict["mismatches"]})

    def test_different_commits_or_dirty_trees_do_not_align(self) -> None:
        a, b = self.pair(dirty=True)
        paths = {m["path"] for m in compare.compare_reports(a, b)["mismatches"]}
        self.assertIn("git.dirty", paths)

    def test_edited_or_foreign_documents_are_refused(self) -> None:
        a, b = self.pair()
        edited = copy.deepcopy(b)
        edited["deterministic"]["steps"][4]["status"] = "passed"
        edited["deterministic"]["totals"]["steps"]["passed"] = 99
        with self.assertRaises(AssemblyError):
            compare.compare_reports(a, edited)
        with self.assertRaises(AssemblyError):
            compare.compare_reports(a, {"schema": "something-else"})

    def test_flatten_aligns_lists_by_their_identifying_key(self) -> None:
        flat = compare.flatten({"steps": [{"id": "x", "v": 1}, {"id": "y", "v": [1, 2]}], "plain": [{"a": 1}], "empty": [], "none": {}})
        self.assertEqual(flat, {"steps[x].id": "x", "steps[x].v": 1, "steps[y].id": "y", "steps[y].v[0]": 1, "steps[y].v[1]": 2,
                                "plain[0].a": 1, "empty": [], "none": {}})

    def test_cli_exit_codes_for_match_mismatch_and_unusable_input(self) -> None:
        a, b = self.pair()
        c = self.world("c", tweak={"e1": {"total_cases": 22}}).report("r", role="rerunner")
        files = {}
        for name, doc in (("a", a), ("b", b), ("c", c)):
            files[name] = self.tmp / f"{name}.json"
            write_json(files[name], doc)
        (self.tmp / "junk.json").write_text("{not json", encoding="utf-8")
        out = self.tmp / "comparison.json"

        def run(*argv: str) -> tuple[int, str]:
            buffer, errors = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(errors):
                code = cli.main(list(argv))
            return code, buffer.getvalue() + errors.getvalue()

        code, text = run("compare", "--a", str(files["a"]), "--b", str(files["b"]), "--out", str(out))
        self.assertEqual(code, 0, text)
        self.assertIn("VERDICT match", text)
        self.assertEqual(load_json(out)["verdict"], "match")
        code, text = run("compare", "--a", str(files["a"]), "--b", str(files["c"]))
        self.assertEqual(code, 1, text)
        self.assertIn("steps[replay.real_atlas].outputs.total_cases", text)
        self.assertEqual(run("compare", "--a", str(files["a"]), "--b", str(self.tmp / "junk.json"))[0], 2)
        self.assertEqual(run("compare", "--a", str(files["a"]), "--b", str(self.tmp / "missing.json"))[0], 2)


class DecideTests(Base):
    DAY = "2027-01-15"

    def setUp(self) -> None:
        super().setUp()
        self.report = self.world("a").report("r")
        self.rerun = self.world("b").report("r", role="rerunner")
        self.comparison = compare.compare_reports(self.report, self.rerun)
        self.gates = load_json(PKG / "gates.json")
        for gate in self.gates["gates"].values():
            gate["status"] = "met"
        self.gates["snapshot"].update({"confirmed": True, "confirmed_on": self.DAY})

    def decisions(self, rep=None, gates=None, comparison="default", day=None) -> dict:
        got = decide.decide(rep or self.report, gates or self.gates, self.comparison if comparison == "default" else comparison, day or self.DAY)
        return got["sessions"]

    def codes(self, sessions: dict, name: str = "offline_single_round") -> set[str]:
        return {b["code"] for b in sessions[name]["blockers"]}

    def test_go_needs_everything_at_once(self) -> None:
        sessions = self.decisions()
        self.assertEqual({k: v["decision"] for k, v in sessions.items()},
                         {"offline_single_round": "go", "paid_three_arm": "go", "two_round": "go", "public_network": "go"})
        self.assertTrue(all(v["blockers"] == [] for v in sessions.values()))

    def test_shipped_gate_snapshot_is_dated_unconfirmed_and_blocks_every_session(self) -> None:
        shipped = load_json(PKG / "gates.json")
        self.assertEqual((shipped["snapshot"]["checked_on"], shipped["snapshot"]["confirmed"], shipped["snapshot"]["confirmed_on"]),
                         ("2026-12-23", False, None))
        self.assertEqual({g["status"] for g in shipped["gates"].values()}, {"not_met"})
        for name in ("issue36_independent_sealing", "issue40_budget", "issue37_recovery", "issue38_dual_identity_receipts"):
            self.assertTrue(shipped["gates"][name]["evidence"] and shipped["gates"][name]["missing"], name)
        self.assertEqual({k: v["required_gates"] for k, v in shipped["sessions"].items()}, {
            "offline_single_round": ["issue36_independent_sealing"],
            "paid_three_arm": ["issue36_independent_sealing", "issue40_budget"],
            "two_round": ["issue36_independent_sealing", "issue37_recovery"],
            "public_network": ["issue36_independent_sealing", "issue38_dual_identity_receipts"]})
        # 即使步骤全过、复跑一致，按这份快照四个场次也都是 no_go，并且写明是哪几条
        sessions = self.decisions(gates=shipped, day="2026-12-23")
        self.assertEqual({v["decision"] for v in sessions.values()}, {"no_go"})
        self.assertIn("gate_snapshot_unconfirmed", self.codes(sessions))
        self.assertIn("gate_not_met:issue40_budget", self.codes(sessions, "paid_three_arm"))
        self.assertNotIn("gate_not_met:issue40_budget", self.codes(sessions, "two_round"))
        self.assertIn("gate_not_met:independent_rerunner", self.codes(sessions, "public_network"))

    def test_each_session_is_blocked_by_its_own_gate(self) -> None:
        for gate, blocked in (("issue36_independent_sealing", {"offline_single_round", "paid_three_arm", "two_round", "public_network"}),
                              ("issue40_budget", {"paid_three_arm"}), ("issue37_recovery", {"two_round"}),
                              ("issue38_dual_identity_receipts", {"public_network"}),
                              ("int_modules_merged_same_sha", {"offline_single_round", "paid_three_arm", "two_round", "public_network"}),
                              ("independent_rerunner", {"offline_single_round", "paid_three_arm", "two_round", "public_network"})):
            with self.subTest(gate=gate):
                gates = copy.deepcopy(self.gates)
                gates["gates"][gate]["status"] = "not_met"
                sessions = self.decisions(gates=gates)
                self.assertEqual({k for k, v in sessions.items() if v["decision"] == "no_go"}, blocked)
                self.assertEqual({k for k, v in sessions.items() if v["decision"] == "go"}, set(sessions) - blocked)
                for name in blocked:
                    self.assertEqual(self.codes(sessions, name), {f"gate_not_met:{gate}"})

    def test_unconfirmed_or_stale_snapshot_is_never_go(self) -> None:
        gates = copy.deepcopy(self.gates)
        gates["snapshot"]["confirmed"] = False
        self.assertEqual({v["decision"] for v in self.decisions(gates=gates).values()}, {"conditional"})
        self.assertEqual(self.codes(self.decisions(gates=gates)), {"gate_snapshot_unconfirmed"})
        for confirmed_on, day in (("2027-01-14", "2027-01-15"), ("2027-01-16", "2027-01-15")):  # 昨天确认的；日期在未来的
            gates = copy.deepcopy(self.gates)
            gates["snapshot"]["confirmed_on"] = confirmed_on
            self.assertEqual(self.codes(self.decisions(gates=gates, day=day)), {"gate_snapshot_stale"}, confirmed_on)
        gates = copy.deepcopy(self.gates)
        gates["snapshot"].update({"confirmed_on": "2027-01-14", "max_age_days": 1})
        self.assertEqual(self.decisions(gates=gates)["two_round"]["decision"], "go")
        gates["snapshot"]["confirmed_on"] = None
        with self.assertRaises(AssemblyError):
            self.decisions(gates=gates)

    def test_no_or_unusable_rerun_comparison_is_never_go(self) -> None:
        self.assertEqual(self.codes(self.decisions(comparison=None)), {"no_independent_rerun_comparison"})
        self.assertEqual(self.decisions(comparison=None)["paid_three_arm"]["decision"], "conditional")
        same_role = compare.compare_reports(self.report, self.report)
        self.assertEqual(self.codes(self.decisions(comparison=same_role)), {"rerun_not_an_independent_pair"})
        other = self.world("c", tweak={"e1": {"total_cases": 22}}).report("r")
        foreign = compare.compare_reports(other, self.rerun)
        self.assertEqual(self.codes(self.decisions(comparison=foreign)), {"rerun_comparison_for_other_report", "rerun_comparison_mismatch"})
        mismatch = compare.compare_reports(self.report, self.world("d", tweak={"e1": {"total_cases": 22}}).report("r", role="rerunner"))
        sessions = self.decisions(comparison=mismatch)
        self.assertEqual((sessions["two_round"]["decision"], self.codes(sessions)), ("no_go", {"rerun_comparison_mismatch"}))
        forged = dict(self.comparison, verdict="match", mismatches=[], gaps=[{"step": "x"}])
        with self.assertRaises(AssemblyError):
            self.decisions(comparison=forged)

    def test_steps_that_failed_or_did_not_run_block_with_their_reason(self) -> None:
        absent = self.world("c", modules=False).report("r")
        matching = compare.compare_reports(absent, self.world("d", modules=False).report("r", role="rerunner"))
        sessions = self.decisions(rep=absent, comparison=matching)
        self.assertEqual({v["decision"] for v in sessions.values()}, {"conditional"})
        codes = self.codes(sessions)
        self.assertIn("step_not_available:int1.run", codes)
        self.assertIn("step_skipped:tests.gated", codes)
        self.assertIn("matrix_row_not_available:int2:test_positive", codes)
        self.assertIn("rerun_comparison_has_gaps", codes)
        detail = next(b["detail"] for b in sessions["two_round"]["blockers"] if b["code"] == "step_not_available:int2.freeze")
        self.assertIn("module_not_on_this_sha:research.ranked_replay", detail)
        failed = self.world("e", tweak={"e1": {"total_cases": 22}}).report("r")
        sessions = self.decisions(rep=failed, comparison=compare.compare_reports(failed, self.world("f", tweak={"e1": {"total_cases": 22}}).report("r", role="rerunner")))
        self.assertEqual(sessions["offline_single_round"]["decision"], "no_go")
        self.assertIn("step_failed:replay.real_atlas", self.codes(sessions))

    def test_a_promoted_false_case_or_unscored_positive_is_no_go_and_names_the_module(self) -> None:
        tweak = {"int1_rows": {"hb-omit-a": ("omit_premise", "accepted", "e1_full_reconstruction")}}
        bad = self.world("c", tweak=tweak).report("r")
        comparison = compare.compare_reports(bad, self.world("d", tweak=tweak).report("r", role="rerunner"))
        sessions = self.decisions(rep=bad, comparison=comparison)
        self.assertEqual({v["decision"] for v in sessions.values()}, {"no_go"})
        blocker = next(b for b in sessions["public_network"]["blockers"] if b["code"] == "matrix_row_deviates:int1:hb-omit-a")
        self.assertEqual(blocker["class"], "negative")
        self.assertIn("false_case_promoted", blocker["detail"])
        self.assertIn(catalog.RESPONSIBLE["int1"], blocker["detail"])

    def test_partial_dirty_rerunner_or_nested_reports_cannot_carry_a_decision(self) -> None:
        def only_codes(rep: dict) -> set[str]:
            return {c for c in self.codes(self.decisions(rep=rep, comparison=None)) if not c.startswith(("step_", "matrix_row_"))}

        partial = self.world("c").report("r", only=["atlas.index"])
        self.assertEqual(only_codes(partial), {"partial_run", "no_independent_rerun_comparison"})
        dirty = self.world("d", dirty=True).report("r")
        self.assertEqual(only_codes(dirty), {"worktree_dirty", "no_independent_rerun_comparison"})
        self.assertEqual(only_codes(self.rerun), {"report_not_from_assembler", "no_independent_rerun_comparison"})
        nested = self.world("e").report("r", nested=True)
        self.assertEqual(only_codes(nested), {"nested_run", "no_independent_rerun_comparison"})
        skips = self.world("f", tweak={"unittest": (0, "", "test_c (test_new.T.test_c) ... skipped 'x'\n\nRan 1 test in 0.1s\n\nOK (skipped=1)\n")}).report("r")
        self.assertIn("uncatalogued_skip:test_new.T.test_c", self.codes(self.decisions(rep=skips, comparison=None)))

    def test_never_go_with_any_single_gap(self) -> None:
        """逐个破坏 go 所需的条件：每破坏一个，受影响的场次都不再是 go。"""
        mutations = {
            "gate": lambda r, g, c: g["gates"]["issue36_independent_sealing"].update(status="not_met"),
            "unconfirmed": lambda r, g, c: g["snapshot"].update(confirmed=False),
            "stale": lambda r, g, c: g["snapshot"].update(confirmed_on="2026-12-23"),
        }
        for name, mutate in mutations.items():
            with self.subTest(mutation=name):
                rep, gates, comparison = copy.deepcopy((self.report, self.gates, self.comparison))
                mutate(rep, gates, comparison)
                self.assertNotIn("go", {v["decision"] for v in self.decisions(rep=rep, gates=gates, comparison=comparison).values()})
        for kwargs in ({"binaries": False}, {"lean": False}, {"modules": False}, {"dirty": True},
                       {"tweak": {"drop_candidate": True}}, {"tweak": {"unpinned_score_accepted": True}}):
            with self.subTest(world=kwargs):
                rep = self.world(f"m{len(list(self.tmp.iterdir()))}", **kwargs).report("r")
                self.assertNotIn("go", {v["decision"] for v in self.decisions(rep=rep, comparison=None).values()})

    def test_bad_gates_documents_and_edited_reports_are_refused(self) -> None:
        with self.assertRaises(AssemblyError):
            self.decisions(gates={"schema": "x"})
        gates = copy.deepcopy(self.gates)
        gates["gates"]["issue40_budget"]["status"] = "partial"
        with self.assertRaises(AssemblyError):
            self.decisions(gates=gates)
        gates = copy.deepcopy(self.gates)
        gates["sessions"]["two_round"]["required_gates"].append("undefined_gate")
        with self.assertRaises(AssemblyError):
            self.decisions(gates=gates)
        edited = copy.deepcopy(self.report)
        edited["deterministic"]["git"]["dirty"] = True
        with self.assertRaises(AssemblyError):
            self.decisions(rep=edited)
        with self.assertRaises(AssemblyError):
            self.decisions(day="15/01/2027")

    def test_decision_document_and_markdown_state_scope_and_list_every_blocker(self) -> None:
        shipped = load_json(PKG / "gates.json")
        got = decide.decide(self.report, shipped, None, "2026-12-24")
        body = {k: v for k, v in got.items() if k != "decision_sha256"}
        self.assertEqual(digest(body), got["decision_sha256"])
        self.assertEqual(got, decide.decide(self.report, shipped, None, "2026-12-24"))
        text = decide.render_markdown(got)
        for phrase in ("不是授权", "不启动付费调用", "离线单轮", "付费三组", "两轮", "公网", "**no_go**", "未经人工确认", "gate_not_met:issue38_dual_identity_receipts"):
            self.assertIn(phrase, text)
        for session in got["sessions"].values():
            self.assertEqual(sum(session["blocker_counts"].values()), len(session["blockers"]))

    def test_cli_decide_writes_json_and_markdown(self) -> None:
        write_json(self.tmp / "report.json", self.report)
        write_json(self.tmp / "comparison.json", self.comparison)
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.main(["decide", "--report", str(self.tmp / "report.json"), "--gates", str(PKG / "gates.json"),
                             "--comparison", str(self.tmp / "comparison.json"), "--decision-date", "2026-12-24", "--out-dir", str(self.tmp / "d")])
        self.assertEqual(code, 0)
        self.assertEqual({v["decision"] for v in load_json(self.tmp / "d" / "decision.json")["sessions"].values()}, {"no_go"})
        self.assertIn("no_go", (self.tmp / "d" / "decision.md").read_text(encoding="utf-8"))
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            code = cli.main(["decide", "--report", str(self.tmp / "comparison.json"), "--gates", str(PKG / "gates.json"), "--decision-date", "2026-12-24"])
        self.assertEqual(code, 2)


class CliAndProbeTests(Base):
    def test_list_prints_the_26_steps_without_running_anything(self) -> None:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            self.assertEqual(cli.main(["list"]), 0)
        lines = [line for line in buffer.getvalue().splitlines() if line[:3].strip().rstrip(".").isdigit()]
        self.assertEqual(len(lines), 26)
        self.assertIn("{python} -B -m research.ranked_replay freeze", buffer.getvalue())

    def test_run_refuses_a_non_empty_output_directory(self) -> None:
        (self.tmp / "keep.txt").write_text("x", encoding="utf-8")
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            self.assertEqual(cli.main(["run", "--out-dir", str(self.tmp)]), 2)
        self.assertIn("new or empty", errors.getvalue())

    def test_real_dry_run_step_through_the_cli_is_reproducible(self) -> None:
        """真实子进程（纯 Python，CI 可跑）：只选 runner-v1 干跑一步，跑两次，确定性段相同且不含本机路径。"""
        digests = []
        for name in ("one", "two"):
            out = self.tmp / name
            done = subprocess.run([sys.executable, "-m", "research.assembly.cli", "run", "--out-dir", str(out),
                                   "--only", "selfcheck.runner_dry_run", "--role", "rerunner"],
                                  cwd=REPO_ROOT, capture_output=True, encoding="utf-8", timeout=300)
            self.assertIn(done.returncode, (1, 3), done.stderr)
            rep = load_json(out / "assembly-report.json")
            # 没有失败，但其余步骤未执行：3。不在 Git 检出里（例如源码包）时 env.capture 如实报 failed：1。
            self.assertEqual(done.returncode, 3 if rep["deterministic"]["git"]["head_sha"] else 1, done.stderr)
            dry = self.step(rep, "selfcheck.runner_dry_run")
            self.assertEqual((dry["status"], dry["exit_code"], dry["outputs"]["verdict"], dry["outputs"]["ok"]), ("passed", 0, "not_run", False))
            self.assertEqual(rep["role"], "rerunner")
            self.assertEqual(rep["deterministic"]["redactions"], [])
            self.assertNotIn(str(self.tmp), json.dumps(rep["deterministic"], ensure_ascii=False))
            self.assertTrue((out / "assembly-report.md").read_text(encoding="utf-8").startswith("# INT-4 总装报告（rerunner）"))
            self.assertTrue((out / "logs" / "02-selfcheck.runner_dry_run.stdout.txt").is_file())
            env = self.step(rep, "env.capture")
            self.assertEqual(env["status"], "passed" if rep["deterministic"]["git"]["head_sha"] else "failed")
            self.assertTrue(rep["deterministic"]["source"]["slot"]["sources_ok"])
            self.assertEqual(rep["deterministic"]["source"]["frozen_candidates"]["candidates_sha256"],
                             catalog.EXPECT_FROZEN_CANDIDATES["candidates_sha256"])
            digests.append(rep["deterministic_sha256"])
        self.assertEqual(digests[0], digests[1])

    def test_probe_reports_each_test_by_id_with_unittest_own_outcome(self) -> None:
        tests_dir = self.tmp / "probe_tests"
        tests_dir.mkdir()
        (tests_dir / "test_probe_sample_int4.py").write_text(
            "import unittest\n\n"
            "class T(unittest.TestCase):\n"
            "    def test_ok(self):\n        print('noise on stdout')\n"
            "    def test_skip(self):\n        self.skipTest('PM_ATLAS_BIN 未设置：示例')\n"
            "    def test_fail(self):\n        self.assertEqual(1, 2)\n"
            "    def test_error(self):\n        raise FileNotFoundError('pm-atlas binary not found; build it or set PM_ATLAS_BIN')\n"
            "    def test_sub(self):\n        for i in (0, 1):\n            with self.subTest(i=i):\n                self.assertEqual(i, 0)\n\n"
            "@unittest.skipIf(True, 'Lean 槽位不可用：示例')\n"
            "class Gated(unittest.TestCase):\n"
            "    def test_a(self):\n        pass\n"
            "    def test_b(self):\n        pass\n", encoding="utf-8")
        out = self.tmp / "probe.json"
        done = subprocess.run([sys.executable, "-m", "research.assembly.unittest_probe", "--start-dir", str(tests_dir), "--json-out", str(out),
                               "test_probe_sample_int4.T.test_ok", "test_probe_sample_int4.T.test_skip", "test_probe_sample_int4.T.test_fail",
                               "test_probe_sample_int4.T.test_error", "test_probe_sample_int4.T.test_sub", "test_probe_sample_int4.Gated",
                               "test_probe_sample_int4.T.test_missing", "test_no_such_module_int4.T.test_x"],
                              cwd=REPO_ROOT, capture_output=True, encoding="utf-8", timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        got = {t["id"]: (t["outcome"], t["requested"]) for t in load_json(out)["tests"]}
        self.assertEqual({k: v[0] for k, v in got.items()}, {
            "test_probe_sample_int4.T.test_ok": "ok", "test_probe_sample_int4.T.test_skip": "skipped",
            "test_probe_sample_int4.T.test_fail": "failure", "test_probe_sample_int4.T.test_error": "error",
            "test_probe_sample_int4.T.test_sub": "failure", "test_probe_sample_int4.Gated.test_a": "skipped",
            "test_probe_sample_int4.Gated.test_b": "skipped", "test_probe_sample_int4.T.test_missing": "not_found",
            "test_no_such_module_int4.T.test_x": "not_found"})
        self.assertEqual(got["test_probe_sample_int4.Gated.test_a"][1], "test_probe_sample_int4.Gated")
        messages = {t["id"]: t["message"] for t in load_json(out)["tests"]}
        self.assertEqual(messages["test_probe_sample_int4.T.test_skip"], "PM_ATLAS_BIN 未设置：示例")
        self.assertIn("pm-atlas binary not found", messages["test_probe_sample_int4.T.test_error"])
        self.assertEqual(steps.classify_test({"outcome": "skipped", "message": messages["test_probe_sample_int4.Gated.test_b"]}, {}),
                         ("skipped", "lean_unavailable"))

    def test_package_has_no_network_sleep_or_scoring_code(self) -> None:
        """本单只编排与比较：不联网、不 sleep、不自带判分或排序。"""
        import ast

        banned_imports = {"socket", "urllib", "http", "requests", "ssl", "ftplib", "smtplib", "asyncio", "random", "secrets", "getpass"}
        for path in sorted(PKG.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name.split(".")[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                    names = [node.module.split(".")[0]]
                self.assertFalse(banned_imports & set(names), f"{path.name}: {names}")
                if isinstance(node, ast.Attribute) and node.attr == "sleep":
                    self.fail(f"{path.name} calls sleep")
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    module = getattr(node, "module", "") or ""
                    for banned in ("reconstruction", "blindlib", "ranked_replay", "multi_premise", "blind_three_arm", "amplifier"):
                        self.assertNotIn(banned, module, f"{path.name} imports {module}")  # 各模块只经命令行调用，不在进程内复用其判定


# ---------------------------------------------------------------- 真实命令（按条件跳过）


def _atlas_bin() -> str | None:
    value = os.environ.get("PM_ATLAS_BIN")
    return value if value and Path(value).is_file() else None


LEAN_OK, LEAN_MESSAGE = steps.default_lean_probe()


def _research_dirty() -> bool:
    done = subprocess.run(["git", "status", "--porcelain", "--", "research"], cwd=REPO_ROOT, capture_output=True, encoding="utf-8")
    return done.returncode != 0 or bool(done.stdout.strip())


class RealStepTests(Base):
    """对真实命令跑选定步骤。假进程测不到的东西在这里核对：真实输出的字段名、退出码约定与固定值。"""

    def run_steps(self, *only: str) -> dict:
        out = self.tmp / "out"
        done = subprocess.run([sys.executable, "-m", "research.assembly.cli", "run", "--out-dir", str(out), "--only", *only],
                              cwd=REPO_ROOT, capture_output=True, encoding="utf-8", timeout=1500)
        self.assertIn(done.returncode, (0, 1, 3), done.stderr)
        rep = load_json(out / "assembly-report.json")
        self.assertEqual(rep["deterministic"]["redactions"], [])
        return rep

    def need(self, *, atlas: bool = False, lean: bool = False, module: str | None = None) -> None:
        if module and not steps.default_module_available(module):
            self.skipTest(f"module_not_on_this_sha:{module}：对应模块尚未合入，本用例合入后才会执行")
        if atlas and not _atlas_bin():
            self.skipTest("binary_missing:PM_ATLAS_BIN：未设置或文件不存在，真实 pm-atlas 步骤未运行")
        if lean and not LEAN_OK:
            self.skipTest(f"lean_unavailable：没有槽位 Lean，{LEAN_MESSAGE}")
        if lean and sys.version_info < (3, 10):
            self.skipTest("python_too_old：仓内 relation_evidence 命令行用到 Python 3.10 才有的参数，本解释器上这一步会如实报 failed")

    def test_real_pm_atlas_index_graph_and_23_case_115_candidate_replay(self) -> None:
        self.need(atlas=True)
        rep = self.run_steps("atlas.index", "atlas.graph", "replay.real_atlas")
        for step_id in ("atlas.index", "atlas.graph", "replay.real_atlas"):
            got = self.assert_step(rep, step_id, "passed")
            self.assertTrue(got["expectations"] and all(e["ok"] for e in got["expectations"]), step_id)
        e1 = self.step(rep, "replay.real_atlas")["outputs"]
        self.assertEqual((e1["total_cases"], e1["bridge_candidates_total"], e1["bridge_candidates_blocked"], e1["measurement_status"]),
                         (23, 115, 115, "not_measured"))
        self.assertIsNone(e1["reconstruction_rate_top1"])
        self.assertEqual(self.step(rep, "atlas.graph")["outputs"]["graph_sha256"][:8], "661b3cfe")
        self.assertEqual(e1["graph_sha256"][:8], "cfd32dce")

    def test_real_candidate_export_matches_the_frozen_set(self) -> None:
        self.need(atlas=True)
        if _research_dirty():
            self.skipTest("checkout_dirty:research：research/ 有未提交改动，export_candidates 拒绝运行")
        rep = self.run_steps("atlas.index", "candidates.compare")
        got = self.assert_step(rep, "candidates.compare", "passed")["outputs"]
        self.assertTrue(got["identical_to_frozen"])
        self.assertEqual((got["common_sample"]["cases"], got["common_sample"]["candidates"]), (23, 115))
        self.assertEqual(got["frozen"]["candidates_sha256"], catalog.EXPECT_FROZEN_CANDIDATES["candidates_sha256"])

    def test_real_relation_evidence_k3_supplies_five_matrix_rows(self) -> None:
        self.need(lean=True)
        rep = self.run_steps("relation_evidence.k3", "matrix.public_cases")
        self.assert_step(rep, "relation_evidence.k3", "passed")
        rows = {r["row"]: r["outcome"] for r in self.step(rep, "matrix.public_cases")["outputs"]["rows"] if r["row"].startswith("re:")}
        self.assertEqual(rows, {"re:k3-after-evidence": "as_expected", "re:k3-premise-deleted": "as_expected", "re:k3-goal-as-evidence": "as_expected",
                                "re:k3-before-evidence": "as_expected", "re:k3-wrong-slot": "as_expected"})

    def test_real_int1_candidate_chain(self) -> None:
        self.need(module=catalog.INT1, atlas=True, lean=True)
        rep = self.run_steps("atlas.index", "int1.run", "int1.atlas_check", "int1.recheck", "int1.export_inputs", "int1.score_replay",
                             "chain.candidate", "matrix.public_cases")
        for step_id in ("int1.run", "int1.atlas_check", "int1.recheck", "int1.export_inputs", "int1.score_replay", "chain.candidate"):
            self.assert_step(rep, step_id, "passed")
        chain = self.step(rep, "chain.candidate")["outputs"]
        self.assertEqual((chain["candidate_id"], len(chain["hops"]), all(h["ok"] for h in chain["hops"])), ("hb-full", 6, True))
        rows = {r["row"]: r["outcome"] for r in self.step(rep, "matrix.public_cases")["outputs"]["rows"] if r["row"].startswith("int1:")}
        self.assertEqual(set(rows.values()), {"as_expected"})
        self.assertEqual(len(rows), 7)

    def test_real_int2_freeze_before_score(self) -> None:
        self.need(module=catalog.INT2)
        rep = self.run_steps("int2.prepare", "int2.freeze", "int2.score_without_freeze_pin", "int2.score", "int2.verify")
        for step_id in ("int2.prepare", "int2.freeze", "int2.score_without_freeze_pin", "int2.score", "int2.verify"):
            self.assert_step(rep, step_id, "passed")
        frozen = self.step(rep, "int2.freeze")["outputs"]["printed_sha256"]
        self.assertEqual(self.step(rep, "int2.score")["outputs"]["pins"]["frozen_sha256"], frozen)
        self.assertEqual(self.step(rep, "int2.score_without_freeze_pin")["outputs"], {"refused": True, "report_written": False})
        self.assertEqual(self.step(rep, "int2.score")["outputs"]["primary"]["denominator"], 3)

    def test_real_int3_run_and_custody_verify(self) -> None:
        self.need(module=catalog.INT3)
        rep = self.run_steps("int3.run", "int3.verify_custody")
        self.assert_step(rep, "int3.run", "passed")
        self.assert_step(rep, "int3.verify_custody", "passed")
        self.assertEqual(self.step(rep, "int3.run")["outputs"]["status"], "synthetic_offline_only")


if __name__ == "__main__":
    unittest.main()

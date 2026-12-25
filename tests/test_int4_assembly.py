"""INT-4（#62）总装工具的测试。

前半部分是纯 Python：用假进程代替真实命令（按命令行形状写出与真实工具同形的输出），
在没有二进制、Lean 和 INT-1/2/3 模块的 CI 上也能把全流程、对齐与判定逻辑跑一遍。
这些用例验证的是总装工具自己的行为，假进程给出的数字不代表任何真实结果。

`RealStepTests` 调用真实命令，按条件跳过，跳过原因以原因代码开头：
缺 pm-atlas（binary_missing:PM_ATLAS_BIN）、缺槽位 Lean（lean_unavailable）、
模块不在本 SHA（module_not_on_this_sha:<模块>）、research/ 有未提交改动（checkout_dirty:research）、
解释器低于 3.10（python_too_old：要调用 relation_evidence 或 INT-2 命令行的用例，这些命令在 3.9 上跑不起来）。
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
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
from research.assembly import catalog, cli, compare, decide, gate_scan, report, steps, unittest_probe  # noqa: E402
from research.assembly.common import (  # noqa: E402
    DEFAULT_GIT_BASE, FROZEN_CANDIDATES, NESTED_ENV, REDACTED, AssemblyError, Completed, digest, host_needles, load_json,
    needle_pattern, reason_text, scrub, write_json,
)

PKG = REPO_ROOT / "research" / "assembly"
HEAD = "a" * 40
# 假进程的 INT-2 默认打印清单钉住的三个摘要（K、F、报告摘要）；要造“值变了”的情形，用 tweak["int2_digests"] 换掉。
K, F, R = (catalog.INT2_PINNED[name] for name in ("key_sha256", "frozen_sha256", "report_sha256"))
INT_TEST_MODULES = {"test_int1_multi_premise": catalog.INT1, "test_ranked_replay": catalog.INT2, "test_int3_blind_three_arm": catalog.INT3}
INT3_OTHER_LABEL = "research.ranked_replay.freeze+local_mirror"  # 不是钉住的那个标签（INT-3 删掉本地镜像之前报的就是它）
INT3_DRIFT = {"error": "int2_interface_drift: research.ranked_replay.freeze cannot be imported (ModuleNotFoundError); this adapter is pinned to 8e16c9b",
              "error_code": "int2_interface_drift", "ok": False}  # INT-3 调不到 INT-2 的 freeze 时两条命令的输出，退出码 3
INT3_SKIPPED = [{"check": "public_release_ok", "reason": "custody_only_scope_does_not_read_public_or_arms"},
                {"check": "arms_layout_ok", "reason": "custody_only_scope_does_not_read_public_or_arms"}]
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
REFUSAL = "Traceback (most recent call last):\n  ...\nValueError: changed freeze or custodian key\n"
# FakeWorld 的 INT-1 自报的三条：两条未过项、一条没有全过的验收项。判定按条数不设上限，报几条就挡几条。
# 验收项的编号带条目内容的摘要：同一位置、同一状态而文字不同的条目，编号不同。
INT1_ACCEPTANCE_ITEM = {"item": "x", "status": "partial"}
INT1_UNMET_IDS = ["int1:unmet:pair_49_does_not_close", "int1:unmet:fixed_source_recheck_not_fully_executed",
                  "int1:issue_acceptance:1:partial:" + digest(INT1_ACCEPTANCE_ITEM)[:16]]
INT1_UNEXECUTED = [{"id": "atlas_entries_binding", "status": "not_run", "reason": "pm-atlas re-index not supplied"},
                   {"id": "upstream_recheck_from_source", "status": "not_available", "reason": "PR #58 未合入 dev"}]
# 回执不是整体通过时判定另记的一项（不在报告的 totals 里，由 `decide` 从第 14 步转录的回执状态读出）。
# 编号带回执摘要、状态与逐项读到的未过子项的摘要；这里按 FakeWorld 默认回执的内容独立算一遍。
INT1_RECEIPT_ITEM_ID = "int1:recheck_receipt:required_checks_passed:" + digest({
    "receipt_sha256": RECEIPTS["source_recheck_sha256"], "receipt_status": "required_checks_passed",
    "not_passed": [{"check": "atlas_entries_binding", "status": "not_run", "reason": "pm-atlas re-index not supplied"},
                   {"check": "upstream_recheck_from_source", "status": "not_available", "reason": "PR #58 未合入 dev"}],
    "unreadable": []})[:16]
INT1_BLOCKING_IDS = INT1_UNMET_IDS + [INT1_RECEIPT_ITEM_ID]  # 判定按这个顺序列出：模块自报的在前，回执那一项在后
INT3_ENV_RECORDS = ("environment/freeze.json", "environment/score.json", "environment/verify.json")


def fake_receipt() -> dict:
    """与 INT-1 的固定源复核回执同形：必过项全过，另有两个附加项没有执行，所以状态不是 `passed`。"""
    required = list(catalog.INT1_REQUIRED_CHECKS)
    return {"receipt_sha256": RECEIPTS["source_recheck_sha256"], "record_sha256": RECEIPTS["semantic_record_sha256"],
            "status": "required_checks_passed", "required_checks": list(required), "executed_checks": list(required),
            "unexecuted_checks": copy.deepcopy(INT1_UNEXECUTED), "not_applicable_checks": [],
            "checks": [{"id": c, "status": "passed", "detail": f"{c} ok"} for c in required],
            "atlas_entries_binding": {"status": "not_run", "detail": "pm-atlas re-index not supplied"},
            "upstream_recheck_from_source": {"status": "not_available", "reason": "PR #58 未合入 dev"},
            "kernel_independence": "independent_of_record"}


class FakeWorld:
    """假进程。只模仿各命令的输出形状与退出码约定，不含任何判定逻辑。

    `tweak["after"]` 是 {命令行片段: 钩子}：命中的命令在替身跑完之后交给钩子改退出码或输出，用来造失败。
    片段里用 " && " 隔开的各部分都要出现在命令行里。
    """

    instances = 0

    def __init__(self, tmp: Path, *, binaries: bool = True, lean: bool = True, modules: bool = True, dirty: bool = False,
                 symlinks: bool = True, python: tuple = (3, 13), tweak: dict | None = None, tests: dict | None = None) -> None:
        self.tmp, self.lean, self.modules, self.dirty = tmp, lean, modules, dirty  # modules：真假，或在本 SHA 上的模块名集合
        self.symlinks, self.python = symlinks, python
        self.tweak = tweak or {}
        self.calls: list[list[str]] = []
        FakeWorld.instances += 1
        self.clock = 1000 * FakeWorld.instances  # 每个替身的耗时序列不同：两次运行的本机段不会相同
        self.status_calls = 0
        self.env = {"PATH": os.environ.get("PATH", "")}
        if binaries:
            for name, file in (("PM_ATLAS_BIN", "pm-atlas"), ("PM_MATH_CORE_BIN", "pm-math-core"), ("PM_PARITY_LAB_BIN", "pm-parity-lab")):
                path = tmp / "bin" / file
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(self.tweak.get("binary_bytes", b"fake-binary:") + file.encode())
                self.env[name] = str(path)
        self.gates = {t["id"]: t["gate"] for t in load_json(PKG / "gated_tests.json")["tests"]}
        # 门控清单完整性扫描读的测试目录：一棵合成的树（{文件名: 源码}），默认是空的。假世界不读仓库里别人的测试文件，
        # 所以这里的结论不随 tests/ 下别的文件变化；真实的树只在总装运行和 `check-catalogue` 里扫描。
        self.tests_dir = tmp / "tests-tree"
        self.tests_dir.mkdir()
        for name, source in (tests or {}).items():
            (self.tests_dir / name).write_text(source, encoding="utf-8")

    def has(self, module: str) -> bool:
        return self.modules if isinstance(self.modules, bool) else module in self.modules

    def context(self, out_dir: Path, *, only: list[str] | None = None, nested: bool = False,
                git_base: str = DEFAULT_GIT_BASE) -> steps.Context:
        env = dict(self.env)
        if nested:
            env[NESTED_ENV] = "1"
        return steps.Context(repo_root=REPO_ROOT, out_dir=out_dir, env=env, only=only, runner=self.run, git_base=git_base,
                             module_available=self.has,
                             lean_probe=lambda: (self.lean, "" if self.lean else f"elan not found under {self.tmp}"),
                             symlink_probe=lambda directory: self.symlinks, python_version=self.python, tests_dir=self.tests_dir)

    def report(self, name: str, *, role: str = "assembler", only: list[str] | None = None, nested: bool = False,
               git_base: str = DEFAULT_GIT_BASE) -> dict:
        out = self.tmp / name
        out.mkdir()
        return report.run_all(self.context(out, only=only, nested=nested, git_base=git_base), role=role)

    # 以下是各命令的替身 -------------------------------------------------------------

    def run(self, argv: list[str], *, cwd: Path, env: dict, timeout: float) -> Completed:
        self.calls.append(argv)
        self.clock += 7 + len(self.calls)  # 每次调用耗时不同：耗时不得进入确定性段
        code, out, err = self._dispatch(argv)
        for marker, hook in self.tweak.get("after", {}).items():
            if all(part in " ".join(argv) for part in marker.split(" && ")):
                code, out, err = hook(argv, code, out, err)
        return Completed(code, out, err + f"\n[fake] ran in {cwd} writing under {self.tmp}\n", self.clock, None)

    def _dispatch(self, a: list[str]) -> tuple[int, str, str]:
        def opt(name: str) -> Path:
            return Path(a[a.index(name) + 1])

        if a[1:] == ["-c", steps.IMPORT_PROBE]:  # 子进程会从哪些目录导入 research：默认只有本检出
            if "import_probe" in self.tweak:
                return self.tweak["import_probe"]
            return 0, json.dumps({"research": self.tweak.get("research_locations", [str(REPO_ROOT / "research")])}) + "\n", ""
        if a[0] == "git":
            if a[1:3] == ["rev-parse", "HEAD"]:
                return 0, self.tweak.get("head", HEAD) + "\n", ""
            if a[1] == "rev-parse":  # 基线引用解析成的提交；默认就是 HEAD，即“HEAD 正是 origin/dev”
                assert a[2:4] == ["--verify", "--quiet"] and a[4].endswith("^{commit}"), a
                base = self.tweak.get("base_sha", HEAD)
                return (0, base + "\n", "") if base else (1, "", "")
            if a[1] == "merge-base":
                assert a[2:4] == ["--is-ancestor", "HEAD"], a
                return (0 if self.tweak.get("head_on_base", True) else 1), "", ""
            assert a[1:3] == ["status", "--porcelain"], a
            if len(a) == 3:
                self.status_calls += 1
            late = self.tweak.get("dirty_at_end") and self.status_calls >= 2
            return 0, " M research/assembly/steps.py\n" if self.dirty or late else "", ""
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
            if self.tweak.get("real_probe"):  # 真的起探针（当前解释器），对着这个假世界的合成测试树跑
                done = subprocess.run([sys.executable, "-m", "research.assembly.unittest_probe", "--start-dir", str(self.tests_dir),
                                       "--json-out", str(opt("--json-out")), *ids], cwd=REPO_ROOT, capture_output=True, encoding="utf-8",
                                      timeout=300)
                return done.returncode, done.stdout, done.stderr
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
        module, gates = test_id.split(".")[0], self.gates.get(test_id, "").split("+")
        if test_id in self.tweak.get("test_outcomes", {}):
            return {"requested": test_id, "id": test_id, **self.tweak["test_outcomes"][test_id]}
        if module in INT_TEST_MODULES and not self.has(INT_TEST_MODULES[module]):
            return {"requested": test_id, "id": test_id, "outcome": "not_found", "message": f"no test module {module}"}
        if module in catalog.INT2_DEPENDENT_TEST_MODULES and not self.has(catalog.INT2):  # INT-3 的测试文件导入时就要 INT-2
            return {"requested": test_id, "id": test_id, "outcome": "error", "message": f"ModuleNotFoundError: {catalog.INT2}"}
        if module in catalog.MODERN_PYTHON_TEST_MODULES and self.python < (3, 10):  # INT-2 的实现在 3.9 上一导入就报错
            return {"requested": test_id, "id": test_id, "outcome": "error", "message": "TypeError: zip() takes no keyword arguments"}
        if "lean" in gates and not self.lean:
            return {"requested": test_id, "id": test_id + ".test_x", "outcome": "skipped", "message": "Lean 槽位不可用：elan not found"}
        if "PM_ATLAS_BIN" in gates and "PM_ATLAS_BIN" not in self.env:
            if module == "test_m1_atlas_and_amplifier":
                return {"requested": test_id, "id": test_id, "outcome": "error",
                        "message": "FileNotFoundError: pm-atlas binary not found; build it or set PM_ATLAS_BIN"}
            return {"requested": test_id, "id": test_id, "outcome": "skipped", "message": "PM_ATLAS_BIN 未设置：需要 pm-atlas"}
        for gate in gates:
            if gate in ("PM_MATH_CORE_BIN", "PM_PARITY_LAB_BIN") and gate not in self.env:
                return {"requested": test_id, "id": test_id, "outcome": "skipped", "message": f"{gate} 未设置"}
        if "symlink" in gates and not self.symlinks:
            return {"requested": test_id, "id": test_id, "outcome": "skipped", "message": "symlink creation not permitted on this platform"}
        return {"requested": test_id, "id": test_id, "outcome": "ok", "message": ""}  # 静默门控的用例缺条件时也走到这里：照样报 ok

    def _int1(self, a: list[str], opt) -> tuple[int, str, str]:
        sub = a[a.index("research.multi_premise.cli") + 1]
        mode = "live_kernel" if self.lean else "committed_artifact"
        receipt = fake_receipt()
        if self.tweak.get("receipt_fully_executed"):  # 两个附加项也执行并通过：INT-1 的每条命令说的都是整体通过，也不再报那条未过项
            for name in catalog.INT1_ADDITIONAL_CHECKS:
                receipt[name] = {"status": "passed", "detail": f"{name} ok"}
            receipt.update(status="passed", executed_checks=receipt["executed_checks"] + list(catalog.INT1_ADDITIONAL_CHECKS), unexecuted_checks=[])
        score = {"candidate_id": "hb-full", "final_class": "accepted", "reason_codes": ["e1_full_reconstruction"],
                 "score_sha256": "5" * 64, "receipts": dict(RECEIPTS), "counts_as_search_success": False,
                 "recheck": {"present": True, "status": receipt["status"], "executed_checks": receipt["executed_checks"],
                             "unexecuted_checks": [{"id": u["id"], "status": u["status"]} for u in receipt["unexecuted_checks"]],
                             "not_applicable_checks": []}}

        def scope(describes: str) -> dict:
            """INT-1 各子命令输出里的 `fixed_source_recheck`：回执里列的范围，加上本次运行有没有用 pm-atlas 另外核对。"""
            atlas_ran = "PM_ATLAS_BIN" in self.env
            sha = catalog.ATLAS_ENTRIES_SHA256
            still = [u for u in receipt["unexecuted_checks"] if not (atlas_ran and u["id"] == "atlas_entries_binding")]
            return {"describes": describes, "receipt_sha256": receipt["receipt_sha256"], "receipt_status": receipt["status"],
                    "executed_in_receipt": receipt["executed_checks"], "unexecuted_in_receipt": receipt["unexecuted_checks"],
                    "not_applicable_in_receipt": [],
                    "atlas_entries_binding_this_run": {"expected_atlas_entries_sha256": sha, "error": None if atlas_ran else "pm-atlas not found",
                                                       "reindexed_atlas_entries_sha256": sha if atlas_ran else None,
                                                       "status": "passed" if atlas_ran else "not_run"},
                    "unexecuted_this_run": still, "every_check_executed_this_run": not still}

        if sub == "run":
            rows = dict(INT1_ROWS)
            rows.update(self.tweak.get("int1_rows", {}))
            live = True if self.lean else None
            write_json(opt("--out-dir") / "run-status.json", {
                "evidence_mode": mode, "bundle_sha256": "6" * 64, "report_sha256": "7" * 64, "bundle_matches_committed": live,
                "replay_matches_committed": live, "report_matches_committed": True, "calibration_checks_met": True,
                "candidates_scored": 100, "findings": {"pair_49_closes": False},
                "fixed_source_recheck": scope("public_sample_receipt"),
                "issue_acceptance": [dict(INT1_ACCEPTANCE_ITEM)],
                "unmet_items": ["pair_49_does_not_close"] + ([] if self.tweak.get("receipt_fully_executed")
                                                             else ["fixed_source_recheck_not_fully_executed"])})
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
            write_json(opt("--out"), receipt)
            return (0 if self.lean else 3), json.dumps({"kernel_card_source": mode, "receipt": receipt,
                                                        "fixed_source_recheck": scope("receipt_in_this_output")}), ""
        if sub == "export-inputs":
            write_json(opt("--out-dir") / "inputs-manifest.json", {
                "bundle_sha256": "6" * 64, "evidence_mode": "committed_artifact",
                "candidates": [{"candidate_id": "hb-full", "expected_final_class": "accepted", "expected_score_sha256": "5" * 64,
                                "score_arguments": ["--hidden", "hb-full/hidden.json"],
                                "recheck_receipt": "public_sample_receipt", "recheck_receipt_sha256": receipt["receipt_sha256"],
                                "expected_recheck_status": receipt["status"],
                                "expected_recheck_unexecuted_checks": score["recheck"]["unexecuted_checks"]}]})
            return 0, "{}", ""
        replayed = dict(score, score_sha256=self.tweak.get("replay_score_sha256", score["score_sha256"]))
        return 0, json.dumps(replayed), ""

    def _int2(self, a: list[str], opt) -> tuple[int, str, str]:
        sub = a[a.index("research.ranked_replay") + 1]
        printed = {"K": K, "F": F, "R": R, **self.tweak.get("int2_digests", {})}  # 这个假世界里 INT-2 给出的三个摘要
        if sub == "prepare":
            write_json(opt("--pack"), {"items": []})
            write_json(opt("--key"), {"answers": []})
            return 0, printed["K"] + "\n", ""
        if sub == "freeze":
            assert "--key" not in a, "freeze must not read the custodian key"
            write_json(opt("--frozen"), {"rows": []})
            return 0, printed["F"] + "\n", ""
        pinned = a[a.index("--expected-sha256") + 1] == printed["F"] and a[a.index("--key-sha256") + 1] == printed["K"]
        if not pinned and not self.tweak.get("unpinned_score_accepted"):
            return 1, "", REFUSAL
        if sub == "score":
            write_json(opt("--report"), {"primary": {}})
            summary = {"denominator": 3, "top_1_hits": 0, "top_k_hits": 1, "simple_hits": 3, "diagnostic_answer_selected_hits": 2,
                       "false_accepts": 0, "top_k_status": {"hit": 1, "zero_hit": 2}}
            return 0, json.dumps({"primary": summary, "repeats": summary}), ""
        return 0, f"verified {printed['R']}\n", ""

    def _int3(self, a: list[str]) -> tuple[int, str, str]:
        if not self.has(catalog.INT2):  # INT-3 直接调用 INT-2 的 freeze：INT-2 不在时两条命令都以 3 退出，什么都不写
            return 3, json.dumps(INT3_DRIFT), ""
        label = catalog.INT3_VALIDATOR
        if "run" in a:
            for rel in INT3_ENV_RECORDS:  # INT-3 各阶段写在运行目录里的环境记录：自报，不进任何摘要
                write_json(Path(a[a.index("--out-dir") + 1]) / rel, {
                    "schema": "pm-int3/environment-record/v1", "stage": Path(rel).stem, "int2_validator": label, "authenticated": False,
                    "in_any_digest": False, "int2_structural_check_calls": {"research_ranked_replay_freeze": 3}})
            return 0, json.dumps({"ok": True, "status": "synthetic_offline_only", "verify_ok": True, "matches_committed_sample": True,
                                  "release_sha256": "1" * 64, "arm_input_sha256": "2" * 64, "freeze_receipt_sha256": "3" * 64,
                                  "report_sha256": "4" * 64, "tree_sha256": "5" * 64, "file_count": 91, "integrity_issues": [],
                                  "verify_issues": [], "arms": {}, "elapsed_ms_stdout_only": self.clock,
                                  "verify_anchored": True, "verify_conclusion": "consistent_with_supplied_freeze_digest",
                                  "verify_anchor_origin": "same_process_one_command_run", "int2_pack_sha256": "6" * 64,
                                  "int2_frozen_sha256": {"A": "7" * 64, "B": "8" * 64, "C": "9" * 64},
                                  "environment_records": [{"path": rel, "written": True, "reason": None, "in_tree_sha256": False,
                                                           "older_record": "replaced_or_absent"} for rel in INT3_ENV_RECORDS],
                                  "int2_validator": label}), ""
        ok = a[a.index("--expected-freeze-sha256") + 1] == "3" * 64 and a[a.index("--expected-release-sha256") + 1] == "1" * 64
        state = "matched" if ok else "mismatch"
        return (0 if ok else 3), json.dumps({
            "ok": ok, "scope": "custodian_and_frozen_only", "checks": {}, "issues": [], "recomputed": {}, "anchored": ok,
            "conclusion": "consistent_with_supplied_freeze_digest" if ok else "inconsistent",
            "anchors": {"freeze_receipt_sha256": {"expected": "3" * 64, "state": state}, "release_sha256": {"expected": "1" * 64, "state": state}},
            "checks_executed": 11, "checks_skipped": INT3_SKIPPED, "int2_validator": label,
            "environment_record": {"path": "environment/verify_custody_only.json", "written": False, "reason": "no_write_requested",
                                   "in_tree_sha256": False, "older_record": "not_touched"}}), ""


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
    BINARIES = ("PM_ATLAS_BIN", "PM_MATH_CORE_BIN", "PM_PARITY_LAB_BIN")

    def test_silently_gated_tests_only_count_when_the_real_branch_could_run(self) -> None:
        """有些用例缺二进制或符号链接权限时不跳过，而是改走替身或提前返回；unittest 报 ok，工具不能跟着算通过。"""
        alias = "test_m2_audit_fixes.TestPR33ReviewFixes.test_out_path_conflicting_with_state_file_is_rejected"
        full_chain = "test_m3_cluster_and_flywheel.TestFullChain.test_full_chain"
        phase2 = "test_phase2_kits_and_ab.Phase2KitsAndAbTests.test_e6_handoff_dry_run_and_real_guard"
        everything = {t["id"]: t for t in self.step(self.world("all").report("r"), "tests.gated")["outputs"]["tests"]}
        self.assertEqual({everything[i]["status"] for i in (alias, full_chain, phase2)}, {"passed"})
        no_links = self.world("nolinks", symlinks=False).report("r")
        self.assertIs(no_links["deterministic"]["symlinks_permitted"], False)
        got = {t["id"]: t for t in self.assert_step(no_links, "tests.gated", "skipped", "tests_not_run:12")["outputs"]["tests"]}
        self.assertEqual(sum("symlink" in t["gate"].split("+") for t in got.values()), 11)  # 另有 1 条是静默门控
        self.assertEqual((got[alias]["unittest_outcome"], got[alias]["status"], got[alias]["reason_code"]),
                         ("ok", "not_available", "silent_gate_unmet:symlink"))
        self.assertIn("替身", got[alias]["reason"])
        one = no_links["deterministic"]["totals"]["issue62_inferred_6_plus_1"]["symlink_1"]
        self.assertEqual((one["executed"], one["skipped"]), (0, 1))
        # pm-atlas 在、pm-math-core 不在：全链路用例照样报 ok，但它的 math-core 分支没有跑
        world = self.world("nocore")
        del world.env["PM_MATH_CORE_BIN"]
        got = {t["id"]: t for t in self.step(world.report("r"), "tests.gated")["outputs"]["tests"]}
        self.assertEqual((got[full_chain]["status"], got[full_chain]["reason_code"]), ("not_available", "silent_gate_unmet:PM_MATH_CORE_BIN"))
        self.assertEqual(got[phase2]["status"], "passed")
        doc = load_json(PKG / "gated_tests.json")
        silent = {t["id"]: t["silent_gates"] for t in doc["tests"] if t.get("silent_gates")}
        self.assertEqual(len(silent), 5)
        self.assertLessEqual({g for gates in silent.values() for g in gates}, set(self.BINARIES) | {"symlink"})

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
        # 静默门控：缺二进制时这些用例照样报 ok（走了替身分支或提前返回），不能算执行过
        silent = gated["test_runner_adapter.RunnerAdapterTests.test_math_core_dry_run_and_deterministic_execution"]
        self.assertEqual((silent["unittest_outcome"], silent["status"], silent["reason_code"]),
                         ("ok", "not_available", "silent_gate_unmet:PM_MATH_CORE_BIN"))
        self.assertEqual(rep["deterministic"]["totals"]["gated_tests"]["passed"],
                         sum(t["status"] == "passed" for t in gated.values()))
        needs_binary = [t for t in gated.values() if t["gate"] in self.BINARIES or t["group"] in ("wider_silent", "wider_pm_atlas")]
        self.assertEqual(sorted(t["id"] for t in needs_binary if t["status"] == "passed"),
                         ["test_m2_audit_fixes.TestPR33ReviewFixes.test_out_path_conflicting_with_state_file_is_rejected"])  # 这一条只看符号链接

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
        self.assertEqual(rep["local"]["steps"]["selfcheck.unittest"]["skip_messages"]["test_new.T.test_c"], ["别的原因"])
        self.assertEqual((got["outputs"]["skip_events_listed"], got["outputs"]["skipped_methods"], got["outputs"]["tests_with_several_skips"]),
                         (2, 2, {}))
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
            # INT-1 的平台跳过：原文里有“pm-atlas”字样，但说的是 Windows 上跑不了，不是缺二进制
            ({"outcome": "skipped", "message": "用带 #! 行的脚本充当 pm-atlas，Windows 上不能直接执行；该路径未在 Windows 上运行"}, absent,
             ("skipped", "platform_not_supported")),
            # INT-3 的权限位跳过（管理员账户或 Windows 上目录权限位挡不住）；它的链接跳过仍归到符号链接
            ({"outcome": "skipped", "message": "本机的目录权限位挡不住列目录（管理员账户或 Windows），无法构造“列不出来的目录”"}, absent,
             ("skipped", "permission_bits_not_enforced")),
            ({"outcome": "skipped", "message": "本机的目录权限位挡不住写入（管理员账户或 Windows），无法用只读目录构造这一种情况；上面的替身用例已覆盖同一条路径"},
             absent, ("skipped", "permission_bits_not_enforced")),
            ({"outcome": "skipped", "message": "本机不能创建符号链接或硬链接，无法构造这一种改法：OSError"}, absent, ("skipped", "symlink_not_permitted")),
            # INT-3 只说硬链接的那一条（`drop_previous` 的硬链接一段）：按硬链接记，不落到“归不了类”
            ({"outcome": "skipped", "message": "本机不能创建硬链接，无法构造这一种情况：PermissionError"}, absent, ("skipped", "hardlink_not_supported")),
            # 同一条用例里硬链接一段、符号链接一段各跳过一次：两个原因都写出来
            ({"outcome": "skipped", "message": "本机不能创建硬链接，无法构造这一种情况：PermissionError",
              "skip_messages": ["本机不能创建硬链接，无法构造这一种情况：PermissionError", "本机不能创建符号链接，无法构造这一种情况：PermissionError"]},
             absent, ("skipped", "skip_reasons_differ:hardlink_not_supported+symlink_not_permitted")),
            # #66 的硬链接用例：原文后面跟着操作系统的报错和两个临时路径。路径里碰巧有别的关键词（Lean、pm-atlas、symlink）时，
            # 仍然是硬链接这一条，不能被认成缺 Lean 或缺二进制
            ({"outcome": "skipped", "message": "filesystem lacks hard links: [Errno 1] Operation not permitted: '/tmp/x/review.json' -> '/tmp/x/external'"},
             absent, ("skipped", "hardlink_not_supported")),
            ({"outcome": "skipped", "message": "filesystem lacks hard links: [Errno 18] Invalid cross-device link: '/work/Lean4/tmp1/review.json' -> '/work/Lean4/tmp1/external'"},
             absent, ("skipped", "hardlink_not_supported")),
            ({"outcome": "skipped", "message": "filesystem lacks hard links: [Errno 1] Operation not permitted: '/home/u/pm-atlas/PM_ATLAS_BIN/symlink/a' -> 'b'"},
             absent, ("skipped", "hardlink_not_supported")),
            ({"outcome": "skipped", "message": "module_not_on_this_sha:research.ranked_replay：INT-2 未合入"}, absent,
             ("skipped", "module_not_on_this_sha:research.ranked_replay")),
            ({"outcome": "skipped", "message": "checkout_dirty:research：research/ 有未提交改动"}, absent, ("skipped", "checkout_dirty:research")),
            ({"outcome": "skipped", "message": "python_too_old：解释器低于 3.10"}, absent, ("skipped", "python_too_old")),
            ({"outcome": "skipped", "message": "repro receipt not yet generated"}, absent, ("skipped", "committed_file_missing")),
            # #58 的 test_committed_report_is_self_consistent：已提交的 report.json 不在时跳过
            ({"outcome": "skipped", "message": "report.json not present"}, absent, ("skipped", "committed_file_missing")),
            ({"outcome": "skipped", "message": "别的没见过的原因"}, absent, ("skipped", "skip_reason_unclassified")),
            ({"outcome": "not_found", "message": "no test module x"}, absent, ("not_available", "test_not_on_this_sha")),
            # 文件在、用例不在：是清单过期，不是“模块未合入”，按失败记
            ({"outcome": "id_not_found", "message": "module test_x has no such test"}, absent, ("failed", "test_id_not_found")),
            ({"outcome": "skipped", "message": "PM_ATLAS_BIN 产出的图谱不含 referenced_decls（M3-1 Rust 侧未合入）"}, present,
             ("skipped", "pm_atlas_output_outdated")),
            # 没给解释器版本时，报错就是报错
            ({"outcome": "error", "id": "test_ranked_replay.RankedReplayTests.test_positive", "message": "TypeError: zip() takes no keyword arguments"},
             present, ("failed", "test_error")),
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
        self.assertEqual(steps._KEYWORDS[0], ("lacks hard links", "hardlink_not_supported"))  # 排在最前，见上面带路径的三条
        # INT-3 那条用例现在有只因硬链接而跳过的一段，清单的 gate 写了出来
        int3_drop = "test_int3_blind_three_arm.TestEnvironmentRecord.test_a_failed_record_write_leaves_no_temporary_file_and_no_stale_record"
        self.assertEqual([t["gate"] for t in load_json(PKG / "gated_tests.json")["tests"] if t["id"] == int3_drop], ["permission_bits+symlink+hardlink"])
        # INT-3 那条“research.ranked_replay 不可导入”的跳过已随镜像一起删掉，关键词表里不再留它
        self.assertFalse([word for word, _ in steps._KEYWORDS if "ranked_replay" in word])
        self.assertEqual(reason_text("hardlink_not_supported"), "本机的文件系统不支持硬链接，无法构造该负例")
        # 走完整流程：清单里那条硬链接用例被跳过时，第 11 步如实记成没跑，原因是硬链接
        hardlink = "test_swarm_review_packet.ReviewPacketTests.test_linked_copy_rejected"
        message = "filesystem lacks hard links: [Errno 1] Operation not permitted: '/x/Lean/review.json' -> '/x/Lean/external'"
        rep = self.world(tweak={"test_outcomes": {hardlink: {"outcome": "skipped", "message": message}}}).report("r")
        got = self.assert_step(rep, "tests.gated", "skipped", "tests_not_run:1")
        entry = next(t for t in got["outputs"]["tests"] if t["id"] == hardlink)
        self.assertEqual((entry["group"], entry["gate"], entry["status"], entry["reason_code"]), ("wider_hardlink", "hardlink", "skipped", "hardlink_not_supported"))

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

    def test_gated_catalogue_lists_the_inferred_six_plus_one_and_is_well_formed(self) -> None:
        """只核对本单自己的清单文件：分组、编号的写法、例外清单的形状。

        清单里的编号在不在测试树里、测试树里的门控用例在不在清单里，都不在这里查：那两项取决于别人的测试文件，
        由总装时的第 11 步和 `check-catalogue` 对着真实的 `tests/` 核对（见 `CatalogueCompletenessTests`）。
        """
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
        for test in doc["tests"]:  # 编号写到方法或只写到类；gate 是非空字符串
            self.assertRegex(test["id"], r"^test_\w+\.\w+(\.test\w*)?$")
            self.assertTrue(isinstance(test["gate"], str) and test["gate"], test["id"])
        self.assertIn("test_int4_assembly.RealStepTests", ids)  # 本文件带门控的用例按整类收录
        # 例外清单：每条带理由（不成形时 scan_exceptions 抛错）；本文件不扫描；替身二进制的豁免只对按编号收录的条目有意义
        excluded, not_gated, stand_in = gate_scan.scan_exceptions(doc)
        self.assertEqual(list(excluded), [Path(__file__).name])
        self.assertEqual((len(not_gated), len(stand_in)), (4, 1))
        self.assertLessEqual(set(stand_in), set(ids))
        self.assertFalse(set(not_gated) & set(ids))
        self.assertTrue(all(len(reason) >= 10 for reason in [*excluded.values(), *not_gated.values()]))

    def test_scanner_reads_gate_signs_from_helpers_decorators_and_setup(self) -> None:
        """扫描器自身：对一个小样本给出预期结果。"""
        sample = self.tmp / "test_scan_sample_int4.py"
        sample.write_text(
            "import os, unittest\n\n"
            "def helper():\n    return os.environ.get('PM_MATH_CORE_BIN')\n\n"
            "class A(unittest.TestCase):\n"
            "    def test_plain(self):\n        pass\n"
            "    def test_skip(self):\n        self.skipTest('x')\n"
            "    def test_silent(self):\n        if not helper():\n            return\n"
            "    def test_link(self):\n        os.symlink('a', 'b')\n\n"
            "@unittest.skipIf(True, 'x')\n"
            "class B(unittest.TestCase):\n"
            "    def test_one(self):\n        pass\n\n"
            "class C(unittest.TestCase):\n"
            "    def setUp(self):\n        self.bin = os.environ['PM_ATLAS_BIN']\n"
            "    def test_two(self):\n        pass\n\n"
            # 默认把变量拿掉的辅助函数：默认调用不算碰到二进制，显式要求留着本机的二进制才算；文档字符串里提到变量名也不算。
            "class D(unittest.TestCase):\n"
            "    def run_cli(self, *argv, ambient=False):\n"
            "        \"\"\"默认拿掉 PM_ATLAS_BIN。\"\"\"\n"
            "        if not ambient:\n            os.environ.pop('PM_ATLAS_BIN', None)\n"
            "    def keep_unless(self, *argv, isolate=False):\n"
            "        if isolate:\n            os.environ.pop('PM_PARITY_LAB_BIN', None)\n"
            "    def odd(self, flag):\n"
            "        if flag > 1:\n            os.environ.pop('PM_MATH_CORE_BIN', None)\n"
            "    def test_isolated(self):\n        self.run_cli('x')\n"
            "    def test_isolated_explicitly(self):\n        self.run_cli('x', ambient=False)\n"
            "    def test_ambient(self):\n        self.run_cli('x', ambient=True)\n"
            "    def test_ambient_by_variable(self):\n        self.run_cli('x', ambient=self.flag)\n"
            "    def test_default_keeps_it(self):\n        self.keep_unless('x')\n"
            "    def test_unreadable_condition(self):\n        self.odd(2)\n"
            "    def test_filters(self):\n"
            "        \"\"\"提到 PM_MATH_CORE_BIN。\"\"\"\n"
            "        env = {k: v for k, v in os.environ.items() if k != 'PM_ATLAS_BIN'}\n",
            encoding="utf-8")
        self.assertEqual(gate_scan.scan_gates(sample), {
            "test_scan_sample_int4.A.test_skip": {"skip"}, "test_scan_sample_int4.A.test_silent": {"PM_MATH_CORE_BIN"},
            "test_scan_sample_int4.A.test_link": {"symlink"}, "test_scan_sample_int4.B.test_one": {"skip"},
            "test_scan_sample_int4.C.test_two": {"PM_ATLAS_BIN"},
            "test_scan_sample_int4.D.test_ambient": {"PM_ATLAS_BIN"}, "test_scan_sample_int4.D.test_ambient_by_variable": {"PM_ATLAS_BIN"},
            "test_scan_sample_int4.D.test_default_keeps_it": {"PM_PARITY_LAB_BIN"},
            "test_scan_sample_int4.D.test_unreadable_condition": {"PM_MATH_CORE_BIN"}})

    def test_scanner_follows_base_class_fixtures_module_setup_and_module_level_names(self) -> None:
        """同一个文件里：基类的 setUp / setUpClass / 装饰器，setUpModule，以及模块级的名字（常量、模块级算好的条件）。"""
        sample = self.tmp / "test_scan_shared_int4.py"
        sample.write_text(
            "import os, shutil, unittest\n\n"
            "ATLAS = os.environ.get('PM_ATLAS_BIN')\n"
            "try:\n    PARITY = os.environ['PM_PARITY_LAB_BIN']\nexcept KeyError:\n    PARITY = None\n"
            "UNUSED = os.environ.get('PM_MATH_CORE_BIN')\n\n"
            "class Base(unittest.TestCase):\n"
            "    def setUp(self):\n        if not os.environ.get('PM_ATLAS_BIN'):\n            self.skipTest('x')\n\n"
            "class ClassLevel(unittest.TestCase):\n"
            "    @classmethod\n    def setUpClass(cls):\n        os.symlink('a', 'b')\n\n"
            "@unittest.skipUnless(shutil.which('lean'), 'no lean')\n"
            "class Decorated(unittest.TestCase):\n    pass\n\n"
            "class FromBase(Base):\n"
            "    def test_one(self):\n        pass\n\n"
            "class FromTwo(ClassLevel, Decorated):\n"
            "    def test_two(self):\n        pass\n\n"
            "class Deeper(FromBase):\n"
            "    def test_three(self):\n        pass\n\n"
            "class Plain(unittest.TestCase):\n"
            "    def test_plain(self):\n        pass\n"
            "    def test_constant(self):\n        if not ATLAS:\n            return\n"
            "    def test_guarded_constant(self):\n        self.assertTrue(PARITY)\n\n"
            "class Loop(Loop):\n"  # 自己继承自己：不死循环
            "    def test_loop(self):\n        pass\n",
            encoding="utf-8")
        name = "test_scan_shared_int4"
        self.assertEqual(gate_scan.scan_gates(sample), {
            f"{name}.FromBase.test_one": {"PM_ATLAS_BIN", "skip"},
            f"{name}.FromTwo.test_two": {"symlink", "skip"},
            f"{name}.Deeper.test_three": {"PM_ATLAS_BIN", "skip"},
            f"{name}.Plain.test_constant": {"PM_ATLAS_BIN"},
            f"{name}.Plain.test_guarded_constant": {"PM_PARITY_LAB_BIN"}})
        # setUpModule 里的条件算在这个文件的每一条用例上
        module = self.tmp / "test_scan_module_int4.py"
        module.write_text("import os, unittest\n\n"
                          "def setUpModule():\n    if not os.environ.get('PM_MATH_CORE_BIN'):\n        raise unittest.SkipTest('x')\n\n"
                          "class A(unittest.TestCase):\n    def test_a(self):\n        pass\n\n"
                          "class B(unittest.TestCase):\n    def test_b(self):\n        os.symlink('a', 'b')\n", encoding="utf-8")
        self.assertEqual(gate_scan.scan_gates(module), {"test_scan_module_int4.A.test_a": {"PM_MATH_CORE_BIN", "skip"},
                                                        "test_scan_module_int4.B.test_b": {"PM_MATH_CORE_BIN", "skip", "symlink"}})
        # 清单对照跟着走：这些用例不在清单里，就是清单外的带门控用例
        doc = {"tests": [{"group": "g", "id": f"{name}.Plain.test_constant", "gate": "PM_ATLAS_BIN"}], "scan_exceptions": {}}
        tree = self.tmp / "shared-tree"
        tree.mkdir()
        (tree / sample.name).write_text(sample.read_text(encoding="utf-8"), encoding="utf-8")
        scan = gate_scan.check_catalogue(doc, tree)
        self.assertEqual([x["id"] for x in scan["uncatalogued"]],
                         [f"{name}.Deeper.test_three", f"{name}.FromBase.test_one", f"{name}.FromTwo.test_two", f"{name}.Plain.test_guarded_constant"])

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
        self.assertEqual(got["changed_candidates"], ["e1-01-0"])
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

    def test_candidate_chain_links_six_hops_by_digest_and_does_not_run_after_a_failed_upstream_step(self) -> None:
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
        self.assertEqual((refused["exit_code"], refused["outputs"]),
                         (1, {"refused": True, "report_written": False, "refusal_signature": catalog.INT2_REFUSAL["stderr_contains"]}))
        calls = [" ".join(c) for c in world.calls if "research.ranked_replay" in c]
        self.assertLess(next(i for i, c in enumerate(calls) if " freeze " in c), next(i for i, c in enumerate(calls) if " score " in c))
        lax = self.world("w2", tweak={"unpinned_score_accepted": True}).report("run")
        self.assert_step(lax, "int2.score_without_freeze_pin", "failed", "unexpected_success")

    def test_a_crash_or_usage_error_is_not_counted_as_a_refusal(self) -> None:
        """反例步骤只认约定的拒绝方式：别的非 0 退出（用法错误、崩在别处）不能让它通过。"""
        unpinned = "--expected-sha256 " + "0" * 64
        cases = {"usage": lambda a, code, out, err: (2, "", "usage: ... error: unrecognized arguments: --expected-sha256\n"),
                 "other_crash": lambda a, code, out, err: (1, "", "Traceback ...\nKeyError: 'items'\n"),
                 "right_text_wrong_code": lambda a, code, out, err: (3, "", REFUSAL)}
        for name, hook in cases.items():
            with self.subTest(case=name):
                rep = self.world(name, tweak={"after": {unpinned: hook}}).report("run")
                got = self.assert_step(rep, "int2.score_without_freeze_pin", "failed", "refusal_not_recognised")
                self.assertEqual(got["outputs"], {"refused": False, "report_written": False, "refusal_signature": None})
                self.assert_step(rep, "int2.score", "passed")
                self.assertEqual(report.exit_code_for(rep), 1)

        # 以约定的方式“拒绝”了，却还是写出了报告：不算拒绝
        def refuses_but_writes(argv, code, out, err):
            write_json(Path(argv[argv.index("--report") + 1]), {"primary": {}})
            return code, out, err

        rep = self.world("wrote", tweak={"after": {unpinned: refuses_but_writes}}).report("run")
        got = self.assert_step(rep, "int2.score_without_freeze_pin", "failed", "unexpected_success")
        self.assertEqual((got["exit_code"], got["outputs"]),
                         (1, {"refused": False, "report_written": True, "refusal_signature": catalog.INT2_REFUSAL["stderr_contains"]}))
        # 以 0 退出但没写报告：同样是不该有的成功，不归到“拒绝方式不认识”
        rep = self.world("zero", tweak={"after": {unpinned: prints(0)}}).report("run")
        got = self.assert_step(rep, "int2.score_without_freeze_pin", "failed", "unexpected_success")
        self.assertEqual(got["outputs"], {"refused": False, "report_written": False, "refusal_signature": None})

    def test_int2_published_digests_are_pinned_and_checked_at_the_last_int2_step(self) -> None:
        """INT-2 的 README 公布的 K、F、报告摘要钉在清单里，在第 22 步一起核对。值变了时前面几步照样执行并留下结论，
        只有第 22 步失败并点名是哪一个；实际值照样写在输出里。"""
        self.assertEqual(sorted(catalog.INT2_PINNED), ["frozen_sha256", "key_sha256", "report_sha256"])
        self.assertTrue(all(steps.is_sha256(v) for v in catalog.INT2_PINNED.values()))
        self.assertEqual(len(set(catalog.INT2_PINNED.values())), 3)
        rep = self.world("ok").report("r")
        got = self.assert_step(rep, "int2.verify", "passed")
        self.assertEqual(got["outputs"], {"verified": True, "report_sha256": catalog.INT2_PINNED["report_sha256"],
                                          "pins": {"key_sha256": catalog.INT2_PINNED["key_sha256"], "frozen_sha256": catalog.INT2_PINNED["frozen_sha256"]}})
        self.assertEqual([(e["field"], e["ok"]) for e in got["expectations"]],
                         [("verified", True), ("key_sha256", True), ("frozen_sha256", True), ("report_sha256", True)])
        self.assertIn("K、F、报告摘要与清单钉住的三个值（INT-2 的 README 公布的，`catalog.INT2_PINNED`）：逐个相同", report.render_markdown(rep))
        # 第 18、19 步自己不核对钉住的值：只要求打印的是一个摘要
        self.assertEqual([self.step(rep, i)["expectations"] for i in ("int2.prepare", "int2.freeze")], [[], []])
        other = {"K": "b" * 64, "F": "c" * 64, "R": "d" * 64}
        for letter, field in (("K", "key_sha256"), ("F", "frozen_sha256"), ("R", "report_sha256")):
            with self.subTest(changed=letter):
                rep = self.world(letter, tweak={"int2_digests": {letter: other[letter]}}).report("r")
                for step_id in ("int2.prepare", "int2.freeze", "int2.score_without_freeze_pin", "int2.score"):
                    self.assert_step(rep, step_id, "passed")  # 冻结、拒绝、计分各自的结论不受影响
                got = self.assert_step(rep, "int2.verify", "failed", f"expectation_mismatch:{field}")
                self.assertEqual([e["field"] for e in got["expectations"] if not e["ok"]], [field])
                seen = {**got["outputs"]["pins"], "report_sha256": got["outputs"]["report_sha256"]}
                self.assertEqual(seen[field], other[letter])
                self.assertEqual(report.exit_code_for(rep), 1)
                self.assertIn(f"**对不上的有 `{field}`", report.render_markdown(rep))
                sessions = decide.decide(rep, DecideTests.met(rep), None, DecideTests.DAY)["sessions"]
                self.assertNotIn("go", {v["decision"] for v in sessions.values()})
                self.assertIn("step_failed:int2.verify", {b["code"] for b in sessions["offline_single_round"]["blockers"]})
        # 三个都变：原因代码取第一条对不上的；INT-2 不在本 SHA 上时这一项没有核对，报告照实说
        rep = self.world("all", tweak={"int2_digests": other}).report("r")
        got = self.assert_step(rep, "int2.verify", "failed", "expectation_mismatch:key_sha256")
        self.assertEqual([e["field"] for e in got["expectations"] if not e["ok"]], ["key_sha256", "frozen_sha256", "report_sha256"])
        absent = report.render_markdown(self.world("absent", modules={catalog.INT1, catalog.INT3}).report("r"))
        self.assertIn("K、F、报告摘要与清单钉住的三个值：没有核对", absent)

    def test_int3_custody_verify_receives_the_digests_printed_by_the_run(self) -> None:
        rep = self.world().report("run")
        argv = self.step(rep, "int3.verify_custody")["argv"]
        self.assertEqual(argv[argv.index("--expected-freeze-sha256") + 1], "3" * 64)
        self.assertEqual(argv[argv.index("--expected-release-sha256") + 1], "1" * 64)
        self.assertEqual(self.step(rep, "int3.run")["outputs"]["status"], "synthetic_offline_only")
        self.assertNotIn("elapsed_ms_stdout_only", self.step(rep, "int3.run")["outputs"])

    def test_int3_anchor_state_and_skipped_custody_checks_are_recorded_next_to_executed_ones(self) -> None:
        rep = self.world().report("run")
        run, custody = self.step(rep, "int3.run")["outputs"], self.assert_step(rep, "int3.verify_custody", "passed")["outputs"]
        self.assertEqual((run["verify_anchored"], run["verify_anchor_origin"], run["int2_validator"]),
                         (True, "same_process_one_command_run", catalog.INT3_VALIDATOR))
        self.assertEqual((custody["anchored"], custody["checks_executed"], custody["checks_skipped"]), (True, 11, INT3_SKIPPED))
        self.assertEqual({k: v["state"] for k, v in custody["anchors"].items()}, {"freeze_receipt_sha256": "matched", "release_sha256": "matched"})
        text = report.render_markdown(rep)
        self.assertIn("执行检查 11 项，跳过 2 项", text)
        self.assertIn("`custody_only_scope_does_not_read_public_or_arms`：`public_release_ok`、`arms_layout_ok`", text)
        self.assertIn("same_process_one_command_run", text)
        # 输出里没有执行数与跳过数时照实说，不写成 0 项跳过
        bare = lambda doc: (doc.pop("checks_executed"), doc.pop("checks_skipped"))
        rep = self.world("old", tweak={"after": {INT3_CLI + " verify": edits_stdout(bare)}}).report("run")
        self.assert_step(rep, "int3.verify_custody", "passed")
        text = report.render_markdown(rep)
        self.assertIn("INT-3 的输出没有给出检查的执行数与跳过数", text)
        self.assertNotIn("跳过 0 项", text)

    def test_int3_validator_label_must_be_the_one_pinned_literal(self) -> None:
        """INT-3 只有一套结构校验（直接调用 INT-2 的 freeze），标签是一个固定的字面值；读到别的、读不到，这一步都不通过。"""
        self.assertEqual(catalog.INT3_VALIDATOR, "research.ranked_replay.freeze")
        got = self.assert_step(self.world("ok").report("r"), "int3.run", "passed")
        self.assertEqual(got["outputs"]["int2_validator"], catalog.INT3_VALIDATOR)
        self.assertEqual([e for e in got["expectations"] if e["field"].startswith("int2_validator")],
                         [{"field": "int2_validator", "expected": catalog.INT3_VALIDATOR, "actual": catalog.INT3_VALIDATOR, "ok": True}])
        # 旧别名、读的是哪个键、INT-2 在不在：这三样不再出现在这一步的输出里（在不在本 SHA 上记在 modules_present）
        for gone in ("int2_validator_key", "int2_on_this_sha", "int2_validator_stdout_only"):
            self.assertNotIn(gone, got["outputs"])
        self.assertFalse(hasattr(catalog, "INT3_VALIDATOR_KEYS"))
        text = report.render_markdown(self.world("md").report("r"))
        self.assertIn(f"INT-2 结构校验：`{catalog.INT3_VALIDATOR}`（INT-3 输出的 `int2_validator`；", text)
        self.assertNotIn("镜像", text)
        # 别的标签（例如删镜像之前的那个）、空值、整个键不在：都对不上，原因代码相同；读到什么就记什么
        for name, change, seen in (("other", put("int2_validator", INT3_OTHER_LABEL), INT3_OTHER_LABEL),
                                   ("null", put("int2_validator", None), None),
                                   ("absent", lambda d: d.pop("int2_validator"), None)):
            with self.subTest(label=name):
                rep = self.world(name, tweak={"after": {INT3_CLI + " run": edits_stdout(change)}}).report("r")
                got = self.assert_step(rep, "int3.run", "failed", "expectation_mismatch:int2_validator")
                self.assertEqual(got["outputs"]["int2_validator"], seen)
                self.assert_step(rep, "int3.verify_custody", "not_available", "dependency_not_passed:int3.run")
        # 只有旧别名说的是钉住的值也不算：旧键已经不读了
        legacy = self.world("legacy", tweak={"after": {INT3_CLI + " run": edits_stdout(
            lambda d: d.update(int2_validator_stdout_only=d.pop("int2_validator")))}}).report("r")
        self.assert_step(legacy, "int3.run", "failed", "expectation_mismatch:int2_validator")
        # 保管端复算自己报的标签也转录；带 --no-write 时 INT-3 不写环境记录，原因照它说的记
        custody = self.step(self.world("c").report("r"), "int3.verify_custody")["outputs"]
        self.assertEqual((custody["int2_validator"], custody["environment_record"]["written"], custody["environment_record"]["reason"]),
                         (catalog.INT3_VALIDATOR, False, "no_write_requested"))

    def test_int3_environment_records_are_transcribed_and_never_decide_anything(self) -> None:
        """INT-3 的环境记录不进任何摘要、没有摘要保护：报告按它写的内容转录，但任何一步的结论都不看它。"""
        rep = self.world().report("r")
        run = self.assert_step(rep, "int3.run", "passed")
        files = run["outputs"]["environment_record_files"]
        self.assertEqual(sorted(files), sorted(INT3_ENV_RECORDS))
        self.assertEqual({rel: (f["content"]["stage"], f["content"]["int2_validator"], f["content"]["int2_structural_check_calls"]) for rel, f in files.items()},
                         {rel: (Path(rel).stem, catalog.INT3_VALIDATOR, {"research_ranked_replay_freeze": 3})
                          for rel in INT3_ENV_RECORDS})
        self.assertEqual([r["path"] for r in run["outputs"]["environment_records"]], list(INT3_ENV_RECORDS))
        self.assertNotIn("environment", " ".join(e["field"] for e in run["expectations"]))
        text = report.render_markdown(rep)
        self.assertIn("**不是证据**；这里只转录，任何一步的结论都不看它", text)
        self.assertIn(f"`environment/freeze.json`：`{catalog.INT3_VALIDATOR}`，research_ranked_replay_freeze 3 次", text)
        # 固定值核对的只是 INT-3 报出的标签；报告把这一点写明。记录与标签一致、也记到了调用时，没有“留意”
        proof = "**不是 INT-2 的校验真的被调用过的证明**"
        self.assertIn(proof, text)
        self.assertNotIn("留意", text)
        self.assertEqual(catalog.INT3_CHECK_CALLS_KEY, "research_ranked_replay_freeze")

        def rewrite(change):
            """INT-3 跑完之后把运行目录里的环境记录改掉；命令自己的输出不动。"""
            def hook(argv, code, out, err):
                change(Path(argv[argv.index("--out-dir") + 1]) / "environment")
                return code, out, err
            return {"after": {INT3_CLI + " run": hook}}

        def claims_another_validator(env: Path) -> None:
            for path in env.glob("*.json"):
                write_json(path, dict(load_json(path), int2_validator=INT3_OTHER_LABEL, authenticated=True, verdict="passed, anchored"))

        def says_no_real_call(env: Path) -> None:
            for path in env.glob("*.json"):
                write_json(path, dict(load_json(path), int2_structural_check_calls={"research_ranked_replay_freeze": 0}))

        def removes_them(env: Path) -> None:
            for path in env.glob("*.json"):
                path.unlink()

        def breaks_them(env: Path) -> None:
            (env / "freeze.json").unlink()
            (env / "score.json").write_text("{not json", encoding="utf-8")
            (env / "verify.json").unlink()
            (env / "verify.json").mkdir()

        # 记录被改成另一套校验、还写上“已通过”：转录出来的就是改过的内容，这一步和后面的步骤结论不变
        tampered = self.world("t", tweak=rewrite(claims_another_validator)).report("r")
        got = self.assert_step(tampered, "int3.run", "passed")
        self.assertEqual({f["content"]["int2_validator"] for f in got["outputs"]["environment_record_files"].values()}, {INT3_OTHER_LABEL})
        self.assertEqual((got["outputs"]["int2_validator"], got["expectations"]), (catalog.INT3_VALIDATOR, run["expectations"]))
        self.assert_step(tampered, "int3.verify_custody", "passed")
        self.assertEqual({s["status"] for s in tampered["deterministic"]["steps"]}, {"passed"})
        self.assertEqual(tampered["deterministic"]["totals"]["module_unmet_items"], rep["deterministic"]["totals"]["module_unmet_items"])
        text = report.render_markdown(tampered)
        self.assertIn(f"**留意（不改变任何一步的状态）：`environment/freeze.json` 写的标签是 `{INT3_OTHER_LABEL}`，"
                      f"与 `run` 报出的 `{catalog.INT3_VALIDATOR}` 不一致", text)
        # 记录说 INT-2 的校验一次也没有调用，或者 INT-3 说写成了的记录根本不在：标签照样对得上固定值，26 步照样全过。
        # 这正是“标签不是调用的证明”：工具不改判，只在报告里点出来
        for name, change, remark in (
                ("zero", says_no_real_call, "`environment/freeze.json` 没有记到 INT-2 结构校验的调用（`research_ranked_replay_freeze` = `0`）"),
                ("gone", removes_them, "`environment/freeze.json` 没有读到；`environment/score.json` 没有读到；`environment/verify.json` 没有读到")):
            with self.subTest(records=name):
                quiet = self.world(name, tweak=rewrite(change)).report("r")
                self.assertEqual({s["status"] for s in quiet["deterministic"]["steps"]}, {"passed"})
                self.assertEqual(self.step(quiet, "int3.run")["expectations"], run["expectations"])
                text = report.render_markdown(quiet)
                self.assertIn(proof, text)
                self.assertIn("**留意（不改变任何一步的状态）：" + remark, text)
        # 记录被删、写成乱码、换成目录：记下读不到的原因，不猜内容，结论同样不变
        broken = self.world("b", tweak=rewrite(breaks_them)).report("r")
        got = self.assert_step(broken, "int3.run", "passed")
        self.assertEqual(got["outputs"]["environment_record_files"], {
            "environment/freeze.json": {"not_read": "not_a_plain_file"}, "environment/score.json": {"not_read": "JSONDecodeError"},
            "environment/verify.json": {"not_read": "not_a_plain_file"}})
        self.assertIn("`environment/freeze.json`：没有读到（`not_a_plain_file`）", report.render_markdown(broken))
        # 只读 INT-3 的输出里点名、说已写成的路径：没写成的、指到运行目录外面的、不在 environment/ 下的都不读
        listed = [{"path": "environment/freeze.json", "written": False, "reason": "write_failed_PermissionError"},
                  {"path": "../int1/run-status.json", "written": True}, {"path": "custodian/freeze_receipt.json", "written": True},
                  {"path": "environment/sub/x.json", "written": True}, "junk", {"path": 3, "written": True}]
        out = self.tmp / "direct"
        (out / "environment").mkdir(parents=True)
        write_json(out / "environment" / "freeze.json", {"stage": "freeze"})
        self.assertEqual(steps.int3_environment_records(out, listed), {})
        self.assertEqual(steps.int3_environment_records(out, [{"path": "environment/freeze.json", "written": True}]),
                         {"environment/freeze.json": {"content": {"stage": "freeze"}}})
        (out / "environment" / "big.json").write_text(json.dumps({"x": "y" * 70000}), encoding="utf-8")
        self.assertEqual(steps.int3_environment_records(out, [{"path": "environment/big.json", "written": True}]),
                         {"environment/big.json": {"not_read": "larger_than_65536_bytes"}})
        self.assertIsNone(steps.int3_environment_records(out, None))
        # 更早的 INT-3 不写环境记录：输出里没有这一项，报告照实说没有转录
        older = self.world("o", tweak={"after": {INT3_CLI + " run": edits_stdout(lambda d: d.pop("environment_records"))}}).report("r")
        self.assertIsNone(self.assert_step(older, "int3.run", "passed")["outputs"]["environment_record_files"])
        self.assertIn("INT-3 的输出没有点名已写成的环境记录，没有转录", report.render_markdown(older))
        self.assertIn("留意（不改变任何一步的状态）：没有可转录的环境记录", report.render_markdown(older))

    def test_int3_steps_are_not_available_when_int2_is_not_on_this_sha(self) -> None:
        """INT-3 直接调用 INT-2 的 freeze。INT-2 不在本 SHA 上时它的两条命令以 3 退出（`int2_interface_drift`）：
        那是这个 SHA 上缺前置模块。两步都不启动命令，记 not_available 并点名缺的是 INT-2；不是通过，也不是 INT-3 的失败。"""
        world = self.world(modules={catalog.INT1, catalog.INT3})
        rep = world.report("run")
        self.assertEqual(rep["deterministic"]["modules_present"], {catalog.INT1: True, catalog.INT2: False, catalog.INT3: True})
        needs_int2 = "module_not_on_this_sha:" + catalog.INT2
        for step_id in ("int3.run", "int3.verify_custody"):
            got = self.assert_step(rep, step_id, "not_available", needs_int2)
            self.assertEqual((got["exit_code"], got["outputs"], got["expectations"]), (None, {}, []))
            self.assertIn(catalog.INT2, got["reason"])
        self.assertFalse([c for c in world.calls if INT3_CLI in " ".join(c)])  # 命令没有启动：不靠 INT-3 的退出码来判断
        self.assert_step(rep, "int2.prepare", "not_available", needs_int2)
        self.assertEqual(report.exit_code_for(rep), 3)
        # INT-3 的测试文件导入时就要 INT-2：探针对它的每条用例报同一句导入错误，记 not_available，不记失败，也不退回 INT-3
        gated = [t for t in self.step(rep, "tests.gated")["outputs"]["tests"] if t["id"].startswith("test_int3_blind_three_arm.")]
        self.assertEqual(len(gated), 6)
        self.assertEqual({(t["unittest_outcome"], t["status"], t["reason_code"]) for t in gated}, {("error", "not_available", needs_int2)})
        self.assertEqual(self.step(rep, "tests.gated")["status"], "skipped")
        matrix = self.step(rep, "matrix.public_cases")["outputs"]
        row = next(r for r in matrix["rows"] if r["row"] == "int3:test_empty_answer_is_zero_hit_not_unmeasurable")
        self.assertEqual((row["outcome"], row["reason_code"], row["return_to"]), ("not_available", needs_int2, None))
        self.assertEqual((matrix["counts"]["deviates"], matrix["return_to"]), (0, []))
        self.assertEqual({s["status"] for s in rep["deterministic"]["steps"]} & {"failed"}, set())
        # 报告与判定都照实说：没有执行，原因是缺 INT-2；没有“镜像”这种说法，也没有 INT-3 自报的未过项
        text = report.render_markdown(rep)
        self.assertIn(f"- `int3.run` not_available（`{needs_int2}`）：没有执行（INT-3 直接调用 INT-2 的 `research.ranked_replay.freeze`", text)
        self.assertIn(f"- `int3.verify_custody` not_available（`{needs_int2}`）：没有执行（INT-3 直接调用", text)
        self.assertIn("**这不是通过，也不是 INT-3 在这个 SHA 上的失败**", text)
        self.assertIn(f"`int2.prepare` not_available（`{needs_int2}`）：K —", text)
        self.assertNotIn("镜像", text)
        self.assertEqual([i for i in rep["deterministic"]["totals"]["module_unmet_items"] if i["module"] == "int3"], [])
        sessions = decide.decide(rep, DecideTests.met(rep), None, DecideTests.DAY)["sessions"]
        self.assertNotIn("go", {v["decision"] for v in sessions.values()})
        codes = {b["code"] for b in sessions["offline_single_round"]["blockers"]}
        self.assertLessEqual({"step_not_available:int3.run", "step_not_available:int3.verify_custody"}, codes)
        self.assertNotIn("step_failed:int3.run", codes)
        # INT-3 自己不在本 SHA 上时先点名它（顺序固定：先查 INT-3，再查 INT-2）
        neither = self.world("neither", modules={catalog.INT1}).report("r")
        for step_id in ("int3.run", "int3.verify_custody"):
            self.assert_step(neither, step_id, "not_available", "module_not_on_this_sha:" + catalog.INT3)
        self.assertEqual([s.modules for s in steps.build_steps() if s.id.startswith("int3.")], [(catalog.INT3, catalog.INT2)] * 2)
        # 单独选这两步时也一样：不因为没选 INT-2 的步骤而去启动 INT-3
        only = self.world("only", modules={catalog.INT1, catalog.INT3}).report("r", only=["int3.run", "int3.verify_custody"])
        self.assert_step(only, "int3.run", "not_available", needs_int2)
        self.assert_step(only, "int3.verify_custody", "not_available", needs_int2)

    def test_int3_reporting_interface_drift_while_int2_is_on_this_sha_is_a_failure(self) -> None:
        """INT-2 在本 SHA 上而 INT-3 仍以 3 退出、报接口变了：这是这个 SHA 上两个模块对不上，照实记失败，不归为缺模块。"""
        drift = prints(3, json.dumps(INT3_DRIFT))
        rep = self.world(tweak={"after": {INT3_CLI + " run": drift}}).report("r")
        got = self.assert_step(rep, "int3.run", "failed", "nonzero_exit:3")
        self.assertEqual((got["exit_code"], got["outputs"]["error_code"], got["outputs"]["ok"], got["outputs"]["int2_validator"]),
                         (3, "int2_interface_drift", False, None))
        self.assertIn("int2_validator", [e["field"] for e in got["expectations"] if not e["ok"]])
        self.assert_step(rep, "int3.verify_custody", "not_available", "dependency_not_passed:int3.run")
        self.assertEqual(report.exit_code_for(rep), 1)
        custody = self.world("c", tweak={"after": {INT3_CLI + " verify": drift}}).report("r")
        got = self.assert_step(custody, "int3.verify_custody", "failed", "nonzero_exit:3")
        self.assertEqual(got["outputs"]["error_code"], "int2_interface_drift")

    def test_tests_that_cannot_import_int2_are_only_excused_when_int2_is_really_absent(self) -> None:
        """只认探针的那一句原文、只认清单点名的测试文件、只在 INT-2 确实不在本 SHA 上时认；别的情形照旧是失败。"""
        int3_test = "test_int3_blind_three_arm.TestUsageAndOutcomes.test_empty_answer_is_zero_hit_not_unmeasurable"
        error = {"outcome": "error", "id": int3_test, "message": f"ModuleNotFoundError: {catalog.INT2}"}
        absent, present = {catalog.INT2: False, catalog.INT3: True}, {catalog.INT2: True, catalog.INT3: True}
        self.assertEqual(catalog.INT2_DEPENDENT_TEST_MODULES, ("test_int3_blind_three_arm",))
        self.assertEqual(steps.classify_test(error, {}, (3, 13), absent), ("not_available", "module_not_on_this_sha:" + catalog.INT2))
        self.assertEqual(steps.classify_test(error, {}, (3, 9), absent), ("not_available", "module_not_on_this_sha:" + catalog.INT2))
        failures = [(error, present),  # INT-2 在本 SHA 上还导入不了：真失败
                    (error, None), (error, {}),  # 没给、或读不出 INT-2 在不在：不猜
                    ({**error, "message": "ModuleNotFoundError: research.ranked_replay.freeze"}, absent),
                    ({**error, "message": "ModuleNotFoundError: research.blind_three_arm"}, absent),
                    ({**error, "message": f"ImportError while importing {catalog.INT2}"}, absent),
                    ({**error, "message": error["message"] + " (and more)"}, absent),
                    ({**error, "id": "test_blind_set_36.TestFreezeScoreVerify.test_example_verdicts_are_distinguished"}, absent),
                    ({**error, "id": "test_int1_multi_premise.CliTests.test_live_run_exits_0_and_matches_committed_files"}, absent),
                    ({**error, "outcome": "failure"}, absent)]
        for result, modules in failures:
            with self.subTest(message=result["message"], test=result["id"], outcome=result["outcome"], modules=modules):
                self.assertEqual(steps.classify_test(result, {}, (3, 13), modules)[0], "failed")
        # 走完整流程：INT-2 在本 SHA 上而探针报这句导入错误，第 11、25 步失败，矩阵那一行偏离并退回 INT-3
        broken = {t["id"]: {"outcome": "error", "message": error["message"]} for t in load_json(PKG / "gated_tests.json")["tests"]
                  if t["id"].startswith("test_int3_blind_three_arm.")}
        broken[int3_test] = {"outcome": "error", "message": error["message"]}
        rep = self.world(tweak={"test_outcomes": broken}).report("r")
        self.assert_step(rep, "tests.gated", "failed", "tests_failed:6")
        self.assert_step(rep, "tests.matrix", "failed", "tests_failed:1")
        self.assertEqual(self.step(rep, "matrix.public_cases")["outputs"]["return_to"], [catalog.RESPONSIBLE["int3"]])

    def test_recheck_receipt_parts_that_did_not_run_are_listed_not_folded_into_passed(self) -> None:
        rep = self.world().report("run")
        step = self.assert_step(rep, "int1.recheck", "passed")
        out, got = step["outputs"], step["outputs"]["receipt_checks"]
        # 回执的状态原样记下：必过项全过，不是整体通过；INT-1 自己列的已执行与未执行项并列在报告里
        self.assertEqual(out["receipt_status"], "required_checks_passed")
        self.assertEqual(out["receipt_coverage"], {"required_checks": list(catalog.INT1_REQUIRED_CHECKS), "executed_checks": list(catalog.INT1_REQUIRED_CHECKS),
                                                   "unexecuted_checks": INT1_UNEXECUTED, "not_applicable_checks": []})
        self.assertEqual((got["listed"], got["passed"]), (7, 7))
        self.assertEqual(got["not_passed"], [
            {"check": "atlas_entries_binding", "status": "not_run", "reason": "pm-atlas re-index not supplied"},
            {"check": "upstream_recheck_from_source", "status": "not_available", "reason": "PR #58 未合入 dev"}])
        self.assertEqual((got["unreadable"], got["duplicated"]), ([], []))
        self.assertEqual({e["field"]: (e["expected"], e["actual"]) for e in step["expectations"]}, {
            "receipt_status": ("required_checks_passed", "required_checks_passed"), "required_checks_not_passed": ([], []),
            "receipt_items_failed": ([], []), "receipt_items_unknown_status": ([], []), "receipt_items_unreadable": ([], []),
            "receipt_items_duplicated": ([], []), "kernel_card_source": ("live_kernel", "live_kernel"),
            "unexecuted_checks_listed": (["atlas_entries_binding=not_run", "upstream_recheck_from_source=not_available"],) * 2,
            "not_applicable_checks_listed": ([], []),
            "executed_checks_listed": (sorted(catalog.INT1_REQUIRED_CHECKS),) * 2,
            "fixed_source_recheck.receipt_status": ("required_checks_passed", "required_checks_passed"),
            "fixed_source_recheck.atlas_entries_binding_this_run.status": ({"one_of": ["passed", "not_run"]}, "passed")})
        self.assertTrue(all(e["ok"] for e in step["expectations"]))
        # 本次运行另外执行了什么，照 INT-1 的输出转录：有 pm-atlas 时图谱核对现场做了，#58 那一项仍然没有
        scope = out["fixed_source_recheck"]
        self.assertEqual((scope["describes"], scope["atlas_entries_binding_this_run"]["status"], [u["id"] for u in scope["unexecuted_this_run"]],
                          scope["every_check_executed_this_run"]), ("receipt_in_this_output", "passed", ["upstream_recheck_from_source"], False))
        text = report.render_markdown(rep)
        self.assertIn("回执状态 `required_checks_passed`（只说必过项全过，**不是整体通过**）", text)
        self.assertIn("INT-1 在回执里列出的已执行项 7 个：`slot_binding`、", text)
        self.assertIn("INT-1 在回执里列出的未执行项 2 个：`atlas_entries_binding` = `not_run`（pm-atlas re-index not supplied）；"
                      "`upstream_recheck_from_source` = `not_available`（PR #58 未合入 dev）", text)
        self.assertIn("工具逐项读到：列出的检查 7 项，通过 7 项；状态不是 `passed` 的子项 2 个", text)
        self.assertIn("`atlas_entries_binding` 现场核对 `passed`；本次运行仍未执行：`upstream_recheck_from_source` = `not_available`", text)
        # 报告里写明判定会为这份回执另记哪一条，编号可以直接抄进门禁文件
        self.assertIn(f"`decide` 另记一条待签认项 `{INT1_RECEIPT_ITEM_ID}`", text)
        self.assertNotIn("读到不止一次的编号", text)
        # 没有 pm-atlas 时，INT-1 说本次运行两项都没有执行；回执不变，这一步的结论也不变
        world = self.world("noatlas")
        del world.env["PM_ATLAS_BIN"]
        bare = self.assert_step(world.report("run"), "int1.recheck", "passed")["outputs"]
        self.assertEqual(([u["id"] for u in bare["fixed_source_recheck"]["unexecuted_this_run"]], bare["receipt_coverage"]),
                         (["atlas_entries_binding", "upstream_recheck_from_source"], out["receipt_coverage"]))
        # 同一份回执也写在 INT-1 的运行状态、导出清单与重放计分里，一并转录
        self.assertEqual(self.step(rep, "int1.run")["outputs"]["fixed_source_recheck"]["describes"], "public_sample_receipt")
        self.assertEqual(self.step(rep, "int1.run")["outputs"]["chain_candidate"]["recheck"]["status"], "required_checks_passed")
        self.assertEqual(self.step(rep, "int1.export_inputs")["outputs"]["recheck_receipt"], {
            "recheck_receipt": "public_sample_receipt", "recheck_receipt_sha256": RECEIPTS["source_recheck_sha256"],
            "expected_recheck_status": "required_checks_passed",
            "expected_recheck_unexecuted_checks": [{"id": u["id"], "status": u["status"]} for u in INT1_UNEXECUTED]})
        self.assertEqual([u["id"] for u in self.step(rep, "int1.score_replay")["outputs"]["recheck"]["unexecuted_checks"]],
                         ["atlas_entries_binding", "upstream_recheck_from_source"])
        # 一份只写了 `status: passed`、什么都没列的回执：读到 0 项，清单固定的两个附加项读不出，不会被读成“全部通过”
        self.assertEqual(steps.receipt_sub_checks({"status": "passed"}), {"listed": 0, "passed": 0, "not_passed": [],
                                                                         "unreadable": list(catalog.INT1_ADDITIONAL_CHECKS), "duplicated": []})

    def test_a_receipt_cannot_claim_more_than_it_lists(self) -> None:
        """回执的状态只能是工具逐项读到的内容撑得起的那一个；对不上、必过项没过、清单与逐项不是一回事，这一步都是 failed。"""
        atlas, upstream = catalog.INT1_ADDITIONAL_CHECKS

        def everything_ran(doc):  # 两个附加项也都执行并通过：这时（也只有这时）状态才能是 passed
            receipt = doc["receipt"]
            receipt[atlas]["status"] = receipt[upstream]["status"] = "passed"
            receipt["executed_checks"] += [atlas, upstream]
            receipt["unexecuted_checks"], receipt["status"] = [], "passed"

        def as_int1_prints_it(change):
            """INT-1 在同一份输出的 `fixed_source_recheck` 里转述回执的状态；改了回执，转述跟着改，这样每条只考回执本身。"""
            def both(doc):
                change(doc)
                doc["fixed_source_recheck"]["receipt_status"] = doc["receipt"]["status"]
            return edits_stdout(both)

        def drops_a_required_check(doc):  # 回执把一条必过项连同自己的声明一起拿掉
            receipt = doc["receipt"]
            receipt["checks"] = [c for c in receipt["checks"] if c["id"] != "kernel_text_bridge"]
            receipt["required_checks"].remove("kernel_text_bridge")
            receipt["executed_checks"].remove("kernel_text_bridge")

        def hides_the_unexecuted(doc):  # 顶层清单清空并改成 passed，逐项里那两项却还是没有执行
            doc["receipt"]["unexecuted_checks"], doc["receipt"]["status"] = [], "passed"

        def plain_passed_but(word):
            """回执写 passed、未执行清单是空的，一个附加项的状态却是清单之外的词（或不适用）。"""
            def change(doc):
                receipt = doc["receipt"]
                receipt[atlas]["status"], receipt[upstream]["status"] = word, "passed"
                receipt["executed_checks"] += [upstream]
                receipt["unexecuted_checks"], receipt["status"] = [], "passed"
                if word == "not_applicable":
                    receipt["not_applicable_checks"] = [atlas]
            return change

        def unlisted(word):  # 状态还是“必过项全过”，一个附加项换成清单之外的词，并从未执行清单里拿掉
            def change(doc):
                receipt = doc["receipt"]
                receipt[atlas]["status"] = word
                receipt["unexecuted_checks"] = [u for u in receipt["unexecuted_checks"] if u["id"] != atlas]
            return change

        def both_as_bare_strings(doc):  # 两个附加项不再是带状态的对象
            receipt = doc["receipt"]
            receipt[atlas], receipt[upstream] = "not_run", "not_available"
            receipt["unexecuted_checks"], receipt["status"] = [], "passed"

        def one_as_bare_string(doc):
            receipt = doc["receipt"]
            receipt[atlas] = "not_run"
            receipt["unexecuted_checks"] = [u for u in receipt["unexecuted_checks"] if u["id"] != atlas]

        def both_not_applicable(doc):
            receipt = doc["receipt"]
            receipt[atlas]["status"] = receipt[upstream]["status"] = "not_applicable"
            receipt["not_applicable_checks"] = [atlas, upstream]
            receipt["unexecuted_checks"], receipt["status"] = [], "passed"

        def both_removed(doc):
            receipt = doc["receipt"]
            del receipt[atlas], receipt[upstream]
            receipt["unexecuted_checks"], receipt["status"] = [], "passed"

        def one_not_applicable(listed: bool):  # 一个附加项不适用，状态仍只说“必过项全过”
            def change(doc):
                receipt = doc["receipt"]
                receipt[atlas]["status"] = "not_applicable"
                receipt["unexecuted_checks"] = [u for u in receipt["unexecuted_checks"] if u["id"] != atlas]
                receipt["not_applicable_checks"] = [atlas] if listed else []
            return change

        def listed_entries_say_passed(doc):
            for entry in doc["receipt"]["unexecuted_checks"]:
                entry["status"] = "passed"

        def same_id_twice(doc):
            receipt = doc["receipt"]
            receipt["checks"] += [{"id": "extra", "status": "passed", "detail": "x"}] * 2
            receipt["executed_checks"] += ["extra", "extra"]

        def required_check_passed_and_not_run(doc):  # 同一条必过项写两遍：一遍通过，一遍没有执行
            receipt = doc["receipt"]
            receipt["checks"].append({"id": "slot_pin", "status": "not_run", "detail": "x"})
            receipt["unexecuted_checks"].append({"id": "slot_pin", "status": "not_run", "reason": "x"})

        def in_both_forms(top_atlas, top_upstream):
            """两个附加项在 `checks` 里各添一份 `passed`，顶层单列的那一份写成给定的值；清单和状态都照“整体通过”来写。"""
            def change(doc):
                receipt = doc["receipt"]
                receipt["checks"] += [{"id": name, "status": "passed", "detail": "x"} for name in (atlas, upstream)]
                for name, top in ((atlas, top_atlas), (upstream, top_upstream)):
                    receipt[name] = {**receipt[name], "status": top} if top in catalog_words else top
                receipt["executed_checks"] += [atlas, upstream]
                receipt["unexecuted_checks"], receipt["status"] = [], "passed"
            return change

        catalog_words = ("passed", "failed", "not_run", "not_available", "not_applicable", "error", "skipped")

        def required_check_failed_at_top_level_only(doc):  # `checks` 里照旧写 passed，顶层另列一份 failed
            doc["receipt"]["slot_pin"] = {"status": "failed", "detail": "x"}

        status, unknown, unreadable = "receipt_status", "receipt_items_unknown_status", "receipt_items_unreadable"
        duplicated = "receipt_items_duplicated"
        # 名字: (改法, 期望状态, 期望原因代码里的字段, 同时对不上的其它字段)
        cases = {
            "all_executed_and_passed": (everything_ran, "passed", None, ()),
            "plain_passed_with_unexecuted_items_listed": (put("receipt.status", "passed"), "failed", status, ()),
            "status_not_run": (put("receipt.status", "not_run"), "failed", status, ()),
            "status_failed": (put("receipt.status", "failed"), "failed", status, ()),
            "status_unknown_word": (put("receipt.status", "ok"), "failed", status, ()),
            "required_only_status_with_nothing_unexecuted": (lambda d: (everything_ran(d), put("receipt.status", "required_checks_passed")(d)),
                                                             "failed", status, ()),
            "a_required_check_failed": (put("receipt.checks.4.status", "failed"), "failed", "required_checks_not_passed", ("receipt_items_failed",)),
            "a_required_check_not_run": (put("receipt.checks.0.status", "not_run"), "failed", "required_checks_not_passed",
                                         ("unexecuted_checks_listed", "executed_checks_listed")),
            "a_required_check_dropped": (drops_a_required_check, "failed", "required_checks_not_passed", ()),
            "a_required_check_listed_twice_passed_and_not_run": (required_check_passed_and_not_run, "failed", "required_checks_not_passed",
                                                                 ("receipt_items_duplicated",)),
            "an_additional_item_failed": (put(f"receipt.{atlas}.status", "failed"), "failed", "receipt_items_failed",
                                          ("unexecuted_checks_listed", "executed_checks_listed")),
            # 顶层清单说没有未执行项、状态写 passed：期望的状态取自逐项读到的内容，清空清单改不了它
            "unexecuted_items_hidden_from_the_list": (hides_the_unexecuted, "failed", status, ("unexecuted_checks_listed",)),
            "one_unexecuted_item_left_out_of_the_list": (lambda d: d["receipt"]["unexecuted_checks"].pop(), "failed", "unexecuted_checks_listed", ()),
            "no_coverage_lists_at_all": (lambda d: d["receipt"].pop("unexecuted_checks"), "failed", None, ()),
            # 既不是通过、也不是“没有执行”的状态，不会被漏过去
            "plain_passed_with_an_item_in_error": (plain_passed_but("error"), "failed", status, (unknown,)),
            "plain_passed_with_an_item_skipped": (plain_passed_but("skipped"), "failed", status, (unknown,)),
            "plain_passed_with_an_item_not_applicable": (plain_passed_but("not_applicable"), "failed", status, ()),
            "plain_passed_with_both_items_not_applicable": (both_not_applicable, "failed", status, ()),
            "plain_passed_with_both_items_as_bare_strings": (both_as_bare_strings, "failed", status, (unreadable,)),
            "plain_passed_with_both_items_removed": (both_removed, "failed", status, (unreadable,)),
            "required_only_with_an_item_timed_out_and_unlisted": (unlisted("timeout"), "failed", unknown, ()),
            "required_only_with_an_item_as_a_bare_string": (one_as_bare_string, "failed", unreadable, ()),
            "an_extra_check_skipped": (lambda d: d["receipt"]["checks"].append({"id": "extra", "status": "skipped", "detail": "x"}),
                                       "failed", unknown, ()),
            "an_extra_check_without_a_status": (lambda d: d["receipt"]["checks"].append({"id": "extra"}), "failed", unreadable, ()),
            "a_check_that_is_not_an_object": (lambda d: d["receipt"]["checks"].append("slot_pin: passed"), "failed", unreadable, ()),
            "the_same_id_read_twice": (same_id_twice, "failed", "receipt_items_duplicated", ()),
            # 同一个编号写了两处：`checks` 里一份 passed，顶层单列一份。两处都读，`checks` 里的那份盖不住顶层的
            "in_both_forms_top_level_not_executed": (in_both_forms("not_run", "not_available"), "failed", status,
                                                     (duplicated, "unexecuted_checks_listed")),
            "in_both_forms_top_level_failed": (in_both_forms("failed", "failed"), "failed", status,
                                               ("receipt_items_failed", duplicated, "executed_checks_listed")),
            "in_both_forms_top_level_unknown_words": (in_both_forms("error", "skipped"), "failed", status, (unknown, duplicated)),
            "in_both_forms_top_level_bare_strings": (in_both_forms("没有执行", "不可用"), "failed", status, (unreadable,)),
            "in_both_forms_both_passed": (in_both_forms("passed", "passed"), "failed", duplicated, ("executed_checks_listed",)),
            "a_required_check_failed_at_top_level_only": (required_check_failed_at_top_level_only, "failed", "required_checks_not_passed",
                                                          ("receipt_items_failed", duplicated, "executed_checks_listed")),
            # 顶层清单与逐项读到的不是同一批
            "executed_checks_emptied": (put("receipt.executed_checks", []), "failed", "executed_checks_listed", ()),
            "executed_checks_also_lists_the_unexecuted": (lambda d: d["receipt"]["executed_checks"].extend([atlas, upstream]),
                                                          "failed", "executed_checks_listed", ()),
            "listed_unexecuted_entries_say_passed": (listed_entries_say_passed, "failed", "unexecuted_checks_listed", ()),
            "a_not_applicable_item_not_listed_as_such": (one_not_applicable(False), "failed", "not_applicable_checks_listed", ()),
            # 不适用项如实列出、状态只说“必过项全过”：没有多说，通过；它在报告里照样列为不是 passed 的子项
            "a_not_applicable_item_listed_under_required_only": (one_not_applicable(True), "passed", None, ()),
        }
        for number, (name, (change, want, field, also)) in enumerate(cases.items()):
            with self.subTest(case=name):
                code = None if want == "passed" else f"expectation_mismatch:{field}" if field else "output_unparseable"
                rep = self.world(f"r{number}", tweak={"after": {INT1_CLI + " recheck": as_int1_prints_it(change)}}).report("run")
                got = self.assert_step(rep, "int1.recheck", want, code)
                bad = {e["field"]: e["actual"] for e in got["expectations"] if not e["ok"]}
                self.assertEqual(set(bad), {field, *also} if want == "failed" and field else set())
                text = report.render_markdown(rep)
                if want == "failed":
                    self.assertEqual(report.exit_code_for(rep), 1)
                    self.assert_step(rep, "int1.score_replay", "not_available", "dependency_not_passed:int1.recheck")
                    self.assert_step(rep, "chain.candidate", "not_available", "dependency_not_passed:int1.recheck")
                    self.assertNotIn("（回执里每一项都执行并通过）", text)
                    pair = (rep, self.world(f"r{number}b", tweak={"after": {INT1_CLI + " recheck": as_int1_prints_it(change)}}).report("run", role="rerunner"))
                    sessions = decide.decide(pair[0], DecideTests.met(*pair), pair[1], DecideTests.DAY, today=DecideTests.DAY)["sessions"]
                    self.assertEqual({v["decision"] for v in sessions.values()}, {"no_go"})
                    self.assertIn("step_failed:int1.recheck", {b["code"] for b in sessions["two_round"]["blockers"]})
                if name == "all_executed_and_passed":
                    self.assertEqual((got["outputs"]["receipt_status"], got["outputs"]["receipt_coverage"]["unexecuted_checks"]), ("passed", []))
                    self.assertEqual((got["outputs"]["receipt_checks"]["not_passed"], got["outputs"]["receipt_checks"]["unreadable"]), ([], []))
                    self.assertIn("回执状态 `passed`（回执里每一项都执行并通过）", text)
                    # 只有 recheck 这一条命令改口说整体通过，INT-1 别处（计分、导出清单、重放）说的还是原来的状态：链在第 4 跳断开
                    self.assert_step(rep, "chain.candidate", "failed", "chain_broken:4_fixed_source_recheck")
                if name == "a_required_check_dropped":
                    self.assertEqual(bad, {"required_checks_not_passed": ["kernel_text_bridge"]})  # 清单固定的必过项，回执自己删不掉
                if name == "plain_passed_with_an_item_in_error":
                    self.assertEqual(bad, {status: "passed", unknown: [f"{atlas}=error"]})
                    self.assertIn("回执状态 `passed`（**回执自己这样写，但工具逐项读到的不是每一项都执行并通过**）", text)
                    self.assertIn(f"状态不是 `passed` 的子项 1 个：`{atlas}` = `error`", text)
                if name in ("plain_passed_with_both_items_as_bare_strings", "plain_passed_with_both_items_removed"):
                    self.assertEqual(bad, {status: "passed", unreadable: [atlas, upstream]})
                    self.assertEqual(got["outputs"]["receipt_checks"]["unreadable"], [atlas, upstream])
                    self.assertIn(f"点了名却读不出状态的子项 2 个**（回执里没有、不是对象，或状态不是字符串）：`{atlas}`、`{upstream}`", text)
                if name == "a_check_that_is_not_an_object":
                    self.assertEqual(bad, {unreadable: ["checks[7]"]})
                if name == "in_both_forms_top_level_not_executed":
                    # 期望的状态从两处读到的全部内容推出：顶层那两份没有执行，所以只能是“必过项全过”，回执写 passed 对不上
                    self.assertEqual(bad, {status: "passed", duplicated: [atlas, upstream],
                                           "unexecuted_checks_listed": []})
                    self.assertEqual(got["outputs"]["receipt_checks"], {
                        "listed": 9, "passed": 9, "unreadable": [], "duplicated": [atlas, upstream],
                        "not_passed": [{"check": atlas, "status": "not_run", "reason": "pm-atlas re-index not supplied"},
                                       {"check": upstream, "status": "not_available", "reason": "PR #58 未合入 dev"}]})
                    self.assertIn("回执状态 `passed`（**回执自己这样写，但工具逐项读到的不是每一项都执行并通过**）", text)
                    self.assertIn(f"状态不是 `passed` 的子项 2 个：`{atlas}` = `not_run`；`{upstream}` = `not_available`", text)
                    self.assertIn(f"**读到不止一次的编号 2 个**（`checks` 里写了两遍，或 `checks` 里一份、顶层又单列一份；"
                                  f"两处的状态都算进去了）：`{atlas}`、`{upstream}`", text)
                if name == "in_both_forms_top_level_failed":
                    self.assertEqual(bad["receipt_items_failed"], [atlas, upstream])
                if name == "in_both_forms_top_level_bare_strings":
                    self.assertEqual(bad, {status: "passed", unreadable: [atlas, upstream]})
                if name == "in_both_forms_both_passed":
                    # 两处都写 passed：没有哪一份说得比另一份多，但一个子项只能用一种写法，这一步仍然不通过
                    self.assertEqual((bad[duplicated], got["outputs"]["receipt_checks"]["not_passed"]), ([atlas, upstream], []))
                    self.assertIn("回执状态 `passed`（**回执自己这样写，但工具逐项读到的不是每一项都执行并通过**）", text)
                if name == "a_required_check_failed_at_top_level_only":
                    self.assertEqual((bad["required_checks_not_passed"], bad[duplicated]), (["slot_pin"], ["slot_pin"]))
                if name == "listed_unexecuted_entries_say_passed":
                    self.assertEqual(bad, {"unexecuted_checks_listed": [f"{atlas}=passed", f"{upstream}=passed"]})
                if name == "a_not_applicable_item_listed_under_required_only":
                    self.assertEqual([x["check"] for x in got["outputs"]["receipt_checks"]["not_passed"]], [atlas, upstream])
                    self.assertIn("回执状态 `required_checks_passed`（只说必过项全过，**不是整体通过**）", text)
                    self.assertIn(f"不适用项 1 个：`{atlas}`", text)
        self.assertEqual(catalog.INT1_ADDITIONAL_CHECKS, ("atlas_entries_binding", "upstream_recheck_from_source"))
        # 只在 `checks` 里出现、顶层没有同名对象的编号（必过项平时就是这样）读一次，不算重复，也不算读不出
        items, missing = steps.receipt_items(fake_receipt())
        self.assertEqual(([x["check"] for x in items], missing), ([*catalog.INT1_REQUIRED_CHECKS, atlas, upstream], []))
        # 两处写法并存的回执，再把 INT-1 另外三处（运行状态与计分、导出清单、重放计分）也都改成“整体通过”：
        # 候选链四处一致了，第 14 步仍然不通过，判定是 no_go。此前这样的一组输出 26 步全过，签认之后能得到 go。
        say_passed = lambda d: d["fixed_source_recheck"].update(receipt_status="passed")
        scored_on_passed = lambda d: d["scores"]["hb-full"]["recheck"].update(status="passed")

        def everywhere(top_atlas, top_upstream) -> dict:
            return {"after": {
                INT1_CLI + " run": lambda a, c, o, e: edits_file("--out-dir", "int1-scores.json", scored_on_passed)(
                    a, *edits_file("--out-dir", "run-status.json", say_passed)(a, c, o, e)),
                INT1_CLI + " recheck": as_int1_prints_it(in_both_forms(top_atlas, top_upstream)),
                INT1_CLI + " export-inputs": edits_file("--out-dir", "inputs-manifest.json", put("candidates.0.expected_recheck_status", "passed")),
                INT1_CLI + " score": edits_stdout(put("recheck.status", "passed"))}}

        for number, tops in enumerate((("not_run", "not_available"), ("failed", "failed"))):
            with self.subTest(everywhere=tops):
                pair = [self.world(f"e{number}{side}", tweak=everywhere(*tops)).report("run", role=role)
                        for side, role in (("a", "assembler"), ("b", "rerunner"))]
                self.assert_step(pair[0], "int1.run", "passed")
                self.assert_step(pair[0], "int1.recheck", "failed", "expectation_mismatch:receipt_status")
                self.assert_step(pair[0], "chain.candidate", "not_available", "dependency_not_passed:int1.recheck")
                self.assertNotIn("（回执里每一项都执行并通过）", report.render_markdown(pair[0]))
                sessions = decide.decide(pair[0], DecideTests.met(*pair), pair[1], DecideTests.DAY, today=DecideTests.DAY)["sessions"]
                self.assertEqual({v["decision"] for v in sessions.values()}, {"no_go"})
                self.assertIn("step_failed:int1.recheck", {b["code"] for b in sessions["two_round"]["blockers"]})
        # 退出码 3 只有在内核导出取自证据包文件（没有槽位 Lean）时才是“不可用”；取自现场还以 3 退出，是必过项没有执行
        rep = self.world("x3", tweak={"after": {INT1_CLI + " recheck": exits(3)}}).report("run")
        self.assert_step(rep, "int1.recheck", "failed", "nonzero_exit:3")
        offline = self.world("off", lean=False).report("run")
        got = self.assert_step(offline, "int1.recheck", "not_available", "lean_unavailable")
        self.assertEqual((got["exit_code"], got["outputs"]["kernel_card_source"], got["outputs"]["receipt_status"]),
                         (3, "committed_artifact", "required_checks_passed"))

    def test_int1_own_account_of_the_recheck_must_agree_with_itself(self) -> None:
        """INT-1 输出的 `fixed_source_recheck` 只转录、不改判，但它与同一份输出里别处的说法要对得上：
        它自己报图谱核对 `failed`、或转述的回执状态与回执不同而命令仍以 0 退出时，转录它的那一步不能是 passed。"""
        scope_status = "fixed_source_recheck.receipt_status"
        atlas_status = "fixed_source_recheck.atlas_entries_binding_this_run.status"
        in_stdout, in_status = (lambda change: edits_stdout(change)), (lambda change: edits_file("--out-dir", "run-status.json", change))
        in_scores = lambda change: edits_file("--out-dir", "int1-scores.json", change)
        cases = [
            ("int1.recheck", "recheck", in_stdout(put("fixed_source_recheck.atlas_entries_binding_this_run.status", "failed")), atlas_status, "failed"),
            ("int1.recheck", "recheck", in_stdout(put("fixed_source_recheck.atlas_entries_binding_this_run.status", "error")), atlas_status, "error"),
            ("int1.recheck", "recheck", in_stdout(put("fixed_source_recheck.atlas_entries_binding_this_run", None)), atlas_status, None),
            ("int1.recheck", "recheck", in_stdout(put("fixed_source_recheck.receipt_status", "passed")), scope_status, "passed"),
            ("int1.recheck", "recheck", in_stdout(lambda d: d.pop("fixed_source_recheck")), scope_status, None),
            ("int1.run", "run", in_status(put("fixed_source_recheck.atlas_entries_binding_this_run.status", "failed")), atlas_status, "failed"),
            ("int1.run", "run", in_status(put("fixed_source_recheck.receipt_status", "passed")), scope_status, "passed"),
            ("int1.run", "run", in_status(lambda d: d.pop("fixed_source_recheck")), scope_status, None),
            # 这条候选的计分所依据的回执是 failed，运行状态却转述成必过项全过
            ("int1.run", "run", in_scores(put("scores.hb-full.recheck.status", "failed")), scope_status, "required_checks_passed"),
            ("int1.run", "run", in_scores(lambda d: d["scores"]["hb-full"].pop("recheck")), scope_status, "required_checks_passed"),
        ]
        for number, (step_id, sub, hook, field, actual) in enumerate(cases):
            with self.subTest(step=step_id, field=field, actual=actual):
                rep = self.world(f"s{number}", tweak={"after": {f"{INT1_CLI} {sub}": hook}}).report("r")
                got = self.assert_step(rep, step_id, "failed", f"expectation_mismatch:{field}")
                self.assertEqual({e["field"]: e["actual"] for e in got["expectations"] if not e["ok"]}[field], actual)
                self.assert_step(rep, "chain.candidate", "not_available", f"dependency_not_passed:{step_id}")
                self.assertEqual(report.exit_code_for(rep), 1)
                self.assertTrue(got["outputs"])  # 失败也照样转录，读报告的人看得到 INT-1 写了什么
        # 两处都缺：不是“两边一致”
        gone = self.world("gone", tweak={"after": {
            INT1_CLI + " run": lambda a, c, o, e: in_scores(lambda d: d["scores"]["hb-full"].pop("recheck"))(
                a, *in_status(lambda d: d.pop("fixed_source_recheck"))(a, c, o, e))}}).report("r")
        self.assert_step(gone, "int1.run", "failed", "expectation_mismatch:" + scope_status)
        # 没有 pm-atlas 时 INT-1 报 not_run：没有执行，照实转录，这两步照常通过
        world = self.world("noatlas")
        del world.env["PM_ATLAS_BIN"]
        bare = world.report("r")
        for step_id in ("int1.run", "int1.recheck"):
            got = self.assert_step(bare, step_id, "passed")
            self.assertEqual(got["outputs"]["fixed_source_recheck"]["atlas_entries_binding_this_run"]["status"], "not_run")
        self.assertEqual(catalog.INT1_ATLAS_THIS_RUN_STATUSES, ("passed", "not_run"))
        # 重放计分与导出清单转述的回执状态只转录，步骤照常通过；与现场回执说法不同，由候选链的第 4 跳发现
        chain_cases = {
            "replay_says_failed": {INT1_CLI + " score": edits_stdout(put("recheck.status", "failed"))},
            "replay_says_passed": {INT1_CLI + " score": edits_stdout(put("recheck.status", "passed"))},
            "replay_says_nothing": {INT1_CLI + " score": edits_stdout(lambda d: d.pop("recheck"))},
            "manifest_expects_passed": {INT1_CLI + " export-inputs": edits_file("--out-dir", "inputs-manifest.json",
                                                                               put("candidates.0.expected_recheck_status", "passed"))},
            "manifest_names_another_receipt": {INT1_CLI + " export-inputs": edits_file("--out-dir", "inputs-manifest.json",
                                                                                      put("candidates.0.recheck_receipt_sha256", NINES))},
        }
        for name, after in chain_cases.items():
            with self.subTest(case=name):
                rep = self.world(name, tweak={"after": after}).report("r")
                self.assert_step(rep, "int1.score_replay", "passed")
                self.assert_step(rep, "int1.export_inputs", "passed")
                chain = self.assert_step(rep, "chain.candidate", "failed", "chain_broken:4_fixed_source_recheck")
                self.assertEqual([h["hop"] for h in chain["outputs"]["hops"] if not h["ok"]], ["4_fixed_source_recheck"])
        hop = self.step(self.world("ok").report("r"), "chain.candidate")["outputs"]["hops"][3]
        self.assertEqual({k: v for k, v in hop["digests"].items() if k.endswith("status")}, {
            "receipt_status": "required_checks_passed", "score_recheck_status": "required_checks_passed",
            "exported_recheck_status": "required_checks_passed", "score_replay_recheck_status": "required_checks_passed"})
        self.assertEqual(hop["digests"]["exported_inputs"], RECEIPTS["source_recheck_sha256"])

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


SYNTHETIC = "test_synthetic_int4"
# 合成的测试文件：一条普通用例，一条缺 pm-atlas 时跳过，一条要建符号链接。不会被导入或执行，只给扫描读。
SYNTHETIC_SOURCE = ("import os, unittest\n\n"
                    "class T(unittest.TestCase):\n"
                    "    def test_plain(self):\n        pass\n"
                    "    def test_needs_binary(self):\n"
                    "        if not os.environ.get('PM_ATLAS_BIN'):\n            self.skipTest('PM_ATLAS_BIN 未设置')\n"
                    "    def test_link(self):\n        os.symlink('a', 'b')\n")
NEEDS_BINARY, LINK = f"{SYNTHETIC}.T.test_needs_binary", f"{SYNTHETIC}.T.test_link"


def synthetic_module(module: str, bodies: dict[str, str] | None = None) -> str:
    """按本单的清单为一个测试模块合成源码：清单里它的每个编号都有同名的类和方法。

    方法体默认只有一句 skipTest（扫描只看到 skip，不需要清单声明什么）；`bodies` 给 {编号: 方法体} 时用给的那一句。
    这样合成的树相对真实清单是完整的，再按用例的需要改掉一处。
    """
    classes: dict[str, list[str]] = {}
    for entry in load_json(PKG / "gated_tests.json")["tests"]:
        parts = entry["id"].split(".")
        if parts[0] == module:
            classes.setdefault(parts[1], []).append(parts[2] if len(parts) == 3 else "test_whole_class")
    lines = ["import os, unittest", ""]
    for name, methods in classes.items():
        lines.append(f"class {name}(unittest.TestCase):")
        for method in methods:
            body = (bodies or {}).get(f"{module}.{name}.{method}", "self.skipTest('synthetic')")
            lines += [f"    def {method}(self):", f"        {body}"]
        lines.append("")
    return "\n".join(lines)


class CatalogueCompletenessTests(Base):
    """门控清单是否完整，是总装时对着被总装的检出核对的事，不是仓库 CI 的不变量。

    这里的用例都在合成的测试树上跑：扫描与对照（`gate_scan`）、第 11 步的状态、报告、对齐、判定和 `check-catalogue`。
    仓库里别人的测试文件增删、改名带门控的用例，不会让这些用例变红；它会让下一次总装的第 11 步失败并点名。
    """

    def tree(self, files: dict[str, str], name: str = "tree") -> Path:
        root = self.tmp / name
        root.mkdir()
        for file, source in files.items():
            (root / file).write_text(source, encoding="utf-8")
        return root

    @staticmethod
    def catalogue(*tests: dict, **exceptions) -> dict:
        return {"tests": [{"group": "g", **t} for t in tests], "scan_exceptions": exceptions}

    @staticmethod
    def lone_entry() -> dict:
        """真实清单里独占一个测试模块、按方法收录、没有声明符号链接的第一条：给它合成一个文件不会牵动别的条目。"""
        tests = load_json(PKG / "gated_tests.json")["tests"]
        modules = [t["id"].split(".")[0] for t in tests]
        return next(t for t in tests if modules.count(t["id"].split(".")[0]) == 1 and t["id"].count(".") == 2
                    and "symlink" not in t["gate"].split("+") + t.get("silent_gates", []))

    # ---- 扫描与对照（纯函数，清单也是合成的）

    def test_scan_is_complete_when_every_gated_test_seen_is_catalogued_with_what_it_touches(self) -> None:
        tree = self.tree({f"{SYNTHETIC}.py": SYNTHETIC_SOURCE, "helper.py": "import os\nos.symlink\n", "test_plain_int4.py": "x = 1\n"})
        complete = [
            self.catalogue({"id": NEEDS_BINARY, "gate": "PM_ATLAS_BIN"}, {"id": LINK, "gate": "symlink"}),
            self.catalogue({"id": NEEDS_BINARY, "gate": "PM_ATLAS_BIN"}, {"id": LINK, "gate": "symlink+hardlink"}),  # 几个条件用 + 连起来
            self.catalogue({"id": NEEDS_BINARY, "gate": "none", "silent_gates": ["PM_ATLAS_BIN"]}, {"id": LINK, "gate": "none", "silent_gates": ["symlink"]}),
            self.catalogue({"id": f"{SYNTHETIC}.T", "gate": "lean"}),  # 整类收录：类里的用例都算在清单里，不逐条核对门控
        ]
        for number, doc in enumerate(complete):
            with self.subTest(catalogue=number):
                scan = gate_scan.check_catalogue(doc, tree)
                self.assertIs(scan["complete"], True)
                self.assertEqual([scan[k] for k in ("uncatalogued", "undeclared_signs", "ids_not_found", "unreadable_files", "stale_exceptions")],
                                 [[], [], [], [], []])
                self.assertEqual((scan["files_scanned"], scan["gated_tests_seen"], scan["catalogue_entries"]), (2, 2, len(doc["tests"])))
                self.assertEqual((gate_scan.gap_count(scan), gate_scan.scan_gaps(scan)), (0, []))
        self.assertEqual(scan["schema"], "pm725.assembly.gate-scan/v1")
        self.assertEqual(scan["scanned"], "tests/test_*.py")  # 只扫 test_*.py：helper.py 不在范围内

    def test_a_gated_test_that_is_not_catalogued_makes_the_catalogue_incomplete_and_is_named(self) -> None:
        tree = self.tree({f"{SYNTHETIC}.py": SYNTHETIC_SOURCE})
        scan = gate_scan.check_catalogue(self.catalogue({"id": NEEDS_BINARY, "gate": "PM_ATLAS_BIN"}), tree)
        self.assertIs(scan["complete"], False)
        self.assertEqual(scan["uncatalogued"], [{"id": LINK, "signs": ["symlink"]}])
        self.assertEqual((scan["undeclared_signs"], gate_scan.gap_count(scan)), ([], 1))
        self.assertEqual([code for code, _ in gate_scan.scan_gaps(scan)], [f"gated_test_uncatalogued:{LINK}"])
        nothing = gate_scan.check_catalogue(self.catalogue(), tree)
        self.assertEqual(nothing["uncatalogued"], [{"id": LINK, "signs": ["symlink"]}, {"id": NEEDS_BINARY, "signs": ["PM_ATLAS_BIN", "skip"]}])
        self.assertIn(f"UNCATALOGUED {LINK}  signs: symlink", gate_scan.render_text(nothing))
        self.assertIn("VERDICT incomplete: 门控清单有 2 处不完整", gate_scan.render_text(nothing))

    def test_a_catalogued_test_must_declare_the_binary_or_symlink_it_touches(self) -> None:
        tree = self.tree({f"{SYNTHETIC}.py": SYNTHETIC_SOURCE})
        # 跳过本身不用声明；碰到的二进制和符号链接必须写在 gate 或 silent_gates 里
        scan = gate_scan.check_catalogue(self.catalogue({"id": NEEDS_BINARY, "gate": "lean"}, {"id": LINK, "gate": "hardlink", "silent_gates": ["PM_MATH_CORE_BIN"]}), tree)
        self.assertIs(scan["complete"], False)
        self.assertEqual(scan["undeclared_signs"], [{"id": LINK, "signs": ["symlink"], "declared": ["PM_MATH_CORE_BIN", "hardlink"]},
                                                    {"id": NEEDS_BINARY, "signs": ["PM_ATLAS_BIN"], "declared": ["lean"]}])
        self.assertEqual(scan["uncatalogued"], [])
        self.assertEqual([code for code, _ in gate_scan.scan_gaps(scan)], [f"gated_sign_undeclared:{LINK}", f"gated_sign_undeclared:{NEEDS_BINARY}"])
        self.assertIn(f"UNDECLARED {NEEDS_BINARY}  signs: PM_ATLAS_BIN  declared: lean", gate_scan.render_text(scan))

    def test_catalogued_ids_that_a_present_test_file_does_not_define_are_listed(self) -> None:
        tree = self.tree({f"{SYNTHETIC}.py": SYNTHETIC_SOURCE})
        entries = [{"id": NEEDS_BINARY, "gate": "PM_ATLAS_BIN"}, {"id": LINK, "gate": "symlink"},
                   {"id": f"{SYNTHETIC}.T.test_renamed", "gate": "lean"}, {"id": f"{SYNTHETIC}.Gone", "gate": "lean"},
                   {"id": "test_not_merged_yet_int4.T.test_x", "gate": "lean"}]  # 测试文件不在：模块还没合入，不算找不到
        scan = gate_scan.check_catalogue(self.catalogue(*entries), tree)
        self.assertEqual(scan["ids_not_found"], [f"{SYNTHETIC}.Gone", f"{SYNTHETIC}.T.test_renamed"])
        self.assertIs(scan["complete"], False)
        self.assertEqual([code for code, _ in gate_scan.scan_gaps(scan)],
                         [f"gated_catalogue_id_not_found:{SYNTHETIC}.Gone", f"gated_catalogue_id_not_found:{SYNTHETIC}.T.test_renamed"])
        self.assertIn(f"ID-NOT-FOUND {SYNTHETIC}.T.test_renamed", gate_scan.render_text(scan))
        # 方法定义在同一个文件的基类里：算在
        inherited = self.tree({f"{SYNTHETIC}.py": "import unittest\n\nclass Shared:\n    def test_shared(self):\n        pass\n\n"
                                                  "class T(Shared, unittest.TestCase):\n    pass\n"}, "inherited")
        self.assertEqual(gate_scan.check_catalogue(self.catalogue({"id": f"{SYNTHETIC}.T.test_shared", "gate": "lean"}), inherited)["ids_not_found"], [])

    def test_exceptions_are_data_with_reasons_and_stale_ones_are_reported_without_changing_the_verdict(self) -> None:
        tree = self.tree({f"{SYNTHETIC}.py": SYNTHETIC_SOURCE, "test_fakes_int4.py": SYNTHETIC_SOURCE})
        why = "合成例外：断言与有没有二进制无关"
        entries = [{"id": NEEDS_BINARY, "gate": "platform:posix"}]
        doc = self.catalogue(*entries, excluded_files=[{"file": "test_fakes_int4.py", "reason": why}],
                             seen_but_not_gated=[{"id": LINK, "reason": why}],
                             stand_in_binary=[{"id": NEEDS_BINARY, "signs": ["PM_ATLAS_BIN"], "reason": why}])
        scan = gate_scan.check_catalogue(doc, tree)
        self.assertEqual((scan["complete"], scan["stale_exceptions"], scan["files_scanned"], scan["files_excluded"], scan["gated_tests_seen"]),
                         (True, [], 1, ["test_fakes_int4.py"], 2))
        self.assertEqual(scan["exceptions"], {"excluded_files": 1, "seen_but_not_gated": 1, "stand_in_binary": 1})
        # 没有例外时，同一棵树不完整：两个文件各一条清单外的用例，另有一处没有声明的二进制
        bare = gate_scan.check_catalogue(self.catalogue(*entries), tree)
        self.assertEqual(([x["id"] for x in bare["uncatalogued"]], [x["id"] for x in bare["undeclared_signs"]]),
                         ([f"test_fakes_int4.T.test_link", f"test_fakes_int4.T.test_needs_binary", LINK], [NEEDS_BINARY]))
        # 对不上的例外条目：只记录，结论不变
        stale = self.catalogue(*entries, {"id": LINK, "gate": "symlink"},
                               seen_but_not_gated=[{"id": f"{SYNTHETIC}.T.test_plain", "reason": why},      # 文件在，扫描在它上面看不到迹象
                                                   {"id": f"{SYNTHETIC}.T.test_gone", "reason": why},       # 文件在，用例已经没有了
                                                   {"id": "test_not_merged_yet_int4.T.test_x", "reason": why}],  # 文件不在：不算过期
                               stand_in_binary=[{"id": NEEDS_BINARY, "signs": ["PM_ATLAS_BIN", "PM_MATH_CORE_BIN"], "reason": why},
                                                {"id": f"{SYNTHETIC}.T.test_elsewhere", "signs": ["PM_ATLAS_BIN"], "reason": why}],
                               excluded_files=[{"file": "test_fakes_int4.py", "reason": why}])
        got = gate_scan.check_catalogue(stale, tree)
        self.assertIs(got["complete"], True)
        self.assertEqual(got["stale_exceptions"], [
            {"id": f"{SYNTHETIC}.T.test_gone", "list": "seen_but_not_gated", "problem": "not_seen_by_scan"},
            {"id": f"{SYNTHETIC}.T.test_plain", "list": "seen_but_not_gated", "problem": "not_seen_by_scan"},
            {"id": f"{SYNTHETIC}.T.test_elsewhere", "list": "stand_in_binary", "problem": "not_in_catalogue"},
            {"id": f"{SYNTHETIC}.T.test_elsewhere", "list": "stand_in_binary", "problem": "not_seen_by_scan"},
            {"id": NEEDS_BINARY, "list": "stand_in_binary", "problem": "sign_not_seen_by_scan"}])
        self.assertEqual((gate_scan.gap_count(got), gate_scan.scan_gaps(got)), (0, []))
        text = gate_scan.render_text(got)
        self.assertIn(f"STALE-EXCEPTION seen_but_not_gated {SYNTHETIC}.T.test_gone: not_seen_by_scan", text)
        self.assertIn("只提示，不影响结论", text)
        self.assertIn("VERDICT complete", text)
        # 例外必须成形并带理由；写坏了是错误，不当成“没有例外”
        broken = [{"seen_but_not_gated": [{"id": LINK}]}, {"seen_but_not_gated": [{"id": LINK, "reason": "  "}]},
                  {"seen_but_not_gated": [LINK]}, {"seen_but_not_gated": {LINK: why}},
                  {"seen_but_not_gated": [{"id": LINK, "reason": why}, {"id": LINK, "reason": why}]},
                  {"excluded_files": [{"id": "test_fakes_int4.py", "reason": why}]},
                  {"stand_in_binary": [{"id": NEEDS_BINARY, "reason": why}]},
                  {"stand_in_binary": [{"id": NEEDS_BINARY, "signs": ["symlink"], "reason": why}]}]
        for number, exceptions in enumerate(broken):
            with self.subTest(broken=number):
                with self.assertRaises(ValueError):
                    gate_scan.check_catalogue(self.catalogue(*entries, **exceptions), tree)
        with self.assertRaises(ValueError):
            gate_scan.check_catalogue({"tests": [], "scan_exceptions": []}, tree)
        self.assertEqual(gate_scan.scan_exceptions({"tests": []}), ({}, {}, {}))  # 没有这一块：没有例外

    def test_a_not_gated_exception_covers_only_the_signs_it_names(self) -> None:
        """`seen_but_not_gated` 写了 `signs` 的条目只豁免那几项：这条用例后来多出跳过或符号链接，多出的照样报出来。"""
        why = "合成例外：断言与有没有二进制无关"
        source = SYNTHETIC_SOURCE + "    def test_placeholder(self):\n        os.environ.get('PM_ATLAS_BIN')\n"
        placeholder = f"{SYNTHETIC}.T.test_placeholder"
        entries = [{"id": NEEDS_BINARY, "gate": "PM_ATLAS_BIN"}, {"id": LINK, "gate": "symlink"}]
        bound = self.catalogue(*entries, seen_but_not_gated=[{"id": placeholder, "signs": ["PM_ATLAS_BIN"], "reason": why}])
        before = gate_scan.check_catalogue(bound, self.tree({f"{SYNTHETIC}.py": source}, "before"))
        self.assertEqual((before["complete"], before["uncatalogued"], before["stale_exceptions"]), (True, [], []))
        # 这条用例后来加了一句真的跳过，又开始建符号链接：多出的两项迹象不在豁免里
        grown = source.replace("os.environ.get('PM_ATLAS_BIN')\n", "if not os.environ.get('PM_ATLAS_BIN'):\n            self.skipTest('x')\n        os.symlink('a', 'b')\n")
        after_tree = self.tree({f"{SYNTHETIC}.py": grown}, "after")
        after = gate_scan.check_catalogue(bound, after_tree)
        self.assertIs(after["complete"], False)
        self.assertEqual(after["uncatalogued"], [{"id": placeholder, "signs": ["skip", "symlink"]}])
        self.assertEqual([code for code, _ in gate_scan.scan_gaps(after)], [f"gated_test_uncatalogued:{placeholder}"])
        self.assertIn(f"UNCATALOGUED {placeholder}  signs: skip, symlink", gate_scan.render_text(after))
        # 不写 signs 的条目照旧整条豁免（旧写法）：同一处改动它看不出来
        unbound = self.catalogue(*entries, seen_but_not_gated=[{"id": placeholder, "reason": why}])
        self.assertEqual(gate_scan.check_catalogue(unbound, after_tree)["uncatalogued"], [])
        self.assertEqual(gate_scan.excused_signs(unbound), {placeholder: None})
        self.assertEqual(gate_scan.excused_signs(bound), {placeholder: {"PM_ATLAS_BIN"}})
        # 豁免的迹象扫描已经看不到（用例不再碰这个变量）：例外过期，只提示
        gone = self.tree({f"{SYNTHETIC}.py": source.replace("os.environ.get('PM_ATLAS_BIN')\n", "self.skipTest('x')\n")}, "gone")
        stale = gate_scan.check_catalogue(bound, gone)
        self.assertEqual(stale["stale_exceptions"], [{"id": placeholder, "list": "seen_but_not_gated", "problem": "sign_not_seen_by_scan"}])
        self.assertEqual(stale["uncatalogued"], [{"id": placeholder, "signs": ["skip"]}])  # 剩下的那句跳过不在豁免里
        # 用例同时在清单里：豁免之外的迹象按清单的声明核对
        listed = self.catalogue(*entries, {"id": placeholder, "gate": "hardlink"},
                                seen_but_not_gated=[{"id": placeholder, "signs": ["PM_ATLAS_BIN"], "reason": why}])
        got = gate_scan.check_catalogue(listed, after_tree)
        self.assertEqual((got["uncatalogued"], got["undeclared_signs"]),
                         ([], [{"id": placeholder, "signs": ["symlink"], "declared": ["hardlink"]}]))
        # signs 写坏了是错误
        for number, signs in enumerate(([], "PM_ATLAS_BIN", ["lean"], ["PM_ATLAS_BIN", "PM_ATLAS_BIN"], [1], {"PM_ATLAS_BIN": True})):
            with self.subTest(broken=number):
                with self.assertRaises(ValueError):
                    gate_scan.check_catalogue(self.catalogue(*entries, seen_but_not_gated=[{"id": placeholder, "signs": signs, "reason": why}]), after_tree)
        # 本单自己的清单：每一条都写了 signs（没有整条豁免的）
        shipped = gate_scan.excused_signs(load_json(PKG / "gated_tests.json"))
        self.assertEqual(len(shipped), 4)
        self.assertTrue(all(signs == {"PM_ATLAS_BIN"} for signs in shipped.values()), shipped)

    def test_catalogue_ids_whose_test_file_is_absent_are_listed_and_an_empty_scan_is_not_proof(self) -> None:
        """`check-catalogue` 只做扫描，没有探针兜着：没有东西可对时不报“完整”，退出码不是 0。"""
        entries = [{"id": NEEDS_BINARY, "gate": "PM_ATLAS_BIN"}, {"id": LINK, "gate": "symlink"}]
        absent = [{"id": "test_not_here_int4.T.test_x", "gate": "lean"}, {"id": "test_also_not_here_int4.Whole", "gate": "lean"}]
        tree = self.tree({f"{SYNTHETIC}.py": SYNTHETIC_SOURCE})
        full = gate_scan.check_catalogue(self.catalogue(*entries), tree)
        self.assertEqual((full["ids_without_test_file"], full["complete"], gate_scan.confirmed_complete(full)), ([], True, True))
        # 清单里有编号所在的文件不在：complete 不变（总装时由探针逐条记 test_not_on_this_sha），但单凭扫描不算核对过
        partial = gate_scan.check_catalogue(self.catalogue(*entries, *absent), tree)
        self.assertEqual(partial["ids_without_test_file"], ["test_also_not_here_int4.Whole", "test_not_here_int4.T.test_x"])
        self.assertEqual((partial["complete"], partial["ids_not_found"], gate_scan.scan_gaps(partial)), (True, [], []))
        self.assertIs(gate_scan.confirmed_complete(partial), False)
        text = gate_scan.render_text(partial)
        self.assertIn("NO-TEST-FILE test_not_here_int4.T.test_x", text)
        self.assertIn("VERDICT incomplete: 清单里有 2 个编号所在的测试文件不在扫描的目录里", text)
        self.assertNotIn("VERDICT complete", text)
        # 读不了的文件是“在”的：它已经按读不了报过，不再算成文件不在
        unreadable = self.tree({f"{SYNTHETIC}.py": "def broken(:\n"}, "unreadable")
        got = gate_scan.check_catalogue(self.catalogue(*entries), unreadable)
        self.assertEqual((got["ids_without_test_file"], got["unreadable_files"], got["complete"]), ([], [f"{SYNTHETIC}.py"], False))
        # 空目录、没有 test_*.py 的目录、文件全在不扫描名单里：一个文件都没有扫描到
        empty = self.tree({}, "empty")
        unrelated = self.tree({"helper.py": "x = 1\n", "notes.md": "x\n"}, "unrelated")
        excluded_only = self.catalogue(excluded_files=[{"file": f"{SYNTHETIC}.py", "reason": "合成例外：整个文件不扫描"}])
        for name, doc, where in (("empty", self.catalogue(*entries), empty), ("unrelated", self.catalogue(*entries), unrelated),
                                 ("no_entries", self.catalogue(), empty), ("all_excluded", excluded_only, tree)):
            with self.subTest(tree=name):
                scan = gate_scan.check_catalogue(doc, where)
                self.assertEqual((scan["files_scanned"], scan["complete"], gate_scan.confirmed_complete(scan)), (0, True, False))
                text = gate_scan.render_text(scan)
                self.assertNotIn("VERDICT complete", text)
                if not scan["ids_without_test_file"]:
                    self.assertIn("VERDICT incomplete: 一个测试文件都没有扫描到", text)
        # 命令行：退出码 1，文字里写明扫描的是哪个目录；--json 仍是那一块，不含路径
        both, listed = self.tmp / "both.json", self.tmp / "listed.json"
        write_json(both, self.catalogue(*entries))
        write_json(listed, self.catalogue(*entries, *absent))
        for name, argv, sentence in (("empty", ["--tests-dir", str(empty), "--catalogue", str(both)], "一个测试文件都没有扫描到"),
                                     ("unrelated", ["--tests-dir", str(unrelated), "--catalogue", str(both)], "一个测试文件都没有扫描到"),
                                     ("absent_file", ["--tests-dir", str(tree), "--catalogue", str(listed)], "2 个编号所在的测试文件不在扫描的目录里")):
            with self.subTest(cli=name):
                code, out, err = self.check(*argv)
                self.assertEqual((code, err), (1, ""))
                self.assertIn(f"VERDICT incomplete: ", out)
                self.assertIn(sentence, out)
                self.assertNotIn("VERDICT complete", out)
                self.assertEqual(out.splitlines()[0], f"tests dir: {argv[1]}")
                code, out, _ = self.check(*argv, "--json")
                self.assertEqual(code, 1)
                self.assertNotIn(str(self.tmp), out)
                self.assertEqual(json.loads(out), gate_scan.check_catalogue(load_json(Path(argv[3])), Path(argv[1])))
        code, out, _ = self.check("--tests-dir", str(tree), "--catalogue", str(both))
        self.assertEqual((code, out.splitlines()[0]), (0, f"tests dir: {tree}"))
        # 没有这一项的旧扫描结果仍然读得了（按没有这样的编号读）
        old = {k: v for k, v in full.items() if k != "ids_without_test_file"}
        self.assertEqual((gate_scan.scan_gaps(old), gate_scan.confirmed_complete(old)), ([], True))
        self.assertIn("VERDICT complete", gate_scan.render_text(old))

    def test_a_test_file_that_cannot_be_read_is_never_taken_as_having_no_gated_tests(self) -> None:
        tree = self.tree({f"{SYNTHETIC}.py": SYNTHETIC_SOURCE, "test_broken_int4.py": "class T(:\n    pass\n"})
        (tree / "test_binary_int4.py").write_bytes(b"x = '\xff\xfe'\n")
        doc = self.catalogue({"id": NEEDS_BINARY, "gate": "PM_ATLAS_BIN"}, {"id": LINK, "gate": "symlink"},
                             {"id": "test_broken_int4.T.test_x", "gate": "lean"})
        scan = gate_scan.check_catalogue(doc, tree)
        self.assertEqual((scan["complete"], scan["unreadable_files"], scan["files_scanned"]), (False, ["test_binary_int4.py", "test_broken_int4.py"], 1))
        self.assertEqual(scan["ids_not_found"], [])  # 读不了的文件里有没有那个编号，不知道；已经按读不了记了一次
        self.assertEqual([code for code, _ in gate_scan.scan_gaps(scan)],
                         ["gated_scan_file_unreadable:test_binary_int4.py", "gated_scan_file_unreadable:test_broken_int4.py"])
        self.assertIn("UNREADABLE test_broken_int4.py", gate_scan.render_text(scan))
        with self.assertRaises(OSError):
            gate_scan.check_catalogue(doc, tree / "no-such-directory")

    def test_scan_output_is_sorted_path_free_and_changes_when_the_tree_changes(self) -> None:
        names = ["test_b_int4.py", "test_a_int4.py", "test_c_int4.py"]
        one = self.tree({name: SYNTHETIC_SOURCE for name in names}, "one")
        two = self.tree({name: SYNTHETIC_SOURCE for name in reversed(names)}, "two")
        first, second = gate_scan.check_catalogue(self.catalogue(), one), gate_scan.check_catalogue(self.catalogue(), two)
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))
        ids = [x["id"] for x in first["uncatalogued"]]
        self.assertEqual((ids, len(ids)), (sorted(ids), 6))
        self.assertTrue(all(x["signs"] == sorted(x["signs"]) for x in first["uncatalogued"]))
        text = json.dumps(first, ensure_ascii=False)
        for needle in (str(self.tmp), self.tmp.as_posix(), "one"):
            self.assertNotIn(needle, text)
        # 同样的三份清单、不同的测试树：摘要不同，两份报告因此对不上
        (two / "test_c_int4.py").write_text(SYNTHETIC_SOURCE.replace("os.symlink('a', 'b')", "os.environ['PM_PARITY_LAB_BIN']"), encoding="utf-8")
        changed = gate_scan.check_catalogue(self.catalogue(), two)
        self.assertNotEqual(changed["seen_sha256"], first["seen_sha256"])
        self.assertEqual(changed["gated_tests_seen"], first["gated_tests_seen"])

    def test_scan_results_that_are_missing_or_inconsistent_are_unreadable_not_complete(self) -> None:
        good = gate_scan.check_catalogue(self.catalogue(), self.tree({f"{SYNTHETIC}.py": SYNTHETIC_SOURCE}))
        self.assertEqual(len(gate_scan.scan_gaps(good)), 2)
        cases = [None, {}, [], "complete", {**good, "schema": "other"}, {**good, "complete": True}, {**good, "complete": "no"},
                 {k: v for k, v in good.items() if k != "ids_not_found"}, {**good, "uncatalogued": None}, {**good, "uncatalogued": ["x"]},
                 {**good, "uncatalogued": [{"id": "x"}]}, {**good, "unreadable_files": [1]}, {**good, "uncatalogued": [], "complete": False},
                 {k: v for k, v in good.items() if k != "stale_exceptions"}]
        for number, scan in enumerate(cases):
            with self.subTest(case=number):
                self.assertIsNone(gate_scan.scan_gaps(scan))

    # ---- 第 11 步、报告、对齐、判定（假进程；测试树是合成的，清单是本单自己的那一份）

    def decisions(self, rep: dict, rerun: dict | None = None) -> dict:
        got = decide.decide(rep, DecideTests.met(rep, rerun), rerun, DecideTests.DAY, today=DecideTests.DAY)
        return {name: (s["decision"], [b["code"] for b in s["blockers"]]) for name, s in got["sessions"].items()}

    def test_a_complete_catalogue_is_recorded_in_the_report_and_the_step_passes(self) -> None:
        lone = self.lone_entry()
        module = lone["id"].split(".")[0]
        for name, tests in (("empty", {}), ("consistent", {f"{module}.py": synthetic_module(module), "test_plain_int4.py": "x = 1\n"})):
            with self.subTest(tree=name):
                rep = self.world(name, tests=tests).report("r")
                got = self.assert_step(rep, "tests.gated", "passed")
                scan = got["outputs"]["catalogue_scan"]
                self.assertEqual((scan["complete"], scan["files_scanned"], scan["gated_tests_seen"]), (True, len(tests), 1 if tests else 0))
                self.assertEqual(gate_scan.scan_gaps(scan), [])
                self.assertEqual(rep["deterministic"]["totals"]["gated_catalogue_scan"],
                                 {"complete": True, "files_scanned": len(tests), "gated_tests_seen": 1 if tests else 0, "uncatalogued": 0,
                                  "undeclared_signs": 0, "ids_not_found": 0, "unreadable_files": 0, "stale_exceptions": 0})
                self.assertEqual(report.exit_code_for(rep), 0)
                # 0.8.0 起报告多了扫描这一块；0.9.0 改的是 INT-2、INT-3 的步骤；0.10.0 起扫描结果多了 ids_without_test_file；
                # 0.11.0 起跳过的次数与被跳过的用例数分开报，探针一条用例只写一条结果；
                # 0.12.0 起文档字符串那一行不当开头行读，旧写法里接在同一行的开头行认得出，INT-3 一条用例的 gate 多了硬链接
                self.assertEqual(rep["deterministic"]["tool_version"], "pm725-assembly/0.12.0")
                # 合成的树里只有一个测试模块：清单里别的编号所在的文件都不在。这不改“完整”，报告逐条写明
                absent = scan["ids_without_test_file"]
                self.assertEqual(len(absent), len(load_json(PKG / "gated_tests.json")["tests"]) - (1 if tests else 0))
                self.assertNotIn(lone["id"], absent if tests else [])
                self.assertIs(gate_scan.confirmed_complete(scan), False)  # 只凭这一遍扫描不能说完整；这一步通过靠的是探针逐条的结果
                text = report.render_markdown(rep)
                self.assertIn("门控清单完整性扫描（静态读 `tests/test_*.py`，不执行测试）", text)
                self.assertIn("清单完整性扫描（`tests/test_*.py`，按清单不扫描：无）：完整。", text)
                self.assertNotIn("不完整", text)
                self.assertEqual("一个测试文件都没有扫描到：没有东西可对" in text, not tests)  # 空树上的“完整”在报告里注明是空的
                self.assertIn(f"清单里的编号所在的测试文件不在本检出（不改上面的结论；逐条见上表的 `test_not_on_this_sha`）`{absent[0]}`", text)
        self.assertEqual(self.decisions(rep, self.world("again", tests=tests).report("r", role="rerunner"))["offline_single_round"], ("go", []))

    def test_an_uncatalogued_gated_test_fails_the_step_even_when_every_catalogued_test_passed(self) -> None:
        rep = self.world(tests={f"{SYNTHETIC}.py": SYNTHETIC_SOURCE}).report("r")
        got = self.assert_step(rep, "tests.gated", "failed", "gated_catalogue_incomplete:2")
        self.assertIn("门控测试清单不完整", got["reason"])
        self.assertIn("2 处", got["reason"])
        counts = got["outputs"]["counts"]
        self.assertEqual((counts["failed"], counts["skipped"], counts["not_available"], counts["passed"]), (0, 0, 0, counts["total"]))
        self.assertEqual(got["outputs"]["catalogue_scan"]["uncatalogued"],
                         [{"id": LINK, "signs": ["symlink"]}, {"id": NEEDS_BINARY, "signs": ["PM_ATLAS_BIN", "skip"]}])
        self.assertEqual(rep["deterministic"]["totals"]["gated_catalogue_scan"]["uncatalogued"], 2)
        self.assertIs(rep["deterministic"]["totals"]["gated_catalogue_scan"]["complete"], False)
        self.assertEqual(report.exit_code_for(rep), 1)
        self.assertEqual([s["id"] for s in rep["deterministic"]["steps"] if s["status"] != "passed"], ["tests.gated"])
        text = report.render_markdown(rep)
        self.assertIn(f"- **清单外的带门控用例** `{LINK}`：扫描看到 `symlink`", text)
        self.assertIn("**不完整，共 2 处", text)
        self.assertIn("**不完整**：清单外的带门控用例 2 条", text)
        # 判定：步骤失败是负面事实，另把每一条点名；有没有复跑报告、门禁怎么填，都到不了 go
        rerun = self.world("b", tests={f"{SYNTHETIC}.py": SYNTHETIC_SOURCE}).report("r", role="rerunner")
        for name, (decision, codes) in self.decisions(rep, rerun).items():
            with self.subTest(session=name):
                self.assertEqual(decision, "no_go")
                self.assertEqual(codes, ["step_failed:tests.gated", f"gated_test_uncatalogued:{LINK}", f"gated_test_uncatalogued:{NEEDS_BINARY}",
                                         "rerun_comparison_has_gaps"])  # 复跑一方同样失败：字段一致，但这一步两边都没有通过
        # 清单里的用例另有没跑的：原因代码仍是清单不完整（失败压过“没跑”），没跑的照样逐条在 outputs 里
        first = load_json(PKG / "gated_tests.json")["tests"][0]["id"]
        both = self.world("both", tests={f"{SYNTHETIC}.py": SYNTHETIC_SOURCE},
                          tweak={"test_outcomes": {first: {"outcome": "skipped", "message": "PM_ATLAS_BIN 未设置"}}}).report("r")
        self.assertEqual(self.assert_step(both, "tests.gated", "failed", "gated_catalogue_incomplete:2")["outputs"]["counts"]["skipped"], 1)

    def test_an_undeclared_sign_on_a_catalogued_test_fails_the_step(self) -> None:
        lone = self.lone_entry()
        module = lone["id"].split(".")[0]
        source = synthetic_module(module, {lone["id"]: "os.symlink('a', 'b')"})
        rep = self.world(tests={f"{module}.py": source}).report("r")
        got = self.assert_step(rep, "tests.gated", "failed", "gated_catalogue_incomplete:1")
        declared = sorted(set(lone["gate"].split("+")) | set(lone.get("silent_gates", [])))
        self.assertEqual(got["outputs"]["catalogue_scan"]["undeclared_signs"], [{"id": lone["id"], "signs": ["symlink"], "declared": declared}])
        self.assertEqual(rep["deterministic"]["totals"]["gated_catalogue_scan"]["undeclared_signs"], 1)
        self.assertIn(f"- **清单没有声明的门控** `{lone['id']}`：碰到 `symlink`", report.render_markdown(rep))
        self.assertEqual(self.decisions(rep)["paid_three_arm"][0], "no_go")
        self.assertIn(f"gated_sign_undeclared:{lone['id']}", self.decisions(rep)["paid_three_arm"][1])

    def test_a_catalogued_id_missing_from_its_file_keeps_test_id_not_found_and_is_also_listed_by_the_scan(self) -> None:
        lone = self.lone_entry()
        module = lone["id"].split(".")[0]
        tests = {f"{module}.py": "import unittest\n\nclass Other(unittest.TestCase):\n    def test_x(self):\n        pass\n"}
        # 探针如实报 id_not_found：原因代码照旧是 tests_failed，扫描结果一并写在输出里
        probed = self.world("probed", tests=tests, tweak={"test_outcomes": {lone["id"]: {"outcome": "id_not_found", "message": "no such test"}}}).report("r")
        got = self.assert_step(probed, "tests.gated", "failed", "tests_failed:1")
        self.assertEqual(next(t for t in got["outputs"]["tests"] if t["id"] == lone["id"])["reason_code"], "test_id_not_found")
        self.assertEqual(got["outputs"]["catalogue_scan"]["ids_not_found"], [lone["id"]])
        codes = self.decisions(probed)["two_round"][1]
        self.assertLess({"step_failed:tests.gated", f"gated_catalogue_id_not_found:{lone['id']}"}, set(codes))
        # 探针若没有报（这里的假探针默认报 ok），静态扫描仍然让这一步失败
        static = self.world("static", tests=tests).report("r")
        self.assert_step(static, "tests.gated", "failed", "gated_catalogue_incomplete:1")
        self.assertIn(f"- **文件里找不到的清单编号** `{lone['id']}`", report.render_markdown(static))

    def test_stale_exceptions_are_recorded_and_shown_but_do_not_fail_the_step_or_block_a_decision(self) -> None:
        excused = next(iter(gate_scan.scan_exceptions(load_json(PKG / "gated_tests.json"))[1]))
        module = excused.split(".")[0]
        tests = {f"{module}.py": synthetic_module(module)}  # 清单里这个模块的编号都在，例外清单点名的那条用例不在
        rep = self.world("a", tests=tests).report("r")
        got = self.assert_step(rep, "tests.gated", "passed")
        scan = got["outputs"]["catalogue_scan"]
        self.assertIs(scan["complete"], True)
        self.assertIn({"id": excused, "list": "seen_but_not_gated", "problem": "not_seen_by_scan"}, scan["stale_exceptions"])
        self.assertEqual(rep["deterministic"]["totals"]["gated_catalogue_scan"]["stale_exceptions"], len(scan["stale_exceptions"]))
        self.assertEqual(report.exit_code_for(rep), 0)
        text = report.render_markdown(rep)
        self.assertIn(f"- 例外清单里对不上的条目（只提示，不改状态）`{excused}`（`seen_but_not_gated`）", text)
        self.assertIn(f"例外清单里对不上的条目 {len(scan['stale_exceptions'])} 条（只提示）", text)
        rerun = self.world("b", tests=tests).report("r", role="rerunner")
        self.assertEqual(self.decisions(rep, rerun)["offline_single_round"], ("go", []))
        # 只提示不等于看不见：另一份报告没有这几条时，两份对不上
        clean = self.world("c").report("r", role="rerunner")
        got = compare.compare_reports(rep, clean)
        self.assertEqual(got["verdict"], "mismatch")
        self.assertIn("totals.gated_catalogue_scan.stale_exceptions", {m["path"] for m in got["mismatches"]})

    def test_the_scan_is_recorded_when_the_probe_itself_breaks_and_absent_when_the_step_does_not_run(self) -> None:
        broken = self.world("broken", tests={f"{SYNTHETIC}.py": SYNTHETIC_SOURCE},
                            tweak={"after": {"gated-tests.json": exits(1)}}).report("r")
        got = self.assert_step(broken, "tests.gated", "failed", "nonzero_exit:1")
        self.assertEqual(list(got["outputs"]), ["catalogue_scan"])
        self.assertEqual(broken["deterministic"]["totals"]["gated_catalogue_scan"]["uncatalogued"], 2)
        self.assertIn(f"gated_test_uncatalogued:{LINK}", self.decisions(broken)["offline_single_round"][1])
        # 扫描自己做不了（测试目录不在）：这一步失败，不当成“清单完整”
        world = self.world("nodir")
        world.tests_dir.rmdir()
        missing = world.report("r")
        self.assert_step(missing, "tests.gated", "failed", "output_unparseable")
        self.assertIsNone(missing["deterministic"]["totals"]["gated_catalogue_scan"])
        self.assertIn("gated_catalogue_scan_unreadable", self.decisions(missing)["offline_single_round"][1])
        # 报告不把它写成“第 11 步没有执行”：这一步执行了并且失败，扫描没有做成，原文在本机段
        text = report.render_markdown(missing)
        self.assertIn("门控清单完整性扫描：**没有做成**（第 11 步执行了，状态 failed，`output_unparseable`", text)
        self.assertIn("没有逐条结果：这一步执行了，状态 failed", text)
        self.assertNotIn("未运行（第 11 步没有执行）", text)
        self.assertNotIn("未执行：failed", text)
        self.assertIn("tests", missing["local"]["steps"]["tests.gated"]["parse_error"])
        # 第 11 步没有执行（嵌套运行、--only）：没有扫描结果，报告写明没有核对
        for name, kwargs in (("nested", {"nested": True}), ("only", {"only": ["atlas.index"]})):
            with self.subTest(run=name):
                rep = self.world(name, tests={f"{SYNTHETIC}.py": SYNTHETIC_SOURCE}).report("r", **kwargs)
                self.assertEqual(self.step(rep, "tests.gated")["status"], "skipped")
                self.assertEqual(self.step(rep, "tests.gated")["outputs"], {})
                self.assertIsNone(rep["deterministic"]["totals"]["gated_catalogue_scan"])
                self.assertIn("门控清单完整性扫描：未运行（第 11 步没有执行）；清单是否完整没有核对", report.render_markdown(rep))
                codes = self.decisions(rep)["offline_single_round"][1]
                self.assertIn("step_skipped:tests.gated", codes)
                self.assertNotIn("gated_catalogue_scan_unreadable", codes)  # 已有步骤自己的阻塞项

    def test_reports_with_different_scan_results_do_not_compare_as_matching(self) -> None:
        complete = self.world("a").report("r")
        incomplete = self.world("b", tests={f"{SYNTHETIC}.py": SYNTHETIC_SOURCE}).report("r", role="rerunner")
        got = compare.compare_reports(complete, incomplete)
        self.assertEqual(got["verdict"], "mismatch")
        paths = {m["path"]: (m["a"], m["b"]) for m in got["mismatches"]}
        self.assertEqual(paths["steps[tests.gated].outputs.catalogue_scan.complete"], (True, False))
        self.assertEqual(paths["steps[tests.gated].status"], ("passed", "failed"))
        self.assertEqual(paths["totals.gated_catalogue_scan.uncatalogued"], (0, 2))
        self.assertEqual(paths[f"steps[tests.gated].outputs.catalogue_scan.uncatalogued[{LINK}].id"], ("<absent>", LINK))
        # 两边都不完整、缺的是同一批：字段一致，但这一步两边都失败，是带缺口的一致，不是 match
        same = compare.compare_reports(self.world("c", tests={f"{SYNTHETIC}.py": SYNTHETIC_SOURCE}).report("r"), incomplete)
        self.assertEqual((same["verdict"], [g["step"] for g in same["gaps"]]), ("match_with_gaps", ["tests.gated"]))
        # 两边都完整，但测试树不同（一边多一个文件，里面没有带门控的用例）：计数不同，同样对不上
        lone = self.lone_entry()
        module = lone["id"].split(".")[0]
        other = self.world("d", tests={f"{module}.py": synthetic_module(module)}).report("r", role="rerunner")
        self.assert_step(other, "tests.gated", "passed")
        got = compare.compare_reports(complete, other)
        self.assertEqual(got["verdict"], "mismatch")
        self.assertLessEqual({"steps[tests.gated].outputs.catalogue_scan.seen_sha256", "steps[tests.gated].outputs.catalogue_scan.files_scanned"},
                             {m["path"] for m in got["mismatches"]})

    def test_decide_never_reads_a_missing_or_doctored_scan_as_a_complete_catalogue(self) -> None:
        def doctored(name: str, change, **world) -> dict:
            rep = self.world(name, **world).report("r")
            change(self.step(rep, "tests.gated"))
            return reseal(rep)

        # 0.8.0 之前的工具出的报告没有这一块：第 11 步通过也不算核对过
        old = doctored("old", lambda step: step["outputs"].pop("catalogue_scan"))
        self.assertEqual(self.decisions(old)["offline_single_round"], ("conditional", ["gated_catalogue_scan_unreadable", "no_independent_rerun_report"]))
        rerun = copy.deepcopy(old)
        rerun["role"] = "rerunner"
        rerun["local"]["steps"]["tests.gated"]["duration_ms"] += 1  # 不是同一次运行的副本
        self.assertEqual(self.decisions(old, reseal(rerun))["offline_single_round"], ("conditional", ["gated_catalogue_scan_unreadable"]))
        # 扫描说不完整、步骤却写成通过（改完重算的报告）：每一条照样挡住
        tests = {f"{SYNTHETIC}.py": SYNTHETIC_SOURCE}
        passed = doctored("passed", lambda step: step.update(status="passed", reason_code=None, reason=None), tests=tests)
        decision, codes = self.decisions(passed)["public_network"]
        self.assertEqual(decision, "conditional")
        self.assertLess({f"gated_test_uncatalogued:{LINK}", f"gated_test_uncatalogued:{NEEDS_BINARY}"}, set(codes))
        # 只把 complete 改成 true、清单还留着：对不上，按读不出处理
        flipped = doctored("flipped", lambda step: (step.update(status="passed", reason_code=None, reason=None),
                                                   step["outputs"]["catalogue_scan"].update(complete=True)), tests=tests)
        self.assertIn("gated_catalogue_scan_unreadable", self.decisions(flipped)["public_network"][1])
        text = decide.render_markdown(decide.decide(old, DecideTests.met(old), None, DecideTests.DAY))
        self.assertIn("gated_catalogue_scan_unreadable", text)

    # ---- check-catalogue（真实的命令行入口，合成的测试树与清单）

    def check(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["check-catalogue", *argv])
        return code, out.getvalue(), err.getvalue()

    def test_check_catalogue_exits_0_when_complete_1_when_incomplete_and_2_on_unusable_input(self) -> None:
        tree = self.tree({f"{SYNTHETIC}.py": SYNTHETIC_SOURCE})
        complete, partial, stale = self.tmp / "complete.json", self.tmp / "partial.json", self.tmp / "stale.json"
        entries = [{"id": NEEDS_BINARY, "gate": "PM_ATLAS_BIN"}, {"id": LINK, "gate": "symlink"}]
        write_json(complete, self.catalogue(*entries))
        write_json(partial, self.catalogue(entries[0]))
        write_json(stale, self.catalogue(*entries, seen_but_not_gated=[{"id": f"{SYNTHETIC}.T.test_gone", "reason": "合成例外：用例已经没有了"}]))
        code, out, err = self.check("--tests-dir", str(tree), "--catalogue", str(complete))
        self.assertEqual((code, err), (0, ""))
        self.assertIn("VERDICT complete", out)
        self.assertIn("没有执行任何测试", out)
        code, out, _ = self.check("--tests-dir", str(tree), "--catalogue", str(partial))
        self.assertEqual(code, 1)
        self.assertIn(f"UNCATALOGUED {LINK}  signs: symlink", out)
        self.assertIn("VERDICT incomplete: 门控清单有 1 处不完整", out)
        # 对不上的例外只打印，不改退出码
        code, out, _ = self.check("--tests-dir", str(tree), "--catalogue", str(stale))
        self.assertEqual(code, 0)
        self.assertIn(f"STALE-EXCEPTION seen_but_not_gated {SYNTHETIC}.T.test_gone", out)
        # --json 打印的就是第 11 步写进报告的那一块
        code, out, _ = self.check("--tests-dir", str(tree), "--catalogue", str(partial), "--json")
        self.assertEqual((code, json.loads(out)), (1, gate_scan.check_catalogue(load_json(partial), tree)))
        self.assertNotIn(str(self.tmp), out)
        # 用法或输入不可用：2
        bad = self.tmp / "bad.json"
        bad.write_text("{", encoding="utf-8")
        shapeless, no_reason = self.tmp / "shapeless.json", self.tmp / "no-reason.json"
        write_json(shapeless, {"tests": "x"})
        write_json(no_reason, self.catalogue(*entries, seen_but_not_gated=[{"id": LINK}]))
        for argv in (["--tests-dir", str(tree / "missing"), "--catalogue", str(complete)], ["--tests-dir", str(tree), "--catalogue", str(bad)],
                     ["--tests-dir", str(tree), "--catalogue", str(self.tmp / "absent.json")], ["--tests-dir", str(tree), "--catalogue", str(shapeless)],
                     ["--tests-dir", str(tree), "--catalogue", str(no_reason)]):
            with self.subTest(argv=argv[1::2]):
                code, out, err = self.check(*argv)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("USAGE ERROR", err)
        with self.assertRaises(SystemExit) as stop, contextlib.redirect_stderr(io.StringIO()):
            cli.main(["check-catalogue", "--no-such-option"])
        self.assertEqual(stop.exception.code, 2)

    def test_check_catalogue_reads_source_only_and_never_imports_or_runs_a_test(self) -> None:
        marker = self.tmp / "imported.marker"
        source = (f"import pathlib\npathlib.Path({str(marker)!r}).write_text('imported')\n" + SYNTHETIC_SOURCE
                  + "    def test_marks(self):\n        raise SystemExit('executed')\n")
        tree = self.tree({f"{SYNTHETIC}.py": source})
        catalogue = self.tmp / "c.json"
        write_json(catalogue, self.catalogue())
        before = sorted(p.name for p in tree.iterdir())
        code, out, _ = self.check("--tests-dir", str(tree), "--catalogue", str(catalogue))
        self.assertEqual(code, 1)
        self.assertIn(f"UNCATALOGUED {NEEDS_BINARY}", out)
        self.assertFalse(marker.exists())
        self.assertNotIn(SYNTHETIC, sys.modules)
        self.assertEqual(sorted(p.name for p in tree.iterdir()), before)  # 不往测试目录里写东西（没有 __pycache__）
        with mock.patch.object(steps, "run_process", side_effect=AssertionError("check-catalogue must not start a process")), \
                mock.patch.object(subprocess, "run", side_effect=AssertionError("check-catalogue must not start a process")):
            self.assertEqual(self.check("--tests-dir", str(tree), "--catalogue", str(catalogue))[0], 1)


def exits(code: int):
    return lambda argv, c, out, err: (code, out, err)


def prints(code: int, out: str = "", err: str = ""):
    return lambda argv, c, o, e: (code, out, err)


def edits_file(option: str, name: str | None, change):
    """改写命令经 option 指定的输出文件（option 指向目录时 name 是其中的文件名）。"""
    def hook(argv, code, out, err):
        path = Path(argv[argv.index(option) + 1])
        path = path / name if name else path
        doc = load_json(path)
        change(doc)
        write_json(path, doc)
        return code, out, err
    return hook


def edits_stdout(change):
    def hook(argv, code, out, err):
        doc = json.loads(out)
        change(doc)
        return code, json.dumps(doc), err
    return hook


def put(path: str, value):
    """返回一个改值函数：按点号路径写入，数字段当下标。"""
    def change(doc):
        keys = path.split(".")
        for key in keys[:-1]:
            doc = doc[int(key)] if key.isdigit() else doc[key]
        doc[int(keys[-1]) if keys[-1].isdigit() else keys[-1]] = value
    return change


def reseal(rep: dict) -> dict:
    """改过报告之后把两个摘要重算一遍：模拟“改完重算”的伪造，用来验证摘要以外的检查。"""
    rep["deterministic_sha256"] = digest(rep["deterministic"])
    rep["report_sha256"] = report.envelope_digest(rep)
    return rep


INT1_CLI, INT2_CLI, INT3_CLI = "research.multi_premise.cli", "research.ranked_replay", "research.blind_three_arm.cli"
NINES = "9" * 64


class FailureDirectionTests(Base):
    """失败方向：命令退出码不对、固定值对不上、摘要缺失时，步骤必须是 failed 并带原因代码，绝不 passed。"""

    # (步骤, 命令行片段, 钩子, 期望状态, 期望原因代码)
    CASES = [
        ("selfcheck.runner_dry_run", "adapter.py", exits(1), "failed", "nonzero_exit:1"),
        ("selfcheck.validate_kb", "validate_kb.py", exits(1), "failed", "nonzero_exit:1"),
        ("selfcheck.validate_kb", "validate_kb.py", prints(0, "WARN 3 entries\n"), "failed", "expectation_mismatch:last_line"),
        ("selfcheck.validate_kb", "validate_kb.py", prints(0, ""), "failed", "expectation_mismatch:last_line"),
        ("selfcheck.unittest", "unittest discover", prints(1, "", "Ran 5 tests in 1s\n\nFAILED (errors=1)\n"), "failed", "tests_failed:1"),
        ("selfcheck.unittest", "unittest discover", prints(1, "", "Traceback: ImportError\n"), "failed", "nonzero_exit:1"),
        ("selfcheck.unittest", "unittest discover", prints(0, "", "no summary at all\n"), "failed", "output_unparseable"),
        ("atlas.index", " index --root", exits(2), "failed", "nonzero_exit:2"),
        ("atlas.index", " index --root", lambda a, c, o, e: (c, o, e.replace("e3fed6fde722", "000000000000")), "failed",
         "expectation_mismatch:summary_sha256_prefix"),
        ("atlas.index", " index --root", edits_file("--out", None, put("entries_sha256", NINES)), "failed", "expectation_mismatch:entries_sha256"),
        ("atlas.index", " index --root", edits_file("--out", None, put("generator", "pm-atlas/0.2.9")), "failed", "expectation_mismatch:generator"),
        ("atlas.index", " index --root", prints(0, "", "nothing useful\n"), "failed", "output_unparseable"),
        ("atlas.graph", "atlas-to-graph", exits(1), "failed", "nonzero_exit:1"),
        ("atlas.graph", "atlas-to-graph", edits_file("--out", None, put("graph_sha256", NINES)), "failed", "expectation_mismatch:graph_sha256"),
        ("atlas.graph", "atlas-to-graph", edits_file("--out", None, put("degraded", True)), "failed", "expectation_mismatch:degraded"),
        ("replay.real_atlas", "run-replay-bench", exits(1), "failed", "nonzero_exit:1"),
        ("replay.real_atlas", "run-replay-bench", edits_file("--out", None, put("levels.E1_real_atlas.diagnostics.bridge_candidates_scorable", 3)),
         "failed", "expectation_mismatch:bridge_candidates_scorable"),
        ("candidates.compare", "export_candidates", exits(1), "failed", "nonzero_exit:1"),
        ("candidates.compare", "export_candidates", edits_file("--out", None, put("totals.candidates", 114)), "failed", "candidate_set_changed"),
        ("relation_evidence.corpus", "relation_evidence.cli corpus", exits(1), "failed", "nonzero_exit:1"),
        ("relation_evidence.corpus", "relation_evidence.cli corpus", exits(3), "not_available", "lean_unavailable"),
        ("relation_evidence.corpus", "relation_evidence.cli corpus", edits_file("--out-dir", "corpus-report.json", put("report_sha256", NINES)),
         "failed", "expectation_mismatch:report_sha256"),
        ("relation_evidence.corpus", "relation_evidence.cli corpus", edits_file("--out-dir", "corpus-report.json", put("reconstruction_successes", 1)),
         "failed", "expectation_mismatch:reconstruction_successes"),
        ("relation_evidence.k3", "relation_evidence.cli check", exits(1), "failed", "nonzero_exit:1"),
        ("relation_evidence.k3", "relation_evidence.cli check", edits_file("--out-dir", "result.json", put("result_sha256", NINES)),
         "failed", "expectation_mismatch:result_sha256"),
        ("tests.gated", "gated-tests.json", exits(1), "failed", "nonzero_exit:1"),
        ("tests.matrix", "matrix-tests.json", exits(1), "failed", "nonzero_exit:1"),
        ("int1.run", INT1_CLI + " run", exits(1), "failed", "nonzero_exit:1"),
        ("int1.run", INT1_CLI + " run", exits(2), "failed", "nonzero_exit:2"),
        ("int1.run", INT1_CLI + " run", edits_file("--out-dir", "run-status.json", put("bundle_matches_committed", False)),
         "failed", "expectation_mismatch:bundle_matches_committed"),
        ("int1.run", INT1_CLI + " run", edits_file("--out-dir", "run-status.json", put("report_matches_committed", False)),
         "failed", "expectation_mismatch:report_matches_committed"),
        ("int1.run", INT1_CLI + " run", edits_file("--out-dir", "run-status.json", put("calibration_checks_met", False)),
         "failed", "expectation_mismatch:calibration_checks_met"),
        ("int1.run", INT1_CLI + " run", edits_file("--out-dir", "run-status.json", put("evidence_mode", "committed_artifact")),
         "failed", "expectation_mismatch:evidence_mode"),
        # 报未过项的两个字段必须是列表：缺失、null、换了形状，都读不出“报了几条”，不能当成“没有”
        ("int1.run", INT1_CLI + " run", edits_file("--out-dir", "run-status.json", put("unmet_items", None)),
         "failed", "unmet_list_unreadable:unmet_items"),
        ("int1.run", INT1_CLI + " run", edits_file("--out-dir", "run-status.json", lambda d: d.pop("unmet_items")),
         "failed", "unmet_list_unreadable:unmet_items"),
        ("int1.run", INT1_CLI + " run", edits_file("--out-dir", "run-status.json", put("unmet_items", {})),
         "failed", "unmet_list_unreadable:unmet_items"),
        ("int1.run", INT1_CLI + " run", edits_file("--out-dir", "run-status.json", put("issue_acceptance", None)),
         "failed", "unmet_list_unreadable:issue_acceptance"),
        ("int1.run", INT1_CLI + " run", edits_file("--out-dir", "run-status.json", lambda d: d.pop("issue_acceptance")),
         "failed", "unmet_list_unreadable:issue_acceptance"),
        ("int1.run", INT1_CLI + " run", edits_file("--out-dir", "run-status.json", put("fixed_source_recheck.atlas_entries_binding_this_run.status", "failed")),
         "failed", "expectation_mismatch:fixed_source_recheck.atlas_entries_binding_this_run.status"),
        ("int1.atlas_check", INT1_CLI + " atlas-check", exits(1), "failed", "nonzero_exit:1"),
        ("int1.atlas_check", INT1_CLI + " atlas-check", exits(3), "failed", "nonzero_exit:3"),  # 二进制在而命令自称未运行：不是“缺二进制”
        ("int1.atlas_check", INT1_CLI + " atlas-check", edits_stdout(put("status", "failed")), "failed", "expectation_mismatch:status"),
        ("int1.atlas_check", INT1_CLI + " atlas-check", edits_stdout(put("reindexed_atlas_entries_sha256", None)),
         "failed", "expectation_mismatch:reindexed_atlas_entries_sha256"),
        ("int1.recheck", INT1_CLI + " recheck", exits(1), "failed", "nonzero_exit:1"),
        ("int1.recheck", INT1_CLI + " recheck", exits(3), "failed", "nonzero_exit:3"),  # 内核导出取自现场而命令自称未运行：不是“缺 Lean”
        ("int1.recheck", INT1_CLI + " recheck", lambda a, c, o, e: edits_stdout(put("kernel_card_source", "committed_artifact"))(a, 3, o, e),
         "not_available", "lean_unavailable"),
        ("int1.recheck", INT1_CLI + " recheck", lambda a, c, o, e: edits_stdout(put("kernel_card_source", "supplied_bundle_file"))(a, 3, o, e),
         "not_available", "lean_unavailable"),
        ("int1.recheck", INT1_CLI + " recheck", edits_stdout(put("kernel_card_source", "committed_artifact")),
         "failed", "expectation_mismatch:kernel_card_source"),
        ("int1.recheck", INT1_CLI + " recheck", edits_stdout(put("receipt.status", "failed")), "failed", "expectation_mismatch:receipt_status"),
        ("int1.recheck", INT1_CLI + " recheck", edits_stdout(put("receipt.status", "passed")), "failed", "expectation_mismatch:receipt_status"),
        ("int1.recheck", INT1_CLI + " recheck", edits_stdout(put("receipt.checks.2.status", "failed")),
         "failed", "expectation_mismatch:required_checks_not_passed"),
        ("int1.recheck", INT1_CLI + " recheck", edits_stdout(put("fixed_source_recheck.atlas_entries_binding_this_run.status", "failed")),
         "failed", "expectation_mismatch:fixed_source_recheck.atlas_entries_binding_this_run.status"),
        ("int1.recheck", INT1_CLI + " recheck", edits_stdout(put("fixed_source_recheck.receipt_status", "passed")),
         "failed", "expectation_mismatch:fixed_source_recheck.receipt_status"),
        ("int1.export_inputs", INT1_CLI + " export-inputs", exits(1), "failed", "nonzero_exit:1"),
        ("int1.export_inputs", INT1_CLI + " export-inputs", edits_file("--out-dir", "inputs-manifest.json", put("candidates.0.expected_final_class", "rejected")),
         "failed", "expectation_mismatch:expected_final_class"),
        ("int1.export_inputs", INT1_CLI + " export-inputs", edits_file("--out-dir", "inputs-manifest.json", put("candidates", [])),
         "failed", "candidate_not_in_manifest:hb-full"),
        ("int1.export_inputs", INT1_CLI + " export-inputs", edits_file("--out-dir", "inputs-manifest.json", put("candidates.0.expected_score_sha256", None)),
         "failed", "digest_missing:expected_score_sha256"),
        ("int1.score_replay", INT1_CLI + " score", exits(1), "failed", "nonzero_exit:1"),
        ("int1.score_replay", INT1_CLI + " score", edits_stdout(put("final_class", "rejected")), "failed", "expectation_mismatch:final_class"),
        ("int1.score_replay", INT1_CLI + " score", edits_stdout(put("score_sha256", "0" * 64)), "failed", "expectation_mismatch:score_sha256"),
        ("int1.score_replay", INT1_CLI + " score", edits_stdout(put("score_sha256", None)), "failed", "expectation_mismatch:score_sha256"),
        ("int2.prepare", INT2_CLI + " prepare", exits(1), "failed", "nonzero_exit:1"),
        ("int2.prepare", INT2_CLI + " prepare", prints(0, "prepared ok\n"), "failed", "output_unparseable"),
        ("int2.freeze", INT2_CLI + " freeze", exits(1), "failed", "nonzero_exit:1"),
        ("int2.freeze", INT2_CLI + " freeze", prints(0, ""), "failed", "output_unparseable"),
        ("int2.score", INT2_CLI + " score && --expected-sha256 " + F, exits(1), "failed", "nonzero_exit:1"),
        ("int2.score", INT2_CLI + " score && --expected-sha256 " + F, edits_stdout(put("primary.denominator", 2)),
         "failed", "expectation_mismatch:primary.denominator"),
        ("int2.verify", INT2_CLI + " verify", exits(1), "failed", "nonzero_exit:1"),
        ("int2.verify", INT2_CLI + " verify", prints(0, "junk\n"), "failed", "digest_missing:report_sha256"),
        ("int2.verify", INT2_CLI + " verify", prints(0, "verified not-a-digest\n"), "failed", "digest_missing:report_sha256"),
        ("int2.verify", INT2_CLI + " verify", prints(0, f"tampered {R}\n"), "failed", "expectation_mismatch:verified"),
        # 复算通过，但报告摘要不是清单钉住的那个值（INT-2 的 README 公布的）
        ("int2.verify", INT2_CLI + " verify", prints(0, f"verified {NINES}\n"), "failed", "expectation_mismatch:report_sha256"),
        ("int3.run", INT3_CLI + " run", exits(1), "failed", "nonzero_exit:1"),
        ("int3.run", INT3_CLI + " run", edits_stdout(put("ok", False)), "failed", "expectation_mismatch:ok"),
        ("int3.run", INT3_CLI + " run", edits_stdout(put("verify_ok", False)), "failed", "expectation_mismatch:verify_ok"),
        ("int3.run", INT3_CLI + " run", edits_stdout(put("matches_committed_sample", False)), "failed", "expectation_mismatch:matches_committed_sample"),
        ("int3.run", INT3_CLI + " run", edits_stdout(put("status", "real_run")), "failed", "expectation_mismatch:status"),
        ("int3.run", INT3_CLI + " run", edits_stdout(put("release_sha256", None)), "failed", "digest_missing:release_sha256"),
        ("int3.run", INT3_CLI + " run", edits_stdout(put("verify_anchored", False)), "failed", "expectation_mismatch:verify_anchored"),
        # INT-3 报出的结构校验标签不是钉住的那个字面值，或者读不到
        ("int3.run", INT3_CLI + " run", edits_stdout(put("int2_validator", INT3_OTHER_LABEL)), "failed", "expectation_mismatch:int2_validator"),
        ("int3.run", INT3_CLI + " run", edits_stdout(lambda d: d.pop("int2_validator")), "failed", "expectation_mismatch:int2_validator"),
        # INT-2 在本 SHA 上，INT-3 仍报接口变了（退出码 3）：真失败，不归为缺模块
        ("int3.run", INT3_CLI + " run", prints(3, json.dumps(INT3_DRIFT)), "failed", "nonzero_exit:3"),
        # 两份问题清单必须在、并且是列表
        ("int3.run", INT3_CLI + " run", edits_stdout(put("integrity_issues", None)), "failed", "unmet_list_unreadable:integrity_issues"),
        ("int3.run", INT3_CLI + " run", edits_stdout(lambda d: d.pop("integrity_issues")), "failed", "unmet_list_unreadable:integrity_issues"),
        ("int3.run", INT3_CLI + " run", edits_stdout(put("verify_issues", None)), "failed", "unmet_list_unreadable:verify_issues"),
        ("int3.run", INT3_CLI + " run", edits_stdout(lambda d: d.pop("verify_issues")), "failed", "unmet_list_unreadable:verify_issues"),
        ("int3.run", INT3_CLI + " run", edits_stdout(put("verify_issues", "none")), "failed", "unmet_list_unreadable:verify_issues"),
        ("int3.verify_custody", INT3_CLI + " verify", exits(3), "failed", "nonzero_exit:3"),
        ("int3.verify_custody", INT3_CLI + " verify", exits(4), "failed", "nonzero_exit:4"),  # INT-3 的“没有给外部摘要”
        ("int3.verify_custody", INT3_CLI + " verify", edits_stdout(put("ok", False)), "failed", "expectation_mismatch:ok"),
        ("int3.verify_custody", INT3_CLI + " verify", edits_stdout(put("anchored", False)), "failed", "expectation_mismatch:anchored"),
        ("int3.verify_custody", INT3_CLI + " verify", edits_stdout(lambda doc: doc.pop("anchored")), "failed", "expectation_mismatch:anchored"),
        ("int3.verify_custody", INT3_CLI + " verify", prints(0, "not json"), "failed", "output_unparseable"),
    ]

    def test_every_command_step_fails_with_a_reason_when_its_command_or_pinned_value_is_wrong(self) -> None:
        covered = set()
        for number, (step_id, marker, hook, status, code) in enumerate(self.CASES):
            with self.subTest(step=step_id, code=code):
                rep = self.world(f"c{number}", tweak={"after": {marker: hook}}).report("r")
                self.assert_step(rep, step_id, status, code)
                self.assertTrue(self.step(rep, step_id)["reason"])
                self.assertEqual(report.exit_code_for(rep), 1 if status == "failed" else 3)
                sessions = decide.decide(rep, DecideTests.met(rep), None, DecideTests.DAY)["sessions"]
                self.assertNotIn("go", {v["decision"] for v in sessions.values()})
                self.assertIn(f"step_{status}:{step_id}", {b["code"] for b in sessions["offline_single_round"]["blockers"]})
                covered.add(step_id)
        commands = {s.id for s in steps.build_steps() if s.argv}
        self.assertEqual(commands - covered, {"int2.score_without_freeze_pin"})  # 这一步的失败方向在另外两条用例里

    def test_env_capture_fails_on_a_changed_slot_source_or_a_missing_git_head(self) -> None:
        with mock.patch.object(report, "sha256_file", return_value="0" * 64):
            changed = self.world("slot").report("r")
        got = self.assert_step(changed, "env.capture", "failed", "slot_source_digest_mismatch")
        self.assertIs(got["outputs"]["slot_sources_ok"], False)
        no_git = self.world("nogit", tweak={"head": ""}).report("r")
        self.assert_step(no_git, "env.capture", "failed", "git_unavailable")
        self.assert_step(no_git, "candidates.compare", "not_available", "git_unavailable")
        self.assertEqual(no_git["deterministic"]["git"]["head_sha"], None)
        self.assertEqual(report.exit_code_for(no_git), 1)

    def test_full_suite_summary_is_read_from_stderr_and_noise_cannot_hide_skips(self) -> None:
        listed = "test_b (test_x.T.test_b) ... skipped 'PM_ATLAS_BIN not set'\n"
        # 标准输出上单独一行 OK，盖不掉标准错误上的 OK (skipped=3)；逐条只解析到 1 条，清单不可信，按失败记
        rep = self.world("a", tweak={"unittest": (0, "some tool says:\nOK\n", listed + "\nRan 5 tests in 1s\n\nOK (skipped=3)\n")}).report("r")
        got = self.assert_step(rep, "selfcheck.unittest", "failed", "unittest_summary_inconsistent")
        # 清单不可信时不给“一次都没跳过的用例数”：5 - 1 与 5 - 3 都只是猜
        self.assertEqual((got["outputs"]["ran"], got["outputs"]["executed"], got["outputs"]["skipped"], got["outputs"]["skip_list_complete"]),
                         (5, None, 3, False))
        self.assertEqual((got["outputs"]["skip_events_listed"], got["outputs"]["skipped_methods"]), (1, 1))
        # 清单齐全时，标准输出上的噪声不影响结论与计数
        rep = self.world("b", tweak={"unittest": (0, "OK\nFAILED (errors=9)\nRan 99 tests in 0s\n", listed + "\nRan 5 tests in 1s\n\nOK (skipped=1)\n")}).report("r")
        got = self.assert_step(rep, "selfcheck.unittest", "skipped", "tests_skipped:1")
        self.assertEqual((got["outputs"]["ran"], got["outputs"]["executed"], got["outputs"]["skipped"]), (5, 4, 1))
        # 用例把嵌套运行的汇总打到标准错误上：以最后一行 Ran 及其后的结论为准
        nested = "Ran 1 test in 0.1s\n\nOK\n" + listed + "\nRan 3 tests in 1s\n\nOK (skipped=1)\nOK\n"
        parsed = steps.parse_unittest_verbose(nested)
        self.assertEqual((parsed["ran"], parsed["executed"], parsed["skipped"], parsed["skip_list_complete"]), (3, 2, 1, True))
        # 逐条解析到的跳过比汇总行多：取较大值，并标明不齐
        parsed = steps.parse_unittest_verbose(listed + "\nRan 2 tests in 1s\n\nOK\n")
        self.assertEqual((parsed["skipped"], parsed["executed"], parsed["skip_list_complete"]), (1, None, False))
        rep = self.world("c", tweak={"unittest": (0, "", listed + "\nRan 2 tests in 1s\n\nOK\n")}).report("r")
        self.assert_step(rep, "selfcheck.unittest", "failed", "unittest_summary_inconsistent")
        # 汇总行说 FAILED 而退出码是 0：不通过
        rep = self.world("d", tweak={"unittest": (0, "", "Ran 2 tests in 1s\n\nFAILED (failures=1)\n")}).report("r")
        self.assert_step(rep, "selfcheck.unittest", "failed", "tests_failed:1")

    HOPS = [
        ("1_extraction_atlas", INT1_CLI + " atlas-check",
         lambda v: edits_stdout(lambda d: d.update(expected_atlas_entries_sha256=v, reindexed_atlas_entries_sha256=v)), "int1.atlas_check"),
        ("2_semantic_record", INT1_CLI + " score", lambda v: edits_stdout(put("receipts.semantic_record_sha256", v)), None),
        ("2_semantic_record", INT1_CLI + " run", lambda v: edits_file("--out-dir", "int1-report.json", put("inputs.semantic_record.record_sha256", v)), None),
        ("3_candidate", INT1_CLI + " score", lambda v: edits_stdout(put("receipts.candidate_sha256", v)), None),
        ("3_candidate", INT1_CLI + " run", lambda v: edits_file("--out-dir", "int1-scores.json", put("scores.hb-full.receipts.candidate_sha256", v)), None),
        ("4_fixed_source_recheck", INT1_CLI + " recheck", lambda v: edits_stdout(put("receipt.receipt_sha256", v)), None),
        ("4_fixed_source_recheck", INT1_CLI + " score", lambda v: edits_stdout(put("receipts.source_recheck_sha256", v)), None),
        ("5_kernel_evidence", INT1_CLI + " export-inputs", lambda v: edits_file("--out-dir", "inputs-manifest.json", put("bundle_sha256", v)), "int1.export_inputs"),
        ("5_kernel_evidence", INT1_CLI + " run", lambda v: edits_file("--out-dir", "run-status.json", put("bundle_sha256", v)), None),
        ("5_kernel_evidence", INT1_CLI + " score", lambda v: edits_stdout(put("receipts.evidence_sha256", v)), None),
        ("6_score_and_recompute", INT1_CLI + " run", lambda v: edits_file("--out-dir", "int1-scores.json", put("scores.hb-full.score_sha256", v)), None),
    ]

    def test_candidate_chain_breaks_at_the_hop_whose_digest_differs_or_is_missing(self) -> None:
        """每一跳各改一个摘要：换成别的值、None、空串，都必须在这一跳断开；上游步骤若自己先发现，也不得通过。"""
        number = 0
        for hop, marker, make, upstream_when_missing in self.HOPS:
            for label, value in (("other", NINES), ("none", None), ("empty", "")):
                number += 1
                with self.subTest(hop=hop, marker=marker, value=label):
                    rep = self.world(f"h{number}", tweak={"after": {marker: make(value)}}).report("r")
                    chain = self.step(rep, "chain.candidate")
                    if chain["status"] == "not_available":  # 上游步骤先拦下了缺失的摘要
                        self.assertEqual(label != "other" and chain["reason_code"], f"dependency_not_passed:{upstream_when_missing}")
                        self.assert_step(rep, upstream_when_missing, "failed", self.step(rep, upstream_when_missing)["reason_code"])
                    else:
                        self.assertEqual((chain["status"], chain["reason_code"]), ("failed", f"chain_broken:{hop}"))
                        self.assertEqual([h["hop"] for h in chain["outputs"]["hops"] if not h["ok"]], [hop])
                    self.assertEqual(report.exit_code_for(rep), 1)

    def test_hops_also_require_live_kernel_matching_bundle_and_an_accepted_class(self) -> None:
        """第 4、5、6 跳除了摘要还各有一个条件。上游步骤也查这些，所以整条流水线里轮不到链来发现；
        这里把一次全过运行的各步输出直接喂给 build_chain，每次只改一个字段，确认链自己也不放行。"""
        rep = self.world().report("r")
        done = {s["id"]: {"status": s["status"], "outputs": s["outputs"]} for s in rep["deterministic"]["steps"]}

        class Outputs:
            def __init__(self, steps_done: dict) -> None:
                self.done = steps_done

            def outputs(self, step: str) -> dict:
                return self.done.get(step, {}).get("outputs", {})

        self.assertEqual(steps.h_chain(Outputs(done), None)["status"], "passed")
        cases = [
            ("4_fixed_source_recheck", "int1.recheck", "kernel_card_source", "committed_artifact"),
            ("4_fixed_source_recheck", "int1.recheck", "kernel_card_source", "supplied_bundle_file"),
            ("4_fixed_source_recheck", "int1.recheck", "receipt_status", "failed"),
            ("4_fixed_source_recheck", "int1.recheck", "receipt_status", "not_run"),
            # 同一份回执的状态，INT-1 在计分、导出清单、重放计分里各说了一遍：有一处与现场回执不同，这一跳就不相接
            ("4_fixed_source_recheck", "int1.recheck", "receipt_status", "passed"),
            ("4_fixed_source_recheck", "int1.run", "chain_candidate.recheck.status", "failed"),
            ("4_fixed_source_recheck", "int1.run", "chain_candidate.recheck", None),
            ("4_fixed_source_recheck", "int1.export_inputs", "recheck_receipt.expected_recheck_status", "passed"),
            ("4_fixed_source_recheck", "int1.export_inputs", "recheck_receipt.expected_recheck_status", None),
            ("4_fixed_source_recheck", "int1.export_inputs", "recheck_receipt.recheck_receipt_sha256", NINES),
            ("4_fixed_source_recheck", "int1.export_inputs", "recheck_receipt.recheck_receipt_sha256", None),
            ("4_fixed_source_recheck", "int1.score_replay", "recheck.status", "failed"),
            ("4_fixed_source_recheck", "int1.score_replay", "recheck", None),
            ("5_kernel_evidence", "int1.run", "evidence_mode", "committed_artifact"),
            ("5_kernel_evidence", "int1.run", "bundle_matches_committed", None),
            ("5_kernel_evidence", "int1.run", "bundle_matches_committed", False),
            ("6_score_and_recompute", "int1.run", "chain_candidate.final_class", "rejected"),
            ("6_score_and_recompute", "int1.score_replay", "final_class", "unknown"),
        ]
        for hop, step_id, field, value in cases:
            with self.subTest(hop=hop, step=step_id, field=field, value=value):
                changed = copy.deepcopy(done)
                put(field, value)(changed[step_id]["outputs"])
                got = steps.h_chain(Outputs(changed), None)
                self.assertEqual((got["status"], got["reason_code"]), ("failed", f"chain_broken:{hop}"))
                self.assertEqual([h["hop"] for h in got["outputs"]["hops"] if not h["ok"]], [hop])

    def test_hops_do_not_link_when_every_digest_in_them_is_missing(self) -> None:
        """两个 None 相等不算相接：一跳里的摘要全缺时，这一跳是断的。"""
        def blank(doc):
            if isinstance(doc, dict):
                return {k: (None if k.endswith("_sha256") and "atlas" not in k else blank(v)) for k, v in doc.items()}
            return [blank(x) for x in doc] if isinstance(doc, list) else doc

        def hook(argv, code, out, err):
            for option in ("--out-dir", "--out"):
                if option in argv:
                    target = Path(argv[argv.index(option) + 1])
                    for path in ([target] if target.is_file() else sorted(target.rglob("*.json")) if target.is_dir() else []):
                        write_json(path, blank(load_json(path)))
            try:
                out = json.dumps(blank(json.loads(out)))
            except ValueError:
                pass
            return code, out, err

        rep = self.world(tweak={"after": {INT1_CLI: hook}}).report("r")
        self.assert_step(rep, "int1.export_inputs", "failed", "digest_missing:bundle_sha256")
        self.assert_step(rep, "int1.score_replay", "not_available", "dependency_not_passed:int1.export_inputs")
        self.assert_step(rep, "chain.candidate", "not_available", "dependency_not_passed:int1.export_inputs")
        self.assertEqual(rep["deterministic"]["totals"]["steps"]["failed"], 1)
        # 直接喂给装配函数：六跳里除第 1 跳（图谱摘要仍在）外全部不相接
        ctx = self.world("direct").context(self.tmp / "direct-out")
        ctx.done = {s["id"]: copy.deepcopy(s) for s in self.world("full").report("r")["deterministic"]["steps"]}
        for step_id in ("int1.run", "int1.recheck", "int1.export_inputs", "int1.score_replay"):
            ctx.done[step_id]["outputs"] = blank(ctx.done[step_id]["outputs"])
        self.assertEqual([h["ok"] for h in steps.build_chain(ctx)["hops"]], [True, False, False, False, False, False])
        self.assertIs(steps.expect_digest("x", None, None)["ok"], False)
        self.assertIs(steps.expect_digest("x", "", "")["ok"], False)
        self.assertIs(steps.expect_digest("x", K, K)["ok"], True)
        self.assertIs(steps.expect_digest("x", K, F)["ok"], False)

    def test_matrix_keeps_expected_and_actual_when_the_module_itself_reports_failure(self) -> None:
        """INT-1 自己的校准不过时以退出码 1 结束，但报告照写：矩阵要读出实际值并退回责任模块，不能只说“取不到”。"""
        tweak = {"int1_rows": {"hb-omit-a": ("omit_premise", "accepted", "e1_full_reconstruction"),
                               "hb-full": ("positive", "unknown", "evidence_missing")},
                 "after": {INT1_CLI + " run": lambda a, c, o, e: edits_file("--out-dir", "run-status.json", put("calibration_checks_met", False))(a, 1, o, e)}}
        rep = self.world(tweak=tweak).report("r")
        self.assert_step(rep, "int1.run", "failed", "nonzero_exit:1")
        matrix = self.assert_step(rep, "matrix.public_cases", "failed", "matrix_rows_deviate:2")
        rows = {r["row"]: r for r in matrix["outputs"]["rows"]}
        promoted, unscored = rows["int1:hb-omit-a"], rows["int1:hb-full"]
        self.assertEqual((promoted["outcome"], promoted["deviation"], promoted["return_to"]), ("deviates", "false_case_promoted", catalog.RESPONSIBLE["int1"]))
        self.assertEqual(promoted["actual"], {"final_class": "accepted", "reason_code": "e1_full_reconstruction"})
        self.assertEqual(promoted["expected"], {"final_class": "rejected", "reason_code": "e1_partial_premise_match"})
        self.assertEqual((unscored["outcome"], unscored["deviation"], unscored["return_to"]), ("deviates", "positive_not_scored", catalog.RESPONSIBLE["int1"]))
        self.assertEqual(rows["int1:hb-omit-b"]["outcome"], "as_expected")
        self.assertEqual(matrix["outputs"]["return_to"], [catalog.RESPONSIBLE["int1"]])
        self.assertEqual(matrix["outputs"]["counts"], {"rows": 25, "as_expected": 23, "deviates": 2, "not_available": 0})
        sessions = decide.decide(rep, DecideTests.met(rep), None, DecideTests.DAY)["sessions"]
        codes = {b["code"]: b for b in sessions["offline_single_round"]["blockers"]}
        self.assertEqual({v["decision"] for v in sessions.values()}, {"no_go"})
        self.assertIn(catalog.RESPONSIBLE["int1"], codes["matrix_row_deviates:int1:hb-omit-a"]["detail"])
        self.assertIn("positive_not_scored", codes["matrix_row_deviates:int1:hb-full"]["detail"])

    def test_matrix_reads_relation_evidence_rows_when_the_k3_digest_pin_mismatches(self) -> None:
        def promote(doc):
            doc["result_sha256"] = NINES
            for item in doc["results"]:
                if item["id"] == "k3-wrong-slot":
                    item["verdict"], item["reason"] = "supported", "kernel_checked"
                if item["id"] == "k3-after-evidence":
                    item["verdict"], item["reason"] = "insufficient", "open_premises"

        rep = self.world(tweak={"after": {"relation_evidence.cli check": edits_file("--out-dir", "result.json", promote)}}).report("r")
        self.assert_step(rep, "relation_evidence.k3", "failed", "expectation_mismatch:result_sha256")
        matrix = self.assert_step(rep, "matrix.public_cases", "failed", "matrix_rows_deviate:2")
        rows = {r["row"]: r for r in matrix["outputs"]["rows"]}
        self.assertEqual((rows["re:k3-wrong-slot"]["deviation"], rows["re:k3-wrong-slot"]["return_to"]), ("false_case_promoted", catalog.RESPONSIBLE["re"]))
        self.assertEqual(rows["re:k3-after-evidence"]["deviation"], "positive_not_scored")
        self.assertEqual(rows["re:k3-premise-deleted"]["outcome"], "as_expected")

    def test_matrix_rows_stay_not_available_when_the_supplier_left_nothing_readable_or_did_not_run_live(self) -> None:
        crashed = self.world("crash", tweak={"after": {INT1_CLI + " run": exits(2)}}).report("r")
        rows = {r["row"]: r for r in self.assert_step(crashed, "matrix.public_cases", "not_available", "matrix_rows_not_available:7")["outputs"]["rows"]}
        self.assertEqual((rows["int1:hb-full"]["outcome"], rows["int1:hb-full"]["reason_code"], rows["int1:hb-full"]["supplier_reason_code"]),
                         ("not_available", "dependency_not_passed:int1.run", "nonzero_exit:2"))
        # 没有 Lean：INT-1 用已提交产物出了同样的表，但不是现场所得，矩阵不读
        offline = self.world("offline", lean=False, tweak={"int1_rows": {"hb-omit-a": ("omit_premise", "accepted", "e1_full_reconstruction")}}).report("r")
        rows = {r["row"]: r for r in self.step(offline, "matrix.public_cases")["outputs"]["rows"]}
        self.assertEqual((rows["int1:hb-omit-a"]["outcome"], rows["int1:hb-omit-a"]["actual"], rows["int1:hb-omit-a"]["supplier_reason_code"]),
                         ("not_available", None, "lean_unavailable"))

    def test_candidate_set_differences_are_itemised(self) -> None:
        frozen = load_json(REPO_ROOT / FROZEN_CANDIDATES)

        def compare_with(change) -> dict:
            fresh = copy.deepcopy(frozen)
            change(fresh)
            return steps.compare_candidate_sets(frozen, fresh)

        # 名次变了（同一例里候选的先后）：这一例不进共同样本
        got = compare_with(lambda d: d["cases"][0]["candidates"].reverse())
        self.assertEqual((got["identical_to_frozen"], got["reordered_cases"], got["common_sample"]["cases"], got["common_sample"]["candidates"]),
                         (False, [0], 22, 110))
        self.assertEqual((got["only_in_frozen"], got["only_in_regenerated"], got["changed_candidates"]), ([], [], []))
        # 整例重复：例号与候选号单列，这一例不进共同样本
        got = compare_with(lambda d: (d["cases"].append(copy.deepcopy(d["cases"][0])), d["totals"].update(cases=24, candidates=120)))
        self.assertEqual((got["identical_to_frozen"], got["duplicate_case_indexes"], got["common_sample"]["cases"], got["common_sample"]["candidates"]),
                         (False, {"frozen": [], "regenerated": [0]}, 22, 110))
        self.assertEqual(len(got["duplicate_candidate_ids"]["regenerated"]), 5)
        self.assertEqual(got["other_field_differences"], ["totals"])
        # 只改了合计：样本相同，差异落在顶层字段上
        got = compare_with(lambda d: d["totals"].update(candidates=114))
        self.assertEqual((got["identical_to_frozen"], got["other_field_differences"], got["common_sample"]["candidates"]), (False, ["totals"], 115))
        # 已有的候选号又出现在另一例里
        moved = frozen["cases"][0]["candidates"][0]["candidate_id"]
        got = compare_with(lambda d: d["cases"][1]["candidates"].append(copy.deepcopy(d["cases"][0]["candidates"][0])))
        self.assertEqual((got["duplicate_candidate_ids"]["regenerated"], got["changed_candidates"]), ([moved], [moved]))
        self.assertEqual((got["common_sample"]["cases"], got["common_sample"]["candidates"]), (21, 105))  # 两例都不进共同样本
        # 相同的集合：各差异清单都为空
        same = compare_with(lambda d: d.update(amplifier_commit=HEAD))
        self.assertTrue(same["identical_to_frozen"])
        self.assertEqual((same["reordered_cases"], same["other_field_differences"], same["duplicate_case_indexes"], same["duplicate_candidate_ids"]),
                         ([], [], {"frozen": [], "regenerated": []}, {"frozen": [], "regenerated": []}))
        rep = self.world(tweak={"after": {"export_candidates": edits_file("--out", None, lambda d: d["cases"][0]["candidates"].reverse())}}).report("r")
        out = self.assert_step(rep, "candidates.compare", "failed", "candidate_set_changed")["outputs"]
        self.assertEqual((out["reordered_cases"], out["common_sample"]["cases"]), ([0], 22))

    def test_old_interpreter_makes_the_affected_steps_not_available_with_a_reason(self) -> None:
        rep = self.world(python=(3, 9)).report("r")
        old = ("candidates.compare", "relation_evidence.corpus", "relation_evidence.k3",
               "int2.prepare", "int2.freeze", "int2.score_without_freeze_pin", "int2.score", "int2.verify")
        for step_id in old:
            self.assert_step(rep, step_id, "not_available", "python_too_old")
        self.assertEqual([s.id for s in steps.build_steps() if s.needs_modern_python], list(old))
        self.assert_step(rep, "int1.run", "passed")
        self.assertEqual(report.exit_code_for(rep), 3)
        # INT-2 的测试在旧解释器上报错：记 not_available，不算 INT-2 的失败，矩阵里也不退回 INT-2
        matrix_tests = {t["id"]: t for t in self.step(rep, "tests.matrix")["outputs"]["tests"]}
        int2_tests = [t for i, t in matrix_tests.items() if i.startswith("test_ranked_replay.")]
        self.assertEqual({(t["unittest_outcome"], t["status"], t["reason_code"]) for t in int2_tests}, {("error", "not_available", "python_too_old")})
        self.assertEqual(len(int2_tests), 9)
        self.assert_step(rep, "tests.matrix", "skipped", "tests_not_run:9")
        matrix = self.step(rep, "matrix.public_cases")["outputs"]
        self.assertEqual((matrix["counts"]["deviates"], matrix["return_to"]), (0, []))
        self.assertEqual({r["reason_code"] for r in matrix["rows"] if r["row"].startswith("int2:")}, {"python_too_old"})
        self.assertEqual({r["outcome"] for r in matrix["rows"] if r["row"].startswith("int2:")}, {"not_available"})
        # 同样的报错在够新的解释器上是失败，照常退回责任模块
        broken = {i: {"outcome": "error", "message": "TypeError: zip() takes no keyword arguments"} for i in matrix_tests if i.startswith("test_ranked_replay.")}
        modern = self.world("broken", tweak={"test_outcomes": broken}).report("r")
        self.assert_step(modern, "tests.matrix", "failed", "tests_failed:9")
        self.assertEqual(self.step(modern, "matrix.public_cases")["outputs"]["return_to"], [catalog.RESPONSIBLE["int2"]])
        # 旧解释器上，清单没有声明的测试文件报错仍然是失败：这条豁免只给声明过的文件
        other = "test_blind_set_36.TestFreezeScoreVerify.test_example_verdicts_are_distinguished"
        self.assertIn(other, matrix_tests)
        elsewhere = self.world("elsewhere", python=(3, 9), tweak={"test_outcomes": {other: {"outcome": "error", "message": "AttributeError: x"}}}).report("r")
        self.assert_step(elsewhere, "tests.matrix", "failed", "tests_failed:1")
        self.assertEqual(self.step(elsewhere, "matrix.public_cases")["outputs"]["return_to"], [catalog.RESPONSIBLE["blind56"]])
        self.assertEqual(steps.classify_test({"outcome": "error", "id": other, "message": "x"}, {}, (3, 9)), ("failed", "test_error"))
        self.assertEqual(steps.classify_test({"outcome": "failure", "id": "test_ranked_replay.RankedReplayTests.test_positive", "message": "x"}, {}, (3, 9)),
                         ("failed", "test_failure"))
        self.assert_step(self.world("new", python=(3, 10)).report("r"), "relation_evidence.k3", "passed")

    def test_a_test_that_calls_a_python_3_10_only_api_is_not_available_on_an_older_interpreter(self) -> None:
        """`Path.hardlink_to` 是 3.10 才有的：3.9 上 #66 的硬链接用例报 AttributeError，那是解释器的原因，不是被测代码的失败。

        只认这一句原文、只在低于 3.10 的解释器上认；同一个测试文件里别的报错照旧是失败。
        """
        hardlink = "test_swarm_review_packet.ReviewPacketTests.test_linked_copy_rejected"
        message = "AttributeError: 'PosixPath' object has no attribute 'hardlink_to'"
        error = {"outcome": "error", "id": hardlink, "message": message}
        self.assertEqual(steps.classify_test(error, {}, (3, 9)), ("not_available", "python_too_old"))
        self.assertEqual(steps.classify_test({**error, "message": message.replace("PosixPath", "WindowsPath")}, {}, (3, 8)), ("not_available", "python_too_old"))
        self.assertIn("标准库接口", reason_text("python_too_old"))
        failures = [(error, (3, 10)), (error, (3, 13)), (error, None),  # 够新的解释器上、或没给版本时，报错就是报错
                    ({**error, "message": "AttributeError: 'PosixPath' object has no attribute 'is_junction'"}, (3, 9)),
                    ({**error, "message": "AttributeError: 'NoneType' object has no attribute 'hardlink_to'"}, (3, 9)),
                    ({**error, "message": "AttributeError: 'Packet' object has no attribute 'verify'"}, (3, 9)),
                    ({**error, "message": message + " while exporting"}, (3, 9)),
                    ({**error, "message": "ValueError: " + message}, (3, 9)),
                    ({**error, "outcome": "failure"}, (3, 9))]
        for result, version in failures:
            with self.subTest(message=result["message"], version=version):
                self.assertEqual(steps.classify_test(result, {}, version)[0], "failed")
        self.assertNotIn("test_swarm_review_packet", catalog.MODERN_PYTHON_TEST_MODULES)  # 不按测试文件整个放过
        # 只认清单点名的那条用例。别的用例报同一句话（多半是被测代码里调用了 hardlink_to），是那段代码在 3.9 上跑不了：失败。
        self.assertEqual(catalog.PY310_STDLIB_API_TESTS, (hardlink,))
        others = ["test_swarm_review_packet.ReviewPacketTests.test_packet_roundtrip", "test_swarm_review_packet.ReviewPacketTests",
                  "test_int3_blind_three_arm.TestFreeze.test_x", hardlink + "_again", ""]
        for other in others:
            with self.subTest(other_id=other):
                self.assertEqual(steps.classify_test({**error, "id": other}, {}, (3, 9)), ("failed", "test_error"))
        self.assertEqual(steps.classify_test({"outcome": "error", "message": message}, {}, (3, 9)), ("failed", "test_error"))  # 没有编号
        lone = CatalogueCompletenessTests.lone_entry()["id"]
        blamed = self.world("old-other", python=(3, 9), tweak={"test_outcomes": {lone: {"outcome": "error", "message": message}}}).report("r")
        got = self.assert_step(blamed, "tests.gated", "failed", "tests_failed:1")
        entry = next(t for t in got["outputs"]["tests"] if t["id"] == lone)
        self.assertEqual((entry["status"], entry["reason_code"]), ("failed", "test_error"))
        old = self.world("old", python=(3, 9), tweak={"test_outcomes": {hardlink: {"outcome": "error", "message": message}}}).report("r")
        got = self.assert_step(old, "tests.gated", "skipped", "tests_not_run:1")
        entry = next(t for t in got["outputs"]["tests"] if t["id"] == hardlink)
        self.assertEqual((entry["unittest_outcome"], entry["status"], entry["reason_code"]), ("error", "not_available", "python_too_old"))
        new = self.world("new", tweak={"test_outcomes": {hardlink: {"outcome": "error", "message": message}}}).report("r")
        self.assert_step(new, "tests.gated", "failed", "tests_failed:1")

    def test_a_leftover_directory_is_not_mistaken_for_a_module_on_this_sha(self) -> None:
        """切换分支后只剩 __pycache__ 的目录不算模块在本 SHA 上：要看的是检出里的入口源文件。"""
        root = self.tmp / "checkout"
        (root / "research" / "int4_leftover_pkg" / "__pycache__").mkdir(parents=True)
        (root / "research" / "int4_leftover_pkg" / "__pycache__" / "cli.cpython-313.pyc").write_bytes(b"\x00")
        (root / "research" / "int4_real_pkg").mkdir()
        (root / "research" / "int4_real_pkg" / "cli.py").write_text("", encoding="utf-8")
        (root / "research" / "int4_main_pkg").mkdir()
        (root / "research" / "int4_main_pkg" / "__main__.py").write_text("", encoding="utf-8")
        (root / "research" / "int4_dir_as_entry" / "cli.py").mkdir(parents=True)  # 入口的名字在，但是个目录
        entries = {"research.int4_leftover_pkg": "cli.py", "research.int4_real_pkg": "cli.py", "research.int4_main_pkg": "__main__.py",
                   "research.int4_dir_as_entry": "cli.py"}
        with mock.patch.dict(catalog.ENTRY_FILES, entries):
            self.assertFalse(steps.default_module_available("research.int4_leftover_pkg", root))
            self.assertTrue(steps.default_module_available("research.int4_real_pkg", root))
            self.assertTrue(steps.default_module_available("research.int4_main_pkg", root))
            self.assertFalse(steps.default_module_available("research.int4_dir_as_entry", root))
        self.assertFalse(steps.default_module_available("research.int4_no_such_pkg", root))
        self.assertFalse(steps.default_module_available("research.int4_no_such_pkg"))
        self.assertTrue(steps.default_module_available("research.assembly"))  # 默认看的是本检出
        self.assertEqual(set(catalog.ENTRY_FILES), {catalog.INT1, catalog.INT2, catalog.INT3})

    def test_a_module_reachable_only_through_the_import_path_is_not_on_this_sha(self) -> None:
        """`research/` 是命名空间包：导入路径上另一处的 `research/<模块>` 能被 find_spec 找到，但它不在本检出里，不算在本 SHA 上。"""
        import importlib.util

        checkout, foreign = self.tmp / "checkout", self.tmp / "elsewhere"
        (checkout / "research" / "int4_local_pkg").mkdir(parents=True)
        (checkout / "research" / "int4_local_pkg" / "cli.py").write_text("", encoding="utf-8")
        (foreign / "research" / "int4_foreign_pkg").mkdir(parents=True)
        (foreign / "research" / "int4_foreign_pkg" / "cli.py").write_text("", encoding="utf-8")
        entries = {"research.int4_foreign_pkg": "cli.py", "research.int4_local_pkg": "cli.py", "research.int4_linked_pkg": "cli.py",
                   "research.int4_linked_file": "cli.py"}
        sys.path.append(str(foreign))
        self.addCleanup(importlib.invalidate_caches)
        self.addCleanup(sys.path.remove, str(foreign))
        importlib.invalidate_caches()
        spec = importlib.util.find_spec("research.int4_foreign_pkg")  # 这正是只看导入路径会错的地方：找得到，入口文件也在
        self.assertIsNotNone(spec)
        self.assertTrue((Path(list(spec.submodule_search_locations)[0]) / "cli.py").is_file())
        with mock.patch.dict(catalog.ENTRY_FILES, entries):
            self.assertFalse(steps.default_module_available("research.int4_foreign_pkg"))  # 本检出里没有
            self.assertFalse(steps.default_module_available("research.int4_foreign_pkg", checkout))
            self.assertTrue(steps.default_module_available("research.int4_foreign_pkg", foreign))  # 把那一处当检出看时才在
            self.assertTrue(steps.default_module_available("research.int4_local_pkg", checkout))
            # 上下文默认用的就是这条规则，并且按它自己的检出目录看
            there = steps.Context(repo_root=checkout, out_dir=self.tmp / "out", env={})
            self.assertEqual([there.module_available(m) for m in ("research.int4_local_pkg", "research.int4_foreign_pkg")], [True, False])
            if steps.default_symlink_probe(self.tmp / "links"):  # 检出里的符号链接指到检出之外：目录或入口文件，都不算
                os.symlink(foreign / "research" / "int4_foreign_pkg", checkout / "research" / "int4_linked_pkg")
                (checkout / "research" / "int4_linked_file").mkdir()
                os.symlink(foreign / "research" / "int4_foreign_pkg" / "cli.py", checkout / "research" / "int4_linked_file" / "cli.py")
                self.assertTrue((checkout / "research" / "int4_linked_pkg" / "cli.py").is_file())
                self.assertFalse(steps.default_module_available("research.int4_linked_pkg", checkout))
                self.assertFalse(steps.default_module_available("research.int4_linked_file", checkout))

    def test_run_refuses_when_children_would_import_research_from_outside_the_checkout(self) -> None:
        """子进程读到的 `research` 目录不全是本检出时，一步都不执行、不出报告；全是本检出（写几遍都行）才往下走。"""
        own = str(REPO_ROOT / "research")
        elsewhere = self.tmp / "elsewhere" / "research"
        elsewhere.mkdir(parents=True)
        refused = {
            "另一处多出一份": {"research_locations": [own, str(elsewhere)]},
            "只有另一处": {"research_locations": [str(elsewhere)]},
            "不存在的目录": {"research_locations": [own, str(self.tmp / "gone" / "research")]},
            "一处都没有": {"research_locations": []},
            "探针非 0 退出": {"import_probe": (1, "", "boom")},
            "探针输出不是 JSON": {"import_probe": (0, "not json", "")},
            "探针输出没有这个键": {"import_probe": (0, "{}", "")},
            "探针输出不是路径列表": {"import_probe": (0, json.dumps({"research": own}), "")},
            "列表里不是字符串": {"import_probe": (0, json.dumps({"research": [own, None]}), "")},
        }
        for number, (label, tweak) in enumerate(refused.items()):
            with self.subTest(label):
                world = self.world(f"refused{number}", tweak=tweak)
                with self.assertRaises(AssemblyError) as caught:
                    world.report("r")
                self.assertIn("no report was written", str(caught.exception))
                self.assertEqual(world.calls, [[sys.executable, "-c", steps.IMPORT_PROBE]])  # 探针是第一条，也是唯一一条命令
                if label in ("另一处多出一份", "只有另一处"):  # 报错里点名检出之外的那个目录，不点本检出
                    self.assertIn(repr([str(elsewhere)]), str(caught.exception))
        same_place = str(REPO_ROOT / "research" / ".." / "research")
        accepted = self.world("twice", tweak={"research_locations": [own, own, same_place]})
        rep = accepted.report("r")
        self.assertEqual(accepted.calls[0], [sys.executable, "-c", steps.IMPORT_PROBE])
        self.assertEqual(rep["deterministic"]["child_imports"], {"package": "research", "only_from_checkout": True})
        self.assertEqual(rep["local"]["child_imports"], {"locations": sorted({own, same_place}), "import_path_env_set": []})
        self.assertIn("子进程导入 `research` 的位置：只有本检出", report.render_markdown(rep))

    def test_import_path_variables_are_recorded_by_name_only_and_outside_the_deterministic_section(self) -> None:
        plain = self.world("plain").report("r")
        world = self.world("pythonpath")
        world.env.update({"PYTHONPATH": str(self.tmp / "somewhere"), "PYTHONSAFEPATH": "", "PYTHONHOME": "x"})
        rep = world.report("r")
        self.assertEqual(rep["local"]["child_imports"]["import_path_env_set"], ["PYTHONHOME", "PYTHONPATH"])  # 空值算没有设置
        self.assertEqual(plain["local"]["child_imports"]["import_path_env_set"], [])
        self.assertEqual(rep["deterministic"], plain["deterministic"])
        self.assertNotIn("somewhere", json.dumps(rep["deterministic"], ensure_ascii=False))
        self.assertIn("本机设置了的导入路径环境变量（只记名字，不参与对齐）：`PYTHONHOME`、`PYTHONPATH`", report.render_markdown(rep))
        self.assertIn("本机设置了的导入路径环境变量（只记名字，不参与对齐）：无", report.render_markdown(plain))

    def test_symlink_probe_reports_what_the_platform_allows_and_leaves_nothing_behind(self) -> None:
        target = self.tmp / "probe"
        allowed = steps.default_symlink_probe(target)
        self.assertEqual(list(target.iterdir()), [])
        with mock.patch.object(steps.os, "symlink", side_effect=OSError("no privilege")):
            self.assertFalse(steps.default_symlink_probe(target))
        self.assertIsInstance(allowed, bool)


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
        for needle in (str(self.tmp), self.tmp.as_posix(), str(REPO_ROOT), REPO_ROOT.as_posix(), sys.executable, "duration_ms", "elapsed"):
            self.assertNotIn(needle, text, needle)
        # 家目录、临时目录可能很短（/tmp、/data），按路径边界查，不按子串查
        self.assertIsNone(needle_pattern(host_needles()).search(text))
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

    def test_short_temp_or_home_paths_do_not_change_the_digest(self) -> None:
        """临时目录是 /data 的机器上，相对路径 research/…/data/… 不是本机路径；确定性段不得随 TMPDIR、HOME 变化。"""
        cases = [("research/relation_evidence/data/e1-candidates-be00a46.json", False), ("kb/entries/tmp/x.json", False),
                 ("wrote /data/out.json", True), ("/data", True), ("see file:///data/x", True), ("path=/data/x", True),
                 ("/database/x", False), ("a/data", False)]
        for text, redacted in cases:
            with self.subTest(text=text):
                self.assertEqual(scrub({"v": text}, ["/data"])[1], ["$.v"] if redacted else [])
        self.assertEqual(scrub({"v": "C:\\Users\\me\\out.json"}, ["C:\\Users\\me"])[1], ["$.v"])
        normal = self.world("a").report("r")
        with mock.patch("research.assembly.common.tempfile.gettempdir", return_value="/data"), \
                mock.patch("research.assembly.common.Path.home", return_value=Path("/tmp")):
            moved = self.world("b").report("r")
        self.assertEqual(moved["deterministic"]["redactions"], [])
        self.assertEqual(moved["deterministic_sha256"], normal["deterministic_sha256"])
        self.assertEqual(moved["deterministic"]["source"]["frozen_candidates"]["path"], FROZEN_CANDIDATES)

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

    def test_role_and_binary_digests_are_covered_by_the_report_digest(self) -> None:
        a, b = self.pair(tweak={"binary_bytes": b"another-build:"})
        self.assertEqual(report.envelope_digest(a), a["report_sha256"])
        self.assertNotEqual(a["report_sha256"], b["report_sha256"])
        flipped = copy.deepcopy(a)
        flipped["role"] = "rerunner"
        with self.assertRaisesRegex(AssemblyError, "report_sha256"):
            compare.compare_reports(a, flipped)
        # 把 A 的二进制散列贴进 B，想让 --same-binaries 判一致
        pasted = copy.deepcopy(b)
        pasted["build_dependent"] = copy.deepcopy(a["build_dependent"])
        with self.assertRaisesRegex(AssemblyError, "report_sha256"):
            compare.compare_reports(a, pasted, same_binaries=True)
        missing = copy.deepcopy(b)
        del missing["build_dependent"]
        with self.assertRaises(AssemblyError):
            compare.compare_reports(a, missing)
        # 构建相关段被掏空后重算摘要：摘要对得上，但这一段不成形，照样拒收
        for hollow in ({}, {"binaries": None}, []):
            emptied = copy.deepcopy(b)
            emptied["build_dependent"] = hollow
            emptied["report_sha256"] = report.envelope_digest(emptied)
            with self.subTest(build_dependent=hollow), self.assertRaisesRegex(AssemblyError, "build_dependent"):
                compare.compare_reports(a, emptied)
        self.assertEqual(compare.compare_reports(a, b, same_binaries=True)["verdict"], "mismatch")

    def test_match_requires_equal_digests_and_values_of_the_same_type(self) -> None:
        a, b = self.pair()
        # 步骤列表倒序：逐字段按编号对齐看不出差别，但摘要不同，不能判一致
        reordered = copy.deepcopy(b)
        reordered["deterministic"]["steps"].reverse()
        got = compare.compare_reports(a, reseal(reordered))
        self.assertEqual((got["verdict"], [m["path"] for m in got["mismatches"]]), ("mismatch", ["deterministic_sha256"]))
        self.assertIn("顺序或结构不同", compare.render_text(got))
        # true 写成 1、0 写成 false：Python 里相等，报告里不等
        retyped = copy.deepcopy(b)
        dry = next(s for s in retyped["deterministic"]["steps"] if s["id"] == "selfcheck.runner_dry_run")
        dry["exit_code"], dry["expectations"][0]["ok"] = False, 1
        paths = {m["path"] for m in compare.compare_reports(a, reseal(retyped))["mismatches"]}
        self.assertEqual(paths, {"steps[selfcheck.runner_dry_run].exit_code", "steps[selfcheck.runner_dry_run].expectations[verdict].ok"})
        # 带点的键名与嵌套键压平后同名
        dotted = copy.deepcopy(b)
        dotted["deterministic"]["lean"] = {"available": True, "reason_code": None, "x.y": 1}
        nested = copy.deepcopy(a)
        nested["deterministic"]["lean"] = {"available": True, "reason_code": None, "x": {"y": 1}}
        got = compare.compare_reports(reseal(nested), reseal(dotted))
        self.assertEqual((got["verdict"], [m["path"] for m in got["mismatches"]]), ("mismatch", ["deterministic_sha256"]))
        self.assertEqual(compare.compare_reports(a, b)["a"]["report_sha256"], a["report_sha256"])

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

    @staticmethod
    def met(rep: dict, rerun: dict | None = None, *, acknowledge: bool = True) -> dict:
        """一份“人工已全部确认”的门禁文件：确认的 dev SHA 取报告的 HEAD，确认的复跑报告取给定的那一份。"""
        gates = load_json(PKG / "gates.json")
        for gate in gates["gates"].values():
            gate["status"] = "met"
        gates["gates"]["int_modules_merged_same_sha"]["dev_sha"] = rep["deterministic"]["git"]["head_sha"] or HEAD
        gates["gates"]["independent_rerunner"]["rerun_report_sha256"] = rerun["report_sha256"] if rerun else "e" * 64
        # 签认的是判定会列出的每一条：报告里的模块自报未过项，加上回执不是整体通过时的那一项
        gates["acknowledged_module_unmet_items"] = [i["id"] for i in decide.unmet_items(rep, {})] if acknowledge else []
        gates["snapshot"].update({"confirmed": True, "confirmed_on": DecideTests.DAY})
        return gates

    def setUp(self) -> None:
        super().setUp()
        self.report = self.world("a").report("r")
        self.rerun = self.world("b").report("r", role="rerunner")
        self.gates = self.met(self.report, self.rerun)

    def pair(self, name: str, **kwargs) -> tuple[dict, dict, dict]:
        rep = self.world(name + "-a", **kwargs).report("r")
        rerun = self.world(name + "-b", **kwargs).report("r", role="rerunner")
        return rep, rerun, self.met(rep, rerun)

    def decisions(self, rep=None, gates=None, rerun="default", day=None, **kwargs) -> dict:
        got = decide.decide(rep or self.report, gates or self.gates, self.rerun if rerun == "default" else rerun, day or self.DAY, **kwargs)
        return got["sessions"]

    def codes(self, sessions: dict, name: str = "offline_single_round") -> set[str]:
        return {b["code"] for b in sessions[name]["blockers"]}

    def test_a_report_written_by_another_tool_version_is_a_gap_not_a_go(self) -> None:
        """判定用的是这一版的规则。别的版本写的报告，步骤、期望值、门控清单可能不是同一套：算缺项，重跑。"""
        def versioned(rep: dict, version) -> dict:
            out = copy.deepcopy(rep)
            if version is ...:
                del out["deterministic"]["tool_version"]
            else:
                out["deterministic"]["tool_version"] = version
            return reseal(out)

        self.assertEqual({s["decision"] for s in self.decisions().values()}, {"go"})
        for version in ("pm725-assembly/0.9.0", "pm725-assembly/0.11.0", "pm725-assembly/0.13.0", "", None, 7, ...):
            with self.subTest(version=version):
                # 两份报告出自同一个旧版本、彼此逐字节一致：别的条件全部满足，只差这一条
                rep, rerun = versioned(self.report, version), versioned(self.rerun, version)
                got = decide.decide(rep, self.met(rep, rerun), rerun, self.DAY, today=self.DAY)
                for name, session in got["sessions"].items():
                    self.assertEqual((session["decision"], [(b["code"], b["class"]) for b in session["blockers"]]),
                                     ("conditional", [("report_tool_version_differs", "missing")]), name)
                    self.assertIn("'pm725-assembly/0.12.0'", session["blockers"][0]["detail"])
                self.assertIn("report_tool_version_differs", decide.render_markdown(got))

    def test_go_needs_everything_at_once(self) -> None:
        got = decide.decide(self.report, self.gates, self.rerun, self.DAY, today=self.DAY)
        self.assertEqual({k: v["decision"] for k, v in got["sessions"].items()},
                         {"offline_single_round": "go", "paid_three_arm": "go", "two_round": "go", "public_network": "go"})
        self.assertTrue(all(v["blockers"] == [] for v in got["sessions"].values()))
        # 即使是 go，模块自报的未过项也逐条写在判定文件里，并标明是谁签认放行的
        self.assertEqual([(i["id"], i["acknowledged"]) for i in got["module_reported_unmet_items"]], [(i, True) for i in INT1_BLOCKING_IDS])
        text = decide.render_markdown(got)
        self.assertIn("## 模块自报未过项", text)
        self.assertIn("`int1:unmet:pair_49_does_not_close`（已由维护者签认）", text)
        self.assertIn(f"`{INT1_RECEIPT_ITEM_ID}`（已由维护者签认）：固定源复核回执（int1.recheck）的状态是 required_checks_passed，不是整体通过", text)
        self.assertIn("独立性只由人工门禁 independent_rerunner 担保", text)
        self.assertEqual((got["report"]["head_sha"], got["report"]["base_sha"], got["report"]["head_on_base"], got["gates"]["confirmed_dev_sha"]),
                         (HEAD, HEAD, True, HEAD))
        self.assertEqual((got["rerun"]["report_sha256"], got["rerun"]["verdict"]), (self.rerun["report_sha256"], "match"))

    def test_module_reported_unmet_items_block_until_a_maintainer_acknowledges_each_by_name(self) -> None:
        self.assertEqual([i["id"] for i in self.report["deterministic"]["totals"]["module_unmet_items"]], INT1_UNMET_IDS)
        gates = self.met(self.report, self.rerun, acknowledge=False)
        got = decide.decide(self.report, gates, self.rerun, self.DAY)
        self.assertEqual({v["decision"] for v in got["sessions"].values()}, {"conditional"})
        self.assertEqual(self.codes(got["sessions"]), {"module_unmet_item:" + i for i in INT1_BLOCKING_IDS})
        text = decide.render_markdown(got)
        self.assertIn("`int1:unmet:pair_49_does_not_close`（**未签认，阻塞**）", text)
        self.assertIn(f"`{INT1_UNMET_IDS[2]}`", text)
        self.assertNotIn("没有阻塞项", text)
        gates["acknowledged_module_unmet_items"] = [INT1_UNMET_IDS[0], "int1:unmet:some_other_item"]  # 只签了一条；签别的不算
        sessions = self.decisions(gates=gates)
        self.assertEqual(self.codes(sessions), {"module_unmet_item:" + i for i in INT1_BLOCKING_IDS[1:]})
        self.assertEqual({v["decision"] for v in sessions.values()}, {"conditional"})
        # 固定源复核没有全部执行这一条是 INT-1 自己报的未过项：与别的一样逐条阻塞，签认了才放行
        self.assertIn("module_unmet_item:int1:unmet:fixed_source_recheck_not_fully_executed", self.codes(sessions))
        # 工具不认识的未过项照样转录并阻塞：条数和名字都不写死，模块报几条就是几条
        more = lambda doc: doc["unmet_items"].extend(["an_item_added_after_this_tool_was_written", "and_another"])
        rep = self.world("more", tweak={"after": {INT1_CLI + " run": edits_file("--out-dir", "run-status.json", more)}}).report("r")
        listed = [i["id"] for i in rep["deterministic"]["totals"]["module_unmet_items"]]
        self.assertEqual(listed, INT1_UNMET_IDS[:2] + ["int1:unmet:an_item_added_after_this_tool_was_written", "int1:unmet:and_another"] + INT1_UNMET_IDS[2:])
        self.assertEqual({s["status"] for s in rep["deterministic"]["steps"]}, {"passed"})  # 转录，不改判：步骤照样全过
        blocked = self.decisions(rep=rep, gates=self.met(rep, acknowledge=False), rerun=None)
        self.assertLessEqual({"module_unmet_item:" + i for i in listed}, self.codes(blocked))
        self.assertNotIn("go", {v["decision"] for v in blocked.values()})
        none = self.world("none", tweak={"after": {INT1_CLI + " run": edits_file("--out-dir", "run-status.json", lambda doc: doc.update(
            unmet_items=[], issue_acceptance=[{"item": "x", "status": "met"}]))}}).report("r")
        self.assertEqual((none["deterministic"]["totals"]["module_unmet_items"], none["deterministic"]["totals"]["module_unmet_items_unreadable"]), ([], []))
        # INT-3 运行里若带完整性问题，同样逐条列出；编号带这一条内容的摘要
        found = {"code": "int2_frozen_mismatch", "path": "x"}
        issue_id = "int3:integrity_issues:int2_frozen_mismatch:" + digest(found)[:16]
        issue = {"after": {INT3_CLI + " run": edits_stdout(put("integrity_issues", [found]))}}
        rep = self.world("i3", tweak=issue).report("r")
        self.assertIn(issue_id, [i["id"] for i in rep["deterministic"]["totals"]["module_unmet_items"]])
        self.assertIn("module_unmet_item:" + issue_id, self.codes(self.decisions(rep=rep, gates=self.met(rep, acknowledge=False), rerun=None)))
        self.assertIn(issue_id, report.render_markdown(rep))

    def test_one_acknowledgement_covers_one_item_and_only_with_the_content_it_was_given_for(self) -> None:
        """编号带条目内容的摘要：同一个代码下的几条、同一位置上换了文字的一条，各要各的签认；编号重复时整条线不放行。"""
        def all_go(rep: dict, rerun: dict, acknowledged: list[str]) -> tuple[set[str], set[str]]:
            gates = self.met(rep, rerun, acknowledge=False)
            gates["acknowledged_module_unmet_items"] = list(INT1_BLOCKING_IDS) + acknowledged
            sessions = self.decisions(rep=rep, gates=gates, rerun=rerun, today=self.DAY)
            return {v["decision"] for v in sessions.values()}, self.codes(sessions)

        # INT-3 报了三条代码相同、路径不同的问题：三个不同的编号，签一条只放行一条
        issues = [{"code": "int2_frozen_mismatch", "path": f"arm_{arm}"} for arm in "ABC"]
        ids = ["int3:integrity_issues:int2_frozen_mismatch:" + digest(i)[:16] for i in issues]
        rep, rerun, _gates = self.pair("three", tweak={"after": {INT3_CLI + " run": edits_stdout(put("integrity_issues", issues))}})
        self.assertEqual([i["id"] for i in rep["deterministic"]["totals"]["module_unmet_items"] if i["module"] == "int3"], ids)
        self.assertEqual(len(set(ids)), 3)
        self.assertEqual(all_go(rep, rerun, ids[:1]), ({"conditional"}, {"module_unmet_item:" + i for i in ids[1:]}))
        self.assertEqual(all_go(rep, rerun, ["int3:integrity_issues:int2_frozen_mismatch"]), ({"conditional"}, {"module_unmet_item:" + i for i in ids}))
        self.assertEqual(all_go(rep, rerun, ids), ({"go"}, set()))
        # 完全相同的两条：编号相同，一次签认会盖住两条，所以签了也不放行
        rep, rerun, _gates = self.pair("twins", tweak={"after": {INT3_CLI + " run": edits_stdout(put("verify_issues", [issues[0], dict(issues[0])]))}})
        twin = "int3:verify_issues:int2_frozen_mismatch:" + digest(issues[0])[:16]
        self.assertEqual([i["id"] for i in rep["deterministic"]["totals"]["module_unmet_items"] if i["module"] == "int3"], [twin, twin])
        decisions, codes = all_go(rep, rerun, [twin])
        self.assertEqual((decisions, codes), ({"conditional"}, {"module_unmet_item_ids_not_unique"}))
        got = decide.decide(rep, self.met(rep, rerun), rerun, self.DAY)
        self.assertIn("**`module_unmet_item_ids_not_unique`**", decide.render_markdown(got))
        # INT-1 重复报同一个代码：同样不放行
        again = lambda doc: doc["unmet_items"].append("pair_49_does_not_close")
        rep, rerun, gates = self.pair("again", tweak={"after": {INT1_CLI + " run": edits_file("--out-dir", "run-status.json", again)}})
        self.assertEqual(self.codes(self.decisions(rep=rep, gates=gates, rerun=rerun)), {"module_unmet_item_ids_not_unique"})
        # INT-1 的验收项：位置、状态都没变，文字换了，就是另一条；早先的签认不跟过来
        reworded = put("issue_acceptance", [{"item": "另一件没有做完的事", "status": "partial"}])
        rep, rerun, _gates = self.pair("reworded", tweak={"after": {INT1_CLI + " run": edits_file("--out-dir", "run-status.json", reworded)}})
        new_id = "int1:issue_acceptance:1:partial:" + digest({"item": "另一件没有做完的事", "status": "partial"})[:16]
        self.assertNotEqual(new_id, INT1_UNMET_IDS[2])
        self.assertEqual(all_go(rep, rerun, []), ({"conditional"}, {"module_unmet_item:" + new_id}))
        self.assertEqual(all_go(rep, rerun, [new_id]), ({"go"}, set()))
        # 状态读不出的验收项、不是代码的未过项：照样成为一条，不会被当成 met 略过，也不会让运行崩掉
        odd = lambda doc: (doc["issue_acceptance"].extend([{"item": "y"}, "z", {"item": "w", "status": "met"}]), doc["unmet_items"].append({"code": "q"}))
        rep = self.world("odd", tweak={"after": {INT1_CLI + " run": edits_file("--out-dir", "run-status.json", odd)}}).report("r")
        listed = {i["id"]: i["detail"] for i in rep["deterministic"]["totals"]["module_unmet_items"]}
        self.assertEqual({k: v for k, v in listed.items() if k not in INT1_UNMET_IDS}, {
            "int1:unmet:" + digest({"code": "q"})[:16]: '{"code": "q"}',
            "int1:issue_acceptance:2:None:" + digest({"item": "y"})[:16]: "y",
            "int1:issue_acceptance:3:None:" + digest("z")[:16]: "z"})

    def test_module_lists_that_cannot_be_read_are_never_taken_as_nothing_unmet(self) -> None:
        """模块报未过项的字段缺失、是 null 或改了名字：步骤失败，判定另记一条缺项，判定文件不写“报告里没有”。"""
        in_status = lambda change: {INT1_CLI + " run": edits_file("--out-dir", "run-status.json", change)}
        both_null = lambda d: d.update(unmet_items=None, issue_acceptance=None)

        def renamed(doc):  # 问题还在，只是换了个键
            doc["integrity_findings"] = [{"code": "int2_frozen_mismatch", "path": "arm_A"}]
            del doc["integrity_issues"], doc["verify_issues"]

        cases = {
            "int1_both_null": (in_status(both_null), "int1.run", "unmet_items", ["int1:unmet_items", "int1:issue_acceptance"]),
            "int1_acceptance_missing": (in_status(lambda d: d.pop("issue_acceptance")), "int1.run", "issue_acceptance", ["int1:issue_acceptance"]),
            "int3_lists_renamed": ({INT3_CLI + " run": edits_stdout(renamed)}, "int3.run", "integrity_issues",
                                   ["int3:integrity_issues", "int3:verify_issues"]),
            "int3_lists_null": ({INT3_CLI + " run": edits_stdout(lambda d: d.update(integrity_issues=None, verify_issues=None))}, "int3.run",
                                "integrity_issues", ["int3:integrity_issues", "int3:verify_issues"]),
        }
        for name, (after, step_id, field, unreadable) in cases.items():
            with self.subTest(case=name):
                rep, rerun, gates = self.pair(name, tweak={"after": after})
                self.assert_step(rep, step_id, "failed", f"unmet_list_unreadable:{field}")
                self.assertIn("读不出它报了哪些未过项", self.step(rep, step_id)["reason"])
                self.assertEqual(rep["deterministic"]["totals"]["module_unmet_items_unreadable"], unreadable)
                self.assertIn("读不出不等于没有未过项", report.render_markdown(rep))
                got = decide.decide(rep, gates, rerun, self.DAY, today=self.DAY)
                self.assertEqual({v["decision"] for v in got["sessions"].values()}, {"no_go"})
                self.assertLessEqual({f"step_failed:{step_id}", *(f"module_unmet_items_unreadable:{u}" for u in unreadable)}, self.codes(got["sessions"]))
                text = decide.render_markdown(got)
                self.assertNotIn("报告里没有", text)
                self.assertNotIn("没有阻塞项", text)
                self.assertIn(f"**`module_unmet_items_unreadable:{unreadable[0]}`**", text)
        # 步骤根本没有留下输出（模块不在本 SHA）：不记“读不出”，由步骤自己的状态说明
        absent = self.world("absent", modules=False).report("r")
        self.assertEqual(absent["deterministic"]["totals"]["module_unmet_items_unreadable"], [])
        # 报告里这两项本身不成形（旧版本工具出的报告，或改完重算的报告）：同样读不出，不是 go
        for number, change in enumerate((lambda t: t.update(module_unmet_items=None), lambda t: t.pop("module_unmet_items"),
                                         lambda t: t.pop("module_unmet_items_unreadable"), lambda t: t.update(module_unmet_items_unreadable=None))):
            with self.subTest(resealed=number):
                edited = copy.deepcopy(self.report)
                change(edited["deterministic"]["totals"])
                sessions = self.decisions(rep=reseal(edited), gates=self.met(self.report, self.rerun))
                self.assertIn("module_unmet_items_unreadable:report", self.codes(sessions))
                self.assertNotIn("go", {v["decision"] for v in sessions.values()})
        # 对照：两个模块都明说了空列表、验收项全是 met，并且固定源复核回执整体通过，才是“没有未过项”
        clean = lambda d: d.update(unmet_items=[], issue_acceptance=[{"item": "x", "status": "met"}])
        rep, rerun, gates = self.pair("clean", tweak={"after": in_status(clean), "receipt_fully_executed": True})
        self.assertEqual(gates["acknowledged_module_unmet_items"], [])
        got = decide.decide(rep, gates, rerun, self.DAY, today=self.DAY)
        self.assertEqual(({v["decision"] for v in got["sessions"].values()}, got["module_reported_unmet_items"]), ({"go"}, []))
        self.assertIn("- 报告里没有。", decide.render_markdown(got))

    def test_a_receipt_that_is_not_fully_passed_blocks_whatever_the_module_lists_say(self) -> None:
        """回执不是整体通过，判定就多挡一条，直接取自报告里第 14 步转录的回执状态；INT-1 自己的未过项清单是空的也一样。"""
        in_status = lambda change: {INT1_CLI + " run": edits_file("--out-dir", "run-status.json", change)}
        emptied = lambda d: d.update(unmet_items=[], issue_acceptance=[])
        code = "module_unmet_item:" + INT1_RECEIPT_ITEM_ID
        # 默认的回执是“必过项全过”：这一项不在报告的 totals 里，由判定读出；编号与按回执内容独立算出的一致
        self.assertNotIn(INT1_RECEIPT_ITEM_ID, [i["id"] for i in self.report["deterministic"]["totals"]["module_unmet_items"]])
        self.assertEqual([i["id"] for i in decide.unmet_items(self.report, {})], INT1_BLOCKING_IDS)
        step = self.step(self.report, "int1.recheck")
        self.assertEqual(report.recheck_receipt_item(step), {
            "id": INT1_RECEIPT_ITEM_ID, "module": "int1", "kind": "recheck_receipt_not_fully_passed",
            "detail": "固定源复核回执（int1.recheck）的状态是 required_checks_passed，不是整体通过；"
                      "逐项读到不是 passed 的子项：atlas_entries_binding = not_run、upstream_recheck_from_source = not_available"})
        # INT-1 把两份清单都写成空列表，回执照旧：26 步全过，报告里一条未过项也没有。此前这样就是 go
        rep, rerun, _gates = self.pair("emptied", tweak={"after": in_status(emptied)})
        self.assertEqual({s["status"] for s in rep["deterministic"]["steps"]}, {"passed"})
        self.assertEqual((rep["deterministic"]["totals"]["module_unmet_items"], rep["deterministic"]["totals"]["module_unmet_items_unreadable"]), ([], []))
        self.assertEqual(self.step(rep, "int1.recheck")["outputs"]["receipt_status"], "required_checks_passed")
        got = decide.decide(rep, self.met(rep, rerun, acknowledge=False), rerun, self.DAY, today=self.DAY)
        self.assertEqual({v["decision"] for v in got["sessions"].values()}, {"conditional"})
        for name in got["sessions"]:
            self.assertEqual(self.codes(got["sessions"], name), {code})
        self.assertEqual([(i["id"], i["kind"], i["acknowledged"]) for i in got["module_reported_unmet_items"]],
                         [(INT1_RECEIPT_ITEM_ID, "recheck_receipt_not_fully_passed", False)])
        blocker = next(b for b in got["sessions"]["two_round"]["blockers"] if b["code"] == code)
        self.assertEqual(blocker["class"], decide.MISSING)
        self.assertIn("回执不是整体通过，尚未由维护者在门禁文件的 acknowledged_module_unmet_items 里签认", blocker["detail"])
        text = decide.render_markdown(got)
        self.assertIn(f"`{INT1_RECEIPT_ITEM_ID}`（**未签认，阻塞**）", text)
        self.assertNotIn("报告里没有", text)
        self.assertNotIn("没有阻塞项", text)

        def decided(acknowledged: list[str], report_pair=(rep, rerun)) -> tuple[set[str], set[str]]:
            gates = self.met(*report_pair, acknowledge=False)
            gates["acknowledged_module_unmet_items"] = acknowledged
            sessions = self.decisions(rep=report_pair[0], gates=gates, rerun=report_pair[1], today=self.DAY)
            return {v["decision"] for v in sessions.values()}, self.codes(sessions)

        # 只有点名签认这一条才放行：签 INT-1 自己那条未过项的编号、或不带摘要的前缀，都不算
        self.assertEqual(decided(["int1:unmet:fixed_source_recheck_not_fully_executed", "int1:recheck_receipt:required_checks_passed"]),
                         ({"conditional"}, {code}))
        self.assertEqual(decided([INT1_RECEIPT_ITEM_ID]), ({"go"}, set()))
        # 签认只对这份回执的内容有效：换成一个附加项不适用的回执（第 14 步照样通过），编号不同，早先的签认不跟过来
        def one_not_applicable(doc):
            receipt = doc["receipt"]
            receipt["atlas_entries_binding"]["status"] = "not_applicable"
            receipt["unexecuted_checks"] = [u for u in receipt["unexecuted_checks"] if u["id"] != "atlas_entries_binding"]
            receipt["not_applicable_checks"] = ["atlas_entries_binding"]

        other = {"after": {**in_status(emptied), INT1_CLI + " recheck": edits_stdout(one_not_applicable)}}
        pair = self.pair("other", tweak=other)[:2]
        self.assert_step(pair[0], "int1.recheck", "passed")
        other_id = decide.unmet_items(pair[0], {})[0]["id"]
        self.assertTrue(other_id.startswith("int1:recheck_receipt:required_checks_passed:") and other_id != INT1_RECEIPT_ITEM_ID)
        self.assertEqual(decided([INT1_RECEIPT_ITEM_ID], pair), ({"conditional"}, {"module_unmet_item:" + other_id}))
        self.assertEqual(decided([other_id], pair), ({"go"}, set()))
        # 回执整体通过（INT-1 的每条命令都这样说）：没有这一项，不需要签认
        full = self.pair("full", tweak={"after": in_status(emptied), "receipt_fully_executed": True})[:2]
        self.assertEqual({s["status"] for s in full[0]["deterministic"]["steps"]}, {"passed"})
        self.assertEqual(self.step(full[0], "int1.recheck")["outputs"]["receipt_status"], "passed")
        self.assertIsNone(report.recheck_receipt_item(self.step(full[0], "int1.recheck")))
        self.assertNotIn("另记一条待签认项", report.render_markdown(full[0]))
        self.assertEqual(decided([], full), ({"go"}, set()))
        # 第 14 步没有通过时不产生这一项：那时由步骤自己的阻塞项挡着，签认不了
        offline = self.world("offline", lean=False).report("r")
        recheck = self.assert_step(offline, "int1.recheck", "not_available", "lean_unavailable")
        self.assertEqual(recheck["outputs"]["receipt_status"], "required_checks_passed")
        self.assertIsNone(report.recheck_receipt_item(recheck))
        self.assertIn("step_not_available:int1.recheck", self.codes(self.decisions(rep=offline, gates=self.met(offline), rerun=None)))
        self.assertIsNone(report.recheck_receipt_item(None))
        # 报告里第 14 步通过、却没有留下回执状态（别的版本出的报告，或改完重算的报告）：读不出不等于整体通过，照样挡
        for number, change in enumerate((lambda o: o.pop("receipt_status"), lambda o: o.update(receipt_status=None),
                                         lambda o: o.update(receipt_status="ok"), lambda o: o.clear())):
            with self.subTest(resealed=number):
                edited = copy.deepcopy(rep)
                change(self.step(edited, "int1.recheck")["outputs"])
                sessions = self.decisions(rep=reseal(edited), gates=self.met(rep, rerun, acknowledge=False), rerun=None)
                self.assertTrue(any(c.startswith("module_unmet_item:int1:recheck_receipt:") for c in self.codes(sessions)))
                self.assertNotIn("go", {v["decision"] for v in sessions.values()})

    def test_report_must_be_on_the_dev_sha_a_human_confirmed(self) -> None:
        """合入前的分支或临时合并上跑出的 26/26，与验收运行在机器上必须分得开。"""
        merged = "int_modules_merged_same_sha"
        # 临时合并：HEAD 不在 origin/dev 上
        rep, rerun, gates = self.pair("scratch", tweak={"base_sha": "b" * 40, "head_on_base": False})
        self.assertEqual({s["status"] for s in rep["deterministic"]["steps"]}, {"passed"})
        self.assertEqual((rep["deterministic"]["git"]["base_ref"], rep["deterministic"]["git"]["base_sha"],
                          rep["deterministic"]["git"]["head_is_base"], rep["deterministic"]["git"]["head_on_base"]), ("origin/dev", "b" * 40, False, False))
        sessions = self.decisions(rep=rep, gates=gates, rerun=rerun)
        self.assertEqual({v["decision"] for v in sessions.values()}, {"conditional"})
        self.assertEqual(self.codes(sessions), {"head_not_on_git_base", "git_base_differs_from_confirmed_dev_sha"})
        self.assertIn("不是验收运行", report.render_markdown(rep))
        self.assertNotIn("不是基线引用", report.render_markdown(self.report))
        # 基线引用解析不到（没有 fetch）
        rep, rerun, gates = self.pair("nobase", tweak={"base_sha": None})
        self.assertEqual(self.codes(self.decisions(rep=rep, gates=gates, rerun=rerun)), {"git_base_unresolved"})
        # HEAD 在 dev 上，但不是确认人写下的那个 SHA
        gates = copy.deepcopy(self.gates)
        gates["gates"][merged]["dev_sha"] = "d" * 40
        self.assertEqual(self.codes(self.decisions(gates=gates)), {"head_differs_from_confirmed_dev_sha", "git_base_differs_from_confirmed_dev_sha"})
        # 用 --git-base HEAD 让 KB 校验与自己比：基线解析成的提交不是确认的 dev SHA
        rep, rerun, gates = self.pair("selfbase", tweak={"head": "c" * 40, "base_sha": "c" * 40})
        gates["gates"][merged]["dev_sha"] = HEAD
        self.assertEqual(self.codes(self.decisions(rep=rep, gates=gates, rerun=rerun)),
                         {"head_differs_from_confirmed_dev_sha", "git_base_differs_from_confirmed_dev_sha"})
        # 真的把 --git-base 给成 HEAD：基线解析成 HEAD 自己，“HEAD 在基线上”恒为真，门禁里确认的 SHA 也可以照着 HEAD 填。
        # 这样的报告不是验收运行：判定单记一条缺项，报告开头照样提示
        own = self.world("own-a").report("r", git_base="HEAD")
        own_rerun = self.world("own-b").report("r", role="rerunner", git_base="HEAD")
        git = own["deterministic"]["git"]
        self.assertEqual((git["base_ref"], git["base_sha"], git["head_is_base"], git["head_on_base"], own["deterministic"]["selection"]["git_base"]),
                         ("HEAD", HEAD, True, True, "HEAD"))
        self.assertEqual({s["status"] for s in own["deterministic"]["steps"]}, {"passed"})
        sessions = self.decisions(rep=own, gates=self.met(own, own_rerun), rerun=own_rerun, today=self.DAY)
        self.assertEqual(({v["decision"] for v in sessions.values()}, self.codes(sessions)), ({"conditional"}, {"git_base_not_default"}))
        text = report.render_markdown(own)
        self.assertIn("基线引用是 `HEAD`，不是默认的 `origin/dev`（`--git-base` 被改过）", text)
        self.assertIn("本报告不是验收运行", text)
        self.assertEqual((DEFAULT_GIT_BASE, cli.DEFAULT_GIT_BASE, decide.DEFAULT_GIT_BASE), ("origin/dev",) * 3)
        for other in ("dev", "refs/remotes/origin/dev", "origin/main", ""):
            with self.subTest(git_base=other):
                rep = self.world("base-" + (other.replace("/", "-") or "empty")).report("r", git_base=other)
                self.assertIn("git_base_not_default", self.codes(self.decisions(rep=rep, gates=self.met(rep), rerun=None)))
        # 本地 origin/dev 落后：HEAD 是确认的 SHA，基线不是
        rep, rerun, gates = self.pair("stale", tweak={"base_sha": "f" * 40, "head_on_base": False})
        self.assertEqual(self.codes(self.decisions(rep=rep, gates=gates, rerun=rerun)), {"head_not_on_git_base", "git_base_differs_from_confirmed_dev_sha"})
        # 门禁标成 met 却没写 SHA：拒收
        for bad in (None, "", "dfa9ed8", "D" * 40):
            gates = copy.deepcopy(self.gates)
            gates["gates"][merged]["dev_sha"] = bad
            with self.subTest(dev_sha=bad), self.assertRaises(AssemblyError):
                self.decisions(gates=gates)
        # 两个人的 origin/dev 不同步时，报告对不上
        other = self.world("unsynced", tweak={"base_sha": "f" * 40}).report("r", role="rerunner")
        paths = {m["path"] for m in compare.compare_reports(self.report, other)["mismatches"]}
        self.assertEqual(paths, {"git.base_sha", "git.head_is_base"})

    def test_shipped_gate_snapshot_is_dated_unconfirmed_and_blocks_every_session(self) -> None:
        shipped = load_json(PKG / "gates.json")
        self.assertEqual((shipped["snapshot"]["checked_on"], shipped["snapshot"]["confirmed"], shipped["snapshot"]["confirmed_on"]),
                         ("2026-12-25", False, None))
        # 快照写明是怎么读的、谁读的；读的不是维护者，所以仍是未确认
        for phrase in ("只读的 gh 命令", "自动化会话", "不是维护者", "沿用 2026-12-23 快照的说法"):
            self.assertIn(phrase, shipped["snapshot"]["source"])
        merged = shipped["gates"]["int_modules_merged_same_sha"]
        self.assertEqual(len(merged["delivered"]), 4)
        for commit in ("3afc29f", "8e16c9b", "4b694d3", "84fbd75"):
            self.assertIn(commit, " ".join(merged["delivered"]))
        self.assertTrue(any("没有在合入后的同一个 dev SHA 上执行" in item for item in merged["missing"]))
        self.assertFalse(any("还没有合入 dev" in item for item in merged["missing"]))
        self.assertEqual({g["status"] for g in shipped["gates"].values()}, {"not_met"})
        self.assertEqual((shipped["gates"]["int_modules_merged_same_sha"]["dev_sha"], shipped["gates"]["independent_rerunner"]["rerun_report_sha256"],
                          shipped["acknowledged_module_unmet_items"]), (None, None, []))
        for name in ("issue36_independent_sealing", "issue40_budget", "issue37_recovery", "issue38_dual_identity_receipts"):
            self.assertTrue(shipped["gates"][name]["evidence"] and shipped["gates"][name]["missing"], name)
        self.assertEqual({k: tuple(v["required_gates"]) for k, v in shipped["sessions"].items()}, decide.REQUIRED_BY_SESSION)
        self.assertEqual(tuple(shipped["common_required_gates"]), decide.REQUIRED_COMMON)
        # 即使步骤全过、复跑一致，按这份快照四个场次也都是 no_go，并且写明是哪几条
        sessions = self.decisions(gates=shipped, day="2026-12-25")
        self.assertEqual({v["decision"] for v in sessions.values()}, {"no_go"})
        self.assertIn("gate_snapshot_unconfirmed", self.codes(sessions))
        self.assertIn("gate_not_met:issue40_budget", self.codes(sessions, "paid_three_arm"))
        self.assertNotIn("gate_not_met:issue40_budget", self.codes(sessions, "two_round"))
        self.assertIn("gate_not_met:independent_rerunner", self.codes(sessions, "public_network"))
        self.assertIn("module_unmet_item:" + INT1_UNMET_IDS[0], self.codes(sessions))

    def test_each_session_is_blocked_by_its_own_gate(self) -> None:
        for gate, blocked in (("issue36_independent_sealing", {"offline_single_round", "paid_three_arm", "two_round", "public_network"}),
                              ("issue40_budget", {"paid_three_arm"}), ("issue37_recovery", {"two_round"}),
                              ("issue38_dual_identity_receipts", {"public_network"}),
                              ("issue35_semantic_export_merged", {"offline_single_round", "paid_three_arm", "two_round", "public_network"}),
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
        # 判定日期是操作者填的：命令行按系统时钟给出今天，对不上就不是 go
        self.assertEqual(self.codes(self.decisions(today="2027-01-16")), {"decision_date_not_today"})
        self.assertEqual(self.decisions(today=self.DAY)["two_round"]["decision"], "go")
        self.assertEqual(self.codes(self.decisions(gates=gates, day="2027-01-20", today="2027-01-20")), {"gate_snapshot_stale"})

    def test_no_or_unusable_rerun_report_is_never_go(self) -> None:
        self.assertEqual(self.codes(self.decisions(rerun=None)), {"no_independent_rerun_report"})
        self.assertEqual(self.decisions(rerun=None)["paid_three_arm"]["decision"], "conditional")
        # 把总装报告自己当复跑报告交上来
        self.assertEqual(self.codes(self.decisions(rerun=self.report)), {"rerun_is_a_copy_of_the_same_run", "rerun_report_not_the_confirmed_one"})
        # 另一次运行，但角色也是 assembler
        second = self.world("c").report("r")
        self.assertEqual(self.codes(self.decisions(rerun=second)), {"rerun_not_an_independent_pair", "rerun_report_not_the_confirmed_one"})
        # 角色对、内容一致，但二进制散列与维护者确认的那一份不同：不是确认过的报告
        third = self.world("d", tweak={"binary_bytes": b"third-build:"}).report("r", role="rerunner")
        self.assertEqual(self.codes(self.decisions(rerun=third)), {"rerun_report_not_the_confirmed_one"})
        # 局限：角色、确定性段、二进制散列都相同的两份报告，report_sha256 也相同，工具分不出是哪一次运行
        twin = self.world("d2").report("r", role="rerunner")
        self.assertEqual((twin["report_sha256"], self.decisions(rerun=twin)["two_round"]["decision"]), (self.rerun["report_sha256"], "go"))
        # 复跑不一致：负面事实
        differs = self.world("e", tweak={"e1": {"total_cases": 22}}).report("r", role="rerunner")
        sessions = self.decisions(rerun=differs, gates=self.met(self.report, differs))
        self.assertEqual((sessions["two_round"]["decision"], self.codes(sessions)), ("no_go", {"rerun_comparison_mismatch"}))
        # 两边用同一份二进制的说法：散列不同即不一致
        rebuilt = self.world("f", tweak={"binary_bytes": b"another-build:"}).report("r", role="rerunner")
        gates = self.met(self.report, rebuilt)
        self.assertEqual(self.decisions(rerun=rebuilt, gates=gates)["two_round"]["decision"], "go")
        self.assertEqual(self.codes(self.decisions(rerun=rebuilt, gates=gates, same_binaries=True)), {"rerun_comparison_mismatch"})
        # 门禁标成 met 却没写确认的复跑报告：拒收
        gates = copy.deepcopy(self.gates)
        gates["gates"]["independent_rerunner"]["rerun_report_sha256"] = None
        with self.assertRaises(AssemblyError):
            self.decisions(gates=gates)

    def test_a_copied_report_with_the_role_changed_is_not_an_independent_rerun(self) -> None:
        """摘要只防误改：改角色不重算会被拒收；改完重算也骗不过“同一次运行”的检查。独立性最终只靠人工门禁。"""
        flipped = copy.deepcopy(self.report)
        flipped["role"] = "rerunner"
        with self.assertRaises(AssemblyError):
            compare.compare_reports(self.report, flipped)
        with self.assertRaises(AssemblyError):
            self.decisions(rerun=flipped)
        reseal(flipped)
        got = compare.compare_reports(self.report, flipped)
        self.assertEqual((got["verdict"], got["same_run_suspected"], got["independent_pair_claimed"]), ("match", True, False))
        self.assertIn("同一次运行的副本", compare.render_text(got))
        sessions = self.decisions(rerun=flipped, gates=self.met(self.report, flipped))
        self.assertEqual(self.codes(sessions), {"rerun_is_a_copy_of_the_same_run"})
        self.assertEqual({v["decision"] for v in sessions.values()}, {"conditional"})
        # 同一个人跑两遍、第二遍自称 rerunner：工具分不出来，只剩人工门禁这一道
        gates = self.met(self.report, self.rerun)
        gates["gates"]["independent_rerunner"]["status"] = "not_met"
        sessions = self.decisions(gates=gates)
        self.assertEqual(self.codes(sessions), {"gate_not_met:independent_rerunner"})
        self.assertEqual({v["decision"] for v in sessions.values()}, {"no_go"})
        self.assertIn("无法证明两份报告出自两个人", decide.decide(self.report, self.gates, self.rerun, self.DAY)["independence_note"])

    def test_steps_that_failed_or_did_not_run_block_with_their_reason(self) -> None:
        absent, rerun, gates = self.pair("absent", modules=False)
        sessions = self.decisions(rep=absent, gates=gates, rerun=rerun)
        self.assertEqual({v["decision"] for v in sessions.values()}, {"conditional"})
        codes = self.codes(sessions)
        self.assertIn("step_not_available:int1.run", codes)
        self.assertIn("step_skipped:tests.gated", codes)
        self.assertIn("matrix_row_not_available:int2:test_positive", codes)
        self.assertIn("rerun_comparison_has_gaps", codes)
        detail = next(b["detail"] for b in sessions["two_round"]["blockers"] if b["code"] == "step_not_available:int2.freeze")
        self.assertIn("module_not_on_this_sha:research.ranked_replay", detail)
        failed, rerun, gates = self.pair("failed", tweak={"e1": {"total_cases": 22}})
        sessions = self.decisions(rep=failed, gates=gates, rerun=rerun)
        self.assertEqual(sessions["offline_single_round"]["decision"], "no_go")
        self.assertEqual(self.codes(sessions), {"step_failed:replay.real_atlas", "rerun_comparison_has_gaps"})

    def test_a_promoted_false_case_or_unscored_positive_is_no_go_and_names_the_module(self) -> None:
        bad, rerun, gates = self.pair("bad", tweak={"int1_rows": {"hb-omit-a": ("omit_premise", "accepted", "e1_full_reconstruction")}})
        sessions = self.decisions(rep=bad, gates=gates, rerun=rerun)
        self.assertEqual({v["decision"] for v in sessions.values()}, {"no_go"})
        blocker = next(b for b in sessions["public_network"]["blockers"] if b["code"] == "matrix_row_deviates:int1:hb-omit-a")
        self.assertEqual(blocker["class"], "negative")
        self.assertIn("false_case_promoted", blocker["detail"])
        self.assertIn(catalog.RESPONSIBLE["int1"], blocker["detail"])

    def test_partial_dirty_rerunner_or_nested_reports_cannot_carry_a_decision(self) -> None:
        def only_codes(rep: dict) -> set[str]:
            got = self.codes(self.decisions(rep=rep, gates=self.met(rep), rerun=None))
            return {c for c in got if not c.startswith(("step_", "matrix_row_"))}

        partial = self.world("c").report("r", only=["atlas.index"])
        self.assertEqual(only_codes(partial), {"partial_run", "no_independent_rerun_report"})
        dirty = self.world("d", dirty=True).report("r")
        self.assertEqual(only_codes(dirty), {"worktree_dirty", "no_independent_rerun_report"})
        self.assertEqual(only_codes(self.rerun), {"report_not_from_assembler", "no_independent_rerun_report"})
        nested = self.world("e").report("r", nested=True)
        self.assertEqual(only_codes(nested), {"nested_run", "no_independent_rerun_report"})
        skips = self.world("f", tweak={"unittest": (0, "", "test_c (test_new.T.test_c) ... skipped 'x'\n\nRan 1 test in 0.1s\n\nOK (skipped=1)\n")}).report("r")
        self.assertIn("uncatalogued_skip:test_new.T.test_c", only_codes(skips))
        # 运行过程中工作树变脏（例如把输出目录放进了仓库）
        late = self.world("g", tweak={"dirty_at_end": True}).report("r")
        self.assertEqual((late["deterministic"]["git"]["dirty"], late["deterministic"]["git"]["dirty_at_end"]), (False, True))
        self.assertEqual(only_codes(late), {"worktree_dirty", "no_independent_rerun_report"})
        self.assertIn("工作树不干净", report.render_markdown(late))

    def test_reports_with_redactions_missing_steps_or_no_head_cannot_carry_a_decision(self) -> None:
        def blockers(rep: dict) -> set[str]:
            return self.codes(self.decisions(rep=rep, gates=self.met(rep), rerun=None))

        redacted = self.world("r", tweak={"dry_run_verdict": f"not_run (see {self.tmp})"}).report("r")
        self.assertIn("deterministic_section_redacted", blockers(redacted))
        shortened = copy.deepcopy(self.report)
        shortened["deterministic"]["steps"] = [s for s in shortened["deterministic"]["steps"] if s["id"] != "int2.verify"]
        self.assertEqual(blockers(reseal(shortened)), {"step_missing:int2.verify", "no_independent_rerun_report"})
        headless = self.world("h", tweak={"head": ""}).report("r")
        self.assertLessEqual({"no_git_head", "worktree_dirty", "git_base_unresolved", "step_failed:env.capture"}, blockers(headless))
        moved = copy.deepcopy(self.report)
        moved["deterministic"]["git"]["head_sha_at_end"] = "c" * 40
        self.assertEqual(blockers(reseal(moved)), {"head_moved_during_run", "no_independent_rerun_report"})

    def test_never_go_with_any_single_gap(self) -> None:
        """逐个破坏 go 所需的条件：每破坏一个，受影响的场次都不再是 go。"""
        mutations = {
            "gate": lambda g: g["gates"]["issue36_independent_sealing"].update(status="not_met"),
            "unconfirmed": lambda g: g["snapshot"].update(confirmed=False),
            "stale": lambda g: g["snapshot"].update(confirmed_on="2027-01-01"),
            "other_dev_sha": lambda g: g["gates"]["int_modules_merged_same_sha"].update(dev_sha="d" * 40),
            "other_rerun_report": lambda g: g["gates"]["independent_rerunner"].update(rerun_report_sha256="d" * 64),
            "unacknowledged": lambda g: g.update(acknowledged_module_unmet_items=[]),
        }
        for name, mutate in mutations.items():
            with self.subTest(mutation=name):
                gates = copy.deepcopy(self.gates)
                mutate(gates)
                self.assertNotIn("go", {v["decision"] for v in self.decisions(gates=gates).values()})
        worlds = ({"binaries": False}, {"lean": False}, {"modules": False}, {"dirty": True}, {"symlinks": False}, {"python": (3, 9)},
                  {"tweak": {"drop_candidate": True}}, {"tweak": {"unpinned_score_accepted": True}}, {"tweak": {"head_on_base": False}},
                  {"tweak": {"base_sha": None}}, {"tweak": {"dirty_at_end": True}},
                  {"tweak": {"after": {INT1_CLI + " run": exits(1)}}}, {"tweak": {"after": {INT1_CLI + " score": edits_stdout(put("receipts.candidate_sha256", None))}}})
        for number, kwargs in enumerate(worlds):
            with self.subTest(world=kwargs):
                rep, rerun, gates = self.pair(f"m{number}", **kwargs)
                self.assertNotIn("go", {v["decision"] for v in self.decisions(rep=rep, gates=gates, rerun=rerun).values()})

    def test_gates_documents_that_drop_sessions_gates_or_bounds_are_refused(self) -> None:
        def broken(change) -> dict:
            gates = copy.deepcopy(self.gates)
            change(gates)
            return gates

        bad = {
            "wrong schema": lambda g: g.update(schema="x"),
            "no sessions": lambda g: g.update(sessions={}),
            "two sessions dropped": lambda g: [g["sessions"].pop(k) for k in ("public_network", "paid_three_arm")],
            "extra session": lambda g: g["sessions"].update(dry={"title": "x", "required_gates": []}),
            "sessions is a list": lambda g: g.update(sessions=[]),
            "gates is a list": lambda g: g.update(gates=[]),
            "gate is a string": lambda g: g["gates"].update(issue40_budget="met"),
            "snapshot is a string": lambda g: g.update(snapshot="2027-01-15"),
            "common gates emptied": lambda g: g.update(common_required_gates=[]),
            "common gate dropped": lambda g: g["common_required_gates"].remove("independent_rerunner"),
            "session gates emptied": lambda g: g["sessions"]["paid_three_arm"].update(required_gates=[]),
            "budget gate dropped": lambda g: g["sessions"]["paid_three_arm"]["required_gates"].remove("issue40_budget"),
            "sealing gate dropped": lambda g: g["sessions"]["two_round"]["required_gates"].remove("issue36_independent_sealing"),
            "undefined gate": lambda g: g["sessions"]["two_round"]["required_gates"].append("undefined_gate"),
            "status partial": lambda g: g["gates"]["issue40_budget"].update(status="partial"),
            "gate without title": lambda g: g["gates"]["issue40_budget"].pop("title"),
            "huge max age": lambda g: g["snapshot"].update(max_age_days=100000, confirmed_on="2027-01-01"),
            "negative max age": lambda g: g["snapshot"].update(max_age_days=-1),
            "max age not an integer": lambda g: g["snapshot"].update(max_age_days="3"),
            "max age boolean": lambda g: g["snapshot"].update(max_age_days=True),
            "confirmed before checked": lambda g: g["snapshot"].update(confirmed_on="2026-12-22"),
            "confirmed without date": lambda g: g["snapshot"].update(confirmed_on=None),
            "confirmed is a string": lambda g: g["snapshot"].update(confirmed="yes"),
            "bad checked_on": lambda g: g["snapshot"].update(checked_on="23/12/2026"),
            "acknowledgements not a list": lambda g: g.update(acknowledged_module_unmet_items="all"),
        }
        for name, change in bad.items():
            with self.subTest(case=name), self.assertRaises(AssemblyError):
                self.decisions(gates=broken(change))
        # 加门禁是允许的：两轮若用付费调用，加上预算门禁
        stricter = broken(lambda g: g["sessions"]["two_round"]["required_gates"].append("issue40_budget"))
        stricter["gates"]["issue40_budget"]["status"] = "not_met"
        sessions = self.decisions(gates=stricter)
        self.assertEqual({k: v["decision"] for k, v in sessions.items()},
                         {"offline_single_round": "go", "paid_three_arm": "no_go", "two_round": "no_go", "public_network": "go"})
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
        for phrase in ("不是授权", "不启动付费调用", "离线单轮", "付费三组", "两轮", "公网", "**no_go**", "未经人工确认", "未提供复跑报告",
                       "gate_not_met:issue38_dual_identity_receipts", "模块自报未过项", "未签认，阻塞"):
            self.assertIn(phrase, text)
        for session in got["sessions"].values():
            self.assertEqual(sum(session["blocker_counts"].values()), len(session["blockers"]))
        # 对应模块的步骤没跑时，不把“没有列出未过项”写成“没有未过项”
        absent = self.world("c", modules=False).report("r")
        text = decide.render_markdown(decide.decide(absent, shipped, None, "2026-12-24"))
        self.assertIn("这不代表模块没有未过项", text)

    def test_cli_decide_aligns_the_two_reports_itself_and_writes_json_and_markdown(self) -> None:
        write_json(self.tmp / "report.json", self.report)
        write_json(self.tmp / "rerun.json", self.rerun)
        write_json(self.tmp / "gates-met.json", self.gates)

        def run(*argv: str) -> tuple[int, str]:
            buffer, errors = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(errors):
                code = cli.main(["decide", *argv])
            return code, buffer.getvalue() + errors.getvalue()

        code, text = run("--report", str(self.tmp / "report.json"), "--gates", str(PKG / "gates.json"),
                         "--rerun-report", str(self.tmp / "rerun.json"), "--out-dir", str(self.tmp / "d"))
        self.assertEqual(code, 0, text)
        written = load_json(self.tmp / "d" / "decision.json")
        self.assertEqual({v["decision"] for v in written["sessions"].values()}, {"no_go"})
        self.assertEqual((written["rerun"]["verdict"], written["rerun"]["report_sha256"]), ("match", self.rerun["report_sha256"]))
        self.assertIn("no_go", (self.tmp / "d" / "decision.md").read_text(encoding="utf-8"))
        # 判定日期不是今天（门禁文件里确认日期是 2027-01-15）：命令行按系统时钟发现并阻塞
        code, text = run("--report", str(self.tmp / "report.json"), "--gates", str(self.tmp / "gates-met.json"),
                         "--rerun-report", str(self.tmp / "rerun.json"), "--decision-date", self.DAY)
        self.assertEqual(code, 0, text)
        self.assertIn("decision_date_not_today", text)
        self.assertNotIn("**go**", text)
        # 没有 --comparison 这个入口：事先算好的对齐结果不被接受
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.main(["decide", "--report", str(self.tmp / "report.json"), "--gates", str(PKG / "gates.json"), "--comparison", str(self.tmp / "rerun.json")])
        # 输入不可用：退出码 2，不留回溯
        write_json(self.tmp / "bad-gates.json", dict(self.gates, sessions=[]))
        write_json(self.tmp / "gate-as-string.json", dict(self.gates, gates={k: "met" for k in self.gates["gates"]}))
        for gates_file in ("bad-gates.json", "gate-as-string.json"):
            code, text = run("--report", str(self.tmp / "report.json"), "--gates", str(self.tmp / gates_file))
            self.assertEqual((code, "USAGE ERROR" in text), (2, True), text)
        self.assertEqual(run("--report", str(self.tmp / "rerun.json"), "--gates", str(PKG / "gates.json"), "--rerun-report", str(self.tmp / "gates-met.json"))[0], 2)


# ---------------------------------------------------------------- 一条用例跳过不止一次（subTest）

# 三棵合成的测试树。unittest 的跳过是按次数报的：一个方法里每个 subTest 各跳过一次，之后还可以整条再跳过一次。
# 第一棵把各种形状放在一起：子测试全部跳过、只跳过一部分、先子测试后整条、普通的一条、带消息的子测试，
# 另有一条通过的用例自己往标准错误上打了一行 `skipped '…'`（不是 unittest 打的，不能算）。
SUBSKIP = "test_subskip_int4"
SUBSKIP_SOURCE = (
    'import sys\n'
    'import unittest\n'
    '\n'
    '\n'
    'class T(unittest.TestCase):\n'
    '    def test_all_sub_skip(self):\n'
    '        for shape in ("a", "b"):\n'
    '            with self.subTest(shape=shape):\n'
    '                self.skipTest(f"symlink creation not permitted: {shape}")\n'
    '\n'
    '    def test_mixed(self):\n'
    '        """Only one of the two sub-tests skips."""\n'
    '        for shape in ("a", "b"):\n'
    '            with self.subTest(shape=shape):\n'
    '                if shape == "a":\n'
    '                    self.skipTest("no reason code in this one")\n'
    '                self.assertEqual(shape, "b")\n'
    '\n'
    '    def test_sub_then_plain_skip(self):\n'
    '        with self.subTest(shape="a"):\n'
    '            self.skipTest("PM_ATLAS_BIN not set: a")\n'
    '        self.skipTest("Lean slot unavailable: whole test")\n'
    '\n'
    '    def test_plain(self):\n'
    '        self.skipTest("symlink creation not permitted")\n'
    '\n'
    '    def test_ok(self):\n'
    '        pass\n'
    '\n'
    '    def test_noise(self):\n'
    '        sys.stderr.write("\\nskipped \'printed by the test, not by unittest\'\\n")\n'
    '\n'
    '\n'
    'class U(unittest.TestCase):\n'
    '    def test_messages_agree(self):\n'
    '        for shape in ("a", "b"):\n'
    '            with self.subTest("with a message", shape=shape):\n'
    '                self.skipTest(f"symlink creation not permitted: {shape}")\n'
)
# 第二棵：用例先往标准错误上打了换行、之后才跳过。两种写法都只剩一行不带用例名的 `skipped '…'`，归不到用例上。
DETACHED = "test_detached_int4"
DETACHED_SOURCE = (
    'import sys\n'
    'import unittest\n'
    '\n'
    '\n'
    'class T(unittest.TestCase):\n'
    '    def test_prints_then_skips(self):\n'
    '        sys.stderr.write("\\n")\n'
    '        self.skipTest("the header line is already closed")\n'
    '\n'
    '    def test_ok(self):\n'
    '        pass\n'
)
# 第三棵：`setUpClass` 里跳过，整类的用例都没有运行。
FIXTURE = "test_fixture_int4"
FIXTURE_SOURCE = (
    'import unittest\n'
    '\n'
    '\n'
    'class Before(unittest.TestCase):\n'
    '    def test_ok(self):\n'
    '        pass\n'
    '\n'
    '    def test_skip(self):\n'
    '        self.skipTest("symlink creation not permitted")\n'
    '\n'
    '\n'
    'class G(unittest.TestCase):\n'
    '    @classmethod\n'
    '    def setUpClass(cls):\n'
    '        raise unittest.SkipTest("Lean slot unavailable: whole class")\n'
    '\n'
    '    def test_a(self):\n'
    '        pass\n'
    '\n'
    '    def test_b(self):\n'
    '        pass\n'
)
# 第四棵：文档字符串的第一行写成 `词 (带点的名字)` 的样子。`-v` 把文档第一行单独打一行，跳过的结论接在它后面；
# 这一行不是另一条用例的开头行。
DOCLINE = "test_docline_int4"
DOCLINE_SOURCE = (
    'import unittest\n'
    '\n'
    '\n'
    'class T(unittest.TestCase):\n'
    '    def test_exact(self):\n'
    '        """probe (some.other.module)"""\n'
    '        self.skipTest("symlink creation not permitted")\n'
    '\n'
    '    def test_ok(self):\n'
    '        """fine (research.assembly)"""\n'
    '\n'
    '    def test_real(self):\n'
    '        """check (research.assembly) handles sub-tests."""\n'
    '        for shape in ("a", "b"):\n'
    '            with self.subTest(shape=shape):\n'
    '                self.skipTest(f"symlink creation not permitted: {shape}")\n'
    '\n'
    '    def test_then_whole(self):\n'
    '        """again (research.assembly)"""\n'
    '        with self.subTest(shape="a"):\n'
    '            self.skipTest("PM_ATLAS_BIN not set: a")\n'
    '        self.skipTest("Lean slot unavailable: whole test")\n'
)
# 第五棵：有子测试失败的用例后面跟着被跳过的用例。3.10 及以前失败的子测试什么都不打，下一条用例的开头行接在同一行；
# 3.11 起失败的子测试自己占一行。这棵树的运行以 1 退出。
CHAIN = "test_chain_int4"
CHAIN_SOURCE = (
    'import unittest\n'
    '\n'
    '\n'
    'class T(unittest.TestCase):\n'
    '    def test_a_fails_in_a_sub_test(self):\n'
    '        with self.subTest(shape="a"):\n'
    '            self.fail("a failing sub-test")\n'
    '\n'
    '    def test_b_skips_twice(self):\n'
    '        for shape in ("a", "b"):\n'
    '            with self.subTest(shape=shape):\n'
    '                self.skipTest(f"symlink creation not permitted: {shape}")\n'
    '\n'
    '    def test_c_fails_and_has_a_docstring(self):\n'
    '        """The failing test has a docstring."""\n'
    '        with self.subTest(shape="a"):\n'
    '            self.fail("a failing sub-test")\n'
    '\n'
    '    def test_d_fails_too(self):\n'
    '        with self.subTest(shape="a"):\n'
    '            self.fail("a failing sub-test")\n'
    '\n'
    '    def test_e_skips_and_has_a_docstring(self):\n'
    '        """The skipped test has a docstring."""\n'
    '        self.skipTest("Lean slot unavailable")\n'
    '\n'
    '    def test_f_ok(self):\n'
    '        pass\n'
)
# 第六棵：`setUpModule` 里跳过，整个模块的用例都没有运行。
MODFIX = "test_modfixture_int4"
MODFIX_SOURCE = (
    'import unittest\n'
    '\n'
    '\n'
    'def setUpModule():\n'
    '    raise unittest.SkipTest("PM_ATLAS_BIN not set: whole module")\n'
    '\n'
    '\n'
    'class M(unittest.TestCase):\n'
    '    def test_a(self):\n'
    '        pass\n'
)
# 下面是真实解释器对这六棵树打在标准错误上的原文（`python -m unittest discover -s <树> -p "test_*.py" -v`），一字未改：
# CPython 3.13.18 与 3.9.25，Linux。3.11 起子测试各占一行、带完整编号；之前只有不带用例名的续行。
# 两种写法各存一份；运行这些用例的解释器自己的那一种，另在用例里现场生成。
# 只有一处不是原文：第五棵树的回溯里测试树所在的临时目录写成了 `<tree>`（原文是一个本机路径）。
STORED_STDERR = {
    (SUBSKIP, '3.13'): (
        'test_all_sub_skip (test_subskip_int4.T.test_all_sub_skip) ... \n'
        "  test_all_sub_skip (test_subskip_int4.T.test_all_sub_skip) (shape='a') ... skipped 'symlink creation not permitted: a'\n"
        "  test_all_sub_skip (test_subskip_int4.T.test_all_sub_skip) (shape='b') ... skipped 'symlink creation not permitted: b'\n"
        'test_mixed (test_subskip_int4.T.test_mixed)\n'
        'Only one of the two sub-tests skips. ... \n'
        "  test_mixed (test_subskip_int4.T.test_mixed) (shape='a')\n"
        "Only one of the two sub-tests skips. ... skipped 'no reason code in this one'\n"
        'test_noise (test_subskip_int4.T.test_noise) ... \n'
        "skipped 'printed by the test, not by unittest'\n"
        'ok\n'
        'test_ok (test_subskip_int4.T.test_ok) ... ok\n'
        "test_plain (test_subskip_int4.T.test_plain) ... skipped 'symlink creation not permitted'\n"
        'test_sub_then_plain_skip (test_subskip_int4.T.test_sub_then_plain_skip) ... \n'
        "  test_sub_then_plain_skip (test_subskip_int4.T.test_sub_then_plain_skip) (shape='a') ... skipped 'PM_ATLAS_BIN not set: a'\n"
        "test_sub_then_plain_skip (test_subskip_int4.T.test_sub_then_plain_skip) ... skipped 'Lean slot unavailable: whole test'\n"
        'test_messages_agree (test_subskip_int4.U.test_messages_agree) ... \n'
        "  test_messages_agree (test_subskip_int4.U.test_messages_agree) [with a message] (shape='a') ... skipped 'symlink creation not permitted: a'\n"
        "  test_messages_agree (test_subskip_int4.U.test_messages_agree) [with a message] (shape='b') ... skipped 'symlink creation not permitted: b'\n"
        '\n'
        '----------------------------------------------------------------------\n'
        'Ran 7 tests in 0.001s\n'
        '\n'
        'OK (skipped=8)\n'
    ),
    (SUBSKIP, '3.9'): (
        "test_all_sub_skip (test_subskip_int4.T) ... skipped 'symlink creation not permitted: a'\n"
        "skipped 'symlink creation not permitted: b'\n"
        'test_mixed (test_subskip_int4.T)\n'
        "Only one of the two sub-tests skips. ... skipped 'no reason code in this one'\n"
        'test_noise (test_subskip_int4.T) ... \n'
        "skipped 'printed by the test, not by unittest'\n"
        'ok\n'
        'test_ok (test_subskip_int4.T) ... ok\n'
        "test_plain (test_subskip_int4.T) ... skipped 'symlink creation not permitted'\n"
        "test_sub_then_plain_skip (test_subskip_int4.T) ... skipped 'PM_ATLAS_BIN not set: a'\n"
        "skipped 'Lean slot unavailable: whole test'\n"
        "test_messages_agree (test_subskip_int4.U) ... skipped 'symlink creation not permitted: a'\n"
        "skipped 'symlink creation not permitted: b'\n"
        '\n'
        '----------------------------------------------------------------------\n'
        'Ran 7 tests in 0.000s\n'
        '\n'
        'OK (skipped=8)\n'
    ),
    (DETACHED, '3.13'): (
        'test_ok (test_detached_int4.T.test_ok) ... ok\n'
        'test_prints_then_skips (test_detached_int4.T.test_prints_then_skips) ... \n'
        "skipped 'the header line is already closed'\n"
        '\n'
        '----------------------------------------------------------------------\n'
        'Ran 2 tests in 0.000s\n'
        '\n'
        'OK (skipped=1)\n'
    ),
    (DETACHED, '3.9'): (
        'test_ok (test_detached_int4.T) ... ok\n'
        'test_prints_then_skips (test_detached_int4.T) ... \n'
        "skipped 'the header line is already closed'\n"
        '\n'
        '----------------------------------------------------------------------\n'
        'Ran 2 tests in 0.000s\n'
        '\n'
        'OK (skipped=1)\n'
    ),
    (FIXTURE, '3.13'): (
        'test_ok (test_fixture_int4.Before.test_ok) ... ok\n'
        "test_skip (test_fixture_int4.Before.test_skip) ... skipped 'symlink creation not permitted'\n"
        "setUpClass (test_fixture_int4.G) ... skipped 'Lean slot unavailable: whole class'\n"
        '\n'
        '----------------------------------------------------------------------\n'
        'Ran 2 tests in 0.000s\n'
        '\n'
        'OK (skipped=2)\n'
    ),
    (FIXTURE, '3.9'): (
        'test_ok (test_fixture_int4.Before) ... ok\n'
        "test_skip (test_fixture_int4.Before) ... skipped 'symlink creation not permitted'\n"
        "skipped 'Lean slot unavailable: whole class'\n"
        '\n'
        '----------------------------------------------------------------------\n'
        'Ran 2 tests in 0.000s\n'
        '\n'
        'OK (skipped=2)\n'
    ),
    (DOCLINE, '3.13'): (
        'test_exact (test_docline_int4.T.test_exact)\n'
        "probe (some.other.module) ... skipped 'symlink creation not permitted'\n"
        'test_ok (test_docline_int4.T.test_ok)\n'
        'fine (research.assembly) ... ok\n'
        'test_real (test_docline_int4.T.test_real)\n'
        'check (research.assembly) handles sub-tests. ... \n'
        "  test_real (test_docline_int4.T.test_real) (shape='a')\n"
        "check (research.assembly) handles sub-tests. ... skipped 'symlink creation not permitted: a'\n"
        "  test_real (test_docline_int4.T.test_real) (shape='b')\n"
        "check (research.assembly) handles sub-tests. ... skipped 'symlink creation not permitted: b'\n"
        'test_then_whole (test_docline_int4.T.test_then_whole)\n'
        'again (research.assembly) ... \n'
        "  test_then_whole (test_docline_int4.T.test_then_whole) (shape='a')\n"
        "again (research.assembly) ... skipped 'PM_ATLAS_BIN not set: a'\n"
        'test_then_whole (test_docline_int4.T.test_then_whole)\n'
        "again (research.assembly) ... skipped 'Lean slot unavailable: whole test'\n"
        '\n'
        '----------------------------------------------------------------------\n'
        'Ran 4 tests in 0.000s\n'
        '\n'
        'OK (skipped=5)\n'
    ),
    (DOCLINE, '3.9'): (
        'test_exact (test_docline_int4.T)\n'
        "probe (some.other.module) ... skipped 'symlink creation not permitted'\n"
        'test_ok (test_docline_int4.T)\n'
        'fine (research.assembly) ... ok\n'
        'test_real (test_docline_int4.T)\n'
        "check (research.assembly) handles sub-tests. ... skipped 'symlink creation not permitted: a'\n"
        "skipped 'symlink creation not permitted: b'\n"
        'test_then_whole (test_docline_int4.T)\n'
        "again (research.assembly) ... skipped 'PM_ATLAS_BIN not set: a'\n"
        "skipped 'Lean slot unavailable: whole test'\n"
        '\n'
        '----------------------------------------------------------------------\n'
        'Ran 4 tests in 0.000s\n'
        '\n'
        'OK (skipped=5)\n'
    ),
    (CHAIN, '3.13'): (
        'test_a_fails_in_a_sub_test (test_chain_int4.T.test_a_fails_in_a_sub_test) ... \n'
        "  test_a_fails_in_a_sub_test (test_chain_int4.T.test_a_fails_in_a_sub_test) (shape='a') ... FAIL\n"
        'test_b_skips_twice (test_chain_int4.T.test_b_skips_twice) ... \n'
        "  test_b_skips_twice (test_chain_int4.T.test_b_skips_twice) (shape='a') ... skipped 'symlink creation not permitted: a'\n"
        "  test_b_skips_twice (test_chain_int4.T.test_b_skips_twice) (shape='b') ... skipped 'symlink creation not permitted: b'\n"
        'test_c_fails_and_has_a_docstring (test_chain_int4.T.test_c_fails_and_has_a_docstring)\n'
        'The failing test has a docstring. ... \n'
        "  test_c_fails_and_has_a_docstring (test_chain_int4.T.test_c_fails_and_has_a_docstring) (shape='a')\n"
        'The failing test has a docstring. ... FAIL\n'
        'test_d_fails_too (test_chain_int4.T.test_d_fails_too) ... \n'
        "  test_d_fails_too (test_chain_int4.T.test_d_fails_too) (shape='a') ... FAIL\n"
        'test_e_skips_and_has_a_docstring (test_chain_int4.T.test_e_skips_and_has_a_docstring)\n'
        "The skipped test has a docstring. ... skipped 'Lean slot unavailable'\n"
        'test_f_ok (test_chain_int4.T.test_f_ok) ... ok\n'
        '\n'
        '======================================================================\n'
        "FAIL: test_a_fails_in_a_sub_test (test_chain_int4.T.test_a_fails_in_a_sub_test) (shape='a')\n"
        '----------------------------------------------------------------------\n'
        'Traceback (most recent call last):\n'
        '  File "<tree>/test_chain_int4.py", line 7, in test_a_fails_in_a_sub_test\n'
        '    self.fail("a failing sub-test")\n'
        '    ~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^\n'
        'AssertionError: a failing sub-test\n'
        '\n'
        '======================================================================\n'
        "FAIL: test_c_fails_and_has_a_docstring (test_chain_int4.T.test_c_fails_and_has_a_docstring) (shape='a')\n"
        'The failing test has a docstring.\n'
        '----------------------------------------------------------------------\n'
        'Traceback (most recent call last):\n'
        '  File "<tree>/test_chain_int4.py", line 17, in test_c_fails_and_has_a_docstring\n'
        '    self.fail("a failing sub-test")\n'
        '    ~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^\n'
        'AssertionError: a failing sub-test\n'
        '\n'
        '======================================================================\n'
        "FAIL: test_d_fails_too (test_chain_int4.T.test_d_fails_too) (shape='a')\n"
        '----------------------------------------------------------------------\n'
        'Traceback (most recent call last):\n'
        '  File "<tree>/test_chain_int4.py", line 21, in test_d_fails_too\n'
        '    self.fail("a failing sub-test")\n'
        '    ~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^\n'
        'AssertionError: a failing sub-test\n'
        '\n'
        '----------------------------------------------------------------------\n'
        'Ran 6 tests in 0.001s\n'
        '\n'
        'FAILED (failures=3, skipped=3)\n'
    ),
    (CHAIN, '3.9'): (
        "test_a_fails_in_a_sub_test (test_chain_int4.T) ... test_b_skips_twice (test_chain_int4.T) ... skipped 'symlink creation not permitted: a'\n"
        "skipped 'symlink creation not permitted: b'\n"
        'test_c_fails_and_has_a_docstring (test_chain_int4.T)\n'
        'The failing test has a docstring. ... test_d_fails_too (test_chain_int4.T) ... test_e_skips_and_has_a_docstring (test_chain_int4.T)\n'
        "The skipped test has a docstring. ... skipped 'Lean slot unavailable'\n"
        'test_f_ok (test_chain_int4.T) ... ok\n'
        '\n'
        '======================================================================\n'
        "FAIL: test_a_fails_in_a_sub_test (test_chain_int4.T) (shape='a')\n"
        '----------------------------------------------------------------------\n'
        'Traceback (most recent call last):\n'
        '  File "<tree>/test_chain_int4.py", line 7, in test_a_fails_in_a_sub_test\n'
        '    self.fail("a failing sub-test")\n'
        'AssertionError: a failing sub-test\n'
        '\n'
        '======================================================================\n'
        "FAIL: test_c_fails_and_has_a_docstring (test_chain_int4.T) (shape='a')\n"
        'The failing test has a docstring.\n'
        '----------------------------------------------------------------------\n'
        'Traceback (most recent call last):\n'
        '  File "<tree>/test_chain_int4.py", line 17, in test_c_fails_and_has_a_docstring\n'
        '    self.fail("a failing sub-test")\n'
        'AssertionError: a failing sub-test\n'
        '\n'
        '======================================================================\n'
        "FAIL: test_d_fails_too (test_chain_int4.T) (shape='a')\n"
        '----------------------------------------------------------------------\n'
        'Traceback (most recent call last):\n'
        '  File "<tree>/test_chain_int4.py", line 21, in test_d_fails_too\n'
        '    self.fail("a failing sub-test")\n'
        'AssertionError: a failing sub-test\n'
        '\n'
        '----------------------------------------------------------------------\n'
        'Ran 6 tests in 0.001s\n'
        '\n'
        'FAILED (failures=3, skipped=3)\n'
    ),
    (MODFIX, '3.13'): (
        "setUpModule (test_modfixture_int4) ... skipped 'PM_ATLAS_BIN not set: whole module'\n"
        '\n'
        '----------------------------------------------------------------------\n'
        'Ran 0 tests in 0.000s\n'
        '\n'
        'OK (skipped=1)\n'
    ),
    (MODFIX, '3.9'): (
        "skipped 'PM_ATLAS_BIN not set: whole module'\n"
        '\n'
        '----------------------------------------------------------------------\n'
        'Ran 0 tests in 0.000s\n'
        '\n'
        'OK (skipped=1)\n'
    ),
}
SUBSKIP_IDS = [f"{SUBSKIP}.T.{name}" for name in ("test_all_sub_skip", "test_mixed", "test_noise", "test_ok", "test_plain",
                                                  "test_sub_then_plain_skip")] + [f"{SUBSKIP}.U.test_messages_agree"]
SUBSKIP_MESSAGES = {
    f"{SUBSKIP}.T.test_all_sub_skip": ["symlink creation not permitted: a", "symlink creation not permitted: b"],
    f"{SUBSKIP}.T.test_mixed": ["no reason code in this one"],
    f"{SUBSKIP}.T.test_plain": ["symlink creation not permitted"],
    f"{SUBSKIP}.T.test_sub_then_plain_skip": ["PM_ATLAS_BIN not set: a", "Lean slot unavailable: whole test"],
    f"{SUBSKIP}.U.test_messages_agree": ["symlink creation not permitted: a", "symlink creation not permitted: b"],
}
# 7 条用例，跳过 8 次，落在 5 条用例上；一次都没跳过的是 2 条。
SUBSKIP_COUNTS = {"result": "OK", "ran": 7, "skipped": 8, "skip_events_listed": 8, "skipped_methods": 5, "executed": 2,
                  "skip_list_complete": True, "failures": 0, "errors": 0, "skipped_tests": sorted(SUBSKIP_MESSAGES), "skipped_fixtures": [],
                  "tests_with_several_skips": {k: 2 for k, v in SUBSKIP_MESSAGES.items() if len(v) == 2}}
SUBSKIP_CODES = {  # 第 11 步按每一条原文归类：归到同一个代码就用它，归不到一起时全部写出来
    f"{SUBSKIP}.T.test_all_sub_skip": "symlink_not_permitted",
    f"{SUBSKIP}.T.test_mixed": "skip_reason_unclassified",
    f"{SUBSKIP}.T.test_plain": "symlink_not_permitted",
    f"{SUBSKIP}.T.test_sub_then_plain_skip": "skip_reasons_differ:binary_missing:PM_ATLAS_BIN+lean_unavailable",
    f"{SUBSKIP}.U.test_messages_agree": "symlink_not_permitted",
}


class SkipEventTests(Base):
    """一条用例跳过不止一次时，第 4 步和第 11 步数的是什么。

    起因是 issue #62 上报告的一遍 Windows 总装（工具 `0.7.0`）：unittest 打的是 `OK (skipped=20)`，第 4 步却是
    `unittest_summary_inconsistent`；第 11 步报了 89 条，清单展开只有 83 条。原因是工具按测试方法记跳过，而 unittest 按次数。
    这里的文本都出自真实解释器：当前解释器的现场生成，另一种写法用上面存的原文。
    """

    def tree(self, name: str, module: str, source: str) -> Path:
        root = self.tmp / name
        root.mkdir()
        (root / f"{module}.py").write_text(source, encoding="utf-8")
        return root

    def live_stderr(self, module: str, source: str, exit_code: int = 0) -> str:
        """用运行本用例的解释器对合成的树真跑一遍 `unittest discover -v`，取标准错误。"""
        root = self.tree(f"live-{module}", module, source)
        done = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", str(root), "-p", "test_*.py", "-v"], cwd=self.tmp,
                              capture_output=True, encoding="utf-8", timeout=300, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(done.returncode, exit_code, done.stderr)
        return done.stderr

    def texts(self, module: str, source: str, exit_code: int = 0) -> dict[str, str]:
        """同一棵树的三份输出：当前解释器现场打的，加上存下来的两种写法。"""
        return {"live": self.live_stderr(module, source, exit_code), "stored 3.13": STORED_STDERR[module, "3.13"],
                "stored 3.9": STORED_STDERR[module, "3.9"]}

    def test_skip_events_and_skipped_methods_are_counted_separately_in_both_output_formats(self) -> None:
        texts = self.texts(SUBSKIP, SUBSKIP_SOURCE)
        self.assertIn("\n  test_all_sub_skip (test_subskip_int4.T.test_all_sub_skip) (shape='a') ... skipped", texts["stored 3.13"])
        self.assertIn("(test_subskip_int4.T) ... skipped 'symlink creation not permitted: a'\nskipped 'symlink", texts["stored 3.9"])
        for name, text in texts.items():
            with self.subTest(output=name):
                parsed = steps.parse_unittest_verbose(text)
                self.assertEqual({k: parsed[k] for k in SUBSKIP_COUNTS}, SUBSKIP_COUNTS)
                self.assertEqual(parsed["skip_messages"], SUBSKIP_MESSAGES)  # 每一次跳过的原文都在，先后不乱
                self.assertEqual(sum(len(v) for v in parsed["skip_messages"].values()), parsed["skip_events_listed"])
                # 通过的那条用例自己打的 `skipped '…'` 没有被算进去
                self.assertNotIn(f"{SUBSKIP}.T.test_noise", parsed["skip_messages"])
                self.assertGreaterEqual(parsed["executed"], 0)
        # 续行的写法里，第二次及以后的跳过读自不带用例名的行；这只记在本机段，两种写法的其余读数逐项相同
        self.assertEqual(steps.parse_unittest_verbose(texts["stored 3.9"])["skips_on_bare_lines"], {k: 1 for k in SUBSKIP_COUNTS["tests_with_several_skips"]})
        self.assertEqual(steps.parse_unittest_verbose(texts["stored 3.13"])["skips_on_bare_lines"], {})

    def test_step_4_reads_a_run_with_sub_test_skips_as_skipped_and_stays_failed_when_the_counts_disagree(self) -> None:
        for number, (name, text) in enumerate(self.texts(SUBSKIP, SUBSKIP_SOURCE).items()):
            with self.subTest(output=name):
                rep = self.world(f"w{number}", tweak={"unittest": (0, "", text)}).report("r")
                got = self.assert_step(rep, "selfcheck.unittest", "skipped", "tests_skipped:8")  # 有跳过就不是 passed，也不是 failed
                self.assertEqual({k: got["outputs"][k] for k in SUBSKIP_COUNTS}, SUBSKIP_COUNTS)
                self.assertIn("8 次跳过", got["reason"])
                self.assertEqual(rep["deterministic"]["totals"]["unittest_full"],
                                 {"ran": 7, "executed": 2, "skipped": 8, "skipped_methods": 5, "skip_events_listed": 8, "failures": 0, "errors": 0,
                                  "skip_list_complete": True})
                self.assertEqual(rep["deterministic"]["totals"]["uncatalogued_skips"], sorted(SUBSKIP_MESSAGES))  # 按用例，不按次数
                self.assertEqual(rep["local"]["steps"]["selfcheck.unittest"]["skip_messages"], SUBSKIP_MESSAGES)
                self.assertNotIn("skip_messages", got["outputs"])
                self.assertIn("- 全量单测：共 7 条，一次都没有跳过的 2 条，跳过 8 次（涉及 5 条用例），失败 0，报错 0", report.render_markdown(rep))
        # 汇总行的次数与逐行读到的对不上，多了少了都还是 failed：这项核对没有放松
        stored = STORED_STDERR[SUBSKIP, "3.13"]
        dropped = stored.replace("  test_all_sub_skip (test_subskip_int4.T.test_all_sub_skip) (shape='b') ... skipped 'symlink creation not permitted: b'\n", "")
        old_style_dropped = STORED_STDERR[SUBSKIP, "3.9"].replace("skipped 'Lean slot unavailable: whole test'\n", "")
        self.assertEqual((dropped.count("skipped '"), old_style_dropped.count("skipped '")), (8, 8))  # 存的原文里是 9 处：8 次跳过加用例自己打的一行
        broken = {"summary_says_more": stored.replace("OK (skipped=8)", "OK (skipped=9)"),
                  "summary_says_fewer": stored.replace("OK (skipped=8)", "OK (skipped=7)"),
                  "a_sub_test_line_is_missing": dropped, "a_continuation_line_is_missing": old_style_dropped}
        for name, text in broken.items():
            with self.subTest(broken=name):
                rep = self.world(name, tweak={"unittest": (0, "", text)}).report("r")
                got = self.assert_step(rep, "selfcheck.unittest", "failed", "unittest_summary_inconsistent")
                self.assertEqual((got["outputs"]["skip_list_complete"], got["outputs"]["executed"]), (False, None))
                self.assertIn("一次都没有跳过的 数不出来", report.render_markdown(rep))
                self.assertIn("跳过清单不可信", report.render_markdown(rep))
        # 只跳过了一部分子测试的那一条单独拿出来（真实输出里它的几行，汇总行照它改）：这一步是 skipped，不是 passed
        lines = STORED_STDERR[SUBSKIP, "3.13"].splitlines(keepends=True)
        mixed = "".join(lines[3:7]) + "\n" + "-" * 70 + "\nRan 1 test in 0.001s\n\nOK (skipped=1)\n"
        self.assertTrue(mixed.startswith("test_mixed (") and mixed.count(" ... skipped 'no reason code in this one'\n") == 1, mixed)
        rep = self.world("mixed", tweak={"unittest": (0, "", mixed)}).report("r")
        got = self.assert_step(rep, "selfcheck.unittest", "skipped", "tests_skipped:1")
        self.assertEqual((got["outputs"]["ran"], got["outputs"]["executed"], got["outputs"]["skipped_methods"]), (1, 0, 1))

    def test_a_skip_line_that_cannot_be_tied_to_a_test_keeps_step_4_failed(self) -> None:
        """用例先往标准错误上打了换行再跳过：真实输出里只剩一行不带用例名的 `skipped '…'`。认不出来，就不认。"""
        for number, (name, text) in enumerate(self.texts(DETACHED, DETACHED_SOURCE).items()):
            with self.subTest(output=name):
                self.assertIn("\nskipped 'the header line is already closed'\n", text)
                parsed = steps.parse_unittest_verbose(text)
                self.assertEqual((parsed["ran"], parsed["skipped"], parsed["skip_events_listed"], parsed["skipped_methods"], parsed["executed"],
                                  parsed["skip_list_complete"], parsed["skip_messages"]), (2, 1, 0, 0, None, False, {}))
                rep = self.world(f"w{number}", tweak={"unittest": (0, "", text)}).report("r")
                self.assert_step(rep, "selfcheck.unittest", "failed", "unittest_summary_inconsistent")

    def test_a_class_level_skip_is_a_skip_event_but_not_a_skipped_test_method(self) -> None:
        """`setUpClass` 里跳过：3.11 起有自己的一行，记成夹具；之前的写法只有不带名字的一行，归属分不清，另外标出来。"""
        new = steps.parse_unittest_verbose(STORED_STDERR[FIXTURE, "3.13"])
        self.assertEqual((new["ran"], new["skipped"], new["skipped_methods"], new["executed"], new["skip_list_complete"]), (2, 2, 1, 1, True))
        self.assertEqual((new["skipped_tests"], new["skipped_fixtures"]), ([f"{FIXTURE}.Before.test_skip"], [f"{FIXTURE}.G.setUpClass"]))
        self.assertEqual(new["skip_messages"][f"{FIXTURE}.G.setUpClass"], ["Lean slot unavailable: whole class"])
        rep = self.world("new", tweak={"unittest": (0, "", STORED_STDERR[FIXTURE, "3.13"])}).report("r")
        self.assert_step(rep, "selfcheck.unittest", "skipped", "tests_skipped:2")
        self.assertEqual(rep["deterministic"]["totals"]["uncatalogued_skips"], [f"{FIXTURE}.Before.test_skip", f"{FIXTURE}.G.setUpClass"])
        # 旧写法：次数对得上，但那一行被记在前一条用例名下。工具不装作分得清：本机段标出来，Markdown 里提一句
        old = steps.parse_unittest_verbose(STORED_STDERR[FIXTURE, "3.9"])
        self.assertEqual((old["skipped"], old["skip_events_listed"], old["skipped_methods"], old["skipped_fixtures"], old["skip_list_complete"]),
                         (2, 2, 1, [], True))
        self.assertEqual(old["skips_on_bare_lines"], {f"{FIXTURE}.Before.test_skip": 1})
        rep = self.world("old", tweak={"unittest": (0, "", STORED_STDERR[FIXTURE, "3.9"])}).report("r")
        self.assert_step(rep, "selfcheck.unittest", "skipped", "tests_skipped:2")
        self.assertEqual(rep["local"]["steps"]["selfcheck.unittest"]["skips_on_bare_lines"], {f"{FIXTURE}.Before.test_skip": 1})
        self.assertIn("其中 1 次读自这个解释器不带用例名的跳过行", report.render_markdown(rep))
        # 当前解释器现场打的那一份，读数与它那种写法存下来的一份相同
        live = steps.parse_unittest_verbose(self.live_stderr(FIXTURE, FIXTURE_SOURCE))
        self.assertIn(live, (new, old))

    def test_which_of_a_test_s_own_stderr_lines_are_read_as_skips_and_which_are_not(self) -> None:
        ok = "\n" + "-" * 70 + "\nRan 1 test in 0.001s\n\nOK\n"
        # 有一种是 0.11.0 起多认的：用例照 unittest 的格式打出带自己编号的子测试行。它与真的子测试行一字不差，分不出来；
        # 多认出来的次数比汇总行多，这一步按对不上处理（failed），不会因此读成通过或读成“跳过 1 次”。
        forged = ("test_a (test_x.T.test_a) ... \n  test_a (test_x.T.test_a) (i=0) ... skipped 'real'\n"
                  "  test_a (test_x.T.test_a) (i=1) ... skipped 'printed by the test'\n")
        parsed = steps.parse_unittest_verbose(forged + ok.replace("OK", "OK (skipped=1)"))
        self.assertEqual((parsed["skipped"], parsed["skip_events_listed"], parsed["skip_list_complete"], parsed["executed"]), (2, 2, False, None))
        rep = self.world("forged", tweak={"unittest": (0, "", forged + ok.replace("OK", "OK (skipped=1)"))}).report("r")
        self.assert_step(rep, "selfcheck.unittest", "failed", "unittest_summary_inconsistent")
        noise = [
            # 3.11 起的写法里，不带用例名的 `skipped '…'` 从来不是 unittest 打的：子测试跳过之后跟着这样一行也不认
            "test_a (test_x.T.test_a) ... \n  test_a (test_x.T.test_a) (i=0) ... skipped 'real'\nskipped 'printed by the test'\n",
            # 别的用例的子测试行不认
            "test_a (test_x.T.test_a) ... \n  test_a (test_x.T.test_a) (i=0) ... skipped 'real'\n  test_b (test_x.T.test_b) (i=0) ... skipped 'x'\n",
            # 旧写法的续行必须紧跟着上一行跳过、后半句是字符串字面量：隔了一行、不是字面量都不认
            "test_a (test_x.T) ... skipped 'real'\nsome other line\nskipped 'printed later'\n",
            "test_a (test_x.T) ... skipped 'real'\nskipped because of something\n",
            "test_a (test_x.T) ... skipped 'real'\nskipped 3\n",
        ]
        for number, listing in enumerate(noise):
            with self.subTest(noise=number):
                parsed = steps.parse_unittest_verbose(listing + ok.replace("OK", "OK (skipped=1)"))
                self.assertEqual((parsed["skip_events_listed"], parsed["skip_list_complete"]), (1, True))
                self.assertEqual(list(parsed["skip_messages"].values()), [["real"]])
        # 没有跳过的用例自己打的字，两种写法都读不出跳过
        for listing in ("test_a (test_x.T.test_a) ... \nskipped 'x'\nok\n", "test_a (test_x.T) ... \nskipped 'x'\nok\n"):
            parsed = steps.parse_unittest_verbose(listing + ok)
            self.assertEqual((parsed["skipped"], parsed["skip_list_complete"], parsed["executed"]), (0, True, 1))

    def test_a_docstring_line_shaped_like_a_test_header_is_not_read_as_another_test(self) -> None:
        """文档字符串的第一行写成 `词 (带点的名字)`：`-v` 把它单独打一行，跳过的结论接在它后面。它不是另一条用例的开头行。"""
        messages = {f"{DOCLINE}.T.test_exact": ["symlink creation not permitted"],
                    f"{DOCLINE}.T.test_real": ["symlink creation not permitted: a", "symlink creation not permitted: b"],
                    f"{DOCLINE}.T.test_then_whole": ["PM_ATLAS_BIN not set: a", "Lean slot unavailable: whole test"]}
        texts = self.texts(DOCLINE, DOCLINE_SOURCE)
        self.assertIn("  test_real (test_docline_int4.T.test_real) (shape='a')\ncheck (research.assembly) handles sub-tests. ... skipped '", texts["stored 3.13"])
        self.assertIn("test_exact (test_docline_int4.T)\nprobe (some.other.module) ... skipped 'symlink creation not permitted'\n", texts["stored 3.9"])
        outputs = {}
        for number, (name, text) in enumerate(texts.items()):
            with self.subTest(output=name):
                parsed = steps.parse_unittest_verbose(text)
                self.assertEqual(parsed["skip_messages"], messages)  # 没有 `research.assembly.check`、`some.other.module.probe` 这样的编号
                self.assertEqual((parsed["ran"], parsed["skipped"], parsed["skip_events_listed"], parsed["skipped_methods"], parsed["executed"],
                                  parsed["skip_list_complete"]), (4, 5, 5, 3, 1, True))
                rep = self.world(f"w{number}", tweak={"unittest": (0, "", text)}).report("r")
                got = self.assert_step(rep, "selfcheck.unittest", "skipped", "tests_skipped:5")
                self.assertEqual(got["outputs"]["skipped_tests"], sorted(messages))
                self.assertEqual(got["outputs"]["tests_with_several_skips"], {f"{DOCLINE}.T.test_real": 2, f"{DOCLINE}.T.test_then_whole": 2})
                self.assertEqual(rep["deterministic"]["totals"]["uncatalogued_skips"], sorted(messages))  # 判定点的是真的那条用例
                outputs[name] = got["outputs"]
        self.assertEqual(outputs.get("stored 3.13"), outputs.get("stored 3.9"))  # 两种写法读出来逐项相同
        # 续行只记在本机段：带文档的用例照样认得出它的续行
        self.assertEqual(steps.parse_unittest_verbose(texts["stored 3.9"])["skips_on_bare_lines"],
                         {f"{DOCLINE}.T.test_real": 1, f"{DOCLINE}.T.test_then_whole": 1})

    def test_in_the_old_format_a_header_that_follows_a_test_without_a_result_on_the_same_line_is_read(self) -> None:
        """3.10 及以前：有子测试失败的用例什么结论都不打，也不换行，下一条用例的开头行接在同一行。跳过记在跳过的那条名下。"""
        messages = {f"{CHAIN}.T.test_b_skips_twice": ["symlink creation not permitted: a", "symlink creation not permitted: b"],
                    f"{CHAIN}.T.test_e_skips_and_has_a_docstring": ["Lean slot unavailable"]}
        failed = [f"{CHAIN}.T.{name}" for name in ("test_a_fails_in_a_sub_test", "test_c_fails_and_has_a_docstring", "test_d_fails_too")]
        texts = self.texts(CHAIN, CHAIN_SOURCE, exit_code=1)
        old = texts["stored 3.9"]
        self.assertIn("test_a_fails_in_a_sub_test (test_chain_int4.T) ... test_b_skips_twice (test_chain_int4.T) ... skipped '", old)
        self.assertIn("\nThe failing test has a docstring. ... test_d_fails_too (test_chain_int4.T) ... test_e_skips_and_has_a_docstring (test_chain_int4.T)\n"
                      "The skipped test has a docstring. ... skipped 'Lean slot unavailable'\n", old)
        self.assertNotIn("/", "".join(line for line in old.splitlines() if "File " in line).replace("<tree>/test_chain_int4.py", ""))  # 回溯里没有留本机路径
        outputs = {}
        for number, (name, text) in enumerate(texts.items()):
            with self.subTest(output=name):
                parsed = steps.parse_unittest_verbose(text)
                self.assertEqual((parsed["skip_messages"], parsed["failed_tests"]), (messages, failed))
                self.assertEqual((parsed["ran"], parsed["skipped"], parsed["skip_events_listed"], parsed["skipped_methods"], parsed["skip_list_complete"]),
                                 (6, 3, 3, 2, True))
                rep = self.world(f"w{number}", tweak={"unittest": (1, "", text)}).report("r")
                got = self.assert_step(rep, "selfcheck.unittest", "failed", "tests_failed:3")  # 有失败，这一步本来就是 failed
                self.assertEqual((got["outputs"]["skipped_tests"], got["outputs"]["tests_with_several_skips"]),
                                 (sorted(messages), {f"{CHAIN}.T.test_b_skips_twice": 2}))
                self.assertEqual(rep["deterministic"]["totals"]["uncatalogued_skips"], sorted(messages))
                outputs[name] = got["outputs"]
        self.assertEqual(outputs.get("stored 3.13"), outputs.get("stored 3.9"))
        # 认接在同一行的开头行只换“当前是哪条用例”，不多给来由：下面每一种都只读到 1 次跳过，记在所写的编号名下。
        tail = "\n" + "-" * 70 + "\nRan 2 tests in 0.001s\n\nOK (skipped=1)\n"
        one_line = {
            "test_a (test_x.T) ... test_b (test_x.T) ... skipped 'x'\n": "test_x.T.test_b",
            # 这条用例已经打过结论（来由用掉了），结论后面的字不认
            "test_a (test_x.T) ... skipped 'x' ... test_b (test_x.T) ... skipped 'y'\n": "test_x.T.test_a",
            # 3.11 起的写法里，失败的子测试自己占一行，开头行不会接在别的开头行后面：不认
            "test_a (test_x.T.test_a) ... test_b (test_x.T) ... skipped 'x'\n": "test_x.T.test_a",
            # 后面既不是 ` ... ` 也不是行尾：不认
            "test_a (test_x.T) ... test_b (test_x.T) said something ... skipped 'x'\n": "test_x.T.test_a",
            # 仍然分不清的一种（清单第 6 节写明）：失败的那条自己打了不带换行的字，下一条的开头行就不紧跟在 ` ... ` 后面
            "test_a (test_x.T) ... noise from the testtest_b (test_x.T) ... skipped 'x'\n": "test_x.T.test_a",
        }
        for number, (listing, owner) in enumerate(one_line.items()):
            with self.subTest(line=number):
                parsed = steps.parse_unittest_verbose(listing + tail)
                self.assertEqual((parsed["skip_events_listed"], parsed["skip_list_complete"], parsed["skipped_tests"]), (1, True, [owner]))

    def test_a_fixture_level_skip_stays_uncatalogued_unless_the_whole_class_is_listed(self) -> None:
        """守着一处写明的局限（清单第 6 节），不是修复：`setUpClass` 里的跳过要整类收录才算在清单内，`setUpModule` 里的怎么收都不算。

        输出里看不到被夹具跳过的是哪几条用例，工具没法确认它们是不是都在清单里；宁可多报一条缺项，不放过。
        """
        def uncatalogued(name: str, text: str, *ids: str) -> list:
            catalogue = {"tests": [{"group": "g", "gate": "lean", "id": ident} for ident in ids], "scan_exceptions": {}}
            with mock.patch.object(report, "gated_catalogue", return_value=catalogue):
                rep = self.world(name, tweak={"unittest": (0, "", text)}).report("r")
            self.assertEqual(self.step(rep, "selfcheck.unittest")["status"], "skipped")
            return rep["deterministic"]["totals"]["uncatalogued_skips"]

        by_class = STORED_STDERR[FIXTURE, "3.13"]
        skip = f"{FIXTURE}.Before.test_skip"
        self.assertEqual(uncatalogued("c1", by_class, skip, f"{FIXTURE}.G.test_a", f"{FIXTURE}.G.test_b"), [f"{FIXTURE}.G.setUpClass"])  # 逐条收全了也不算
        self.assertEqual(uncatalogued("c2", by_class, skip, f"{FIXTURE}.G"), [])
        by_module = STORED_STDERR[MODFIX, "3.13"]
        new = steps.parse_unittest_verbose(by_module)
        self.assertEqual((new["ran"], new["skipped"], new["skipped_methods"], new["skipped_fixtures"], new["skip_list_complete"]),
                         (0, 1, 0, [f"{MODFIX}.setUpModule"], True))
        self.assertEqual(uncatalogued("m1", by_module, f"{MODFIX}.M"), [f"{MODFIX}.setUpModule"])
        self.assertEqual(uncatalogued("m2", by_module, f"{MODFIX}.M.test_a"), [f"{MODFIX}.setUpModule"])
        # 旧写法：模块级的跳过只有一行不带名字的 `skipped '…'`，前面没有用例，认不出来；这一步是 failed，不是 skipped
        old = steps.parse_unittest_verbose(STORED_STDERR[MODFIX, "3.9"])
        self.assertEqual((old["skipped"], old["skip_events_listed"], old["skipped_fixtures"], old["skip_list_complete"]), (1, 0, [], False))
        rep = self.world("m-old", tweak={"unittest": (0, "", STORED_STDERR[MODFIX, "3.9"])}).report("r")
        self.assert_step(rep, "selfcheck.unittest", "failed", "unittest_summary_inconsistent")
        self.assertIn(steps.parse_unittest_verbose(self.live_stderr(MODFIX, MODFIX_SOURCE)), (new, old))

    def run_probe(self, tree: Path, *ids: str) -> dict:
        out = self.tmp / f"probe-{tree.name}.json"
        done = subprocess.run([sys.executable, "-m", "research.assembly.unittest_probe", "--start-dir", str(tree), "--json-out", str(out), *ids],
                              cwd=REPO_ROOT, capture_output=True, encoding="utf-8", timeout=300)
        self.assertEqual(done.returncode, 0, done.stderr)
        return load_json(out)

    def test_probe_writes_one_result_per_test_method_however_many_times_it_skips(self) -> None:
        doc = self.run_probe(self.tree("sub", SUBSKIP, SUBSKIP_SOURCE), f"{SUBSKIP}.T", f"{SUBSKIP}.U.test_messages_agree")
        self.assertEqual(doc["schema"], "pm725.assembly.unittest-probe/v2")
        self.assertEqual([t["id"] for t in doc["tests"]], SUBSKIP_IDS)  # 7 条用例 7 条结果，没有 `方法 (参数)` 这样的子测试编号
        got = {t["id"]: t for t in doc["tests"]}
        self.assertEqual({k: v["outcome"] for k, v in got.items()},
                         {**{k: "skipped" for k in SUBSKIP_MESSAGES}, f"{SUBSKIP}.T.test_noise": "ok", f"{SUBSKIP}.T.test_ok": "ok"})
        self.assertEqual({k: got[k]["skip_messages"] for k in SUBSKIP_MESSAGES}, SUBSKIP_MESSAGES)
        self.assertEqual({k: (got[k]["skip_events"], got[k]["message"]) for k in SUBSKIP_MESSAGES},
                         {k: (len(v), v[0]) for k, v in SUBSKIP_MESSAGES.items()})
        self.assertNotIn("skip_messages", got[f"{SUBSKIP}.T.test_ok"])
        self.assertEqual({t["requested"] for t in doc["tests"]}, {f"{SUBSKIP}.T", f"{SUBSKIP}.U.test_messages_agree"})
        # setUpClass 里跳过：它管的两条用例各记一条，不是只记夹具的一条
        doc = self.run_probe(self.tree("fix", FIXTURE, FIXTURE_SOURCE), f"{FIXTURE}.G", f"{FIXTURE}.Before")
        self.assertEqual([(t["id"], t["outcome"], t.get("skip_messages")) for t in doc["tests"]],
                         [(f"{FIXTURE}.G.test_a", "skipped", ["Lean slot unavailable: whole class"]),
                          (f"{FIXTURE}.G.test_b", "skipped", ["Lean slot unavailable: whole class"]),
                          (f"{FIXTURE}.Before.test_ok", "ok", None), (f"{FIXTURE}.Before.test_skip", "skipped", ["symlink creation not permitted"])])

    def test_several_skip_messages_on_one_test_are_all_classified(self) -> None:
        def classify(*messages: str) -> tuple:
            return steps.classify_test({"outcome": "skipped", "message": messages[0], "skip_messages": list(messages)}, {})

        self.assertEqual(classify("PM_ATLAS_BIN not set", "pm-atlas is missing"), ("skipped", "binary_missing:PM_ATLAS_BIN"))
        self.assertEqual(classify("PM_ATLAS_BIN not set", "Lean slot unavailable"), ("skipped", "skip_reasons_differ:binary_missing:PM_ATLAS_BIN+lean_unavailable"))
        self.assertEqual(classify("Lean slot unavailable", "PM_ATLAS_BIN not set"), classify("PM_ATLAS_BIN not set", "Lean slot unavailable"))
        self.assertEqual(classify("symlink creation not permitted", "something else")[1], "skip_reasons_differ:skip_reason_unclassified+symlink_not_permitted")
        self.assertEqual(steps.classify_test({"outcome": "skipped", "message": "Lean slot unavailable"}, {}), ("skipped", "lean_unavailable"))
        text = reason_text("skip_reasons_differ:binary_missing:PM_ATLAS_BIN+lean_unavailable")
        self.assertIn("binary_missing:PM_ATLAS_BIN+lean_unavailable", text)
        self.assertIn("不止一次", text)
        # 矩阵的一行取不到实际值时，原因取自这条用例的归类：几条原文归不到一起，就照实写
        row_test = catalog.matrix_test_ids()[0]
        record = {"outcome": "skipped", "message": "PM_ATLAS_BIN not set", "skip_messages": ["PM_ATLAS_BIN not set", "Lean slot unavailable"],
                  "skip_events": 2}
        rep = self.world("m", tweak={"test_outcomes": {row_test: record}}).report("r")
        got = {t["id"]: t for t in self.assert_step(rep, "tests.matrix", "skipped", "tests_not_run:1")["outputs"]["tests"]}
        self.assertEqual((got[row_test]["reason_code"], got[row_test]["skip_events"]),
                         ("skip_reasons_differ:binary_missing:PM_ATLAS_BIN+lean_unavailable", 2))
        self.assertEqual(rep["local"]["steps"]["tests.matrix"]["messages"][row_test], "PM_ATLAS_BIN not set | Lean slot unavailable")
        rows = [r for r in self.step(rep, "matrix.public_cases")["outputs"]["rows"] if r["source"]["ref"] == row_test]
        self.assertTrue(rows)
        self.assertEqual({(r["outcome"], r["reason_code"]) for r in rows},
                         {("not_available", "skip_reasons_differ:binary_missing:PM_ATLAS_BIN+lean_unavailable")})

    def test_step_11_counts_catalogue_tests_not_skip_events(self) -> None:
        """整步：真的起探针，对着第一棵树跑。清单 2 项展开 7 条用例，跳过 8 次；合计必须是 7 条。"""
        catalogue = {"tests": [{"group": "g", "gate": "symlink", "id": f"{SUBSKIP}.T"},
                               {"group": "g", "gate": "symlink", "id": f"{SUBSKIP}.U.test_messages_agree"}], "scan_exceptions": {}}
        with mock.patch.object(steps, "gated_catalogue", return_value=catalogue), mock.patch.object(report, "gated_catalogue", return_value=catalogue):
            rep = self.world(tests={f"{SUBSKIP}.py": SUBSKIP_SOURCE}, tweak={"real_probe": True}).report("r")
        got = self.assert_step(rep, "tests.gated", "skipped", "tests_not_run:5")
        tests = got["outputs"]["tests"]
        self.assertEqual([t["id"] for t in tests], SUBSKIP_IDS)
        counts = {"total": 7, "executed": 2, "passed": 2, "failed": 0, "skipped": 5, "not_available": 0}
        self.assertEqual((got["outputs"]["counts"], rep["deterministic"]["totals"]["gated_tests"], got["outputs"]["by_group"]),
                         (counts, counts, {"g": counts}))
        self.assertIs(got["outputs"]["catalogue_scan"]["complete"], True)
        by_id = {t["id"]: t for t in tests}
        self.assertEqual({k: by_id[k]["reason_code"] for k in SUBSKIP_CODES}, SUBSKIP_CODES)
        self.assertEqual({k: by_id[k]["skip_events"] for k in SUBSKIP_IDS}, {k: len(SUBSKIP_MESSAGES.get(k, [])) for k in SUBSKIP_IDS})
        self.assertEqual({t["status"] for t in tests if t["id"] in SUBSKIP_MESSAGES}, {"skipped"})  # 只跳过一部分子测试的那条也不算通过
        self.assertEqual(rep["local"]["steps"]["tests.gated"]["messages"], {k: " | ".join(v) for k, v in SUBSKIP_MESSAGES.items()})
        text = report.render_markdown(rep)
        self.assertIn("- 门控测试（按用例数，一条用例跳过几次都只算一条）：共 7，执行 2（通过 2，失败 0），跳过 5，不可用 0", text)
        self.assertIn(f"| g | `{SUBSKIP}.T.test_sub_then_plain_skip` | skipped（2 次） | skipped | "
                      "`skip_reasons_differ:binary_missing:PM_ATLAS_BIN+lean_unavailable` | PM_ATLAS_BIN not set: a \\| Lean slot unavailable: whole test |", text)

    def test_two_reports_of_the_same_skips_agree_whichever_output_format_they_were_read_from(self) -> None:
        """对齐：一边读的是 3.13 的输出，一边是 3.9 的。确定性段不带写法的痕迹，两份只在本机段不同。"""
        new = self.world("new", tweak={"unittest": (0, "", STORED_STDERR[SUBSKIP, "3.13"])}).report("r")
        old = self.world("old", tweak={"unittest": (0, "", STORED_STDERR[SUBSKIP, "3.9"])}).report("r", role="rerunner")
        self.assertEqual(new["deterministic_sha256"], old["deterministic_sha256"])
        got = compare.compare_reports(new, old)
        self.assertEqual((got["verdict"], got["mismatches"]), ("match_with_gaps", []))
        self.assertEqual([(g["step"], g["same_on_both_sides"], g["a"]["reason_code"]) for g in got["gaps"]],
                         [("selfcheck.unittest", True, "tests_skipped:8")])
        self.assertNotEqual(new["local"]["steps"]["selfcheck.unittest"]["skips_on_bare_lines"],
                            old["local"]["steps"]["selfcheck.unittest"]["skips_on_bare_lines"])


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

    def test_run_with_another_git_base_says_it_is_not_an_acceptance_run(self) -> None:
        """真实子进程：`--git-base HEAD` 让 HEAD 读成在基线上，标准错误与 Markdown 仍然要说这不是验收运行。"""
        out = self.tmp / "own-base"
        done = subprocess.run([sys.executable, "-m", "research.assembly.cli", "run", "--out-dir", str(out), "--only", "selfcheck.runner_dry_run",
                               "--git-base", "HEAD"], cwd=REPO_ROOT, capture_output=True, encoding="utf-8", timeout=300)
        self.assertIn(done.returncode, (1, 3), done.stderr)
        rep = load_json(out / "assembly-report.json")
        git = rep["deterministic"]["git"]
        self.assertEqual(git["base_ref"], "HEAD")
        self.assertIn("NOT AN ACCEPTANCE RUN：--git-base 是 HEAD，不是默认的 origin/dev", done.stderr)
        self.assertIn("基线引用是 `HEAD`，不是默认的 `origin/dev`", (out / "assembly-report.md").read_text(encoding="utf-8"))
        if git["head_sha"]:  # 在 Git 检出里：HEAD 与自己比，读成“在基线上”，所以原先那一行提示不会出现
            self.assertEqual((git["head_is_base"], git["head_on_base"]), (True, True))
            self.assertEqual(done.stderr.count("NOT AN ACCEPTANCE RUN"), 1)
        self.assertIn("git_base_not_default", {b["code"] for b in decide.decide(rep, DecideTests.met(rep), None, DecideTests.DAY)["sessions"]["two_round"]["blockers"]})

    def _foreign_modules(self) -> tuple[Path, Path]:
        """在检出之外造一份 `research/<三个模块>`：入口一旦被执行就留下记号。返回（放它的目录，记号文件）。"""
        foreign, marker = self.tmp / "elsewhere", self.tmp / "foreign-code-ran"
        for module, entry in catalog.ENTRY_FILES.items():
            package = foreign.joinpath(*module.split("."))
            package.mkdir(parents=True)
            (package / entry).write_text(f"from pathlib import Path\nPath({str(marker)!r}).write_text('ran')\nprint('{'e' * 64}')\n",
                                         encoding="utf-8")
        return foreign, marker

    @staticmethod
    def _env_without_import_path_variables(**extra: str) -> dict:
        return {**{k: v for k, v in os.environ.items() if k not in steps.IMPORT_PATH_ENVS}, **extra}

    def test_real_child_import_probe_sees_a_foreign_research_directory_on_pythonpath(self) -> None:
        """真实子进程：探针读到的就是各步的子进程会用的导入位置。"""
        foreign, marker = self._foreign_modules()

        def roots(**extra: str) -> list[str]:
            return steps.child_import_roots(steps.Context(repo_root=REPO_ROOT, out_dir=self.tmp / "out", env=self._env_without_import_path_variables(**extra)))

        clean = roots()
        self.assertEqual(len(clean), 1)
        self.assertTrue(os.path.samefile(clean[0], REPO_ROOT / "research"))
        self.assertEqual(roots(PYTHONPATH=str(REPO_ROOT)), clean)  # 指着本检出自己：还是同一个目录
        with self.assertRaises(AssemblyError) as caught:
            roots(PYTHONPATH=str(foreign))
        self.assertIn(repr([str(foreign / "research")]), str(caught.exception))
        with self.assertRaises(AssemblyError):
            roots(PYTHONPATH=os.pathsep.join([str(REPO_ROOT), str(foreign)]))  # 排在本检出后面也不行：命名空间包会把两处并起来
        self.assertFalse(marker.exists())

    def test_run_refuses_modules_that_are_only_on_pythonpath_and_never_executes_them(self) -> None:
        """真实子进程，复核给的复现：`PYTHONPATH` 上另有一份三个模块时，`run` 以 2 退出，那份代码没有被执行，也没有报告。"""
        foreign, marker = self._foreign_modules()
        out = self.tmp / "contaminated"
        argv = [sys.executable, "-m", "research.assembly.cli", "run", "--out-dir", str(out), "--only", "selfcheck.runner_dry_run",
                "int1.run", "int2.prepare", "int3.run"]
        done = subprocess.run(argv, cwd=REPO_ROOT, capture_output=True, encoding="utf-8", timeout=300,
                              env=self._env_without_import_path_variables(PYTHONPATH=str(foreign)))
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn("USAGE ERROR: child processes would import `research` from outside this checkout", done.stderr)
        expected_path = str(foreign / "research")
        self.assertTrue(expected_path in done.stderr or repr(expected_path) in done.stderr, done.stderr)
        self.assertEqual(done.stdout, "")
        self.assertEqual(list(out.iterdir()), [])  # 没有报告，也没有日志
        self.assertFalse(marker.exists())
        # 同一份环境去掉那一处、改成指着本检出自己：照常出报告，三个模块在不在只按本检出说
        clean = self.tmp / "clean"
        argv[argv.index(str(out))] = str(clean)
        done = subprocess.run(argv, cwd=REPO_ROOT, capture_output=True, encoding="utf-8", timeout=900,
                              env=self._env_without_import_path_variables(PYTHONPATH=str(REPO_ROOT)))
        self.assertIn(done.returncode, (0, 1, 3), done.stderr)
        rep = load_json(clean / "assembly-report.json")
        det = rep["deterministic"]
        self.assertEqual(det["child_imports"], {"package": "research", "only_from_checkout": True})
        self.assertEqual(det["modules_present"], {m: steps.module_entry(m, REPO_ROOT).is_file() for m in catalog.ENTRY_FILES})
        self.assertEqual(rep["local"]["child_imports"]["import_path_env_set"], ["PYTHONPATH"])
        self.assertEqual(det["redactions"], [])
        for step_id, module in (("int1.run", catalog.INT1), ("int2.prepare", catalog.INT2), ("int3.run", catalog.INT3)):
            if not det["modules_present"][module]:
                self.assert_step(rep, step_id, "not_available", f"module_not_on_this_sha:{module}")
        self.assertFalse(marker.exists())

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
                               "test_probe_sample_int4.T.test_missing", "test_probe_sample_int4.Nope", "test_no_such_module_int4.T.test_x"],
                              cwd=REPO_ROOT, capture_output=True, encoding="utf-8", timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        got = {t["id"]: (t["outcome"], t["requested"]) for t in load_json(out)["tests"]}
        self.assertEqual({k: v[0] for k, v in got.items()}, {
            "test_probe_sample_int4.T.test_ok": "ok", "test_probe_sample_int4.T.test_skip": "skipped",
            "test_probe_sample_int4.T.test_fail": "failure", "test_probe_sample_int4.T.test_error": "error",
            "test_probe_sample_int4.T.test_sub": "failure", "test_probe_sample_int4.Gated.test_a": "skipped",
            "test_probe_sample_int4.Gated.test_b": "skipped", "test_probe_sample_int4.T.test_missing": "id_not_found",
            "test_probe_sample_int4.Nope": "id_not_found", "test_no_such_module_int4.T.test_x": "not_found"})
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

    def need(self, *, atlas: bool = False, lean: bool = False, module: str | None = None, modern_python: bool = False) -> None:
        if module and not steps.default_module_available(module):
            self.skipTest(f"module_not_on_this_sha:{module}：对应模块尚未合入，本用例合入后才会执行")
        if atlas and not _atlas_bin():
            self.skipTest("binary_missing:PM_ATLAS_BIN：未设置或文件不存在，真实 pm-atlas 步骤未运行")
        if lean and not LEAN_OK:
            self.skipTest(f"lean_unavailable：没有槽位 Lean，{LEAN_MESSAGE}")
        if modern_python and sys.version_info < steps.MIN_PYTHON:
            self.skipTest("python_too_old：这条用例调用的仓内命令（relation_evidence、export_candidates 或 INT-2）用到 Python 3.10 才有的写法，"
                          "总装工具在本解释器上把对应步骤记为 not_available")

    def test_real_tree_catalogue_check_runs_and_its_exit_code_agrees_with_what_it_prints(self) -> None:
        """对真实的 `tests/` 跑一遍 `check-catalogue`：跑得通、两遍输出相同、退出码与打印的结论一致。

        这里**不断言清单是完整的**：完整与否取决于别人的测试文件，是总装第 11 步的结论（不完整时那一步失败并点名），
        不是单测的结论。这条用例只守住命令本身在真实的树上可用，所以不需要二进制或 Lean，也不跳过。
        """
        runs = [subprocess.run([sys.executable, "-m", "research.assembly.cli", "check-catalogue", "--json"], cwd=REPO_ROOT,
                               capture_output=True, encoding="utf-8", timeout=300) for _ in range(2)]
        self.assertIn(runs[0].returncode, (0, 1), runs[0].stderr)
        self.assertEqual((runs[0].returncode, runs[0].stdout), (runs[1].returncode, runs[1].stdout))
        scan = json.loads(runs[0].stdout)
        # 退出码 0 = 完整，并且确实有东西可对（扫描到了文件、清单里每个编号所在的测试文件都在）
        self.assertEqual(gate_scan.confirmed_complete(scan), runs[0].returncode == 0)
        self.assertTrue(scan["complete"] or runs[0].returncode == 1)
        gaps = gate_scan.scan_gaps(scan)
        self.assertIsNotNone(gaps)
        self.assertEqual(len(gaps), gate_scan.gap_count(scan))
        self.assertEqual(scan["files_excluded"], [Path(__file__).name])
        self.assertGreater(scan["files_scanned"], 0)
        self.assertNotIn("test_int4_assembly.RealStepTests", scan["ids_not_found"])
        self.assertNotIn(str(REPO_ROOT), runs[0].stdout)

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
        self.need(atlas=True, modern_python=True)
        if _research_dirty():
            self.skipTest("checkout_dirty:research：research/ 有未提交改动，export_candidates 拒绝运行")
        rep = self.run_steps("atlas.index", "candidates.compare")
        got = self.assert_step(rep, "candidates.compare", "passed")["outputs"]
        self.assertTrue(got["identical_to_frozen"])
        self.assertEqual((got["common_sample"]["cases"], got["common_sample"]["candidates"]), (23, 115))
        self.assertEqual(got["frozen"]["candidates_sha256"], catalog.EXPECT_FROZEN_CANDIDATES["candidates_sha256"])

    def test_real_relation_evidence_k3_supplies_five_matrix_rows(self) -> None:
        self.need(lean=True, modern_python=True)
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
        recheck = self.step(rep, "int1.recheck")["outputs"]
        receipt, coverage = recheck["receipt_checks"], recheck["receipt_coverage"]
        self.assertGreater(receipt["listed"], 0)  # 真实回执有逐项检查；没执行的子项各带状态
        self.assertEqual(receipt["passed"], receipt["listed"])
        self.assertTrue(all(x["check"] and x["status"] != "passed" for x in receipt["not_passed"]))
        # 回执的状态与它自己列的执行范围对得上：列了未执行项就不是 passed；必过项都在已执行项里
        self.assertIn(recheck["receipt_status"], catalog.INT1_RECEIPT_STATUS.values())
        self.assertEqual(recheck["receipt_status"] == "passed", coverage["unexecuted_checks"] == [])
        self.assertLessEqual(set(catalog.INT1_REQUIRED_CHECKS), set(coverage["executed_checks"]))
        self.assertTrue(all(u["id"] and u["status"] in catalog.INT1_UNEXECUTED_STATUSES for u in coverage["unexecuted_checks"]))
        self.assertEqual(sorted(u["id"] for u in coverage["unexecuted_checks"]), sorted(x["check"] for x in receipt["not_passed"]))
        self.assertEqual(recheck["fixed_source_recheck"]["receipt_status"], recheck["receipt_status"])
        self.assertEqual(chain["hops"][3]["digests"]["receipt_status"], recheck["receipt_status"])
        # INT-1 自报的未过项有几条就转录几条，一条不少（条数不在这里写死）
        own = self.step(rep, "int1.run")["outputs"]
        listed = {i["id"] for i in rep["deterministic"]["totals"]["module_unmet_items"]}
        self.assertTrue(own["unmet_items"])
        self.assertLessEqual({f"int1:unmet:{code}" for code in own["unmet_items"]}, listed)
        self.assertEqual(len(listed), len(own["unmet_items"]) + sum(i["status"] != "met" for i in own["issue_acceptance"]))
        if coverage["unexecuted_checks"]:
            self.assertIn("int1:unmet:fixed_source_recheck_not_fully_executed", listed)
        rows = {r["row"]: r["outcome"] for r in self.step(rep, "matrix.public_cases")["outputs"]["rows"] if r["row"].startswith("int1:")}
        self.assertEqual(set(rows.values()), {"as_expected"})
        self.assertEqual(len(rows), 7)

    def test_real_int2_freeze_before_score(self) -> None:
        self.need(module=catalog.INT2, modern_python=True)
        rep = self.run_steps("int2.prepare", "int2.freeze", "int2.score_without_freeze_pin", "int2.score", "int2.verify")
        for step_id in ("int2.prepare", "int2.freeze", "int2.score_without_freeze_pin", "int2.score"):
            self.assert_step(rep, step_id, "passed")
        frozen = self.step(rep, "int2.freeze")["outputs"]["printed_sha256"]
        self.assertEqual(self.step(rep, "int2.score")["outputs"]["pins"]["frozen_sha256"], frozen)
        self.assertEqual(self.step(rep, "int2.score_without_freeze_pin")["outputs"],
                         {"refused": True, "report_written": False, "refusal_signature": catalog.INT2_REFUSAL["stderr_contains"]})
        self.assertEqual(self.step(rep, "int2.score")["outputs"]["primary"]["denominator"], 3)
        # 第 22 步：复算本身必须通过；它转录的 K、F 就是第 18、19 步打印的两个值。
        verify = self.step(rep, "int2.verify")
        read = {**verify["outputs"]["pins"], "report_sha256": verify["outputs"]["report_sha256"]}
        self.assertIs(verify["outputs"]["verified"], True)
        self.assertEqual((read["key_sha256"], read["frozen_sha256"]), (self.step(rep, "int2.prepare")["outputs"]["printed_sha256"], frozen))
        self.assertTrue(all(steps.is_sha256(v) for v in read.values()))
        # 这里**不断言钉住的三个值在这个检出上仍然成立**，只断言这一步的结论与“读到的值等不等于钉住的值”一致。
        # F 与报告摘要随 `research/amplifier/` 下四个文件和 INT-2 生成器的原始字节变化：别人给那些文件改一行注释，
        # 不应当让仓库的单测变红；值过期是总装第 22 步的结论（那时这一步 failed 并点名），然后以单独提交重新钉住。
        drifted = [name for name in ("key_sha256", "frozen_sha256", "report_sha256") if read[name] != catalog.INT2_PINNED[name]]
        self.assertEqual((verify["status"], verify["reason_code"]),
                         ("failed", f"expectation_mismatch:{drifted[0]}") if drifted else ("passed", None))
        self.assertEqual([e["field"] for e in verify["expectations"] if not e["ok"]], drifted)

    def test_real_int3_run_and_custody_verify(self) -> None:
        self.need(module=catalog.INT3)
        self.need(module=catalog.INT2)  # INT-3 直接调用 INT-2 的 freeze；INT-2 不在本 SHA 上时这两步是 not_available
        rep = self.run_steps("int3.run", "int3.verify_custody")
        self.assert_step(rep, "int3.run", "passed")
        custody = self.assert_step(rep, "int3.verify_custody", "passed")["outputs"]
        run = self.step(rep, "int3.run")["outputs"]
        self.assertEqual(run["status"], "synthetic_offline_only")
        # 真实输出里这些字段都在：锚、执行数、带原因的跳过项、用了哪套结构校验
        self.assertIs(run["verify_anchored"], True)
        self.assertIs(custody["anchored"], True)
        self.assertEqual({v["state"] for v in custody["anchors"].values()}, {"matched"})
        self.assertGreater(custody["checks_executed"], 0)
        self.assertTrue(all(item["check"] and item["reason"] for item in custody["checks_skipped"]))
        self.assertEqual(run["int2_validator"], catalog.INT3_VALIDATOR)
        self.assertEqual(custody["int2_validator"], run["int2_validator"])
        self.assertTrue(run["matches_committed_sample"])
        self.assertEqual((run["integrity_issues"], run["verify_issues"]), ([], []))
        self.assertTrue(all(steps.is_sha256(run[k]) for k in ("release_sha256", "freeze_receipt_sha256", "report_sha256", "tree_sha256")))
        self.assertEqual(custody["anchors"]["freeze_receipt_sha256"]["expected"], run["freeze_receipt_sha256"])
        self.assertEqual(custody["anchors"]["release_sha256"]["expected"], run["release_sha256"])
        # 环境记录：INT-3 的输出点名写成了哪些，就转录哪些；内容是它自报的，这里只看转录到了
        written = [r["path"] for r in run["environment_records"] if r["written"] is True]
        self.assertTrue(written)
        self.assertEqual(sorted(run["environment_record_files"]), sorted(written))
        for record in run["environment_record_files"].values():
            self.assertEqual(record["content"]["int2_validator"], run["int2_validator"])
            self.assertGreater(record["content"]["int2_structural_check_calls"][catalog.INT3_CHECK_CALLS_KEY], 0)


if __name__ == "__main__":
    unittest.main()

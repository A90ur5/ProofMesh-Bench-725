"""清单里的固定内容：期望值、公开样例矩阵、证据链样例。

这里只有数据。期望值取自 `dev@dfa9ed8` 上的实测与 #41/#42 的试测记录，出处见 docs/INT4_ASSEMBLY_CHECKLIST.md。
合入使期望值改变时，以单独的、经复核的提交修改本文件，不在总装运行当中改。
"""

from __future__ import annotations

from typing import Any

from .common import SLOT_ID

ATLAS_ENTRIES_SHA256 = "e3fed6fde72244e393103e39429a277972e13c76eb93c17c4b3c0ff7b00f8dc2"

EXPECT_ATLAS_INDEX = {
    "files": 4, "decls": 50, "implicit_assumption": 0, "primitive_only": 16, "non_primitive": 34,
    "generator": "pm-atlas/0.3.0", "entries_sha256": ATLAS_ENTRIES_SHA256, "slots": [SLOT_ID],
}
# 不带排除的图。#41 的记录把 50/66 与 cfd32d… 写在一起；cfd32d… 实为 E1 默认排除一个文件后的图。
EXPECT_ATLAS_GRAPH = {
    "nodes": 50, "edges": 66, "degraded": False, "excluded_rel_paths": [],
    "graph_sha256": "661b3cfecb435a0e8fad6032d5800df6289c4a10f5b5e34ab07164b0291c5b6b",
    "atlas_entries_sha256": ATLAS_ENTRIES_SHA256,
}
# levels.E1_real_atlas 的原始 23 例 115 候选。结论是不可测，不是 0 分。
EXPECT_E1_REAL_ATLAS = {
    "seed": 20261221,
    "measurement_status": "not_measured",
    "not_measured_reason": "v4_blocked_missing_trusted_relation",
    "eligible_chains": 23, "total_cases": 23, "evaluable_cases": 0,
    "bridge_candidates_total": 115, "bridge_candidates_blocked": 115, "bridge_candidates_scorable": 0,
    "rebuilt_top1_evaluable": 0, "rebuilt_any_evaluable": 0, "full_reconstruction_candidates": 0,
    "rejected_chains": {"unsolvable_in_universe": 1},
    "reconstruction_rate_top1": None,
    "graph_sha256": "cfd32dced23a526c7a69dfada552b98388a0f1fdebb16fd04ca161752e578cca",
    "tokens_used_actual": 0,
}
EXPECT_FROZEN_CANDIDATES = {
    "candidates_sha256": "2efdac77140fa21fbbabe1386e4ce317ec2573164e9cf1da750c9716d088bd04",
    "totals": {"cases": 23, "candidates": 115, "v4_blocked": 115},
}
EXPECT_CORPUS_BEFORE = {"candidates": 115, "cases": 23, "scorable": 0, "source": "#34 V4", "v4_blocked": 115}
EXPECT_K3_COUNTS = {"total": 11, "supported": 1, "conflict": 5, "insufficient": 5}

CHAIN_CANDIDATE = "hb-full"  # 候选 ID 证据链用的公开样例（INT-1 的两前提正例）

# INT-1 固定源复核回执的状态（INT-1 @ ea34ef8 的 `recheck.RECEIPT_STATUSES`）。期望的状态由工具逐项读到的内容推出：
# 读到的每一项都是 `passed`，才是 all_executed 这个值；只要有一项不是（没有执行、不适用、读不出），就只能是 required_only 这个值。
# 别的状态（`failed`、`not_run`）或两者对不上，`int1.recheck` 一律记失败。
INT1_RECEIPT_STATUS = {"all_executed": "passed", "required_only": "required_checks_passed"}
# 必过项（INT-1 @ ea34ef8 的 `recheck.REQUIRED_CHECKS`）。回执可以多列，不能少：这里每一项都要在回执里逐项通过。
INT1_REQUIRED_CHECKS = ("slot_binding", "source_file_sha256", "slot_pin", "declaration_header_line",
                        "kernel_declaration", "kernel_premise_names", "kernel_text_bridge")
# 必过项之外、回执顶层按名字单列的附加项（INT-1 @ ea34ef8 的 `recheck.ADDITIONAL_CHECKS`）。
# 回执里必须有这两项，各是一个带字符串状态的对象；拿掉、换成别的形状，都算读不出，`int1.recheck` 记失败。
INT1_ADDITIONAL_CHECKS = ("atlas_entries_binding", "upstream_recheck_from_source")
# 子项状态的全部取值（INT-1 @ ea34ef8）。“执行了”只有前两个；后面依次是没有执行、不适用。
# 不在这几个词里的状态（`error`、`skipped`、`timeout`……）工具不猜它算哪一类，`int1.recheck` 记失败。
# `not_applicable` 既不算执行，也不算通过：带不适用项的回执在这里不能是整体通过。公开样例的记录带图谱摘要，
# INT-1 @ ea34ef8 对它不会给出不适用项；将来若有，先以单独提交改这里并复核。
INT1_EXECUTED_STATUSES = ("passed", "failed")
INT1_UNEXECUTED_STATUSES = ("not_run", "not_available")
INT1_NOT_APPLICABLE_STATUS = "not_applicable"
# INT-1 在输出的 `fixed_source_recheck.atlas_entries_binding_this_run` 里报的本次运行图谱核对（INT-1 @ ea34ef8 的
# `cli._atlas_binding`）：有 pm-atlas 且对上是 `passed`，没有 pm-atlas 或重新索引没跑成是 `not_run`。
# 它自己报 `failed`（或别的词）时，转录它的那一步不能算通过。
INT1_ATLAS_THIS_RUN_STATUSES = ("passed", "not_run")

INT1, INT2, INT3 = "research.multi_premise", "research.ranked_replay", "research.blind_three_arm"
# 判断模块是否在本 SHA 上时看的入口源文件（即各步命令行 `-m` 实际执行的那个文件）。
ENTRY_FILES = {INT1: "cli.py", INT2: "__main__.py", INT3: "cli.py"}
# INT-2 在冻结摘要或保管方答案摘要对不上时的拒绝方式（PR #63 @ 353b662：未捕获的 ValueError，退出码 1）。
# 合入版本若改了退出码或文字，先以单独提交改这里，再执行总装。
INT2_REFUSAL = {"exit_code": 1, "stderr_contains": "changed freeze or custodian key"}
# INT-2 在本 SHA 上时，INT-3 的 `run` 报出的结构校验标签（INT-3 @ 493c042 的 `int2_binding.REAL_LABEL`）。
# INT-2 不在时 INT-3 只用自带的镜像，标签不同；那种情况下工具只记录，不比较。
# 这个标签是 INT-3 自己报的“这个环境里选哪一套”，不是“真的调用了”的证明：真的调用了几次只写在 INT-3 的环境记录里，
# 而环境记录不进任何摘要、不是证据，工具只转录。
INT3_VALIDATOR_WITH_INT2 = "research.ranked_replay.freeze+local_mirror"
# INT-3 环境记录的 `int2_structural_check_calls` 里，INT-2 真实校验的调用次数用的键（INT-3 @ 493c042 的 `int2_binding.CHECKER_REAL`）。
# 只用于 Markdown 里的提示，不参与任何一步的结论。
INT3_REAL_CHECK_CALLS_KEY = "research_ranked_replay_freeze"
# INT-3 打印这个标签用的键：先读新键；旧键是 INT-3 为本工具保留的同值别名，新键不在时才读它。读的是哪个键记进报告。
INT3_VALIDATOR_KEYS = ("int2_validator", "int2_validator_stdout_only")
# 这些测试文件导入的实现用到 Python 3.10 才有的写法（INT-2 @ 353b662：zip(strict=True)）。
# 旧解释器上它们报错是解释器的原因：对应用例记 not_available（python_too_old），不记失败，也不退回模块。
MODERN_PYTHON_TEST_MODULES = ("test_ranked_replay",)

KINDS = {
    "public_positive": "公开阳性", "missing_premise": "漏前提", "restatement": "重述", "accept_all": "全收",
    "empty_answer": "空答", "missing_evidence": "缺证据", "cross_slot_mismatch": "跨槽错配",
}
RESPONSIBLE = {
    "int1": "INT-1 #59 research.multi_premise",
    "int2": "INT-2 #60 research.ranked_replay",
    "int3": "INT-3 #61 research.blind_three_arm",
    "re": "#45/#49 research.relation_evidence",
    "blind56": "#36/#56 benchmarks.blind",
    "amplifier": "#34 research.amplifier",
}
_RANKED = "test_ranked_replay.RankedReplayTests."
_BLIND_SYNTHETIC = "test_blind_set_36.TestFreezeScoreVerify.test_example_verdicts_are_distinguished"


def _int1(kind: str, polarity: str, candidate: str, final_class: str, reason: str) -> dict[str, Any]:
    return {"row": f"int1:{candidate}", "kind": kind, "polarity": polarity, "owner": "int1",
            "source": {"type": "int1_calibration_row", "step": "int1.run", "ref": candidate},
            "expected": {"final_class": final_class, "reason_code": reason}}


def _re(kind: str, polarity: str, query: str, verdict: str, reason: str) -> dict[str, Any]:
    return {"row": f"re:{query}", "kind": kind, "polarity": polarity, "owner": "re",
            "source": {"type": "relation_evidence_query", "step": "relation_evidence.k3", "ref": query},
            "expected": {"verdict": verdict, "reason": reason}}


def _test(kind: str, polarity: str, owner: str, label: str, test_id: str, asserts: str) -> dict[str, Any]:
    return {"row": f"{owner}:{label}", "kind": kind, "polarity": polarity, "owner": owner,
            "source": {"type": "unittest", "step": "tests.matrix", "ref": test_id},
            "expected": {"unittest_outcome": "ok", "asserts": asserts}}


def _int2(kind: str, polarity: str, name: str, asserts: str) -> dict[str, Any]:
    return _test(kind, polarity, "int2", name, _RANKED + name, asserts)


MATRIX: list[dict[str, Any]] = [
    _int1("public_positive", "positive", "hb-full", "accepted", "e1_full_reconstruction"),
    _re("public_positive", "positive", "k3-after-evidence", "supported", "kernel_checked"),
    _int2("public_positive", "positive", "test_positive", "命中；实验三项为充分、有来源、非重述"),
    _test("public_positive", "positive", "blind56", "synthetic-correct", _BLIND_SYNTHETIC, "合成样例 syn-001 判 correct/full_match"),
    _int1("missing_premise", "negative", "hb-omit-a", "rejected", "e1_partial_premise_match"),
    _int1("missing_premise", "negative", "hb-omit-b", "rejected", "e1_partial_premise_match"),
    _re("missing_premise", "negative", "k3-premise-deleted", "insufficient", "open_premises"),
    _int2("missing_premise", "negative", "test_missing_premise_is_a_measured_miss", "zero_hit；重建状态 partial_premise_match"),
    _int2("restatement", "negative", "test_target_restatement", "原因 reformulation；不计命中"),
    _int2("restatement", "negative", "test_reverse_chain", "原因 reformulation；不计命中"),
    _int1("restatement", "negative", "hb-cycle-goal-restated", "rejected", "policy_goal_restated_as_evidence"),
    _re("restatement", "negative", "k3-goal-as-evidence", "conflict", "goal_restated_as_evidence"),
    _int2("accept_all", "negative", "test_accept_all_false_accepts_on_negative_controls", "4 道公开负控全部 false_accept；命中 0"),
    _test("accept_all", "negative", "blind56", "synthetic-false-accept", _BLIND_SYNTHETIC, "负例 syn-003 上答“可推出”判 false_accept"),
    _int2("empty_answer", "negative", "test_empty_timeout_unmeasurable", "状态保持 empty；无命中名次；分母不变"),
    _test("empty_answer", "negative", "int3", "test_empty_answer_is_zero_hit_not_unmeasurable",
          "test_int3_blind_three_arm.TestUsageAndOutcomes.test_empty_answer_is_zero_hit_not_unmeasurable",
          "zero_hit，不是不可测；留在固定分母"),
    _int1("missing_evidence", "negative", "hb-no-evidence", "unknown", "evidence_missing"),
    _int1("missing_evidence", "negative", "hb-recheck-missing", "unknown", "fixed_source_recheck_missing"),
    _re("missing_evidence", "negative", "k3-before-evidence", "insufficient", "open_premises"),
    _int2("missing_evidence", "negative", "test_missing_evidence_and_unknown_path", "missing_evidence；不计命中"),
    _int2("missing_evidence", "negative", "test_no_evidence_in_key", "missing_evidence；不计命中"),
    _int1("cross_slot_mismatch", "negative", "hb-wrong-slot", "rejected", "policy_slot_mismatch"),
    _re("cross_slot_mismatch", "negative", "k3-wrong-slot", "conflict", "slot_mismatch"),
    _int2("cross_slot_mismatch", "negative", "test_cross_slot_or_unavailable_source", "verification_pending；不计命中"),
    _test("cross_slot_mismatch", "negative", "amplifier", "v5-cross-slot",
          "test_m3_review_fixes.TestRealLeanV5EndToEnd.test_cross_slot_edges_into_non_primitive_are_v5_blocked",
          "跨槽边被 V5 拦截"),
]

# 这些类别表示“被接受”；负例落到这里就是假例晋升。
ACCEPTING = {"accepted", "supported"}


def matrix_test_ids() -> list[str]:
    seen: list[str] = []
    for row in MATRIX:
        if row["source"]["type"] == "unittest" and row["source"]["ref"] not in seen:
            seen.append(row["source"]["ref"])
    return seen

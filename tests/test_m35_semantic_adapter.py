"""#35：语义抽取旁路与独立适配层（离线；不依赖外部二进制）。

覆盖：
- 语义旁路与图谱的 fail-closed 绑定（摘要、条目字段、状态、关系）；
- 语义图节点：显式蕴含 / 等价 / 无前提叶事实，其余排除并附原因；
- 缺前提、反向推理、等价改写、循环、跨槽未对齐、轨迹泄漏等反例；
- 真实多前提声明 heath_brown_k3_identity 的提取→遮蔽→重建→核对走通（需要 pm-atlas 时）。
"""

from __future__ import annotations

import copy
import json
import os
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from research.amplifier import semantic_adapter as sa  # noqa: E402
from research.amplifier.atlas_to_graph import recompute_entries_sha256  # noqa: E402


def _entry(eid, qual, refs, *, kind="theorem", non_primitive=None, has_sorry=False):
    ns, _, decl = qual.rpartition(".")
    return {
        "id": eid, "slot_id": "s", "rel_path": "s/F.lean", "line_no": 1, "namespace": ns,
        "decl_name": decl, "qualified_name": qual, "kind": kind, "imports": [], "opens": [],
        "scope_variables": [], "explicit_assumptions": [], "implicit_scope_assumptions": [],
        "all_assumptions": [], "primitive_only": not non_primitive, "non_primitive_symbols": non_primitive or [],
        "has_sorry": has_sorry, "file_sha256": "0" * 64,
        "triple": {"exact_signature": f"theorem {qual}", "expanded_hypotheses": [], "non_primitive_symbols": non_primitive or []},
        "referenced_decls": sorted(set(refs)),
    }


def _record(entry, *, status="parsed", relation="explicit_implication", premises=None, conclusion=None,
            reason="premises_imply_conclusion"):
    return {
        "entry_id": entry["id"], "slot_id": entry["slot_id"], "rel_path": entry["rel_path"],
        "line_no": entry["line_no"], "qualified_name": entry["qualified_name"], "kind": entry["kind"],
        "file_sha256": entry["file_sha256"], "status": status, "issues": [],
        "header_complete": True, "header_text": "", "legacy_signature_diverges": False,
        "binders": [], "premises": premises if premises is not None else [],
        "let_bindings": [], "quantifiers": [],
        "conclusion": {"text": conclusion or "", "connective": "cmp", "parts": []},
        "relation": relation, "relation_reason": reason, "structure": {},
    }


def _atlas_and_index(entries, records):
    atlas = {"schema_version": 2, "generator": "pm-atlas/0.3.0", "slots": [], "stats": {}, "entries": entries}
    atlas["entries_sha256"] = recompute_entries_sha256(atlas)
    index = {
        "schema": sa.SEMANTIC_INDEX_SCHEMA, "extractor": "pm-atlas-semantic/0.1.0",
        "atlas_schema_version": 2, "atlas_generator": "pm-atlas/0.3.0",
        "atlas_entries_sha256": atlas["entries_sha256"],
        "records_sha256": sa.semantic_records_sha256(records),
        "stats": {}, "records": records,
    }
    return atlas, index


def _source_recheck(atlas, index):
    return {
        "atlas_entries_sha256": recompute_entries_sha256(atlas),
        "records_sha256": sa.semantic_records_sha256(index["records"]),
    }


def _chain_fixture():
    # K.n0 (leaf) ← K.n1 (premise n0) ← K.n2 (premise n1)
    entries = [
        _entry("e0", "K.n0", []),
        _entry("e1", "K.n1", ["K.n0"]),
        _entry("e2", "K.n2", ["K.n1"]),
    ]
    records = [
        _record(entries[0], relation="unknown", conclusion="fact0", reason="no_premises_plain_statement"),
        _record(entries[1], premises=[{"name": "h", "form": "binder", "text": "hyp0", "connective": "atomic", "parts": []}],
                conclusion="fact1"),
        _record(entries[2], premises=[{"name": "h", "form": "binder", "text": "fact1", "connective": "atomic", "parts": []}],
                conclusion="fact2"),
    ]
    return _atlas_and_index(entries, records)


class TestSemanticBinding(unittest.TestCase):
    def test_valid_binding_builds_searchable_graph(self) -> None:
        atlas, index = _chain_fixture()
        g = sa.build_semantic_graph(atlas, index, source_recheck=_source_recheck(atlas, index))
        self.assertEqual(g["stats"]["nodes"], 3)
        self.assertEqual(g["stats"]["relations"], {"implication": 2, "unspecified": 1})
        self.assertEqual(len(g["nodes"]), 3)

    def test_tampered_digest_is_rejected(self) -> None:
        atlas, index = _chain_fixture()
        index["atlas_entries_sha256"] = "0" * 64
        with self.assertRaises(sa.SemanticAdapterError):
            sa.build_semantic_graph(atlas, index, source_recheck=_source_recheck(atlas, index))

    def test_record_field_mismatch_is_rejected(self) -> None:
        atlas, index = _chain_fixture()
        index["records"][1]["qualified_name"] = "K.other"
        with self.assertRaises(sa.SemanticAdapterError):
            sa.build_semantic_graph(atlas, index, source_recheck=_source_recheck(atlas, index))

    def test_non_parsed_record_must_be_unknown_without_premises(self) -> None:
        atlas, index = _chain_fixture()
        index["records"][1]["status"] = "partial"
        index["records"][1]["relation"] = "explicit_implication"
        with self.assertRaises(sa.SemanticAdapterError):
            sa.build_semantic_graph(atlas, index, source_recheck=_source_recheck(atlas, index))

    def test_edited_conclusion_is_rejected_even_with_original_digests(self) -> None:
        # 复审回归：只改载荷（结论），保留全部原始定位、摘要与 atlas。
        atlas, index = _chain_fixture()
        index["records"][1]["conclusion"]["text"] = "changed"
        with self.assertRaises(sa.SemanticAdapterError) as ctx:
            sa.build_semantic_graph(atlas, index, source_recheck=_source_recheck(atlas, index))
        self.assertIn("records_sha256", str(ctx.exception))

    def test_removed_parallel_premise_is_rejected(self) -> None:
        entries = [
            _entry("e0", "K.n0", []),
            _entry("e1", "K.n1", ["K.n0"]),
            _entry("e2", "K.n2", ["K.n0"]),
            _entry("e3", "K.n3", ["K.n1", "K.n2"]),
        ]
        records = [
            _record(entries[0], relation="unknown", conclusion="fact0", reason="no_premises_plain_statement"),
            _record(entries[1], premises=[{"name": "h1", "form": "binder", "text": "hyp1", "connective": "atomic", "parts": []}], conclusion="fact1"),
            _record(entries[2], premises=[{"name": "h2", "form": "binder", "text": "hyp2", "connective": "atomic", "parts": []}], conclusion="fact2"),
            _record(entries[3], premises=[
                {"name": "h1", "form": "binder", "text": "hyp1", "connective": "atomic", "parts": []},
                {"name": "h2", "form": "binder", "text": "hyp2", "connective": "atomic", "parts": []},
            ], conclusion="fact3"),
        ]
        atlas, index = _atlas_and_index(entries, records)
        with self.assertRaises(TypeError):
            sa.build_semantic_graph(atlas, index)
        recheck = _source_recheck(atlas, index)
        index["records"][3]["premises"] = index["records"][3]["premises"][:1]  # 删掉一个并列前提
        with self.assertRaises(sa.SemanticAdapterError):
            sa.build_semantic_graph(atlas, index, source_recheck=recheck)

    def test_replaced_relation_is_rejected(self) -> None:
        atlas, index = _chain_fixture()
        recheck = _source_recheck(atlas, index)
        index["records"][1]["relation"] = "unknown"
        index["records"][1]["relation_reason"] = sa.PLAIN_STATEMENT_REASON
        with self.assertRaises(sa.SemanticAdapterError):
            sa.build_semantic_graph(atlas, index, source_recheck=recheck)

    def test_edited_payload_with_recomputed_records_digest_is_caught_by_source_recheck(self) -> None:
        # 攻击者同时改载荷并重算 records_sha256：给出固定源重提取结果时必须拒绝。
        atlas, index = _chain_fixture()
        index["records"][1]["conclusion"]["text"] = "changed"
        index["records_sha256"] = sa.semantic_records_sha256(index["records"])
        with self.assertRaises(TypeError):
            sa.build_semantic_graph(atlas, index)
        recheck = _source_recheck(*_chain_fixture())
        with self.assertRaises(sa.SemanticAdapterError) as ctx:
            sa.build_semantic_graph(atlas, index, source_recheck=recheck)
        self.assertIn("source re-extraction", str(ctx.exception))

    def test_none_source_recheck_is_rejected_even_with_recomputed_digest(self) -> None:
        # 复审回归：显式传入 source_recheck=None 不得绕过固定源复核，即使重算 records_sha256 也必须拒绝。
        atlas, index = _chain_fixture()
        index["records"][1]["conclusion"]["text"] = "changed"
        index["records_sha256"] = sa.semantic_records_sha256(index["records"])
        with self.assertRaises(sa.SemanticAdapterError) as ctx_v:
            sa.validate_semantic_binding(atlas, index, source_recheck=None)  # type: ignore[arg-type]
        self.assertIn("source_recheck", str(ctx_v.exception))
        with self.assertRaises(sa.SemanticAdapterError) as ctx_g:
            sa.build_semantic_graph(atlas, index, source_recheck=None)  # type: ignore[arg-type]
        self.assertIn("source_recheck", str(ctx_g.exception))

    def test_missing_or_invalid_source_recheck_fields_are_rejected(self) -> None:
        atlas, index = _chain_fixture()
        valid = _source_recheck(atlas, index)
        bad_cases = [
            {},
            {"atlas_entries_sha256": valid["atlas_entries_sha256"]},
            {"records_sha256": valid["records_sha256"]},
            "bad",
            {"atlas_entries_sha256": "deadbeef", "records_sha256": valid["records_sha256"]},
            {"atlas_entries_sha256": valid["atlas_entries_sha256"], "records_sha256": "z" * 64},
        ]
        for bad in bad_cases:
            with self.subTest(bad=bad):
                with self.assertRaises(sa.SemanticAdapterError):
                    sa.validate_semantic_binding(atlas, index, source_recheck=bad)  # type: ignore[arg-type]
                with self.assertRaises(sa.SemanticAdapterError):
                    sa.build_semantic_graph(atlas, index, source_recheck=bad)  # type: ignore[arg-type]

    def test_walkthrough_requires_explicit_slot_for_same_name_across_slots(self) -> None:
        atlas, index = _chain_fixture()
        g = sa.build_semantic_graph(atlas, index, source_recheck=_source_recheck(atlas, index))
        # 同名声明出现在两个槽位：不指定 slot 必须拒绝歧义，指定 slot 才选中对应节点。
        other = copy.deepcopy(next(n for n in g["nodes"] if n["qualified_name"] == "K.n1"))
        other["node_id"] = "e1-slot-b"
        other["slot_id"] = "s2"
        g["nodes"].append(other)
        with self.assertRaises(sa.SemanticAdapterError) as ctx:
            sa.walkthrough_declaration(g, "K.n1")
        self.assertIn("ambiguous", str(ctx.exception))
        w = sa.walkthrough_declaration(g, "K.n1", slot_id="s2")
        self.assertEqual(w["slot_id"], "s2")
        self.assertEqual(w["same_name_slots"], ["s", "s2"])
        w2 = sa.walkthrough_declaration(g, "K.n1", slot_id="s")
        self.assertEqual(w2["slot_id"], "s")

    def test_sorry_and_non_statements_are_excluded_with_reason(self) -> None:
        entries = [
            _entry("e0", "K.n0", []),
            _entry("e1", "K.n1", ["K.n0"], has_sorry=True),
            _entry("e2", "K.n2", [], kind="def"),
        ]
        records = [
            _record(entries[0], relation="unknown", conclusion="fact0", reason="no_premises_plain_statement"),
            _record(entries[1], premises=[{"name": "h", "form": "binder", "text": "fact0", "connective": "atomic", "parts": []}],
                    conclusion="fact1"),
            _record(entries[2], status="unparsed", relation="unknown", reason="kind_not_a_statement"),
        ]
        atlas, index = _atlas_and_index(entries, records)
        g = sa.build_semantic_graph(atlas, index, source_recheck=_source_recheck(atlas, index))
        reasons = {x["qualified_name"]: x["reason"] for x in g["excluded_nodes"]}
        self.assertEqual(reasons["K.n1"], "has_sorry")
        self.assertEqual(reasons["K.n2"], "kind_def_not_a_statement")
        self.assertEqual(g["stats"]["nodes"], 1)


class TestWalkthroughControls(unittest.TestCase):
    def _graph(self):
        atlas, index = _chain_fixture()
        return sa.build_semantic_graph(atlas, index, source_recheck=_source_recheck(atlas, index))

    def test_walkthrough_controls_distinguish_counterexamples(self) -> None:
        g = self._graph()
        w = sa.walkthrough_declaration(g, "K.n1")
        self.assertTrue(w["controls_all_as_expected"], [c for c in w["controls"] if not c["as_expected"]])
        by_name = {c["name"]: c for c in w["controls"]}
        self.assertEqual(by_name["full_match"]["status"], "full_reconstruction")
        self.assertEqual(by_name["reverse_inference"]["status"], "conclusion_mismatch")
        self.assertEqual(by_name["equivalence_rewrite"]["status"], "conclusion_mismatch")
        self.assertEqual(by_name["circular_premise"]["status"], "premise_mismatch")
        self.assertEqual(by_name["v4_trivial_bridge"]["status"], "invalid_derivation")
        self.assertEqual(by_name["v5_cross_slot_unaligned"]["status"], "invalid_derivation")
        self.assertEqual(by_name["premise_source_removed"]["status"], "unsupported_premise_source")

    def test_multi_premise_controls_include_missing_each_premise(self) -> None:
        entries = [
            _entry("e0", "K.n0", []),
            _entry("e1", "K.n1", ["K.n0"]),
            _entry("e2", "K.n2", ["K.n0"]),
            _entry("e3", "K.n3", ["K.n1", "K.n2"]),
        ]
        records = [
            _record(entries[0], relation="unknown", conclusion="fact0", reason="no_premises_plain_statement"),
            _record(entries[1], premises=[{"name": "h", "form": "binder", "text": "hyp1", "connective": "atomic", "parts": []}],
                    conclusion="fact1"),
            _record(entries[2], premises=[{"name": "h", "form": "binder", "text": "hyp2", "connective": "atomic", "parts": []}],
                    conclusion="fact2"),
            _record(entries[3], premises=[
                {"name": "h1", "form": "binder", "text": "fact1", "connective": "atomic", "parts": []},
                {"name": "h2", "form": "binder", "text": "fact2", "connective": "atomic", "parts": []},
            ], conclusion="fact3"),
        ]
        atlas, index = _atlas_and_index(entries, records)
        g = sa.build_semantic_graph(atlas, index, source_recheck=_source_recheck(atlas, index))
        w = sa.walkthrough_declaration(g, "K.n3")
        by_name = {c["name"]: c for c in w["controls"]}
        self.assertEqual(by_name["full_match"]["status"], "full_reconstruction")
        self.assertEqual(by_name["missing_first_premise"]["status"], "partial_premise_match")
        self.assertEqual(by_name["missing_second_premise"]["status"], "partial_premise_match")
        self.assertTrue(w["controls_all_as_expected"])


class TestKernelComparison(unittest.TestCase):
    def test_compare_with_kernel_normalizes_pretty_printer_forms(self) -> None:
        index = {"records": [{
            "qualified_name": "K.t", "kind": "theorem", "status": "parsed", "relation": "explicit_implication",
            "premises": [{"name": "h", "text": "0 ≤ delta"}], "conclusion": {"text": "delta * delta ≤ x * x"},
        }]}
        kernel = [{
            "schema": sa.KERNEL_RECORD_SCHEMA, "decl": "K.t", "relation": "explicit_implication",
            "premises": [{"name": "h", "type": "Int.instLEInt.le 0 delta"}],
            "conclusion": {"text": "Int.instLEInt.le (instHMul.hMul delta delta) (instHMul.hMul x x)", "head": "eq"},
            "axioms": [],
        }]
        c = sa.compare_with_kernel(index, kernel)
        self.assertEqual(c["counts"], {"match": 1})

    def test_compare_with_kernel_flags_false_accept(self) -> None:
        index = {"records": [{
            "qualified_name": "K.t", "kind": "theorem", "status": "parsed", "relation": "explicit_implication",
            "premises": [{"name": "h", "text": "P"}], "conclusion": {"text": "Q"},
        }]}
        kernel = [{
            "schema": sa.KERNEL_RECORD_SCHEMA, "decl": "K.t", "relation": "explicit_implication",
            "premises": [{"name": "h", "type": "P"}, {"name": "h2", "type": "R"}],
            "conclusion": {"text": "Q", "head": "other"}, "axioms": [],
        }]
        c = sa.compare_with_kernel(index, kernel)
        self.assertEqual(c["counts"], {"false_accept": 1})

    def test_compare_with_manual_agree_and_disagree(self) -> None:
        index = {"records": [{
            "qualified_name": "K.t", "kind": "theorem", "status": "parsed", "relation": "explicit_implication",
            "premises": [{"name": "h", "text": "P"}], "conclusion": {"text": "Q"},
        }]}
        manual = {"schema": sa.MANUAL_CHECK_SCHEMA, "entries": [
            {"declaration": "K.t", "relation": "explicit_implication", "premise_names": ["h"], "judged_by": "self"},
            {"declaration": "K.t", "relation": "unknown", "premise_names": [], "judged_by": "self"},
        ]}
        c = sa.compare_with_manual(index, manual)
        self.assertEqual(c["counts"], {"agree": 1, "disagree": 1})


def _pm_atlas_bin():
    for cand in (os.environ.get("PM_ATLAS_BIN"),
                 REPO_ROOT / "rust" / "target" / "release" / ("pm-atlas.exe" if os.name == "nt" else "pm-atlas"),
                 REPO_ROOT / "rust" / "target" / "debug" / ("pm-atlas.exe" if os.name == "nt" else "pm-atlas")):
        if cand and Path(cand).is_file():
            return Path(cand)
    return None


@unittest.skipUnless(_pm_atlas_bin(), "pm-atlas 二进制不可用：真实语料走通需要先构建 pm-atlas")
class TestRealDeclarationWalkthrough(unittest.TestCase):
    def test_k3_extraction_masking_reconstruction_and_controls(self) -> None:
        import subprocess
        import tempfile

        bin_path = _pm_atlas_bin()
        with tempfile.TemporaryDirectory() as td:
            atlas_path, sem_path = Path(td) / "atlas.json", Path(td) / "sem.json"
            root = REPO_ROOT / "kb" / "entries" / "lean_kits.d" / "v4.36.0_mathlib-fc4f59e5"
            subprocess.run([str(bin_path), "index", "--root", f"v4.36.0_mathlib-fc4f59e5={root}",
                            "--out", str(atlas_path), "--semantic-out", str(sem_path)],
                           check=True, capture_output=True)
            atlas = json.loads(atlas_path.read_text(encoding="utf-8"))
            sem = sa.load_semantic_index(sem_path)
        corpus = {"slots": [{"slot_id": "v4.36.0_mathlib-fc4f59e5", "root": "kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5"}]}
        recheck = sa.recheck_from_source(corpus, str(bin_path), REPO_ROOT, atlas, sem)
        g = sa.build_semantic_graph(atlas, sem, source_recheck=recheck)
        rec = next(r for r in sem["records"] if r["qualified_name"] == "Parity725.HeathBrownKit.heath_brown_k3_identity")
        self.assertEqual(rec["status"], "parsed")
        self.assertEqual(rec["relation"], "explicit_implication")
        self.assertEqual([p["name"] for p in rec["premises"]], ["h_lam_zeta", "h_trunc"])
        self.assertIn("lam = D.add", rec["conclusion"]["text"])
        self.assertEqual([l["name"] for l in rec["let_bindings"]], ["t1", "t2", "t3"])
        w = sa.walkthrough_declaration(g, "Parity725.HeathBrownKit.heath_brown_k3_identity")
        self.assertTrue(w["controls_all_as_expected"], [c for c in w["controls"] if not c["as_expected"]])
        self.assertEqual(w["slot_id"], "v4.36.0_mathlib-fc4f59e5")

    def test_committed_report_is_self_consistent(self) -> None:
        rp = REPO_ROOT / "research" / "amplifier" / "semantic" / "report.json"
        if not rp.is_file():
            self.skipTest("report.json not present")
        report = json.loads(rp.read_text(encoding="utf-8"))
        body = {k: v for k, v in report.items() if k != "report_sha256"}
        self.assertEqual(report["report_sha256"], sa.sha256_hex(sa.canonical_json_bytes(body)))
        c = report["counts"]
        self.assertEqual(c["declarations_total"], 50)
        self.assertEqual(c["statement_declarations"], 40)
        self.assertEqual(c["parsed"], 40)
        self.assertEqual(c["relation_explicit_implication"], 19)
        self.assertEqual(c["relation_equivalence"], 1)
        self.assertEqual(c["kernel_correct"], 31)
        self.assertEqual(c["kernel_unavailable"], 9)
        self.assertEqual(c["manual_agree"], 40)
        self.assertIsNone(c["kernel_false_accept"])


if __name__ == "__main__":
    unittest.main()

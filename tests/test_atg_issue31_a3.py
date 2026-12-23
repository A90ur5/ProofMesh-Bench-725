"""Offline #31 fixtures. Atlas responses here are synthetic, never Lean receipts."""

import io
import unittest
from contextlib import redirect_stdout

from research import atg_issue31_a3 as a3


# Independent expected metadata from the pinned raw file. No upstream code vendored.
HIT = {
    "slot_id": "atg-74a700e",
    "qualified_name": "GoldbachATG.alpha_rank_split",
    "rel_path": "GoldbachATG/AlphaLeakage.lean",
    "line_no": 26,
    "kind": "theorem",
    "file_sha256": "9cfbec42066b23bd5d9bfeeec87a32b51ad36b083d10b8c1b499326358100923",
}


def response(*hits):
    return {"total_matched": len(hits), "returned": len(hits), "hits": list(hits)}


class StaticRetrievalTests(unittest.TestCase):
    def test_chinese_alias_and_limits(self):
        output = io.StringIO()
        with redirect_stdout(output):
            a3.main(["半素数泄漏"])
        text = output.getvalue()
        self.assertIn("半素数泄漏 -> GoldbachATG.alpha_rank_split", text)
        self.assertIn("74a700e63781b4368f17f884ac9e849b5e3b043a/GoldbachATG/AlphaLeakage.lean#L26-L28", text)
        self.assertIn("source: not checked | Atlas: not checked | Lean: pending A2", text)
        self.assertIn("A=[2, 3, 5] prime=[3, 5] L=[2]", text)
        self.assertIn('rank missing: ["independent pointwise A >= B > U >= L"]', text)
        self.assertIn('S5 missing: ["ATGMain.S5Input"]', text)

    def test_source_rejects_unpinned_bytes(self):
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            a3.check_source(b"theorem alpha_rank_split")

    def test_exact_hit_among_substrings(self):
        other = dict(HIT, qualified_name="GoldbachATG.alpha_rank_split_extra")
        a3.check_atlas(response(other, HIT))

    def test_wrong_metadata(self):
        for key, wrong in [("slot_id", "other"), ("line_no", 27), ("rel_path", "Other.lean"),
                           ("file_sha256", "0" * 64), ("kind", "axiom"),
                           ("qualified_name", "Other.alpha_rank_split")]:
            with self.subTest(field=key), self.assertRaises(ValueError):
                a3.check_atlas(response(dict(HIT, **{key: wrong})))

    def test_missing_duplicate_or_incomplete_results(self):
        for data in (response(), response(HIT, HIT), dict(response(HIT), total_matched=2),
                     {"hits": [HIT]}, response(None)):
            with self.subTest(data=data), self.assertRaises(ValueError):
                a3.check_atlas(data)


class PremiseTests(unittest.TestCase):
    def test_missing_s5_input(self):
        self.assertEqual(a3.unmet_obligations("s5"), ["ATGMain.S5Input"])

    def test_supplied_s5_input(self):
        self.assertEqual(a3.unmet_obligations("s5", has_s5_input=True), [])

    def test_rank_split_alone_allows_zero_rank(self):
        self.assertEqual(a3.unmet_obligations("rank", has_rank_split=True),
                         ["independent pointwise A >= B > U >= L"])

    def test_rank_split_with_independent_strict_bounds(self):
        self.assertEqual(a3.unmet_obligations("rank", has_rank_split=True,
                                             independent_bounds=(2, 1)), [])

    def test_touching_or_reversed_bounds_leave_a_gap(self):
        for bounds in ((2, 2), (1, 2)):
            with self.subTest(bounds=bounds):
                self.assertEqual(a3.unmet_obligations("rank", has_rank_split=True,
                                                     independent_bounds=bounds),
                                 ["independent pointwise A >= B > U >= L"])

    def test_bounds_do_not_supply_the_split_or_s5_instance(self):
        self.assertEqual(a3.unmet_obligations("rank", independent_bounds=(2, 1)),
                         ["A = R + L"])
        self.assertEqual(a3.unmet_obligations("s5", has_rank_split=True,
                                             independent_bounds=(2, 1)), ["ATGMain.S5Input"])

    def test_invalid_route_or_bounds_cannot_clear_obligations(self):
        with self.assertRaises(ValueError):
            a3.unmet_obligations("unknown")
        with self.assertRaises(ValueError):
            a3.unmet_obligations("rank", has_rank_split=True, independent_bounds=(0, -1))

    def test_cli_empty_lists_still_leave_lean_pending(self):
        output = io.StringIO()
        with redirect_stdout(output):
            a3.main(["--has-s5-input", "--independent-bounds", "2", "1"])
        text = output.getvalue()
        self.assertIn("rank missing: []", text)
        self.assertIn("S5 missing: []", text)
        self.assertIn("Lean: pending A2", text)


class FirstPrimeTests(unittest.TestCase):
    def test_two_factor_orders_one_row(self):
        rows = a3.row_witnesses(1, 2, 8)
        self.assertEqual(rows, {2: [(2, 3), (3, 2)], 3: [(1, 5)], 5: [(1, 3)]})
        self.assertEqual(sum(map(len, rows.values())), 4)
        self.assertEqual(len(rows), 3)

    def test_power_cut_changes_witnesses(self):
        self.assertEqual(a3.row_witnesses(1, 1, 8)[2], [(2, 3)])
        self.assertNotIn(2, a3.row_witnesses(2, 1, 8))

    def test_zero_exponents_and_odd_input(self):
        self.assertEqual(a3.row_witnesses(0, 0, 7),
                         {2: [(1, 5)], 3: [(2, 2)], 5: [(1, 2)]})


if __name__ == "__main__":
    unittest.main()

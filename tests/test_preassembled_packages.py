"""Unit tests for pre-assembled packages under research/preassembled/."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PRE_ROOT = REPO_ROOT / "research" / "preassembled"
sys.path.insert(0, str(PRE_ROOT))
sys.path.insert(0, str(PRE_ROOT / "harman_evo"))
sys.path.insert(0, str(PRE_ROOT / "scale_campaign"))
import harman_evo  # noqa: E402
import plug_into_725  # noqa: E402
import run_scale_campaign  # noqa: E402


class PreassembledPackagesTests(unittest.TestCase):
    def test_harman_evo_deterministic_and_accurate(self) -> None:
        c1 = harman_evo.run_evolution(seed=42, generations=5)
        c2 = harman_evo.run_evolution(seed=42, generations=5)
        self.assertEqual(c1["certificate_sha256"], c2["certificate_sha256"])
        self.assertLess(c1["omega_10_abs_err"], 1e-4)

    def test_verify_packages_passes(self) -> None:
        errs = plug_into_725.verify_packages()
        self.assertEqual(errs, [], "\n".join(errs))

    def test_plug_apply_into_temp_kb_validates_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_kb = Path(td) / "kb"
            shutil.copytree(REPO_ROOT / "kb", tmp_kb)
            rc = plug_into_725.main(["--apply", "--target-kb", str(tmp_kb)])
            self.assertEqual(rc, 0)
            self.assertTrue((tmp_kb / "entries" / "lean_kits.d" / "v4.36.0_mathlib-fc4f59e5" / "vaughan-algebraic.receipt.json").is_file())

    def test_scale_campaign_quick_when_binary_available(self) -> None:
        mc_bin = os.environ.get("PM_MATH_CORE_BIN")
        if not mc_bin or not Path(mc_bin).is_file():
            self.skipTest("PM_MATH_CORE_BIN not set")
        payload, md = run_scale_campaign.run_campaign(mc_bin, quick=True)
        self.assertEqual(payload["mode"], "quick")
        self.assertTrue(all(r["equivalence_verified"] for r in payload["dual_rep_eval"]))
        self.assertIn("N = 10^6", md)


if __name__ == "__main__":
    unittest.main()

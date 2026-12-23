"""Offline regression tests for issue #32, B2 and the one-sided B3 claim."""

import io
import unittest
from contextlib import redirect_stdout
from math import log, sqrt

from research import atg_issue32_b2_b3 as atg


class B2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.samples = atg.b2_samples()

    def test_prime_power_weights_use_the_prime_base(self):
        base = atg.prime_power_bases(49)
        self.assertEqual([base[m] for m in (0, 1, 6, 12, 48)], [0] * 5)
        self.assertEqual([base[m] for m in (2, 43, 8, 27, 49)], [2, 43, 2, 3, 7])

    def test_zero_and_unit_complements(self):
        four, ten = self.samples[:2]
        self.assertEqual(four.rows, [(2, 0, 0)])
        self.assertEqual(ten.rows, [(2, 6, 0), (3, 1, 0)])
        self.assertEqual((four.total, ten.total), (0, 0))

    def test_mod_three_restriction_outside_p_three(self):
        for sample in self.samples:
            for p, m, base in sample.rows:
                if p != 3:
                    self.assertEqual(m % 3, 0)
                    self.assertIn(base, (0, 3))

    def test_peak_terms_and_bound(self):
        peak = next(s for s in self.samples if s.n == 52)
        self.assertEqual(peak.rows, [(2, 48, 0), (3, 43, 43), (5, 27, 3), (7, 3, 3)])
        expected = log(3) * (log(43) + log(5) + log(7))
        self.assertAlmostEqual(peak.total, expected, delta=1e-12)
        self.assertAlmostEqual(peak.bound, log(52) * log(156), delta=1e-12)

    def test_full_range_and_maximum(self):
        self.assertEqual(len(self.samples), 1667)
        self.assertEqual([s.n for s in self.samples], list(range(4, 10_001, 6)))
        self.assertEqual([s.n for s in self.samples if s.total > s.bound + 1e-12], [])
        ratio, n = max((s.total / s.bound, s.n) for s in self.samples)
        self.assertEqual(n, 52)
        self.assertAlmostEqual(ratio, 0.4028449057334495, delta=1e-12)


class B3Tests(unittest.TestCase):
    def test_lower_bound_alone_allows_d_of_order_s(self):
        for n in (4, 52, 10_000, 2**60):
            t, d = atg.b3_counterexample(n)
            scale = sqrt(n) * log(n)
            self.assertLessEqual(t - log(n)**2, d)
            self.assertEqual((t / scale, d / scale), (0, 1))

    def test_omitted_upper_bound_fails(self):
        n = 2**60
        t, d = atg.b3_counterexample(n)
        error = 4 * (2**20 + 2) * log(n)**2  # exact cube root at this n
        self.assertGreater(d, 2*t + error)


class ReportTests(unittest.TestCase):
    def test_summary_and_missing_premises(self):
        with redirect_stdout(io.StringIO()) as captured:
            atg.main()
        report = captured.getvalue()
        self.assertIn("B2 samples=1667 violations=0 max_T_over_B=0.402844906 n=52", report)
        self.assertIn("B3 abstract n=2^60 lower=True upper=False", report)
        self.assertIn("Only D=o(S) => T=o(S) remains. Missing D <= 2T + E.", report)
        self.assertIn("independent coprime mass bound P >= c*S (c > 0)", report)

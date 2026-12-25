"""Exact small checks for the fixed-threshold argument in issue #32 B5."""
from fractions import Fraction as F
from itertools import product
from math import gcd, lcm
import unittest

from research import atg_issue32_sieved_moment as probe


class SievedMomentTests(unittest.TestCase):
    def test_weight_at_three(self):
        g, weights = probe.weights(3)
        self.assertEqual(g, F(5, 2))
        self.assertEqual(weights, {1: 1, 2: F(-4, 5), 3: F(-3, 5)})
        self.assertEqual(probe.weight(1, weights), 1)
        self.assertEqual(probe.weight(6, weights), F(4, 25))

    def test_mobius_inversion_against_period_average(self):
        for z in range(1, 11):
            g, weights = probe.weights(z)
            self.assertEqual(weights[1], 1)
            self.assertLessEqual(max(map(abs, weights.values())), 1)
            period = lcm(*weights)
            total = sum(probe.weight(m, weights) for m in range(1, period + 1))
            self.assertEqual(total / period, 1 / g)
            self.assertGreaterEqual(g, sum(F(1, i) for i in range(1, z + 1)))

    def test_truncated_mean_and_lcm_expansion(self):
        g, weights = probe.weights(11)
        mean = sum(a * b / lcm(h, j) for h, a in weights.items() for j, b in weights.items())
        self.assertEqual(mean, 1 / g)
        self.assertNotIn(4, weights)
        self.assertIn(10, weights)
        self.assertNotIn(14, weights)

    def test_zero_cutoff_rejected(self):
        with self.assertRaises(ValueError):
            probe.weights(0)

    def test_odd_symbol_against_squares(self):
        for p in (3, 5, 7, 11, 13, 17, 19):
            squares = {a * a % p for a in range(1, p)}
            for d in range(1, 40):
                expected = 0 if d % p == 0 else (1 if d % p in squares else -1)
                self.assertEqual(probe.symbol(d, p), expected)

    def test_complete_multiplicativity_including_even_and_repeated_inputs(self):
        for d, m, n in product((1, 2, 3, 5, 6), range(1, 18), range(1, 18)):
            self.assertEqual(probe.symbol(d, m * n), probe.symbol(d, m) * probe.symbol(d, n))
        self.assertEqual(probe.symbol(5, 2), 0)
        self.assertEqual(probe.symbol(5, 25), 0)
        self.assertEqual(probe.symbol(2, 9), 1)

    def test_kernel_restriction_matters(self):
        self.assertEqual(probe.unit_inner(2, 3, 48), 0)
        self.assertEqual(probe.unit_inner(2, 6, 96), 0)
        self.assertEqual(probe.unit_inner(2, 8, 128), 64)  # same squarefree part

    def test_exceptional_term_cancels_only_for_other_character(self):
        # Model a bias with exceptional character 3 on units modulo 48.
        q = 48
        units = [a for a in range(1, q) if gcd(a, q) == 1]
        bias = [1 - F(3, 4) * probe.symbol(3, a) for a in units]
        self.assertEqual(sum(bias), 16)
        self.assertEqual([sum(probe.symbol(d, a) * b for a, b in zip(units, bias, strict=True))
                          for d in (2, 3)], [0, -12])

    def test_common_modulus_requires_restriction_to_units(self):
        self.assertNotEqual(probe.symbol(2, 3), 0)
        self.assertEqual(gcd(3, 48), 3)
        self.assertEqual(probe.unit_inner(2, 2, 48), 16)

    def test_sieve_does_not_change_product_support(self):
        good = probe.weights(3)[1]
        for p, q in product((5, 7, 11), repeat=2):
            self.assertEqual(probe.weight(p * q, good), 1)
        self.assertNotEqual(probe.weight(25, probe.weights(5)[1]), 1)

    def test_diagonal_and_off_diagonal_after_weighting(self):
        weights = probe.weights(3)[1]
        self.assertEqual(probe.gram(2, 3, weights, 0, 48, harmonic=False), 0)
        self.assertGreater(probe.gram(2, 2, weights, 0, 48, harmonic=False), 0)
        for d, e in product((2, 3, 5, 6), repeat=2):
            direct = sum(F(probe.symbol(d, m) * probe.symbol(e, m), m) * probe.weight(m, weights)
                         for m in range(17, 122))
            self.assertEqual(probe.gram(d, e, weights, 16, 121), direct)

    def test_moment_and_bessel_bound(self):
        row = probe.example()
        sums = [sum(F(probe.symbol(d, p), p) for p in (5, 7, 11)) for d in (2, 3, 5, 6)]
        self.assertEqual(row['moment'], sum(s ** 4 for s in sums))
        self.assertEqual(row['norm2'], sum(F(1, p * p) for p in (5, 7, 11))
                         + 4 * (F(1, 35) + F(1, 55) + F(1, 77)))
        self.assertLessEqual(row['norm2'], 2 * (F(1, 5) + F(1, 7) + F(1, 11)) ** 2)
        self.assertLessEqual(row['moment'], row['row_bound'] * row['norm2'])


if __name__ == '__main__':
    unittest.main()

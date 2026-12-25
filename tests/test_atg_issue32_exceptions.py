"""Exact small checks for the joint sieve and the moment argument in #32."""
from fractions import Fraction as F
from math import log
import unittest

from research.atg_issue32_b4 import sieve_sample
from research.atg_issue32_exceptions import (
    block_moment, centered, expansion, independent_moment, log_bound, mixed, short_primes,
)


class SieveExpansionTests(unittest.TestCase):
    def test_true_short_cutoff_uses_integer_roots(self):
        self.assertEqual(short_primes(5**64 - 1), ())
        self.assertEqual(short_primes(5**64 + 1), (5,))
        self.assertEqual(short_primes(7**64 + 85), (5, 7))
        self.assertEqual(short_primes(7**64 + 49), ())  # zero residues never qualify

    def test_logarithmic_cost_for_true_short_set(self):
        for n in (2, 6, 5**64 - 1, 5**64 + 1, 7**64 + 85):
            selected = short_primes(n)
            factor, bound = log_bound(n, selected)
            self.assertGreaterEqual(bound, 3 / 8 * log(n) / 8 * factor)
        self.assertEqual(factor, 3)

    def test_log_bound_equals_signed_expansion(self):
        for n in (7**8 + 85, 35**8 + 1):
            z_log = log(n) / 8
            direct = sum(a * (z_log - log(d)) for d, a in
                         [(1, 1), (5, 1), (7, F(1, 2)), (35, F(1, 2))])
            self.assertAlmostEqual(log_bound(n, (5, 7))[1], direct)

    def test_discarding_log_cost_can_overstate_sieve(self):
        n = 7**8 + 85
        total = sieve_sample(n).total
        factor, bound = log_bound(n, (5, 7))
        self.assertEqual(total, F(21, 4))
        self.assertEqual(expansion(n, (5, 7))[35], 0)
        self.assertLessEqual(bound, total)
        self.assertGreater(factor * log(n) / 8, total)

    def test_double_increment_enters_at_35(self):
        n = 35**8 + 1
        parts = expansion(n, (5, 7))
        self.assertEqual(parts[35], F(35, 48))
        self.assertEqual(parts[1] + parts[5], sieve_sample(n).first_order)  # 7 > sqrt(z)
        self.assertGreater(parts[7], 0)
        self.assertLessEqual(sum(parts.values()), sieve_sample(n).total)

    def test_only_admissible_selected_sets(self):
        for n, primes in [(4, ()), (9, ()), (7**8 + 85, (5, 5)),
                          (35**8 + 1, (25,)), (35**8 + 35, (5,))]:
            with self.subTest(n=n, primes=primes), self.assertRaises(ValueError):
                expansion(n, primes)
        with self.assertRaises(ValueError):
            expansion(7**64 + 85, (5, 7))  # never enumerate the large sieve


class BlockMomentTests(unittest.TestCase):
    def test_zero_residues_are_not_squares_in_the_indicator(self):
        for q in (5, 7):
            roots = {x * x % q for x in range(1, q)}
            for n in range(q):
                self.assertEqual(centered(n, q), int(n in roots) - F(q - 1, 2 * q))

    def test_singletons_cancel_only_on_full_periods(self):
        for a, remaining in [(0, F(1, 210)), (2, F(-2, 315))]:
            self.assertEqual(mixed(a, 35, 1, 1), 0)
            self.assertEqual(mixed(a, 36, 1, 1), remaining)
            self.assertEqual(mixed(a, 35, 1, 5), 0)

    def test_two_odd_multiplicities_can_survive(self):
        for a in (0, 2):
            self.assertEqual(mixed(a, 35, 3, 3), F(72, 42875))

    def test_binomial_moments_and_partial_period_bound(self):
        for a in (0, 2):
            for order in (2, 4, 6):
                exact = independent_moment(order)
                self.assertEqual(block_moment(a, 35, order), exact)
                self.assertLessEqual(block_moment(a, 36, order), exact + F(1, 36))

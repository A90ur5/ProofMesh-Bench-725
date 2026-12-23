"""Public B4 regressions. All expected sums use exact rational arithmetic."""

import unittest
from fractions import Fraction
from math import gcd

from research.atg_issue32_b4 import forbidden_count, sieve_sample


class JointSieveTests(unittest.TestCase):
    def test_local_counts_against_all_residues(self):
        for q in (2, 3, 5, 7, 11, 13, 17, 19, 23):
            for n in range(q):
                count = sum(x * (n - x * x) % q == 0 for x in range(q))
                self.assertEqual(forbidden_count(n, q), count, (n, q))

    def test_full_obstruction_only_when_prime_is_in_sieve(self):
        self.assertEqual(sieve_sample(4).total, 1)  # z < 2
        self.assertEqual(sieve_sample(3**8 - 5).cutoff, 2)  # n = 4 mod 6, z < 3
        with self.assertRaisesRegex(ValueError, 'q=2'):
            sieve_sample(3**8)
        with self.assertRaisesRegex(ValueError, 'q=3'):
            sieve_sample(4**8)

    def test_product_contains_terms_beyond_cutoff(self):
        row = sieve_sample(6**8)
        self.assertEqual(row.first_order, Fraction(13, 4))
        self.assertEqual(row.total, Fraction(9, 2))
        self.assertEqual(row.product, Fraction(15, 2))
        self.assertGreater(row.product, row.total)

    def test_exact_sixteenth_root_and_coprimality(self):
        before = sieve_sample(25**8 - 1)
        after = sieve_sample(25**8 + 1)
        self.assertEqual((before.cutoff, before.selected), (24, ()))
        self.assertEqual((after.cutoff, after.selected), (25, (5,)))
        self.assertEqual(before.base, after.base)  # 25 is not squarefree
        self.assertEqual(after.base, Fraction(35549, 7920))
        self.assertEqual(after.first_order - after.base, Fraction(25, 8))
        self.assertEqual(after.total, Fraction(4481, 560))

    def test_two_increments_on_overlapping_support(self):
        row = sieve_sample(49**8 + 23)
        self.assertEqual(row.selected, (5, 7))
        self.assertEqual(row.first_order - row.base, Fraction(95, 24) + Fraction(91, 48))
        self.assertEqual(row.total, Fraction(28837831, 2202480))
        self.assertLess(row.first_order, row.total)

    def test_truncated_sum_by_direct_composite_residues(self):
        # For squarefree d, h(d) is the number of roots mod d divided
        # by the number of classes avoiding every local root (CRT).
        for n in (6**8, 25**8 - 1, 25**8 + 1, 49**8 + 23):
            row = sieve_sample(n)
            direct = Fraction(0)
            for d in range(1, row.cutoff + 1):
                if any(d % (k * k) == 0 for k in range(2, d + 1)):
                    continue
                divisors = [gcd(x * (n - x * x), d) for x in range(d)]
                direct += Fraction(divisors.count(d), divisors.count(1))
            self.assertEqual(row.total, direct)
            self.assertLessEqual(row.base, row.first_order)
            self.assertLessEqual(row.first_order, direct)
            self.assertLessEqual(direct, row.product)

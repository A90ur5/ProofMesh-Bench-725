"""Small, exact checks for the two B5 reductions. No asymptotic tests."""

import unittest
from collections import Counter
from fractions import Fraction
from itertools import combinations, product
from math import factorial, prod

from research.atg_issue32_kernels import (
    character, cutoff, multiplier, period_inner, prime_sum, split_primes,
)


class KernelTests(unittest.TestCase):
    def test_real_cutoff_around_sixteenth_powers(self):
        for q in (5, 7, 11, 97, 1009):
            self.assertEqual(cutoff(q**16 - 1), q - 1)
            self.assertEqual(cutoff(q**16), q)
            self.assertEqual(cutoff(q**16 + 1), q)

    def test_split_against_nonzero_square_residues(self):
        primes = (5, 7, 11, 13, 17, 19, 23, 29, 31)
        squares = {q: {i * i % q for i in range(1, q)} for q in primes}
        for n in range(1, 201):
            expected = tuple(q for q in primes if n % q in squares[q])
            self.assertEqual(split_primes(n, 35), expected, n)

    def test_multiplier_deletes_each_divisor_only_once(self):
        for d in (1, 2, 5, 6, 14, 35):
            for r in (1, 2, 3, 5, 25, 35, 5**3 * 7**2 * 11):
                kept = tuple(q for q in split_primes(d, 37) if r % q)
                self.assertEqual(split_primes(d * r**2, 37), kept, (d, r))

    def test_using_the_kernel_alone_overcounts_at_the_actual_cutoff(self):
        for d, a, n in ((6, 0, 362387865600), (14, 2, 375809638400)):
            r = multiplier(d, a, 5**16, 5)
            self.assertEqual(d * r**2, n)
            self.assertEqual((n % 6, cutoff(n)), (a, 5))
            self.assertEqual(prime_sum(d, 5), Fraction(1, 5))
            self.assertEqual(prime_sum(n, 5), 0)

    def test_first_doubling_and_omitted_primes(self):
        for d, a in ((1, 0), (5, 2), (6, 0), (14, 2)):
            x = 19**16
            r = multiplier(d, a, x, 7)
            n = d * r**2
            self.assertEqual(n % 6, a)
            self.assertLessEqual(x, n)
            self.assertLess(n, 4 * x)
            self.assertEqual(split_primes(n, cutoff(n)),
                             tuple(q for q in split_primes(d, cutoff(n)) if q > 7))

    def test_large_initial_product_is_not_reduced(self):
        r = multiplier(1, 0, 10, 7)
        self.assertEqual(r, 6 * 5 * 7)
        self.assertGreater(r**2, 4 * 10)

    def test_invalid_kernels_classes_and_ranges(self):
        for args in ((4, 0, 10, 5), (0, 0, 10, 5), (11, 2, 10, 5),
                     (1, 2, 10, 5), (3, 2, 10, 5), (5, 4, 10, 5), (2, 2, 10, -1)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                multiplier(*args)

    def test_orthogonality_including_a_difference_at_two_only(self):
        for d, e in combinations((1, 2, 3, 5, 6, 10, 15, 30), 2):
            self.assertEqual(period_inner(d, e), 0, (d, e))
        self.assertEqual(period_inner(5, 5), 16)  # odd and coprime to 5 mod 40

    def test_identical_squarefree_parts_do_not_cancel(self):
        self.assertEqual(period_inner(1, 4), 16)

    def test_product_grouping_keeps_multiplicity(self):
        primes = (5, 7, 11)
        k = 3
        counts = Counter(prod(row) for row in product(primes, repeat=k))
        self.assertEqual([counts[m] for m in (125, 175, 385)], [1, 3, 6])
        for d in (1, 2, 5, 10, 21):
            block = sum(Fraction(character(d, q), q) for q in primes)
            grouped = sum(Fraction(c * character(d, m), m) for m, c in counts.items())
            self.assertEqual(block**k, grouped)
        norm = sum(Fraction(c, m)**2 for m, c in counts.items())
        self.assertLess(norm, factorial(k) * sum(Fraction(1, q**2) for q in primes)**k)

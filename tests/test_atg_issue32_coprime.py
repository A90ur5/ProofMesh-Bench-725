"""Public finite checks for the ordered coprime convention in #32 B3."""
import math
import unittest

from research import atg_issue32_coprime as cp


class CoprimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.powers = cp.power_table(256)

    def test_support_and_exponents(self):
        self.assertEqual(self.powers[27], (3, 3))
        self.assertEqual(self.powers[16], (2, 4))
        self.assertEqual(self.powers[251], (251, 1))
        for value in (0, 1, 12, 36, 225):
            self.assertNotIn(value, self.powers)

    def test_zero_complement_and_prime_diagonal(self):
        row = cp.counts(4, self.powers)
        self.assertEqual(row.t, {})
        self.assertEqual(row.p_all, {(2, 2): 1})
        self.assertEqual(row.d_all, {})
        self.assertEqual(row.p_cp, {})
        self.assertEqual(cp.counts(10, self.powers).t, {})

    def test_two_distinct_bases_lost_at_six(self):
        # 2+4, 4+2 and 3+3 are all removed, only the first two are defects.
        total, defect, square = cp.omitted(6, self.powers)
        self.assertEqual(total, {(2, 2): 2, (3, 3): 1})
        self.assertEqual(defect, {(2, 2): 2})
        self.assertEqual(square, {(2, 2): 1})

    def test_power_of_two_diagonal_once(self):
        self.assertEqual(cp.counts(8, self.powers).d_all, {(2, 2): 1})
        for loss in cp.omitted(8, self.powers):
            self.assertEqual(loss, {(2, 2): 1})

    def test_square_disappears_under_coprimality(self):
        row = cp.counts(18, self.powers)
        self.assertEqual(row.d_all, {(2, 2): 2, (3, 3): 1})
        self.assertEqual(row.d_cp, {})
        self.assertEqual(row.t, {(3, 3): 1})
        self.assertEqual(row.a, {})

    def test_opposite_squares_counted_once_per_order(self):
        row = cp.counts(34, self.powers)
        self.assertEqual(row.d_all, {(2, 2): 2, (3, 7): 2, (3, 5): 2})
        self.assertEqual(row.d_cp, {(3, 7): 2, (3, 5): 2})
        self.assertEqual(row.a, {(3, 5): 2})
        self.assertEqual(row.b, {(3, 7): 1})
        self.assertEqual(row.overlap, {(3, 5): 2})
        self.assertAlmostEqual(cp.weight(row.d_cp), 2 * math.log(3) * math.log(35))

    def test_fourth_power_is_not_a_prime_square(self):
        # 16+3 and 8+11 contribute to B. The square root of 16 is composite.
        row = cp.counts(19, self.powers)
        self.assertEqual(row.t, {})
        self.assertEqual(row.b, {(2, 3): 1, (2, 11): 1})
        self.assertEqual(row.d_cp, {(2, 3): 2, (2, 11): 2})

    def test_mixed_powers_overlap(self):
        # 8+9 and 9+8 both survive. One left endpoint is a prime square.
        row = cp.counts(17, self.powers)
        self.assertEqual(row.overlap, {(2, 3): 2})
        self.assertEqual(row.a[(2, 3)], 1)
        self.assertEqual(row.b[(2, 3)], 1)

    def test_reject_double_counted_overlap(self):
        row = cp.counts(34, self.powers)
        row.overlap.clear()
        with self.assertRaises(ArithmeticError):
            cp.check(34, self.powers, row)

    def test_abstract_loss_of_lower_bound(self):
        kept, removed, t_ratio, d_ratio = cp.without_lower_bound(64)
        self.assertTrue(kept)
        self.assertFalse(removed)
        self.assertEqual((t_ratio, d_ratio), (1, 0))

    def test_consecutive_integers_including_odd_and_endpoints(self):
        # Independent oracle: trial division and direct evaluation of the square shifts.
        def base(x):
            if x < 2:
                return 0
            p = next(k for k in range(2, x + 1) if x % k == 0)
            while x % p == 0:
                x //= p
            return p if x == 1 else 0

        for n in range(2, 257):
            with self.subTest(n=n):
                row = cp.counts(n, self.powers)
                cp.check(n, self.powers, row)
                expected = sum(math.log(p) * math.log(q)
                               for p in range(2, math.isqrt(n) + 1)
                               if base(p) == p and (q := base(n - p * p)))
                self.assertAlmostEqual(cp.weight(row.t), expected, places=12)

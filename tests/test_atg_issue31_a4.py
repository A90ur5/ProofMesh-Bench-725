"""Small public counterexamples to reading off global counts from slice metrics."""

import unittest
from math import log

from research.atg_issue31_a4 import first_coordinates, reflection
from research.front2.tensor_sandbox import run_tensor_sandbox


class ReflectionComparisonTests(unittest.TestCase):
    def test_rows_against_prime_product_witnesses(self):
        # Enumerate both orders directly, independently of the least-factor shortcut.
        for n, counts in [(136, (10, 15)), (138, (16, 13))]:
            primes = {x for x in range(2, n + 1) if all(x % d for d in range(2, x))}
            pairs = {p for p in primes if n - p in primes}
            leak = {n - r * q for r in primes for q in primes if r <= q**2} & primes
            self.assertEqual(first_coordinates(n), (pairs, leak))
            self.assertEqual((len(pairs), len(leak)), counts)
            self.assertTrue(pairs.isdisjoint(leak))

    def test_single_nonzero_entry_moves(self):
        for n, scale, column in [(136, 1, 2), (138, 1, 4), (136, 2, 1), (138, 2, 2)]:
            matrix, _ = reflection(n, scale)
            support = [(i, j) for i, row in enumerate(matrix, 1)
                       for j, value in enumerate(row, 1) if value]
            self.assertEqual(support, [(4, column)])
            self.assertAlmostEqual(matrix[3][column - 1], log(37) * log(97))

    def test_collision_is_visible_in_sandbox_report(self):
        report = run_tensor_sandbox(dict(n_values=[136, 138], window=4, rough_z1=5,
                                         rough_z2=7, primes=[2], exponents=[1], shift_h=1))
        reference = report['scales'][0]['unscaled_reflection']['lambda_true']
        self.assertEqual(reference['normalized_stable_rank'], 0.25)
        self.assertEqual(reference['normalized_algebraic_rank'], 0.25)
        self.assertEqual(reference['total_mass'], 16.518906)
        for row in report['scales']:
            self.assertEqual(row['unscaled_reflection']['lambda_true'], reference)
            for scale in (1, 2):
                self.assertEqual(reflection(row['n'], scale)[1], reference)
            gap = row['local_scaling_gaps'][0]['reflection_local_gap']['lambda_true']
            self.assertEqual(gap, 0.0)

    def test_positive_entry_can_start_at_a_composite(self):
        matrix, _ = reflection(130, 1)
        self.assertAlmostEqual(matrix[0][0], log(2) * log(97))  # 32 = 2**5
        pairs, leak = first_coordinates(130)
        self.assertNotIn(32, pairs | leak)

"""Independent membership and ablation checks for the n=146 finite case."""
import json
import unittest
from collections import Counter
from itertools import combinations
from unittest.mock import patch

from research.swarm import divisor_observations as case
from research.swarm.swarm_cli import canonical_bytes, sha256_hex


def sieve():
    primes = set(range(2, 147))
    for p in range(2, 13):
        primes.difference_update(range(p * p, 147, p))
    return primes


class DivisorObservationsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = case.run()
        cls.primes = sieve()
        cls.points = sorted(146 - p for p in cls.primes if 14 < p < 132)

    def test_domain_and_target(self):
        self.assertEqual(len(self.points), 26)
        self.assertEqual(self.points, self.report['model']['points'])
        self.assertEqual([int(m in self.primes) for m in self.points], self.report['model']['target'])
        self.assertIn(73, self.points)
        self.assertNotIn(25, self.points)  # 146 - 25 = 121
        self.assertEqual(max(self.points), 129)

    def test_four_collisions(self):
        rows = self.report['collisions']
        self.assertEqual(len(rows), 4)
        for row in rows:
            left, right = row['left'], row['right']
            for group, count in ((left, 0), (right, 1)):
                self.assertEqual(len(group), len(set(group)))
                self.assertLessEqual(set(group), set(self.points))
                self.assertEqual(len(self.primes.intersection(group)), count)
            def counts(group):
                return Counter(d for m in group for d in range(1, m + 1) if m % d == 0)
            a, b = counts(left), counts(right)
            self.assertEqual([d for d in range(1, 147) if a[d] != b[d]], row['distinguish'])
            self.assertGreater(min(row['distinguish']), 14)

    def test_malformed_selection_rejected(self):
        for bad in ((15, 15), (25, 49), (15.0, 49)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                case.collision(bad, (67, 105))

    def test_reversed_or_distinguishable_witness_rejected(self):
        for left, right in (((15, 37), (57, 85)), ((15, 49), (15, 37))):
            with self.assertRaises(ValueError):
                case.collision(left, right)

    def test_local_fiber(self):
        pairs = list(combinations(self.points, 2))
        self.assertEqual(len(pairs), 325)
        fiber = [pair for pair in pairs if Counter(d for m in pair for d in range(1, 15)
                                                 if m % d == 0) == {1: 2, 3: 1, 5: 1}]
        self.assertEqual(Counter(len(self.primes.intersection(pair)) for pair in fiber), {0: 10, 1: 18})
        for pair in fiber:
            self.assertEqual(len(self.primes.intersection(pair)), sum(m % 15 == 0 for m in pair))
        self.assertEqual(self.report['local']['histogram'], [10, 18, 0])

    def test_one_observation_after_seeing_the_base_still_fails(self):
        triple = self.report['same_base']
        groups = triple['groups']
        self.assertEqual([len(self.primes.intersection(group)) for group in groups], [0, 1, 2])
        self.assertEqual(len({tuple(sum(m % d == 0 for m in group) for d in range(1, 15))
                              for group in groups}), 1)
        for d in range(15, 130):
            self.assertLess(len({sum(m % d == 0 for m in group) for group in groups}), 3)

    def test_minimum_nonadaptive_observations(self):
        self.assertEqual(self.report['minimum_pairs'], [[15, 21], [15, 49]])
        differences = [set(row['distinguish']) for row in self.report['collisions']]
        self.assertEqual(differences[0] & differences[1], {15})
        self.assertFalse(differences[2] & (differences[0] | differences[1]))
        self.assertEqual(differences[2] & differences[3], {21, 49})

    def test_both_formulas_on_each_point(self):
        formulas = [s for s in self.report['steps'] if 'coefficients' in s]
        self.assertEqual([s['added'] for s in formulas], [[15, 21], [15, 49]])
        for step in formulas:
            for m in self.points:
                prediction = sum(c for d, c in step['coefficients'] if m % d == 0)
                self.assertEqual(prediction, int(m in self.primes))

    def test_ablation_and_unhelpful_second_count(self):
        steps = self.report['steps']
        self.assertEqual([s['added'] for s in steps],
                         [[], [15], [15, 21], [21], [15], [15, 49], [49], [15], [15, 35]])
        for step in steps:
            self.assertTrue(step['check']['verified'])
            if 'collision' in step:
                row = self.report['collisions'][step['collision']]
                self.assertFalse(set(step['added']).intersection(row['distinguish']))
                self.assertEqual(step['check']['certificate_kind'], 'dual_barrier')
            else:
                self.assertEqual(step['check']['certificate_kind'], 'primal_witness')
        self.assertEqual(steps[1]['collision'], 2)
        self.assertEqual(steps[-1]['collision'], 3)

    def test_ablation_parents(self):
        steps = self.report['steps']
        for step, parent in zip(steps, [None, 0, 1, 2, 2, 1, 5, 5, 1], strict=True):
            self.assertEqual(step['parent'], None if parent is None else steps[parent]['version'])
        self.assertEqual(steps[1]['problem'], steps[4]['problem'])
        self.assertNotEqual(steps[1]['version'], steps[4]['version'])

    def test_corrupted_recovery_cannot_pass(self):
        with patch.dict(case.FORMULAS, {(15, 21): {1: 1, 15: 1, 21: 1}}):
            with self.assertRaises(ValueError):
                case.run()

    def test_failed_verification_aborts_replay(self):
        with patch.object(case.engine, 'verify_barrier_certificate',
                          return_value={'verified': False, 'errors': ['rejected']}):
            with self.assertRaises(ValueError):
                case.run()

    def test_reproducible_json(self):
        output = json.loads(json.dumps(case.run()))
        self.assertEqual(self.report, output)
        receipt = output.pop('receipt_sha256')
        self.assertEqual(receipt, sha256_hex(canonical_bytes(output)))


if __name__ == '__main__':
    unittest.main()

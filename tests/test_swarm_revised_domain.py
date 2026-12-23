"""Public F3/F4 regression for the finite pair count in case_pack_b1_b2."""

import unittest
from itertools import combinations_with_replacement
from math import isqrt
from pathlib import Path

from research.swarm import swarm_cli

PACK = Path(__file__).resolve().parents[1] / 'research/swarm/examples/case_pack_b1_b2'
LIMIT = 10_000
FAILURES = {40: 3, 44: 3, 52: 3, 56: 3, 62: 3, 68: 2, 98: 3, 128: 3}


def pair_counts():
    # Independent of the checker's per-witness trial division. Keep p == q once.
    prime = [False, False] + [True] * (LIMIT - 1)
    for p in range(2, isqrt(LIMIT) + 1):
        if prime[p]:
            for m in range(p * p, LIMIT + 1, p):
                prime[m] = False
    primes = [p for p in range(2, LIMIT + 1) if prime[p]]
    counts = [0] * (LIMIT + 1)
    for p, q in combinations_with_replacement(primes, 2):
        if p + q <= LIMIT:
            counts[p + q] += 1
    return counts


class RevisedDomainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.counts = pair_counts()
        cls.v1 = swarm_cli.load_json_bounded(PACK / 'candidate_v1.json')
        cls.revised = swarm_cli.load_json_bounded(PACK / 'candidate_v2_revised.json')
        cls.ablated = swarm_cli.load_json_bounded(PACK / 'candidate_v2_ablation.json')
        parent = swarm_cli.freeze_candidate(cls.v1)['candidate_digest']
        cls.revised['parent_digest'] = cls.ablated['parent_digest'] = parent
        replay = swarm_cli.replay_case_pack(PACK)
        cls.digests = {step['candidate_id']: step['candidate_digest']
                       for step in replay['steps'] if step.get('witness_n') == 12}

    def check_point(self, candidate, n, expected):
        result = swarm_cli.check_witness(candidate, {'n': n})
        self.assertEqual(result['candidate_digest'], self.digests[candidate['id']])
        self.assertEqual(result['witness_n'], n)
        if expected is None:
            self.assertEqual(result['verdict'], 'inapplicable')
            self.assertNotIn('observed', result)
            return
        self.assertEqual(self.counts[n], expected)
        self.assertEqual(result['observed'], expected)
        self.assertEqual(result['expected_bound'], 4)
        verdict = 'strict_counterexample' if expected < 4 else 'no_counterexample_found'
        self.assertEqual(result['verdict'], verdict)

    def test_revised_domain_has_eight_counterexamples(self):
        self.assertEqual(self.revised['parameter_domain'], {'lower': 40, 'upper': LIMIT})
        self.assertEqual(self.revised['n0'], 40)
        domain = range(40, LIMIT + 1, 2)
        self.assertEqual({n: self.counts[n] for n in domain if self.counts[n] < 4}, FAILURES)
        for n, count in FAILURES.items():
            with self.subTest(n=n):
                self.check_point(self.revised, n, count)

    def test_endpoints_and_parity(self):
        for n, count in [(38, None), (40, 3), (41, None), (LIMIT, 127), (LIMIT + 2, None)]:
            with self.subTest(n=n):
                self.check_point(self.revised, n, count)

    def test_equality_with_and_without_a_diagonal_pair(self):
        self.check_point(self.revised, 42, 4)  # 5+37, 11+31, 13+29, 19+23
        self.check_point(self.revised, 46, 4)  # 3+43, 5+41, 17+29, 23+23

    def test_ablation_restores_excluded_failures_and_keeps_shared_ones(self):
        for candidate in (self.v1, self.ablated):
            self.assertEqual(candidate['parameter_domain'], {'lower': 10, 'upper': LIMIT})
            self.assertEqual(candidate['n0'], 10)
        below = range(10, 40, 2)
        excluded = [n for n in below if self.counts[n] < 4]
        self.assertEqual(excluded, [10, 12, 14, 16, 18, 20, 22, 24, 26, 28, 30, 32, 38])
        for n in below:
            with self.subTest(n=n):
                self.check_point(self.revised, n, None)
                self.check_point(self.v1, n, self.counts[n])
                self.check_point(self.ablated, n, self.counts[n])
        for n, count in FAILURES.items():
            with self.subTest(n=n):
                self.check_point(self.v1, n, count)
                self.check_point(self.ablated, n, count)

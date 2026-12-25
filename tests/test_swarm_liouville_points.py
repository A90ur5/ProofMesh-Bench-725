"""Public #11 F3 rounding examples. The historical checker may later improve."""
import json
import unittest
from unittest.mock import patch

from research.swarm import liouville_points as points, swarm_cli


class LiouvillePointsTests(unittest.TestCase):
    def test_divisor_recurrence_matches_direct_sums(self):
        totals = points.partial_sums(95)
        self.assertEqual(totals[:2], [0, 1])
        for n in range(1, 96):
            self.assertEqual(totals[n], swarm_cli._liouville_partial_sum(n), n)

    def test_nine_exact_violation_for_both_coefficient_readings(self):
        row = points.replay(9, '0.3333333333333333')
        self.assertEqual(row['sum'], -1)
        self.assertEqual(row['decimal_gap'], 19999999999999999)
        self.assertEqual(row['stored_gap'], 36028797018963967)
        self.assertEqual(row['point'], 'violated')
        self.assertEqual(row['original']['observed'], 1)

    def test_ninety_five_exact_slack_for_both_readings(self):
        row = points.replay(95, '0.10259783520851541')
        self.assertEqual(row['sum'], -1)
        self.assertEqual(row['decimal_gap'], -88565707397094695)
        self.assertEqual(row['stored_gap'], -208855473142341359)
        self.assertEqual(row['point'], 'satisfied')
        self.assertEqual(row['original']['observed'], 1)

    def test_historical_labels_do_not_override_exact_comparison(self):
        for n, text, label, finding in (
            (9, '0.3333333333333333', 'no_counterexample_found', 'missed_violation'),
            (95, '0.10259783520851541', 'strict_counterexample', 'false_alarm'),
        ):
            with self.subTest(n=n):
                original = dict(points.replay(n, text)['original'], verdict=label)
                with patch.object(swarm_cli, 'check_witness', return_value=original):
                    row = points.replay(n, text)
                self.assertEqual(row['original'], original)
                self.assertEqual(row['comparison'], finding)

    def test_equality_and_strict_controls(self):
        for text, point in [('0.125', 'violated'), ('0.25', 'satisfied'), ('0.5', 'satisfied')]:
            row = points.replay(64, text)
            self.assertEqual(row['sum'], -2)
            self.assertEqual(row['point'], point)
            self.assertEqual(row['comparison'], 'agrees')
            self.assertEqual(row['decimal_gap'] == row['stored_gap'] == 0, text == '0.25')

    def test_unspecified_threshold_never_refuted_by_one_point(self):
        for kind in ('effective_unspecified', 'ineffective'):
            row = points.replay(64, '0.125', kind)
            self.assertEqual(row['point'], 'violated')
            self.assertEqual(row['original']['verdict'], 'warning')
            self.assertEqual(row['comparison'], 'finite_only')

    def test_same_float_different_decimal_claim_is_unresolved(self):
        a = points.replay(9, '0.3333333333333333')
        b = points.replay(9, '0.33333333333333334')
        self.assertEqual(a['original']['candidate_digest'], b['original']['candidate_digest'])
        self.assertEqual(a['stored_gap'], b['stored_gap'])
        self.assertLess(b['decimal_gap'], 0)
        self.assertEqual(b['point'], 'ambiguous')
        self.assertEqual(b['comparison'], 'check_coefficient')

    def test_rejects_out_of_scope_inputs_before_replay(self):
        for n, text in [(1, '0'), (96, '1'), (True, '1'), (9, '-1'), (9, 'nan'), (9, '1/3')]:
            with self.subTest(n=n, text=text), self.assertRaises(ValueError):
                points.replay(n, text)

    def test_replay_is_deterministic_and_bound_to_actual_checker(self):
        result = points.report()
        self.assertEqual(json.loads(json.dumps(result)), points.report())
        self.assertEqual(len(result['rows']), 8)
        self.assertEqual(result['rows_sha256'], swarm_cli.sha256_hex(
            swarm_cli.canonical_bytes(result['rows'])))
        self.assertEqual(len(result['checker_sha256']), 64)
        for row in result['rows']:
            self.assertEqual(row['original'], swarm_cli.check_witness(
                row['candidate'], {'n': row['n']}))

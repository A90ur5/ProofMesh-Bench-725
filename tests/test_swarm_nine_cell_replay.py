"""Public F3/F4 regression using the existing Front II exact checker."""
from fractions import Fraction as F
from unittest.mock import patch
import unittest

from research.front2 import cegis_barrier as engine
from research.swarm import nine_cell_replay as replay
from research.swarm.swarm_cli import canonical_bytes, sha256_hex


class NineCellTests(unittest.TestCase):
    def test_origin_and_change_are_screened(self):
        report = replay.run()
        original = engine.run_cegis_analysis(engine.built_in_preset('selberg_9cell'))
        self.assertEqual(report['origin']['result_sha256'], original['result_sha256'])
        self.assertEqual(report['origin']['closure'], 'barrier_broken_by_admissible')
        self.assertEqual(report['origin']['admitted'], ['cand-bilinear-typeII-vaughan'])
        self.assertEqual(report['scope'], 'finite_rational_profiles_only')

    def test_only_one_column_changes_and_removing_it_restores_the_problem(self):
        base, added, removed = replay.run()['steps']
        self.assertEqual(added['problem']['columns'][:-1], base['problem']['columns'])
        self.assertEqual(added['problem']['target'], base['problem']['target'])
        self.assertEqual(removed['problem'], base['problem'])
        self.assertEqual(removed['problem_sha256'], base['problem_sha256'])
        self.assertNotEqual(removed['version_sha256'], base['version_sha256'])
        self.assertIsNone(base['parent'])
        self.assertEqual(added['parent'], base['version_sha256'])
        self.assertEqual(removed['parent'], added['version_sha256'])

    def test_old_witness_fails_only_on_the_new_column(self):
        steps = replay.run()['steps']
        self.assertEqual([s['old_dual']['verified'] for s in steps], [True, False, True])
        self.assertIn('a[8]', steps[1]['old_dual']['errors'][0])
        self.assertEqual(len(steps[1]['old_dual']['errors']), 1)

    def test_signed_solution_does_not_qualify_for_cone(self):
        step = replay.run()['steps'][1]
        self.assertTrue(step['signed']['verified'])
        self.assertFalse(step['signed_as_cone']['verified'])
        self.assertEqual(len(step['signed_as_cone']['errors']), 1)
        self.assertIn('x[7]', step['signed_as_cone']['errors'][0])
        self.assertTrue(step['cone_dual']['verified'])
        self.assertEqual([F(x) for x in step['coefficients']], [1]*7 + [F(-1, 2), F(1, 2)])

    def test_exact_deficit_by_independent_dot_products(self):
        step = replay.run()['steps'][1]
        separator = list(map(F, step['cone_separator']))

        def pair(values):
            return sum(a * F(b) for a, b in zip(separator, values, strict=True))

        self.assertEqual(pair(step['problem']['target']), 1)
        self.assertEqual([pair(row['profile']) for row in step['problem']['columns']],
                         [0]*7 + [-2, 0])
        self.assertEqual(F(step['coefficients'][7]) * -2, 1)

    def test_solver_reproduces_both_modes_in_all_three_versions(self):
        for i, step in enumerate(replay.run()['steps']):
            for mode in ('equality', 'cone'):
                checked = engine.run_cegis_analysis(dict(mode=mode, target=step['problem']['target'],
                                                         dictionary=step['problem']['columns']))
                expected = 'barrier_broken' if i == 1 and mode == 'equality' else 'barrier_found'
                self.assertEqual(checked['initial_barrier']['status'], expected)
                self.assertTrue(checked['initial_barrier']['verification']['verified'])

    def test_distance_to_cone_has_matching_lower_bound_and_witness(self):
        step = replay.run()['steps'][1]
        y = list(map(F, step['cone_separator']))
        lower = 1 / sum(map(abs, y))  # y.b = 1, y.z <= 0
        approx = step['nearest']
        self.assertTrue(approx['verification']['verified'])
        self.assertEqual(lower, F(1, 3))
        self.assertEqual(F(approx['max_error']), lower)
        self.assertEqual(max(abs(F(z) - b) for z, b in zip(
            approx['profile'], step['problem']['target'], strict=True)), lower)

    def test_rejected_gadget_would_change_the_cone_answer(self):
        spec = engine.built_in_preset('selberg_9cell')
        rejected = next(c for c in spec['candidates'] if c['id'] == 'cand-goodhart-monster')
        step = replay.run()['steps'][1]
        self.assertNotIn(rejected['id'], [c['id'] for c in step['problem']['columns']])
        # In the counterfactual dictionary replace Type II with the rejected unit e8.
        alt = spec['dictionary'] + [rejected]
        checked = engine.verify_barrier_certificate(
            [list(map(F, c['profile'])) for c in alt], list(map(F, spec['target'])),
            None, [F(1)] * 7 + [F(0), F(1)], 'cone')
        self.assertTrue(checked['verified'])

    def test_coordinatewise_domination_is_weaker_than_equality(self):
        problem = replay.run()['steps'][1]['problem']
        columns = problem['columns']
        # Unit columns + S + T, skipping C.
        z = [sum(c['profile'][i] for c in columns if c['id'] != 'sym_parity_cancel')
             for i in range(9)]
        self.assertEqual(z, [1, 1, 1, 1, 2, 1, 1, 1, 1])
        self.assertTrue(all(a >= b for a, b in zip(z, problem['target'], strict=True)))
        self.assertNotEqual(z, problem['target'])

    def test_zero_budget_does_not_run_screening(self):
        with patch.object(engine, 'run_cegis_analysis') as screening:
            self.assertIsNone(replay.run(budget=0)['origin'])
            screening.assert_not_called()

    def test_preset_drift_stops_replay(self):
        spec = engine.built_in_preset('selberg_9cell')
        spec['dictionary'][1]['id'] += '-changed'
        with patch.object(engine, 'built_in_preset', return_value=spec), self.assertRaises(ValueError):
            replay.run()

    def test_budget_stops_before_unfunded_steps(self):
        for budget in range(4):
            report = replay.run(budget=budget)
            self.assertEqual(len(report['steps']), budget)
            self.assertEqual(report['stop'], 'ablation_complete' if budget == 3 else 'budget_exhausted')
        for invalid in (-1, True, 1.0, 4):
            with self.assertRaises(ValueError):
                replay.run(budget=invalid)

    def test_no_substitution_for_a_filtered_candidate(self):
        spec = engine.built_in_preset('selberg_9cell')
        spec['candidates'][-1]['uses_bookkeeping_projection_only'] = True
        with patch.object(engine, 'built_in_preset', return_value=spec), self.assertRaises(ValueError):
            replay.run()

    def test_failed_signed_reconstruction_cannot_report_completion(self):
        compare = replay._compare_domains

        def corrupt(columns, target):
            result = compare(columns, target)
            result['signed']['verified'] = False
            return result

        with patch.object(replay, '_compare_domains', side_effect=corrupt), self.assertRaises(ValueError):
            replay.run()

    def test_repeated_receipt_has_independently_recomputable_hash(self):
        report = replay.run()
        self.assertEqual(report, replay.run())
        digest = report.pop('receipt_sha256')
        self.assertEqual(digest, sha256_hex(canonical_bytes(report)))
        for step in report['steps']:
            self.assertEqual(step['problem_sha256'], sha256_hex(canonical_bytes(step['problem'])))
            version = {k: step[k] for k in ('stage', 'parent', 'problem_sha256')}
            self.assertEqual(step['version_sha256'], sha256_hex(canonical_bytes(version)))
        report['steps'][1]['coefficients'][7] = '0'
        self.assertNotEqual(digest, sha256_hex(canonical_bytes(report)))

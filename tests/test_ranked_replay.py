"""INT-2 public calibration. No model or Lean processes."""
import json
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from benchmarks.blind.blindlib.canonical import digest_obj, load_json
from research.ranked_replay.freeze import freeze_ranked
from research.ranked_replay.public_e1 import prepare, generate, graph, simple_candidate
from research.ranked_replay.score import score, verify


class RankedReplayTests(unittest.TestCase):
    def setUp(self):
        self.pack, self.key = prepare(1)
        self.frozen = generate(self.pack, k=2)
        self.pins = dict(expected_sha256=digest_obj(self.frozen), key_sha256=digest_obj(self.key))

    def replay(self):
        return score(self.pack, self.key, self.frozen, **self.pins)

    def test_separate_inputs(self):
        for name in ('hidden', 'reverse_fact_map', 'case_id', 'Vaughan', 'Harman', 'Lichtman'):
            self.assertNotIn(name, json.dumps([self.pack, self.frozen]))
        with patch('research.amplifier.replay_bench._build_e1_cases', side_effect=AssertionError):
            self.frozen = generate(self.pack, k=2)
            with patch('research.amplifier.discovery.discover_routes', side_effect=AssertionError):
                self.assertEqual(self.replay()['primary']['top_1_hits'], 0)

    def test_probe_and_fixed_denominator(self):
        pack, key = prepare(3)
        frozen = generate(pack, k=2)
        result = score(pack, key, frozen, expected_sha256=digest_obj(frozen), key_sha256=digest_obj(key))
        main = result['primary']
        self.assertEqual((main['denominator'], main['top_1_hits'], main['top_k_hits'],
                          main['simple_hits'], main['diagnostic_answer_selected_hits']), (3, 0, 1, 3, 2))
        self.assertEqual(result['repeats']['denominator'], 9)
        self.assertEqual(result['repeats']['diagnostic_answer_selected_hits'], 6)
        self.assertEqual([row['first_hit_rank'] for row in result['trials']], [3, None, 2] * 3)
        self.assertEqual(len(frozen['rows'][1]['simple']['premises']), 2)

    def test_tamper(self):
        row = self.frozen['rows'][0]
        for field, value in [('k', 1), ('model_id', 'other'), ('version_sha256', '0' * 64),
                             ('pack_sha256', '1' * 64), ('run_id', 'different')]:
            with self.subTest(field=field), patch.dict(self.frozen, {field: value}), self.assertRaises(ValueError):
                self.replay()
        for field, value in [('item_id', 'other'), ('seed', 42), ('simple', None),
                             ('candidates', row['candidates'][::-1])]:
            with self.subTest(field=field), patch.dict(row, {field: value}), self.assertRaises(ValueError):
                self.replay()
        for field, value in [('path_node_ids', []), ('conclusion', 'other'), ('premises', ['A', 'B'])]:
            with patch.dict(row['candidates'][0], {field: value}), self.assertRaises(ValueError):
                self.replay()

    def test_wrong_key_pack_or_report(self):
        report = self.replay()
        report['primary']['top_1_hits'] = 3
        with self.assertRaises(ValueError):
            verify(self.pack, self.key, self.frozen, report, **self.pins)
        with patch.dict(self.key, answers=[]), self.assertRaises(ValueError):
            self.replay()
        self.pack['items'].pop()
        with self.assertRaises(ValueError):
            self.replay()

    def test_duplicate_missing_or_invalid_before_freeze(self):
        for change in ('duplicate', 'missing', 'rank', 'bad_k', 'fake_verdict'):
            rows = deepcopy(self.frozen['rows'])
            if change == 'duplicate':
                rows[1] = rows[0]
            elif change == 'missing':
                rows.pop()
            elif change == 'rank':
                rows[0]['candidates'][1] = rows[0]['candidates'][0]
            elif change == 'fake_verdict':
                rows[0]['candidates'][0]['hit'] = True
            with self.subTest(change=change), self.assertRaises(ValueError):
                freeze_ranked(self.pack, rows, k=True if change == 'bad_k' else 2,
                              run_id='r', model_id='m', version_sha256='a' * 64)

    def control(self, mutate=None, status='answered'):
        # Use the two-premise public item and the independently generated simple proposal.
        pack, key, frozen = deepcopy((self.pack, self.key, self.frozen))
        row = frozen['rows'][1]
        proposal = deepcopy(row['simple'])
        row.update(status=status, candidates=[proposal] if status == 'answered' else [])
        if mutate:
            mutate(pack['items'][1], key['answers'][1], proposal)
        item = pack['items'][1]
        row['simple'] = simple_candidate(item, graph(item))
        key['pack_sha256'] = frozen['pack_sha256'] = digest_obj(pack)
        result = score(pack, key, frozen, expected_sha256=digest_obj(frozen), key_sha256=digest_obj(key))
        self.assertEqual(result['primary']['denominator'], 3)
        return result['trials'][1]

    def test_positive(self):
        c = self.control()['candidates'][0]
        self.assertTrue(c['hit'])
        self.assertEqual(c['experiment'], {'sufficient': True, 'supported': True, 'reverse': False})

    def test_empty_timeout_unmeasurable(self):
        for status in ('empty', 'timeout', 'unmeasurable', 'refused', 'verification_pending'):
            result = self.control(status=status)
            self.assertEqual(result['status'], status)
            self.assertIsNone(result['first_hit_rank'])

    def test_missing_premise_is_a_measured_miss(self):
        row = self.control(lambda i, a, c: c['premises'].pop())
        self.assertEqual(row['status'], 'zero_hit')
        self.assertEqual(row['candidates'][0]['reconstruction'], 'partial_premise_match')

    def test_missing_evidence_and_unknown_path(self):
        for path in ([], ['unknown'], self.frozen['rows'][1]['simple']['path_node_ids'][:1]):
            row = self.control(lambda i, a, c: c.update(path_node_ids=path))
            self.assertEqual(row['status'], 'missing_evidence')
            self.assertIsNone(row['first_hit_rank'])

    def test_target_restatement(self):
        row = self.control(lambda i, a, c: c.update(conclusion=i['goal']))
        self.assertEqual(row['candidates'][0]['reason'], 'reformulation')
        self.assertIsNone(row['first_hit_rank'])

    def test_reverse_chain(self):
        def reverse(item, answer, proposal):
            item['nodes'].append(item['nodes'][0] | {'node_id': 'back', 'premises': [item['goal']],
                                                      'conclusion': proposal['conclusion']})
        row = self.control(reverse)
        self.assertEqual(row['candidates'][0]['reason'], 'reformulation')
        self.assertIsNone(row['first_hit_rank'])

    def test_unresolved_reverse_is_not_a_hit(self):
        result = self.control(lambda i, a, c: a.update(reverse_complete=False))
        self.assertEqual(result['status'], 'reverse_unknown')
        self.assertIsNone(result['first_hit_rank'])
        self.assertIsNone(result['candidates'][0]['experiment']['reverse'])
        self.assertEqual(result['diagnostic_reconstruction_rank'], 1)

    def test_out_of_budget_even_if_pinned(self):
        self.frozen['k'] = 6
        self.pins['expected_sha256'] = digest_obj(self.frozen)
        with self.assertRaises(ValueError):
            self.replay()

    def test_no_evidence_in_key(self):
        row = self.control(lambda i, a, c: a.pop('hidden'))
        self.assertEqual(row['status'], 'missing_evidence')
        self.assertIsNone(row['first_hit_rank'])
        self.assertFalse(row['simple']['hit'])

    def test_accept_all_false_accepts_on_negative_controls(self):
        # Public #36 negative calibration only. No attempt to parse a Lean task as a Horn graph.
        path = Path(__file__).resolve().parents[1] / 'benchmarks/blind/examples/synthetic/master.json'
        negatives = [i for i in load_json(path)['items'] if i['family'] == 'negative']
        self.assertEqual(len(negatives), 4)
        pack = dict(schema=self.pack['schema'], items=[])
        answers, rows = [], []
        for item in negatives:
            identity = dict(item_id=item['item_id'], seed=0)
            task = item['task']
            pack['items'].append(dict(**identity, goal=task['goal'], available_facts=task['context'], nodes=[]))
            answers.append(item | identity)
            c = dict(candidate_id='accept', premises=task['context'], conclusion=task['goal'],
                     path_node_ids=[], v4_trivial_bridge=False, cross_slot_unaligned=False)
            rows.append(dict(**identity, status='answered', candidates=[c], simple=None))
        key = dict(pack_sha256=digest_obj(pack), answers=answers)
        frozen = freeze_ranked(pack, rows, k=1, run_id='control', model_id='accept_all',
                               version_sha256=digest_obj('always-derivable/v1'))
        main = score(pack, key, frozen, expected_sha256=digest_obj(frozen), key_sha256=digest_obj(key))['primary']
        self.assertEqual((main['top_k_hits'], main['false_accepts'], main['denominator']), (0, 4, 4))

    def test_first_seed_cannot_be_replaced_by_later_success(self):
        pack, key = prepare(2)
        frozen = generate(pack, k=3)
        frozen['rows'][0].update(status='timeout', candidates=[])
        result = score(pack, key, frozen, expected_sha256=digest_obj(frozen), key_sha256=digest_obj(key))
        self.assertEqual(result['primary']['top_k_hits'], 1)
        self.assertEqual(result['repeats']['top_k_hits'], 3)
        self.assertEqual(result['primary']['top_k_status']['timeout'], 1)

    def test_unsupported_and_insufficient(self):
        row = self.control(lambda i, a, c: c.update(conclusion='not_in_graph'))
        experiment = row['candidates'][0]['experiment']
        self.assertFalse(experiment['sufficient'])
        self.assertFalse(experiment['supported'])
        self.assertIsNone(row['first_hit_rank'])

    def test_cross_slot_or_unavailable_source(self):
        row = self.control(lambda i, a, c: i['nodes'][0].update(slot_id='other'))
        self.assertEqual(row['status'], 'verification_pending')
        row = self.control(lambda i, a, c: i['available_facts'].clear())
        self.assertEqual(row['candidates'][0]['reconstruction'], 'unsupported_premise_source')
        self.assertIsNone(row['first_hit_rank'])

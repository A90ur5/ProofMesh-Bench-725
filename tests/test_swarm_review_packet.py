"""Regressions for the finite-witness handoff in #11 F2."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from research.swarm import review_packet as packet
from research.swarm.swarm_cli import check_witness, freeze_candidate, load_json_bounded


class ReviewPacketTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / 'research/swarm/examples/case_pack_b1_b2'
        self.first = load_json_bounded(root / 'candidate_v1.json')
        self.revised = load_json_bounded(root / 'candidate_v2_revised.json')
        self.ablated = load_json_bounded(root / 'candidate_v2_ablation.json')
        self.witness = load_json_bounded(root / 'witness_small.json')
        parent = freeze_candidate(self.first)['candidate_digest']
        self.revised['parent_digest'] = self.ablated['parent_digest'] = parent
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / 'delivery'

    def test_only_finite_task_is_sent(self):
        payload, record = packet.prepare(self.revised, self.witness)
        data = json.loads(payload)
        self.assertEqual(data, dict(task='even_goldbach_lower_bound', scope='finite_witness_only',
                                    lower=40, upper=10000, n0=40, min_pairs=4, n=12,
                                    count='prime p <= q with p + q = n, count p = q once'))
        self.assertNotIn(record['candidate_digest'].encode(), payload)
        self.assertNotIn(b'inapplicable', payload)
        self.assertNotIn(b'5 + 7', payload)

    def test_no_free_text_crosses_boundary(self):
        clean, before = packet.prepare(self.revised, self.witness)
        marker = 'Alice https://example.invalid/answer warning'
        self.revised.update(statement=marker, id=marker, author=marker, metadata={'url': marker})
        self.witness.update(note=marker, verdict=marker)
        after, record = packet.prepare(self.revised, self.witness)
        self.assertEqual(clean, after)
        self.assertNotEqual(before['source_sha256'], record['source_sha256'])
        self.assertEqual(before['candidate_digest'], record['candidate_digest'])

    def test_same_material_is_not_the_same_version(self):
        old, record = packet.prepare(self.first, self.witness)
        ablated, child = packet.prepare(self.ablated, self.witness)
        self.assertEqual(old, ablated)
        self.assertNotEqual(record['candidate_digest'], child['candidate_digest'])
        custody = packet.export(self.folder, self.first, self.witness)
        with self.assertRaises(ValueError):
            packet.verify(self.folder, self.ablated, self.witness, custody['pin'])

    def test_incompatible_or_ambiguous_math_rejected(self):
        for change in ({'n0_kind': 'ineffective'}, {'n0': True}, {'n0': 39},
                       {'parameter_domain': {'lower': 40, 'upper': 10}},
                       {'parameter_domain': {'lower': 40, 'upper': 10000, 'url': 'hint'}},
                       {'predicate': {'kind': 'explicit_point_ineq', 'min_pairs': 4}},
                       {'predicate': {'kind': 'even_goldbach_lower_bound', 'min_pairs': 4, 'note': 'x'}},
                       {'predicate': {'kind': 'even_goldbach_lower_bound', 'min_pairs': True}},
                       {'quantifiers': 'exists odd n'}, {'required_saving': 'min_pairs >= 5'},
                       {'candidate_digest': 'a' * 64}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                packet.prepare({**self.revised, **change}, self.witness)

    def test_witness_cannot_embed_text_or_coerce_numbers(self):
        for n in (True, '12', 12.0, 1, 1000001, None):
            with self.subTest(n=n), self.assertRaises(ValueError):
                packet.prepare(self.first, {'n': n})

    def test_reconstruct_scope_not_answer(self):
        for n, verdict in [(12, 'inapplicable'), (40, 'strict_counterexample'),
                           (46, 'no_counterexample_found'), (47, 'inapplicable')]:
            data = json.loads(packet.prepare(self.revised, {'n': n})[0])
            candidate = dict(n0_kind='explicit', n0=data['n0'], hypotheses_used=[],
                             parameter_domain=dict(lower=data['lower'], upper=data['upper']),
                             predicate=dict(kind=data['task'], min_pairs=data['min_pairs']))
            self.assertEqual(check_witness(candidate, {'n': data['n']})['verdict'], verdict)

    def test_fresh_delivery_and_independent_verification(self):
        original = deepcopy((self.revised, self.witness))
        custody = packet.export(self.folder, self.revised, self.witness)
        self.assertEqual([x.name for x in self.folder.iterdir()], ['review.json'])
        self.assertEqual(packet.verify(self.folder, self.revised, self.witness, custody['pin']),
                         custody['binding'])
        self.assertEqual((self.revised, self.witness), original)
        with self.assertRaises(FileExistsError):
            packet.export(self.folder, self.revised, self.witness)

    def test_changed_pin_or_private_source_rejected(self):
        saved = packet.export(self.folder, self.first, self.witness)
        with self.assertRaises(ValueError):
            packet.verify(self.folder, self.first, self.witness, '0' * 64)
        self.witness['note'] = 'edited'
        with self.assertRaises(ValueError):
            packet.verify(self.folder, self.first, self.witness, saved['pin'])

    def test_filename_or_extra_files_rejected(self):
        pin = packet.export(self.folder, self.first, self.witness)['pin']
        extra = self.folder / 'reviewer-name.txt'
        extra.write_bytes(b'')
        with self.assertRaises(ValueError):
            packet.verify(self.folder, self.first, self.witness, pin)
        extra.unlink()
        (self.folder / 'review.json').rename(self.folder / 'alice-review.json')
        with self.assertRaises(ValueError):
            packet.verify(self.folder, self.first, self.witness, pin)

    def test_link_metadata_swapped_contents_and_extra_bytes_rejected(self):
        pin = packet.export(self.folder, self.first, self.witness)['pin']
        path = self.folder / 'review.json'
        original = path.read_bytes()
        linked = {**json.loads(original), 'link': 'https://example.invalid/answer'}
        swapped = packet.prepare(self.revised, self.witness)[0]
        for material in (swapped, json.dumps(linked).encode(), original + b' ', b''):
            path.write_bytes(material)
            with self.assertRaises(ValueError):
                packet.verify(self.folder, self.first, self.witness, pin)

    def test_cli_round_trip_and_stale_pin(self):
        source, witness = self.root / 'candidate.json', self.root / 'witness.json'
        source.write_text(json.dumps(self.first), encoding='utf-8')
        witness.write_text(json.dumps(self.witness), encoding='utf-8')
        paths = [str(source), str(witness), str(self.folder)]

        def run(mode, *flags):
            with patch('sys.argv', ['review_packet', mode, *paths, *flags]), redirect_stdout(StringIO()) as out:
                packet.main()
                return json.loads(out.getvalue())

        record = run('export')
        self.assertEqual(run('verify', '--pin', record['pin']), record['binding'])
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
            run('verify', '--pin', '0' * 64)
        self.assertEqual(error.exception.code, 2)

    def test_linked_copy_rejected(self):
        pin = packet.export(self.folder, self.first, self.witness)['pin']
        path = self.folder / 'review.json'
        try:
            (self.root / 'external').hardlink_to(path)
        except OSError as exc:
            self.skipTest(f'filesystem lacks hard links: {exc}')
        with self.assertRaises(ValueError):
            packet.verify(self.folder, self.first, self.witness, pin)

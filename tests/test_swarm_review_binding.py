"""Offline F1/F2 controls. All review identities and commitments are fixtures."""
from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from research.swarm import review_binding as binding
from research.swarm.swarm_cli import commit_review, freeze_candidate


class BindingTests(unittest.TestCase):
    def setUp(self):
        self.snapshot, self.reveals = binding.example()
        self.pin = binding.digest(self.snapshot)
        self.v1, self.v2, self.ablation = self.snapshot['candidates']
        self.old, self.current, self.abl = [c['candidate_digest'] for c in self.snapshot['candidates']]

    def run_check(self, *withdrawn, repin=False):
        return binding.audit(self.snapshot, self.reveals, withdrawn=list(withdrawn),
                             expected_sha256=binding.digest(self.snapshot) if repin else self.pin)

    def amend(self, index, **changes):
        entry = self.reveals[index]
        entry['review'].update(changes)
        self.snapshot['commitments'][index] = commit_review(entry['review'], entry['salt'])

    def test_deterministic_and_no_secrets(self):
        before = deepcopy((self.snapshot, self.reveals))
        result = self.run_check()
        self.assertEqual(result, self.run_check())
        self.assertEqual((self.snapshot, self.reveals), before)
        self.assertEqual(result['state'], 'bound')
        self.assertEqual(result['candidate_digest'], self.current)
        self.assertEqual(result['evidence_count'], 2)
        for r in self.reveals:
            self.assertNotIn(r['salt'], str(result))
        self.assertNotIn('verdict', str(result))

    def test_two_agreeing_on_stale_version(self):
        for i in (0, 1):
            self.amend(i, candidate_digest=self.old)
        with self.assertRaisesRegex(ValueError, 'version'):
            self.run_check(repin=True)

    def test_one_stale_or_missing_digest(self):
        for value in (None, '', self.old):
            self.amend(1, candidate_digest=value)
            with self.assertRaises(ValueError):
                self.run_check(repin=True)

    def test_no_matching_on_fingerprint(self):
        self.assertEqual(freeze_candidate(self.v1)['math_fingerprint'],
                         freeze_candidate(self.ablation)['math_fingerprint'])
        self.assertNotEqual(self.old, self.abl)
        self.snapshot['current'] = self.abl
        self.snapshot['evidence'] = [dict(candidate_digest=self.abl, record='ablation fixture')]
        for i in (0, 1):
            self.amend(i, candidate_digest=self.abl)
        self.assertEqual(self.run_check(repin=True)['state'], 'bound')
        for i in (0, 1):
            self.amend(i, candidate_digest=self.old)
        with self.assertRaises(ValueError):
            self.run_check(repin=True)

    def test_snapshot_or_candidate_tampered(self):
        self.v2['statement'] += ' changed'
        with self.assertRaisesRegex(ValueError, 'snapshot'):
            self.run_check()
        self.v2['n0'] += 2
        with self.assertRaisesRegex(ValueError, 'digest'):
            self.run_check(repin=True)

    def test_replay_and_derived_evidence_versions(self):
        for record in self.snapshot['evidence']:
            record['candidate_digest'] = self.old
            with self.assertRaisesRegex(ValueError, 'version'):
                self.run_check(repin=True)
            record['candidate_digest'] = self.current

    def test_broken_commitment(self):
        self.reveals[0]['salt'] += 'changed'
        with self.assertRaises(ValueError):
            self.run_check()

    def test_outer_commitment_metadata(self):
        self.snapshot['commitments'][0]['candidate_digest'] = self.old
        with self.assertRaises(ValueError):
            self.run_check(repin=True)

    def test_missing_or_timed_out_stays_pending(self):
        self.reveals.pop()
        self.assertEqual(self.run_check()['state'], 'pending')
        self.reveals.clear()
        self.assertEqual(self.run_check()['state'], 'pending')
        self.snapshot['commitments'].clear()
        self.assertEqual(self.run_check(repin=True)['state'], 'pending')

    def test_disagreement_needs_arbitration(self):
        self.amend(0, verdict='warning')
        self.assertEqual(self.run_check(repin=True)['state'], 'arbitration')

    def test_common_holder_author_or_objector(self):
        for forbidden in ('author', 'critic', 'reviewer-a'):
            owners = self.snapshot['holders']
            owners['reviewer-b'] = owners[forbidden]
            self.amend(1, reviewer_holder=owners[forbidden])
            with self.assertRaisesRegex(ValueError, 'recusal'):
                self.run_check(repin=True)

    def test_unregistered_or_false_holder(self):
        self.amend(1, reviewer_holder='claimed-different')
        with self.assertRaises(ValueError):
            self.run_check(repin=True)
        self.snapshot['holders'].pop('reviewer-b')
        with self.assertRaises(ValueError):
            self.run_check(repin=True)

    def test_duplicate_reviewer(self):
        self.reveals[1] = self.reveals[0]
        self.snapshot['commitments'][1] = self.snapshot['commitments'][0]
        with self.assertRaises(ValueError):
            self.run_check(repin=True)

    def test_ambiguous_holder_id(self):
        alias = self.snapshot['holders']['reviewer-a'] + ' '
        self.snapshot['holders']['reviewer-b'] = alias
        self.amend(1, reviewer_holder=alias)
        with self.assertRaisesRegex(ValueError, 'holder'):
            self.run_check(repin=True)

    def test_source_withdrawal_propagates_through_parent(self):
        source = self.snapshot['sources'][0]
        report = self.run_check(source)
        self.assertEqual(report['state'], 'needs_recheck')
        self.assertEqual(report['paths'][self.current], [source, self.old, self.current])
        self.assertEqual(report['paths'][self.abl], [source, self.old, self.abl])
        self.assertEqual(report, self.run_check(source, source))
        self.assertEqual(report['evidence_needs_recheck'], 2)

    def test_unrelated_sibling_and_direct_withdrawal(self):
        report = self.run_check(self.abl)
        self.assertEqual(report['state'], 'bound')
        self.assertNotIn(self.current, report['paths'])
        self.assertEqual(self.run_check(self.current)['state'], 'needs_recheck')

    def test_missing_or_cyclic_reference(self):
        for ref in ('d' * 64, self.current, self.abl):
            self.snapshot['depends_on'][self.old] = [ref]
            with self.assertRaises(ValueError):
                self.run_check(repin=True)

    def test_unknown_withdrawal_or_duplicate_version(self):
        with self.assertRaises(ValueError):
            self.run_check('a' * 64)
        self.snapshot['candidates'].append(self.v2)
        with self.assertRaises(ValueError):
            self.run_check(repin=True)

    def test_no_evidence_or_non_list_withdrawals(self):
        with self.assertRaises(ValueError):
            binding.audit(self.snapshot, self.reveals, expected_sha256=self.pin, withdrawn={})
        self.snapshot['evidence'] = [{'candidate_digest': self.current}]
        with self.assertRaises(ValueError):
            self.run_check(repin=True)
        self.snapshot['evidence'].clear()
        with self.assertRaises(ValueError):
            self.run_check(repin=True)

    def test_reordered_reveals_and_failed_reviews(self):
        first = self.run_check()
        self.reveals.reverse()
        self.assertEqual(self.run_check(), first)
        for i in (0, 1):
            self.amend(i, verdict='execution_failed')
        self.assertEqual(self.run_check(repin=True)['state'], 'pending')

    def test_withdrawal_keeps_arbitration_visible(self):
        self.amend(0, verdict='warning')
        report = self.run_check(self.old, repin=True)
        self.assertEqual(report['state'], 'needs_recheck')
        self.assertTrue(report['needs_arbitration'])

    def test_cli_custodian_files_match_api(self):
        with TemporaryDirectory() as directory:
            argv = ['review_binding', '--expected-sha256', self.pin]
            files = dict(snapshot=self.snapshot, reveals={'reveals': self.reveals},
                         withdrawn={'withdrawn': [self.old]})
            for name, data in files.items():
                path = Path(directory) / (name + '.json')
                path.write_text(json.dumps(data), encoding='utf-8')
                argv += ['--' + name, str(path)]
            with patch('sys.argv', argv), redirect_stdout(io.StringIO()) as output:
                binding.main()
            self.assertEqual(json.loads(output.getvalue()), self.run_check(self.old))

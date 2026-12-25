"""#31 A2 static handoff. No Lean, downloads, or synthetic proof receipts."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from research import atg_issue31_a2 as a2, atg_issue31_a3 as a3


class StaticATGTests(unittest.TestCase):
    def test_default_plan_agrees_with_a3_without_certifying_it(self):
        result = a2.plan()
        self.assertEqual(result['revision'], a3.REV)
        self.assertEqual(result['files'][a3.SOURCE], a3.SHA256)
        split = next(t for t in result['targets'] if t['root'] == a3.SYMBOL)
        self.assertEqual(split['lines'], [a3.LINE, 28])
        self.assertEqual(split['module'], 'GoldbachATG.AlphaLeakage')
        self.assertNotIn('source_header', split)
        self.assertEqual(result['source_status'], 'not_checked')
        self.assertEqual(result['lean_status'], 'not_run')
        self.assertEqual(json.loads(json.dumps(result)), a2.plan())

    def test_toolchain_and_sources_are_pinned(self):
        result = a2.plan()
        self.assertEqual(result['lean'], 'leanprover/lean4:v4.37.0')
        self.assertEqual(result['mathlib'], '435c53e99f12b8534ea80b5ca0248dc4d373ab29')
        self.assertEqual(len(result['files']), 12)
        for path in ('lean-toolchain', 'lake-manifest.json', 'lakefile.toml'):
            self.assertIn(path, result['files'])
        for digest in result['files'].values():
            self.assertRegex(digest, '^[0-9a-f]{64}$')

    def test_l9_aliases_map_to_declaring_modules(self):
        rows = a2.plan()['targets']
        aliases = {t['alias']: (t['module'], t['root']) for t in rows if 'alias' in t}
        self.assertEqual(aliases, {
            'ATGMain.s5MeanBoundary': ('S5.LocalMoments',
                                       'S5CorrMoment.mean_forces_not_all_target_exceptions'),
            'ATGMain.s5OutsideRankBoundary': ('S5.WindowSieve',
                'GoldbachATG.S5ReviewWindow.globalRank_pos_of_outside_lt_fourCount'),
            'ATGMain.s5RetainedRowsBoundary': ('S5.Leakage',
                                               'retainedRows_eq_goldbachIndexSet_of_cut'),
        })
        for t in rows:
            self.assertNotIn(t['root'], aliases)
            self.assertNotIn(t['root'], ('ATGMain.S5Input', 'GoldbachATG.ForwardInput'))
            self.assertNotIn('_root_.', t['root'])
            self.assertIn(t['module'].replace('.', '/') + '.lean', a2.FILES)

    def test_all_eight_constructors_remain_distinct_from_theorem_roots(self):
        result = a2.plan()
        self.assertEqual([c['name'] for c in result['constructors']], [
            'forward', 'roughParity', 'roughWeighted', 'siftedExcess',
            'analyticEventually', 'arcEndpoint', 'tail66', 'eventualTail66'])
        roots = {t['root'] for t in result['targets']}
        self.assertIn('ATGMain.strongGoldbach_of_S5Input', roots)
        self.assertEqual(len(roots), 10)
        self.assertFalse(any(r.startswith('ATGMain.S5Input.') for r in roots))

    def test_downstream_example_requires_an_input_and_checks_every_theorem(self):
        example = a2.downstream().splitlines()
        self.assertIn('not compiled', example[0])
        self.assertIn('theorem consumeS5 (h : ATGMain.S5Input) : ATGMain.StrongGoldbach :=', example)
        self.assertIn('  GoldbachATG.alpha_rank_split k d n', example)
        self.assertIn('#print axioms ATGCheck31.consumeSplit', example)
        self.assertIn('#print axioms ATGCheck31.consumeS5', example)
        self.assertIn('  ATGMain.strongGoldbach_of_S5Input h', example)
        self.assertIn('import ATGMain.L9_RefutedBoundaries', example)
        for row in a2.plan()['targets']:
            self.assertIn('import ' + row['module'], example)
            self.assertEqual(example.count('#print axioms ' + row['root']), 1)
        self.assertFalse(any(line.startswith('#print axioms ATGMain.s5') for line in example))

    def test_missing_and_wrong_files_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(OSError):
                a2.plan(root)
            for path in a2.FILES:
                here = root / path
                here.parent.mkdir(exist_ok=True, parents=True)
                here.write_bytes(b'wrong revision')
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                a2.plan(root)

    def test_check_uses_raw_bytes_including_newlines(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'sample'
            raw = b'theorem sample : True := by\n  trivial\n'
            path.write_bytes(raw)
            digest = hashlib.sha256(raw).hexdigest()
            self.assertEqual(a2.checked_lines(path, digest)[0], 'theorem sample : True := by')
            path.write_bytes(raw.replace(b'\n', b'\r\n'))
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                a2.checked_lines(path, digest)

    def test_static_header_is_read_from_the_named_lines_only(self):
        lines = ['-- ignored', 'theorem sample (n : Nat) :', '    n = n := by', '  rfl']
        self.assertEqual(a2.header(lines, [2, 3], 'theorem sample'), '\n'.join(lines[1:3]))
        for span, prefix in (([1, 3], 'theorem sample'), ([2, 5], 'theorem sample'),
                             ([2, 3], 'theorem sampleExtra'), ([2, 3], 'theorem sam')):
            with self.assertRaises(ValueError):
                a2.header(lines, span, prefix)

    @staticmethod
    def synthetic_lines():
        # Exercise offsets and name checks in memory. No actual Lean proof data.
        files = {path: [''] * 600 for path in a2.FILES}
        rev = a2.plan()['mathlib']
        files['lean-toolchain'] = [a2.plan()['lean']]
        files['lakefile.toml'] = ['[[require]]', 'name = "mathlib"', f'rev = "{rev}"']
        files['lake-manifest.json'] = [json.dumps({
            'packages': [{'name': 'mathlib', 'rev': rev, 'inputRev': rev}]
        })]
        for module, root, first, _ in a2.THEOREMS:
            name = root.rsplit('.', 1)[-1]
            files[module.replace('.', '/') + '.lean'][first-1] = f'theorem {name} : ...'
            if module in a2.ALIASES:
                alias, start, end = a2.ALIASES[module]
                lines = files['ATGMain/L9_RefutedBoundaries.lean']
                lines[start-1] = f'abbrev {alias} := '
                lines[end-1] += '@_root_.' + root
        for name, first, _ in a2.CONSTRUCTORS:
            files['ATGMain/L1_Input.lean'][first-1] = '| ' + name
        return files

    def test_reported_versions_must_match_all_three_files(self):
        for path in ('lean-toolchain', 'lakefile.toml', 'lake-manifest.json'):
            with self.subTest(path=path):
                files = self.synthetic_lines()
                files[path] = ['{}']
                with patch.object(a2, 'checked_lines', side_effect=lambda p, _: files[p.as_posix()]):
                    with self.assertRaisesRegex(ValueError, 'version'):
                        a2.plan(Path('.'))

    def test_misdirected_alias_or_constructor_fails(self):
        for name, line, mutation in [('L9_RefutedBoundaries', 29, '@another_root'),
                                     ('L1_Input', 63, '| unexpected')]:
            files = self.synthetic_lines()
            files[f'ATGMain/{name}.lean'][line-1] = mutation
            with patch.object(a2, 'checked_lines', side_effect=lambda p, _: files[p.as_posix()]):
                with self.assertRaises(ValueError):
                    a2.plan(Path('.'))

    def test_matched_sources_still_cannot_supply_lean_evidence(self):
        files = self.synthetic_lines()
        with patch.object(a2, 'checked_lines', side_effect=lambda p, _: files[p.as_posix()]):
            result = a2.plan(Path('.'))
        self.assertEqual(result['source_status'], 'matched')
        self.assertEqual(result['lean_status'], 'not_run')
        self.assertIn('axioms', result['pending'])
        self.assertIn('constant_dependencies', result['pending'])
        self.assertTrue(all('source_header' in t for t in result['targets']))

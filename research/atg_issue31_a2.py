"""Offline #31 A2 source checks and planned Tier-2 inputs. Never invokes Lean."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

REV = '74a700e63781b4368f17f884ac9e849b5e3b043a'
LEAN = 'leanprover/lean4:v4.37.0'
MATHLIB = '435c53e99f12b8534ea80b5ca0248dc4d373ab29'

FILES = {
    'ATGMain/L0_Foundation.lean': '2a99a3cfa2396066c4efe0e9f0e94cd94b8f91f67ff9b7106d8c11d57b1196aa',
    'ATGMain/L1_Input.lean': '6ff4ca47a3d31b612be92ca1c40295a080200910a8959624a88ad61a67bb31fe',
    'ATGMain/L9_RefutedBoundaries.lean': 'b5da1c7258a4a19d8be0f3a054a93e6c384b1d1875e4bba247bbad78de56c15e',
    'GoldbachATG/AlphaLeakage.lean': '9cfbec42066b23bd5d9bfeeec87a32b51ad36b083d10b8c1b499326358100923',
    'GoldbachATG/DivisibleRank.lean': '7ed824217bd1b4304656685a15dd1f9659137e20a115da974b46ab81cc2cb64d',
    'GoldbachATG/ForwardReduction.lean': '2139b7cd248f9df82625f5e75b24c741881694cbb2575a62d467eb5593d1785b',
    'S5/Leakage.lean': 'e790dd35a844fdace3653c3abdb8dd7ca03dcd0333dad4d14a135f95a8012c0c',
    'S5/LocalMoments.lean': 'bbc1f7c303bb63180a3b17347ea22874f289b068433050ba0d3c6c09d03179b8',
    'S5/WindowSieve.lean': '86b19155dc2a6dacd938eb26b3b63d0ff28e3b70353b4c0581ecf20194456f50',
    'lake-manifest.json': 'b3598167166c20bb45e4d716ab6838a3a1ea86b758ffa59cb920d81e79e727fa',
    'lakefile.toml': '6388fde02e759f340fd48f4e5e6c987b54751dbe35b3653c10e1484dc6947d76',
    'lean-toolchain': '32041a819f6cae66777e74d0192fe085aca70cf6933c88130ce8a5a15166341e',
}

# Module, theorem root, inclusive source lines. Namespaces need not match paths.
THEOREMS = (
    ('GoldbachATG.AlphaLeakage', 'GoldbachATG.alpha_rank_split', 26, 28),
    ('GoldbachATG.DivisibleRank', 'GoldbachATG.rank_flattenInt_eq', 154, 155),
    ('GoldbachATG.ForwardReduction', 'GoldbachATG.goldbachCount_pos_iff_rank_pos', 40, 42),
    ('GoldbachATG.ForwardReduction', 'GoldbachATG.goldbachCount_pos_of_forwardInput', 71, 72),
    ('GoldbachATG.ForwardReduction', 'GoldbachATG.isGoldbachSum_of_forwardInput', 76, 76),
    ('GoldbachATG.ForwardReduction', 'GoldbachATG.strongGoldbach_iff_rank_pos', 89, 91),
    ('ATGMain.L1_Input', 'ATGMain.strongGoldbach_of_S5Input', 76, 76),
    ('S5.LocalMoments', 'S5CorrMoment.mean_forces_not_all_target_exceptions', 250, 253),
    ('S5.WindowSieve', 'GoldbachATG.S5ReviewWindow.globalRank_pos_of_outside_lt_fourCount', 184, 187),
    ('S5.Leakage', 'retainedRows_eq_goldbachIndexSet_of_cut', 575, 577),
)
ALIASES = {
    'S5.LocalMoments': ('s5MeanBoundary', 21, 21),
    'S5.WindowSieve': ('s5OutsideRankBoundary', 24, 25),
    'S5.Leakage': ('s5RetainedRowsBoundary', 28, 29),
}
CONSTRUCTORS = (
    ('forward', 28, 28), ('roughParity', 30, 35), ('roughWeighted', 37, 41),
    ('siftedExcess', 43, 49), ('analyticEventually', 51, 54), ('arcEndpoint', 56, 61),
    ('tail66', 63, 65), ('eventualTail66', 67, 71),
)


def checked_lines(path: Path, digest: str) -> list[str]:
    if path.is_symlink() or not path.is_file():
        raise OSError(f'expected a regular source file: {path}')
    with path.open('rb') as stream:
        raw = stream.read(65537)  # largest pinned source is under 26 KiB
    if len(raw) > 65536 or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f'SHA-256 mismatch or oversized source: {path}')
    return raw.decode('utf-8').splitlines()


def header(lines: list[str], span: list[int], prefix: str) -> str:
    """Read a hand-indexed span after byte matching. No parsing or elaboration."""
    first, last = span
    if not 1 <= first <= last <= len(lines) or not lines[first-1].lstrip().startswith(prefix + ' '):
        raise ValueError(f'unexpected source span for {prefix}')
    return '\n'.join(lines[first-1:last])


def check_versions(sources: dict[str, list[str]]) -> None:
    """Cross-check literal fields in the already pinned files, not arbitrary TOML."""
    if sources['lean-toolchain'] != [LEAN]:
        raise ValueError('Lean version mismatch')
    lake = sources['lakefile.toml']
    if 'name = "mathlib"' not in lake or f'rev = "{MATHLIB}"' not in lake:
        raise ValueError('lakefile Mathlib version mismatch')
    manifest = json.loads('\n'.join(sources['lake-manifest.json']))
    revisions = [(p['rev'], p['inputRev']) for p in manifest.get('packages', [])
                 if p['name'] == 'mathlib']
    if revisions != [(MATHLIB, MATHLIB)]:
        raise ValueError('manifest Mathlib version mismatch')


def plan(source_root: Path | None = None) -> dict:
    sources = {} if source_root is None else {
        path: checked_lines(source_root / path, digest) for path, digest in FILES.items()
    }
    if sources:
        check_versions(sources)
    targets = []
    for module, root, first, last in THEOREMS:
        path = module.replace('.', '/') + '.lean'
        entry = {'module': module, 'root': root, 'file': path, 'lines': [first, last]}
        if sources:
            prefix = 'theorem ' + root.rsplit('.', 1)[-1]
            entry['source_header'] = header(sources[path], entry['lines'], prefix)
        if module in ALIASES:
            alias, start, end = ALIASES[module]
            entry.update(alias='ATGMain.' + alias, alias_lines=[start, end])
            if sources:
                text = header(sources['ATGMain/L9_RefutedBoundaries.lean'], [start, end],
                              'abbrev ' + alias)
                if text.split('@')[-1].removeprefix('_root_.') != root:
                    raise ValueError(f'wrong target for {alias}')
        targets.append(entry)
    constructors = []
    for name, first, last in CONSTRUCTORS:
        item = {'name': name, 'lines': [first, last]}
        if sources:
            lines = sources['ATGMain/L1_Input.lean']
            # Most constructors put the first binder on the next line.
            if lines[first-1].split()[:2] != ['|', name]:
                raise ValueError(f'unexpected constructor: {name}')
            item['source_header'] = '\n'.join(lines[first-1:last])
        constructors.append(item)
    return {
        'repository': 'murongyunye/goldbach-atg', 'revision': REV,
        'lean': LEAN, 'mathlib': MATHLIB,
        'files': FILES.copy(), 'targets': targets, 'constructors': constructors,
        'source_status': 'matched' if sources else 'not_checked', 'lean_status': 'not_run',
        'pending': ['compilation', 'elaborated_types', 'axioms', 'constant_dependencies',
                    'downstream_import', 'independent_review'],
    }


def downstream() -> str:
    """Print a proposed ATGCheck31.lean, with explicit uses of two original theorems."""
    modules = sorted({t[0] for t in THEOREMS} | {'ATGMain.L9_RefutedBoundaries'})
    commands = [f'-- Proposed consumer for goldbach-atg@{REV}, not compiled.']
    commands.extend('import ' + name for name in modules)
    commands.extend(['', '#print GoldbachATG.ForwardInput', '#print ATGMain.S5Input'])
    commands.extend('#check ATGMain.' + name for name, _, _ in ALIASES.values())
    commands.extend('#print axioms ' + root for _, root, _, _ in THEOREMS)
    return '\n'.join(commands) + """

namespace ATGCheck31

theorem consumeSplit (k d n : ℕ) :
    (GoldbachATG.alphaRows k d n).card =
      Matrix.rank ((GoldbachATG.flattenInt n).map (fun z : ℤ => (z : ℚ))) +
      (GoldbachATG.leakageRows k d n).card :=
  GoldbachATG.alpha_rank_split k d n

theorem consumeS5 (h : ATGMain.S5Input) : ATGMain.StrongGoldbach :=
  ATGMain.strongGoldbach_of_S5Input h

end ATGCheck31

#print axioms ATGCheck31.consumeSplit
#print axioms ATGCheck31.consumeS5
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path, help='local directory of the 12 original files')
    parser.add_argument('--emit-lean', action='store_true', help='print the proposed consumer only')
    args = parser.parse_args()
    try:
        result = plan(args.source_root)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(downstream() if args.emit_lean else json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

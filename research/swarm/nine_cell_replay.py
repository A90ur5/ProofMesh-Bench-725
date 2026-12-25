"""Replay the public Selberg nine-cell preset under two coefficient domains."""
from __future__ import annotations

import argparse
import sys
from fractions import Fraction as F
from pathlib import Path

from research.front2 import cegis_barrier as engine
from .swarm_cli import canonical_bytes, sha256_hex, write_output

PRESET = 'selberg_9cell'
CONFIG = 'e0d191548f13ad93bc782b15c8fefec6240cc6ed58deace86f16d98b45546704'
TYPE_II = 'cand-bilinear-typeII-vaughan'
STAGES = ('original', 'add_type_ii', 'remove_type_ii')


def _digest(value):
    return sha256_hex(canonical_bytes(value))


def _screen():
    spec = engine.built_in_preset(PRESET)
    # Screen exactly once in the original equality mode. Re-screening in cone
    # mode can change admission and would no longer compare the same columns.
    result = engine.run_cegis_analysis(spec)
    admitted = [c['id'] for c in result['candidates']
                if c['classification'] == 'admissible_candidate']
    if admitted != [TYPE_II]:
        raise ValueError('expected only the original Type II candidate to pass')
    if result['config_sha256'] != CONFIG:
        raise ValueError('preset changed; review the case before replaying')
    if result['closure']['status'] != 'barrier_broken_by_admissible':
        raise ValueError('original equality closure changed')
    origin = {k: result[k] for k in ('spec_id', 'mode', 'config_sha256', 'result_sha256',
                                      'dependency_tier', 'evidence_level')}
    origin.update(admitted=admitted, closure=result['closure']['status'],
                  separator=result['initial_barrier']['separator'])
    extra = next(c for c in spec['candidates'] if c['id'] == TYPE_II)
    return origin, spec, {'id': extra['id'], 'profile': extra['profile']}


def _compare_domains(columns, target):
    verify = engine.verify_barrier_certificate
    signed = [F(1)] * 7 + [F(-1, 2), F(1, 2)]
    separator = list(map(F, [0, 0, 0, 0, -1, 1, 0, 0, 1]))
    dual = verify(columns, target, separator, None, 'cone')

    # A feasible approximation meets the dual lower bound 1 / ||y||_1.
    x = [F(1)] * 4 + [F(2, 3), F(1), F(1), F(0), F(2, 3)]
    z = [sum(a * b for a, b in zip(x, row, strict=True)) for row in zip(*columns, strict=True)]
    error = max(abs(a - b) for a, b in zip(z, target, strict=True))
    nearest = verify(columns, z, None, x, 'cone')
    if not (dual['verified'] and nearest['verified'] and error * sum(map(abs, separator)) == 1):
        raise ValueError('unverified distance certificate')
    return {
        'coefficients': list(map(str, signed)),
        'signed': verify(columns, target, None, signed, 'equality'),
        'signed_as_cone': verify(columns, target, None, signed, 'cone'),
        'cone_separator': list(map(str, separator)),
        'cone_dual': dual,
        'nearest': {'coefficients': list(map(str, x)), 'profile': list(map(str, z)),
                    'max_error': str(error), 'verification': nearest},
    }


def run(budget: int = 3) -> dict:
    """Return at most budget stages. One stage includes initial screening."""
    if type(budget) is not int or not 0 <= budget <= len(STAGES):
        raise ValueError('budget must be an integer from 0 to 3')
    steps = []
    origin = None
    if budget:
        origin, spec, extra = _screen()
        target = list(map(F, spec['target']))
        old = list(map(F, origin['separator']))
        active = spec['dictionary']
        parent = None
        for stage in STAGES[:budget]:
            if stage == 'add_type_ii':
                active = active + [extra]
            elif stage == 'remove_type_ii':
                active = active[:-1]
            problem = {'columns': active, 'target': spec['target']}
            version = {'stage': stage, 'parent': parent, 'problem_sha256': _digest(problem)}
            columns = [list(map(F, c['profile'])) for c in active]
            checked = engine.verify_barrier_certificate(columns, target, old, None, 'equality')
            step = dict(version, version_sha256=_digest(version), problem=problem, old_dual=checked)
            if checked['verified'] != (stage != 'add_type_ii'):
                raise ValueError('unexpected outcome for the original separator')
            if stage == 'add_type_ii':
                step.update(_compare_domains(columns, target))
                if not step['signed']['verified'] or step['signed_as_cone']['verified']:
                    raise ValueError('unexpected outcome for the signed witness')
            steps.append(step)
            parent = step['version_sha256']

    report = {
        'scope': 'finite_rational_profiles_only', 'origin': origin,
        'budget': budget, 'steps': steps,
        'stop': 'ablation_complete' if budget == len(STAGES) else 'budget_exhausted',
        'environment': {'python': sys.version.split()[0], 'platform': sys.platform,
                        'checker_sha256_lf': sha256_hex(Path(engine.__file__).read_text(
                            encoding='utf-8').encode('utf-8'))},
        'command': f'python -B -m research.swarm.nine_cell_replay --budget {budget}',
    }
    report['receipt_sha256'] = _digest(report)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--budget', type=int, choices=range(4), default=3)
    write_output(run(parser.parse_args().budget), None)

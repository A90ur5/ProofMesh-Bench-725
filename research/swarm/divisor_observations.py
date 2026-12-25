"""Exact finite replay of fixed divisibility observations on prime complements."""
from __future__ import annotations

import sys
from fractions import Fraction
from itertools import combinations
from math import isqrt
from pathlib import Path

from research.front2 import cegis_barrier as engine
from .swarm_cli import canonical_bytes, sha256_hex, write_output

N = 146
BASE = tuple(range(1, 15))
WITNESSES = (
    ((57, 85), (15, 37)),
    ((87, 115), (15, 43)),
    ((15, 49), (67, 105)),
    ((45, 49, 57), (15, 19, 63)),
)
FORMULAS = {
    (15, 21): {1: 1, 3: -1, 5: -1, 7: -1, 15: 1, 21: 1},
    (15, 49): {1: 1, 3: -1, 5: -1, 15: 1, 49: -1},
}
# (parent index, additional observations). Siblings undo different inputs.
PLAN = ((None, ()), (0, (15,)), (1, (15, 21)), (2, (21,)), (2, (15,)),
        (1, (15, 49)), (5, (49,)), (5, (15,)), (1, (15, 35)))


def _prime(m):
    return m >= 2 and all(m % d for d in range(2, isqrt(m) + 1))


POINTS = [m for m in range(15, N - 14) if _prime(N - m)]
TARGET = [int(_prime(m)) for m in POINTS]
EXTRA = range(15, max(POINTS) + 1)  # Larger divisors give identically zero columns.


def _digest(value):
    return sha256_hex(canonical_bytes(value))


def _count(group, d):
    return sum(m % d == 0 for m in group)


def _verify(divisors, separator=None, coefficients=None):
    columns = [[Fraction(int(m % d == 0)) for m in POINTS] for d in divisors]
    check = engine.verify_barrier_certificate(
        columns, list(map(Fraction, TARGET)), separator, coefficients, 'equality')
    if not check['verified']:
        raise ValueError(check['errors'])
    return check


def collision(left, right):
    """Check the actual selections before converting them to a signed separator."""
    for group, expected in ((left, 0), (right, 1)):
        if (any(type(m) is not int or m not in POINTS for m in group)
                or len(set(group)) != len(group) or sum(map(_prime, group)) != expected):
            raise ValueError('invalid selection or prime count')
    vector = [Fraction(int(m in right) - int(m in left)) for m in POINTS]
    return {'left': list(left), 'right': list(right), 'separator': list(map(int, vector)),
            'base_check': _verify(BASE, vector),
            'distinguish': [d for d in EXTRA if _count(left, d) != _count(right, d)]}


def _local_fiber():
    observed = [2, 0, 1, 0, 1] + [0] * 9
    histogram = [0, 0, 0]
    for pair in combinations(POINTS, 2):  # C_1 = 2 fixes the selection size.
        if [_count(pair, d) for d in BASE] == observed:
            mass = sum(map(_prime, pair))
            if mass != _count(pair, 15):
                raise ValueError('local identity failed')
            histogram[mass] += 1
    return {'observed': observed, 'histogram': histogram}


def _same_base(rows):
    # Combine two disjoint difference sets into one fiber with three target values.
    a, b = rows[0], rows[2]
    groups = [a['left'] + b['left'], a['left'] + b['right'], a['right'] + b['right']]
    if any(len(set(group)) != len(group) or sum(map(_prime, group)) != mass
           for mass, group in enumerate(groups)):
        raise ValueError('invalid combined selections')
    for d in (*BASE, *EXTRA):
        counts = {_count(group, d) for group in groups}
        if len(counts) > (1 if d in BASE else 2):
            raise ValueError('combined selections do not certify the one-query bound')
    return {'groups': groups, 'observed': [_count(groups[0], d) for d in BASE]}


def _minimum_pairs(rows):
    # Hitting every difference set is necessary, even for nonlinear recovery.
    # Sufficiency is checked separately by testing the formulas on all points.
    differences = [set(row['distinguish']) for row in rows]
    if set.intersection(*differences):
        raise ValueError('the witnesses no longer exclude every singleton')
    pairs = [pair for pair in combinations(EXTRA, 2)
             if all(not diff.isdisjoint(pair) for diff in differences)]
    if set(pairs) != set(FORMULAS):
        raise ValueError('necessary pairs and proposed recoveries differ')
    return pairs


def run() -> dict:
    model = {'n': N, 'points': POINTS, 'target': TARGET, 'base': list(BASE),
             'scope': 'all_subsets_fixed_divisors'}
    rows = [collision(*pair) for pair in WITNESSES]
    pairs = _minimum_pairs(rows)
    steps = []
    for parent, added in PLAN:
        divisors = BASE + added
        problem = _digest({'model': model, 'added': added})
        step = {'parent': None if parent is None else steps[parent]['version'],
                'problem': problem, 'added': list(added)}
        # Retest every old collision, even on a successful recovery branch.
        survivors = [i for i, row in enumerate(rows) if set(added).isdisjoint(row['distinguish'])]
        step['survivors'] = survivors
        if survivors:
            index = survivors[0]
            vector = list(map(Fraction, rows[index]['separator']))
            step.update(collision=index, check=_verify(divisors, vector))
        else:
            formula = FORMULAS[added]
            if not set(formula).issubset(divisors):
                raise ValueError('formula uses an unobserved divisor')
            coefficients = [Fraction(formula.get(d, 0)) for d in divisors]
            step.update(coefficients=[[d, c] for d, c in formula.items()],
                        check=_verify(divisors, coefficients=coefficients))
        step['version'] = _digest(step)
        steps.append(step)
    if {tuple(s['added']) for s in steps if 'coefficients' in s} != set(pairs):
        raise ValueError('missing recovery certificate')
    report = {
        'model': model, 'collisions': rows, 'local': _local_fiber(),
        'same_base': _same_base(rows), 'minimum_pairs': list(map(list, pairs)), 'steps': steps,
        'budget': {'max_extra_counts': 2, 'stages': len(PLAN)}, 'stop': 'plan_complete',
        'environment': {'python': sys.version.split()[0], 'platform': sys.platform,
                        'checker_sha256_lf': sha256_hex(Path(engine.__file__).read_text(
                            encoding='utf-8').encode('utf-8'))},
        'command': 'python -B -m research.swarm.divisor_observations',
    }
    report['receipt_sha256'] = _digest(report)
    return report


if __name__ == '__main__':
    write_output(run(), None)

"""Replay eight public #11 F3 points. No participant input or grading changes."""
from __future__ import annotations

import json
import platform
import re
from fractions import Fraction
from math import isqrt
from pathlib import Path

from research.swarm import swarm_cli

CASES = (
    (9, '0.3333333333333333', 'explicit'),
    (95, '0.10259783520851541', 'explicit'),
    (64, '0.125', 'explicit'),
    (64, '0.25', 'explicit'),
    (64, '0.5', 'explicit'),
    (64, '0.125', 'effective_unspecified'),
    (64, '0.125', 'ineffective'),
    (9, '0.33333333333333334', 'explicit'),
)


def partial_sums(limit: int) -> list[int]:
    """Sum of L(floor(n/j)) over j=1..n counts the squares in [1,n]."""
    totals = [0]
    for n in range(1, limit + 1):
        totals.append(isqrt(n) - sum(totals[n // j] for j in range(2, n + 1)))
    return totals


def replay(n: int, text: str, kind: str = 'explicit') -> dict:
    """Keep the original F3 verdict alongside two exact, single-point comparisons."""
    if type(n) is not int or not 2 <= n <= 95:
        raise ValueError('example range is 2..95')
    if not isinstance(text, str) or not re.fullmatch(r'[01](?:\.[0-9]{1,18})?', text):
        raise ValueError('expected a small nonnegative decimal coefficient')
    if kind not in ('explicit', 'effective_unspecified', 'ineffective'):
        raise ValueError('unknown threshold kind')
    explicit = kind == 'explicit'
    stored = float(text)
    candidate = {
        'quantifiers': f'for m = {n}' if explicit else 'for all sufficiently large integers m',
        'hypotheses_used': [], 'n0_kind': kind, 'n0': n if explicit else None,
        'parameter_domain': {'lower': n, 'upper': n} if explicit else {'lower': 2},
        'predicate': {'kind': 'liouville_partial_sum_bound', 'max_abs_coeff_sqrt': stored},
    }
    original = swarm_cli.check_witness(candidate, {'n': n})
    total = partial_sums(n)[n]

    def gap(c: Fraction) -> int:
        # Nonnegative c, so squaring preserves the comparison, including equality.
        return (total * c.denominator) ** 2 - n * c.numerator ** 2

    decimal_gap = gap(Fraction(text))
    stored_gap = gap(Fraction.from_float(stored))
    point = 'violated' if decimal_gap > 0 else 'satisfied'
    if (decimal_gap > 0) != (stored_gap > 0):
        point = 'ambiguous'
    if original.get('observed') != abs(total):
        comparison = 'check_partial_sum'
    elif point == 'ambiguous':
        comparison = 'check_coefficient'
    elif not explicit:
        comparison = 'finite_only'
    elif original['verdict'] == 'strict_counterexample':
        comparison = 'agrees' if point == 'violated' else 'false_alarm'
    elif original['verdict'] == 'no_counterexample_found':
        comparison = 'missed_violation' if point == 'violated' else 'agrees'
    else:
        comparison = 'unresolved'
    return {
        'n': n, 'coefficient_text': text, 'stored_ratio': list(stored.as_integer_ratio()),
        'candidate': candidate, 'original': original, 'sum': total,
        'decimal_gap': decimal_gap, 'stored_gap': stored_gap,
        'point': point, 'comparison': comparison,
    }


def report() -> dict:
    rows = [replay(*case) for case in CASES]
    return {
        'python': platform.python_implementation() + ' ' + platform.python_version(),
        'checker_sha256': swarm_cli.sha256_hex(Path(swarm_cli.__file__).read_bytes()),
        'rows_sha256': swarm_cli.sha256_hex(swarm_cli.canonical_bytes(rows)),
        'rows': rows,
    }


if __name__ == '__main__':
    print(json.dumps(report(), indent=2, sort_keys=True, allow_nan=False))

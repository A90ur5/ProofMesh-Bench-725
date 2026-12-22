"""Finite, deduplicated k=10,d=9 window enumeration for #39."""

from __future__ import annotations

from collections import defaultdict
from math import isqrt
from typing import Any

K = 10
D = 9
NMAX = 500


def is_prime(value: int) -> bool:
    if value < 2:
        return False
    if value % 2 == 0:
        return value == 2
    return all(value % divisor for divisor in range(3, isqrt(value) + 1, 2))


def run() -> dict[str, Any]:
    """Enumerate even n through NMAX and check split plus leakage exponent bound."""
    primes = [value for value in range(2, NMAX + 1) if is_prime(value)]
    witnesses_checked = 0
    alpha_rows = 0
    leakage_rows = 0
    witness_surplus = 0
    examples: list[list[Any]] = []
    even_count = 0

    for n in range(4, NMAX + 1, 2):
        even_count += 1
        alpha: dict[int, list[tuple[int, int]]] = defaultdict(list)
        leakage: dict[int, list[tuple[int, int]]] = defaultdict(list)
        goldbach_rows: set[int] = set()
        for p in primes:
            if p > n:
                break
            remainder = n - p
            if is_prime(remainder):
                goldbach_rows.add(p)
            if remainder < 2:
                continue

            for r in [1, *primes]:
                if r > remainder:
                    break
                if remainder % r:
                    continue
                q = remainder // r
                if not is_prime(q) or r**K > q**D:
                    continue
                alpha[p].append((r, q))
                witnesses_checked += 1
                if r != 1:
                    leakage[p].append((r, q))

        alpha_rows += len(alpha)
        leakage_rows += len(leakage)
        witness_surplus += sum(max(0, len(rows) - 1) for rows in alpha.values())
        assert set(alpha) == goldbach_rows | set(leakage)
        assert not (goldbach_rows & set(leakage))
        for p, pairs in leakage.items():
            assert all(r < q and r**19 <= (n - p) ** 9 for r, q in pairs)
            if len(examples) < 5:
                examples.append([n, p, list(pairs[0])])

    return {
        "Nmax": NMAX,
        "even_n_count": even_count,
        "k": K,
        "d": D,
        "witnesses_checked": witnesses_checked,
        "alpha_distinct_p_rows": alpha_rows,
        "leakage_distinct_p_rows": leakage_rows,
        "duplicate_witnesses_collapsed": witness_surplus,
        "leakage_examples_n_p_r_q": examples,
    }

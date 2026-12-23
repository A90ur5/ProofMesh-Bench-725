"""Exact, small-cutoff regressions for the joint sieve in issue #32 B4."""

from dataclasses import dataclass
from fractions import Fraction
from math import isqrt, prod


@dataclass(frozen=True)
class Sample:
    cutoff: int
    selected: tuple[int, ...]
    base: Fraction
    first_order: Fraction
    total: Fraction
    product: Fraction


def forbidden_count(n: int, q: int) -> int:
    """Count x mod a prime q with q dividing x(n - x²)."""
    if n % q == 0:
        return 1
    if q == 2:
        return 2
    return 3 if pow(n, (q - 1) // 2, q) == 1 else 1


def sieve_sample(n: int) -> Sample:
    """Evaluate a small example using only divisors up to floor(n**(1/8))."""
    if n < 2:
        raise ValueError("expected n >= 2")
    cutoff = isqrt(isqrt(isqrt(n)))
    weights = {}
    for q in range(2, cutoff + 1):
        if any(q % k == 0 for k in range(2, isqrt(q) + 1)):
            continue
        nu = forbidden_count(n, q)
        if nu == q:
            raise ValueError(f"all classes forbidden at q={q}")
        weights[q] = Fraction(nu, q - nu)

    # Extend a snapshot once per prime, so only squarefree d <= z occur.
    base = {1: Fraction(1)}
    actual = {1: Fraction(1)}
    for q, weight in weights.items():
        for d in list(base):
            if d * q <= cutoff:
                base[d * q] = base[d] / (q - 1)
                actual[d * q] = actual[d] * weight

    baseline = sum(base.values())
    selected = tuple(q for q, h in weights.items() if q * q <= cutoff and h > base[q])
    first_order = baseline
    for q in selected:
        # Mark just one prime q. The remaining m uses baseline factors only.
        mass = sum(b for m, b in base.items() if q * m <= cutoff and m % q)
        first_order += (weights[q] - base[q]) * mass

    # Negative control only. This product also includes divisors above z.
    product = prod((1 + h for h in weights.values()), start=Fraction(1))
    return Sample(cutoff, selected, baseline, first_order, sum(actual.values()), product)


if __name__ == "__main__":
    for n in (6**8, 25**8 - 1, 25**8 + 1, 49**8 + 23):
        row = sieve_sample(n)
        print(f"n={n} floor_z={row.cutoff} selected={row.selected} "
              f"B={row.base} L={row.first_order} G={row.total} product={row.product}")

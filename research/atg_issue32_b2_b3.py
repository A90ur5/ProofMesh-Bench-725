"""Issue #32. Finite B2 regression and an abstract B3 counterexample, offline."""

from math import fsum, isqrt, log, sqrt
from typing import NamedTuple

LIMIT = 10_000
TOLERANCE = 1e-12


def prime_power_bases(limit: int) -> list[int]:
    """At q**a (q prime, a >= 1) store q. Zero denotes zero Mangoldt weight."""
    base = [0] * (limit + 1)
    for q in range(2, limit + 1):
        if any(q % d == 0 for d in range(2, isqrt(q) + 1)):
            continue
        m = q
        while m <= limit:
            base[m] = q
            m *= q
    return base


class Sample(NamedTuple):
    n: int
    rows: list[tuple[int, int, int]]  # (p, n - p**2, prime base or 0)
    total: float
    bound: float


def b2_samples() -> list[Sample]:
    """Compute T directly, without assuming the mod-3 restriction on complements."""
    base = prime_power_bases(LIMIT)
    primes = [p for p in range(2, isqrt(LIMIT) + 1) if base[p] == p]
    samples = []
    for n in range(4, LIMIT + 1, 6):
        rows = [(p, n - p*p, base[n - p*p]) for p in primes if p*p <= n]
        total = fsum(log(p) * log(q) for p, _, q in rows if q)
        bound = log(n)**2 + log(3) * log(n)
        samples.append(Sample(n, rows, total, bound))
    return samples


def b3_counterexample(n: int) -> tuple[float, float]:
    """Abstract sequences T*=0, D*=S. These are not the arithmetic T and D."""
    return 0.0, sqrt(n) * log(n)


def main() -> None:
    samples = b2_samples()
    for s in samples:
        if s.n in (4, 10, 52):
            print(f"n={s.n} rows={s.rows} T={s.total:.9f} B={s.bound:.9f}")
    failures = sum(s.total > s.bound + TOLERANCE for s in samples)
    peak = max(samples, key=lambda s: s.total / s.bound)
    print(f"B2 samples={len(samples)} violations={failures} "
          f"max_T_over_B={peak.total / peak.bound:.9f} n={peak.n}")

    # At this even n the omitted upper bound already fails. The limiting
    # obstruction follows from the exact ratios T*/S=0 and D*/S=1 for all n>1.
    n = 2**60
    t, d = b3_counterexample(n)
    loss = log(n)**2
    error = 4 * (n**(1/3) + 2) * loss
    print(f"B3 abstract n=2^60 lower={t - loss <= d} upper={d <= 2*t + error}")
    print("Only D=o(S) => T=o(S) remains. Missing D <= 2T + E.")
    print("Goldbach also needs an independent coprime mass bound P >= c*S (c > 0).")


if __name__ == "__main__":
    main()

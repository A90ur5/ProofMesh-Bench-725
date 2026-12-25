"""Issue #32 B5. Exact finite examples for small kernels and prime cutoffs."""

from fractions import Fraction
from math import isqrt, lcm, prod


def cutoff(n: int) -> int:
    """Floor of the sixteenth root, including at exact prime powers."""
    return isqrt(isqrt(isqrt(isqrt(n))))


def split_primes(n: int, bound: int) -> tuple[int, ...]:
    """Primes 5 <= p <= bound for which n is a nonzero square mod p."""
    return tuple(p for p in range(5, bound + 1, 2)
                 if all(p % i for i in range(3, isqrt(p) + 1, 2))
                 and pow(n, (p - 1) // 2, p) == 1)


def prime_sum(n: int, bound: int) -> Fraction:
    return sum((Fraction(1, p) for p in split_primes(n, bound)), Fraction())


def multiplier(d: int, a: int, x: int, y: int) -> int:
    """Delete split primes through y and double r until d*r**2 >= x."""
    if not 1 <= d <= x or y < 0:
        raise ValueError('expected 1 <= d <= x and y >= 0')
    if any(d % (i * i) == 0 for i in range(2, isqrt(d) + 1)):
        raise ValueError('expected a squarefree kernel')
    if a not in (0, 2) or (a == 2 and d % 3 != 2):
        raise ValueError('incompatible residue class')
    r = (6 if a == 0 else 2) * prod(split_primes(d, y))
    while d * r**2 < x:
        r *= 2
    return r


def character(d: int, m: int) -> int:
    """Jacobi symbol on positive odd m, extended by zero to even m."""
    if m <= 0:
        raise ValueError('expected m > 0')
    if m % 2 == 0:
        return 0
    sign = 1
    p = 3
    while m > 1:
        if p * p > m:
            p = m
        while m % p == 0:
            value = pow(d, (p - 1) // 2, p)
            sign *= -1 if value == p - 1 else value
            m //= p
        p += 2
    return sign


def period_inner(d: int, e: int) -> int:
    """Sum over one common period. Use tiny positive d, e only."""
    return sum(character(d, m) * character(e, m) for m in range(1, 8 * lcm(d, e) + 1))


if __name__ == '__main__':
    for d, a in ((6, 0), (14, 2)):
        r = multiplier(d, a, 5**16, 5)
        n = d * r**2
        b = cutoff(n)
        print(f'd={d} r={r} n={n} mod6={n % 6} cutoff={b} '
              f'kernel={prime_sum(d, b)} H={prime_sum(n, b)}')
    for d, e in ((5, 10), (5, 5), (1, 4)):
        print(f'd={d} e={e} period_sum={period_inner(d, e)}')

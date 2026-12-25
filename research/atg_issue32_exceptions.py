"""Small exact checks for #32 B4/B5. Logarithms are illustrative only."""
from fractions import Fraction as F
from math import comb, gcd, isqrt, log, prod

from .atg_issue32_b4 import forbidden_count, sieve_sample


def _cutoff(n):
    if type(n) is not int or n < 2 or n % 6 not in (0, 2):
        raise ValueError('expected a positive integer congruent to 0 or 2 mod 6')
    return isqrt(isqrt(isqrt(n)))


def _prime(q):
    return all(q % d for d in range(2, isqrt(q) + 1))


def short_primes(n):
    """True short set, using six integer square roots in all."""
    w = isqrt(isqrt(isqrt(_cutoff(n))))
    if w > 1000:
        raise ValueError('small regression only')
    return tuple(q for q in range(5, w + 1) if _prime(q) and forbidden_count(n, q) == 3)


def _check(n, selected):
    z = _cutoff(n)
    for q in selected:
        if not (type(q) is int and 5 <= q <= min(z, 1000) and _prime(q)
                and forbidden_count(n, q) == 3):
            raise ValueError('invalid increment prime')
    if len(set(selected)) != len(selected):
        raise ValueError('duplicate prime')
    return z


def log_bound(n, selected):
    """General signed lower bound, including the truncation cost."""
    _check(n, selected)
    factor = prod((1 + F(2, q - 3) for q in selected), start=F(1))
    cost = sum(2 * log(q) / (q - 1) for q in selected)
    return factor, factor * (log(n) / 8 - cost)


def expansion(n, selected):
    """Exact retained terms Delta(d) B_d(z/d), for tiny examples only."""
    z = _check(n, selected)
    if z > 100 or len(selected) > 8:
        raise ValueError('small regression only')
    base = {1: F(1)}
    for q in range(2, z + 1):
        if _prime(q):
            base.update({m * q: b / (q - 1) for m, b in base.items() if m * q <= z})
    delta = {1: F(1)}
    for q in selected:
        inc = F(3, q - 3) - F(1, q - 1)
        delta.update({d * q: weight * inc for d, weight in delta.items()})
    return {d: weight * sum(b for m, b in base.items() if m * d <= z and gcd(m, d) == 1)
            for d, weight in delta.items()}


def centered(n, q):
    """Nonzero-square indicator minus its mean for an odd prime q >= 5."""
    return int(pow(n, (q - 1) // 2, q) == 1) - F(q - 1, 2 * q)


def mixed(a, count, i, j):
    return sum(centered(n, 5)**i * centered(n, 7)**j
               for n in range(a, a + 6 * count, 6)) / count


def block_moment(a, count, order):
    return sum((centered(n, 5) / 5 + centered(n, 7) / 7)**order
               for n in range(a, a + 6 * count, 6)) / count


def independent_moment(order):
    """Binomial expansion with two independent Bernoulli variables."""
    def local(q, r):
        c = F(q - 1, 2 * q)
        return (c * (1 - c)**r + (1 - c) * (-c)**r) / q**r

    return sum(comb(order, i) * local(5, i) * local(7, order - i) for i in range(order + 1))


if __name__ == '__main__':
    for n in (5**64 - 1, 5**64 + 1, 7**64 + 85):
        primes = short_primes(n)
        print(f'short={primes} factor={log_bound(n, primes)[0]}')
    for n in (7**8 + 85, 35**8 + 1):
        row = sieve_sample(n)
        selected = (5, 7)  # deliberately wider for the two small sieve checks
        factor, bound = log_bound(n, selected)
        term = expansion(n, selected)[35]
        print(f'z_floor={row.cutoff} term35={term} G={row.total} '
              f'signed={bound:.6f} no_cost={factor * log(n) / 8:.6f}')
    for a in (0, 2):
        print(f'a={a} full={mixed(a, 35, 1, 1)} partial={mixed(a, 36, 1, 1)} '
              f'cubic={mixed(a, 35, 3, 3)} sixth={block_moment(a, 35, 6)}')

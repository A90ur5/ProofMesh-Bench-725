"""Issue #32 B5. Finite checks for the Selberg-weighted moment and character sums."""
from collections import Counter
from fractions import Fraction as F
from itertools import product
from math import gcd, isqrt, lcm


def weights(z: int) -> tuple[F, dict[int, F]]:
    """Invert y_r = mu(r)/(phi(r) G) on the squarefree indices up to z."""
    if z < 1:
        raise ValueError('expected z >= 1')
    # Extend the table once per prime, using only previously formed products.
    mu = {1: 1}
    phi = {1: 1}
    for p in range(2, z + 1):
        if any(p % j == 0 for j in range(2, isqrt(p) + 1)):
            continue
        for r in list(mu):
            if r * p <= z:
                mu[r * p] = -mu[r]
                phi[r * p] = phi[r] * (p - 1)
    g = sum(F(1, phi[r]) for r in mu)
    y = {r: F(mu[r], phi[r]) / g for r in mu}
    return g, {h: h * sum(mu[r // h] * y[r] for r in mu if r % h == 0) for h in mu}


def weight(m: int, coeff: dict[int, F]) -> F:
    return sum(value for h, value in coeff.items() if m % h == 0) ** 2


def symbol(d: int, m: int) -> int:
    """Jacobi symbol on odd positive m, with value zero on even m."""
    if m < 1:
        raise ValueError('expected m >= 1')
    if m % 2 == 0:
        return 0
    sign = 1
    d %= m
    while d:
        while d % 2 == 0:
            d //= 2
            if m % 8 in (3, 5):
                sign = -sign
        if d % 4 == m % 4 == 3:
            sign = -sign
        d, m = m % d, d
    return sign if m == 1 else 0


def unit_inner(d: int, e: int, q: int) -> int:
    """Restrict both characters to units of the same small modulus."""
    return sum(symbol(d, a) * symbol(e, a) for a in range(1, q) if gcd(a, q) == 1)


def gram(d: int, e: int, coeff: dict[int, F], lo: int, hi: int, *, harmonic=True) -> F:
    """Expand the sieve square first. The test computes the direct sum instead."""
    total = F()
    for h, a in coeff.items():
        for j, b in coeff.items():
            step = lcm(h, j)
            factor = a * b * symbol(d, step) * symbol(e, step)
            if factor:
                total += factor * sum(F(symbol(d, t) * symbol(e, t), step * t if harmonic else 1)
                                      for t in range(lo // step + 1, hi // step + 1))
    return total


def example() -> dict[str, F]:
    """Toy block with k=2. Parameters exercise the identities only."""
    g, coeff = weights(3)
    kernels = (2, 3, 5, 6)
    primes = (5, 7, 11)
    counts = Counter(p * q for p, q in product(primes, repeat=2))
    if any(weight(m, coeff) != 1 for m in counts):
        raise ValueError('sieve changed the product support')
    norm2 = sum(F(c * c, m) for m, c in counts.items())
    moment = F()
    for d in kernels:
        s = sum(F(symbol(d, p), p) for p in primes)
        projection = sum(F(c * symbol(d, m), m) for m, c in counts.items())
        if projection != s * s:
            raise ValueError('product expansion failed')
        moment += projection ** 2
    bound = max(sum(abs(gram(d, e, coeff, 16, 121)) for e in kernels) for d in kernels)
    if moment > bound * norm2:
        raise ValueError('moment exceeds the Gram row bound')
    return {'G': g, 'norm2': norm2, 'moment': moment, 'row_bound': bound}


if __name__ == '__main__':
    for name, value in example().items():
        print(f'{name}={value}')
    print('unit_inner(2,3;48)=', unit_inner(2, 3, 48))
    print('unit_inner(2,8;128)=', unit_inner(2, 8, 128))
    print('W(25), z=5:', weight(25, weights(5)[1]))

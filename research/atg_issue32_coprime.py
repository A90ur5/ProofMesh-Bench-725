"""#32 B3: public regression for ordered coprime von Mangoldt pairs, n >= 2."""
from collections import Counter
from dataclasses import dataclass, field
from math import fsum, gcd, log, sqrt


@dataclass
class Terms:
    """An entry (p, q): k represents k log(p) log(q), with p <= q."""
    p_all: Counter = field(default_factory=Counter)
    p_cp: Counter = field(default_factory=Counter)
    d_all: Counter = field(default_factory=Counter)
    d_cp: Counter = field(default_factory=Counter)
    primes_cp: Counter = field(default_factory=Counter)
    t: Counter = field(default_factory=Counter)
    a: Counter = field(default_factory=Counter)
    b: Counter = field(default_factory=Counter)
    overlap: Counter = field(default_factory=Counter)


def power_table(limit):
    """Map each positive-weight integer up to limit to its prime and exponent."""
    composite = bytearray(limit + 1)
    powers = {}
    for p in range(2, limit + 1):
        if composite[p]:
            continue
        for multiple in range(p * p, limit + 1, p):
            composite[multiple] = 1
        value, exponent = p, 1
        while value <= limit:
            powers[value] = p, exponent
            value *= p
            exponent += 1
    return powers


def counts(n, powers):
    """Visit ordered pairs directly, then independently project from the left."""
    row = Terms()
    for left in range(1, n):
        right = n - left
        if left not in powers or right not in powers:
            continue
        p, i = powers[left]
        q, j = powers[right]
        key = min(p, q), max(p, q)
        row.p_all[key] += 1
        if i > 1 or j > 1:
            row.d_all[key] += 1
        if gcd(left, right) == 1:
            row.p_cp[key] += 1
            if i == j == 1:
                row.primes_cp[key] += 1
            else:
                row.d_cp[key] += 1
            if i > 1 and j > 1:
                row.overlap[key] += 1

    for left, (p, exponent) in powers.items():
        if exponent == 1 or left > n or n - left not in powers:
            continue
        q, _ = powers[n - left]
        key = min(p, q), max(p, q)
        if exponent == 2:
            row.t[key] += 1
        if n % p:
            projection = row.a if exponent == 2 else row.b
            projection[key] += 1
    return row


def omitted(n, powers):
    """Compute three losses via the largest power of each prime divisor below n."""
    total, defect, square = Counter(), Counter(), Counter()
    for p, exp in powers.values():
        if exp != 1 or p >= n or n % p:
            continue
        high = p
        while high * p < n:
            high *= p
        low = n - high
        if low > high or low not in powers or powers[low][0] != p:
            continue
        key = p, p
        total[key] = 1 if low == high else 2
        if high > p:
            defect[key] = total[key]
        if p * p in (low, high):
            square[key] = 1
    return total, defect, square


def weight(terms):
    return fsum(k * log(p) * log(q) for (p, q), k in terms.items())


def check(n, powers, row):
    """Compare exact integer multiplicities before evaluating floating-point bounds."""
    total, defect, square = omitted(n, powers)
    projection = row.a + row.b
    identities = {
        'total loss': row.p_all == row.p_cp + total,
        'defect loss': row.d_all == row.d_cp + defect,
        'square loss': row.t == row.a + square,
        'coprime split': row.p_cp == row.primes_cp + row.d_cp,
        'overlap': row.d_cp + row.overlap == projection + projection,
    }
    for name, valid in identities.items():
        if not valid:
            raise ArithmeticError(f'n={n}: {name}')
    t, d, ell = weight(row.t), weight(row.d_cp), log(n) ** 2
    eps = 1e-12
    if not (weight(defect) <= weight(total) + eps and weight(total) <= ell + eps
            and weight(square) <= ell / 2 + eps
            and t - ell / 2 - eps <= d <= 2 * t + 2 * n ** (1 / 3) * ell + eps):
        raise ArithmeticError(f'n={n}: bound')


def without_lower_bound(n):
    """Abstract sequences, independent of the arithmetic counts."""
    scale, ell = sqrt(n) * log(n), log(n) ** 2
    t, d = scale, 0
    upper = d <= 2 * t + 4 * (n ** (1 / 3) + 2) * ell
    lower = t - ell <= d
    return upper, lower, t / scale, d / scale


if __name__ == '__main__':
    limit = 2048
    table = power_table(limit)
    for n in range(2, limit + 1):
        row = counts(n, table)
        check(n, table, row)
        if n in (4, 6, 8, 18, 34):
            print(f'n={n} D_all={dict(row.d_all)} D_cp={dict(row.d_cp)} T={dict(row.t)}')
    print(f'{limit - 1} integers checked (2..{limit}), no mismatches')
    print('abstract n=64 (upper, lower, T/S, D/S):', without_lower_bound(64))

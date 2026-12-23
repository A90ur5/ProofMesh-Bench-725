"""Issue #31 A4. Compare two tiny reflection windows with global prime rows."""

from math import isqrt

from research.front2.tensor_sandbox import (
    build_arithmetic_weights,
    build_reflection_slice,
    relative_gap,
    tensor_rigidity_metrics,
)


def least_factor(m: int) -> int:
    """Return the smallest prime factor of m >= 2, or m itself for primes."""
    return next((d for d in range(2, isqrt(m) + 1) if m % d == 0), m)


def first_coordinates(n: int) -> tuple[set[int], set[int]]:
    """Ordered prime-pair rows and leakage rows for (k, d) = (1, 2) only."""
    pairs, leak = set(), set()
    for p in range(2, n - 1):  # n - p must be at least 2
        if least_factor(p) != p:
            continue
        m = n - p
        r = least_factor(m)
        if r == m:
            pairs.add(p)
        else:
            q = m // r
            # The smaller factor r always satisfies r <= q <= q**2 here.
            if least_factor(q) == q:
                leak.add(p)
    return pairs, leak


def reflection(n: int, scale: int) -> tuple[list[list[float]], dict]:
    """Use the sandbox grid and metrics for the 4-by-4 examples below."""
    weights = build_arithmetic_weights(n + 10, rough_z1=5, rough_z2=7)['lambda_true']
    matrix = build_reflection_slice(weights, n, window=4, scale_y=scale)
    return matrix, tensor_rigidity_metrics(matrix)


if __name__ == '__main__':
    for n in (136, 138):
        pairs, leak = first_coordinates(n)
        print(f'n={n} A={len(pairs | leak)} pairs={len(pairs)} L={len(leak)}')
        ranks = []
        for scale in (1, 2):
            matrix, metrics = reflection(n, scale)
            support = [(i, j) for i, row in enumerate(matrix, 1)
                       for j, value in enumerate(row, 1) if value]
            ranks.append(metrics['normalized_stable_rank'])
            print(f"  s={scale} support={support} mass={metrics['total_mass']} "
                  f"stable_norm={ranks[-1]} mod_norm={metrics['normalized_algebraic_rank']}")
        print(f'  gap={relative_gap(*ranks)}')

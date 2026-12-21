//! Compact segmented arithmetic basis, Dirichlet convolution, and exact
//! Vaughan four-term identity decomposition.
//!
//! Memory layout is 6 bytes per integer up to `MAX_SUPPORTED_N = 10^8`:
//! * `spf_cap: Vec<u16>` (`0` for primes and `n < 2`; otherwise smallest prime
//!   factor, which is always `<= 10^4` for composite `n <= 10^8`);
//! * `mu: Vec<i8>` (Möbius function `μ(n) ∈ {-1, 0, 1}`);
//! * `lambda: Vec<i8>` (Liouville function `λ(n) = (-1)^Ω(n)`);
//! * `big_omega: Vec<u8>` (`Ω(n)`, total prime factors with multiplicity);
//! * `small_omega: Vec<u8>` (`ω(n)`, distinct prime factors).

use crate::{isqrt_u32, sha256_hex, CoreError, CoreResult, Deadline};
use serde::Serialize;
use sha2::{Digest, Sha256};

pub const MAX_SUPPORTED_N: u32 = 100_000_000;
pub const DEFAULT_BLOCK_SIZE: usize = 1 << 18;
pub const MAX_BLOCK_SIZE: usize = 1 << 24;

/// Compact arithmetic tables covering `[0, limit]`.
#[derive(Clone, Debug)]
pub struct ArithmeticBasis {
    limit: u32,
    spf_cap: Vec<u16>,
    mu: Vec<i8>,
    lambda: Vec<i8>,
    big_omega: Vec<u8>,
    small_omega: Vec<u8>,
}

impl ArithmeticBasis {
    /// Build compact tables with the default segmented block size.
    pub fn build(limit: u32, deadline: &Deadline) -> CoreResult<Self> {
        Self::build_with_block(limit, DEFAULT_BLOCK_SIZE, deadline)
    }

    /// Build compact tables with an explicit block size (used by boundary tests).
    pub fn build_with_block(
        limit: u32,
        block_size: usize,
        deadline: &Deadline,
    ) -> CoreResult<Self> {
        if limit > MAX_SUPPORTED_N {
            return Err(CoreError::Invalid(format!(
                "limit {limit} exceeds MAX_SUPPORTED_N={MAX_SUPPORTED_N}"
            )));
        }
        if block_size == 0 || block_size > MAX_BLOCK_SIZE {
            return Err(CoreError::Invalid(format!(
                "block_size {block_size} must be in 1..={MAX_BLOCK_SIZE}"
            )));
        }
        deadline.check("arithmetic basis setup")?;

        let len = limit as usize + 1;
        let mut spf_cap = vec![0u16; len];
        let mut mu = vec![0i8; len];
        let mut lambda = vec![0i8; len];
        let mut big_omega = vec![0u8; len];
        let mut small_omega = vec![0u8; len];

        if limit >= 1 {
            mu[1] = 1;
            lambda[1] = 1;
        }
        if limit < 2 {
            return Ok(Self {
                limit,
                spf_cap,
                mu,
                lambda,
                big_omega,
                small_omega,
            });
        }

        // Base sieve up to floor(sqrt(limit)).
        let root = isqrt_u32(limit);
        let mut composite = vec![false; root as usize + 1];
        let mut base_primes: Vec<u32> = Vec::new();
        for c in 2..=root {
            deadline.check("base prime sieve")?;
            if composite[c as usize] {
                continue;
            }
            base_primes.push(c);
            let sq = c as u64 * c as u64;
            if sq <= root as u64 {
                let mut m = sq as usize;
                while m <= root as usize {
                    composite[m] = true;
                    m += c as usize;
                }
            }
        }

        // Segmented sieve over [2, limit].
        let mut lo: u32 = 2;
        while lo <= limit {
            deadline.check("segmented arithmetic block")?;
            let hi = (lo as u64 + block_size as u64 - 1).min(limit as u64) as u32;
            let seg_len = (hi - lo) as usize + 1;
            let mut rem: Vec<u32> = (lo..=hi).collect();
            let mut seg_spf = vec![0u16; seg_len];
            let mut seg_mu = vec![1i8; seg_len];
            let mut seg_lambda = vec![1i8; seg_len];
            let mut seg_big = vec![0u8; seg_len];
            let mut seg_small = vec![0u8; seg_len];

            for &p in &base_primes {
                let p64 = p as u64;
                if p64 * p64 > hi as u64 {
                    break;
                }
                let mut first = (lo as u64).div_ceil(p64) * p64;
                if first < p64 * p64 {
                    first = p64 * p64;
                }
                if first > hi as u64 {
                    continue;
                }
                let mut m = first;
                let mut ticks: usize = 0;
                while m <= hi as u64 {
                    let idx = (m - lo as u64) as usize;
                    if seg_spf[idx] == 0 {
                        seg_spf[idx] = p as u16;
                    }
                    let mut mult = 0u8;
                    while rem[idx].is_multiple_of(p) {
                        rem[idx] /= p;
                        mult = mult.saturating_add(1);
                        seg_lambda[idx] = -seg_lambda[idx];
                    }
                    if mult >= 1 {
                        seg_small[idx] = seg_small[idx].saturating_add(1);
                        seg_big[idx] = seg_big[idx].saturating_add(mult);
                        if mult >= 2 {
                            seg_mu[idx] = 0;
                        } else {
                            seg_mu[idx] = -seg_mu[idx];
                        }
                    }
                    ticks += 1;
                    if ticks & 0x0fff == 0 {
                        deadline.check("segmented arithmetic marking")?;
                    }
                    m += p64;
                }
            }

            for off in 0..seg_len {
                let idx = lo as usize + off;
                let mut m_val = seg_mu[off];
                let mut l_val = seg_lambda[off];
                let mut b_val = seg_big[off];
                let mut s_val = seg_small[off];
                if rem[off] > 1 {
                    m_val = -m_val;
                    l_val = -l_val;
                    b_val = b_val.saturating_add(1);
                    s_val = s_val.saturating_add(1);
                }
                spf_cap[idx] = seg_spf[off];
                mu[idx] = m_val;
                lambda[idx] = l_val;
                big_omega[idx] = b_val;
                small_omega[idx] = s_val;
            }

            lo = hi + 1;
        }

        Ok(Self {
            limit,
            spf_cap,
            mu,
            lambda,
            big_omega,
            small_omega,
        })
    }

    pub fn limit(&self) -> u32 {
        self.limit
    }

    pub fn table_bytes(&self) -> usize {
        self.spf_cap.len() * std::mem::size_of::<u16>()
            + self.mu.len()
            + self.lambda.len()
            + self.big_omega.len()
            + self.small_omega.len()
    }

    #[inline]
    pub fn is_prime(&self, n: u32) -> bool {
        n >= 2 && n <= self.limit && self.spf_cap[n as usize] == 0
    }

    #[inline]
    pub fn smallest_prime_factor(&self, n: u32) -> u32 {
        if n < 2 || n > self.limit {
            return n;
        }
        let c = self.spf_cap[n as usize];
        if c == 0 {
            n
        } else {
            u32::from(c)
        }
    }

    /// Largest prime factor `P⁺(n)` via `spf` factorization (`0` for `n < 2`).
    pub fn largest_prime_factor(&self, mut n: u32) -> u32 {
        if n < 2 || n > self.limit {
            return 0;
        }
        let mut last = 0u32;
        while n > 1 {
            let p = self.smallest_prime_factor(n);
            last = p;
            while n.is_multiple_of(p) {
                n /= p;
            }
        }
        last
    }

    /// `z`-rough predicate: `n >= 2` and `P⁻(n) > z`.
    #[inline]
    pub fn is_rough(&self, n: u32, z: u32) -> bool {
        n >= 2 && n <= self.limit && self.smallest_prime_factor(n) > z
    }

    /// `y`-smooth predicate: `n == 1` or `P⁺(n) <= y`.
    pub fn is_smooth(&self, n: u32, y: u32) -> bool {
        if n == 1 {
            return true;
        }
        if n < 1 || n > self.limit {
            return false;
        }
        let p_plus = self.largest_prime_factor(n);
        p_plus != 0 && p_plus <= y
    }

    #[inline]
    pub fn mu(&self, n: u32) -> i8 {
        if n <= self.limit {
            self.mu[n as usize]
        } else {
            0
        }
    }

    #[inline]
    pub fn lambda(&self, n: u32) -> i8 {
        if n <= self.limit {
            self.lambda[n as usize]
        } else {
            0
        }
    }

    #[inline]
    pub fn big_omega(&self, n: u32) -> u8 {
        if n <= self.limit {
            self.big_omega[n as usize]
        } else {
            0
        }
    }

    #[inline]
    pub fn small_omega(&self, n: u32) -> u8 {
        if n <= self.limit {
            self.small_omega[n as usize]
        } else {
            0
        }
    }

    /// Exact von Mangoldt function `Λ(n)`: `ln(p)` if `n = p^k` (`k >= 1`), else `0`.
    pub fn von_mangoldt(&self, n: u32) -> f64 {
        if n < 2 || n > self.limit {
            return 0.0;
        }
        let p = self.smallest_prime_factor(n);
        let mut x = n;
        while x.is_multiple_of(p) {
            x /= p;
        }
        if x == 1 {
            (p as f64).ln()
        } else {
            0.0
        }
    }

    /// Prime-only log weight `θ_p(n)`: `ln(n)` for primes, else `0`.
    #[inline]
    pub fn prime_log(&self, n: u32) -> f64 {
        if self.is_prime(n) {
            (n as f64).ln()
        } else {
            0.0
        }
    }

    /// Divisor count `d(n)` via `spf` factorization (`0` for `n == 0`).
    pub fn divisor_count(&self, mut n: u32) -> u32 {
        if n == 0 || n > self.limit {
            return 0;
        }
        let mut total = 1u32;
        while n > 1 {
            let p = self.smallest_prime_factor(n);
            let mut e = 0u32;
            while n.is_multiple_of(p) {
                n /= p;
                e += 1;
            }
            total *= e + 1;
        }
        total
    }

    /// Euler totient `φ(n)` via `spf` factorization (`0` for `n == 0`).
    pub fn euler_phi(&self, mut n: u32) -> u32 {
        if n == 0 || n > self.limit {
            return 0;
        }
        let mut res = n;
        while n > 1 {
            let p = self.smallest_prime_factor(n);
            while n.is_multiple_of(p) {
                n /= p;
            }
            res = res / p * (p - 1);
        }
        res
    }

    pub fn prime_count(&self) -> usize {
        (2..=self.limit).filter(|&n| self.is_prime(n)).count()
    }

    pub fn fingerprint(&self) -> String {
        let mut hasher = Sha256::new();
        hasher.update(b"pm-math-core/arithmetic/v1\0");
        hasher.update(self.limit.to_le_bytes());
        for &v in &self.spf_cap {
            hasher.update(v.to_le_bytes());
        }
        for &v in &self.mu {
            hasher.update([v as u8]);
        }
        for &v in &self.lambda {
            hasher.update([v as u8]);
        }
        for &v in &self.big_omega {
            hasher.update([v]);
        }
        for &v in &self.small_omega {
            hasher.update([v]);
        }
        sha256_hex(&hasher.finalize())
    }
}

/// Exact Dirichlet convolution `(f * g)(n) = Σ_{d | n} f(d) g(n/d)` on `[0, limit]`.
pub fn dirichlet_conv_f64(f: &[f64], g: &[f64], limit: usize) -> CoreResult<Vec<f64>> {
    dirichlet_conv_f64_with_deadline(f, g, limit, &Deadline::none())
}

/// Deadline-aware variant of [`dirichlet_conv_f64`] with periodic cooperative timeout checks.
pub fn dirichlet_conv_f64_with_deadline(
    f: &[f64],
    g: &[f64],
    limit: usize,
    deadline: &Deadline,
) -> CoreResult<Vec<f64>> {
    if f.len() <= limit || g.len() <= limit {
        return Err(CoreError::Invalid(format!(
            "dirichlet_conv_f64 slices too short for limit={limit}"
        )));
    }
    deadline.check("dirichlet_conv_f64")?;
    let mut out = vec![0.0f64; limit + 1];
    for d in 1..=limit {
        if d & 0x0fff == 0 {
            deadline.check("dirichlet_conv_f64")?;
        }
        let fd = f[d];
        if fd == 0.0 {
            continue;
        }
        let max_q = limit / d;
        for q in 1..=max_q {
            let gq = g[q];
            if gq != 0.0 {
                out[d * q] += fd * gq;
            }
        }
    }
    Ok(out)
}

/// Exact integer Dirichlet convolution on `[0, limit]`.
pub fn dirichlet_conv_i64(f: &[i64], g: &[i64], limit: usize) -> CoreResult<Vec<i64>> {
    if f.len() <= limit || g.len() <= limit {
        return Err(CoreError::Invalid(format!(
            "dirichlet_conv_i64 slices too short for limit={limit}"
        )));
    }
    let mut out = vec![0i64; limit + 1];
    for d in 1..=limit {
        let fd = f[d];
        if fd == 0 {
            continue;
        }
        let max_q = limit / d;
        for q in 1..=max_q {
            let gq = g[q];
            if gq != 0 {
                let prod = fd
                    .checked_mul(gq)
                    .ok_or_else(|| CoreError::Overflow("dirichlet_conv_i64 mul".into()))?;
                out[d * q] = out[d * q]
                    .checked_add(prod)
                    .ok_or_else(|| CoreError::Overflow("dirichlet_conv_i64 add".into()))?;
            }
        }
    }
    Ok(out)
}

/// Result of exact four-term Vaughan decomposition:
/// `Λ(n) = Λ₁(n) + Λ₂(n) - Λ₃(n) + Λ₄(n)` for every `1 <= n <= limit`.
#[derive(Clone, Debug, Serialize)]
pub struct VaughanSummary {
    pub limit: u32,
    pub u: u32,
    pub v: u32,
    pub max_abs_residual: f64,
    pub worst_n: u32,
    pub identity_verified: bool,
    pub sum_lambda: f64,
    pub sum_t1: f64,
    pub sum_t2: f64,
    pub sum_t3: f64,
    pub sum_t4: f64,
    pub basis_fingerprint: String,
}

#[derive(Clone, Debug)]
pub struct VaughanDecomposition {
    pub lambda: Vec<f64>,
    pub t1: Vec<f64>,
    pub t2: Vec<f64>,
    pub t3: Vec<f64>,
    pub t4: Vec<f64>,
    pub summary: VaughanSummary,
}

/// Compute exact Vaughan identity terms for `1 <= n <= limit`:
/// * `Λ₁ = Λ_{≤U}`
/// * `Λ₂ = μ_{≤V} * log`
/// * `Λ₃ = (Λ_{≤U} * μ_{≤V}) * 1`
/// * `Λ₄ = Λ_{>U} * (μ_{>V} * 1)`
///
/// Proof check: since `Λ * 1 = log`,
/// `Λ₁ + Λ₂ - Λ₃ + Λ₄ = Λ_{≤U} + (μ_{≤V} * Λ * 1) - (Λ_{≤U} * μ_{≤V} * 1) + (Λ_{>U} * μ_{>V} * 1)`
/// `= Λ_{≤U} + Λ_{>U} * (μ_{≤V} * 1 + μ_{>V} * 1) = Λ_{≤U} + Λ_{>U} * ε = Λ`.
pub fn vaughan_decomposition(
    basis: &ArithmeticBasis,
    limit: u32,
    u: u32,
    v: u32,
    deadline: &Deadline,
) -> CoreResult<VaughanDecomposition> {
    if limit == 0 || limit > basis.limit() {
        return Err(CoreError::Invalid(format!(
            "vaughan limit {limit} must be in 1..={}",
            basis.limit()
        )));
    }
    if u == 0 || v == 0 {
        return Err(CoreError::Invalid(
            "vaughan cutoffs u, v must be >= 1".into(),
        ));
    }
    deadline.check("vaughan setup")?;

    let n_max = limit as usize;
    let mut lam = vec![0.0f64; n_max + 1];
    let mut lam_le_u = vec![0.0f64; n_max + 1];
    let mut lam_gt_u = vec![0.0f64; n_max + 1];
    let mut mu_le_v = vec![0.0f64; n_max + 1];
    let mut mu_gt_v = vec![0.0f64; n_max + 1];
    let mut log_vec = vec![0.0f64; n_max + 1];
    let mut ones = vec![1.0f64; n_max + 1];
    ones[0] = 0.0;

    for n in 1..=n_max {
        let lv = basis.von_mangoldt(n as u32);
        lam[n] = lv;
        if (n as u32) <= u {
            lam_le_u[n] = lv;
        } else {
            lam_gt_u[n] = lv;
        }
        let mv = f64::from(basis.mu(n as u32));
        if (n as u32) <= v {
            mu_le_v[n] = mv;
        } else {
            mu_gt_v[n] = mv;
        }
        log_vec[n] = (n as f64).ln();
    }
    deadline.check("vaughan vectors")?;

    let t1 = lam_le_u.clone();
    let t2 = dirichlet_conv_f64_with_deadline(&mu_le_v, &log_vec, n_max, deadline)?;
    let lam_u_mu_v = dirichlet_conv_f64_with_deadline(&lam_le_u, &mu_le_v, n_max, deadline)?;
    let t3 = dirichlet_conv_f64_with_deadline(&lam_u_mu_v, &ones, n_max, deadline)?;
    let mu_gt_v_ones = dirichlet_conv_f64_with_deadline(&mu_gt_v, &ones, n_max, deadline)?;
    let t4 = dirichlet_conv_f64_with_deadline(&lam_gt_u, &mu_gt_v_ones, n_max, deadline)?;
    deadline.check("vaughan convolutions")?;

    let mut max_abs = 0.0f64;
    let mut worst_n = 1u32;
    let (mut sum_l, mut sum_1, mut sum_2, mut sum_3, mut sum_4) = (0.0, 0.0, 0.0, 0.0, 0.0);
    for n in 1..=n_max {
        let recon = t1[n] + t2[n] - t3[n] + t4[n];
        let diff = (lam[n] - recon).abs();
        if diff > max_abs {
            max_abs = diff;
            worst_n = n as u32;
        }
        sum_l += lam[n];
        sum_1 += t1[n];
        sum_2 += t2[n];
        sum_3 += t3[n];
        sum_4 += t4[n];
    }

    let summary = VaughanSummary {
        limit,
        u,
        v,
        max_abs_residual: max_abs,
        worst_n,
        identity_verified: max_abs < 1e-11,
        sum_lambda: sum_l,
        sum_t1: sum_1,
        sum_t2: sum_2,
        sum_t3: sum_3,
        sum_t4: sum_4,
        basis_fingerprint: basis.fingerprint(),
    };

    Ok(VaughanDecomposition {
        lambda: lam,
        t1,
        t2,
        t3,
        t4,
        summary,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn classical_identities_hold() {
        let basis = ArithmeticBasis::build(500, &Deadline::none()).unwrap();
        let n_max = 500usize;
        let mut mu = vec![0i64; n_max + 1];
        let mut ones_i = vec![1i64; n_max + 1];
        ones_i[0] = 0;
        let mut phi = vec![0i64; n_max + 1];
        let mut lam = vec![0.0f64; n_max + 1];
        let mut ones_f = vec![1.0f64; n_max + 1];
        ones_f[0] = 0.0;

        for n in 1..=n_max {
            mu[n] = i64::from(basis.mu(n as u32));
            phi[n] = i64::from(basis.euler_phi(n as u32));
            lam[n] = basis.von_mangoldt(n as u32);
        }

        // μ * 1 = ε
        let mu_1 = dirichlet_conv_i64(&mu, &ones_i, n_max).unwrap();
        assert_eq!(mu_1[1], 1);
        assert!(mu_1[2..].iter().all(|&x| x == 0));

        // φ * 1 = id
        let phi_1 = dirichlet_conv_i64(&phi, &ones_i, n_max).unwrap();
        for (n, &val) in phi_1.iter().enumerate().skip(1) {
            assert_eq!(val, n as i64);
        }

        // Λ * 1 = log
        let lam_1 = dirichlet_conv_f64(&lam, &ones_f, n_max).unwrap();
        for (n, &val) in lam_1.iter().enumerate().skip(1) {
            assert!((val - (n as f64).ln()).abs() < 1e-12);
        }

        // Prime powers and complete multiplicativity of λ
        assert!((basis.von_mangoldt(8) - 2.0f64.ln()).abs() < 1e-14);
        assert_eq!(basis.von_mangoldt(6), 0.0);
        assert_eq!(basis.big_omega(12), 3);
        assert_eq!(basis.small_omega(12), 2);
        assert_eq!(basis.divisor_count(12), 6);
        assert_eq!(basis.largest_prime_factor(84), 7);
        assert!(basis.is_smooth(12, 3));
        assert!(!basis.is_smooth(14, 3));
        assert!(basis.is_rough(35, 4));
        assert!(!basis.is_rough(35, 5));
        assert_eq!(basis.lambda(12), basis.lambda(3) * basis.lambda(4));
    }

    #[test]
    fn block_boundaries_are_invariant() {
        let a = ArithmeticBasis::build_with_block(10_000, 17, &Deadline::none()).unwrap();
        let b = ArithmeticBasis::build_with_block(10_000, 1024, &Deadline::none()).unwrap();
        assert_eq!(a.fingerprint(), b.fingerprint());
    }

    #[test]
    fn vaughan_identity_residual_below_1e11() {
        let basis = ArithmeticBasis::build(2_000, &Deadline::none()).unwrap();
        for (u, v) in [(1, 1), (5, 7), (12, 13), (20, 25), (44, 44)] {
            let dec = vaughan_decomposition(&basis, 2_000, u, v, &Deadline::none()).unwrap();
            assert!(
                dec.summary.identity_verified,
                "u={u}, v={v}, max_abs={}",
                dec.summary.max_abs_residual
            );
            assert!(dec.summary.max_abs_residual < 1e-11);
        }
    }

    #[test]
    fn dirichlet_conv_respects_expired_deadline() {
        let f = vec![1.0f64; 65];
        let g = vec![1.0f64; 65];
        let expired = Deadline::from_duration(std::time::Duration::ZERO);
        let err = dirichlet_conv_f64_with_deadline(&f, &g, 64, &expired).unwrap_err();
        assert!(matches!(err, CoreError::Timeout(_)), "unexpected: {err:?}");
    }
}

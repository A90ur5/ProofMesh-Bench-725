//! Pure-Rust Radix-2 FFT, reflected convolution, Type II bilinear evaluation,
//! exponential-sum major/minor arc energy decomposition, and Gate 1 parity
//! spectrum evaluation.

use crate::adversary::ParityControlSuite;
use crate::arithmetic::ArithmeticBasis;
use crate::{CoreError, CoreResult, Deadline};
use serde::Serialize;
use std::f64::consts::PI;

/// Maximum allowed major-arc denominator cutoff `q_max` to bound per-bin scan work.
pub const MAX_MAJOR_ARC_Q: u32 = 10_000;

/// Lightweight complex number in IEEE-754 `f64`.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Complex64 {
    pub re: f64,
    pub im: f64,
}

impl Complex64 {
    #[inline]
    pub fn new(re: f64, im: f64) -> Self {
        Self { re, im }
    }

    #[inline]
    pub fn norm_sq(self) -> f64 {
        self.re * self.re + self.im * self.im
    }
}

impl std::ops::Add for Complex64 {
    type Output = Self;
    #[inline]
    fn add(self, o: Self) -> Self {
        Self::new(self.re + o.re, self.im + o.im)
    }
}

impl std::ops::Sub for Complex64 {
    type Output = Self;
    #[inline]
    fn sub(self, o: Self) -> Self {
        Self::new(self.re - o.re, self.im - o.im)
    }
}

impl std::ops::Mul for Complex64 {
    type Output = Self;
    #[inline]
    fn mul(self, o: Self) -> Self {
        Self::new(
            self.re * o.re - self.im * o.im,
            self.re * o.im + self.im * o.re,
        )
    }
}

/// Iterative Cooley–Tukey Radix-2 FFT in place.
///
/// Forward (`inverse == false`): `X[k] = Σ_{j} x[j] * exp(-2πi j k / M)`.
/// Inverse (`inverse == true`):  `x[j] = (1/M) * Σ_{k} X[k] * exp(+2πi j k / M)`.
pub fn fft_in_place(buf: &mut [Complex64], inverse: bool) -> CoreResult<()> {
    fft_in_place_with_deadline(buf, inverse, &Deadline::none())
}

/// Deadline-aware variant of [`fft_in_place`] with periodic cooperative timeout checks.
pub fn fft_in_place_with_deadline(
    buf: &mut [Complex64],
    inverse: bool,
    deadline: &Deadline,
) -> CoreResult<()> {
    let m = buf.len();
    if m == 0 || !m.is_power_of_two() {
        return Err(CoreError::Invalid(format!(
            "FFT buffer length {m} must be a non-zero power of two"
        )));
    }
    deadline.check("fft setup")?;
    if m == 1 {
        return Ok(());
    }

    // Bit-reversal permutation.
    let mut j = 0usize;
    for i in 1..m {
        if i & 0x3fff == 0 {
            deadline.check("fft bit-reversal")?;
        }
        let mut bit = m >> 1;
        while j & bit != 0 {
            j ^= bit;
            bit >>= 1;
        }
        j ^= bit;
        if i < j {
            buf.swap(i, j);
        }
    }

    let sign = if inverse { 1.0 } else { -1.0 };
    let mut len = 2usize;
    while len <= m {
        deadline.check("fft stage")?;
        let ang = sign * 2.0 * PI / (len as f64);
        let w_len = Complex64::new(ang.cos(), ang.sin());
        let half = len >> 1;
        for start in (0..m).step_by(len) {
            if start & 0x3fff == 0 {
                deadline.check("fft butterfly")?;
            }
            let mut w = Complex64::new(1.0, 0.0);
            for offset in 0..half {
                let u = buf[start + offset];
                let v = buf[start + offset + half] * w;
                buf[start + offset] = u + v;
                buf[start + offset + half] = u - v;
                w = w * w_len;
            }
        }
        len <<= 1;
    }

    if inverse {
        let inv_m = 1.0 / (m as f64);
        for x in buf.iter_mut() {
            x.re *= inv_m;
            x.im *= inv_m;
        }
    }
    Ok(())
}

/// Batch reflected convolution `(f ⋆ g)(N) = Σ_{a+b=N} f(a) g(b)` via FFT.
///
/// Output has length `f.len() + g.len() - 1` (or empty if either input is empty).
pub fn reflected_convolution_fft(f: &[f64], g: &[f64]) -> CoreResult<Vec<f64>> {
    reflected_convolution_fft_with_deadline(f, g, &Deadline::none())
}

/// Deadline-aware variant of [`reflected_convolution_fft`].
pub fn reflected_convolution_fft_with_deadline(
    f: &[f64],
    g: &[f64],
    deadline: &Deadline,
) -> CoreResult<Vec<f64>> {
    if f.is_empty() || g.is_empty() {
        return Ok(Vec::new());
    }
    let out_len = f.len() + g.len() - 1;
    let m = out_len.next_power_of_two();
    let mut fa = vec![Complex64::default(); m];
    let mut fb = vec![Complex64::default(); m];
    for (i, &v) in f.iter().enumerate() {
        fa[i].re = v;
    }
    for (i, &v) in g.iter().enumerate() {
        fb[i].re = v;
    }
    fft_in_place_with_deadline(&mut fa, false, deadline)?;
    fft_in_place_with_deadline(&mut fb, false, deadline)?;
    for i in 0..m {
        fa[i] = fa[i] * fb[i];
    }
    fft_in_place_with_deadline(&mut fa, true, deadline)?;
    Ok(fa.into_iter().take(out_len).map(|c| c.re).collect())
}

/// Exact single-point reflected inner product:
/// `Σ_{1 <= m < n, 1 <= n + shift - m < g.len()} f(m) g(n + shift - m)`.
pub fn reflected_dot(f: &[f64], g: &[f64], n: usize, shift: isize) -> f64 {
    let mut acc = 0.0f64;
    let g_len = g.len() as isize;
    let upper = n.min(f.len());
    for (m, &fm) in f.iter().enumerate().take(upper).skip(1) {
        let idx = n as isize + shift - m as isize;
        if idx >= 1 && idx < g_len {
            acc += fm * g[idx as usize];
        }
    }
    acc
}

/// Exact Type II bilinear reflected evaluation:
/// `Σ_{m >= 1} Σ_{k >= 1, m*k < n} α(m) β(k) target(n - m*k)`.
pub fn bilinear_type2_reflected(alpha: &[f64], beta: &[f64], target: &[f64], n: usize) -> f64 {
    if n < 2 || target.is_empty() {
        return 0.0;
    }
    let mut acc = 0.0f64;
    let m_max = alpha.len().min(n);
    let k_max_global = beta.len();
    let t_len = target.len();
    for (m, &am) in alpha.iter().enumerate().take(m_max).skip(1) {
        if am == 0.0 {
            continue;
        }
        let k_limit = ((n - 1) / m).min(k_max_global.saturating_sub(1));
        for (k, &bk) in beta.iter().enumerate().take(k_limit + 1).skip(1) {
            if bk == 0.0 {
                continue;
            }
            let r = n - m * k;
            if r < t_len {
                acc += am * bk * target[r];
            }
        }
    }
    acc
}

fn gcd_u32(mut a: u32, mut b: u32) -> u32 {
    while b != 0 {
        let t = a % b;
        a = b;
        b = t;
    }
    a
}

/// Major-arc predicate on the FFT grid `α = k / M`:
/// `∃ 1 <= q <= min(q_max, MAX_MAJOR_ARC_Q), gcd(a, q) = 1` with `|α - a/q| <= q_cap / (q * N)`.
pub fn is_major_arc(k: usize, m: usize, n: u32, q_max: u32) -> bool {
    let q_cap = q_max.min(MAX_MAJOR_ARC_Q);
    if q_cap == 0 || m == 0 || n == 0 {
        return false;
    }
    let alpha = (k as f64) / (m as f64);
    let n_f = n as f64;
    let qm_f = q_cap as f64;
    for q in 1..=q_cap {
        let q_f = q as f64;
        let a = (alpha * q_f).round() as i64;
        if a < 0 {
            continue;
        }
        let a_mod = (a as u32) % q;
        if q > 1 && gcd_u32(a_mod, q) != 1 {
            continue;
        }
        let diff = (alpha - (a as f64) / q_f).abs();
        if diff <= qm_f / (q_f * n_f) {
            return true;
        }
    }
    false
}

/// Exponential-sum spectrum summary split into major and minor arcs.
#[derive(Clone, Debug, Serialize)]
pub struct MinorArcReport {
    pub weight_label: String,
    pub n: u32,
    pub fft_grid_m: usize,
    pub q_max: u32,
    pub shift_len: u32,
    pub major_bins: usize,
    pub minor_bins: usize,
    pub total_l2_energy: f64,
    pub major_arc_l2: f64,
    pub minor_arc_l2: f64,
    pub parseval_time_domain_l2: f64,
    pub parseval_abs_error: f64,
    pub minor_arc_share: f64,
    pub minor_arc_joint_g2_energy: f64,
    pub minor_arc_peak_abs_s: f64,
    pub g2_zero_abs: f64,
}

/// Compute `S_f(k/M) = Σ_{n<=N} f(n) e(n k / M)` and short two-power sum
/// `G₂(k/M) = Σ_{j=1}^L e(2^j k / M)` on grid `M = next_pow2(2*N)`.
///
/// Parseval identity: `(1/M) Σ_{k=0}^{M-1} |S_f(k/M)|² == Σ_{n<=N} f(n)²`.
pub fn compute_minor_arc_energy(
    weight_label: &str,
    f: &[f64],
    n: u32,
    q_max: u32,
    shift_len: u32,
    deadline: &Deadline,
) -> CoreResult<MinorArcReport> {
    if n < 16 || f.len() <= n as usize {
        return Err(CoreError::Invalid(format!(
            "minor arc input slice too short for n={n}"
        )));
    }
    if q_max == 0 || q_max > MAX_MAJOR_ARC_Q {
        return Err(CoreError::Invalid(format!(
            "q_max must be in 1..={MAX_MAJOR_ARC_Q}, got {q_max}"
        )));
    }
    if shift_len == 0 || shift_len > 30 {
        return Err(CoreError::Invalid(
            "shift_len must be in 1..=30 so 2^L fits cleanly".into(),
        ));
    }
    deadline.check("minor arc setup")?;

    let m = ((n as usize) * 2).next_power_of_two();
    let mut s_buf = vec![Complex64::default(); m];
    let mut time_l2 = 0.0f64;
    for (idx, &val) in f.iter().enumerate().take(n as usize + 1).skip(1) {
        s_buf[idx].re = val;
        time_l2 += val * val;
    }
    // Note: e(+2πi n k / M) corresponds to M * IFFT(f)[k].
    fft_in_place_with_deadline(&mut s_buf, true, deadline)?;
    let m_f = m as f64;
    for c in &mut s_buf {
        c.re *= m_f;
        c.im *= m_f;
    }
    deadline.check("minor arc fft")?;

    // Compute G₂(k/M) directly (shift_len <= 30, fast even for large M).
    let mut major_bins = 0usize;
    let mut minor_bins = 0usize;
    let mut major_l2 = 0.0f64;
    let mut minor_l2 = 0.0f64;
    let mut joint_g2 = 0.0f64;
    let mut peak_abs_s = 0.0f64;
    let mut g2_zero_abs = 0.0f64;

    let inv_m = 1.0 / m_f;
    let two_pi_over_m = 2.0 * PI * inv_m;
    let shifts: Vec<u64> = (1..=shift_len).map(|j| 1u64 << j).collect();

    for (k, s_val) in s_buf.iter().enumerate() {
        if k & 0x0fff == 0 {
            deadline.check("minor arc scan")?;
        }
        let s_sq = s_val.norm_sq();
        let mut g2 = Complex64::default();
        for &sh in &shifts {
            let phase = two_pi_over_m * (((sh * k as u64) % (m as u64)) as f64);
            g2.re += phase.cos();
            g2.im += phase.sin();
        }
        if k == 0 {
            g2_zero_abs = g2.norm_sq().sqrt();
        }
        if is_major_arc(k, m, n, q_max) {
            major_bins += 1;
            major_l2 += s_sq * inv_m;
        } else {
            minor_bins += 1;
            minor_l2 += s_sq * inv_m;
            joint_g2 += s_sq * g2.norm_sq() * inv_m;
            let abs_s = s_sq.sqrt();
            if abs_s > peak_abs_s {
                peak_abs_s = abs_s;
            }
        }
    }

    let total_l2 = major_l2 + minor_l2;
    let minor_share = if total_l2 > 0.0 {
        minor_l2 / total_l2
    } else {
        0.0
    };

    Ok(MinorArcReport {
        weight_label: weight_label.to_string(),
        n,
        fft_grid_m: m,
        q_max,
        shift_len,
        major_bins,
        minor_bins,
        total_l2_energy: total_l2,
        major_arc_l2: major_l2,
        minor_arc_l2: minor_l2,
        parseval_time_domain_l2: time_l2,
        parseval_abs_error: (total_l2 - time_l2).abs(),
        minor_arc_share: minor_share,
        minor_arc_joint_g2_energy: joint_g2,
        minor_arc_peak_abs_s: peak_abs_s,
        g2_zero_abs,
    })
}

#[derive(Clone, Debug, Serialize)]
pub struct ControlSpectrumRow {
    pub label: String,
    pub support_count: usize,
    pub total_mass: f64,
    pub even_samples: usize,
    pub mean_normalized_corr: f64,
    pub std_normalized_corr: f64,
    pub max_abs_normalized_corr: f64,
}

#[derive(Clone, Debug, Serialize)]
pub struct ParitySpectrumReport {
    pub limit: u32,
    pub rough_z: u32,
    pub small_cutoff: u32,
    pub eval_even_from: u32,
    pub eval_even_to: u32,
    pub rows: Vec<ControlSpectrumRow>,
    pub basis_fingerprint: String,
}

/// Evaluate the full Gate 1 parity control suite against `λ(N - m)` over all
/// even `N ∈ [max(100, limit/2), limit]` in `O(N log N)` via FFT.
pub fn evaluate_parity_spectrum(
    basis: &ArithmeticBasis,
    rough_z: u32,
    small_cutoff: u32,
    deadline: &Deadline,
) -> CoreResult<ParitySpectrumReport> {
    let limit = basis.limit();
    if limit < 100 {
        return Err(CoreError::Invalid(
            "parity spectrum requires limit >= 100".into(),
        ));
    }
    let suite = ParityControlSuite::build(basis, rough_z, small_cutoff)?;
    let n_max = limit as usize;
    let mut lam_vec = vec![0.0f64; n_max + 1];
    for (n, slot) in lam_vec.iter_mut().enumerate().skip(1) {
        *slot = f64::from(basis.lambda(n as u32));
    }

    let even_from = {
        let half = (limit / 2).max(100);
        if half.is_multiple_of(2) {
            half
        } else {
            half + 1
        }
    };
    let even_to = if limit.is_multiple_of(2) {
        limit
    } else {
        limit - 1
    };

    let mut rows = Vec::new();
    for w in suite.all_vectors() {
        deadline.check("parity spectrum fft")?;
        let conv = reflected_convolution_fft_with_deadline(&w.values, &lam_vec, deadline)?;
        let mut sum = 0.0f64;
        let mut sum_sq = 0.0f64;
        let mut max_abs = 0.0f64;
        let mut count = 0usize;
        let mut n = even_from;
        while n <= even_to {
            let norm_corr = conv[n as usize] / (n as f64);
            sum += norm_corr;
            sum_sq += norm_corr * norm_corr;
            let a = norm_corr.abs();
            if a > max_abs {
                max_abs = a;
            }
            count += 1;
            n += 2;
        }
        let mean = if count > 0 { sum / count as f64 } else { 0.0 };
        let var = if count > 0 {
            (sum_sq / count as f64 - mean * mean).max(0.0)
        } else {
            0.0
        };
        rows.push(ControlSpectrumRow {
            label: w.label(),
            support_count: w.support_count,
            total_mass: w.total_mass,
            even_samples: count,
            mean_normalized_corr: mean,
            std_normalized_corr: var.sqrt(),
            max_abs_normalized_corr: max_abs,
        });
    }

    Ok(ParitySpectrumReport {
        limit,
        rough_z,
        small_cutoff,
        eval_even_from: even_from,
        eval_even_to: even_to,
        rows,
        basis_fingerprint: basis.fingerprint(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::adversary::{build_weight_vector, ControlKind, Normalization};

    #[test]
    fn fft_reflected_convolution_matches_direct_dot() {
        let basis = ArithmeticBasis::build(300, &Deadline::none()).unwrap();
        let lam_w =
            build_weight_vector(&basis, ControlKind::VonMangoldt, Normalization::Raw).unwrap();
        let mut liouv = vec![0.0f64; 301];
        for (n, s) in liouv.iter_mut().enumerate().skip(1) {
            *s = f64::from(basis.lambda(n as u32));
        }
        let conv = reflected_convolution_fft(&lam_w.values, &liouv).unwrap();
        for n in (100..=300).step_by(2) {
            let direct = reflected_dot(&lam_w.values, &liouv, n, 0);
            assert!(
                (conv[n] - direct).abs() < 1e-9,
                "n={n}: fft={} direct={direct}",
                conv[n]
            );
        }
    }

    #[test]
    fn bilinear_type2_matches_bruteforce() {
        let alpha = vec![0.0, 1.0, -1.0, 0.5, 2.0, -0.5, 1.5];
        let beta = vec![0.0, 2.0, 1.0, -1.0, 0.5, 1.0];
        let target = vec![0.0, -1.0, 1.0, -1.0, 1.0, -1.0, 1.0, -1.0, 1.0, -1.0, 1.0];
        let n = 10usize;
        let got = bilinear_type2_reflected(&alpha, &beta, &target, n);
        let mut expected = 0.0;
        for (m, &am) in alpha.iter().enumerate().skip(1) {
            for (k, &bk) in beta.iter().enumerate().skip(1) {
                if m * k < n {
                    expected += am * bk * target[n - m * k];
                }
            }
        }
        assert!((got - expected).abs() < 1e-12);
    }

    #[test]
    fn minor_arc_energy_obeys_parseval_and_g2_zero() {
        let basis = ArithmeticBasis::build(512, &Deadline::none()).unwrap();
        let lam_w =
            build_weight_vector(&basis, ControlKind::VonMangoldt, Normalization::Raw).unwrap();
        let rep =
            compute_minor_arc_energy("von_mangoldt", &lam_w.values, 512, 8, 6, &Deadline::none())
                .unwrap();
        assert!(
            rep.parseval_abs_error < 1e-7,
            "parseval_abs_error={}",
            rep.parseval_abs_error
        );
        assert!((rep.major_arc_l2 + rep.minor_arc_l2 - rep.total_l2_energy).abs() < 1e-12);
        assert!((rep.g2_zero_abs - 6.0).abs() < 1e-12);
        assert_eq!(rep.major_bins + rep.minor_bins, rep.fft_grid_m);
    }

    #[test]
    fn minor_arc_rejects_excessive_q_max() {
        let basis = ArithmeticBasis::build(64, &Deadline::none()).unwrap();
        let lam_w =
            build_weight_vector(&basis, ControlKind::VonMangoldt, Normalization::Raw).unwrap();
        let err = compute_minor_arc_energy(
            "von_mangoldt",
            &lam_w.values,
            64,
            MAX_MAJOR_ARC_Q + 1,
            4,
            &Deadline::none(),
        )
        .unwrap_err();
        assert!(matches!(err, CoreError::Invalid(_)), "unexpected: {err:?}");
    }

    #[test]
    fn fft_respects_expired_deadline() {
        let mut buf = vec![Complex64::new(1.0, 0.0); 16];
        let expired = Deadline::from_duration(std::time::Duration::ZERO);
        let err = fft_in_place_with_deadline(&mut buf, false, &expired).unwrap_err();
        assert!(matches!(err, CoreError::Timeout(_)), "unexpected: {err:?}");
    }
}

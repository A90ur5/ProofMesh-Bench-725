//! Hardy-Littlewood exceptional-set variance, discrete 4th-moment Parseval
//! verification, and Linnik short-shift 2-power variance transfer (`pm-math-core`
//! Math Engine v4, Track-I / Frontline I).
//!
//! Computes exact finite-`N` quantities using the shared `ArithmeticBasis`,
//! pure-Rust Radix-2 FFT (`correlate::fft_in_place` / `reflected_convolution_fft`),
//! and Gate 1 mass-matched rough-even Liouville control `Λ̃₋`:
//! * Twin-prime constant `C_2` and Hardy-Littlewood singular series `S(2m)`;
//! * Goldbach representation `R_2(2m) = (Λ ⋆ Λ)(2m)` vs `M(2m) = S(2m) * 2m`;
//! * Exact discrete 4th-moment Parseval identity:
//!   `(1/M) * Σ_k |S_Λ(k/M)|^4 = Σ_t R_2(t)^2` (zero wraparound for `M > 2N`);
//! * Empirical exceptional-set counts `E_emp(N; δ)` and normalized Chebyshev bounds
//!   for `δ ∈ {0.10, 0.25, 0.50}`;
//! * Short-shift 2-power representation `R_Linnik(2m; K) = Σ_{k=0}^K Λ(2m - 2^k)`
//!   on `(N/2, N]` matching the variance decomposition in
//!   `docs/research/short2_finite_variance_transfer.signature`.
//!
//! Honest boundary: finite-`N` variance and Parseval checks do NOT prove the
//! binary Goldbach conjecture unconditionally.

use crate::adversary::{build_weight_vector, ControlKind, Normalization};
use crate::arithmetic::ArithmeticBasis;
use crate::correlate::{fft_in_place, reflected_convolution_fft, Complex64};
use crate::{sha256_hex, CoreError, CoreResult, Deadline};
use serde::Serialize;

pub const MIN_EXCEPTIONAL_N: u32 = 64;
pub const MAX_EXCEPTIONAL_N: u32 = 50_000;
pub const MIN_ROUGH_Z: u32 = 5;
pub const MAX_ROUGH_Z: u32 = 64;
pub const MIN_LINNIK_K: u32 = 2;
pub const MAX_LINNIK_K: u32 = 16;

/// Well-known high-precision reference value for the twin-prime constant `C_2`.
pub const TWIN_PRIME_CONST_REF: f64 = 0.660_161_815_846_869_6;

#[derive(Clone, Copy, Debug)]
pub struct ExceptionalSetConfig {
    pub n: u32,
    pub rough_z: u32,
    pub linnik_k: u32,
}

#[derive(Clone, Debug, Serialize)]
pub struct ExceptionalThresholdRow {
    pub delta: f64,
    pub empirical_count: usize,
    pub empirical_fraction: f64,
    pub chebyshev_rel_bound: f64,
    pub chebyshev_bound_holds: bool,
    pub rough_even_empirical_count: usize,
    pub rough_even_chebyshev_rel_bound: f64,
    pub rough_chebyshev_bound_holds: bool,
}

#[derive(Clone, Debug, Serialize)]
pub struct LinnikShortShiftSummary {
    pub window_kind: String,
    pub window_odd_count: usize,
    pub requested_power_count: usize,
    pub effective_power_count: usize,
    pub nonzero_hit_count: usize,
    pub nonzero_hit_rate: f64,
    pub first_shift_diag_share: f64,
    pub mean_r: f64,
    pub diag_sum: f64,
    pub offdiag_sum: f64,
    pub total_second_moment: f64,
    pub variance_sum: f64,
    pub variance_per_odd: f64,
    pub normalized_mean_vs_effective_powers: f64,
    pub variance_identity_abs_err: f64,
    pub variance_identity_holds: bool,
}

#[derive(Clone, Debug, Serialize)]
pub struct ExceptionalSetReport {
    pub n: u32,
    pub rough_z: u32,
    pub linnik_k: u32,
    pub basis_fingerprint: String,
    pub even_count: usize,
    pub twin_prime_const_partial: f64,
    pub twin_prime_const_ref: f64,
    pub twin_prime_const_abs_err: f64,
    pub fft_size: usize,
    pub fourth_moment_freq: f64,
    pub fourth_moment_time: f64,
    pub fourth_moment_rel_err: f64,
    pub parseval_fourth_holds: bool,
    pub mean_rel_error_lambda: f64,
    pub l2_error_sq_lambda: f64,
    pub l2_rel_error_sq_lambda: f64,
    pub l2_error_sq_rough_even: f64,
    pub rough_to_lambda_l2_ratio: f64,
    pub worst_even_n: u32,
    pub worst_even_ratio: f64,
    pub thresholds: Vec<ExceptionalThresholdRow>,
    pub linnik_short_shift: LinnikShortShiftSummary,
    pub honest_scope: String,
    pub report_sha256: String,
}

fn validate_config(cfg: ExceptionalSetConfig) -> CoreResult<()> {
    if !(MIN_EXCEPTIONAL_N..=MAX_EXCEPTIONAL_N).contains(&cfg.n) {
        return Err(CoreError::Invalid(format!(
            "n must be in {MIN_EXCEPTIONAL_N}..={MAX_EXCEPTIONAL_N}, got {}",
            cfg.n
        )));
    }
    if !(MIN_ROUGH_Z..=MAX_ROUGH_Z).contains(&cfg.rough_z) || cfg.rough_z > cfg.n {
        return Err(CoreError::Invalid(format!(
            "rough_z must be in {MIN_ROUGH_Z}..=min({MAX_ROUGH_Z}, n), got {}",
            cfg.rough_z
        )));
    }
    if !(MIN_LINNIK_K..=MAX_LINNIK_K).contains(&cfg.linnik_k) {
        return Err(CoreError::Invalid(format!(
            "linnik_k must be in {MIN_LINNIK_K}..={MAX_LINNIK_K}, got {}",
            cfg.linnik_k
        )));
    }
    Ok(())
}

/// Compute Hardy-Littlewood singular series `S(2m)` for all `2m <= n` using
/// the partial twin-prime product `C_2(n) = Π_{2 < p <= n} (1 - 1/(p-1)^2)`.
fn compute_singular_series(
    basis: &ArithmeticBasis,
    n: usize,
    deadline: &Deadline,
) -> CoreResult<(f64, Vec<f64>)> {
    let mut c2 = 1.0f64;
    let mut odd_primes: Vec<usize> = Vec::new();
    for p in 3..=n {
        if (p & 0x03ff) == 0 {
            deadline.check("twin-prime constant product")?;
        }
        if basis.is_prime(p as u32) {
            let pm1 = (p - 1) as f64;
            c2 *= 1.0 - 1.0 / (pm1 * pm1);
            odd_primes.push(p);
        }
    }
    if !c2.is_finite() || c2 <= 0.0 {
        return Err(CoreError::Overflow("non-finite twin-prime constant".into()));
    }

    // Initialize S(2m) = 2 * C_2 for every even integer 2m in [4, n], then
    // multiply multiples of each odd prime p by (p - 1) / (p - 2).
    let half = n / 2;
    let mut series = vec![0.0f64; half + 1];
    for val in series.iter_mut().skip(2) {
        *val = 2.0 * c2;
    }
    for (idx, &p) in odd_primes.iter().enumerate() {
        if (idx & 0x00ff) == 0 {
            deadline.check("singular series prime sieve")?;
        }
        if p > half {
            break;
        }
        let factor = (p - 1) as f64 / (p - 2) as f64;
        let mut m = p;
        while m <= half {
            if m >= 2 {
                series[m] *= factor;
            }
            m += p;
        }
    }
    Ok((c2, series))
}

/// Evaluate Hardy-Littlewood exceptional-set variance, 4th-moment Parseval
/// identity, and Linnik short-shift 2-power variance decomposition.
pub fn evaluate_exceptional_set(
    basis: &ArithmeticBasis,
    cfg: ExceptionalSetConfig,
    deadline: &Deadline,
) -> CoreResult<ExceptionalSetReport> {
    validate_config(cfg)?;
    if basis.limit() < cfg.n {
        return Err(CoreError::Invalid(format!(
            "basis limit {} is smaller than requested n={}",
            basis.limit(),
            cfg.n
        )));
    }
    deadline.check("exceptional-set setup")?;

    let n = cfg.n as usize;
    deadline.check("exceptional-set weight build")?;
    let lam_w = build_weight_vector(basis, ControlKind::VonMangoldt, Normalization::Raw)?;
    deadline.check("exceptional-set rough weight build")?;
    let rough_w = build_weight_vector(
        basis,
        ControlKind::RoughEvenLambda { z: cfg.rough_z },
        Normalization::MassMatched,
    )?;

    // Exact reflected convolutions R_2(t) = (Λ ⋆ Λ)(t) and R_rough(t) = (Λ̃₋ ⋆ Λ̃₋)(t).
    deadline.check("exceptional-set before lambda convolution")?;
    let r2_lam = reflected_convolution_fft(&lam_w.values, &lam_w.values)?;
    deadline.check("exceptional-set lambda convolution")?;
    let r2_rough = reflected_convolution_fft(&rough_w.values, &rough_w.values)?;
    deadline.check("exceptional-set rough convolution")?;

    // Discrete 4th-moment Parseval check: (1/M) Σ_k |S_Λ(k/M)|^4 == Σ_t R_2(t)^2.
    let fft_len = r2_lam.len().next_power_of_two();
    let mut buf = vec![Complex64::default(); fft_len];
    for (dst, &v) in buf.iter_mut().zip(lam_w.values.iter()) {
        dst.re = v;
    }
    fft_in_place(&mut buf, false)?;
    deadline.check("exceptional-set 4th-moment FFT")?;

    let mut fourth_freq = 0.0f64;
    for z in &buf {
        let p = z.norm_sq();
        fourth_freq += p * p;
    }
    fourth_freq /= fft_len as f64;

    let mut fourth_time = 0.0f64;
    for &r in &r2_lam {
        fourth_time += r * r;
    }
    if !fourth_freq.is_finite() || !fourth_time.is_finite() || fourth_time <= 0.0 {
        return Err(CoreError::Overflow(
            "non-finite or zero 4th-moment Parseval energy".into(),
        ));
    }
    let fourth_rel_err = (fourth_freq - fourth_time).abs() / fourth_time;

    // Singular series and main term M(2m) = S(2m) * 2m on even 2m ∈ [4, n].
    let (c2_partial, series) = compute_singular_series(basis, n, deadline)?;
    let deltas = [0.10f64, 0.25f64, 0.50f64];
    let mut emp_lam = [0usize; 3];
    let mut emp_rough = [0usize; 3];

    let mut even_count = 0usize;
    let mut sum_rel_err_lam = 0.0f64;
    let mut l2_err_sq_lam = 0.0f64;
    let mut l2_rel_err_sq_lam = 0.0f64;
    let mut l2_err_sq_rough = 0.0f64;
    let mut l2_rel_err_sq_rough = 0.0f64;
    let mut worst_even_n = 4u32;
    let mut worst_even_ratio = f64::INFINITY;

    let half = n / 2;
    for (m, &s_val) in series.iter().enumerate().take(half + 1).skip(2) {
        if (m & 0x03ff) == 0 {
            deadline.check("exceptional-set error scan")?;
        }
        let two_m = 2 * m;
        let main = s_val * (two_m as f64);
        if !main.is_finite() || main <= 0.0 {
            return Err(CoreError::Overflow("non-finite singular main term".into()));
        }
        let err_l = r2_lam[two_m] - main;
        let err_r = r2_rough[two_m] - main;
        let rel_l = err_l.abs() / main;
        let rel_r = err_r.abs() / main;
        let ratio = r2_lam[two_m] / main;
        if ratio < worst_even_ratio {
            worst_even_ratio = ratio;
            worst_even_n = two_m as u32;
        }
        sum_rel_err_lam += rel_l;
        l2_err_sq_lam += err_l * err_l;
        l2_rel_err_sq_lam += rel_l * rel_l;
        l2_err_sq_rough += err_r * err_r;
        l2_rel_err_sq_rough += rel_r * rel_r;
        for (i, &d) in deltas.iter().enumerate() {
            if rel_l > d {
                emp_lam[i] += 1;
            }
            if rel_r > d {
                emp_rough[i] += 1;
            }
        }
        even_count += 1;
    }

    if even_count == 0 {
        return Err(CoreError::Invalid("empty even window".into()));
    }
    if !l2_err_sq_lam.is_finite()
        || !l2_rel_err_sq_lam.is_finite()
        || !l2_err_sq_rough.is_finite()
        || !l2_rel_err_sq_rough.is_finite()
    {
        return Err(CoreError::Overflow(
            "non-finite L2 exceptional-set variance".into(),
        ));
    }

    let mut thresholds = Vec::with_capacity(deltas.len());
    for (i, &d) in deltas.iter().enumerate() {
        let cheb = l2_rel_err_sq_lam / (d * d);
        let cheb_rough = l2_rel_err_sq_rough / (d * d);
        thresholds.push(ExceptionalThresholdRow {
            delta: d,
            empirical_count: emp_lam[i],
            empirical_fraction: emp_lam[i] as f64 / even_count as f64,
            chebyshev_rel_bound: cheb,
            chebyshev_bound_holds: (emp_lam[i] as f64) <= cheb + 1e-9,
            rough_even_empirical_count: emp_rough[i],
            rough_even_chebyshev_rel_bound: cheb_rough,
            rough_chebyshev_bound_holds: (emp_rough[i] as f64) <= cheb_rough + 1e-9,
        });
    }

    // Linnik short-shift 2-power variance decomposition on ODD targets `2m + 1 ∈ (n/2, n]`
    // with `k ∈ 1..=linnik_k`, so `2m + 1 - 2^k` is strictly odd (avoids parity degeneracy
    // of `even - 2^k` where `k >= 1` vanishes except at exact powers of 2).
    let requested_power_count = cfg.linnik_k as usize;
    let powers: Vec<usize> = (1..=requested_power_count)
        .map(|k| 1usize << k)
        .filter(|&pk| pk < n)
        .collect();
    let effective_power_count = powers.len();
    if effective_power_count == 0 {
        return Err(CoreError::Invalid(
            "no effective Linnik 2-powers < n".into(),
        ));
    }

    let first_odd = (n / 2) + if (n / 2).is_multiple_of(2) { 1 } else { 2 };
    let mut win_count = 0usize;
    let mut sum_r = 0.0f64;
    let mut diag_sum = 0.0f64;
    let mut offdiag_sum = 0.0f64;
    let mut first_shift_diag = 0.0f64;
    let mut nonzero_hits = 0usize;
    let mut total_evals = 0usize;
    let mut vals_r: Vec<f64> = Vec::with_capacity(n / 4 + 2);

    let mut odd = first_odd;
    while odd <= n {
        if ((odd / 2) & 0x03ff) == 0 {
            deadline.check("Linnik short-shift scan")?;
        }
        let mut r = 0.0f64;
        let mut d_local = 0.0f64;
        for (idx, &pk) in powers.iter().enumerate() {
            if pk < odd {
                total_evals += 1;
                let w = lam_w.values[odd - pk];
                if w > 0.0 {
                    nonzero_hits += 1;
                }
                let w2 = w * w;
                if idx == 0 {
                    first_shift_diag += w2;
                }
                r += w;
                d_local += w2;
            }
        }
        let total_local = r * r;
        let off_local = total_local - d_local;
        sum_r += r;
        diag_sum += d_local;
        offdiag_sum += off_local;
        vals_r.push(r);
        win_count += 1;
        odd += 2;
    }
    if win_count == 0 {
        return Err(CoreError::Invalid("empty Linnik short-shift window".into()));
    }

    let mean_r = sum_r / (win_count as f64);
    let mut variance_sum = 0.0f64;
    for &r in &vals_r {
        let diff = r - mean_r;
        variance_sum += diff * diff;
    }
    let total_second_moment = diag_sum + offdiag_sum;
    let rhs_var = total_second_moment - (win_count as f64) * mean_r * mean_r;
    let var_err = (variance_sum - rhs_var).abs();
    let var_scale = total_second_moment.max(1.0);
    let variance_identity_holds =
        variance_sum.is_finite() && rhs_var.is_finite() && var_err <= 1e-10 * var_scale;
    let nonzero_hit_rate = if total_evals > 0 {
        nonzero_hits as f64 / total_evals as f64
    } else {
        0.0
    };
    let first_shift_diag_share = if diag_sum > 0.0 {
        first_shift_diag / diag_sum
    } else {
        0.0
    };

    let rough_ratio = if l2_err_sq_lam > 0.0 {
        l2_err_sq_rough / l2_err_sq_lam
    } else {
        0.0
    };

    let mut report = ExceptionalSetReport {
        n: cfg.n,
        rough_z: cfg.rough_z,
        linnik_k: cfg.linnik_k,
        basis_fingerprint: basis.fingerprint(),
        even_count,
        twin_prime_const_partial: c2_partial,
        twin_prime_const_ref: TWIN_PRIME_CONST_REF,
        twin_prime_const_abs_err: (c2_partial - TWIN_PRIME_CONST_REF).abs(),
        fft_size: fft_len,
        fourth_moment_freq: fourth_freq,
        fourth_moment_time: fourth_time,
        fourth_moment_rel_err: fourth_rel_err,
        parseval_fourth_holds: fourth_rel_err < 1e-11,
        mean_rel_error_lambda: sum_rel_err_lam / (even_count as f64),
        l2_error_sq_lambda: l2_err_sq_lam,
        l2_rel_error_sq_lambda: l2_rel_err_sq_lam,
        l2_error_sq_rough_even: l2_err_sq_rough,
        rough_to_lambda_l2_ratio: rough_ratio,
        worst_even_n,
        worst_even_ratio,
        thresholds,
        linnik_short_shift: LinnikShortShiftSummary {
            window_kind: "odd_targets_2m_plus_1_minus_2pow_k_ge_1".into(),
            window_odd_count: win_count,
            requested_power_count,
            effective_power_count,
            nonzero_hit_count: nonzero_hits,
            nonzero_hit_rate,
            first_shift_diag_share,
            mean_r,
            diag_sum,
            offdiag_sum,
            total_second_moment,
            variance_sum,
            variance_per_odd: variance_sum / (win_count as f64),
            normalized_mean_vs_effective_powers: mean_r / (effective_power_count as f64),
            variance_identity_abs_err: var_err,
            variance_identity_holds,
        },
        honest_scope: "finite_n_numerical_variance_and_parseval_not_unconditional_goldbach_proof"
            .into(),
        report_sha256: String::new(),
    };

    let bytes = serde_json::to_vec(&report)
        .map_err(|e| CoreError::Invalid(format!("serialize exceptional-set report: {e}")))?;
    report.report_sha256 = sha256_hex(&bytes);
    Ok(report)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

    #[test]
    fn exceptional_set_matches_bruteforce_parseval_and_linnik_identity() {
        let dl = Deadline::from_secs(30);
        let basis = ArithmeticBasis::build(512, &dl).expect("basis");
        let cfg = ExceptionalSetConfig {
            n: 512,
            rough_z: 11,
            linnik_k: 6,
        };
        let rep = evaluate_exceptional_set(&basis, cfg, &dl).expect("report");
        assert!(
            rep.parseval_fourth_holds,
            "rel={}",
            rep.fourth_moment_rel_err
        );
        assert!(rep.linnik_short_shift.variance_identity_holds);
        assert!(
            rep.linnik_short_shift.nonzero_hit_rate > 0.05,
            "unexpected parity degeneracy: hit_rate={}",
            rep.linnik_short_shift.nonzero_hit_rate
        );
        assert!(
            rep.linnik_short_shift.first_shift_diag_share < 0.80,
            "k=1 should not dominate diag: share={}",
            rep.linnik_short_shift.first_shift_diag_share
        );
        for row in &rep.thresholds {
            assert!(row.chebyshev_bound_holds, "row={row:?}");
            assert!(row.rough_chebyshev_bound_holds, "row={row:?}");
        }
        assert!(rep.twin_prime_const_abs_err < 0.02);

        // Cross-check R_2(100) by direct sum.
        let mut brute = 0.0f64;
        for a in 1..100u32 {
            brute += basis.von_mangoldt(a) * basis.von_mangoldt(100 - a);
        }
        let lam =
            build_weight_vector(&basis, ControlKind::VonMangoldt, Normalization::Raw).unwrap();
        let conv = reflected_convolution_fft(&lam.values, &lam.values).unwrap();
        assert!((conv[100] - brute).abs() < 1e-10);
    }

    #[test]
    fn exceptional_set_rejects_bad_params_and_expired_deadline() {
        let dl = Deadline::from_secs(10);
        let basis = ArithmeticBasis::build(128, &dl).expect("basis");
        assert!(evaluate_exceptional_set(
            &basis,
            ExceptionalSetConfig {
                n: 32,
                rough_z: 5,
                linnik_k: 3
            },
            &dl
        )
        .is_err());
        assert!(evaluate_exceptional_set(
            &basis,
            ExceptionalSetConfig {
                n: 128,
                rough_z: 129,
                linnik_k: 3
            },
            &dl
        )
        .is_err());
        let expired = Deadline::from_duration(Duration::ZERO);
        assert!(matches!(
            evaluate_exceptional_set(
                &basis,
                ExceptionalSetConfig {
                    n: 128,
                    rough_z: 7,
                    linnik_k: 4
                },
                &expired
            ),
            Err(CoreError::Timeout(_))
        ));
    }
}

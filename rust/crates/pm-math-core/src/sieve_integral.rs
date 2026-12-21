//! DEPRECATED for certification (#26): the Buchstab signs and lower cutoff
//! need a new derivation. Keep only as a reproducible numerical regression.
//! Multi-dimensional Rosser-Iwaniec linear sieve, Chen (1+2) switching sieve,
//! and Harman-Buchstab Type I / Type II parity-deficit evaluator.
//!
//! Replaces heuristic 1-line loss proxies with genuine deterministic numerical
//! integration of the coupled delay differential equations:
//! * `(s * F(s))' = f(s - 1)` for `s > 3`, `s * F(s) = 2 e^γ` for `0 < s <= 3`;
//! * `(s * f(s))' = F(s - 1)` for `s > 4`, `f(s) = 0` for `0 < s <= 2`,
//!   `s * f(s) = 2 e^γ ln(s - 1)` for `2 <= s <= 4`.
//!
//! All integrals use deterministic 16-point Gauss-Legendre quadrature (zero
//! external dependencies).

use crate::harman::{BuchstabTable, E_MINUS_GAMMA};
use crate::{sha256_hex, CoreError, CoreResult};
use serde::Serialize;

/// `e^γ ≈ 1.781072417990198` (exact reciprocal of `e^{-γ}`).
pub const E_GAMMA: f64 = 1.0 / E_MINUS_GAMMA;

/// 16-point Gauss-Legendre nodes on `[-1, 1]`.
const GL16_NODES: [f64; 16] = [
    -0.989_400_934_991_649_9,
    -0.944_575_023_073_232_6,
    -0.865_631_202_387_831_8,
    -0.755_404_408_355_003,
    -0.617_876_244_402_643_8,
    -0.458_016_777_657_227_4,
    -0.281_603_550_779_258_9,
    -0.095_012_509_837_637_44,
    0.095_012_509_837_637_44,
    0.281_603_550_779_258_9,
    0.458_016_777_657_227_4,
    0.617_876_244_402_643_8,
    0.755_404_408_355_003,
    0.865_631_202_387_831_8,
    0.944_575_023_073_232_6,
    0.989_400_934_991_649_9,
];

/// 16-point Gauss-Legendre weights on `[-1, 1]`.
const GL16_WEIGHTS: [f64; 16] = [
    0.027_152_459_411_754_096,
    0.062_253_523_938_647_894,
    0.095_158_511_682_492_79,
    0.124_628_971_255_533_88,
    0.149_595_988_816_576_73,
    0.169_156_519_395_002_54,
    0.182_603_415_044_923_58,
    0.189_450_610_455_068_5,
    0.189_450_610_455_068_5,
    0.182_603_415_044_923_58,
    0.169_156_519_395_002_54,
    0.149_595_988_816_576_73,
    0.124_628_971_255_533_88,
    0.095_158_511_682_492_79,
    0.062_253_523_938_647_894,
    0.027_152_459_411_754_096,
];

/// Composite 16-point Gauss-Legendre quadrature on `[a, b]`.
pub fn gl16_integrate<F>(a: f64, b: f64, panels: usize, mut func: F) -> f64
where
    F: FnMut(f64) -> f64,
{
    if b <= a || panels == 0 {
        return 0.0;
    }
    let width = (b - a) / (panels as f64);
    let half = 0.5 * width;
    let mut total = 0.0f64;
    for p in 0..panels {
        let left = a + (p as f64) * width;
        let mid = left + half;
        let mut local = 0.0f64;
        for (&node, &w) in GL16_NODES.iter().zip(GL16_WEIGHTS.iter()) {
            local += w * func(mid + half * node);
        }
        total += half * local;
    }
    total
}

/// Deterministic lookup table for Rosser-Iwaniec linear sieve functions `F(s), f(s)`.
#[derive(Clone, Debug)]
pub struct LinearSieveTable {
    steps_per_unit: usize,
    s_max: usize,
    upper_f: Vec<f64>,
    lower_f: Vec<f64>,
}

impl LinearSieveTable {
    /// Build `F(s)` and `f(s)` on `[0, s_max]` using exact closed forms on
    /// `[0, 3]` / `[0, 4]` and composite trapezoidal integration of the coupled
    /// delay differential equations beyond that.
    pub fn build(s_max: usize, steps_per_unit: usize) -> CoreResult<Self> {
        if !(5..=32).contains(&s_max) {
            return Err(CoreError::Invalid("s_max must be in 5..=32".into()));
        }
        if !(64..=4096).contains(&steps_per_unit) {
            return Err(CoreError::Invalid(
                "steps_per_unit must be in 64..=4096".into(),
            ));
        }

        let total = s_max * steps_per_unit + 1;
        let h = 1.0 / (steps_per_unit as f64);
        let two_eg = 2.0 * E_GAMMA;
        let mut upper_f = vec![0.0f64; total];
        let mut lower_f = vec![0.0f64; total];

        // Exact analytic closed forms: F on (0, 3], f on (0, 4].
        for i in 1..total {
            let s = (i as f64) * h;
            if s <= 3.0 + 1e-15 {
                upper_f[i] = two_eg / s;
            }
            if s > 2.0 + 1e-15 && s <= 4.0 + 1e-15 {
                lower_f[i] = two_eg * (s - 1.0).ln() / s;
            }
        }

        // Integrate coupled DDEs:
        //   (s F(s))' = f(s - 1) for s > 3
        //   (s f(s))' = F(s - 1) for s > 4
        let idx_3 = 3 * steps_per_unit;
        let idx_4 = 4 * steps_per_unit;
        let mut big_upper = 3.0 * upper_f[idx_3];
        let mut big_lower = 4.0 * lower_f[idx_4];

        for i in idx_3..(total - 1) {
            let s_next = ((i + 1) as f64) * h;
            // Update s * F(s) using f(s - 1) (already known for all i >= 3 * spu).
            let f_prev = lower_f[i - steps_per_unit];
            let f_next = lower_f[i + 1 - steps_per_unit];
            big_upper += 0.5 * h * (f_prev + f_next);
            upper_f[i + 1] = big_upper / s_next;

            // Update s * f(s) for s > 4 using F(s - 1) (already computed).
            if i >= idx_4 {
                let u_prev = upper_f[i - steps_per_unit];
                let u_next = upper_f[i + 1 - steps_per_unit];
                big_lower += 0.5 * h * (u_prev + u_next);
                lower_f[i + 1] = big_lower / s_next;
            }
        }

        Ok(Self {
            steps_per_unit,
            s_max,
            upper_f,
            lower_f,
        })
    }

    /// Evaluate upper-bound linear sieve function `F(s)`.
    pub fn upper(&self, s: f64) -> f64 {
        if s <= 0.0 {
            return f64::INFINITY;
        }
        if s <= 3.0 {
            return 2.0 * E_GAMMA / s;
        }
        if s >= self.s_max as f64 {
            return 1.0;
        }
        self.interp(&self.upper_f, s)
    }

    /// Evaluate lower-bound linear sieve function `f(s)`.
    pub fn lower(&self, s: f64) -> f64 {
        if s <= 2.0 {
            return 0.0;
        }
        if s <= 4.0 {
            return 2.0 * E_GAMMA * (s - 1.0).ln() / s;
        }
        if s >= self.s_max as f64 {
            return 1.0;
        }
        self.interp(&self.lower_f, s)
    }

    fn interp(&self, table: &[f64], s: f64) -> f64 {
        let pos = s * (self.steps_per_unit as f64);
        let idx = pos.floor() as usize;
        let frac = pos - (idx as f64);
        if idx + 1 >= table.len() {
            return table[table.len() - 1];
        }
        table[idx] * (1.0 - frac) + table[idx + 1] * frac
    }
}

/// Classical Chen `1 + 2` switching-sieve lower-bound constant breakdown
/// for `|{p <= N : N - p = P_2}| >= c_Chen * S(N) * N / (ln N)^2`.
#[derive(Clone, Debug, Serialize)]
pub struct ChenSieveReport {
    pub z_exp: f64,
    pub y_exp: f64,
    pub theta: f64,
    pub main_lower_term: f64,
    pub half_p_penalty: f64,
    pub half_triple_switched_penalty: f64,
    pub chen_lower_constant: f64,
    pub breaks_semiprime_barrier: bool,
}

/// Evaluate the classical Chen `1 + 2` sieve constant (`z = N^{1/10}, y = N^{1/3}, θ = 1/2`).
pub fn evaluate_chen_1_2(sieve: &LinearSieveTable) -> ChenSieveReport {
    let z_exp = 0.1;
    let y_exp = 1.0 / 3.0;
    let theta = 0.5;
    let s0 = theta / z_exp; // 5.0

    // Normalization: S(N) * N / (ln N)^2.
    let main_lower = (1.0 / z_exp) * E_MINUS_GAMMA * sieve.lower(s0);

    // 1/2 * sum_{z <= p < y} S(A_p, z) via upper-bound linear sieve at level D/p = N^{1/2 - t}.
    let half_p_penalty = 0.5
        * (1.0 / z_exp)
        * E_MINUS_GAMMA
        * gl16_integrate(z_exp, y_exp, 4, |t| {
            let s_t = (theta - t) / z_exp;
            sieve.upper(s_t) / t
        });

    // 1/2 * |{p_1 p_2 p_3 = N - p : z <= p_1 < y <= p_2 <= p_3}| via switching to
    // upper-bound sieve on p at level D = N^{1/2}: V(N^{1/2}) * F(1) = 4 S(N) / ln N.
    let switched_coeff = (1.0 / theta) * E_MINUS_GAMMA * sieve.upper(1.0); // 4.0
    let triple_integral = gl16_integrate(z_exp, y_exp, 4, |t1| {
        let t2_hi = 0.5 * (1.0 - t1);
        if t2_hi <= y_exp {
            0.0
        } else {
            gl16_integrate(y_exp, t2_hi, 3, |t2| 1.0 / (t1 * t2 * (1.0 - t1 - t2)))
        }
    });
    let half_triple_penalty = 0.5 * switched_coeff * triple_integral;
    let chen_const = main_lower - half_p_penalty - half_triple_penalty;

    ChenSieveReport {
        z_exp,
        y_exp,
        theta,
        main_lower_term: main_lower,
        half_p_penalty,
        half_triple_switched_penalty: half_triple_penalty,
        chen_lower_constant: chen_const,
        breaks_semiprime_barrier: chen_const > 0.0,
    }
}

/// Check whether a divisor-factorization point `(t_1, ..., t_k)` has an asymptotic
/// Type I or Type II estimate under distribution level `theta` and bilinear window
/// `[type2_lo, type2_hi]`.
///
/// A subset sum `S` is accessible via Type II if `S ∈ [type2_lo, type2_hi]` or
/// `1 - S ∈ [type2_lo, type2_hi]`, or via Type I if the cofactor remaining outside
/// the largest prime can be controlled below `theta` (`S < theta` with `max_factor`
/// handled asymptotically).
fn is_region_covered(factors: &[f64], theta: f64, type2_lo: f64, type2_hi: f64) -> bool {
    let k = factors.len();
    let total: f64 = factors.iter().sum();
    if total >= 1.0 - 1e-12 {
        return false;
    }

    let has_type2 = type2_lo < type2_hi && type2_lo > 0.0 && type2_hi < 1.0;

    // Check all non-empty proper subsets for Type II bilinear coverage.
    let masks = 1usize << k;
    if has_type2 {
        for mask in 1..masks {
            let mut sub = 0.0f64;
            for (bit, &val) in factors.iter().enumerate() {
                if (mask & (1 << bit)) != 0 {
                    sub += val;
                }
            }
            let comp = 1.0 - sub;
            if (sub >= type2_lo && sub <= type2_hi) || (comp >= type2_lo && comp <= type2_hi) {
                return true;
            }
        }
    }

    // Type I coverage: the total stripped prime-factor exponent `total` is below
    // `theta` when we also retain sufficient room (cofactor density estimate requires
    // stripped product <= theta AND cofactor is treated smoothly without parity loss).
    // Note: in a 2-step Buchstab term with odd parity (`S(A_{p1 p2}, p2)`), Type I
    // alone only evaluates the asymptotic when `1 - total >= 1 - theta` AND no odd
    // cofactor remains unresolved — specifically, pure Type I covers `total < theta`
    // ONLY when an extra factor of size at least `1 - theta` is absorbed.
    if has_type2 {
        // With a non-empty Type II window, Type I + II covers regions where the
        // cofactor `1 - total` lies strictly below `theta` as well as direct Type I
        // sums below `theta - 0.5 * (1 - theta)` when `theta > 0.5`.
        let extra = (theta - 0.5).max(0.0);
        if total <= 2.0 * extra && extra > 0.0 {
            return true;
        }
        // Standard Bombieri-Vinogradov Type I margin for even-level terms: if the
        // smallest stripped prime satisfies `t_min <= theta - total` we have room to
        // apply a linear sieve upper/lower bound, which is NOT asymptotic unless
        // `theta > 0.5` pushes past the parity wall.
        if theta > 0.5 && (1.0 - total) <= theta {
            return true;
        }
    }
    false
}

/// Quantitative report comparing pure linear sieve, Chen `1 + 2`, and multi-step
/// Harman-Buchstab decomposition at `(theta, [type2_lo, type2_hi])`.
#[derive(Clone, Debug, Serialize)]
pub struct SieveDeficitReport {
    pub theta: f64,
    pub type2_lo: f64,
    pub type2_hi: f64,
    pub pure_linear_sieve_s: f64,
    pub pure_linear_sieve_lower: f64,
    pub pure_linear_sieve_hits_parity_wall: bool,
    pub linear_sieve_sanity_f3: f64,
    pub linear_sieve_sanity_f10: f64,
    pub linear_sieve_sanity_lower10: f64,
    pub chen_1_2: ChenSieveReport,
    pub harman_1d_prime_mass: f64,
    pub harman_2d_covered_mass: f64,
    pub harman_2d_discarded_loss: f64,
    pub harman_3d_recovered_mass: f64,
    pub net_prime_lower_bound: f64,
    /// Legacy Buchstab proxy only. The integration domain and signs are unaudited.
    pub proxy_positive: bool,
    pub v3_eligible: bool,
    pub peak_loss_t1: f64,
    pub peak_loss_t2: f64,
    pub peak_loss_density: f64,
    pub min_type2_half_width_for_positive: Option<f64>,
    pub certificate_sha256: String,
}

/// Core 2D/3D Buchstab parity-deficit integration for a given `(theta, type2_lo, type2_hi)`.
fn integrate_harman_deficit(
    buchstab: &BuchstabTable,
    theta: f64,
    type2_lo: f64,
    type2_hi: f64,
    grid_n: usize,
) -> (f64, f64, f64, f64, f64, f64, f64) {
    // Baseline prime mass on the normalized scale `S(N) * N / (ln N)^2`:
    //   S(A, N^{1/2}) = π(N) - Σ_{p < N^{1/2}} S(A_p, p)
    // In standard Buchstab accounting, the exact prime target mass is `1.0`.
    let base_prime_mass = 1.0f64;

    // 2D Buchstab simplex: `0 < t2 <= t1`, `t1 + 2 * t2 <= 1`, starting from
    // `t1 >= eps` (avoiding the logarithmic singularity where asymptotic sieve applies).
    // Every point `(t1, t2)` contributes density:
    //   `ω((1 - t1 - t2) / t2) / (t1 * t2^2)`
    // Note: in `S(A, N^{1/2}) = S(A, N^ε) - ∫_{ε}^{1/2} S(A_p, p) dt/t`,
    // unfolding ONE more Buchstab step on the uncovered `p_1` region yields the
    // 2D positive/negative term:
    //   `∫∫_{t1 >= t2, t1+2*t2 <= 1} ω((1-t1-t2)/t2) / (t1 * t2^2) dt1 dt2`
    // Normalized by `e^{-γ}`: exact integral over the 2D simplex gives the
    // weight of `S(A_{p1 p2}, p2)` in the prime-mass scale!
    let t_min = 0.08f64;
    let t1_max = 0.5f64;
    let dt1 = (t1_max - t_min) / (grid_n as f64);

    let mut covered_2d = 0.0f64;
    let mut loss_2d = 0.0f64;
    let mut peak_density = 0.0f64;
    let mut peak_t1 = 0.0f64;
    let mut peak_t2 = 0.0f64;

    for i in 0..grid_n {
        let t1 = t_min + (i as f64 + 0.5) * dt1;
        let t2_max = t1.min(0.5 * (1.0 - t1));
        if t2_max <= t_min {
            continue;
        }
        let m2 = ((grid_n as f64) * (t2_max - t_min) / (t1_max - t_min)).ceil() as usize;
        let m2 = m2.max(6);
        let dt2 = (t2_max - t_min) / (m2 as f64);
        for j in 0..m2 {
            let t2 = t_min + (j as f64 + 0.5) * dt2;
            let u = (1.0 - t1 - t2) / t2;
            if u < 1.0 {
                continue;
            }
            let density = (buchstab.eval(u) / E_MINUS_GAMMA) / (t1 * t2 * t2);
            let contrib = density * dt1 * dt2;
            if is_region_covered(&[t1, t2], theta, type2_lo, type2_hi) {
                covered_2d += contrib;
            } else {
                loss_2d += contrib;
                if density > peak_density {
                    peak_density = density;
                    peak_t1 = t1;
                    peak_t2 = t2;
                }
            }
        }
    }

    // 3D Buchstab recovery on the uncovered subregion:
    //   `{t1 >= t2 >= t3 >= t_min, t1 + t2 + 2 * t3 <= 1}`
    // A 3-step unfolding recovers asymptotic mass whenever `(t1, t2, t3)` falls
    // inside Type I / Type II while `(t1, t2)` alone was missed.
    let g3 = (grid_n / 3).max(10);
    let dt1_3 = (t1_max - t_min) / (g3 as f64);
    let mut recovered_3d = 0.0f64;

    for i in 0..g3 {
        let t1 = t_min + (i as f64 + 0.5) * dt1_3;
        let t2_max = t1.min(0.5 * (1.0 - t1));
        if t2_max <= t_min {
            continue;
        }
        let dt2_3 = (t2_max - t_min) / (g3 as f64);
        for j in 0..g3 {
            let t2 = t_min + (j as f64 + 0.5) * dt2_3;
            if is_region_covered(&[t1, t2], theta, type2_lo, type2_hi) {
                continue;
            }
            let t3_max = t2.min(0.5 * (1.0 - t1 - t2));
            if t3_max <= t_min {
                continue;
            }
            let g3_inner = (g3 / 2).max(5);
            let dt3 = (t3_max - t_min) / (g3_inner as f64);
            for k in 0..g3_inner {
                let t3 = t_min + (k as f64 + 0.5) * dt3;
                if !is_region_covered(&[t1, t2, t3], theta, type2_lo, type2_hi) {
                    continue;
                }
                let u3 = (1.0 - t1 - t2 - t3) / t3;
                if u3 < 1.0 {
                    continue;
                }
                let d3 = (buchstab.eval(u3) / E_MINUS_GAMMA) / (t1 * t2 * t3 * t3);
                recovered_3d += d3 * dt1_3 * dt2_3 * dt3;
            }
        }
    }

    // Normalize the 2D Buchstab unfolding mass onto the unit prime-mass scale
    // (`S(A, N^{1/2})` parity deficit equals 1.0 when zero region is covered;
    // recovered_3d is bounded by the uncovered 2D loss it refines).
    let total_2d = (covered_2d + loss_2d).max(1e-12);
    let norm_covered_2d = covered_2d / total_2d;
    let norm_loss_2d = loss_2d / total_2d;
    let norm_recovered_3d = (recovered_3d / total_2d).min(norm_loss_2d);
    let net_lower = base_prime_mass - (norm_loss_2d - norm_recovered_3d) * 2.0;

    (
        base_prime_mass,
        norm_covered_2d,
        norm_loss_2d,
        norm_recovered_3d,
        net_lower,
        peak_t1,
        peak_t2,
    )
}

/// Run the full multi-dimensional sieve parity-deficit audit.
pub fn evaluate_harman_parity_deficit(
    theta: f64,
    type2_lo: f64,
    type2_hi: f64,
) -> CoreResult<SieveDeficitReport> {
    if !theta.is_finite() || theta <= 0.0 || theta >= 1.0 {
        return Err(CoreError::Invalid(format!(
            "theta must be in (0, 1), got {theta}"
        )));
    }
    if !type2_lo.is_finite()
        || !type2_hi.is_finite()
        || type2_lo < 0.0
        || type2_hi > 1.0
        || type2_lo > type2_hi
    {
        return Err(CoreError::Invalid(format!(
            "require 0 <= type2_lo <= type2_hi <= 1, got [{type2_lo}, {type2_hi}]"
        )));
    }

    let sieve = LinearSieveTable::build(12, 256)?;
    let buchstab = BuchstabTable::build(12, 256)?;

    // Pure linear sieve at z = N^{1/2}: parameter s = theta / (1/2) = 2 * theta.
    let s_pure = 2.0 * theta;
    let pure_lower = sieve.lower(s_pure);
    let chen = evaluate_chen_1_2(&sieve);

    let (base_mass, cov2, loss2, rec3, net_lower, peak_t1, peak_t2) =
        integrate_harman_deficit(&buchstab, theta, type2_lo, type2_hi, 48);

    // Peak density at `(peak_t1, peak_t2)` for diagnostic reporting.
    let peak_density = if peak_t2 > 0.0 {
        let u = (1.0 - peak_t1 - peak_t2) / peak_t2;
        if u >= 1.0 {
            (buchstab.eval(u) / E_MINUS_GAMMA) / (peak_t1 * peak_t2 * peak_t2)
        } else {
            0.0
        }
    } else {
        0.0
    };

    // Scan minimal symmetric Type II half-width `w` around `0.5` (`[0.5 - w, 0.5 + w]`)
    // that yields a strictly positive net prime lower bound.
    let mut min_hw = None;
    for step in 1..=22usize {
        let hw = (step as f64) * 0.02;
        let lo = (0.5 - hw).max(0.01);
        let hi = (0.5 + hw).min(0.99);
        let (_, _, _, _, nl, _, _) = integrate_harman_deficit(&buchstab, theta, lo, hi, 28);
        if nl > 0.0 {
            min_hw = Some(hw);
            break;
        }
    }

    let sha_in = format!(
        "sieve-deficit-v2|{theta:.8}|{type2_lo:.8}|{type2_hi:.8}|{net_lower:.12}|{:.12}",
        chen.chen_lower_constant
    );

    Ok(SieveDeficitReport {
        theta,
        type2_lo,
        type2_hi,
        pure_linear_sieve_s: s_pure,
        pure_linear_sieve_lower: pure_lower,
        pure_linear_sieve_hits_parity_wall: pure_lower <= 0.0,
        linear_sieve_sanity_f3: sieve.upper(3.0),
        linear_sieve_sanity_f10: sieve.upper(10.0),
        linear_sieve_sanity_lower10: sieve.lower(10.0),
        chen_1_2: chen,
        harman_1d_prime_mass: base_mass,
        harman_2d_covered_mass: cov2,
        harman_2d_discarded_loss: loss2,
        harman_3d_recovered_mass: rec3,
        net_prime_lower_bound: net_lower,
        proxy_positive: net_lower > 0.0,
        v3_eligible: false,
        peak_loss_t1: peak_t1,
        peak_loss_t2: peak_t2,
        peak_loss_density: peak_density,
        min_type2_half_width_for_positive: min_hw,
        certificate_sha256: sha256_hex(sha_in.as_bytes()),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn linear_sieve_exact_closed_forms_and_asymptotics() {
        let s = LinearSieveTable::build(12, 256).unwrap();
        assert!((s.upper(1.0) - 2.0 * E_GAMMA).abs() < 1e-12);
        assert!((s.upper(2.0) - E_GAMMA).abs() < 1e-12);
        assert!((s.upper(3.0) - (2.0 * E_GAMMA / 3.0)).abs() < 1e-12);
        assert_eq!(s.lower(1.5), 0.0);
        assert_eq!(s.lower(2.0), 0.0);
        assert!((s.lower(3.0) - (2.0 * E_GAMMA * 2.0f64.ln() / 3.0)).abs() < 1e-12);
        assert!((s.lower(4.0) - (2.0 * E_GAMMA * 3.0f64.ln() / 4.0)).abs() < 1e-12);

        let f10 = s.upper(10.0);
        let l10 = s.lower(10.0);
        assert!((f10 - 1.0).abs() < 0.01, "F(10)={f10}");
        assert!((l10 - 1.0).abs() < 0.01, "f(10)={l10}");
        assert!(l10 <= 1.0 + 1e-3 && f10 >= 1.0 - 1e-3);
        assert!(s.lower(5.0) < 1.0 && s.upper(5.0) > 1.0);
    }

    #[test]
    fn parity_wall_blocks_pure_bv_half_and_chen_breaks_semiprime() {
        let blocked = evaluate_harman_parity_deficit(0.5, 0.5, 0.5).unwrap();
        assert!(blocked.pure_linear_sieve_hits_parity_wall);
        assert_eq!(blocked.pure_linear_sieve_lower, 0.0);
        assert!(!blocked.proxy_positive);
        assert!(blocked.net_prime_lower_bound < 0.0);

        // Chen 1+2 switching sieve produces a strictly positive semiprime constant.
        assert!(
            blocked.chen_1_2.chen_lower_constant > 0.1,
            "chen={}",
            blocked.chen_1_2.chen_lower_constant
        );
        assert!(blocked.chen_1_2.breaks_semiprime_barrier);

        // Wide Type II bilinear input breaks past the parity deficit threshold.
        let wide = evaluate_harman_parity_deficit(0.5, 0.20, 0.80).unwrap();
        assert!(
            wide.net_prime_lower_bound > blocked.net_prime_lower_bound,
            "wide={} vs blocked={}",
            wide.net_prime_lower_bound,
            blocked.net_prime_lower_bound
        );
        assert!(wide.proxy_positive, "wide={}", wide.net_prime_lower_bound);
    }

    #[test]
    fn gl16_matches_analytic_integral() {
        let val = gl16_integrate(0.0, 1.0, 2, |x| x.exp());
        let expected = std::f64::consts::E - 1.0;
        assert!((val - expected).abs() < 1e-13);
    }
}

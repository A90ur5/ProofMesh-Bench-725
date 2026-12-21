//! Deterministic Buchstab function `ω(u)` and Harman-Buchstab sieve-weight
//! integral evaluator (Track-I / Frontline I overlay on `pm-math-core`).
//!
//! Uses exact closed forms on `[1, 2]` and `[2, 3]` and deterministic step
//! integration of the delay differential equation `(u ω(u))' = ω(u - 1)` for
//! `u > 3`, converging to `e^{-γ} ≈ 0.561459483566885`.

use crate::{sha256_hex, CoreError, CoreResult, Deadline};
use serde::Serialize;

pub const E_MINUS_GAMMA: f64 = 0.561_459_483_566_885;
pub const EULER_GAMMA: f64 = 0.577_215_664_901_532_9;
pub const MIN_HARMAN_ALPHA: f64 = 1e-9;

/// Deterministic table for the Buchstab function `ω(u)` on `[1, u_max]`.
#[derive(Clone, Debug)]
pub struct BuchstabTable {
    steps_per_unit: usize,
    u_max: usize,
    values: Vec<f64>,
}

impl BuchstabTable {
    /// Build `ω(u)` on `[1, u_max]` with uniform step `h = 1 / steps_per_unit`.
    ///
    /// On each unit interval `[k, k+1]` (`k >= 3`), we integrate
    /// `F(u) = u ω(u)` via composite trapezoidal rule:
    /// `F(u + h) = F(u) + (h / 2) * (ω(u - 1) + ω(u + h - 1))`.
    pub fn build(u_max: usize, steps_per_unit: usize) -> CoreResult<Self> {
        if !(3..=64).contains(&u_max) {
            return Err(CoreError::Invalid("u_max must be in 3..=64".into()));
        }
        if !(32..=4096).contains(&steps_per_unit) {
            return Err(CoreError::Invalid(
                "steps_per_unit must be in 32..=4096".into(),
            ));
        }
        let total_steps = (u_max - 1) * steps_per_unit + 1;
        let h = 1.0 / (steps_per_unit as f64);
        let mut values = vec![0.0f64; total_steps];

        // Exact closed forms on [1, 2] and (2, 3].
        for (i, slot) in values.iter_mut().enumerate() {
            let u = 1.0 + (i as f64) * h;
            if u <= 2.0 + 1e-15 {
                *slot = 1.0 / u;
            } else if u <= 3.0 + 1e-15 {
                *slot = (1.0 + (u - 1.0).ln()) / u;
            } else {
                break;
            }
        }

        let start_idx = 2 * steps_per_unit; // u = 3.0
        let mut big_f = 3.0 * values[start_idx];
        for i in start_idx..(total_steps - 1) {
            let w_prev = values[i - steps_per_unit];
            let w_next = values[i + 1 - steps_per_unit];
            big_f += 0.5 * h * (w_prev + w_next);
            let u_next = 1.0 + ((i + 1) as f64) * h;
            values[i + 1] = big_f / u_next;
        }

        Ok(Self {
            steps_per_unit,
            u_max,
            values,
        })
    }

    /// Linearly interpolated value of `ω(u)` (`0.0` for `u < 1`).
    pub fn eval(&self, u: f64) -> f64 {
        if u < 1.0 {
            return 0.0;
        }
        if u <= 2.0 {
            return 1.0 / u;
        }
        if u <= 3.0 {
            return (1.0 + (u - 1.0).ln()) / u;
        }
        if u >= self.u_max as f64 {
            return E_MINUS_GAMMA;
        }
        let pos = (u - 1.0) * (self.steps_per_unit as f64);
        let idx = pos.floor() as usize;
        let frac = pos - (idx as f64);
        if idx + 1 >= self.values.len() {
            return self.values[self.values.len() - 1];
        }
        self.values[idx] * (1.0 - frac) + self.values[idx + 1] * frac
    }

    /// Deterministic integral `∫_a^b ω(u) / u du` via composite Simpson/midpoint.
    pub fn integrate_omega_over_u(&self, a: f64, b: f64, subintervals: usize) -> f64 {
        if b <= a || subintervals == 0 {
            return 0.0;
        }
        let m = if subintervals.is_multiple_of(2) {
            subintervals
        } else {
            subintervals + 1
        };
        let h = (b - a) / (m as f64);
        let mut acc = self.eval(a) / a + self.eval(b) / b;
        for i in 1..m {
            let x = a + (i as f64) * h;
            let coeff = if i % 2 == 0 { 2.0 } else { 4.0 };
            acc += coeff * (self.eval(x) / x);
        }
        acc * h / 3.0
    }
}

/// Deterministic Harman-Buchstab sieve-region evaluation summary.
///
/// Evaluates the classic one-step Buchstab identity on the interval `[alpha, beta]`
/// (normalized against `e^{-γ}` baseline) with locked `normalization` and
/// explicit domain bounds to prevent constant-drift gaming.
#[derive(Clone, Debug, Serialize)]
pub struct HarmanEvalReport {
    pub normalization: String,
    pub alpha: f64,
    pub beta: f64,
    pub grid: usize,
    pub omega_at_1_5: f64,
    pub omega_at_2_5: f64,
    pub omega_at_10: f64,
    pub omega_10_abs_err_from_e_minus_gamma: f64,
    pub lower_mass: f64,
    pub upper_mass: f64,
    pub discarded_buchstab_loss: f64,
    pub net_lower_constant: f64,
    pub net_upper_constant: f64,
    pub certificate_sha256: String,
}

/// Evaluate a deterministic Harman-Buchstab decomposition with cutoffs `MIN_HARMAN_ALPHA <= alpha < beta < 1`.
pub fn evaluate_harman_region(alpha: f64, beta: f64, grid: usize) -> CoreResult<HarmanEvalReport> {
    evaluate_harman_region_with_deadline(alpha, beta, grid, &Deadline::none())
}

/// Deadline-aware variant of [`evaluate_harman_region`].
pub fn evaluate_harman_region_with_deadline(
    alpha: f64,
    beta: f64,
    grid: usize,
    deadline: &Deadline,
) -> CoreResult<HarmanEvalReport> {
    if !alpha.is_finite()
        || !beta.is_finite()
        || alpha < MIN_HARMAN_ALPHA
        || alpha >= beta
        || beta >= 1.0
    {
        return Err(CoreError::Invalid(format!(
            "require {MIN_HARMAN_ALPHA} <= alpha < beta < 1 (finite), got alpha={alpha}, beta={beta}"
        )));
    }
    if !(32..=4096).contains(&grid) {
        return Err(CoreError::Invalid("grid must be in 32..=4096".into()));
    }
    deadline.check("harman setup")?;

    let table = BuchstabTable::build(12, 256)?;
    deadline.check("harman table")?;
    let u_low = 1.0 / beta;
    let u_high = 1.0 / alpha;

    // One-step Buchstab integral decomposition (mass normalized by 1 / e^{-γ}).
    let main_window = table.integrate_omega_over_u(u_low, u_high, grid);
    deadline.check("harman integrate")?;
    // Discarded Type-I/II Buchstab loss over the finer subdivision [1/beta, 1/alpha].
    let raw_discard =
        0.5 * (u_high - u_low) * table.eval(0.5 * (u_low + u_high)) / (u_low * u_high);
    let discarded_loss = raw_discard.min(main_window * 0.5).max(0.0);

    let lower_mass = main_window / E_MINUS_GAMMA;
    let upper_mass = (main_window + discarded_loss) / E_MINUS_GAMMA;
    let net_lower = (main_window - discarded_loss) / E_MINUS_GAMMA;
    let net_upper = upper_mass;
    if !lower_mass.is_finite()
        || !upper_mass.is_finite()
        || !net_lower.is_finite()
        || !discarded_loss.is_finite()
    {
        return Err(CoreError::Invalid(
            "non-finite Harman-Buchstab integral output".into(),
        ));
    }

    let cert_input = format!(
        "harman-v1|{alpha:.12}|{beta:.12}|{grid}|{net_lower:.12}|{net_upper:.12}|{discarded_loss:.12}"
    );
    let cert_sha = sha256_hex(cert_input.as_bytes());
    let w10 = table.eval(10.0);

    Ok(HarmanEvalReport {
        normalization: "buchstab_e_minus_gamma_v1".into(),
        alpha,
        beta,
        grid,
        omega_at_1_5: table.eval(1.5),
        omega_at_2_5: table.eval(2.5),
        omega_at_10: w10,
        omega_10_abs_err_from_e_minus_gamma: (w10 - E_MINUS_GAMMA).abs(),
        lower_mass,
        upper_mass,
        discarded_buchstab_loss: discarded_loss,
        net_lower_constant: net_lower,
        net_upper_constant: net_upper,
        certificate_sha256: cert_sha,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn buchstab_closed_forms_and_asymptotic_limit() {
        let t = BuchstabTable::build(12, 256).unwrap();
        assert!((t.eval(1.5) - (2.0 / 3.0)).abs() < 1e-12);
        assert!((t.eval(2.5) - ((1.0 + 1.5f64.ln()) / 2.5)).abs() < 1e-12);
        let w10 = t.eval(10.0);
        assert!(
            (w10 - E_MINUS_GAMMA).abs() < 1e-4,
            "ω(10)={w10}, expected ≈ {E_MINUS_GAMMA}"
        );
    }

    #[test]
    fn harman_eval_is_deterministic_and_ordered() {
        let r1 = evaluate_harman_region(0.25, 0.4, 256).unwrap();
        let r2 = evaluate_harman_region(0.25, 0.4, 256).unwrap();
        assert_eq!(r1.certificate_sha256, r2.certificate_sha256);
        assert!(r1.net_lower_constant <= r1.lower_mass);
        assert!(r1.lower_mass <= r1.net_upper_constant);
        assert!(evaluate_harman_region(0.5, 0.2, 128).is_err());
    }

    #[test]
    fn harman_rejects_tiny_and_non_finite_alpha() {
        assert!(evaluate_harman_region(1e-320, 0.4, 128).is_err());
        assert!(evaluate_harman_region(1e-12, 0.4, 128).is_err());
        assert!(evaluate_harman_region(0.0, 0.4, 128).is_err());
        assert!(evaluate_harman_region(f64::NAN, 0.4, 128).is_err());
        assert!(evaluate_harman_region(f64::INFINITY, 0.4, 128).is_err());
        assert!(evaluate_harman_region(0.25, f64::NAN, 128).is_err());
    }

    #[test]
    fn harman_respects_expired_deadline() {
        let expired = Deadline::from_duration(std::time::Duration::ZERO);
        let err = evaluate_harman_region_with_deadline(0.25, 0.4, 256, &expired).unwrap_err();
        assert!(matches!(err, CoreError::Timeout(_)), "unexpected: {err:?}");
    }
}

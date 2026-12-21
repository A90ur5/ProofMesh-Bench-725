//! Deterministic Chen (1+2) switching-sieve optimizer, Harman parity-wall
//! critical frontier scanner, and fixed-width asymmetric Type II window
//! optimizer (`pm-math-core` Math Engine v4, Track-I / Frontline I).
//!
//! Reuses `sieve_integral::LinearSieveTable`, `sieve_integral::gl16_integrate`,
//! and `sieve_integral::evaluate_harman_parity_deficit` with strict domain
//! bounds and explicit `unconditional_bv` vs `conditional_eh_exceeding_bv`
//! reachability labels.

use crate::harman::E_MINUS_GAMMA;
use crate::sieve_integral::{evaluate_harman_parity_deficit, gl16_integrate, LinearSieveTable};
use crate::{sha256_hex, CoreError, CoreResult, Deadline};
use serde::Serialize;

pub const MIN_THETA_BASE: f64 = 0.35;
pub const MAX_THETA_BASE: f64 = 0.65;
pub const MIN_GRID_STEPS: usize = 6;
pub const MAX_GRID_STEPS: usize = 40;
pub const MIN_BISECTION_ITERS: usize = 8;
pub const MAX_BISECTION_ITERS: usize = 40;
pub const MIN_FIXED_WIDTH: f64 = 0.10;
pub const MAX_FIXED_WIDTH: f64 = 0.80;

#[derive(Clone, Copy, Debug)]
pub struct HarmanOptimizeConfig {
    pub theta_base: f64,
    pub grid_steps: usize,
    pub bisection_iters: usize,
    pub fixed_width: f64,
}

#[derive(Clone, Debug, Serialize)]
pub struct ChenPointSummary {
    pub u: f64,
    pub v: f64,
    pub z_exp: f64,
    pub y_exp: f64,
    pub reachability_tier: String,
    pub main_lower_term: f64,
    pub half_p_penalty: f64,
    pub half_triple_switched_penalty: f64,
    pub chen_lower_constant: f64,
}

#[derive(Clone, Debug, Serialize)]
pub struct HarmanFrontierRow {
    pub theta: f64,
    pub reachability_tier: String,
    pub critical_half_width: Option<f64>,
    pub net_lower_at_critical: Option<f64>,
}

#[derive(Clone, Debug, Serialize)]
pub struct AsymmetricWindowSummary {
    pub width: f64,
    pub grid_samples: usize,
    pub symmetric_lo: f64,
    pub symmetric_hi: f64,
    pub symmetric_net_lower: f64,
    pub best_alpha: f64,
    pub best_hi: f64,
    pub best_net_lower: f64,
    pub gain_over_symmetric: f64,
    pub saturates_proxy_ceiling: bool,
}

#[derive(Clone, Debug, Serialize)]
pub struct HarmanOptimizeReport {
    /// Derived from the legacy sieve integral. Never eligible for V3 certification.
    pub v3_eligible: bool,
    pub theta_base: f64,
    pub grid_steps: usize,
    pub bisection_iters: usize,
    pub chen_1973_feasible: bool,
    pub chen_1973_baseline: Option<ChenPointSummary>,
    pub chen_best: Option<ChenPointSummary>,
    pub chen_gain_over_1973: Option<f64>,
    pub chen_candidates_evaluated: usize,
    pub parity_frontier: Vec<HarmanFrontierRow>,
    pub frontier_monotone_nonincreasing: bool,
    pub asymmetric_window: AsymmetricWindowSummary,
    pub honest_scope: String,
    pub report_sha256: String,
}

fn validate_config(cfg: HarmanOptimizeConfig) -> CoreResult<()> {
    if !cfg.theta_base.is_finite()
        || cfg.theta_base < MIN_THETA_BASE
        || cfg.theta_base > MAX_THETA_BASE
    {
        return Err(CoreError::Invalid(format!(
            "theta_base must be finite in {MIN_THETA_BASE}..={MAX_THETA_BASE}, got {}",
            cfg.theta_base
        )));
    }
    if !(MIN_GRID_STEPS..=MAX_GRID_STEPS).contains(&cfg.grid_steps) {
        return Err(CoreError::Invalid(format!(
            "grid_steps must be in {MIN_GRID_STEPS}..={MAX_GRID_STEPS}, got {}",
            cfg.grid_steps
        )));
    }
    if !(MIN_BISECTION_ITERS..=MAX_BISECTION_ITERS).contains(&cfg.bisection_iters) {
        return Err(CoreError::Invalid(format!(
            "bisection_iters must be in {MIN_BISECTION_ITERS}..={MAX_BISECTION_ITERS}, got {}",
            cfg.bisection_iters
        )));
    }
    if !cfg.fixed_width.is_finite()
        || cfg.fixed_width < MIN_FIXED_WIDTH
        || cfg.fixed_width > MAX_FIXED_WIDTH
    {
        return Err(CoreError::Invalid(format!(
            "fixed_width must be finite in {MIN_FIXED_WIDTH}..={MAX_FIXED_WIDTH}, got {}",
            cfg.fixed_width
        )));
    }
    Ok(())
}

/// Parametric Chen `1 + 2` switching-sieve lower bound at `(u, v; theta)` with
/// `z = N^{1/u}` and `y = N^{1/v}`. Matches `sieve_integral::evaluate_chen_1_2`
/// exactly at `(u=10, v=3, theta=0.5)`.
fn eval_chen_parametric(sieve: &LinearSieveTable, u: f64, v: f64, theta: f64) -> ChenPointSummary {
    let z_exp = 1.0 / u;
    let y_exp = 1.0 / v;
    let s0 = theta * u;

    let main_lower = u * E_MINUS_GAMMA * sieve.lower(s0);
    let half_p_penalty = 0.5
        * u
        * E_MINUS_GAMMA
        * gl16_integrate(z_exp, y_exp, 4, |t| {
            let s_t = (theta - t) * u;
            sieve.upper(s_t) / t
        });

    let switched_coeff = (1.0 / theta) * E_MINUS_GAMMA * sieve.upper(1.0);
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
    let reachability_tier = if theta <= 0.50 + 1e-12 {
        "unconditional_bv"
    } else {
        "conditional_eh_exceeding_bv"
    };

    ChenPointSummary {
        u,
        v,
        z_exp,
        y_exp,
        reachability_tier: reachability_tier.into(),
        main_lower_term: main_lower,
        half_p_penalty,
        half_triple_switched_penalty: half_triple_penalty,
        chen_lower_constant: chen_const,
    }
}

fn chen_domain_valid(u: f64, v: f64, theta: f64) -> bool {
    // Rigorous Chen (1+2) switching condition:
    // * `v <= 3.0` ensures `y^3 >= N`, forbidding unaccounted `p1*p2*p3` with `p1 >= y`;
    // * `v >= 2.2` keeps `y < N^{1/2}` so `P_2` semiprime counting stays well-posed;
    // * `1/v + 1/u < theta` and `theta * u > 2` keep linear-sieve upper/lower bounds valid.
    (2.2..=3.0).contains(&v)
        && (5.0..=16.0).contains(&u)
        && (1.0 / v + 1.0 / u) < theta
        && theta * u > 2.0
}

/// Optimize Chen (1+2) switching cutoffs, locate the Harman parity-wall
/// critical Type II half-width frontier across `theta ∈ [0.50, 0.58]`, and
/// compare asymmetric vs symmetric fixed-width Type II windows.
pub fn run_harman_optimizer(
    cfg: HarmanOptimizeConfig,
    deadline: &Deadline,
) -> CoreResult<HarmanOptimizeReport> {
    validate_config(cfg)?;
    deadline.check("harman-optimize setup")?;

    let sieve = LinearSieveTable::build(20, 256)?;
    let theta = cfg.theta_base;

    let chen_1973_feasible = chen_domain_valid(10.0, 3.0, theta);
    let chen_1973_baseline = if chen_1973_feasible {
        Some(eval_chen_parametric(&sieve, 10.0, 3.0, theta))
    } else {
        None
    };

    // 1. Deterministic 2D grid scan for Chen (1+2) switching cutoffs (y^3 >= N => v <= 3.0).
    let v_lo = 2.2f64;
    let v_hi = 3.0f64;
    let u_lo = 5.0f64;
    let u_hi = 16.0f64;
    let steps = cfg.grid_steps;
    let dv = (v_hi - v_lo) / (steps as f64);
    let du = (u_hi - u_lo) / (steps as f64);

    let mut best: Option<ChenPointSummary> = chen_1973_baseline.clone();
    let mut evaluated = 0usize;

    for iv in 0..=steps {
        deadline.check("chen grid outer loop")?;
        let v = v_lo + (iv as f64) * dv;
        for iu in 0..=steps {
            let u = u_lo + (iu as f64) * du;
            if !chen_domain_valid(u, v, theta) {
                continue;
            }
            let cand = eval_chen_parametric(&sieve, u, v, theta);
            evaluated += 1;
            if !cand.chen_lower_constant.is_finite() {
                continue;
            }
            let replace = match &best {
                None => true,
                Some(b) => cand.chen_lower_constant > b.chen_lower_constant,
            };
            if replace {
                best = Some(cand);
            }
        }
    }

    // Coordinate refinement around grid optimum (4 halving rounds).
    if let Some(mut cur) = best.clone() {
        let mut step_u = du * 0.5;
        let mut step_v = dv * 0.5;
        for _ in 0..4 {
            deadline.check("chen local refinement")?;
            let offsets = [-1.0f64, 0.0, 1.0];
            for &ov in &offsets {
                for &ou in &offsets {
                    if ov == 0.0 && ou == 0.0 {
                        continue;
                    }
                    let u = cur.u + ou * step_u;
                    let v = cur.v + ov * step_v;
                    if !chen_domain_valid(u, v, theta) {
                        continue;
                    }
                    let cand = eval_chen_parametric(&sieve, u, v, theta);
                    evaluated += 1;
                    if cand.chen_lower_constant.is_finite()
                        && cand.chen_lower_constant > cur.chen_lower_constant
                    {
                        cur = cand;
                    }
                }
            }
            step_u *= 0.5;
            step_v *= 0.5;
        }
        best = Some(cur);
    }

    let chen_gain = match (&best, &chen_1973_baseline) {
        (Some(b), Some(base)) => Some(b.chen_lower_constant - base.chen_lower_constant),
        _ => None,
    };

    // 2. Harman parity-wall critical half-width frontier via bisection.
    let frontier_thetas = [0.50f64, 0.52, 0.54, 0.56, 0.58];
    let mut frontier = Vec::with_capacity(frontier_thetas.len());
    for &ft in &frontier_thetas {
        deadline.check("harman frontier sweep")?;
        let tier = if ft <= 0.50 + 1e-12 {
            "unconditional_bv"
        } else {
            "conditional_eh_exceeding_bv"
        };
        let eval_hw = |hw: f64| -> CoreResult<f64> {
            let lo = (0.5 - hw).max(0.01);
            let hi = (0.5 + hw).min(0.99);
            Ok(evaluate_harman_parity_deficit(ft, lo, hi)?.net_prime_lower_bound)
        };

        let at_max = eval_hw(0.45)?;
        let at_min = eval_hw(0.005)?;
        if at_min > 0.0 {
            frontier.push(HarmanFrontierRow {
                theta: ft,
                reachability_tier: tier.into(),
                critical_half_width: Some(0.005),
                net_lower_at_critical: Some(at_min),
            });
        } else if at_max <= 0.0 {
            frontier.push(HarmanFrontierRow {
                theta: ft,
                reachability_tier: tier.into(),
                critical_half_width: None,
                net_lower_at_critical: Some(at_max),
            });
        } else {
            let mut lo_hw = 0.005f64;
            let mut hi_hw = 0.45f64;
            let mut last_val = at_max;
            for _ in 0..cfg.bisection_iters {
                deadline.check("harman frontier bisection")?;
                let mid = 0.5 * (lo_hw + hi_hw);
                let val = eval_hw(mid)?;
                if val > 0.0 {
                    hi_hw = mid;
                    last_val = val;
                } else {
                    lo_hw = mid;
                }
            }
            frontier.push(HarmanFrontierRow {
                theta: ft,
                reachability_tier: tier.into(),
                critical_half_width: Some(hi_hw),
                net_lower_at_critical: Some(last_val),
            });
        }
    }

    let mut monotone = true;
    for pair in frontier.windows(2) {
        match (pair[0].critical_half_width, pair[1].critical_half_width) {
            (Some(a), Some(b)) => {
                if b > a + 1e-6 {
                    monotone = false;
                }
            }
            (Some(_), None) => {
                // Larger theta losing feasibility violates monotonicity.
                monotone = false;
            }
            _ => {}
        }
    }

    // 3. Fixed-width asymmetric Type II window deterministic dense scan
    //    (step-function proxy is non-unimodal and may saturate at 1.0 when
    //    covering [2*t_min, 0.5] = [0.16, 0.50]).
    let w = cfg.fixed_width;
    let sym_lo = (0.5 - 0.5 * w).max(0.02);
    let sym_hi = (sym_lo + w).min(0.98);
    let sym_net = evaluate_harman_parity_deficit(theta, sym_lo, sym_hi)?.net_prime_lower_bound;
    if !sym_net.is_finite() {
        return Err(CoreError::Overflow(
            "non-finite symmetric window lower bound".into(),
        ));
    }

    let alpha_min = 0.02f64;
    let alpha_max = (0.98 - w).max(alpha_min);
    let grid_samples = 49usize;
    let mut best_alpha = sym_lo;
    let mut best_net = sym_net;

    if alpha_max > alpha_min + 1e-9 {
        let step = (alpha_max - alpha_min) / ((grid_samples - 1) as f64);
        for i in 0..grid_samples {
            deadline.check("asymmetric window dense scan")?;
            let alpha = alpha_min + (i as f64) * step;
            let val =
                evaluate_harman_parity_deficit(theta, alpha, alpha + w)?.net_prime_lower_bound;
            if val.is_finite() && val > best_net {
                best_net = val;
                best_alpha = alpha;
            }
        }
    }
    let saturates_proxy_ceiling = best_net >= 1.0 - 1e-12;

    let mut report = HarmanOptimizeReport {
        v3_eligible: false,
        theta_base: theta,
        grid_steps: cfg.grid_steps,
        bisection_iters: cfg.bisection_iters,
        chen_1973_feasible,
        chen_1973_baseline,
        chen_best: best,
        chen_gain_over_1973: chen_gain,
        chen_candidates_evaluated: evaluated,
        parity_frontier: frontier,
        frontier_monotone_nonincreasing: monotone,
        asymmetric_window: AsymmetricWindowSummary {
            width: w,
            grid_samples,
            symmetric_lo: sym_lo,
            symmetric_hi: sym_hi,
            symmetric_net_lower: sym_net,
            best_alpha,
            best_hi: best_alpha + w,
            best_net_lower: best_net,
            gain_over_symmetric: best_net - sym_net,
            saturates_proxy_ceiling,
        },
        honest_scope:
            "numerical_sieve_parameter_optimization_theta_gt_half_is_conditional_eh_not_bv".into(),
        report_sha256: String::new(),
    };
    let bytes = serde_json::to_vec(&report)
        .map_err(|e| CoreError::Invalid(format!("serialize harman-optimize report: {e}")))?;
    report.report_sha256 = sha256_hex(&bytes);
    Ok(report)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

    #[test]
    fn harman_optimizer_beats_or_matches_chen_1973_and_frontier_is_monotone() {
        let dl = Deadline::from_secs(30);
        let rep = run_harman_optimizer(
            HarmanOptimizeConfig {
                theta_base: 0.5,
                grid_steps: 10,
                bisection_iters: 12,
                fixed_width: 0.40,
            },
            &dl,
        )
        .expect("optimize");
        assert!(rep.chen_1973_feasible);
        let base = rep.chen_1973_baseline.as_ref().unwrap();
        let best = rep.chen_best.as_ref().unwrap();
        assert!(best.chen_lower_constant + 1e-12 >= base.chen_lower_constant);
        assert!(rep.frontier_monotone_nonincreasing);
        assert!(
            rep.asymmetric_window.best_net_lower + 1e-12
                >= rep.asymmetric_window.symmetric_net_lower
        );
    }

    #[test]
    fn harman_optimizer_rejects_bad_params_and_expired_deadline() {
        let dl = Deadline::from_secs(10);
        assert!(run_harman_optimizer(
            HarmanOptimizeConfig {
                theta_base: f64::NAN,
                grid_steps: 10,
                bisection_iters: 10,
                fixed_width: 0.4
            },
            &dl
        )
        .is_err());
        assert!(run_harman_optimizer(
            HarmanOptimizeConfig {
                theta_base: 0.5,
                grid_steps: 2,
                bisection_iters: 10,
                fixed_width: 0.4
            },
            &dl
        )
        .is_err());
        let expired = Deadline::from_duration(Duration::ZERO);
        assert!(matches!(
            run_harman_optimizer(
                HarmanOptimizeConfig {
                    theta_base: 0.5,
                    grid_steps: 8,
                    bisection_iters: 10,
                    fixed_width: 0.4
                },
                &expired
            ),
            Err(CoreError::Timeout(_))
        ));
    }
}

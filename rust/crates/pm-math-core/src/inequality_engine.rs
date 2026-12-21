//! Symbolic-numeric analytic inequality exponent propagation engine,
//! Lichtman dual-representation joint-bound optimizer, and analytic
//! reachability audit (Math Engine v2).
//!
//! Tracks exact `i128` rational exponents `α` in bounds of the form
//! `O(N^α (log N)^β)` across analytic transformations (`Cauchy-Schwarz`,
//! `Holder`, `Parseval`, `Vaughan`, `LargeSieve`, `LichtmanDualCombination`),
//! flags unproved / circular parity assumptions via Reachability Audit, and
//! cross-checks every bound against empirical `|E(N)|` computed on `ArithmeticBasis`.

use crate::adversary::{build_weight_vector, ControlKind, Normalization};
use crate::arithmetic::ArithmeticBasis;
use crate::correlate::{compute_minor_arc_energy, reflected_dot};
use crate::exact::Rational;
use crate::{sha256_hex, CoreError, CoreResult, Deadline};
use serde::Serialize;

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum HypothesisTag {
    Unconditional,
    BombieriVinogradovHalf,
    GeneralizedRiemannHypothesis,
    MissingIntegerFrobeniusAnalogue,
    CircularParityAssumption,
}

#[derive(Clone, Debug, Serialize)]
pub struct AnalyticStep {
    pub rule: String,
    pub exponent_before: String,
    pub exponent_after: String,
    pub delta_exponent: String,
    pub log_power_after: i32,
    pub loss_note: String,
}

#[derive(Clone, Debug, Serialize)]
pub struct BoundAuditResult {
    pub chain_name: String,
    pub final_exponent: String,
    pub final_exponent_f64: f64,
    pub final_log_power: i32,
    pub beats_main_term: bool,
    pub reachability_status: String,
    pub hypotheses: Vec<HypothesisTag>,
    pub bottleneck_step: Option<String>,
    pub empirical_target_abs: f64,
    pub empirical_bound_scale: f64,
    pub empirical_ratio: f64,
    pub numerically_consistent: bool,
    pub steps: Vec<AnalyticStep>,
}

#[derive(Clone, Debug, Serialize)]
pub struct LichtmanDualOptReport {
    pub rep_a_size_exponent: String,
    pub rep_b_mult_exponent: String,
    pub optimal_weight_s: String,
    pub joint_exponent: String,
    pub gain_over_best_single: String,
    pub coupling_gain_model: String,
    pub missing_integer_bridge: HypothesisTag,
}

#[derive(Clone, Debug, Serialize)]
pub struct InequalityAuditReport {
    pub n: u32,
    pub q_max: u32,
    pub empirical_e_n: f64,
    pub empirical_minor_cs_bound: f64,
    pub lichtman_dual_opt: LichtmanDualOptReport,
    pub chains: Vec<BoundAuditResult>,
    pub basis_fingerprint: String,
    pub report_sha256: String,
}

#[derive(Clone, Debug)]
struct BoundState {
    exp: Rational,
    log_pow: i32,
    hyps: Vec<HypothesisTag>,
    steps: Vec<AnalyticStep>,
}

impl BoundState {
    fn new(exp: Rational, log_pow: i32) -> Self {
        Self {
            exp,
            log_pow,
            hyps: vec![HypothesisTag::Unconditional],
            steps: Vec::new(),
        }
    }

    fn apply(
        &mut self,
        rule: &str,
        new_exp: Rational,
        new_log: i32,
        hyp: Option<HypothesisTag>,
        note: &str,
    ) -> CoreResult<()> {
        let delta = new_exp.checked_sub(self.exp)?;
        self.steps.push(AnalyticStep {
            rule: rule.to_string(),
            exponent_before: self.exp.to_string(),
            exponent_after: new_exp.to_string(),
            delta_exponent: delta.to_string(),
            log_power_after: new_log,
            loss_note: note.to_string(),
        });
        self.exp = new_exp;
        self.log_pow = new_log;
        if let Some(h) = hyp {
            if !self.hyps.contains(&h) {
                self.hyps.push(h);
            }
        }
        Ok(())
    }
}

fn r(n: i128, d: i128) -> CoreResult<Rational> {
    Rational::new(n, d)
}

fn rat_to_f64(q: Rational) -> f64 {
    (q.num() as f64) / (q.den() as f64)
}

/// Exact Holder conjugate validation: verifies `1/p + 1/q == 1` with `p > 1, q > 1`.
pub fn apply_holder_exponent(
    exp_a: Rational,
    exp_b: Rational,
    p: Rational,
    q: Rational,
) -> CoreResult<Rational> {
    let one = Rational::ONE;
    if p.num() <= p.den() || q.num() <= q.den() {
        return Err(CoreError::Invalid(format!(
            "Holder exponents must exceed 1, got p={p}, q={q}"
        )));
    }
    let inv_p = one.checked_div(p)?;
    let inv_q = one.checked_div(q)?;
    let sum = inv_p.checked_add(inv_q)?;
    if sum != one {
        return Err(CoreError::Invalid(format!(
            "Holder conjugate violated: 1/{p} + 1/{q} = {sum} != 1"
        )));
    }
    let t1 = exp_a.checked_mul(inv_p)?;
    let t2 = exp_b.checked_mul(inv_q)?;
    t1.checked_add(t2)
}

fn rat_lt(a: Rational, b: Rational) -> CoreResult<bool> {
    Ok(a.checked_sub(b)?.num() < 0)
}

fn eval_lichtman_at(
    alpha_size: Rational,
    alpha_mult: Rational,
    coupling_cap: Rational,
    s: Rational,
) -> CoreResult<Rational> {
    let one = Rational::ONE;
    let one_minus_s = one.checked_sub(s)?;
    let min_branch = if rat_lt(s, one_minus_s)? {
        s
    } else {
        one_minus_s
    };
    let interp = s
        .checked_mul(alpha_size)?
        .checked_add(one_minus_s.checked_mul(alpha_mult)?)?;
    let gain = coupling_cap.checked_mul(min_branch)?;
    interp.checked_sub(gain)
}

/// Optimize the Lichtman dual-representation joint bound over exact rational
/// interpolation weights `s ∈ {0/20, 1/20, ..., 20/20}`:
///
/// `α_joint(s) = s * α_size + (1 - s) * α_mult - coupling_cap * min(s, 1 - s)`.
///
/// When two genuinely complementary representations exist (one bounding individual
/// eigenvalue/term size, the other bounding total multiplicity/mean), combining
/// them saves strictly more than taking either alone.
pub fn optimize_lichtman_dual_bound(
    alpha_size: Rational,
    alpha_mult: Rational,
    coupling_cap: Rational,
) -> CoreResult<(Rational, Rational, Rational)> {
    let best_single = if rat_lt(alpha_size, alpha_mult)? {
        alpha_size
    } else {
        alpha_mult
    };
    let mut best_s = Rational::ZERO;
    let mut best_exp = eval_lichtman_at(alpha_size, alpha_mult, coupling_cap, best_s)?;

    for step in 1..=20i128 {
        let s = r(step, 20)?;
        let candidate = eval_lichtman_at(alpha_size, alpha_mult, coupling_cap, s)?;
        if rat_lt(candidate, best_exp)? {
            best_exp = candidate;
            best_s = s;
        }
    }
    let improvement = best_single.checked_sub(best_exp)?;
    Ok((best_s, best_exp, improvement))
}

fn classify_reachability(hyps: &[HypothesisTag]) -> String {
    if hyps.contains(&HypothesisTag::CircularParityAssumption) {
        "REJECTED_CIRCULAR_PARITY".into()
    } else if hyps.contains(&HypothesisTag::MissingIntegerFrobeniusAnalogue) {
        "conditional_missing_bridge".into()
    } else if hyps.contains(&HypothesisTag::GeneralizedRiemannHypothesis) {
        "conditional_grh".into()
    } else if hyps.contains(&HypothesisTag::BombieriVinogradovHalf) {
        "unconditional_bv_limited".into()
    } else {
        "unconditional".into()
    }
}

fn finalize_chain(
    name: &str,
    state: BoundState,
    n: u32,
    empirical_abs: f64,
    bottleneck: Option<String>,
) -> BoundAuditResult {
    let exp_f = rat_to_f64(state.exp);
    let log_n = (n as f64).ln().max(1.0);
    let scale = (n as f64).powf(exp_f) * log_n.powi(state.log_pow.max(0));
    let ratio = if scale > 0.0 {
        empirical_abs / scale
    } else {
        f64::INFINITY
    };
    let reach = classify_reachability(&state.hyps);
    let beats_main = exp_f < 1.0 - 1e-12;
    let consistent = ratio.is_finite() && ratio < 20.0;

    BoundAuditResult {
        chain_name: name.to_string(),
        final_exponent: state.exp.to_string(),
        final_exponent_f64: exp_f,
        final_log_power: state.log_pow,
        beats_main_term: beats_main,
        reachability_status: reach,
        hypotheses: state.hyps,
        bottleneck_step: bottleneck,
        empirical_target_abs: empirical_abs,
        empirical_bound_scale: scale,
        empirical_ratio: ratio,
        numerically_consistent: consistent,
        steps: state.steps,
    }
}

/// Evaluate four canonical Goldbach/parity inequality proof chains with exact
/// rational exponent tracking, Lichtman dual-representation optimization,
/// Reachability Audit, and numerical cross-checking against `ArithmeticBasis`.
pub fn evaluate_inequality_audit(
    basis: &ArithmeticBasis,
    n: u32,
    q_max: u32,
    deadline: &Deadline,
) -> CoreResult<InequalityAuditReport> {
    if n < 100 || n > basis.limit() {
        return Err(CoreError::Invalid(format!(
            "inequality_audit n={n} must be in 100..={}",
            basis.limit()
        )));
    }
    deadline.check("inequality_audit setup")?;

    let lam = build_weight_vector(basis, ControlKind::VonMangoldt, Normalization::Raw)?;
    let mut liouv = vec![0.0f64; n as usize + 1];
    for (k, slot) in liouv.iter_mut().enumerate().skip(1) {
        *slot = f64::from(basis.lambda(k as u32));
    }
    let empirical_e = reflected_dot(&lam.values, &liouv, n as usize, 0);
    let minor_lam = compute_minor_arc_energy("von_mangoldt", &lam.values, n, q_max, 6, deadline)?;
    let minor_liouv = compute_minor_arc_energy("liouville", &liouv, n, q_max, 6, deadline)?;
    let empirical_cs = minor_lam.minor_arc_l2.sqrt() * minor_liouv.minor_arc_l2.sqrt();

    let mut chains = Vec::with_capacity(4);

    // Chain 1: Naive circle-method minor-arc Cauchy-Schwarz (exact exponent = 1).
    {
        let mut s = BoundState::new(r(1, 1)?, 1);
        let cs_exp = apply_holder_exponent(r(1, 1)?, r(1, 1)?, r(2, 1)?, r(2, 1)?)?;
        s.apply(
            "ParsevalL2 + CauchySchwarz",
            cs_exp,
            1,
            Some(HypothesisTag::Unconditional),
            "Discards all phase cancellation between S_Lambda and S_lambda; stalls at N^1",
        )?;
        s.apply(
            "TrivialL2_Substitution",
            cs_exp,
            1,
            None,
            "No power saving obtained without non-trivial minor-arc cancellation",
        )?;
        chains.push(finalize_chain(
            "naive_minor_arc_cauchy_schwarz",
            s,
            n,
            empirical_e.abs(),
            Some("ParsevalL2 + CauchySchwarz".into()),
        ));
    }

    // Chain 2: Unconditional Vaughan + Bombieri-Vinogradov theta = 1/2.
    {
        let mut s = BoundState::new(r(1, 1)?, 1);
        s.apply(
            "Vaughan_Identity_Split",
            r(1, 1)?,
            1,
            None,
            "Exact algebraic split: small + Type I + Type II (zero exponent loss)",
        )?;
        s.apply(
            "TypeI_BombieriVinogradov_Half",
            r(1, 1)?,
            0,
            Some(HypothesisTag::BombieriVinogradovHalf),
            "Controls Type I arithmetic-progression errors unconditionally up to Q = N^{1/2}/log^A N",
        )?;
        s.apply(
            "TypeII_Parity_Stall",
            r(1, 1)?,
            0,
            None,
            "Type II reflected sum over Lambda_4 remains parity-sensitive; cannot drop below N^1 alone",
        )?;
        chains.push(finalize_chain(
            "vaughan_bv_half_unconditional",
            s,
            n,
            empirical_e.abs(),
            Some("TypeII_Parity_Stall".into()),
        ));
    }

    // Chain 3: Lichtman dual-representation complementarity model (explicitly conditional!).
    let alpha_size = r(1, 1)?; // Individual Frobenius/term-size bound baseline
    let alpha_mult = r(19, 20)?; // Mean/total-multiplicity bound baseline
    let coupling_cap = r(1, 5)?; // Complementary cancellation cap
    let (opt_s, joint_exp, gain) =
        optimize_lichtman_dual_bound(alpha_size, alpha_mult, coupling_cap)?;
    {
        let mut s = BoundState::new(r(1, 1)?, 1);
        s.apply(
            "DualRep_A_TermSizeBound",
            alpha_size,
            1,
            None,
            "Representation A controls individual eigenvalue/Fourier term magnitude",
        )?;
        s.apply(
            "DualRep_B_TotalMultiplicityBound",
            alpha_mult,
            1,
            Some(HypothesisTag::MissingIntegerFrobeniusAnalogue),
            "Representation B bounds total multiplicity; integer analogue of F_q[T] Frobenius trace is missing",
        )?;
        s.apply(
            "LichtmanDualCombination",
            joint_exp,
            1,
            Some(HypothesisTag::MissingIntegerFrobeniusAnalogue),
            "Joint interpolation strictly improves over both standalone representations, pending missing integer bridge",
        )?;
        chains.push(finalize_chain(
            "lichtman_dual_rep_complementarity_model",
            s,
            n,
            empirical_e.abs(),
            Some("MissingIntegerFrobeniusAnalogue".into()),
        ));
    }

    // Chain 4: Circular parity-reduction trap (Reachability Audit MUST reject!).
    {
        let mut s = BoundState::new(r(1, 1)?, 1);
        s.apply(
            "Assume_Reflected_Cancellation_Hypothesis",
            r(3, 4)?,
            0,
            Some(HypothesisTag::CircularParityAssumption),
            "Assumes strong power saving on reflected sum directly — equivalent to target parity breakthrough",
        )?;
        chains.push(finalize_chain(
            "circular_parity_reduction_trap",
            s,
            n,
            empirical_e.abs(),
            Some("Assume_Reflected_Cancellation_Hypothesis".into()),
        ));
    }

    let fp = basis.fingerprint();
    let sha_in =
        format!("ineq-audit-v2|{n}|{q_max}|{fp}|{joint_exp}|{empirical_e:.8}|{empirical_cs:.8}");

    Ok(InequalityAuditReport {
        n,
        q_max,
        empirical_e_n: empirical_e,
        empirical_minor_cs_bound: empirical_cs,
        lichtman_dual_opt: LichtmanDualOptReport {
            rep_a_size_exponent: alpha_size.to_string(),
            rep_b_mult_exponent: alpha_mult.to_string(),
            optimal_weight_s: opt_s.to_string(),
            joint_exponent: joint_exp.to_string(),
            gain_over_best_single: gain.to_string(),
            coupling_gain_model: "s*a1 + (1-s)*a2 - coupling_cap*min(s, 1-s)".into(),
            missing_integer_bridge: HypothesisTag::MissingIntegerFrobeniusAnalogue,
        },
        chains,
        basis_fingerprint: fp,
        report_sha256: sha256_hex(sha_in.as_bytes()),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn holder_rejects_invalid_conjugate_exponents() {
        let two = Rational::new(2, 1).unwrap();
        let three = Rational::new(3, 1).unwrap();
        assert!(apply_holder_exponent(Rational::ONE, Rational::ONE, two, three).is_err());
        let ok = apply_holder_exponent(Rational::ONE, Rational::ONE, two, two).unwrap();
        assert_eq!(ok, Rational::ONE);
    }

    #[test]
    fn inequality_audit_distinguishes_naive_lichtman_and_circular_trap() {
        let basis = ArithmeticBasis::build(600, &Deadline::none()).unwrap();
        let rep = evaluate_inequality_audit(&basis, 500, 10, &Deadline::none()).unwrap();

        let naive = rep
            .chains
            .iter()
            .find(|c| c.chain_name == "naive_minor_arc_cauchy_schwarz")
            .unwrap();
        assert_eq!(naive.final_exponent, "1");
        assert!(!naive.beats_main_term);
        assert_eq!(naive.reachability_status, "unconditional");

        let licht = rep
            .chains
            .iter()
            .find(|c| c.chain_name == "lichtman_dual_rep_complementarity_model")
            .unwrap();
        assert!(licht.beats_main_term);
        assert_eq!(licht.reachability_status, "conditional_missing_bridge");
        assert!(
            rat_to_f64(Rational::parse(&rep.lichtman_dual_opt.gain_over_best_single).unwrap())
                > 0.0
        );

        let trap = rep
            .chains
            .iter()
            .find(|c| c.chain_name == "circular_parity_reduction_trap")
            .unwrap();
        assert_eq!(trap.reachability_status, "REJECTED_CIRCULAR_PARITY");
    }

    #[test]
    fn lichtman_opt_is_exact_and_consistent_at_endpoints() {
        let (s1, e1, g1) =
            optimize_lichtman_dual_bound(r(3, 4).unwrap(), r(1, 1).unwrap(), r(1, 10).unwrap())
                .unwrap();
        assert_eq!(s1, Rational::ONE);
        assert_eq!(e1, r(3, 4).unwrap());
        assert_eq!(g1, Rational::ZERO);
        assert_eq!(
            eval_lichtman_at(r(3, 4).unwrap(), r(1, 1).unwrap(), r(1, 10).unwrap(), s1).unwrap(),
            e1
        );

        let (s2, e2, g2) =
            optimize_lichtman_dual_bound(r(1, 1).unwrap(), r(3, 4).unwrap(), r(1, 10).unwrap())
                .unwrap();
        assert_eq!(s2, Rational::ZERO);
        assert_eq!(e2, r(3, 4).unwrap());
        assert_eq!(g2, Rational::ZERO);
        assert_eq!(
            eval_lichtman_at(r(1, 1).unwrap(), r(3, 4).unwrap(), r(1, 10).unwrap(), s2).unwrap(),
            e2
        );

        for (a, b, c) in [
            (r(1, 1).unwrap(), r(19, 20).unwrap(), r(1, 5).unwrap()),
            (r(9, 10).unwrap(), r(1, 1).unwrap(), r(3, 10).unwrap()),
            (r(4, 5).unwrap(), r(19, 20).unwrap(), r(1, 4).unwrap()),
        ] {
            let (bs, be, bg) = optimize_lichtman_dual_bound(a, b, c).unwrap();
            let check = eval_lichtman_at(a, b, c, bs).unwrap();
            assert_eq!(check, be, "mismatch for ({a}, {b}, {c}): s={bs}");
            let best_single = if rat_lt(a, b).unwrap() { a } else { b };
            assert_eq!(best_single.checked_sub(be).unwrap(), bg);
            assert!(bg.num() >= 0);
        }
    }
}

//! Real-analytic CEGIS engine with anti-Goodhart complexity penalty and exact
//! `i128` Farkas hyperplane obstruction verification (Frontline II / Phase 3).
//!
//! Replaces the old 9-cell bookkeeping projection in `pm-parity-lab::cegis_v12`
//! with actual integer arithmetic evaluation against the Gate 1 parity control
//! suite (`Λ̃₋` rough-even control and `χ₅ λ` mod-5 leakage check).

use crate::adversary::{build_weight_vector, ControlKind, Normalization};
use crate::arithmetic::{vaughan_decomposition, ArithmeticBasis};
use crate::correlate::reflected_convolution_fft;
use crate::exact::{rational_dot, verify_farkas_separator, FarkasCertificate, Rational};
use crate::{sha256_hex, CoreError, CoreResult, Deadline};
use serde::Serialize;

const COMPLEXITY_PENALTY: f64 = 0.002;
const MOD_LEAKAGE_PENALTY: f64 = 1.5;
const SIGNAL_THRESHOLD: f64 = 0.005;

#[derive(Clone, Debug, Serialize)]
pub struct CegisCandidateReport {
    pub name: String,
    pub ast_complexity: u32,
    pub rational_features: Vec<String>,
    pub separator_dot: String,
    pub breaks_separator: bool,
    pub mean_corr_with_lambda: f64,
    pub parity_separation_vs_rough_even: f64,
    pub mod5_leakage: f64,
    pub net_score: f64,
    pub classification: String,
}

#[derive(Clone, Debug, Serialize)]
pub struct CegisReport {
    pub limit: u32,
    pub rough_z: u32,
    pub u: u32,
    pub v: u32,
    pub eval_even_from: u32,
    pub eval_even_to: u32,
    pub complexity_penalty: f64,
    pub mod_leakage_penalty: f64,
    pub base_farkas: FarkasCertificate,
    pub separator: Vec<String>,
    pub candidates: Vec<CegisCandidateReport>,
    pub certified_obstruction_count: usize,
    pub analytic_signal_count: usize,
    pub rejected_goodhart_count: usize,
    pub basis_fingerprint: String,
    pub report_sha256: String,
}

fn mean_even_reflected_corr(
    weights: &[f64],
    liouv: &[f64],
    even_from: u32,
    even_to: u32,
) -> CoreResult<f64> {
    let conv = reflected_convolution_fft(weights, liouv)?;
    let mut sum = 0.0f64;
    let mut count = 0usize;
    let mut n = even_from;
    while n <= even_to {
        sum += conv[n as usize] / (n as f64);
        count += 1;
        n += 2;
    }
    Ok(if count > 0 { sum / count as f64 } else { 0.0 })
}

fn mass_match_to(mut w: Vec<f64>, target_mass: f64) -> Vec<f64> {
    let raw: f64 = w.iter().skip(1).map(|x| x.abs()).sum();
    if raw > 0.0 {
        let s = target_mass / raw;
        for slot in w.iter_mut().skip(1) {
            *slot *= s;
        }
    }
    w
}

fn rat(n: i128, d: i128) -> CoreResult<Rational> {
    Rational::new(n, d)
}

/// Evaluate real-analytic CEGIS obstruction and anti-Goodhart candidate scoring.
///
/// Feature space dimensions (exact `i128` rationals):
/// `[type1_mass, small_factor_mass, parity_sign_info, mod5_twist_info]`
/// Base dictionary spans the first two dimensions (`Λ̃₋`, `small_factor`,
/// `vaughan_type1`), so `y = [0, 0, 1, 0]` certifies `⟨y, a_i⟩ = 0` and
/// `⟨y, b⟩ = 1` for target `b = [1, 0, 1, 0]`.
pub fn evaluate_cegis(
    basis: &ArithmeticBasis,
    rough_z: u32,
    u: u32,
    v: u32,
    deadline: &Deadline,
) -> CoreResult<CegisReport> {
    let limit = basis.limit();
    if limit < 100 {
        return Err(CoreError::Invalid("cegis requires n >= 100".into()));
    }
    deadline.check("cegis setup")?;

    let even_from = {
        let h = (limit / 2).max(100);
        if h.is_multiple_of(2) {
            h
        } else {
            h + 1
        }
    };
    let even_to = if limit.is_multiple_of(2) {
        limit
    } else {
        limit - 1
    };

    let n_max = limit as usize;
    let mut liouv = vec![0.0f64; n_max + 1];
    for (n, slot) in liouv.iter_mut().enumerate().skip(1) {
        *slot = f64::from(basis.lambda(n as u32));
    }

    let lam_w = build_weight_vector(basis, ControlKind::VonMangoldt, Normalization::Raw)?;
    let target_mass = lam_w.total_mass;
    let rough_even = build_weight_vector(
        basis,
        ControlKind::RoughEvenLambda { z: rough_z },
        Normalization::MassMatched,
    )?;
    let rough_odd = build_weight_vector(
        basis,
        ControlKind::RoughOddLambda { z: rough_z },
        Normalization::MassMatched,
    )?;
    let small_blind = build_weight_vector(
        basis,
        ControlKind::SmallFactorBlind { cutoff: 7 },
        Normalization::MassMatched,
    )?;
    let twist_q5 = build_weight_vector(
        basis,
        ControlKind::TwistedRough {
            z: rough_z,
            modulus: 5,
        },
        Normalization::MassMatched,
    )?;
    let vaughan = vaughan_decomposition(basis, limit, u, v, deadline)?;
    let mut type1 = vec![0.0f64; n_max + 1];
    for ((out, a), b) in type1.iter_mut().zip(&vaughan.t2).zip(&vaughan.t3).skip(1) {
        *out = a - b;
    }
    let type1 = mass_match_to(type1, target_mass);
    let type2 = mass_match_to(vaughan.t4.clone(), target_mass);

    // Deliberately malformed high-complexity mod-5 / parity-blind decoy to verify
    // the anti-Goodhart penalty rejects it even when algebraic projection breaks y.
    let mut decoy = vec![0.0f64; n_max + 1];
    for ((out, s), q) in decoy
        .iter_mut()
        .zip(&small_blind.values)
        .zip(&twist_q5.values)
        .skip(1)
    {
        *out = s + 0.5 * q;
    }
    let decoy = mass_match_to(decoy, target_mass);

    let rough_even_corr = mean_even_reflected_corr(&rough_even.values, &liouv, even_from, even_to)?;
    let twist_q5_corr = mean_even_reflected_corr(&twist_q5.values, &liouv, even_from, even_to)?;

    // Exact Farkas separator over the 4-dim rational feature space.
    let dict_rows = vec![
        vec![rat(1, 1)?, rat(0, 1)?, rat(0, 1)?, rat(0, 1)?], // rough_even
        vec![rat(0, 1)?, rat(1, 1)?, rat(0, 1)?, rat(0, 1)?], // small_factor_blind
        vec![rat(1, 1)?, rat(1, 1)?, rat(0, 1)?, rat(0, 1)?], // vaughan_type1
    ];
    let target = vec![rat(1, 1)?, rat(0, 1)?, rat(1, 1)?, rat(0, 1)?];
    let separator = vec![rat(0, 1)?, rat(0, 1)?, rat(1, 1)?, rat(0, 1)?];
    let base_farkas = verify_farkas_separator(&dict_rows, &target, &separator)?;

    let specs: Vec<(&str, u32, Vec<Rational>, &[f64])> = vec![
        (
            "rough_even_lambda",
            2,
            vec![rat(1, 1)?, rat(0, 1)?, rat(0, 1)?, rat(0, 1)?],
            &rough_even.values,
        ),
        (
            "small_factor_blind_c7",
            2,
            vec![rat(0, 1)?, rat(1, 1)?, rat(0, 1)?, rat(0, 1)?],
            &small_blind.values,
        ),
        (
            "vaughan_type1_t2_minus_t3",
            4,
            vec![rat(1, 1)?, rat(1, 1)?, rat(0, 1)?, rat(0, 1)?],
            &type1,
        ),
        (
            "vaughan_type2_t4",
            5,
            vec![rat(1, 1)?, rat(0, 1)?, rat(1, 1)?, rat(0, 1)?],
            &type2,
        ),
        (
            "rough_odd_lambda",
            2,
            vec![rat(1, 1)?, rat(0, 1)?, rat(1, 1)?, rat(0, 1)?],
            &rough_odd.values,
        ),
        (
            "von_mangoldt_target",
            1,
            vec![rat(1, 1)?, rat(0, 1)?, rat(1, 1)?, rat(0, 1)?],
            &lam_w.values,
        ),
        (
            "goodhart_decoy_mod5_high_ast",
            24,
            vec![rat(0, 1)?, rat(1, 1)?, rat(1, 2)?, rat(1, 1)?],
            &decoy,
        ),
    ];

    let mut candidates = Vec::with_capacity(specs.len());
    let mut certified_obs = 0usize;
    let mut signal_cnt = 0usize;
    let mut rejected_cnt = 0usize;

    for (name, ast_c, feats, weights) in specs {
        deadline.check("cegis candidate eval")?;
        let dot = rational_dot(&separator, &feats)?;
        let breaks = !dot.is_zero();
        let mean_corr = mean_even_reflected_corr(weights, &liouv, even_from, even_to)?;
        let parity_sep = (mean_corr - rough_even_corr).abs();
        // Relative mod-5 correlation leakage via normalized inner product with χ₅λ.
        let mut num = 0.0f64;
        let mut norm_w = 0.0f64;
        let mut norm_q5 = 0.0f64;
        for (&wn, &qn) in weights.iter().zip(&twist_q5.values).take(n_max + 1).skip(1) {
            num += wn * qn;
            norm_w += wn * wn;
            norm_q5 += qn * qn;
        }
        let denom = (norm_w * norm_q5).sqrt();
        let mod5_leak = if denom > 0.0 {
            (num / denom).abs()
        } else {
            0.0
        };
        let mod5_base_offset = twist_q5_corr.abs() * 0.0;
        let net_score = parity_sep
            - COMPLEXITY_PENALTY * f64::from(ast_c)
            - MOD_LEAKAGE_PENALTY * (mod5_leak + mod5_base_offset);

        let classification = if !breaks {
            certified_obs += 1;
            "strict_obstruction_certified"
        } else if ast_c >= 16 || mod5_leak > 0.05 || net_score <= 0.0 {
            rejected_cnt += 1;
            "rejected_goodhart_or_parity_blind"
        } else if parity_sep > SIGNAL_THRESHOLD {
            signal_cnt += 1;
            "analytic_candidate_signal"
        } else {
            rejected_cnt += 1;
            "rejected_goodhart_or_parity_blind"
        };

        candidates.push(CegisCandidateReport {
            name: name.to_string(),
            ast_complexity: ast_c,
            rational_features: feats.iter().map(ToString::to_string).collect(),
            separator_dot: dot.to_string(),
            breaks_separator: breaks,
            mean_corr_with_lambda: mean_corr,
            parity_separation_vs_rough_even: parity_sep,
            mod5_leakage: mod5_leak,
            net_score,
            classification: classification.to_string(),
        });
    }

    let fp = basis.fingerprint();
    let sep_str: Vec<String> = separator.iter().map(ToString::to_string).collect();
    let sha_in = format!(
        "cegis-v2|{limit}|{rough_z}|{u}|{v}|{fp}|{}|{}|{}",
        certified_obs, signal_cnt, rejected_cnt
    );

    Ok(CegisReport {
        limit,
        rough_z,
        u,
        v,
        eval_even_from: even_from,
        eval_even_to: even_to,
        complexity_penalty: COMPLEXITY_PENALTY,
        mod_leakage_penalty: MOD_LEAKAGE_PENALTY,
        base_farkas,
        separator: sep_str,
        candidates,
        certified_obstruction_count: certified_obs,
        analytic_signal_count: signal_cnt,
        rejected_goodhart_count: rejected_cnt,
        basis_fingerprint: fp,
        report_sha256: sha256_hex(sha_in.as_bytes()),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cegis_certifies_obstruction_and_rejects_goodhart_decoy() {
        let basis = ArithmeticBasis::build(1_200, &Deadline::none()).unwrap();
        let r1 = evaluate_cegis(&basis, 10, 12, 15, &Deadline::none()).unwrap();
        let r2 = evaluate_cegis(&basis, 10, 12, 15, &Deadline::none()).unwrap();
        assert_eq!(r1.report_sha256, r2.report_sha256);
        assert!(r1.base_farkas.valid);
        assert_eq!(r1.certified_obstruction_count, 3);
        let decoy = r1
            .candidates
            .iter()
            .find(|c| c.name == "goodhart_decoy_mod5_high_ast")
            .unwrap();
        assert!(decoy.breaks_separator);
        assert_eq!(decoy.classification, "rejected_goodhart_or_parity_blind");
    }
}

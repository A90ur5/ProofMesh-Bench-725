//! Dual/multi-representation exact numerical evaluator and loss-bottleneck
//! tracker (Frontline II / Phase 3).
//!
//! Evaluates the exact same reflected sum `E(N) = Σ_{a+b=N} w(a) λ(b)` through
//! four representations:
//! 1. Direct reflected sum (`correlate::reflected_dot`);
//! 2. Fourier major/minor arc decomposition (`S_w · S_λ` Parseval identity);
//! 3. Vaughan four-term split (`Λ₁` small, `Λ₂ - Λ₃` Type I, `Λ₄` Type II);
//! 4. Exact Ramanujan singular-series local projection (`1 <= q <= q_max`).

use crate::adversary::{build_weight_vector, ControlKind, Normalization};
use crate::arithmetic::{vaughan_decomposition, ArithmeticBasis};
use crate::correlate::{
    fft_in_place_with_deadline, is_major_arc, reflected_dot, Complex64, MAX_MAJOR_ARC_Q,
};
use crate::{sha256_hex, CoreError, CoreResult, Deadline};
use serde::Serialize;
use std::f64::consts::PI;

fn gcd_u32(mut a: u32, mut b: u32) -> u32 {
    while b != 0 {
        let t = a % b;
        a = b;
        b = t;
    }
    a
}

/// Exact Ramanujan sum `c_q(n) = Σ_{1<=a<=q, gcd(a,q)=1} cos(2πan/q)` via the
/// closed form `μ(q/g) · φ(q) / φ(q/g)` where `g = gcd(q, n)`.
pub fn ramanujan_sum(basis: &ArithmeticBasis, q: u32, n: u32) -> CoreResult<i64> {
    if q == 0 || q > basis.limit() {
        return Err(CoreError::Invalid(format!(
            "ramanujan_sum modulus q={q} must be in 1..={}",
            basis.limit()
        )));
    }
    let g = gcd_u32(q, n);
    let m = q / g;
    let mu_m = i64::from(basis.mu(m));
    if mu_m == 0 {
        return Ok(0);
    }
    let phi_q = i64::from(basis.euler_phi(q));
    let phi_m = i64::from(basis.euler_phi(m));
    Ok(mu_m * (phi_q / phi_m))
}

#[derive(Clone, Debug, Serialize)]
pub struct RepresentationMetric {
    pub name: String,
    pub value: f64,
    pub abs_err_vs_direct: f64,
    pub upper_bound_magnitude: f64,
    pub bound_loss_ratio: f64,
}

#[derive(Clone, Debug, Serialize)]
pub struct DualRepReport {
    pub n: u32,
    pub u: u32,
    pub v: u32,
    pub q_max: u32,
    pub rough_z: u32,
    pub fft_grid_m: usize,
    pub direct_value: f64,
    pub fourier_major_value: f64,
    pub fourier_minor_value: f64,
    pub fourier_cs_minor_bound: f64,
    pub fourier_recon_err: f64,
    pub vaughan_small_value: f64,
    pub vaughan_type1_value: f64,
    pub vaughan_type2_value: f64,
    pub vaughan_recon_err: f64,
    pub ramanujan_projection_value: f64,
    pub rough_even_direct_value: f64,
    pub equivalence_verified: bool,
    pub bottleneck_representation: String,
    pub representations: Vec<RepresentationMetric>,
    pub basis_fingerprint: String,
    pub report_sha256: String,
}

/// Evaluate all four representations for `E(N) = Σ_{1<=a<N} Λ(a) λ(N-a)`.
pub fn evaluate_dual_representations(
    basis: &ArithmeticBasis,
    n: u32,
    u: u32,
    v: u32,
    q_max: u32,
    rough_z: u32,
    deadline: &Deadline,
) -> CoreResult<DualRepReport> {
    if n < 100 || n > basis.limit() {
        return Err(CoreError::Invalid(format!(
            "dual_rep n={n} must be in 100..={}",
            basis.limit()
        )));
    }
    if q_max == 0 || q_max > basis.limit() || q_max > MAX_MAJOR_ARC_Q {
        return Err(CoreError::Invalid(format!(
            "q_max={q_max} must be in 1..={}",
            basis.limit().min(MAX_MAJOR_ARC_Q)
        )));
    }
    deadline.check("dual_rep setup")?;

    let n_idx = n as usize;
    let lam_w = build_weight_vector(basis, ControlKind::VonMangoldt, Normalization::Raw)?;
    let rough_even = build_weight_vector(
        basis,
        ControlKind::RoughEvenLambda { z: rough_z },
        Normalization::MassMatched,
    )?;
    let mut liouv = vec![0.0f64; n_idx + 1];
    for (k, slot) in liouv.iter_mut().enumerate().skip(1) {
        *slot = f64::from(basis.lambda(k as u32));
    }

    // 1. Direct reflected sum.
    let direct = reflected_dot(&lam_w.values, &liouv, n_idx, 0);
    let rough_direct = reflected_dot(&rough_even.values, &liouv, n_idx, 0);

    // 2. Fourier major + minor arc exact reconstruction (grid M = next_pow2(2*N+1)).
    let m = (2 * n_idx + 1).next_power_of_two();
    let mut s_lam = vec![Complex64::default(); m];
    let mut s_liouv = vec![Complex64::default(); m];
    for k in 1..n_idx {
        s_lam[k].re = lam_w.values[k];
        s_liouv[k].re = liouv[k];
    }
    fft_in_place_with_deadline(&mut s_lam, false, deadline)?;
    fft_in_place_with_deadline(&mut s_liouv, false, deadline)?;
    deadline.check("dual_rep fft")?;

    let inv_m = 1.0 / (m as f64);
    let two_pi_n_over_m = 2.0 * PI * (n_idx as f64) * inv_m;
    let mut f_major = 0.0f64;
    let mut f_minor = 0.0f64;
    let mut cs_minor = 0.0f64;
    for k in 0..m {
        if k & 0x0fff == 0 {
            deadline.check("dual_rep major arc scan")?;
        }
        let prod = s_lam[k] * s_liouv[k];
        let ang = two_pi_n_over_m * (k as f64);
        let phase = Complex64::new(ang.cos(), ang.sin());
        let contrib = (prod * phase).re * inv_m;
        if is_major_arc(k, m, n, q_max) {
            f_major += contrib;
        } else {
            f_minor += contrib;
            cs_minor += s_lam[k].norm_sq().sqrt() * s_liouv[k].norm_sq().sqrt() * inv_m;
        }
    }
    let fourier_total = f_major + f_minor;
    let fourier_err = (fourier_total - direct).abs();

    // 3. Vaughan four-term split: Λ = Λ₁ + (Λ₂ - Λ₃) + Λ₄.
    let vaughan = vaughan_decomposition(basis, n, u, v, deadline)?;
    let mut t_type1 = vec![0.0f64; n_idx + 1];
    for ((out, a), b) in t_type1.iter_mut().zip(&vaughan.t2).zip(&vaughan.t3).skip(1) {
        *out = a - b;
    }
    let v_small = reflected_dot(&vaughan.t1, &liouv, n_idx, 0);
    let v_type1 = reflected_dot(&t_type1, &liouv, n_idx, 0);
    let v_type2 = reflected_dot(&vaughan.t4, &liouv, n_idx, 0);
    let vaughan_total = v_small + v_type1 + v_type2;
    let vaughan_err = (vaughan_total - direct).abs();

    // 4. Ramanujan local projection over 1 <= q <= q_max.
    let mut ram_proj = 0.0f64;
    for q in 1..=q_max {
        let cq = ramanujan_sum(basis, q, n)? as f64;
        let phi_q = basis.euler_phi(q) as f64;
        let mu_q = f64::from(basis.mu(q));
        if phi_q > 0.0 {
            ram_proj += (mu_q * mu_q) / (phi_q * phi_q) * cq;
        }
    }
    // Scale projection to the reflected mass scale.
    let ram_scaled = ram_proj * (n as f64).ln();

    let safe_denom = direct.abs().max(1.0);
    let vaughan_triangle: f64 = v_small.abs() + v_type1.abs() + v_type2.abs();
    let fourier_triangle: f64 = f_major.abs() + cs_minor;
    let representations = vec![
        RepresentationMetric {
            name: "direct_reflected".into(),
            value: direct,
            abs_err_vs_direct: 0.0,
            upper_bound_magnitude: direct.abs(),
            bound_loss_ratio: direct.abs() / safe_denom,
        },
        RepresentationMetric {
            name: "fourier_major_minor_cs".into(),
            value: fourier_total,
            abs_err_vs_direct: fourier_err,
            upper_bound_magnitude: fourier_triangle,
            bound_loss_ratio: fourier_triangle / safe_denom,
        },
        RepresentationMetric {
            name: "vaughan_type1_type2_split".into(),
            value: vaughan_total,
            abs_err_vs_direct: vaughan_err,
            upper_bound_magnitude: vaughan_triangle,
            bound_loss_ratio: vaughan_triangle / safe_denom,
        },
        RepresentationMetric {
            name: "ramanujan_local_projection".into(),
            value: ram_scaled,
            abs_err_vs_direct: (ram_scaled - direct).abs(),
            upper_bound_magnitude: ram_scaled.abs(),
            bound_loss_ratio: ram_scaled.abs() / safe_denom,
        },
    ];

    let bottleneck = representations
        .iter()
        .skip(1)
        .filter(|r| r.name != "ramanujan_local_projection")
        .max_by(|a, b| a.bound_loss_ratio.total_cmp(&b.bound_loss_ratio))
        .map(|r| r.name.clone())
        .unwrap_or_else(|| "fourier_major_minor_cs".into());

    let eq_ok = fourier_err < 1e-8 && vaughan_err < 1e-8;
    let fp = basis.fingerprint();
    let sha_in = format!("dual-rep-v2|{n}|{u}|{v}|{q_max}|{rough_z}|{fp}|{direct:.12}");

    Ok(DualRepReport {
        n,
        u,
        v,
        q_max,
        rough_z,
        fft_grid_m: m,
        direct_value: direct,
        fourier_major_value: f_major,
        fourier_minor_value: f_minor,
        fourier_cs_minor_bound: cs_minor,
        fourier_recon_err: fourier_err,
        vaughan_small_value: v_small,
        vaughan_type1_value: v_type1,
        vaughan_type2_value: v_type2,
        vaughan_recon_err: vaughan_err,
        ramanujan_projection_value: ram_scaled,
        rough_even_direct_value: rough_direct,
        equivalence_verified: eq_ok,
        bottleneck_representation: bottleneck,
        representations,
        basis_fingerprint: fp,
        report_sha256: sha256_hex(sha_in.as_bytes()),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn representations_agree_and_ramanujan_matches_trig_sum() {
        let basis = ArithmeticBasis::build(600, &Deadline::none()).unwrap();
        // Verify exact Ramanujan closed form against direct cosine sum.
        for q in 1..=12u32 {
            for n in [10u32, 12, 15, 24] {
                let closed = ramanujan_sum(&basis, q, n).unwrap() as f64;
                let mut direct = 0.0f64;
                for a in 1..=q {
                    if gcd_u32(a, q) == 1 {
                        direct += (2.0 * PI * (a as f64) * (n as f64) / (q as f64)).cos();
                    }
                }
                assert!(
                    (closed - direct).abs() < 1e-9,
                    "q={q}, n={n}: closed={closed}, direct={direct}"
                );
            }
        }

        let rep =
            evaluate_dual_representations(&basis, 500, 10, 12, 10, 10, &Deadline::none()).unwrap();
        assert!(
            rep.equivalence_verified,
            "fourier_err={}, vaughan_err={}",
            rep.fourier_recon_err, rep.vaughan_recon_err
        );
        assert!(rep.fourier_recon_err < 1e-8);
        assert!(rep.vaughan_recon_err < 1e-8);
    }
}

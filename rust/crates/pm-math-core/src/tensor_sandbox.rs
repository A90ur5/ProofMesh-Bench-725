//! Finite arithmetic tensor / reflected bilinear matrix rigidity sandbox
//! (Frontline II / Phase 3).
//!
//! Pure-Rust cyclic Jacobi symmetric eigendecomposition (zero external BLAS /
//! LAPACK dependencies) measuring Frobenius norm, spectral norm, stable rank,
//! entropy effective rank, and alternating `±1` cut-norm lower bounds for
//! Gate 1 parity controls on:
//! * Reflected Hankel matrix `H[i, j] = w(N - (i + 1) - (j + 1))`;
//! * Reflected Bilinear matrix `B[i, j] = w(N - (i + 1) * (j + 1))`.

use crate::adversary::{build_weight_vector, ControlKind, Normalization};
use crate::arithmetic::ArithmeticBasis;
use crate::{sha256_hex, CoreError, CoreResult, Deadline};
use serde::Serialize;

/// Cyclic Jacobi eigendecomposition for a real symmetric `dim × dim` matrix
/// stored in row-major order. Returns eigenvalues sorted descending.
pub fn jacobi_eigenvalues(sym: &mut [f64], dim: usize) -> CoreResult<Vec<f64>> {
    if sym.len() != dim * dim {
        return Err(CoreError::Invalid(format!(
            "jacobi matrix len {} != dim^2 ({})",
            sym.len(),
            dim * dim
        )));
    }
    if dim == 0 {
        return Ok(Vec::new());
    }
    if dim == 1 {
        return Ok(vec![sym[0]]);
    }

    let max_sweeps = 60usize;
    let eps = 1e-13f64;

    for _ in 0..max_sweeps {
        let mut max_off = 0.0f64;
        for p in 0..dim {
            for q in (p + 1)..dim {
                let apq = sym[p * dim + q].abs();
                if apq > max_off {
                    max_off = apq;
                }
            }
        }
        if max_off <= eps {
            break;
        }
        for p in 0..dim {
            for q in (p + 1)..dim {
                let apq = sym[p * dim + q];
                if apq.abs() <= eps {
                    continue;
                }
                let app = sym[p * dim + p];
                let aqq = sym[q * dim + q];
                let tau = (aqq - app) / (2.0 * apq);
                let t = if tau >= 0.0 {
                    1.0 / (tau + (1.0 + tau * tau).sqrt())
                } else {
                    -1.0 / (-tau + (1.0 + tau * tau).sqrt())
                };
                let c = 1.0 / (1.0 + t * t).sqrt();
                let s = t * c;

                sym[p * dim + p] = app - t * apq;
                sym[q * dim + q] = aqq + t * apq;
                sym[p * dim + q] = 0.0;
                sym[q * dim + p] = 0.0;

                for r in 0..dim {
                    if r == p || r == q {
                        continue;
                    }
                    let arp = sym[r * dim + p];
                    let arq = sym[r * dim + q];
                    let new_rp = c * arp - s * arq;
                    let new_rq = s * arp + c * arq;
                    sym[r * dim + p] = new_rp;
                    sym[p * dim + r] = new_rp;
                    sym[r * dim + q] = new_rq;
                    sym[q * dim + r] = new_rq;
                }
            }
        }
    }

    let mut evals: Vec<f64> = (0..dim).map(|i| sym[i * dim + i]).collect();
    evals.sort_by(|a, b| b.total_cmp(a));
    Ok(evals)
}

#[derive(Clone, Debug, Serialize)]
pub struct MatrixRigidityMetrics {
    pub weight_label: String,
    pub matrix_kind: String,
    pub dim: usize,
    pub frobenius_norm: f64,
    pub spectral_norm: f64,
    pub stable_rank: f64,
    pub entropy_effective_rank: f64,
    pub cut_norm_lower_bound: f64,
    pub frobenius_conservation_err: f64,
}

#[derive(Clone, Debug, Serialize)]
pub struct TensorSandboxReport {
    pub evidence_level: String,
    pub n: u32,
    pub dim: usize,
    pub rough_z: u32,
    pub metrics: Vec<MatrixRigidityMetrics>,
    pub hankel_srank_gap_lambda_vs_rough_even: f64,
    pub bilinear_srank_gap_lambda_vs_rough_even: f64,
    pub basis_fingerprint: String,
    pub report_sha256: String,
}

fn alternating_cut_norm_lb(mat: &[f64], dim: usize) -> f64 {
    let mut u = vec![1.0f64; dim];
    let mut v = vec![1.0f64; dim];
    let mut best = 0.0f64;
    for _ in 0..16 {
        // Optimize v given u.
        for (j, vj) in v.iter_mut().enumerate() {
            let mut acc = 0.0f64;
            for (i, &ui) in u.iter().enumerate() {
                acc += ui * mat[i * dim + j];
            }
            *vj = if acc >= 0.0 { 1.0 } else { -1.0 };
        }
        // Optimize u given v.
        for (i, ui) in u.iter_mut().enumerate() {
            let mut acc = 0.0f64;
            for (j, &vj) in v.iter().enumerate() {
                acc += mat[i * dim + j] * vj;
            }
            *ui = if acc >= 0.0 { 1.0 } else { -1.0 };
        }
        let mut val = 0.0f64;
        for (i, &ui) in u.iter().enumerate() {
            for (j, &vj) in v.iter().enumerate() {
                val += ui * mat[i * dim + j] * vj;
            }
        }
        let scaled = val.abs() / (dim as f64);
        if scaled > best {
            best = scaled;
        }
    }
    best
}

fn analyze_matrix(
    weight_label: &str,
    matrix_kind: &str,
    mat: &[f64],
    dim: usize,
) -> CoreResult<MatrixRigidityMetrics> {
    let mut frob_sq = 0.0f64;
    for &x in mat {
        frob_sq += x * x;
    }
    let frob = frob_sq.sqrt();

    // Form Gram matrix G = M^T M.
    let mut gram = vec![0.0f64; dim * dim];
    for i in 0..dim {
        for j in i..dim {
            let mut acc = 0.0f64;
            for k in 0..dim {
                acc += mat[k * dim + i] * mat[k * dim + j];
            }
            gram[i * dim + j] = acc;
            gram[j * dim + i] = acc;
        }
    }

    let evals = jacobi_eigenvalues(&mut gram, dim)?;
    let sig_sq: Vec<f64> = evals.into_iter().map(|e| e.max(0.0)).collect();
    let sum_sig_sq: f64 = sig_sq.iter().sum();
    let spec_sq = sig_sq.first().copied().unwrap_or(0.0);
    let spec = spec_sq.sqrt();
    let stable_rank = if spec_sq > 0.0 {
        frob_sq / spec_sq
    } else {
        0.0
    };
    let entropy_rank = if sum_sig_sq > 0.0 {
        let mut h = 0.0f64;
        for &s2 in &sig_sq {
            let p = s2 / sum_sig_sq;
            if p > 1e-15 {
                h -= p * p.ln();
            }
        }
        h.exp()
    } else {
        0.0
    };
    let cut_lb = alternating_cut_norm_lb(mat, dim);

    Ok(MatrixRigidityMetrics {
        weight_label: weight_label.to_string(),
        matrix_kind: matrix_kind.to_string(),
        dim,
        frobenius_norm: frob,
        spectral_norm: spec,
        stable_rank,
        entropy_effective_rank: entropy_rank,
        cut_norm_lower_bound: cut_lb,
        frobenius_conservation_err: (sum_sig_sq - frob_sq).abs(),
    })
}

/// Evaluate Hankel and Bilinear reflected matrices across the Gate 1 controls.
pub fn evaluate_tensor_sandbox(
    basis: &ArithmeticBasis,
    n: u32,
    dim: usize,
    rough_z: u32,
    deadline: &Deadline,
) -> CoreResult<TensorSandboxReport> {
    if n < 100 || n > basis.limit() {
        return Err(CoreError::Invalid(format!(
            "tensor_sandbox n={n} must be in 100..={}",
            basis.limit()
        )));
    }
    if !(8..=128).contains(&dim) {
        return Err(CoreError::Invalid("dim must be in 8..=128".into()));
    }
    deadline.check("tensor_sandbox setup")?;

    let kinds = [
        ControlKind::VonMangoldt,
        ControlKind::RoughEvenLambda { z: rough_z },
        ControlKind::RoughOddLambda { z: rough_z },
        ControlKind::SmallFactorBlind { cutoff: 7 },
    ];
    let mut metrics = Vec::with_capacity(kinds.len() * 2);
    let n_idx = n as usize;

    for kind in kinds {
        deadline.check("tensor_sandbox weight")?;
        let w = build_weight_vector(basis, kind, Normalization::MassMatched)?;
        let label = w.label();

        let mut hankel = vec![0.0f64; dim * dim];
        let mut bilinear = vec![0.0f64; dim * dim];
        for i in 0..dim {
            for j in 0..dim {
                let h_sum = (i + 1) + (j + 1);
                if h_sum < n_idx {
                    hankel[i * dim + j] = w.values[n_idx - h_sum];
                }
                let b_prod = (i + 1) * (j + 1);
                if b_prod < n_idx {
                    bilinear[i * dim + j] = w.values[n_idx - b_prod];
                }
            }
        }
        metrics.push(analyze_matrix(&label, "reflected_hankel", &hankel, dim)?);
        metrics.push(analyze_matrix(
            &label,
            "reflected_bilinear",
            &bilinear,
            dim,
        )?);
    }

    let get_sr = |lbl: &str, mk: &str| -> f64 {
        metrics
            .iter()
            .find(|m| m.weight_label == lbl && m.matrix_kind == mk)
            .map(|m| m.stable_rank)
            .unwrap_or(0.0)
    };
    let re_lbl = format!("rough_even_lambda_z{rough_z}");
    let h_gap =
        (get_sr("von_mangoldt", "reflected_hankel") - get_sr(&re_lbl, "reflected_hankel")).abs();
    let b_gap = (get_sr("von_mangoldt", "reflected_bilinear")
        - get_sr(&re_lbl, "reflected_bilinear"))
    .abs();

    let fp = basis.fingerprint();
    let sha_in = format!("tensor-v1|{n}|{dim}|{rough_z}|{fp}|{h_gap:.12}|{b_gap:.12}");

    Ok(TensorSandboxReport {
        evidence_level: "numerical".into(),
        n,
        dim,
        rough_z,
        metrics,
        hankel_srank_gap_lambda_vs_rough_even: h_gap,
        bilinear_srank_gap_lambda_vs_rough_even: b_gap,
        basis_fingerprint: fp,
        report_sha256: sha256_hex(sha_in.as_bytes()),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn jacobi_and_tensor_sandbox_obey_frobenius_conservation() {
        let basis = ArithmeticBasis::build(1_024, &Deadline::none()).unwrap();
        let rep1 = evaluate_tensor_sandbox(&basis, 1_024, 16, 10, &Deadline::none()).unwrap();
        let rep2 = evaluate_tensor_sandbox(&basis, 1_024, 16, 10, &Deadline::none()).unwrap();
        assert_eq!(rep1.report_sha256, rep2.report_sha256);
        for m in &rep1.metrics {
            let scale = m.frobenius_norm.powi(2).max(1.0);
            assert!(
                m.frobenius_conservation_err / scale < 1e-9,
                "{}/{}: err={}, scale={scale}",
                m.weight_label,
                m.matrix_kind,
                m.frobenius_conservation_err
            );
            if m.frobenius_norm > 0.0 {
                assert!(m.stable_rank >= 1.0 - 1e-9 && m.stable_rank <= (m.dim as f64) + 1e-9);
            }
        }
    }
}

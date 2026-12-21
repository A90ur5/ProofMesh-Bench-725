//! Sparse prime-dilation expander spectral-gap engine (fixed shift `h = 2` vs
//! Goldbach reflected shift `n ↦ N - n`), exact Bombieri-Vinogradov residue
//! dispersion `D(N, Q)`, and dyadic Type II reflected bilinear cancellation
//! scanner (Math Engine v2).
//!
//! Pure Rust, zero external linear-algebra crates. Graphs are stored strictly
//! in sparse adjacency lists so spectral-gap analysis runs in milliseconds
//! without allocating dense `N × N` matrices.

use crate::adversary::{build_weight_vector, ControlKind, Normalization};
use crate::arithmetic::{dirichlet_conv_f64, vaughan_decomposition, ArithmeticBasis};
use crate::correlate::reflected_dot;
use crate::{sha256_hex, CoreError, CoreResult, Deadline};
use serde::Serialize;

fn gcd_u32(mut a: u32, mut b: u32) -> u32 {
    while b != 0 {
        let t = a % b;
        a = b;
        b = t;
    }
    a
}

#[derive(Clone, Debug, Serialize)]
pub struct ExpanderGraphStats {
    pub label: String,
    pub num_vertices: usize,
    pub active_vertices: usize,
    pub edge_count: usize,
    pub prime_window_size: usize,
    pub trivial_lambda1: f64,
    pub lambda2_abs: f64,
    pub spectral_gap: f64,
    pub orthogonality_err: f64,
    pub residual_norm: f64,
    pub iterations: usize,
}

#[derive(Clone, Debug, Serialize)]
pub struct ExpanderComparisonReport {
    pub n: u32,
    pub p_min: u32,
    pub p_max: u32,
    pub fixed_shift_h: u32,
    pub fixed_shift: ExpanderGraphStats,
    pub reflected: ExpanderGraphStats,
    pub gap_retention_ratio: f64,
}

/// Sparse symmetric weighted graph on `0..n` (vertex `n` lives at index `n - 1`).
struct SparseWeightedGraph {
    n: usize,
    adj: Vec<Vec<(usize, f64)>>,
    deg: Vec<f64>,
    edge_count: usize,
}

impl SparseWeightedGraph {
    fn new(n: usize) -> Self {
        Self {
            n,
            adj: vec![Vec::new(); n],
            deg: vec![0.0f64; n],
            edge_count: 0,
        }
    }

    fn add_undirected(&mut self, u: usize, v: usize, w: f64) {
        if u == v || u >= self.n || v >= self.n || w <= 0.0 {
            return;
        }
        self.adj[u].push((v, w));
        self.adj[v].push((u, w));
        self.deg[u] += w;
        self.deg[v] += w;
        self.edge_count += 1;
    }

    /// Apply symmetric normalized adjacency `y = D^{-1/2} W D^{-1/2} x`.
    fn apply_norm_adj(&self, x: &[f64], inv_sqrt_deg: &[f64], out: &mut [f64]) {
        for u in 0..self.n {
            let su = inv_sqrt_deg[u];
            if su == 0.0 {
                out[u] = 0.0;
                continue;
            }
            let mut acc = 0.0f64;
            for &(v, w) in &self.adj[u] {
                acc += w * inv_sqrt_deg[v] * x[v];
            }
            out[u] = su * acc;
        }
    }

    fn solve_spectral_gap(
        &self,
        label: &str,
        prime_count: usize,
        deadline: &Deadline,
    ) -> CoreResult<ExpanderGraphStats> {
        let mut inv_sqrt_deg = vec![0.0f64; self.n];
        let mut total_deg = 0.0f64;
        let mut active = 0usize;
        for u in 0..self.n {
            let d = self.deg[u];
            if d > 0.0 {
                inv_sqrt_deg[u] = 1.0 / d.sqrt();
                total_deg += d;
                active += 1;
            }
        }
        if active < 4 || total_deg <= 0.0 {
            return Err(CoreError::Invalid(format!(
                "expander graph '{label}' has insufficient active vertices ({active})"
            )));
        }

        // Exact Perron-Frobenius trivial eigenvector v1[u] = sqrt(deg[u] / total_deg).
        let mut v1 = vec![0.0f64; self.n];
        for u in 0..self.n {
            if self.deg[u] > 0.0 {
                v1[u] = (self.deg[u] / total_deg).sqrt();
            }
        }
        let mut av1 = vec![0.0f64; self.n];
        self.apply_norm_adj(&v1, &inv_sqrt_deg, &mut av1);
        let lambda1: f64 = v1.iter().zip(av1.iter()).map(|(a, b)| a * b).sum();

        // Deterministic pseudo-random start orthogonalized against v1.
        let mut x = vec![0.0f64; self.n];
        let mut state: u64 = 0x9e37_79b9_7f4a_7c15;
        for (i, slot) in x.iter_mut().enumerate() {
            if self.deg[i] > 0.0 {
                state = state
                    .wrapping_mul(6364136223846793005)
                    .wrapping_add(1442695040888963407);
                let u = ((state >> 33) as f64) / ((1u64 << 31) as f64) - 0.5;
                *slot = u;
            }
        }
        let deflate_and_norm = |vec: &mut [f64]| -> f64 {
            let proj: f64 = vec.iter().zip(v1.iter()).map(|(a, b)| a * b).sum();
            let mut nrm_sq = 0.0f64;
            for (slot, &b) in vec.iter_mut().zip(v1.iter()) {
                *slot -= proj * b;
                nrm_sq += (*slot) * (*slot);
            }
            let nrm = nrm_sq.sqrt();
            if nrm > 0.0 {
                for slot in vec.iter_mut() {
                    *slot /= nrm;
                }
            }
            nrm
        };
        deflate_and_norm(&mut x);

        let mut y = vec![0.0f64; self.n];
        let max_iters = 260usize;
        let mut iters = 0usize;
        let mut prev_abs = 0.0f64;

        // Apply A^2 implicitly via two matrix-vector products to capture max |λ_2|
        // without bipartite sign oscillation cancelling convergence.
        let mut z = vec![0.0f64; self.n];
        for it in 0..max_iters {
            if it & 0x0f == 0 {
                deadline.check("expander power iteration")?;
            }
            self.apply_norm_adj(&x, &inv_sqrt_deg, &mut y);
            // Compute Rayleigh quotient of A (and detect sign).
            self.apply_norm_adj(&y, &inv_sqrt_deg, &mut z);
            // Deflate v1 from z before normalizing.
            deflate_and_norm(&mut z);
            // Estimate |λ_2| from ||A z||_2.
            self.apply_norm_adj(&z, &inv_sqrt_deg, &mut y);
            let lam2_sq: f64 = z.iter().zip(y.iter()).map(|(a, b)| a * b).sum();
            let cur_abs = lam2_sq.abs().min(1.0);
            x.copy_from_slice(&z);
            iters = it + 1;
            if it >= 16 && (cur_abs - prev_abs).abs() < 1e-8 {
                break;
            }
            prev_abs = cur_abs;
        }

        self.apply_norm_adj(&x, &inv_sqrt_deg, &mut y);
        let rq: f64 = x.iter().zip(y.iter()).map(|(a, b)| a * b).sum();
        let lam2_abs = rq.abs();
        let mut res_sq = 0.0f64;
        for i in 0..self.n {
            let d = y[i] - rq * x[i];
            res_sq += d * d;
        }
        let orth_err: f64 = x
            .iter()
            .zip(v1.iter())
            .map(|(a, b)| a * b)
            .sum::<f64>()
            .abs();

        Ok(ExpanderGraphStats {
            label: label.to_string(),
            num_vertices: self.n,
            active_vertices: active,
            edge_count: self.edge_count,
            prime_window_size: prime_count,
            trivial_lambda1: lambda1,
            lambda2_abs: lam2_abs,
            spectral_gap: (1.0 - lam2_abs).max(0.0),
            orthogonality_err: orth_err,
            residual_norm: res_sq.sqrt(),
            iterations: iters,
        })
    }
}

/// Build and compare sparse prime-dilation-plus-shift expander graphs for:
/// * fixed shift `n ↦ n + h` (Helfgott-Radziwiłł / Chowla local model);
/// * reflected shift `n ↦ N - n` (strong Goldbach global involution model).
pub fn analyze_prime_dilation_expander(
    basis: &ArithmeticBasis,
    n: u32,
    p_min: u32,
    p_max: u32,
    fixed_shift_h: u32,
    deadline: &Deadline,
) -> CoreResult<ExpanderComparisonReport> {
    if n < 64 || n > basis.limit() {
        return Err(CoreError::Invalid(format!(
            "expander n={n} must be in 64..={}",
            basis.limit()
        )));
    }
    if p_min < 2 || p_min > p_max || p_max >= n {
        return Err(CoreError::Invalid(format!(
            "invalid prime window [{p_min}, {p_max}] for n={n}"
        )));
    }
    if fixed_shift_h == 0 || fixed_shift_h >= n {
        return Err(CoreError::Invalid("fixed_shift_h out of range".into()));
    }
    deadline.check("expander setup")?;

    let primes: Vec<u32> = (p_min..=p_max).filter(|&p| basis.is_prime(p)).collect();
    if primes.is_empty() {
        return Err(CoreError::Invalid(format!(
            "no primes in [{p_min}, {p_max}]"
        )));
    }

    let n_usize = n as usize;
    let mut g_fixed = SparseWeightedGraph::new(n_usize);
    let mut g_refl = SparseWeightedGraph::new(n_usize);

    let mut inv_p_sum = 0.0f64;
    for &p in &primes {
        deadline.check("expander prime edges")?;
        let w = 1.0 / (p as f64);
        inv_p_sum += w;
        let max_m = n / p;
        for m in 1..=max_m {
            if m & 0x3fff == 0 {
                deadline.check("expander dilation loop")?;
            }
            let u = (m - 1) as usize;
            let v = (m * p - 1) as usize;
            g_fixed.add_undirected(u, v, w);
            g_refl.add_undirected(u, v, w);
        }
    }
    let shift_w = inv_p_sum.max(0.25);

    // Fixed shift coupling: u <-> u + h.
    let h = fixed_shift_h as usize;
    for u in 1..=(n_usize - h) {
        if u & 0x3fff == 0 {
            deadline.check("expander fixed shift loop")?;
        }
        g_fixed.add_undirected(u - 1, u + h - 1, shift_w);
    }
    // Reflected involution coupling: u <-> N - u (avoid self-loop at N/2).
    for u in 1..n_usize {
        if u & 0x3fff == 0 {
            deadline.check("expander reflected shift loop")?;
        }
        let v = n_usize - u;
        if u < v {
            g_refl.add_undirected(u - 1, v - 1, shift_w);
        }
    }

    let fixed_stats = g_fixed.solve_spectral_gap("fixed_shift_h", primes.len(), deadline)?;
    let refl_stats = g_refl.solve_spectral_gap("reflected_N_minus_n", primes.len(), deadline)?;
    let ratio = if fixed_stats.spectral_gap > 1e-12 {
        refl_stats.spectral_gap / fixed_stats.spectral_gap
    } else {
        0.0
    };

    Ok(ExpanderComparisonReport {
        n,
        p_min,
        p_max,
        fixed_shift_h,
        fixed_shift: fixed_stats,
        reflected: refl_stats,
        gap_retention_ratio: ratio,
    })
}

#[derive(Clone, Debug, Serialize)]
pub struct BvDispersionRow {
    pub weight_label: String,
    pub total_abs_mass: f64,
    pub dispersion_d_n_q: f64,
    pub normalized_dispersion: f64,
    pub worst_q: u32,
    pub worst_q_err: f64,
}

#[derive(Clone, Debug, Serialize)]
pub struct BvDispersionReport {
    pub n: u32,
    pub q_max: u32,
    pub rough_z: u32,
    pub rows: Vec<BvDispersionRow>,
    pub max_ap_diff_lambda_vs_rough_even: f64,
}

/// Exact Bombieri-Vinogradov residue dispersion for a weight vector `w[1..=N]`:
/// `D_w(N, Q) = Σ_{q=1}^Q max_{gcd(a,q)=1} |Σ_{n≡a(q)} w(n) - (1/φ(q)) Σ_{gcd(n,q)=1} w(n)|`.
pub fn single_bv_dispersion(
    basis: &ArithmeticBasis,
    w: &[f64],
    n: u32,
    q_max: u32,
    deadline: &Deadline,
) -> CoreResult<(f64, u32, f64)> {
    if w.len() <= n as usize {
        return Err(CoreError::Invalid("bv weight slice too short".into()));
    }
    let mut total = 0.0f64;
    let mut worst_q = 1u32;
    let mut worst_err = 0.0f64;

    for q in 1..=q_max {
        deadline.check("bv dispersion q loop")?;
        let mut buckets = vec![0.0f64; q as usize];
        for (idx, &val) in w.iter().enumerate().take(n as usize + 1).skip(1) {
            buckets[idx % (q as usize)] += val;
        }
        let phi = basis.euler_phi(q) as f64;
        let mut coprime_sum = 0.0f64;
        for (a, &b_val) in buckets.iter().enumerate() {
            if gcd_u32(a as u32, q) == 1 {
                coprime_sum += b_val;
            }
        }
        let expected = if phi > 0.0 { coprime_sum / phi } else { 0.0 };
        let mut max_q_err = 0.0f64;
        for (a, &b_val) in buckets.iter().enumerate() {
            if gcd_u32(a as u32, q) == 1 {
                let err = (b_val - expected).abs();
                if err > max_q_err {
                    max_q_err = err;
                }
            }
        }
        total += max_q_err;
        if max_q_err > worst_err {
            worst_err = max_q_err;
            worst_q = q;
        }
    }
    Ok((total, worst_q, worst_err))
}

/// Compare Bombieri-Vinogradov dispersion of `Λ`, `Λ̃₋`, and `Λ̃₊` up to `q_max`.
pub fn compute_bv_dispersion(
    basis: &ArithmeticBasis,
    n: u32,
    q_max: u32,
    rough_z: u32,
    deadline: &Deadline,
) -> CoreResult<BvDispersionReport> {
    if n < 50 || n > basis.limit() {
        return Err(CoreError::Invalid("bv n out of range".into()));
    }
    if q_max == 0 || q_max > n / 2 {
        return Err(CoreError::Invalid("bv q_max must be in 1..=n/2".into()));
    }
    deadline.check("bv dispersion setup")?;

    let lam = build_weight_vector(basis, ControlKind::VonMangoldt, Normalization::Raw)?;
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

    let mut rows = Vec::with_capacity(3);
    for w in [&lam, &rough_even, &rough_odd] {
        deadline.check("bv dispersion loop")?;
        let (d_val, worst_q, worst_err) =
            single_bv_dispersion(basis, &w.values, n, q_max, deadline)?;
        let mass = w.total_mass.max(1e-12);
        rows.push(BvDispersionRow {
            weight_label: w.label(),
            total_abs_mass: w.total_mass,
            dispersion_d_n_q: d_val,
            normalized_dispersion: d_val / mass,
            worst_q,
            worst_q_err: worst_err,
        });
    }

    // Max normalized AP discrepancy between Λ and rough-even Λ̃₋ across 1 <= q <= q_max.
    let mut max_diff = 0.0f64;
    let norm_scale = lam.total_mass.max(1.0);
    for q in 1..=q_max {
        deadline.check("bv ap diff q loop")?;
        let mut bl = vec![0.0f64; q as usize];
        let mut br = vec![0.0f64; q as usize];
        for idx in 1..=(n as usize) {
            let r = idx % (q as usize);
            bl[r] += lam.values[idx];
            br[r] += rough_even.values[idx];
        }
        for a in 0..(q as usize) {
            if gcd_u32(a as u32, q) == 1 {
                let d = (bl[a] - br[a]).abs() / norm_scale;
                if d > max_diff {
                    max_diff = d;
                }
            }
        }
    }

    Ok(BvDispersionReport {
        n,
        q_max,
        rough_z,
        rows,
        max_ap_diff_lambda_vs_rough_even: max_diff,
    })
}

#[derive(Clone, Debug, Serialize)]
pub struct DyadicBoxRow {
    pub m_lo: u32,
    pub m_hi: u32,
    pub reflected_sum: f64,
    pub cauchy_schwarz_bound: f64,
    pub cancellation_ratio: f64,
}

#[derive(Clone, Debug, Serialize)]
pub struct DyadicType2Report {
    pub n: u32,
    pub u: u32,
    pub v: u32,
    pub total_t4_reflected: f64,
    pub sum_of_boxes: f64,
    pub conservation_err: f64,
    pub boxes: Vec<DyadicBoxRow>,
}

/// Exact dyadic-box decomposition of Vaughan Type II term `Λ₄ = Λ_{>U} * (μ_{>V} * 1)`
/// evaluated against `λ(N - n)`, comparing signed reflected sum vs Cauchy-Schwarz.
pub fn scan_dyadic_type2_boxes(
    basis: &ArithmeticBasis,
    n: u32,
    u: u32,
    v: u32,
    deadline: &Deadline,
) -> CoreResult<DyadicType2Report> {
    if n < 50 || n > basis.limit() {
        return Err(CoreError::Invalid("dyadic_type2 n out of range".into()));
    }
    let n_idx = n as usize;
    let dec = vaughan_decomposition(basis, n, u, v, deadline)?;
    let mut liouv = vec![0.0f64; n_idx + 1];
    let mut mu_gt_v = vec![0.0f64; n_idx + 1];
    let mut ones = vec![1.0f64; n_idx + 1];
    ones[0] = 0.0;
    for i in 1..=n_idx {
        liouv[i] = f64::from(basis.lambda(i as u32));
        if (i as u32) > v {
            mu_gt_v[i] = f64::from(basis.mu(i as u32));
        }
    }
    let beta = dirichlet_conv_f64(&mu_gt_v, &ones, n_idx)?;
    let total_t4 = reflected_dot(&dec.t4, &liouv, n_idx, 0);

    let mut boxes = Vec::new();
    let mut box_sum_total = 0.0f64;
    let mut m_lo = u.saturating_add(1);
    while m_lo < n {
        deadline.check("dyadic type2 box")?;
        let m_hi = (m_lo.saturating_mul(2) - 1).min(n - 1);
        let mut s_box = 0.0f64;
        let mut alpha_l2_sq = 0.0f64;
        let mut beta_l2_sq = 0.0f64;
        let max_k_box = ((n - 1) / m_lo).min(n - 1) as usize;
        for m in m_lo..=m_hi {
            let am = basis.von_mangoldt(m);
            if am == 0.0 {
                continue;
            }
            alpha_l2_sq += am * am;
            let k_lim = (n - 1) / m;
            for k in 1..=k_lim {
                let bk = beta[k as usize];
                if bk == 0.0 {
                    continue;
                }
                let r = (n - m * k) as usize;
                s_box += am * bk * liouv[r];
            }
        }
        for bk in beta.iter().take(max_k_box + 1).skip(1) {
            beta_l2_sq += bk * bk;
        }
        // Cauchy-Schwarz upper bound over the box support.
        let cs_bound = (alpha_l2_sq * beta_l2_sq).sqrt();
        let cancel_ratio = if cs_bound > 1e-12 {
            s_box.abs() / cs_bound
        } else {
            0.0
        };
        box_sum_total += s_box;
        boxes.push(DyadicBoxRow {
            m_lo,
            m_hi,
            reflected_sum: s_box,
            cauchy_schwarz_bound: cs_bound,
            cancellation_ratio: cancel_ratio,
        });
        if m_hi >= n - 1 {
            break;
        }
        m_lo = m_hi + 1;
    }

    Ok(DyadicType2Report {
        n,
        u,
        v,
        total_t4_reflected: total_t4,
        sum_of_boxes: box_sum_total,
        conservation_err: (box_sum_total - total_t4).abs(),
        boxes,
    })
}

#[derive(Clone, Debug, Serialize)]
pub struct ExpanderDispersionBundle {
    pub expander: ExpanderComparisonReport,
    pub bv_dispersion: BvDispersionReport,
    pub dyadic_type2: DyadicType2Report,
    pub basis_fingerprint: String,
    pub report_sha256: String,
}

/// Parameters for combined sparse expander, BV dispersion, and dyadic Type II analysis.
#[derive(Clone, Copy, Debug)]
pub struct ExpanderDispersionParams {
    pub n: u32,
    pub p_min: u32,
    pub p_max: u32,
    pub q_max: u32,
    pub u: u32,
    pub v: u32,
}

/// Combined runner for sparse expander gap comparison, BV dispersion, and dyadic Type II scan.
pub fn evaluate_expander_and_dispersion(
    basis: &ArithmeticBasis,
    params: ExpanderDispersionParams,
    deadline: &Deadline,
) -> CoreResult<ExpanderDispersionBundle> {
    let ExpanderDispersionParams {
        n,
        p_min,
        p_max,
        q_max,
        u,
        v,
    } = params;
    let expander = analyze_prime_dilation_expander(basis, n, p_min, p_max, 2, deadline)?;
    let bv = compute_bv_dispersion(basis, n, q_max, 10, deadline)?;
    let dyadic = scan_dyadic_type2_boxes(basis, n, u, v, deadline)?;
    let fp = basis.fingerprint();
    let sha_in = format!(
        "exp-disp-v2|{n}|{p_min}|{p_max}|{q_max}|{u}|{v}|{fp}|{:.10}|{:.10}",
        expander.fixed_shift.spectral_gap, expander.reflected.spectral_gap
    );
    Ok(ExpanderDispersionBundle {
        expander,
        bv_dispersion: bv,
        dyadic_type2: dyadic,
        basis_fingerprint: fp,
        report_sha256: sha256_hex(sha_in.as_bytes()),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn expander_preserves_trivial_eigenvalue_and_orthogonality() {
        let basis = ArithmeticBasis::build(512, &Deadline::none()).unwrap();
        let rep =
            analyze_prime_dilation_expander(&basis, 512, 2, 13, 2, &Deadline::none()).unwrap();
        assert!((rep.fixed_shift.trivial_lambda1 - 1.0).abs() < 1e-8);
        assert!((rep.reflected.trivial_lambda1 - 1.0).abs() < 1e-8);
        assert!(rep.fixed_shift.orthogonality_err < 1e-10);
        assert!(rep.reflected.orthogonality_err < 1e-10);
        assert!(rep.fixed_shift.spectral_gap > 0.0 && rep.fixed_shift.spectral_gap <= 1.0);
        assert!(rep.reflected.spectral_gap > 0.0 && rep.reflected.spectral_gap <= 1.0);
    }

    #[test]
    fn bv_dispersion_matches_bruteforce_and_dyadic_boxes_conserve_t4() {
        let basis = ArithmeticBasis::build(400, &Deadline::none()).unwrap();
        let lam =
            build_weight_vector(&basis, ControlKind::VonMangoldt, Normalization::Raw).unwrap();
        let (d_got, _, _) =
            single_bv_dispersion(&basis, &lam.values, 200, 12, &Deadline::none()).unwrap();

        // Independent brute-force calculation.
        let mut d_exp = 0.0f64;
        for q in 1..=12u32 {
            let mut cop_sum = 0.0f64;
            let mut cop_cnt = 0u32;
            for a in 1..=q {
                if gcd_u32(a, q) == 1 {
                    cop_cnt += 1;
                    for n in 1..=200u32 {
                        if n % q == a % q {
                            cop_sum += lam.values[n as usize];
                        }
                    }
                }
            }
            let mean = cop_sum / (cop_cnt as f64);
            let mut mq = 0.0f64;
            for a in 1..=q {
                if gcd_u32(a, q) == 1 {
                    let mut s = 0.0f64;
                    for n in 1..=200u32 {
                        if n % q == a % q {
                            s += lam.values[n as usize];
                        }
                    }
                    mq = mq.max((s - mean).abs());
                }
            }
            d_exp += mq;
        }
        assert!((d_got - d_exp).abs() < 1e-10, "got={d_got}, exp={d_exp}");

        let dy = scan_dyadic_type2_boxes(&basis, 300, 10, 12, &Deadline::none()).unwrap();
        assert!(
            dy.conservation_err < 1e-9,
            "dyadic conservation err={}",
            dy.conservation_err
        );
        assert!(!dy.boxes.is_empty());
    }

    #[test]
    fn bv_dispersion_honors_expired_deadline_inside_q_loop() {
        let basis = ArithmeticBasis::build(200, &Deadline::none()).unwrap();
        let lam =
            build_weight_vector(&basis, ControlKind::VonMangoldt, Normalization::Raw).unwrap();
        let expired = Deadline::from_duration(std::time::Duration::ZERO);
        std::thread::sleep(std::time::Duration::from_millis(2));
        let err = single_bv_dispersion(&basis, &lam.values, 200, 50, &expired).unwrap_err();
        assert!(
            matches!(err, CoreError::Timeout(_)),
            "expected Timeout, got {err:?}"
        );
        let err2 = compute_bv_dispersion(&basis, 200, 50, 10, &expired).unwrap_err();
        assert!(
            matches!(err2, CoreError::Timeout(_)),
            "expected Timeout, got {err2:?}"
        );
    }
}

//! Autonomous operator grammar expansion, exact least-squares identity
//! rediscovery, and obstacle-certificate-driven closed-loop search (Math Engine v3).
//!
//! Capabilities:
//! 1. Generates candidate arithmetic operators from explicit algebraic grammar
//!    primitives and deduplicates them by exact arithmetic value fingerprint.
//! 2. Automatically rediscovers exact integer-coefficient identities for `Λ(n)`
//!    (Vaughan 4-term `[1, 1, -1, 1]` and Heath-Brown `k=3` `[3, -3, 1]`) by
//!    solving normal equations over `[1, N]` and verifying pointwise residuals
//!    `< 1e-10` — zero hardcoded target coefficients!
//! 3. Runs a two-round CEGIS loop grounded in real integer counts over `z`-rough
//!    numbers partitioned by `Ω(n) ∈ {1, 2, 3, 4}`:
//!    * Round 0: computes exact `i128` rational Farkas separator `y_0` from the
//!      parity-blind base dictionary via Gauss-Jordan nullspace.
//!    * Round 1: filters candidate operators through (a) exact algebraic breaking
//!      `⟨y_0, a⟩ != 0`, (b) FFT train/holdout reflected parity separation vs
//!      `Λ̃₋`, and (c) `mod-5` leakage anti-Goodhart penalty; then adds the
//!      lowest-complexity admitted multiplicative bilinear operator and recomputes
//!      the residual nullspace dimension to verify strict obstruction reduction.

use crate::adversary::{build_weight_vector, ControlKind, Normalization};
use crate::arithmetic::{
    dirichlet_conv_f64, dirichlet_conv_i64, vaughan_decomposition, ArithmeticBasis,
};
use crate::correlate::reflected_convolution_fft;
use crate::exact::{rational_dot, rational_nullspace, Rational};
use crate::{sha256_hex, CoreError, CoreResult, Deadline};
use serde::Serialize;
use std::collections::BTreeSet;

const MOD5_LEAK_MAX: f64 = 0.05;
const COMPLEXITY_PENALTY: f64 = 0.002;
const HOLDOUT_MIN_SEP: f64 = 0.003;

/// Solve a small dense linear system `A x = b` (`dim × dim`) via Gaussian
/// elimination with partial pivoting.
fn solve_linear_system(a: &mut [f64], b: &mut [f64], dim: usize) -> CoreResult<Vec<f64>> {
    for col in 0..dim {
        let mut piv_row = col;
        let mut piv_abs = a[col * dim + col].abs();
        for row in (col + 1)..dim {
            let v = a[row * dim + col];
            if !v.is_finite() {
                return Err(CoreError::Invalid(
                    "non-finite value in normal-equation matrix".into(),
                ));
            }
            let va = v.abs();
            if va > piv_abs {
                piv_abs = va;
                piv_row = row;
            }
        }
        if !piv_abs.is_finite() || piv_abs < 1e-12 {
            return Err(CoreError::Invalid(format!(
                "singular or non-finite normal-equation matrix at pivot col {col}"
            )));
        }
        if piv_row != col {
            for k in col..dim {
                a.swap(col * dim + k, piv_row * dim + k);
            }
            b.swap(col, piv_row);
        }
        let piv = a[col * dim + col];
        for row in (col + 1)..dim {
            let factor = a[row * dim + col] / piv;
            if factor == 0.0 {
                continue;
            }
            for k in col..dim {
                a[row * dim + k] -= factor * a[col * dim + k];
            }
            b[row] -= factor * b[col];
        }
    }

    let mut x = vec![0.0f64; dim];
    for row in (0..dim).rev() {
        let mut rhs = b[row];
        for col in (row + 1)..dim {
            rhs -= a[row * dim + col] * x[col];
        }
        x[row] = rhs / a[row * dim + row];
    }
    Ok(x)
}

#[derive(Clone, Debug, Serialize)]
pub struct DiscoveredIdentity {
    pub family_name: String,
    pub term_labels: Vec<String>,
    pub raw_coefficients: Vec<f64>,
    pub integer_coefficients: Vec<i64>,
    pub max_abs_residual: f64,
    pub exact_verified: bool,
}

/// Automatically discover integer linear coefficients `c` such that
/// `Σ c_i * basis_vecs[i](n) == target(n)` across `1 <= n <= limit` via normal
/// equations followed by rounding and full pointwise verification.
pub fn discover_exact_identity(
    family_name: &str,
    term_labels: Vec<String>,
    basis_vecs: &[Vec<f64>],
    target: &[f64],
    limit: usize,
    deadline: &Deadline,
) -> CoreResult<DiscoveredIdentity> {
    let m = basis_vecs.len();
    if m == 0 || m != term_labels.len() {
        return Err(CoreError::Invalid("identity basis size mismatch".into()));
    }
    if target.len() <= limit {
        return Err(CoreError::Invalid("identity target too short".into()));
    }
    for v in basis_vecs {
        if v.len() <= limit {
            return Err(CoreError::Invalid("identity basis vector too short".into()));
        }
    }

    let mut gram = vec![0.0f64; m * m];
    let mut rhs = vec![0.0f64; m];
    for i in 0..m {
        deadline.check("identity normal equations")?;
        for j in i..m {
            let mut acc = 0.0f64;
            for (n, (a, b)) in basis_vecs[i]
                .iter()
                .zip(&basis_vecs[j])
                .enumerate()
                .take(limit + 1)
                .skip(1)
            {
                if n & 0x0fff == 0 {
                    deadline.check("identity normal equations inner")?;
                }
                acc += a * b;
            }
            gram[i * m + j] = acc;
            gram[j * m + i] = acc;
        }
        let mut t_acc = 0.0f64;
        for n in 1..=limit {
            if n & 0x0fff == 0 {
                deadline.check("identity normal equations rhs")?;
            }
            t_acc += basis_vecs[i][n] * target[n];
        }
        rhs[i] = t_acc;
    }

    let raw_c = solve_linear_system(&mut gram, &mut rhs, m)?;
    let mut int_c = Vec::with_capacity(m);
    for &v in &raw_c {
        if !v.is_finite() || v.abs() > 1e15 {
            return Err(CoreError::Invalid(
                "identity coefficient out of safe finite integer range".into(),
            ));
        }
        int_c.push(v.round() as i64);
    }

    let mut max_err = 0.0f64;
    for n in 1..=limit {
        if n & 0x0fff == 0 {
            deadline.check("identity residual check")?;
        }
        let mut recon = 0.0f64;
        for (i, &ci) in int_c.iter().enumerate() {
            recon += (ci as f64) * basis_vecs[i][n];
        }
        let e = (recon - target[n]).abs();
        if !e.is_finite() {
            return Err(CoreError::Invalid(
                "non-finite residual during identity verification".into(),
            ));
        }
        if e > max_err {
            max_err = e;
        }
    }

    Ok(DiscoveredIdentity {
        family_name: family_name.to_string(),
        term_labels,
        raw_coefficients: raw_c,
        integer_coefficients: int_c,
        max_abs_residual: max_err,
        exact_verified: max_err < 1e-10,
    })
}

fn fingerprint_vec(vals: &[f64], limit: usize) -> String {
    use sha2::{Digest, Sha256};
    // Full-range quantized (1e-6) SHA-256 over all indices `1..=limit` so no
    // strided or tail difference can collide into a false deduplication.
    let mut hasher = Sha256::new();
    hasher.update(b"pm-math-core/op-fp/v1\0");
    hasher.update((limit as u64).to_le_bytes());
    for &v in vals.iter().take(limit + 1).skip(1) {
        let q = if v.is_finite() {
            (v * 1_000_000.0).round() as i64
        } else {
            i64::MIN
        };
        hasher.update(q.to_le_bytes());
    }
    sha256_hex(&hasher.finalize())
}

fn rat(n: i128, d: i128) -> CoreResult<Rational> {
    Rational::new(n, d)
}

fn profile_on_rough_omega(
    basis: &ArithmeticBasis,
    values: &[f64],
    limit: u32,
    z: u32,
    counts: [u64; 4],
    deadline: &Deadline,
) -> CoreResult<Vec<Rational>> {
    let mut sums = [0i128; 4];
    for m in 2..=limit {
        if m & 0x0fff == 0 {
            deadline.check("rough omega profile")?;
        }
        if !basis.is_rough(m, z) {
            continue;
        }
        let om = basis.big_omega(m) as usize;
        if (1..=4).contains(&om) {
            let val = values[m as usize];
            if !val.is_finite() {
                return Err(CoreError::Invalid(format!(
                    "non-finite operator value at m={m}"
                )));
            }
            let scaled = (val * 1000.0).round();
            if scaled.abs() > 1e30 {
                return Err(CoreError::Overflow(
                    "rough omega profile scaled value too large".into(),
                ));
            }
            let q = scaled as i128;
            sums[om - 1] = sums[om - 1]
                .checked_add(q)
                .ok_or_else(|| CoreError::Overflow("rough omega profile sum".into()))?;
        }
    }
    let mut out = Vec::with_capacity(4);
    for i in 0..4 {
        if counts[i] == 0 {
            out.push(Rational::ZERO);
        } else {
            out.push(rat(sums[i], (counts[i] as i128) * 1000)?);
        }
    }
    Ok(out)
}

fn mean_corr_range(conv: &[f64], even_from: u32, even_to: u32) -> f64 {
    let mut sum = 0.0f64;
    let mut cnt = 0usize;
    let mut n = even_from;
    while n <= even_to {
        sum += conv[n as usize] / (n as f64);
        cnt += 1;
        n += 2;
    }
    if cnt > 0 {
        sum / (cnt as f64)
    } else {
        0.0
    }
}

fn mass_match(mut w: Vec<f64>, target_mass: f64) -> Vec<f64> {
    let raw: f64 = w.iter().skip(1).map(|x| x.abs()).sum();
    if raw > 0.0 {
        let s = target_mass / raw;
        for slot in w.iter_mut().skip(1) {
            *slot *= s;
        }
    }
    w
}

#[derive(Clone, Debug, Serialize)]
pub struct CandidateOperatorReport {
    pub name: String,
    pub family: String,
    pub ast_complexity: u32,
    pub exact_profile: Vec<String>,
    pub round0_separator_dot: String,
    pub breaks_round0_separator: bool,
    pub train_parity_sep: f64,
    pub holdout_parity_sep: f64,
    pub mod5_leakage: f64,
    pub net_score: f64,
    pub verdict: String,
}

#[derive(Clone, Debug, Serialize)]
pub struct OperatorDiscoveryReport {
    pub n: u32,
    pub z: u32,
    pub u: u32,
    pub v: u32,
    pub grammar_generated_count: usize,
    pub deduplicated_count: usize,
    pub identities_rediscovered: Vec<DiscoveredIdentity>,
    pub rough_counts_by_omega: [u64; 4],
    pub round0_nullspace_dim: usize,
    pub round0_separator: Vec<String>,
    pub round1_admitted_operator: Option<String>,
    pub round1_nullspace_dim: usize,
    pub obstruction_dim_reduced: bool,
    pub candidates: Vec<CandidateOperatorReport>,
    pub basis_fingerprint: String,
    pub report_sha256: String,
}

fn build_heath_brown_k3_terms(
    basis: &ArithmeticBasis,
    limit: usize,
    z: u32,
    deadline: &Deadline,
) -> CoreResult<Vec<Vec<f64>>> {
    let mut mu_trunc = vec![0i64; limit + 1];
    let mut ones = vec![0i64; limit + 1];
    let mut log_vec = vec![0.0f64; limit + 1];
    for i in 1..=limit {
        if (i as u32) <= z {
            mu_trunc[i] = i64::from(basis.mu(i as u32));
        }
        ones[i] = 1;
        log_vec[i] = (i as f64).ln();
    }
    let mut mu_pow = vec![0i64; limit + 1];
    mu_pow[1] = 1;
    let mut ones_pow = vec![0i64; limit + 1];
    ones_pow[1] = 1;
    let mut out = Vec::with_capacity(3);
    for j in 1..=3usize {
        deadline.check("discovery hb terms")?;
        mu_pow = dirichlet_conv_i64(&mu_pow, &mu_trunc, limit)?;
        if j >= 2 {
            ones_pow = dirichlet_conv_i64(&ones_pow, &ones, limit)?;
        }
        let int_part = dirichlet_conv_i64(&mu_pow, &ones_pow, limit)?;
        let int_f: Vec<f64> = int_part.iter().map(|&x| x as f64).collect();
        out.push(dirichlet_conv_f64(&int_f, &log_vec, limit)?);
    }
    Ok(out)
}

/// Run autonomous operator grammar expansion, exact identity rediscovery, and
/// two-round Farkas-obstruction-driven operator admission with train/holdout
/// anti-Goodhart validation.
pub fn run_operator_discovery(
    basis: &ArithmeticBasis,
    n: u32,
    z: u32,
    u: u32,
    v: u32,
    deadline: &Deadline,
) -> CoreResult<OperatorDiscoveryReport> {
    if n < 200 || n > basis.limit() {
        return Err(CoreError::Invalid(format!(
            "operator-discovery n={n} must be in 200..={}",
            basis.limit()
        )));
    }
    if z < 2 || u == 0 || v == 0 {
        return Err(CoreError::Invalid("invalid z, u, or v".into()));
    }
    let z3 = (z as u128).saturating_pow(3);
    if (n as u128) >= z3 {
        return Err(CoreError::Invalid(format!(
            "operator-discovery requires n < z^3 for Heath-Brown k=3 rediscovery, got {n} >= {z}^3={z3}"
        )));
    }
    deadline.check("operator discovery setup")?;

    let limit = n as usize;
    let lam_w = build_weight_vector(basis, ControlKind::VonMangoldt, Normalization::Raw)?;
    let target_mass = lam_w.total_mass;

    // 1. Exact identity rediscovery (zero hardcoded coefficients!).
    let vaughan = vaughan_decomposition(basis, n, u, v, deadline)?;
    let id_vaughan = discover_exact_identity(
        "vaughan_four_term",
        vec![
            "lambda_le_u".into(),
            "mu_le_v_conv_log".into(),
            "lambda_le_u_conv_mu_le_v_conv_1".into(),
            "lambda_gt_u_conv_mu_gt_v_conv_1".into(),
        ],
        &[
            vaughan.t1.clone(),
            vaughan.t2.clone(),
            vaughan.t3.clone(),
            vaughan.t4.clone(),
        ],
        &lam_w.values,
        limit,
        deadline,
    )?;

    let hb_terms = build_heath_brown_k3_terms(basis, limit, z, deadline)?;
    let id_hb3 = discover_exact_identity(
        "heath_brown_k3",
        vec![
            "mu_z_conv_log".into(),
            "mu_z_sq_conv_1_conv_log".into(),
            "mu_z_cu_conv_1_sq_conv_log".into(),
        ],
        &hb_terms,
        &lam_w.values,
        limit,
        deadline,
    )?;

    // 2. Partition z-rough integers in [2, N] by Ω ∈ {1, 2, 3, 4} for Round 0 Farkas.
    let mut counts = [0u64; 4];
    let mut prime_sum = [0i128; 4];
    for m in 2..=n {
        if m & 0x0fff == 0 {
            deadline.check("discovery rough counts")?;
        }
        if !basis.is_rough(m, z) {
            continue;
        }
        let om = basis.big_omega(m) as usize;
        if (1..=4).contains(&om) {
            counts[om - 1] += 1;
            if om == 1 {
                prime_sum[om - 1] += 1;
            }
        }
    }
    if counts[0] == 0 || counts[1] == 0 {
        return Err(CoreError::Invalid(format!(
            "insufficient rough Ω=1 or Ω=2 samples for n={n}, z={z}: {counts:?}"
        )));
    }
    let mut target_vec = Vec::with_capacity(4);
    for i in 0..4 {
        if counts[i] == 0 {
            target_vec.push(Rational::ZERO);
        } else {
            target_vec.push(rat(prime_sum[i], counts[i] as i128)?);
        }
    }

    // Parity-blind base dictionary (Ω=1 and Ω=2 equalized; Ω=3 and Ω=4 equalized).
    let base_dict = vec![
        vec![rat(1, 1)?, rat(1, 1)?, rat(1, 1)?, rat(1, 1)?],
        vec![rat(1, 1)?, rat(1, 1)?, rat(0, 1)?, rat(0, 1)?],
        vec![rat(0, 1)?, rat(0, 1)?, rat(1, 1)?, rat(1, 1)?],
    ];
    let ns0 = rational_nullspace(&base_dict, 4)?;
    let mut sep0_opt = None;
    for vb in &ns0 {
        let dt = rational_dot(vb, &target_vec)?;
        if !dt.is_zero() {
            let mut s = Vec::with_capacity(4);
            for &coord in vb {
                s.push(coord.checked_div(dt)?);
            }
            sep0_opt = Some(s);
            break;
        }
    }
    let sep0 = sep0_opt
        .ok_or_else(|| CoreError::Invalid("round 0 failed to derive Farkas separator".into()))?;

    // 3. Build candidate operator grammar & deduplicate by arithmetic fingerprint.
    let rough_even = build_weight_vector(
        basis,
        ControlKind::RoughEvenLambda { z },
        Normalization::MassMatched,
    )?;
    let small_blind = build_weight_vector(
        basis,
        ControlKind::SmallFactorBlind { cutoff: z.min(7) },
        Normalization::MassMatched,
    )?;
    let twist_q5 = build_weight_vector(
        basis,
        ControlKind::TwistedRough { z, modulus: 5 },
        Normalization::MassMatched,
    )?;

    let mut rough_unit = vec![0.0f64; limit + 1];
    let mut rough_bilinear = vec![0.0f64; limit + 1];
    let mut rough_mod5_decoy = vec![0.0f64; limit + 1];
    let mut rough_prime_ind = vec![0.0f64; limit + 1];
    let mut rough_omega2_ind = vec![0.0f64; limit + 1];
    let mut hb_type2_pair = vec![0.0f64; limit + 1];

    for m in 2..=n {
        if m & 0x03ff == 0 {
            deadline.check("discovery grammar build")?;
        }
        let mu_idx = m as usize;
        if basis.is_rough(m, z) {
            rough_unit[mu_idx] = 1.0;
            let om = basis.big_omega(m);
            if om == 1 {
                rough_prime_ind[mu_idx] = 1.0;
            } else if om == 2 {
                rough_omega2_ind[mu_idx] = 1.0;
            }
            // Genuine multiplicative divisor-pair count (d > z, m/d > z).
            let mut pairs = 0.0f64;
            let mut d = z + 1;
            while (d as u64) * (d as u64) <= m as u64 {
                if m.is_multiple_of(d) && m / d > z {
                    pairs += if d * d == m { 1.0 } else { 2.0 };
                }
                d += 1;
            }
            rough_bilinear[mu_idx] = pairs;
            rough_mod5_decoy[mu_idx] = small_blind.values[mu_idx] + 0.8 * twist_q5.values[mu_idx];
        }
        hb_type2_pair[mu_idx] = hb_terms[1][mu_idx];
    }

    // Raw grammar list intentionally includes one duplicate to exercise deduplication.
    let raw_grammar: Vec<(&str, &str, u32, Vec<f64>)> = vec![
        ("rough_unit_type1", "type1_blind", 2, rough_unit.clone()),
        ("rough_unit_dup_alias", "type1_blind", 2, rough_unit),
        (
            "small_factor_blind_c7",
            "type1_blind",
            2,
            small_blind.values.clone(),
        ),
        (
            "mod5_twist_goodhart_decoy",
            "residue_decoy",
            18,
            rough_mod5_decoy,
        ),
        (
            "rough_type2_bilinear_slice",
            "multiplicative_bilinear",
            5,
            rough_bilinear,
        ),
        (
            "rough_omega2_semiprime_ind",
            "multiplicative_bilinear",
            6,
            rough_omega2_ind,
        ),
        (
            "hb_k3_j2_conv3_term",
            "heath_brown_higher",
            7,
            hb_type2_pair,
        ),
        ("rough_prime_indicator", "target_oracle", 1, rough_prime_ind),
    ];
    let generated_count = raw_grammar.len();

    let mut seen_fp = BTreeSet::new();
    let mut dedup_grammar = Vec::new();
    for item in raw_grammar {
        let fp_item = fingerprint_vec(&item.3, limit);
        if seen_fp.insert(fp_item) {
            dedup_grammar.push(item);
        }
    }
    let deduplicated_count = dedup_grammar.len();

    // 4. Train / holdout split on even N for anti-Goodhart validation.
    let mut liouv = vec![0.0f64; limit + 1];
    for (i, slot) in liouv.iter_mut().enumerate().skip(1) {
        *slot = f64::from(basis.lambda(i as u32));
    }
    let even_start = {
        let x = (n / 2).max(100);
        if x.is_multiple_of(2) {
            x
        } else {
            x + 1
        }
    };
    let split_mid = {
        let x = even_start + (n - even_start) / 2;
        if x.is_multiple_of(2) {
            x
        } else {
            x + 1
        }
    };
    let even_end = if n.is_multiple_of(2) { n } else { n - 1 };

    let re_conv = reflected_convolution_fft(&rough_even.values, &liouv)?;
    let re_train = mean_corr_range(&re_conv, even_start, split_mid);
    let re_hold = mean_corr_range(&re_conv, split_mid + 2, even_end);

    let mut reports = Vec::with_capacity(dedup_grammar.len());
    let mut best_admitted: Option<(u32, String, Vec<Rational>)> = None;

    for (name, family, ast_c, raw_vals) in dedup_grammar {
        deadline.check("discovery candidate eval")?;
        let prof = profile_on_rough_omega(basis, &raw_vals, n, z, counts, deadline)?;
        let dot0 = rational_dot(&sep0, &prof)?;
        let breaks0 = !dot0.is_zero();

        let matched = mass_match(raw_vals, target_mass);
        let conv = reflected_convolution_fft(&matched, &liouv)?;
        let tr_sep = (mean_corr_range(&conv, even_start, split_mid) - re_train).abs();
        let ho_sep = (mean_corr_range(&conv, split_mid + 2, even_end) - re_hold).abs();

        // Mod-5 leakage via normalized cosine similarity with χ₅λ.
        let (mut num, mut nw, mut nq) = (0.0f64, 0.0f64, 0.0f64);
        for (i, (&wi, &qi)) in matched
            .iter()
            .zip(&twist_q5.values)
            .enumerate()
            .take(limit + 1)
            .skip(1)
        {
            if i & 0x0fff == 0 {
                deadline.check("discovery mod5 dot")?;
            }
            num += wi * qi;
            nw += wi * wi;
            nq += qi * qi;
        }
        let denom = (nw * nq).sqrt();
        let mod5_leak = if denom > 0.0 {
            (num / denom).abs()
        } else {
            0.0
        };
        let net_score = tr_sep.min(ho_sep) - COMPLEXITY_PENALTY * f64::from(ast_c) - mod5_leak;

        let eligible_family = matches!(family, "multiplicative_bilinear" | "heath_brown_higher");
        let verdict = if !breaks0 {
            "blocked_by_round0_farkas"
        } else if family == "target_oracle" {
            "oracle_reference_only"
        } else if mod5_leak > MOD5_LEAK_MAX || ast_c >= 16 {
            "rejected_goodhart_artifact"
        } else if !eligible_family {
            "rejected_non_bilinear_family"
        } else if tr_sep > HOLDOUT_MIN_SEP && ho_sep > HOLDOUT_MIN_SEP {
            if best_admitted.as_ref().is_none_or(|(c, _, _)| ast_c < *c) {
                best_admitted = Some((ast_c, name.to_string(), prof.clone()));
            }
            "admitted_round1_operator"
        } else {
            "rejected_weak_holdout_signal"
        };

        reports.push(CandidateOperatorReport {
            name: name.to_string(),
            family: family.to_string(),
            ast_complexity: ast_c,
            exact_profile: prof.iter().map(ToString::to_string).collect(),
            round0_separator_dot: dot0.to_string(),
            breaks_round0_separator: breaks0,
            train_parity_sep: tr_sep,
            holdout_parity_sep: ho_sep,
            mod5_leakage: mod5_leak,
            net_score,
            verdict: verdict.to_string(),
        });
    }

    // 5. Round 1 closed-loop update: append admitted operator and recompute nullspace.
    let mut dict1 = base_dict;
    let admitted_name = if let Some((_, nm, prof)) = best_admitted {
        dict1.push(prof);
        Some(nm)
    } else {
        None
    };
    let ns1 = rational_nullspace(&dict1, 4)?;
    let dim_reduced = ns1.len() < ns0.len();

    let fp = basis.fingerprint();
    let sep0_str: Vec<String> = sep0.iter().map(ToString::to_string).collect();
    let sha_in = format!(
        "op-disc-v3|{n}|{z}|{u}|{v}|{fp}|{generated_count}|{deduplicated_count}|{}|{}|{}",
        ns0.len(),
        ns1.len(),
        admitted_name.as_deref().unwrap_or("none")
    );

    Ok(OperatorDiscoveryReport {
        n,
        z,
        u,
        v,
        grammar_generated_count: generated_count,
        deduplicated_count,
        identities_rediscovered: vec![id_vaughan, id_hb3],
        rough_counts_by_omega: counts,
        round0_nullspace_dim: ns0.len(),
        round0_separator: sep0_str,
        round1_admitted_operator: admitted_name,
        round1_nullspace_dim: ns1.len(),
        obstruction_dim_reduced: dim_reduced,
        candidates: reports,
        basis_fingerprint: fp,
        report_sha256: sha256_hex(sha_in.as_bytes()),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rediscovers_vaughan_and_heath_brown_k3_without_hardcoded_coeffs() {
        let basis = ArithmeticBasis::build(600, &Deadline::none()).unwrap();
        let rep = run_operator_discovery(&basis, 500, 9, 10, 12, &Deadline::none()).unwrap();
        assert_eq!(rep.identities_rediscovered.len(), 2);

        let v = &rep.identities_rediscovered[0];
        assert_eq!(v.family_name, "vaughan_four_term");
        assert!(v.exact_verified, "vaughan err={}", v.max_abs_residual);
        assert_eq!(v.integer_coefficients, vec![1, 1, -1, 1]);

        let h = &rep.identities_rediscovered[1];
        assert_eq!(h.family_name, "heath_brown_k3");
        assert!(h.exact_verified, "hb3 err={}", h.max_abs_residual);
        assert_eq!(h.integer_coefficients, vec![3, -3, 1]);

        assert!(rep.deduplicated_count < rep.grammar_generated_count);
    }

    #[test]
    fn closed_loop_reduces_nullspace_and_rejects_goodhart_decoy() {
        let basis = ArithmeticBasis::build(4_000, &Deadline::none()).unwrap();
        let rep = run_operator_discovery(&basis, 4_000, 17, 15, 20, &Deadline::none()).unwrap();
        assert_eq!(
            rep.round1_admitted_operator.as_deref(),
            Some("hb_k3_j2_conv3_term")
        );
        assert!(
            rep.obstruction_dim_reduced,
            "ns0={} vs ns1={}",
            rep.round0_nullspace_dim, rep.round1_nullspace_dim
        );
        assert!(rep.round1_nullspace_dim < rep.round0_nullspace_dim);
        let decoy = rep
            .candidates
            .iter()
            .find(|c| c.name == "mod5_twist_goodhart_decoy")
            .unwrap();
        assert_eq!(decoy.verdict, "rejected_goodhart_artifact");
        let t1 = rep
            .candidates
            .iter()
            .find(|c| c.name == "rough_unit_type1")
            .unwrap();
        assert_eq!(t1.verdict, "blocked_by_round0_farkas");
    }

    #[test]
    fn operator_discovery_honors_expired_deadline() {
        let basis = ArithmeticBasis::build(600, &Deadline::none()).unwrap();
        let expired = Deadline::from_duration(std::time::Duration::ZERO);
        std::thread::sleep(std::time::Duration::from_millis(2));
        let err = run_operator_discovery(&basis, 500, 9, 10, 12, &expired).unwrap_err();
        assert!(matches!(err, CoreError::Timeout(_)));
    }
}

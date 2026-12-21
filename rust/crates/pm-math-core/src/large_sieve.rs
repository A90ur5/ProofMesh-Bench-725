//! Montgomery-Vaughan additive large sieve and prime-modulus Dirichlet
//! character multiplicative large sieve dispersion engine (Math Engine v3).
//!
//! Computes exact trigonometric sums over all Farey fractions `a/q`
//! (`1 <= q <= Q, gcd(a,q) = 1`) and primitive Dirichlet character sums across
//! odd primes `p <= Q_char`, verifying:
//! * Additive large sieve bound: `L(a; N, Q) <= (N - 1 + Q^2) * ||a||_2^2`;
//! * Character Parseval identity per prime `p`:
//!   `Σ_{χ mod p} |Σ a_n χ(n)|^2 == (p - 1) * Σ_{r=1}^{p-1} |Σ_{n≡r(p)} a_n|^2`;
//! * Multiplicative large sieve bound:
//!   `M(a; N, Q_char) <= (N - 1 + Q_char^2) * ||a||_2^2`.

use crate::adversary::{build_weight_vector, ControlKind, Normalization};
use crate::arithmetic::{vaughan_decomposition, ArithmeticBasis};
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

fn mod_pow(mut base: u64, mut exp: u64, modu: u64) -> u64 {
    let mut res = 1u64;
    base %= modu;
    while exp > 0 {
        if exp & 1 == 1 {
            res = (res * base) % modu;
        }
        base = (base * base) % modu;
        exp >>= 1;
    }
    res
}

/// Smallest primitive root modulo an odd prime `p`.
fn primitive_root_prime(basis: &ArithmeticBasis, p: u32) -> CoreResult<u32> {
    if p < 3 || !basis.is_prime(p) {
        return Err(CoreError::Invalid(format!(
            "primitive_root_prime expects odd prime, got {p}"
        )));
    }
    let phi = p - 1;
    let mut factors = Vec::new();
    let mut x = phi;
    while x > 1 {
        let f = basis.smallest_prime_factor(x);
        if factors.last() != Some(&f) {
            factors.push(f);
        }
        while x.is_multiple_of(f) {
            x /= f;
        }
    }
    let p64 = u64::from(p);
    for g in 2..p {
        let g64 = u64::from(g);
        if factors
            .iter()
            .all(|&f| mod_pow(g64, u64::from(phi / f), p64) != 1)
        {
            return Ok(g);
        }
    }
    Err(CoreError::Invalid(format!(
        "failed to find primitive root mod {p}"
    )))
}

#[derive(Clone, Debug, Serialize)]
pub struct AdditiveLargeSieveRow {
    pub sequence_label: String,
    pub l2_sq_norm: f64,
    pub lhs_total_energy: f64,
    pub mv_upper_bound: f64,
    pub sharpness_ratio: f64,
    pub bound_holds: bool,
    pub major_moduli_energy: f64,
    pub minor_moduli_energy: f64,
    pub major_moduli_share: f64,
    pub minor_moduli_share: f64,
}

#[derive(Clone, Debug, Serialize)]
pub struct MultiplicativeLargeSieveRow {
    pub sequence_label: String,
    pub l2_sq_norm: f64,
    pub lhs_primitive_char_energy: f64,
    pub mv_upper_bound: f64,
    pub sharpness_ratio: f64,
    pub bound_holds: bool,
    pub max_parseval_rel_err: f64,
}

#[derive(Clone, Debug, Serialize)]
pub struct LargeSieveReport {
    pub n: u32,
    pub q_max: u32,
    pub q_split: u32,
    pub q_char: u32,
    pub rough_z: u32,
    pub u: u32,
    pub v: u32,
    pub farey_point_count: usize,
    pub odd_prime_moduli_count: usize,
    pub additive_rows: Vec<AdditiveLargeSieveRow>,
    pub multiplicative_rows: Vec<MultiplicativeLargeSieveRow>,
    pub lambda_vs_rough_even_minor_share_gap: f64,
    pub lambda_vs_rough_even_char_energy_ratio: f64,
    pub basis_fingerprint: String,
    pub report_sha256: String,
}

/// Evaluate exact additive large-sieve sum using residue bucketing per modulus
/// `q`, so computing `S(a/q)` takes `O(N + q^2)` instead of `O(N q)` per `q`.
pub fn evaluate_additive_single(
    label: &str,
    seq: &[f64],
    n: u32,
    q_max: u32,
    q_split: u32,
    deadline: &Deadline,
) -> CoreResult<AdditiveLargeSieveRow> {
    if n == 0 || seq.len() <= n as usize {
        return Err(CoreError::Invalid(
            "additive n=0 or sequence too short".into(),
        ));
    }
    let n_idx = n as usize;
    let mut l2_sq = 0.0f64;
    for &x in seq.iter().take(n_idx + 1).skip(1) {
        l2_sq += x * x;
    }

    let mut major = 0.0f64;
    let mut minor = 0.0f64;
    for q in 1..=q_max {
        deadline.check("additive large sieve q loop")?;
        let qu = q as usize;
        let mut buckets = vec![0.0f64; qu];
        for (idx, &val) in seq.iter().enumerate().take(n_idx + 1).skip(1) {
            buckets[idx % qu] += val;
        }
        let two_pi_over_q = 2.0 * PI / (q as f64);
        let mut q_energy = 0.0f64;
        for a in 1..=q {
            if q > 1 && gcd_u32(a, q) != 1 {
                continue;
            }
            let (mut re, mut im) = (0.0f64, 0.0f64);
            for (r, &br) in buckets.iter().enumerate() {
                if br == 0.0 {
                    continue;
                }
                let ang = two_pi_over_q * (((u64::from(a) * r as u64) % u64::from(q)) as f64);
                re += br * ang.cos();
                im += br * ang.sin();
            }
            q_energy += re * re + im * im;
        }
        if q <= q_split {
            major += q_energy;
        } else {
            minor += q_energy;
        }
    }

    let total = major + minor;
    let mv_bound = ((n - 1) as f64 + (q_max as f64).powi(2)) * l2_sq;
    let ratio = if mv_bound > 0.0 {
        total / mv_bound
    } else {
        0.0
    };
    let safe_tot = total.max(1e-12);

    Ok(AdditiveLargeSieveRow {
        sequence_label: label.to_string(),
        l2_sq_norm: l2_sq,
        lhs_total_energy: total,
        mv_upper_bound: mv_bound,
        sharpness_ratio: ratio,
        bound_holds: total <= mv_bound * (1.0 + 1e-9) + 1e-9,
        major_moduli_energy: major,
        minor_moduli_energy: minor,
        major_moduli_share: major / safe_tot,
        minor_moduli_share: minor / safe_tot,
    })
}

/// Evaluate exact multiplicative large-sieve energy across all primitive
/// (non-principal) Dirichlet characters modulo odd primes `3 <= p <= q_char`,
/// verifying character Parseval identity for every modulus.
pub fn evaluate_multiplicative_single(
    basis: &ArithmeticBasis,
    label: &str,
    seq: &[f64],
    n: u32,
    q_char: u32,
    deadline: &Deadline,
) -> CoreResult<MultiplicativeLargeSieveRow> {
    if n == 0 || seq.len() <= n as usize {
        return Err(CoreError::Invalid(
            "multiplicative n=0 or sequence too short".into(),
        ));
    }
    let n_idx = n as usize;
    let mut l2_sq = 0.0f64;
    for &x in seq.iter().take(n_idx + 1).skip(1) {
        l2_sq += x * x;
    }

    let mut prim_energy = 0.0f64;
    let mut max_parseval_err = 0.0f64;

    for p in 3..=q_char {
        if !basis.is_prime(p) {
            continue;
        }
        deadline.check("multiplicative large sieve prime loop")?;
        let pu = p as usize;
        let phi = pu - 1;
        let g = primitive_root_prime(basis, p)?;

        // Discrete log table: dlog[g^k mod p] = k for 0 <= k < p - 1.
        let mut dlog = vec![0usize; pu];
        let mut cur = 1u64;
        for k in 0..phi {
            dlog[cur as usize] = k;
            cur = (cur * u64::from(g)) % u64::from(p);
        }

        // Accumulate residue sums ordered by discrete log `k = ind_g(n)`.
        let mut log_buckets = vec![0.0f64; phi];
        for (idx, &val) in seq.iter().enumerate().take(n_idx + 1).skip(1) {
            let r = idx % pu;
            if r != 0 {
                log_buckets[dlog[r]] += val;
            }
        }
        let time_sq: f64 = log_buckets.iter().map(|v| v * v).sum();
        let expected_parseval = (phi as f64) * time_sq;

        // Evaluate all χ_m (m = 0 is principal, 1..phi are primitive).
        let two_pi_over_phi = 2.0 * PI / (phi as f64);
        let mut all_char_energy = 0.0f64;
        for m in 0..phi {
            let (mut re, mut im) = (0.0f64, 0.0f64);
            for (k, &bk) in log_buckets.iter().enumerate() {
                if bk == 0.0 {
                    continue;
                }
                let ang = two_pi_over_phi * (((m * k) % phi) as f64);
                re += bk * ang.cos();
                im += bk * ang.sin();
            }
            let e = re * re + im * im;
            all_char_energy += e;
            if m >= 1 {
                prim_energy += e;
            }
        }

        let scale = expected_parseval.max(1.0);
        let rel_err = (all_char_energy - expected_parseval).abs() / scale;
        if rel_err > max_parseval_err {
            max_parseval_err = rel_err;
        }
    }

    let mv_bound = ((n - 1) as f64 + (q_char as f64).powi(2)) * l2_sq;
    let ratio = if mv_bound > 0.0 {
        prim_energy / mv_bound
    } else {
        0.0
    };

    Ok(MultiplicativeLargeSieveRow {
        sequence_label: label.to_string(),
        l2_sq_norm: l2_sq,
        lhs_primitive_char_energy: prim_energy,
        mv_upper_bound: mv_bound,
        sharpness_ratio: ratio,
        bound_holds: prim_energy <= mv_bound * (1.0 + 1e-9) + 1e-9,
        max_parseval_rel_err: max_parseval_err,
    })
}

/// Parameters for the combined additive + multiplicative large-sieve report.
#[derive(Clone, Copy, Debug)]
pub struct LargeSieveParams {
    pub n: u32,
    pub q_max: u32,
    pub q_split: u32,
    pub q_char: u32,
    pub rough_z: u32,
    pub u: u32,
    pub v: u32,
}

/// Run combined Montgomery-Vaughan additive and multiplicative large-sieve
/// diagnostics across `Λ`, `μ`, `Λ̃₋`, and Vaughan Type II `Λ₄`.
pub fn evaluate_large_sieve(
    basis: &ArithmeticBasis,
    params: LargeSieveParams,
    deadline: &Deadline,
) -> CoreResult<LargeSieveReport> {
    let LargeSieveParams {
        n,
        q_max,
        q_split,
        q_char,
        rough_z,
        u,
        v,
    } = params;
    if n < 50 || n > basis.limit() {
        return Err(CoreError::Invalid(format!(
            "large-sieve n={n} must be in 50..={}",
            basis.limit()
        )));
    }
    if !(2..=256).contains(&q_max) || q_max > n {
        return Err(CoreError::Invalid(
            "large-sieve q_max must be in 2..=min(256, n)".into(),
        ));
    }
    if q_split == 0 || q_split >= q_max {
        return Err(CoreError::Invalid(
            "large-sieve requires 1 <= q_split < q_max".into(),
        ));
    }
    if !(3..=256).contains(&q_char) || q_char > n {
        return Err(CoreError::Invalid(
            "large-sieve q_char must be in 3..=min(256, n)".into(),
        ));
    }
    if u == 0 || v == 0 {
        return Err(CoreError::Invalid("u and v must be >= 1".into()));
    }
    deadline.check("large sieve setup")?;

    let lam = build_weight_vector(basis, ControlKind::VonMangoldt, Normalization::Raw)?;
    let rough_even = build_weight_vector(
        basis,
        ControlKind::RoughEvenLambda { z: rough_z },
        Normalization::MassMatched,
    )?;
    let mut mu_vec = vec![0.0f64; n as usize + 1];
    for (i, slot) in mu_vec.iter_mut().enumerate().skip(1) {
        *slot = f64::from(basis.mu(i as u32));
    }
    let vaughan = vaughan_decomposition(basis, n, u, v, deadline)?;

    let sequences: Vec<(&str, &[f64])> = vec![
        ("von_mangoldt", &lam.values),
        ("mobius_mu", &mu_vec),
        ("rough_even_lambda", &rough_even.values),
        ("vaughan_type2_lambda4", &vaughan.t4),
    ];

    let mut add_rows = Vec::with_capacity(sequences.len());
    let mut mul_rows = Vec::with_capacity(sequences.len());
    for (label, seq) in sequences {
        add_rows.push(evaluate_additive_single(
            label, seq, n, q_max, q_split, deadline,
        )?);
        mul_rows.push(evaluate_multiplicative_single(
            basis, label, seq, n, q_char, deadline,
        )?);
    }

    let farey_cnt: usize = (1..=q_max).map(|q| basis.euler_phi(q) as usize).sum();
    let odd_primes_cnt = (3..=q_char).filter(|&p| basis.is_prime(p)).count();

    let lam_add = &add_rows[0];
    let re_add = &add_rows[2];
    let share_gap = lam_add.minor_moduli_share - re_add.minor_moduli_share;

    let lam_mul = &mul_rows[0];
    let re_mul = &mul_rows[2];
    let char_ratio = if re_mul.lhs_primitive_char_energy > 1e-12 {
        lam_mul.lhs_primitive_char_energy / re_mul.lhs_primitive_char_energy
    } else {
        0.0
    };

    let fp = basis.fingerprint();
    let sha_in = format!(
        "large-sieve-v3|{n}|{q_max}|{q_split}|{q_char}|{rough_z}|{u}|{v}|{fp}|{:.10}|{:.10}",
        lam_add.lhs_total_energy, lam_mul.lhs_primitive_char_energy
    );

    Ok(LargeSieveReport {
        n,
        q_max,
        q_split,
        q_char,
        rough_z,
        u,
        v,
        farey_point_count: farey_cnt,
        odd_prime_moduli_count: odd_primes_cnt,
        additive_rows: add_rows,
        multiplicative_rows: mul_rows,
        lambda_vs_rough_even_minor_share_gap: share_gap,
        lambda_vs_rough_even_char_energy_ratio: char_ratio,
        basis_fingerprint: fp,
        report_sha256: sha256_hex(sha_in.as_bytes()),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn additive_and_multiplicative_large_sieve_obey_mv_and_parseval() {
        let basis = ArithmeticBasis::build(600, &Deadline::none()).unwrap();
        let rep = evaluate_large_sieve(
            &basis,
            LargeSieveParams {
                n: 500,
                q_max: 24,
                q_split: 6,
                q_char: 29,
                rough_z: 10,
                u: 10,
                v: 12,
            },
            &Deadline::none(),
        )
        .unwrap();

        for row in &rep.additive_rows {
            assert!(row.bound_holds, "{} violated MV bound", row.sequence_label);
            assert!(row.sharpness_ratio > 0.0 && row.sharpness_ratio <= 1.0 + 1e-9);
            assert!((row.major_moduli_share + row.minor_moduli_share - 1.0).abs() < 1e-12);
        }
        for row in &rep.multiplicative_rows {
            assert!(
                row.bound_holds,
                "{} violated multiplicative MV bound",
                row.sequence_label
            );
            assert!(
                row.max_parseval_rel_err < 1e-10,
                "{} parseval err={}",
                row.sequence_label,
                row.max_parseval_rel_err
            );
        }
    }

    #[test]
    fn large_sieve_honors_expired_deadline() {
        let basis = ArithmeticBasis::build(300, &Deadline::none()).unwrap();
        let expired = Deadline::from_duration(std::time::Duration::ZERO);
        std::thread::sleep(std::time::Duration::from_millis(2));
        let err = evaluate_large_sieve(
            &basis,
            LargeSieveParams {
                n: 200,
                q_max: 20,
                q_split: 5,
                q_char: 19,
                rough_z: 7,
                u: 8,
                v: 10,
            },
            &expired,
        )
        .unwrap_err();
        assert!(matches!(err, CoreError::Timeout(_)));
    }
}

//! Exact overflow-checked `i128` rationals, Gaussian nullspace, and Farkas
//! obstruction certificate verification (zero floating-point arithmetic).

use crate::{CoreError, CoreResult};
use serde::Serialize;
use std::fmt;

fn gcd_u128(mut a: u128, mut b: u128) -> u128 {
    while b != 0 {
        let r = a % b;
        a = b;
        b = r;
    }
    if a == 0 {
        1
    } else {
        a
    }
}

/// Reduced exact rational `num / den` with `den > 0`.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct Rational {
    num: i128,
    den: i128,
}

impl Rational {
    pub const ZERO: Self = Self { num: 0, den: 1 };
    pub const ONE: Self = Self { num: 1, den: 1 };

    pub fn new(mut num: i128, mut den: i128) -> CoreResult<Self> {
        if den == 0 {
            return Err(CoreError::Invalid(
                "rational denominator cannot be zero".into(),
            ));
        }
        if num == 0 {
            return Ok(Self::ZERO);
        }
        if den < 0 {
            num = num
                .checked_neg()
                .ok_or_else(|| CoreError::Overflow("rational neg num".into()))?;
            den = den
                .checked_neg()
                .ok_or_else(|| CoreError::Overflow("rational neg den".into()))?;
        }
        let g = gcd_u128(num.unsigned_abs(), den.unsigned_abs()) as i128;
        Ok(Self {
            num: num / g,
            den: den / g,
        })
    }

    pub fn from_i128(num: i128) -> Self {
        Self { num, den: 1 }
    }

    pub fn parse(text: &str) -> CoreResult<Self> {
        let s = text.trim();
        if let Some((a, b)) = s.split_once('/') {
            let num = a
                .trim()
                .parse::<i128>()
                .map_err(|e| CoreError::Invalid(format!("bad rational numerator '{s}': {e}")))?;
            let den = b
                .trim()
                .parse::<i128>()
                .map_err(|e| CoreError::Invalid(format!("bad rational denominator '{s}': {e}")))?;
            Self::new(num, den)
        } else {
            let num = s
                .parse::<i128>()
                .map_err(|e| CoreError::Invalid(format!("bad integer rational '{s}': {e}")))?;
            Ok(Self::from_i128(num))
        }
    }

    pub fn num(self) -> i128 {
        self.num
    }

    pub fn den(self) -> i128 {
        self.den
    }

    pub fn is_zero(self) -> bool {
        self.num == 0
    }

    pub fn checked_add(self, rhs: Self) -> CoreResult<Self> {
        let a = self
            .num
            .checked_mul(rhs.den)
            .ok_or_else(|| CoreError::Overflow("rational add lhs".into()))?;
        let b = rhs
            .num
            .checked_mul(self.den)
            .ok_or_else(|| CoreError::Overflow("rational add rhs".into()))?;
        let num = a
            .checked_add(b)
            .ok_or_else(|| CoreError::Overflow("rational add sum".into()))?;
        let den = self
            .den
            .checked_mul(rhs.den)
            .ok_or_else(|| CoreError::Overflow("rational add den".into()))?;
        Self::new(num, den)
    }

    pub fn checked_sub(self, rhs: Self) -> CoreResult<Self> {
        let neg = Rational::new(
            rhs.num
                .checked_neg()
                .ok_or_else(|| CoreError::Overflow("rational sub neg".into()))?,
            rhs.den,
        )?;
        self.checked_add(neg)
    }

    pub fn checked_mul(self, rhs: Self) -> CoreResult<Self> {
        if self.num == 0 || rhs.num == 0 {
            return Ok(Self::ZERO);
        }
        let g1 = gcd_u128(self.num.unsigned_abs(), rhs.den.unsigned_abs()) as i128;
        let g2 = gcd_u128(rhs.num.unsigned_abs(), self.den.unsigned_abs()) as i128;
        let num = (self.num / g1)
            .checked_mul(rhs.num / g2)
            .ok_or_else(|| CoreError::Overflow("rational mul num".into()))?;
        let den = (self.den / g2)
            .checked_mul(rhs.den / g1)
            .ok_or_else(|| CoreError::Overflow("rational mul den".into()))?;
        Self::new(num, den)
    }

    pub fn checked_div(self, rhs: Self) -> CoreResult<Self> {
        if rhs.num == 0 {
            return Err(CoreError::Invalid("division by zero rational".into()));
        }
        let inv = Rational::new(rhs.den, rhs.num)?;
        self.checked_mul(inv)
    }
}

impl fmt::Display for Rational {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        if self.den == 1 {
            write!(f, "{}", self.num)
        } else {
            write!(f, "{}/{}", self.num, self.den)
        }
    }
}

impl Serialize for Rational {
    fn serialize<S: serde::Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        s.serialize_str(&self.to_string())
    }
}

/// Exact inner product `Σ_j a[j] * b[j]`.
pub fn rational_dot(a: &[Rational], b: &[Rational]) -> CoreResult<Rational> {
    if a.len() != b.len() {
        return Err(CoreError::Invalid(format!(
            "rational_dot length mismatch: {} vs {}",
            a.len(),
            b.len()
        )));
    }
    let mut acc = Rational::ZERO;
    for (&x, &y) in a.iter().zip(b.iter()) {
        let p = x.checked_mul(y)?;
        acc = acc.checked_add(p)?;
    }
    Ok(acc)
}

/// Exact rational nullspace basis of `rows` (`m × cols`) via Gauss–Jordan RREF.
pub fn rational_nullspace(rows: &[Vec<Rational>], cols: usize) -> CoreResult<Vec<Vec<Rational>>> {
    if cols == 0 {
        return Ok(Vec::new());
    }
    let mut mat: Vec<Vec<Rational>> = Vec::with_capacity(rows.len());
    for row in rows {
        if row.len() != cols {
            return Err(CoreError::Invalid(format!(
                "nullspace row len {} != cols {cols}",
                row.len()
            )));
        }
        mat.push(row.clone());
    }

    let mut pivot_cols = Vec::new();
    let mut r = 0usize;
    for c in 0..cols {
        if r >= mat.len() {
            break;
        }
        let Some(piv_row) = (r..mat.len()).find(|&i| !mat[i][c].is_zero()) else {
            continue;
        };
        mat.swap(r, piv_row);
        let piv = mat[r][c];
        for cell in &mut mat[r] {
            *cell = cell.checked_div(piv)?;
        }
        for i in 0..mat.len() {
            if i == r || mat[i][c].is_zero() {
                continue;
            }
            let factor = mat[i][c];
            let pivot_snapshot = mat[r].clone();
            for j in c..cols {
                let sub = factor.checked_mul(pivot_snapshot[j])?;
                mat[i][j] = mat[i][j].checked_sub(sub)?;
            }
        }
        pivot_cols.push((r, c));
        r += 1;
    }

    let pivot_set: std::collections::BTreeSet<usize> = pivot_cols.iter().map(|&(_, c)| c).collect();
    let mut basis = Vec::new();
    for free in 0..cols {
        if pivot_set.contains(&free) {
            continue;
        }
        let mut vec_b = vec![Rational::ZERO; cols];
        vec_b[free] = Rational::ONE;
        for &(pr, pc) in &pivot_cols {
            let entry = mat[pr][free];
            vec_b[pc] = Rational::ZERO.checked_sub(entry)?;
        }
        basis.push(vec_b);
    }
    Ok(basis)
}

/// Result of verifying a Farkas hyperplane obstruction certificate:
/// `∀ i, ⟨y, a_i⟩ = 0` and `⟨y, b⟩ = 1`.
#[derive(Clone, Debug, Serialize)]
pub struct FarkasCertificate {
    pub dimension: usize,
    pub dict_rows: usize,
    pub annihilator_ok: bool,
    pub target_dot: Rational,
    pub target_ok: bool,
    pub valid: bool,
    pub first_failed_row: Option<usize>,
    pub row_dots: Vec<Rational>,
}

pub fn verify_farkas_separator(
    dict_rows: &[Vec<Rational>],
    target: &[Rational],
    separator: &[Rational],
) -> CoreResult<FarkasCertificate> {
    let dim = target.len();
    if separator.len() != dim {
        return Err(CoreError::Invalid(format!(
            "separator dim {} != target dim {dim}",
            separator.len()
        )));
    }
    let mut row_dots = Vec::with_capacity(dict_rows.len());
    let mut first_failed = None;
    for (idx, row) in dict_rows.iter().enumerate() {
        let d = rational_dot(separator, row)?;
        if !d.is_zero() && first_failed.is_none() {
            first_failed = Some(idx);
        }
        row_dots.push(d);
    }
    let target_dot = rational_dot(separator, target)?;
    let annihilator_ok = first_failed.is_none();
    let target_ok = target_dot == Rational::ONE;
    Ok(FarkasCertificate {
        dimension: dim,
        dict_rows: dict_rows.len(),
        annihilator_ok,
        target_dot,
        target_ok,
        valid: annihilator_ok && target_ok,
        first_failed_row: first_failed,
        row_dots,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn farkas_verifier_accepts_valid_and_rejects_tampered() {
        let r = |n, d| Rational::new(n, d).unwrap();
        let dict = vec![
            vec![r(1, 1), r(0, 1), r(0, 1)],
            vec![r(0, 1), r(1, 1), r(0, 1)],
        ];
        let target = vec![r(1, 1), r(1, 1), r(1, 1)];
        let y_good = vec![r(0, 1), r(0, 1), r(1, 1)];
        let cert = verify_farkas_separator(&dict, &target, &y_good).unwrap();
        assert!(cert.valid);
        assert!(cert.annihilator_ok);
        assert!(cert.target_ok);

        let y_bad = vec![r(1, 2), r(0, 1), r(1, 2)];
        let bad = verify_farkas_separator(&dict, &target, &y_bad).unwrap();
        assert!(!bad.valid);
        assert_eq!(bad.first_failed_row, Some(0));
    }

    #[test]
    fn rational_nullspace_is_exact_and_orthogonal() {
        let r = |n, d| Rational::new(n, d).unwrap();
        let rows = vec![
            vec![r(1, 1), r(2, 1), r(-1, 1), r(0, 1)],
            vec![r(2, 1), r(4, 1), r(0, 1), r(1, 1)],
        ];
        let ns = rational_nullspace(&rows, 4).unwrap();
        assert_eq!(ns.len(), 2);
        for v in &ns {
            for row in &rows {
                assert_eq!(rational_dot(v, row).unwrap(), Rational::ZERO);
            }
        }
    }

    #[test]
    fn overflow_and_zero_den_fail_cleanly() {
        assert!(Rational::new(1, 0).is_err());
        let big = Rational::from_i128(i128::MAX);
        assert!(matches!(
            big.checked_add(Rational::ONE),
            Err(CoreError::Overflow(_))
        ));
    }
}

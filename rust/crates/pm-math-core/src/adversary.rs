//! Gate 1 parity-obstruction control family with locked normalization.
//!
//! Includes the target (`Λ`, `θ_p`) alongside orthogonal adversarial controls:
//! * `RoughEvenLambda` (`Λ̃₋`): supported on `P⁻(n) > z` with `λ(n) = +1`;
//! * `RoughOddLambda` (`Λ̃₊`): supported on `P⁻(n) > z` with `λ(n) = -1`;
//! * `TwistedRough`: low-conductor real Dirichlet character `χ_q(n) λ(n)` for
//!   `q ∈ {3, 4, 5, 8}` (catches mod-k artifacts like Exp C's mod-5 signal);
//! * `SmallFactorBlind`: depends strictly on `spf(n) <= cutoff` (parity-blind).

use crate::arithmetic::ArithmeticBasis;
use crate::{CoreError, CoreResult};
use serde::Serialize;

pub const SUPPORTED_TWIST_MODULI: [u32; 4] = [3, 4, 5, 8];

/// Normalization mode locked into every control comparison.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Normalization {
    Raw,
    MassMatched,
}

/// Control / target weight family.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ControlKind {
    VonMangoldt,
    PrimeLog,
    RoughEvenLambda { z: u32 },
    RoughOddLambda { z: u32 },
    TwistedRough { z: u32, modulus: u32 },
    SmallFactorBlind { cutoff: u32 },
}

impl ControlKind {
    pub fn label(self) -> String {
        match self {
            ControlKind::VonMangoldt => "von_mangoldt".into(),
            ControlKind::PrimeLog => "prime_log".into(),
            ControlKind::RoughEvenLambda { z } => format!("rough_even_lambda_z{z}"),
            ControlKind::RoughOddLambda { z } => format!("rough_odd_lambda_z{z}"),
            ControlKind::TwistedRough { z, modulus } => format!("twisted_rough_z{z}_q{modulus}"),
            ControlKind::SmallFactorBlind { cutoff } => format!("small_factor_blind_c{cutoff}"),
        }
    }
}

/// Real-valued primitive/real low-conductor Dirichlet characters mod 3, 4, 5, 8.
pub fn dirichlet_char_real(modulus: u32, n: u32) -> Option<i8> {
    match modulus {
        3 => Some(match n % 3 {
            0 => 0,
            1 => 1,
            _ => -1,
        }),
        4 => Some(match n % 4 {
            0 | 2 => 0,
            1 => 1,
            _ => -1,
        }),
        5 => Some(match n % 5 {
            0 => 0,
            1 | 4 => 1,
            _ => -1,
        }),
        8 => Some(match n % 8 {
            0 | 2 | 4 | 6 => 0,
            1 | 7 => 1,
            _ => -1,
        }),
        _ => None,
    }
}

/// Weight vector indexed `0..=limit` with locked normalization metadata.
#[derive(Clone, Debug)]
pub struct WeightVector {
    pub kind: ControlKind,
    pub normalization: Normalization,
    pub values: Vec<f64>,
    pub raw_total_mass: f64,
    pub total_mass: f64,
    pub scale_factor: f64,
    pub support_count: usize,
}

impl WeightVector {
    pub fn label(&self) -> String {
        self.kind.label()
    }
}

/// Build a weight vector over `[0, basis.limit()]`.
///
/// When `norm == Normalization::MassMatched`, the raw vector is scaled so that
/// `Σ |w(n)|` matches `Σ Λ(n)` over `[1, limit]`.
pub fn build_weight_vector(
    basis: &ArithmeticBasis,
    kind: ControlKind,
    norm: Normalization,
) -> CoreResult<WeightVector> {
    let limit = basis.limit();
    let n_max = limit as usize;
    let mut values = vec![0.0f64; n_max + 1];
    let mut raw_abs_mass = 0.0f64;
    let mut support = 0usize;

    match kind {
        ControlKind::VonMangoldt => {
            for (n, slot) in values.iter_mut().enumerate().skip(1) {
                let v = basis.von_mangoldt(n as u32);
                *slot = v;
                if v != 0.0 {
                    raw_abs_mass += v.abs();
                    support += 1;
                }
            }
        }
        ControlKind::PrimeLog => {
            for (n, slot) in values.iter_mut().enumerate().skip(1) {
                let v = basis.prime_log(n as u32);
                *slot = v;
                if v != 0.0 {
                    raw_abs_mass += v.abs();
                    support += 1;
                }
            }
        }
        ControlKind::RoughEvenLambda { z } => {
            for (n, slot) in values.iter_mut().enumerate().skip(2) {
                if basis.is_rough(n as u32, z) && basis.lambda(n as u32) == 1 {
                    let v = (n as f64).ln();
                    *slot = v;
                    raw_abs_mass += v;
                    support += 1;
                }
            }
        }
        ControlKind::RoughOddLambda { z } => {
            for (n, slot) in values.iter_mut().enumerate().skip(2) {
                if basis.is_rough(n as u32, z) && basis.lambda(n as u32) == -1 {
                    let v = (n as f64).ln();
                    *slot = v;
                    raw_abs_mass += v;
                    support += 1;
                }
            }
        }
        ControlKind::TwistedRough { z, modulus } => {
            if !SUPPORTED_TWIST_MODULI.contains(&modulus) {
                return Err(CoreError::Invalid(format!(
                    "unsupported Dirichlet twist modulus {modulus}; expected one of {:?}",
                    SUPPORTED_TWIST_MODULI
                )));
            }
            for (n, slot) in values.iter_mut().enumerate().skip(2) {
                if basis.is_rough(n as u32, z) {
                    let chi = dirichlet_char_real(modulus, n as u32).unwrap_or(0);
                    let sign = chi * basis.lambda(n as u32);
                    if sign != 0 {
                        let v = f64::from(sign) * (n as f64).ln();
                        *slot = v;
                        raw_abs_mass += v.abs();
                        support += 1;
                    }
                }
            }
        }
        ControlKind::SmallFactorBlind { cutoff } => {
            for (n, slot) in values.iter_mut().enumerate().skip(2) {
                if basis.smallest_prime_factor(n as u32) <= cutoff {
                    let v = (n as f64).ln();
                    *slot = v;
                    raw_abs_mass += v;
                    support += 1;
                }
            }
        }
    }

    let (scale_factor, total_mass) = match norm {
        Normalization::Raw => (1.0, raw_abs_mass),
        Normalization::MassMatched => {
            let target_mass: f64 = (1..=limit).map(|n| basis.von_mangoldt(n)).sum();
            if raw_abs_mass == 0.0 {
                (0.0, 0.0)
            } else {
                let s = target_mass / raw_abs_mass;
                for v in values.iter_mut().skip(1) {
                    *v *= s;
                }
                (s, target_mass)
            }
        }
    };

    Ok(WeightVector {
        kind,
        normalization: norm,
        values,
        raw_total_mass: raw_abs_mass,
        total_mass,
        scale_factor,
        support_count: support,
    })
}

/// Complete Gate 1 adversarial parity control suite.
#[derive(Clone, Debug)]
pub struct ParityControlSuite {
    pub rough_z: u32,
    pub small_cutoff: u32,
    pub normalization: Normalization,
    pub von_mangoldt: WeightVector,
    pub prime_log: WeightVector,
    pub rough_even: WeightVector,
    pub rough_odd: WeightVector,
    pub twists: Vec<WeightVector>,
    pub small_factor_blind: WeightVector,
}

impl ParityControlSuite {
    pub fn build(basis: &ArithmeticBasis, rough_z: u32, small_cutoff: u32) -> CoreResult<Self> {
        let norm = Normalization::MassMatched;
        let von_mangoldt = build_weight_vector(basis, ControlKind::VonMangoldt, norm)?;
        let prime_log = build_weight_vector(basis, ControlKind::PrimeLog, norm)?;
        let rough_even =
            build_weight_vector(basis, ControlKind::RoughEvenLambda { z: rough_z }, norm)?;
        let rough_odd =
            build_weight_vector(basis, ControlKind::RoughOddLambda { z: rough_z }, norm)?;
        let mut twists = Vec::with_capacity(SUPPORTED_TWIST_MODULI.len());
        for &q in &SUPPORTED_TWIST_MODULI {
            twists.push(build_weight_vector(
                basis,
                ControlKind::TwistedRough {
                    z: rough_z,
                    modulus: q,
                },
                norm,
            )?);
        }
        let small_factor_blind = build_weight_vector(
            basis,
            ControlKind::SmallFactorBlind {
                cutoff: small_cutoff,
            },
            norm,
        )?;

        Ok(Self {
            rough_z,
            small_cutoff,
            normalization: norm,
            von_mangoldt,
            prime_log,
            rough_even,
            rough_odd,
            twists,
            small_factor_blind,
        })
    }

    pub fn all_vectors(&self) -> Vec<&WeightVector> {
        let mut out = vec![
            &self.von_mangoldt,
            &self.prime_log,
            &self.rough_even,
            &self.rough_odd,
        ];
        for t in &self.twists {
            out.push(t);
        }
        out.push(&self.small_factor_blind);
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::Deadline;

    #[test]
    fn rough_controls_respect_support_and_parity() {
        let basis = ArithmeticBasis::build(5_000, &Deadline::none()).unwrap();
        let suite = ParityControlSuite::build(&basis, 10, 7).unwrap();

        let target_mass = suite.von_mangoldt.total_mass;
        assert!((suite.rough_even.total_mass - target_mass).abs() < 1e-8);
        assert!((suite.rough_odd.total_mass - target_mass).abs() < 1e-8);
        assert!(suite.rough_even.support_count > 0);
        assert!(suite.rough_odd.support_count > 0);

        for n in 1..=basis.limit() {
            if suite.rough_even.values[n as usize] != 0.0 {
                assert!(basis.is_rough(n, 10));
                assert_eq!(basis.lambda(n), 1);
            }
            if suite.rough_odd.values[n as usize] != 0.0 {
                assert!(basis.is_rough(n, 10));
                assert_eq!(basis.lambda(n), -1);
            }
        }
    }

    #[test]
    fn dirichlet_characters_match_known_values() {
        assert_eq!(dirichlet_char_real(3, 1), Some(1));
        assert_eq!(dirichlet_char_real(3, 2), Some(-1));
        assert_eq!(dirichlet_char_real(3, 3), Some(0));
        assert_eq!(dirichlet_char_real(4, 3), Some(-1));
        assert_eq!(dirichlet_char_real(5, 4), Some(1));
        assert_eq!(dirichlet_char_real(5, 2), Some(-1));
        assert_eq!(dirichlet_char_real(8, 7), Some(1));
        assert_eq!(dirichlet_char_real(8, 5), Some(-1));
        assert_eq!(dirichlet_char_real(7, 1), None);
    }
}

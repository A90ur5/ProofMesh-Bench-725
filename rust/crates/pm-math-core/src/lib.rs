//! `pm-math-core`: modular, deterministic analytic number theory kernel for
//! ProofMesh-Bench-725 (v4.2).
//!
//! Zero new third-party dependencies: only workspace-pinned `serde`,
//! `serde_json`, and `sha2`. No network, database, or ProofMesh Host coupling.
//!
//! Layers provided by this crate:
//! * [`arithmetic`]: compact segmented sieve (`spf`, `mu`, `lambda`, `big_omega`,
//!   `small_omega`), prime/rough/smooth predicates, von Mangoldt function,
//!   Dirichlet convolution, and exact Vaughan four-term identity verification.
//! * [`adversary`]: Gate 1 parity-obstruction control family (`Λ`, `θ`, rough
//!   even/odd Liouville controls `Λ̃₋`/`Λ̃₊`, low-conductor Dirichlet twists
//!   `q ∈ {3, 4, 5, 8}`, and small-prime-factor blind control) with explicit
//!   normalization locks.
//! * [`correlate`]: pure-Rust Cooley–Tukey Radix-2 FFT, `O(N log N)` batch
//!   reflected convolution, exact direct reflected dot product, Type II
//!   reflected bilinear evaluation, exponential-sum major/minor arc energy
//!   decomposition (with short-shift `G₂`), and full parity spectrum scans.
//! * [`exact`]: overflow-checked `i128` rationals, exact Gaussian nullspace,
//!   and Farkas hyperplane obstruction certificate verification.

// Exact-arithmetic kernels index several parallel arrays by the same 1-based
// integer `n`; iterator rewrites would obscure the mathematics (clippy >= 1.97).
#![allow(clippy::needless_range_loop)]

pub mod adversary;
pub mod arithmetic;
pub mod cegis;
pub mod correlate;
pub mod dual_rep;
pub mod exact;
pub mod exceptional_set;
pub mod expander_dispersion;
pub mod harman;
pub mod harman_optimizer;
pub mod identity_synth;
pub mod inequality_engine;
pub mod large_sieve;
pub mod operator_discovery;
pub mod sieve_integral;
pub mod tensor_sandbox;

use sha2::{Digest, Sha256};
use std::fmt;
use std::time::{Duration, Instant};

/// Unified error type surfaced by `pm-math-core` APIs and CLI.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum CoreError {
    Invalid(String),
    Overflow(String),
    Timeout(String),
    Io(String),
}

impl fmt::Display for CoreError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            CoreError::Invalid(msg) => write!(f, "{msg}"),
            CoreError::Overflow(msg) => write!(f, "arithmetic overflow: {msg}"),
            CoreError::Timeout(msg) => write!(f, "deadline exceeded: {msg}"),
            CoreError::Io(msg) => write!(f, "I/O error: {msg}"),
        }
    }
}

impl std::error::Error for CoreError {}

impl From<std::io::Error> for CoreError {
    fn from(err: std::io::Error) -> Self {
        CoreError::Io(err.to_string())
    }
}

pub type CoreResult<T> = Result<T, CoreError>;

/// Cooperative wall-clock deadline checked inside inner sieve/FFT loops.
#[derive(Clone, Copy, Debug)]
pub struct Deadline {
    end: Option<Instant>,
}

impl Deadline {
    pub fn none() -> Self {
        Self { end: None }
    }

    pub fn from_duration(duration: Duration) -> Self {
        Self {
            end: Some(Instant::now() + duration),
        }
    }

    pub fn from_secs(secs: u64) -> Self {
        Self::from_duration(Duration::from_secs(secs))
    }

    pub fn expired(&self) -> bool {
        self.end.is_some_and(|end| Instant::now() >= end)
    }

    pub fn check(&self, context: &str) -> CoreResult<()> {
        if self.expired() {
            Err(CoreError::Timeout(format!(
                "computation exceeded deadline during {context}"
            )))
        } else {
            Ok(())
        }
    }
}

/// Compute lowercase 64-char hex SHA-256 of raw bytes.
pub fn sha256_hex(bytes: &[u8]) -> String {
    let digest = Sha256::digest(bytes);
    let mut out = String::with_capacity(64);
    for b in digest {
        use fmt::Write as _;
        let _ = write!(&mut out, "{b:02x}");
    }
    out
}

/// Exact integer floor square root for `u32`.
pub fn isqrt_u32(n: u32) -> u32 {
    let mut r = (n as f64).sqrt() as u32;
    while (r as u64 + 1) * (r as u64 + 1) <= n as u64 {
        r += 1;
    }
    while (r as u64) * (r as u64) > n as u64 {
        r -= 1;
    }
    r
}

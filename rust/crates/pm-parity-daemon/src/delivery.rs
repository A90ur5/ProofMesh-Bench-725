//! Decoupled `/api/v4/projects` delivery builder, pre-send durable outbox,
//! replay-first reconciliation, handoff attribution, and Lean follow-up work
//! handoff for the 725 workbench (`ProofMesh-Bench-725#1`).
//!
//! Design invariants:
//! * Zero compile-time dependency on `pm-service`, a database, or network I/O;
//!   PM interaction is modeled behind [`ProjectDeliveryTransport`].
//! * Three digests are verified separately: `config_sha256` (CRLF-normalized
//!   candidate bytes), `report_sha256` (full `pm-parity-lab` internal report),
//!   and `content_sha256` (UTF-8 delivery excerpt bytes including trailing LF,
//!   bounded at 64 KiB).
//! * Every submission is atomically persisted to the local outbox *before*
//!   calling the transport, so a lost response or restart replays the exact
//!   original `(author_id, request_id, content)` first and never rotates the
//!   key on conflict.
//! * Environment failures are recorded as explicit [`EnvironmentDiagnostic`]
//!   records (`verdict = "environment_failure"`, `is_mathematical_refutation =
//!   false`) and never collapsed into `"negative_finding"`.
//! * Numerical evidence never auto-promotes into a formal proof; cross-project
//!   Lean follow-up references and self-reviews are rejected fail-closed.

use crate::fsio::{atomic_write_json, normalize_crlf, now_unix_ms, sha256_hex};
use crate::usage::{Budget, TokenCostUsage, UsageTracker};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::BTreeMap;
use std::fmt;
use std::fs;
use std::path::{Path, PathBuf};

/// Upstream ProofMesh commit from which the four 725 crates were extracted.
pub const UPSTREAM_PROVENANCE_COMMIT: &str = "b3f60d0e1c59810db969a25b08626d949afc5f8c";
pub const BENCH_ID: &str = "parity-725";
pub const BENCH_MANIFEST_VERSION: &str = "0.1.0";
pub const DEFAULT_DELIVERY_KIND: &str = "probe_report";
pub const EVIDENCE_LEVEL_NUMERICAL: &str = "numerical";
pub const MAX_DELIVERY_CONTENT_BYTES: usize = 65_536;

/// Exact 11 sorted keys exported into a `probe_report` delivery excerpt.
pub const EXCERPT_KEYS: [&str; 11] = [
    "candidate_id",
    "config_sha256",
    "control_precondition_match",
    "deduction",
    "missing_inputs",
    "proof_status",
    "report_sha256",
    "rough_control_verdict",
    "samples",
    "source_sha256",
    "split",
];

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum DeliveryError {
    InvalidInput(String),
    DigestMismatch(String),
    ContentTooLarge { actual: usize, limit: usize },
    UnauthorizedBinding(String),
    BindingPaused(String),
    SubtreeOutOfBounds(String),
    WorkVersionMismatch { expected: i64, actual: i64 },
    BudgetExhausted(String),
    RequestIdConflict(String),
    StaleWorkOrLease(String),
    ReceiptMismatch(String),
    SelfReviewForbidden(String),
    CrossProjectReferenceForbidden { source: String, target: String },
    EvidenceUpgradeForbidden(String),
    NotFound(String),
    Io(String),
}

impl fmt::Display for DeliveryError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::InvalidInput(msg) => write!(f, "invalid delivery input: {msg}"),
            Self::DigestMismatch(msg) => write!(f, "digest mismatch: {msg}"),
            Self::ContentTooLarge { actual, limit } => {
                write!(f, "delivery content {actual} bytes exceeds limit {limit}")
            }
            Self::UnauthorizedBinding(msg) => write!(f, "unauthorized project binding: {msg}"),
            Self::BindingPaused(msg) => write!(f, "project binding is paused: {msg}"),
            Self::SubtreeOutOfBounds(msg) => write!(f, "subtree out of bounds: {msg}"),
            Self::WorkVersionMismatch { expected, actual } => {
                write!(f, "work_version mismatch: expected {expected}, got {actual}")
            }
            Self::BudgetExhausted(msg) => write!(f, "budget exhausted: {msg}"),
            Self::RequestIdConflict(msg) => write!(f, "request_id conflict: {msg}"),
            Self::StaleWorkOrLease(msg) => write!(f, "stale work or lease: {msg}"),
            Self::ReceiptMismatch(msg) => write!(f, "receipt mismatch: {msg}"),
            Self::SelfReviewForbidden(msg) => write!(f, "self-review forbidden: {msg}"),
            Self::CrossProjectReferenceForbidden { source, target } => write!(
                f,
                "cross-project reference forbidden: source={source}, target={target}"
            ),
            Self::EvidenceUpgradeForbidden(msg) => {
                write!(f, "evidence upgrade forbidden: {msg}")
            }
            Self::NotFound(msg) => write!(f, "outbox entry not found: {msg}"),
            Self::Io(msg) => write!(f, "outbox I/O error: {msg}"),
        }
    }
}

impl std::error::Error for DeliveryError {}

fn is_safe_id(value: &str) -> bool {
    let bytes = value.as_bytes();
    (1..=128).contains(&bytes.len())
        && bytes[0].is_ascii_alphanumeric()
        && bytes
            .iter()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-' | b'.'))
        && !value.contains("..")
}

fn is_valid_sha256_hex(value: &str) -> bool {
    value.len() == 64
        && value
            .bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
}

fn is_safe_subtree_path(path: &str) -> bool {
    if path.is_empty() || path.starts_with('/') || path.ends_with('/') || path.contains('\\') {
        return false;
    }
    path.split('/')
        .all(|segment| !segment.is_empty() && segment != "." && segment != ".." && is_safe_id(segment))
}

/// Verified 11-key `probe_report` delivery excerpt with three distinct digests.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ProbeDeliveryExcerpt {
    pub candidate_id: String,
    pub config_sha256: String,
    pub report_sha256: String,
    pub source_sha256: String,
    pub content_sha256: String,
    pub proof_status: String,
    pub rough_control_verdict: String,
    pub split: String,
    pub samples: Vec<u64>,
    pub upstream_commit: String,
    pub content: String,
}

/// Build and verify the deterministic 11-key `probe_report` excerpt from raw
/// candidate config bytes and the full `pm-parity-lab` JSON report.
pub fn build_probe_delivery_excerpt(
    raw_config_bytes: &[u8],
    raw_report: &Value,
) -> Result<ProbeDeliveryExcerpt, DeliveryError> {
    let report_obj = raw_report
        .as_object()
        .ok_or_else(|| DeliveryError::InvalidInput("probe report must be a JSON object".into()))?;

    let computed_config_sha = sha256_hex(&normalize_crlf(raw_config_bytes));
    let reported_config_sha = report_obj
        .get("config_sha256")
        .and_then(Value::as_str)
        .ok_or_else(|| DeliveryError::InvalidInput("report missing config_sha256".into()))?;
    if reported_config_sha != computed_config_sha {
        return Err(DeliveryError::DigestMismatch(format!(
            "config_sha256 expected {computed_config_sha}, report has {reported_config_sha}"
        )));
    }

    let report_sha256 = report_obj
        .get("report_sha256")
        .and_then(Value::as_str)
        .ok_or_else(|| DeliveryError::InvalidInput("report missing report_sha256".into()))?;
    if !is_valid_sha256_hex(report_sha256) {
        return Err(DeliveryError::InvalidInput(
            "report_sha256 must be 64 lowercase hex characters".into(),
        ));
    }

    let source_sha256 = report_obj
        .get("source_sha256")
        .and_then(Value::as_str)
        .ok_or_else(|| DeliveryError::InvalidInput("report missing source_sha256".into()))?;
    if !is_valid_sha256_hex(source_sha256) {
        return Err(DeliveryError::InvalidInput(
            "source_sha256 must be 64 lowercase hex characters".into(),
        ));
    }

    if computed_config_sha == report_sha256 {
        return Err(DeliveryError::DigestMismatch(
            "config_sha256 and report_sha256 must remain distinct".into(),
        ));
    }

    let proof_status = report_obj
        .get("proof_status")
        .and_then(Value::as_str)
        .ok_or_else(|| DeliveryError::InvalidInput("report missing proof_status".into()))?;
    if proof_status != EVIDENCE_LEVEL_NUMERICAL {
        return Err(DeliveryError::EvidenceUpgradeForbidden(format!(
            "numerical probe report must keep proof_status='numerical', got '{proof_status}'"
        )));
    }

    let candidate_id = report_obj
        .get("candidate_id")
        .and_then(Value::as_str)
        .ok_or_else(|| DeliveryError::InvalidInput("report missing candidate_id".into()))?;
    if !is_safe_id(candidate_id) {
        return Err(DeliveryError::InvalidInput(
            "report candidate_id is invalid".into(),
        ));
    }

    let rough_control_verdict = report_obj
        .get("rough_control_verdict")
        .and_then(Value::as_str)
        .ok_or_else(|| {
            DeliveryError::InvalidInput("report missing rough_control_verdict".into())
        })?;
    let split = report_obj
        .get("split")
        .and_then(Value::as_str)
        .ok_or_else(|| DeliveryError::InvalidInput("report missing split".into()))?;

    let samples: Vec<u64> = if let Some(rows) = report_obj.get("rows").and_then(Value::as_array) {
        let mut out = Vec::with_capacity(rows.len());
        for row in rows {
            let n = row
                .get("N")
                .and_then(Value::as_u64)
                .ok_or_else(|| DeliveryError::InvalidInput("report row missing integer N".into()))?;
            out.push(n);
        }
        out
    } else if let Some(arr) = report_obj.get("samples").and_then(Value::as_array) {
        let mut out = Vec::with_capacity(arr.len());
        for item in arr {
            let n = item.as_u64().ok_or_else(|| {
                DeliveryError::InvalidInput("report samples entry must be u64".into())
            })?;
            out.push(n);
        }
        out
    } else {
        return Err(DeliveryError::InvalidInput(
            "report missing rows or samples array".into(),
        ));
    };
    if samples.is_empty() {
        return Err(DeliveryError::InvalidInput(
            "report samples must not be empty".into(),
        ));
    }

    let mut excerpt_map: BTreeMap<&'static str, Value> = BTreeMap::new();
    for key in EXCERPT_KEYS {
        if key == "samples" {
            let vals: Vec<Value> = samples.iter().copied().map(Value::from).collect();
            excerpt_map.insert(key, Value::Array(vals));
        } else {
            let val = report_obj.get(key).cloned().ok_or_else(|| {
                DeliveryError::InvalidInput(format!("report missing required excerpt key '{key}'"))
            })?;
            excerpt_map.insert(key, val);
        }
    }

    let mut content = serde_json::to_string_pretty(&excerpt_map)
        .map_err(|err| DeliveryError::InvalidInput(format!("serialize excerpt failed: {err}")))?;
    content.push('\n');

    if content.len() > MAX_DELIVERY_CONTENT_BYTES {
        return Err(DeliveryError::ContentTooLarge {
            actual: content.len(),
            limit: MAX_DELIVERY_CONTENT_BYTES,
        });
    }

    let content_sha256 = sha256_hex(content.as_bytes());
    if content_sha256 == report_sha256 || content_sha256 == computed_config_sha {
        return Err(DeliveryError::DigestMismatch(
            "content_sha256 must remain distinct from config_sha256 and report_sha256".into(),
        ));
    }

    Ok(ProbeDeliveryExcerpt {
        candidate_id: candidate_id.to_string(),
        config_sha256: computed_config_sha,
        report_sha256: report_sha256.to_string(),
        source_sha256: source_sha256.to_string(),
        content_sha256,
        proof_status: proof_status.to_string(),
        rough_control_verdict: rough_control_verdict.to_string(),
        split: split.to_string(),
        samples,
        upstream_commit: UPSTREAM_PROVENANCE_COMMIT.to_string(),
        content,
    })
}

/// Authorized project workbench binding snapshot returned by PM `/api/v4/projects`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ProjectBinding {
    pub project_id: String,
    pub bench_id: String,
    pub manifest_version: String,
    pub authorized: bool,
    pub paused: bool,
    pub allowed_subtree_prefix: String,
    pub work_kinds: Vec<String>,
    pub delivery_kinds: Vec<String>,
}

/// Active work-item lease snapshot owned by PM.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct WorkLease {
    pub project_id: String,
    pub work_id: String,
    pub work_version: i64,
    pub lease_epoch: i64,
    pub holder_id: String,
    pub subtree_path: String,
}

/// Immutable provenance of the original computational run, preserved across
/// lease handoffs so resubmission never rewrites authorship.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct RunAttribution {
    pub original_author_id: String,
    pub original_run_id: String,
    pub config_sha256: String,
    pub report_sha256: String,
    pub upstream_commit: String,
}

/// Structured environment failure diagnostic. Never conflated with a
/// mathematical `"negative_finding"`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct EnvironmentDiagnostic {
    pub verdict: String,
    pub failure_kind: String,
    pub detail: String,
    pub run_id: String,
    pub is_mathematical_refutation: bool,
    pub recorded_at_unix_ms: u64,
}

pub fn classify_environment_failure(
    failure_kind: &str,
    detail: &str,
    run_id: &str,
) -> EnvironmentDiagnostic {
    EnvironmentDiagnostic {
        verdict: "environment_failure".to_string(),
        failure_kind: failure_kind.to_string(),
        detail: detail.to_string(),
        run_id: run_id.to_string(),
        is_mathematical_refutation: false,
        recorded_at_unix_ms: now_unix_ms(),
    }
}

/// Validate project authorization, pause state, bench identity, delivery kind,
/// subtree boundary, and `work_version` before any outbox staging or send.
pub fn validate_binding_and_lease(
    binding: &ProjectBinding,
    lease: &WorkLease,
    delivery_kind: &str,
    expected_work_version: i64,
) -> Result<(), DeliveryError> {
    if !is_safe_id(&binding.project_id)
        || !is_safe_id(&lease.project_id)
        || !is_safe_id(&lease.work_id)
        || !is_safe_id(&lease.holder_id)
        || !is_safe_id(delivery_kind)
    {
        return Err(DeliveryError::InvalidInput(
            "binding or lease identifier is invalid".into(),
        ));
    }
    if !binding.authorized {
        return Err(DeliveryError::UnauthorizedBinding(format!(
            "project '{}' is not authorized for bench '{}'",
            binding.project_id, binding.bench_id
        )));
    }
    if binding.paused {
        return Err(DeliveryError::BindingPaused(format!(
            "bench '{}' is paused in project '{}'",
            binding.bench_id, binding.project_id
        )));
    }
    if binding.bench_id != BENCH_ID {
        return Err(DeliveryError::UnauthorizedBinding(format!(
            "binding bench_id '{}' does not match '{BENCH_ID}'",
            binding.bench_id
        )));
    }
    if binding.project_id != lease.project_id {
        return Err(DeliveryError::UnauthorizedBinding(format!(
            "lease project '{}' does not match authorized binding '{}'",
            lease.project_id, binding.project_id
        )));
    }
    if !binding.delivery_kinds.iter().any(|k| k == delivery_kind) {
        return Err(DeliveryError::UnauthorizedBinding(format!(
            "delivery kind '{delivery_kind}' is not allowed by binding"
        )));
    }
    if lease.work_version <= 0 || lease.lease_epoch <= 0 || expected_work_version <= 0 {
        return Err(DeliveryError::InvalidInput(
            "work_version and lease_epoch must be positive".into(),
        ));
    }
    if lease.work_version != expected_work_version {
        return Err(DeliveryError::WorkVersionMismatch {
            expected: expected_work_version,
            actual: lease.work_version,
        });
    }
    if !is_safe_subtree_path(&lease.subtree_path) {
        return Err(DeliveryError::SubtreeOutOfBounds(format!(
            "invalid subtree path '{}'",
            lease.subtree_path
        )));
    }
    if !binding.allowed_subtree_prefix.is_empty() {
        if !is_safe_subtree_path(&binding.allowed_subtree_prefix) {
            return Err(DeliveryError::SubtreeOutOfBounds(format!(
                "invalid binding allowed_subtree_prefix '{}'",
                binding.allowed_subtree_prefix
            )));
        }
        let prefix = &binding.allowed_subtree_prefix;
        let in_subtree = lease.subtree_path == *prefix
            || lease
                .subtree_path
                .strip_prefix(prefix.as_str())
                .is_some_and(|rest| rest.starts_with('/'));
        if !in_subtree {
            return Err(DeliveryError::SubtreeOutOfBounds(format!(
                "subtree '{}' escapes allowed prefix '{prefix}'",
                lease.subtree_path
            )));
        }
    }
    Ok(())
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum OutboxState {
    PendingSend,
    PendingReconciliation,
    Accepted,
    Conflict,
    StaleLease,
    EnvironmentDiagnostic,
}

/// Immutable receipt returned by PM `/api/v4/projects/{project_id}/deliveries`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DeliveryReceipt {
    pub delivery_id: String,
    pub project_id: String,
    pub work_id: String,
    pub work_version: i64,
    pub version: i64,
    pub author_id: String,
    pub request_id: String,
    pub content_sha256: String,
}

/// Wire-agnostic submission payload sent across [`ProjectDeliveryTransport`].
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DeliverySubmission {
    pub project_id: String,
    pub work_id: String,
    pub work_version: i64,
    pub lease_epoch: i64,
    pub author_id: String,
    pub request_id: String,
    pub kind: String,
    pub input_fingerprint: String,
    pub config_sha256: String,
    pub report_sha256: String,
    pub evidence_level: String,
    pub content: String,
    pub content_sha256: String,
    pub run_attribution: RunAttribution,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum TransportError {
    LostResponse(String),
    RequestIdConflict(String),
    StaleWorkOrLease(String),
    Unauthorized(String),
    EnvironmentFailure { kind: String, detail: String },
}

/// Transport boundary keeping `pm-parity-daemon` free of `pm-service`/HTTP/DB deps.
pub trait ProjectDeliveryTransport {
    fn submit_delivery(
        &mut self,
        submission: &DeliverySubmission,
    ) -> Result<DeliveryReceipt, TransportError>;
}

/// Durable pre-send outbox entry stored atomically on local workbench disk.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct OutboxEntry {
    pub schema_version: u32,
    pub project_id: String,
    pub work_id: String,
    pub work_version: i64,
    pub lease_epoch: i64,
    pub author_id: String,
    pub request_id: String,
    pub kind: String,
    pub input_fingerprint: String,
    pub config_sha256: String,
    pub report_sha256: String,
    pub evidence_level: String,
    pub content: String,
    pub content_sha256: String,
    pub run_attribution: RunAttribution,
    pub state: OutboxState,
    pub attempts: u32,
    pub receipt: Option<DeliveryReceipt>,
    pub diagnostic: Option<EnvironmentDiagnostic>,
    pub last_error: Option<String>,
    pub updated_at_unix_ms: u64,
}

impl OutboxEntry {
    fn to_submission(&self) -> DeliverySubmission {
        DeliverySubmission {
            project_id: self.project_id.clone(),
            work_id: self.work_id.clone(),
            work_version: self.work_version,
            lease_epoch: self.lease_epoch,
            author_id: self.author_id.clone(),
            request_id: self.request_id.clone(),
            kind: self.kind.clone(),
            input_fingerprint: self.input_fingerprint.clone(),
            config_sha256: self.config_sha256.clone(),
            report_sha256: self.report_sha256.clone(),
            evidence_level: self.evidence_level.clone(),
            content: self.content.clone(),
            content_sha256: self.content_sha256.clone(),
            run_attribution: self.run_attribution.clone(),
        }
    }
}

/// Parameters for staging a new durable outbox entry prior to send.
pub struct StageSubmission<'a> {
    pub binding: &'a ProjectBinding,
    pub lease: &'a WorkLease,
    pub expected_work_version: i64,
    pub request_id: &'a str,
    pub run_id: &'a str,
    pub delivery_kind: &'a str,
    pub excerpt: &'a ProbeDeliveryExcerpt,
}

/// Atomic local outbox implementing pre-send durability and replay-first
/// reconciliation against PM.
#[derive(Debug, Clone)]
pub struct DeliveryOutbox {
    root: PathBuf,
}

impl DeliveryOutbox {
    pub fn new(root: impl Into<PathBuf>) -> Self {
        Self { root: root.into() }
    }

    pub fn entry_path(&self, request_id: &str) -> Result<PathBuf, DeliveryError> {
        if !is_safe_id(request_id) {
            return Err(DeliveryError::InvalidInput(format!(
                "invalid request_id '{request_id}'"
            )));
        }
        Ok(self.root.join(format!("{request_id}.json")))
    }

    pub fn load(&self, request_id: &str) -> Result<OutboxEntry, DeliveryError> {
        let path = self.entry_path(request_id)?;
        if !path.exists() {
            return Err(DeliveryError::NotFound(request_id.to_string()));
        }
        let raw = fs::read(&path)
            .map_err(|err| DeliveryError::Io(format!("read {}: {err}", path.display())))?;
        serde_json::from_slice(&raw)
            .map_err(|err| DeliveryError::Io(format!("parse {}: {err}", path.display())))
    }

    fn persist(&self, entry: &OutboxEntry) -> Result<(), DeliveryError> {
        let path = self.entry_path(&entry.request_id)?;
        let value = serde_json::to_value(entry)
            .map_err(|err| DeliveryError::Io(format!("serialize outbox entry: {err}")))?;
        atomic_write_json(&path, &value)
            .map_err(|err| DeliveryError::Io(format!("write {}: {err}", path.display())))
    }

    /// Validate binding, lease, work_version, subtree, 3-digest excerpt and
    /// budget, then atomically persist the outbox entry *before* any send.
    pub fn stage_submission(
        &self,
        params: StageSubmission<'_>,
        tracker: &dyn UsageTracker,
        budget: &Budget,
        reserve: TokenCostUsage,
    ) -> Result<OutboxEntry, DeliveryError> {
        validate_binding_and_lease(
            params.binding,
            params.lease,
            params.delivery_kind,
            params.expected_work_version,
        )?;
        if !is_safe_id(params.request_id) || !is_safe_id(params.run_id) {
            return Err(DeliveryError::InvalidInput(
                "request_id and run_id must be valid identifiers".into(),
            ));
        }
        if params.excerpt.proof_status != EVIDENCE_LEVEL_NUMERICAL {
            return Err(DeliveryError::EvidenceUpgradeForbidden(
                "probe delivery evidence_level must remain numerical".into(),
            ));
        }
        if params.excerpt.content.len() > MAX_DELIVERY_CONTENT_BYTES {
            return Err(DeliveryError::ContentTooLarge {
                actual: params.excerpt.content.len(),
                limit: MAX_DELIVERY_CONTENT_BYTES,
            });
        }
        let recomputed_content_sha = sha256_hex(params.excerpt.content.as_bytes());
        if recomputed_content_sha != params.excerpt.content_sha256 {
            return Err(DeliveryError::DigestMismatch(format!(
                "excerpt content_sha256 expected {}, got {recomputed_content_sha}",
                params.excerpt.content_sha256
            )));
        }

        let path = self.entry_path(params.request_id)?;
        if path.exists() {
            let existing = self.load(params.request_id)?;
            let same_payload = existing.project_id == params.lease.project_id
                && existing.work_id == params.lease.work_id
                && existing.work_version == params.lease.work_version
                && existing.lease_epoch == params.lease.lease_epoch
                && existing.author_id == params.lease.holder_id
                && existing.kind == params.delivery_kind
                && existing.content_sha256 == params.excerpt.content_sha256
                && existing.content == params.excerpt.content;
            if same_payload {
                return Ok(existing);
            }
            return Err(DeliveryError::RequestIdConflict(format!(
                "outbox already holds different payload for request_id '{}'",
                params.request_id
            )));
        }

        if !tracker.can_start(budget, reserve) {
            return Err(DeliveryError::BudgetExhausted(
                "remaining budget cannot cover delivery submission reservation".into(),
            ));
        }

        let entry = OutboxEntry {
            schema_version: 1,
            project_id: params.lease.project_id.clone(),
            work_id: params.lease.work_id.clone(),
            work_version: params.lease.work_version,
            lease_epoch: params.lease.lease_epoch,
            author_id: params.lease.holder_id.clone(),
            request_id: params.request_id.to_string(),
            kind: params.delivery_kind.to_string(),
            input_fingerprint: format!("sha256:{}", params.excerpt.config_sha256),
            config_sha256: params.excerpt.config_sha256.clone(),
            report_sha256: params.excerpt.report_sha256.clone(),
            evidence_level: EVIDENCE_LEVEL_NUMERICAL.to_string(),
            content: params.excerpt.content.clone(),
            content_sha256: params.excerpt.content_sha256.clone(),
            run_attribution: RunAttribution {
                original_author_id: params.lease.holder_id.clone(),
                original_run_id: params.run_id.to_string(),
                config_sha256: params.excerpt.config_sha256.clone(),
                report_sha256: params.excerpt.report_sha256.clone(),
                upstream_commit: params.excerpt.upstream_commit.clone(),
            },
            state: OutboxState::PendingSend,
            attempts: 0,
            receipt: None,
            diagnostic: None,
            last_error: None,
            updated_at_unix_ms: now_unix_ms(),
        };
        self.persist(&entry)?;
        Ok(entry)
    }

    /// Execute replay-first submission/reconciliation for a staged `request_id`.
    ///
    /// * Never rotates `request_id` automatically.
    /// * Persists `PendingReconciliation` before invoking `transport`.
    /// * On lost response, keeps `PendingReconciliation` with the original key
    ///   so the next restart replays the identical request first.
    pub fn submit_or_reconcile(
        &self,
        request_id: &str,
        transport: &mut dyn ProjectDeliveryTransport,
    ) -> Result<OutboxEntry, DeliveryError> {
        let mut entry = self.load(request_id)?;
        match entry.state {
            OutboxState::Accepted => return Ok(entry),
            OutboxState::Conflict => {
                return Err(DeliveryError::RequestIdConflict(format!(
                    "request_id '{request_id}' is in conflict state; refusing automatic key rotation"
                )));
            }
            OutboxState::StaleLease => {
                return Err(DeliveryError::StaleWorkOrLease(format!(
                    "request_id '{request_id}' belongs to a revoked or stale lease"
                )));
            }
            OutboxState::PendingSend
            | OutboxState::PendingReconciliation
            | OutboxState::EnvironmentDiagnostic => {}
        }

        entry.attempts = entry.attempts.saturating_add(1);
        entry.state = OutboxState::PendingReconciliation;
        entry.updated_at_unix_ms = now_unix_ms();
        self.persist(&entry)?;

        let submission = entry.to_submission();
        match transport.submit_delivery(&submission) {
            Ok(receipt) => {
                if receipt.project_id != entry.project_id
                    || receipt.work_id != entry.work_id
                    || receipt.work_version != entry.work_version
                    || receipt.request_id != entry.request_id
                    || receipt.author_id != entry.author_id
                    || receipt.content_sha256 != entry.content_sha256
                {
                    return Err(DeliveryError::ReceiptMismatch(format!(
                        "receipt for request_id '{}' does not match staged outbox entry",
                        entry.request_id
                    )));
                }
                entry.state = OutboxState::Accepted;
                entry.receipt = Some(receipt);
                entry.diagnostic = None;
                entry.last_error = None;
                entry.updated_at_unix_ms = now_unix_ms();
                self.persist(&entry)?;
                Ok(entry)
            }
            Err(TransportError::LostResponse(msg)) => {
                entry.state = OutboxState::PendingReconciliation;
                entry.last_error = Some(msg);
                entry.updated_at_unix_ms = now_unix_ms();
                self.persist(&entry)?;
                Ok(entry)
            }
            Err(TransportError::RequestIdConflict(msg)) => {
                entry.state = OutboxState::Conflict;
                entry.last_error = Some(msg.clone());
                entry.updated_at_unix_ms = now_unix_ms();
                self.persist(&entry)?;
                Err(DeliveryError::RequestIdConflict(msg))
            }
            Err(TransportError::StaleWorkOrLease(msg)) => {
                entry.state = OutboxState::StaleLease;
                entry.last_error = Some(msg.clone());
                entry.updated_at_unix_ms = now_unix_ms();
                self.persist(&entry)?;
                Err(DeliveryError::StaleWorkOrLease(msg))
            }
            Err(TransportError::Unauthorized(msg)) => {
                entry.last_error = Some(msg.clone());
                entry.updated_at_unix_ms = now_unix_ms();
                self.persist(&entry)?;
                Err(DeliveryError::UnauthorizedBinding(msg))
            }
            Err(TransportError::EnvironmentFailure { kind, detail }) => {
                entry.state = OutboxState::EnvironmentDiagnostic;
                entry.diagnostic = Some(classify_environment_failure(
                    &kind,
                    &detail,
                    &entry.run_attribution.original_run_id,
                ));
                entry.last_error = Some(detail);
                entry.updated_at_unix_ms = now_unix_ms();
                self.persist(&entry)?;
                Ok(entry)
            }
        }
    }

    /// Prepare an explicit post-handoff resubmission for a new lease holder
    /// under a brand-new `request_id`, preserving original `run_attribution`.
    #[allow(clippy::too_many_arguments)]
    pub fn prepare_handoff_resubmission(
        &self,
        old_request_id: &str,
        new_request_id: &str,
        new_binding: &ProjectBinding,
        new_lease: &WorkLease,
        expected_work_version: i64,
        tracker: &dyn UsageTracker,
        budget: &Budget,
        reserve: TokenCostUsage,
    ) -> Result<OutboxEntry, DeliveryError> {
        if old_request_id == new_request_id {
            return Err(DeliveryError::InvalidInput(
                "handoff resubmission must use a new request_id".into(),
            ));
        }
        let prior = self.load(old_request_id)?;
        validate_binding_and_lease(new_binding, new_lease, &prior.kind, expected_work_version)?;
        if new_lease.project_id != prior.project_id || new_lease.work_id != prior.work_id {
            return Err(DeliveryError::UnauthorizedBinding(
                "handoff lease must target the same project_id and work_id".into(),
            ));
        }
        if new_lease.lease_epoch <= prior.lease_epoch
            && new_lease.work_version <= prior.work_version
        {
            return Err(DeliveryError::StaleWorkOrLease(
                "handoff lease must advance lease_epoch or work_version".into(),
            ));
        }
        if !tracker.can_start(budget, reserve) {
            return Err(DeliveryError::BudgetExhausted(
                "remaining budget cannot cover handoff resubmission".into(),
            ));
        }
        if self.entry_path(new_request_id)?.exists() {
            return Err(DeliveryError::RequestIdConflict(format!(
                "outbox already contains request_id '{new_request_id}'"
            )));
        }

        let handed_off = OutboxEntry {
            schema_version: 1,
            project_id: new_lease.project_id.clone(),
            work_id: new_lease.work_id.clone(),
            work_version: new_lease.work_version,
            lease_epoch: new_lease.lease_epoch,
            author_id: new_lease.holder_id.clone(),
            request_id: new_request_id.to_string(),
            kind: prior.kind,
            input_fingerprint: prior.input_fingerprint,
            config_sha256: prior.config_sha256,
            report_sha256: prior.report_sha256,
            evidence_level: prior.evidence_level,
            content: prior.content,
            content_sha256: prior.content_sha256,
            run_attribution: prior.run_attribution,
            state: OutboxState::PendingSend,
            attempts: 0,
            receipt: None,
            diagnostic: None,
            last_error: None,
            updated_at_unix_ms: now_unix_ms(),
        };
        self.persist(&handed_off)?;
        Ok(handed_off)
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ReviewDecision {
    Accept,
    Reject,
    NeedsRevision,
}

/// Local audit record of a non-author review outcome. Self-review is forbidden.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ReviewRecord {
    pub project_id: String,
    pub delivery_id: String,
    pub author_id: String,
    pub reviewer_id: String,
    pub run_attribution: RunAttribution,
    pub decision: ReviewDecision,
    pub notes: String,
    pub auto_promoted: bool,
    pub recorded_at_unix_ms: u64,
}

/// Enforce non-self review and explicit author/reviewer attribution.
pub fn record_review_decision(
    receipt: &DeliveryReceipt,
    run_attribution: &RunAttribution,
    reviewer_id: &str,
    decision: ReviewDecision,
    notes: &str,
) -> Result<ReviewRecord, DeliveryError> {
    if !is_safe_id(reviewer_id) || !is_safe_id(&receipt.author_id) {
        return Err(DeliveryError::InvalidInput(
            "author_id and reviewer_id must be valid identifiers".into(),
        ));
    }
    if reviewer_id == receipt.author_id || reviewer_id == run_attribution.original_author_id {
        return Err(DeliveryError::SelfReviewForbidden(format!(
            "reviewer '{reviewer_id}' cannot review own delivery '{}'",
            receipt.delivery_id
        )));
    }
    Ok(ReviewRecord {
        project_id: receipt.project_id.clone(),
        delivery_id: receipt.delivery_id.clone(),
        author_id: receipt.author_id.clone(),
        reviewer_id: reviewer_id.to_string(),
        run_attribution: run_attribution.clone(),
        decision,
        notes: notes.to_string(),
        auto_promoted: false,
        recorded_at_unix_ms: now_unix_ms(),
    })
}

/// Follow-up work payload referencing a same-project `parity-725` delivery to
/// create a Lean4 work item in `/api/v4/projects/{project_id}/works`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct LeanFollowupWorkRequest {
    pub project_id: String,
    pub target_bench_id: String,
    pub kind: String,
    pub title: String,
    pub source_delivery_id: String,
    pub source_version: i64,
    pub source_content_sha256: String,
    pub source_evidence_level: String,
    pub verification_status: String,
    pub auto_promote_to_formal: bool,
    pub samples: Vec<u64>,
    pub rough_control_verdict: String,
}

/// Build a same-project Lean4 follow-up work request referencing an accepted
/// 725 `probe_report` delivery. Numerical evidence never auto-promotes to a
/// formal proof and cross-project references are rejected fail-closed.
pub fn build_lean_followup_work_request(
    target_project_id: &str,
    receipt: &DeliveryReceipt,
    excerpt: &ProbeDeliveryExcerpt,
    lean_work_kind: &str,
    title: &str,
) -> Result<LeanFollowupWorkRequest, DeliveryError> {
    if !is_safe_id(target_project_id) || !is_safe_id(lean_work_kind) || title.trim().is_empty() {
        return Err(DeliveryError::InvalidInput(
            "invalid Lean follow-up work parameters".into(),
        ));
    }
    if receipt.project_id != target_project_id {
        return Err(DeliveryError::CrossProjectReferenceForbidden {
            source: receipt.project_id.clone(),
            target: target_project_id.to_string(),
        });
    }
    if receipt.content_sha256 != excerpt.content_sha256 {
        return Err(DeliveryError::DigestMismatch(format!(
            "receipt content_sha256 {} does not match excerpt {}",
            receipt.content_sha256, excerpt.content_sha256
        )));
    }
    if excerpt.proof_status != EVIDENCE_LEVEL_NUMERICAL {
        return Err(DeliveryError::EvidenceUpgradeForbidden(format!(
            "numerical source cannot claim proof_status '{}'",
            excerpt.proof_status
        )));
    }
    Ok(LeanFollowupWorkRequest {
        project_id: target_project_id.to_string(),
        target_bench_id: "lean4-proof".to_string(),
        kind: lean_work_kind.to_string(),
        title: title.trim().to_string(),
        source_delivery_id: receipt.delivery_id.clone(),
        source_version: receipt.version,
        source_content_sha256: receipt.content_sha256.clone(),
        source_evidence_level: EVIDENCE_LEVEL_NUMERICAL.to_string(),
        verification_status: "unverified".to_string(),
        auto_promote_to_formal: false,
        samples: excerpt.samples.clone(),
        rough_control_verdict: excerpt.rough_control_verdict.clone(),
    })
}

/// Inspect a local workspace path to verify `Cargo.toml` does not introduce
/// a compile-time `pm-service` dependency.
pub fn manifest_has_pm_service_dep(cargo_toml_text: &str) -> bool {
    cargo_toml_text.lines().any(|line| {
        let trimmed = line.split('#').next().unwrap_or("").trim();
        trimmed.starts_with("pm-service")
            && trimmed
                .as_bytes()
                .get("pm-service".len())
                .is_some_and(|b| matches!(b, b' ' | b'=' | b'.'))
    })
}

/// Convenience helper for loading raw candidate bytes from disk.
pub fn read_candidate_bytes(path: &Path) -> Result<Vec<u8>, DeliveryError> {
    fs::read(path).map_err(|err| DeliveryError::Io(format!("read {}: {err}", path.display())))
}

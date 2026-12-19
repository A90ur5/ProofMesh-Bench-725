//! Integration tests for `ProofMesh-Bench-725#1` (`#886 P0-B`):
//!
//! 1. Parity against ProofMesh `b3f60d0e` fixtures (`reflection_small.v02.json`
//!    probe + barrier ledger + 3-digest delivery excerpt) and zero `pm-service`
//!    compile dependency across the standalone workspace.
//! 2. Decoupled `/api/v4/projects` delivery outbox: authorization, pause,
//!    subtree & `work_version` guards, budget enforcement, lost-response
//!    replay-first reconciliation, `request_id_conflict` without key rotation,
//!    revoked lease rejection, post-handoff resubmission preserving original
//!    `run_attribution`, no self-review, environment failure diagnostics, and
//!    same-project Lean follow-up work creation without numerical-to-formal
//!    auto-promotion.
//! 3. Crash point 1: crash after `checkpoint.json` is persisted and before
//!    `subtask_completed` is appended (including a torn trailing JSONL line) ->
//!    at-most-once compensated completion event across repeated resumes.
//! 4. Crash point 2: crash mid-run of the next subtask -> skips completed
//!    subtasks without recomputation, double budget debit, or duplicate events.

use pm_barrier_ledger::{
    check_route_barriers, default_failure_ledger, verify_embedded_ledger_digest, RouteBarrierQuery,
};
use pm_parity_daemon::delivery::{
    build_lean_followup_work_request, build_probe_delivery_excerpt, manifest_has_pm_service_dep,
    read_candidate_bytes, record_review_decision, DeliveryError, DeliveryOutbox, DeliveryReceipt,
    DeliverySubmission, OutboxState, ProjectBinding, ProjectDeliveryTransport, ReviewDecision,
    StageSubmission, TransportError, WorkLease, BENCH_ID, BENCH_MANIFEST_VERSION,
    DEFAULT_DELIVERY_KIND, EVIDENCE_LEVEL_NUMERICAL, MAX_DELIVERY_CONTENT_BYTES,
    UPSTREAM_PROVENANCE_COMMIT,
};
use pm_parity_daemon::engine::lab_json_to_value;
use pm_parity_daemon::fsio::sha256_hex;
use pm_parity_daemon::state::{StateLayout, STATUS_IN_PROGRESS, STATUS_PENDING};
use pm_parity_daemon::usage::{Budget, Ledger, ModelUsageRecord, TokenCostUsage, UsageTracker};
use pm_parity_daemon::{resume_campaign, run_campaign, RunOptions};
use pm_parity_lab::probes::{load_candidate_file, run_probe_with_source};
use pm_parity_lab::provenance::engine_source_sha256;
use pm_parity_lab::sieve::Deadline;
use pm_parity_lab::DataSplit;
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

const PINNED_CONFIG_SHA256: &str =
    "820f66619a2f0fdf94a934d4c3fd8c2aa7caa6f56d21c855d893798a18db3ad3";
const PINNED_REPORT_SHA256: &str =
    "8e75d81f666469bf9bef0a2d605094e681310cce349cfc5ee815964553a58890";
const PINNED_CONTENT_SHA256: &str =
    "9c846cfe9838ba1c04a3791244a5c127b7b07f12963d24c2bb188cb9bca7ad31";

struct ScratchDir {
    path: PathBuf,
}

impl ScratchDir {
    fn new(label: &str) -> Self {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .expect("system clock")
            .as_nanos();
        let path = std::env::temp_dir().join(format!(
            "pm-parity-delivery-{label}-{}-{nanos}",
            std::process::id()
        ));
        fs::create_dir_all(&path).expect("create scratch dir");
        Self { path }
    }

    fn join(&self, rel: &str) -> PathBuf {
        self.path.join(rel)
    }
}

impl Drop for ScratchDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.path);
    }
}

fn lab_fixture(name: &str) -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("pm-parity-lab")
        .join("tests")
        .join("fixtures")
        .join(name)
}

fn daemon_fixture(name: &str) -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests")
        .join("fixtures")
        .join(name)
}

fn run_pinned_reflection_excerpt() -> pm_parity_daemon::delivery::ProbeDeliveryExcerpt {
    let fixture_path = lab_fixture("reflection_small.v02.json");
    let raw_bytes = read_candidate_bytes(&fixture_path).expect("read reflection_small fixture");
    let spec = load_candidate_file(&fixture_path).expect("parse candidate");
    let report = run_probe_with_source(
        &spec,
        1006,
        DataSplit::Explore,
        &engine_source_sha256(),
        &Deadline::from_secs(30),
    )
    .expect("run pinned probe");
    let report_value = lab_json_to_value(&report);
    build_probe_delivery_excerpt(&raw_bytes, &report_value).expect("build 3-digest excerpt")
}

struct MockPmTransport {
    active_holder: String,
    active_lease_epoch: i64,
    active_work_version: i64,
    stored: BTreeMap<(String, String), (String, DeliveryReceipt)>,
    next_delivery_seq: i64,
    drop_next_response: bool,
    inject_env_failure: Option<(String, String)>,
    submitted_calls: Vec<DeliverySubmission>,
}

impl MockPmTransport {
    fn new(holder: &str, lease_epoch: i64, work_version: i64) -> Self {
        Self {
            active_holder: holder.to_string(),
            active_lease_epoch: lease_epoch,
            active_work_version: work_version,
            stored: BTreeMap::new(),
            next_delivery_seq: 1,
            drop_next_response: false,
            inject_env_failure: None,
            submitted_calls: Vec::new(),
        }
    }

    fn advance_lease(&mut self, new_holder: &str, new_epoch: i64, new_work_version: i64) {
        self.active_holder = new_holder.to_string();
        self.active_lease_epoch = new_epoch;
        self.active_work_version = new_work_version;
    }
}

impl ProjectDeliveryTransport for MockPmTransport {
    fn submit_delivery(
        &mut self,
        submission: &DeliverySubmission,
    ) -> Result<DeliveryReceipt, TransportError> {
        self.submitted_calls.push(submission.clone());

        if let Some((kind, detail)) = self.inject_env_failure.take() {
            return Err(TransportError::EnvironmentFailure { kind, detail });
        }

        let key = (submission.author_id.clone(), submission.request_id.clone());
        if let Some((existing_sha, existing_receipt)) = self.stored.get(&key) {
            if existing_sha == &submission.content_sha256 {
                return Ok(existing_receipt.clone());
            }
            return Err(TransportError::RequestIdConflict(format!(
                "request_id '{}' already bound to different content_sha256",
                submission.request_id
            )));
        }

        if submission.author_id != self.active_holder
            || submission.lease_epoch != self.active_lease_epoch
            || submission.work_version != self.active_work_version
        {
            return Err(TransportError::StaleWorkOrLease(format!(
                "lease ({}, epoch={}, v={}) superseded by ({}, epoch={}, v={})",
                submission.author_id,
                submission.lease_epoch,
                submission.work_version,
                self.active_holder,
                self.active_lease_epoch,
                self.active_work_version
            )));
        }

        let seq = self.next_delivery_seq;
        self.next_delivery_seq += 1;
        let receipt = DeliveryReceipt {
            delivery_id: format!("del-{seq:04}"),
            project_id: submission.project_id.clone(),
            work_id: submission.work_id.clone(),
            work_version: submission.work_version,
            version: seq,
            author_id: submission.author_id.clone(),
            request_id: submission.request_id.clone(),
            content_sha256: submission.content_sha256.clone(),
        };
        self.stored
            .insert(key, (submission.content_sha256.clone(), receipt.clone()));

        if self.drop_next_response {
            self.drop_next_response = false;
            return Err(TransportError::LostResponse(
                "simulated disconnect after PM committed delivery".into(),
            ));
        }

        Ok(receipt)
    }
}

fn default_binding() -> ProjectBinding {
    ProjectBinding {
        project_id: "alpha".to_string(),
        bench_id: BENCH_ID.to_string(),
        manifest_version: BENCH_MANIFEST_VERSION.to_string(),
        authorized: true,
        paused: false,
        allowed_subtree_prefix: "goldbach/minor-arc".to_string(),
        work_kinds: vec!["hypothesis_probe".to_string()],
        delivery_kinds: vec![DEFAULT_DELIVERY_KIND.to_string()],
    }
}

fn default_lease(holder: &str, lease_epoch: i64, work_version: i64) -> WorkLease {
    WorkLease {
        project_id: "alpha".to_string(),
        work_id: "work-725-probe-1".to_string(),
        work_version,
        lease_epoch,
        holder_id: holder.to_string(),
        subtree_path: "goldbach/minor-arc/reflection".to_string(),
    }
}

#[test]
fn b3f60d0e_fixture_parity_probe_barrier_and_three_digests() {
    // 1. Standalone workspace must have zero compile-time pm-service dependency.
    let rust_root = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..");
    for rel in [
        "Cargo.toml",
        "crates/pm-barrier-ledger/Cargo.toml",
        "crates/pm-parity-lab/Cargo.toml",
        "crates/pm-parity-daemon/Cargo.toml",
        "crates/pm-success-miner/Cargo.toml",
    ] {
        let text = fs::read_to_string(rust_root.join(rel)).expect("read Cargo.toml");
        assert!(
            !manifest_has_pm_service_dep(&text),
            "{rel} must not depend on pm-service"
        );
    }

    // 2. Pinned probe fixture matches b3f60d0e / bench-725-report.json byte-for-byte.
    let excerpt = run_pinned_reflection_excerpt();
    assert_eq!(excerpt.upstream_commit, UPSTREAM_PROVENANCE_COMMIT);
    assert_eq!(excerpt.config_sha256, PINNED_CONFIG_SHA256);
    assert_eq!(excerpt.report_sha256, PINNED_REPORT_SHA256);
    assert_eq!(excerpt.content_sha256, PINNED_CONTENT_SHA256);
    assert_eq!(excerpt.samples, vec![1000, 1002, 1004, 1006]);
    assert_eq!(excerpt.rough_control_verdict, "negative_finding");
    assert_eq!(excerpt.proof_status, EVIDENCE_LEVEL_NUMERICAL);
    assert!(excerpt.content.ends_with('\n'));
    assert!(excerpt.content.len() <= MAX_DELIVERY_CONTENT_BYTES);

    // 3. 1-byte tamper of candidate config fails closed with DigestMismatch.
    let fixture_path = lab_fixture("reflection_small.v02.json");
    let mut tampered = read_candidate_bytes(&fixture_path).expect("read bytes");
    tampered[0] ^= 0x20;
    let spec = load_candidate_file(&fixture_path).expect("load spec");
    let report = run_probe_with_source(
        &spec,
        1006,
        DataSplit::Explore,
        &engine_source_sha256(),
        &Deadline::from_secs(30),
    )
    .expect("run probe");
    let err = build_probe_delivery_excerpt(&tampered, &lab_json_to_value(&report)).unwrap_err();
    assert!(
        matches!(err, DeliveryError::DigestMismatch(_)),
        "expected DigestMismatch, got {err:?}"
    );

    // 4. Embedded barrier ledger digest and known FALSE/BARRIER query match b3f60d0e.
    verify_embedded_ledger_digest().expect("embedded barrier ledger verifies");
    let barrier = check_route_barriers(
        &RouteBarrierQuery {
            query: "reflected Mobius Liouville parity".to_string(),
            family_id: Some("parity725-reflection".to_string()),
            parity_class: Some("breaks_reflected_hN".to_string()),
            shift_regime: Some("reflected_all_even_N".to_string()),
            missing_inputs: vec![],
        },
        default_failure_ledger(),
    );
    assert!(barrier.red_flag);
    assert!(barrier
        .barrier_hits
        .iter()
        .any(|hit| hit.id == "F-SN-010" && hit.blocking));
}

#[test]
fn outbox_replay_conflict_revoked_lease_handoff_attribution_no_self_review_and_lean_followup() {
    let dir = ScratchDir::new("outbox");
    let outbox = DeliveryOutbox::new(dir.join("outbox"));
    let excerpt = run_pinned_reflection_excerpt();
    let binding = default_binding();
    let lease_alice = default_lease("Alice", 1, 1);

    let budget = Budget {
        max_calls: 4,
        max_tokens: 10_000,
        max_cost_micros: 1_000_000,
    };
    let reserve = TokenCostUsage {
        tokens: 500,
        cost_micros: 1000,
    };
    let mut ledger = Ledger::default();

    // 1. Authorization, pause, subtree, work_version, and budget fail-closed guards.
    let mut unauth = binding.clone();
    unauth.authorized = false;
    assert!(matches!(
        outbox.stage_submission(
            StageSubmission {
                binding: &unauth,
                lease: &lease_alice,
                expected_work_version: 1,
                request_id: "req-unauth",
                run_id: "run-001",
                delivery_kind: DEFAULT_DELIVERY_KIND,
                excerpt: &excerpt,
            },
            &ledger,
            &budget,
            reserve,
        ),
        Err(DeliveryError::UnauthorizedBinding(_))
    ));

    let mut paused = binding.clone();
    paused.paused = true;
    assert!(matches!(
        outbox.stage_submission(
            StageSubmission {
                binding: &paused,
                lease: &lease_alice,
                expected_work_version: 1,
                request_id: "req-paused",
                run_id: "run-001",
                delivery_kind: DEFAULT_DELIVERY_KIND,
                excerpt: &excerpt,
            },
            &ledger,
            &budget,
            reserve,
        ),
        Err(DeliveryError::BindingPaused(_))
    ));

    let mut escaped = lease_alice.clone();
    escaped.subtree_path = "goldbach/major-arc/other".to_string();
    assert!(matches!(
        outbox.stage_submission(
            StageSubmission {
                binding: &binding,
                lease: &escaped,
                expected_work_version: 1,
                request_id: "req-subtree",
                run_id: "run-001",
                delivery_kind: DEFAULT_DELIVERY_KIND,
                excerpt: &excerpt,
            },
            &ledger,
            &budget,
            reserve,
        ),
        Err(DeliveryError::SubtreeOutOfBounds(_))
    ));

    assert!(matches!(
        outbox.stage_submission(
            StageSubmission {
                binding: &binding,
                lease: &lease_alice,
                expected_work_version: 2,
                request_id: "req-ver",
                run_id: "run-001",
                delivery_kind: DEFAULT_DELIVERY_KIND,
                excerpt: &excerpt,
            },
            &ledger,
            &budget,
            reserve,
        ),
        Err(DeliveryError::WorkVersionMismatch {
            expected: 2,
            actual: 1
        })
    ));

    let tiny_budget = Budget {
        max_calls: 1,
        max_tokens: 10,
        max_cost_micros: 10,
    };
    assert!(matches!(
        outbox.stage_submission(
            StageSubmission {
                binding: &binding,
                lease: &lease_alice,
                expected_work_version: 1,
                request_id: "req-budget",
                run_id: "run-001",
                delivery_kind: DEFAULT_DELIVERY_KIND,
                excerpt: &excerpt,
            },
            &ledger,
            &tiny_budget,
            reserve,
        ),
        Err(DeliveryError::BudgetExhausted(_))
    ));

    // 2. Atomic pre-send persistence + lost response + replay-first reconciliation.
    let staged = outbox
        .stage_submission(
            StageSubmission {
                binding: &binding,
                lease: &lease_alice,
                expected_work_version: 1,
                request_id: "req-alice-1",
                run_id: "run-001",
                delivery_kind: DEFAULT_DELIVERY_KIND,
                excerpt: &excerpt,
            },
            &ledger,
            &budget,
            reserve,
        )
        .expect("stage submission");
    assert_eq!(staged.state, OutboxState::PendingSend);
    assert!(outbox.entry_path("req-alice-1").unwrap().is_file());

    // Staging identical payload under same request_id is idempotent; mutating 1 byte conflicts.
    let restaged = outbox
        .stage_submission(
            StageSubmission {
                binding: &binding,
                lease: &lease_alice,
                expected_work_version: 1,
                request_id: "req-alice-1",
                run_id: "run-001",
                delivery_kind: DEFAULT_DELIVERY_KIND,
                excerpt: &excerpt,
            },
            &ledger,
            &budget,
            reserve,
        )
        .expect("idempotent restage");
    assert_eq!(restaged.request_id, "req-alice-1");

    let mut mutated_excerpt = excerpt.clone();
    mutated_excerpt.content = format!("{} ", mutated_excerpt.content.trim_end());
    mutated_excerpt.content.push('\n');
    mutated_excerpt.content_sha256 = sha256_hex(mutated_excerpt.content.as_bytes());
    assert!(matches!(
        outbox.stage_submission(
            StageSubmission {
                binding: &binding,
                lease: &lease_alice,
                expected_work_version: 1,
                request_id: "req-alice-1",
                run_id: "run-001",
                delivery_kind: DEFAULT_DELIVERY_KIND,
                excerpt: &mutated_excerpt,
            },
            &ledger,
            &budget,
            reserve,
        ),
        Err(DeliveryError::RequestIdConflict(_))
    ));

    let mut transport = MockPmTransport::new("Alice", 1, 1);
    transport.drop_next_response = true;

    let after_drop = outbox
        .submit_or_reconcile("req-alice-1", &mut transport)
        .expect("lost response keeps entry pending reconciliation");
    assert_eq!(after_drop.state, OutboxState::PendingReconciliation);
    assert_eq!(after_drop.request_id, "req-alice-1");
    assert!(after_drop.receipt.is_none());

    // Replay-first reconciliation after restart recovers exact receipt without duplicating delivery.
    let reconciled = outbox
        .submit_or_reconcile("req-alice-1", &mut transport)
        .expect("replay binds immutable receipt");
    assert_eq!(reconciled.state, OutboxState::Accepted);
    let receipt_alice = reconciled.receipt.clone().expect("receipt bound");
    assert_eq!(receipt_alice.delivery_id, "del-0001");
    assert_eq!(receipt_alice.content_sha256, PINNED_CONTENT_SHA256);
    assert_eq!(transport.stored.len(), 1);
    assert!(ledger.record(
        ModelUsageRecord {
            actual_usage: Some(reserve),
            estimated_usage: None,
        },
        &budget,
    ));

    // Remote 409 conflict: transport already has same (author, request_id) with another hash.
    transport.stored.insert(
        ("Alice".to_string(), "req-conflict-remote".to_string()),
        ("f".repeat(64), receipt_alice.clone()),
    );
    outbox
        .stage_submission(
            StageSubmission {
                binding: &binding,
                lease: &lease_alice,
                expected_work_version: 1,
                request_id: "req-conflict-remote",
                run_id: "run-002",
                delivery_kind: DEFAULT_DELIVERY_KIND,
                excerpt: &excerpt,
            },
            &ledger,
            &budget,
            reserve,
        )
        .expect("stage remote conflict probe");
    assert!(matches!(
        outbox.submit_or_reconcile("req-conflict-remote", &mut transport),
        Err(DeliveryError::RequestIdConflict(_))
    ));
    let conflict_entry = outbox.load("req-conflict-remote").expect("load conflict");
    assert_eq!(conflict_entry.state, OutboxState::Conflict);
    // Refuses automatic key rotation on subsequent call.
    assert!(matches!(
        outbox.submit_or_reconcile("req-conflict-remote", &mut transport),
        Err(DeliveryError::RequestIdConflict(_))
    ));

    // 3. Revoked lease + handoff resubmission preserving original run_attribution.
    outbox
        .stage_submission(
            StageSubmission {
                binding: &binding,
                lease: &lease_alice,
                expected_work_version: 1,
                request_id: "req-alice-stale",
                run_id: "run-003",
                delivery_kind: DEFAULT_DELIVERY_KIND,
                excerpt: &excerpt,
            },
            &ledger,
            &budget,
            reserve,
        )
        .expect("stage before lease revocation");
    transport.advance_lease("Bob", 2, 2);
    assert!(matches!(
        outbox.submit_or_reconcile("req-alice-stale", &mut transport),
        Err(DeliveryError::StaleWorkOrLease(_))
    ));
    assert_eq!(
        outbox.load("req-alice-stale").unwrap().state,
        OutboxState::StaleLease
    );

    let lease_bob = default_lease("Bob", 2, 2);
    let handed = outbox
        .prepare_handoff_resubmission(
            "req-alice-stale",
            "req-bob-handoff-2",
            &binding,
            &lease_bob,
            2,
            &ledger,
            &budget,
            reserve,
        )
        .expect("prepare handoff resubmission");
    assert_eq!(handed.author_id, "Bob");
    assert_eq!(handed.run_attribution.original_author_id, "Alice");
    assert_eq!(handed.run_attribution.original_run_id, "run-003");
    assert_eq!(handed.run_attribution.report_sha256, PINNED_REPORT_SHA256);

    let bob_done = outbox
        .submit_or_reconcile("req-bob-handoff-2", &mut transport)
        .expect("new holder submits under new request_id");
    assert_eq!(bob_done.state, OutboxState::Accepted);
    let receipt_bob = bob_done.receipt.clone().expect("bob receipt");
    assert_eq!(receipt_bob.author_id, "Bob");
    assert_eq!(bob_done.run_attribution.original_author_id, "Alice");

    // Stale holder Alice still cannot overwrite Bob's accepted result.
    assert!(matches!(
        outbox.submit_or_reconcile("req-alice-stale", &mut transport),
        Err(DeliveryError::StaleWorkOrLease(_))
    ));

    // 4. Event attribution & no self-review (neither submitter Bob nor original author Alice).
    assert!(matches!(
        record_review_decision(
            &receipt_bob,
            &bob_done.run_attribution,
            "Bob",
            ReviewDecision::Accept,
            "self review",
        ),
        Err(DeliveryError::SelfReviewForbidden(_))
    ));
    assert!(matches!(
        record_review_decision(
            &receipt_bob,
            &bob_done.run_attribution,
            "Alice",
            ReviewDecision::Accept,
            "original author review",
        ),
        Err(DeliveryError::SelfReviewForbidden(_))
    ));
    let review = record_review_decision(
        &receipt_bob,
        &bob_done.run_attribution,
        "Plan",
        ReviewDecision::Accept,
        "verified 3 digests and negative control",
    )
    .expect("independent reviewer succeeds");
    assert_eq!(review.reviewer_id, "Plan");
    assert_eq!(review.author_id, "Bob");
    assert_eq!(review.run_attribution.original_author_id, "Alice");
    assert!(!review.auto_promoted);

    // 5. Environment failure preserves diagnostic and never becomes negative_finding.
    outbox
        .stage_submission(
            StageSubmission {
                binding: &binding,
                lease: &lease_bob,
                expected_work_version: 2,
                request_id: "req-bob-env-fail",
                run_id: "run-004",
                delivery_kind: DEFAULT_DELIVERY_KIND,
                excerpt: &excerpt,
            },
            &ledger,
            &budget,
            reserve,
        )
        .expect("stage env failure probe");
    transport.inject_env_failure = Some((
        "resource_limit".to_string(),
        "cgroup memory limit exceeded during probe upload".to_string(),
    ));
    let env_entry = outbox
        .submit_or_reconcile("req-bob-env-fail", &mut transport)
        .expect("environment failure persisted as diagnostic");
    assert_eq!(env_entry.state, OutboxState::EnvironmentDiagnostic);
    let diag = env_entry.diagnostic.expect("diagnostic present");
    assert_eq!(diag.verdict, "environment_failure");
    assert_ne!(diag.verdict, "negative_finding");
    assert!(!diag.is_mathematical_refutation);

    // 6. Same-project Lean follow-up work keeps numerical/unverified; cross-project blocked.
    let followup = build_lean_followup_work_request(
        "alpha",
        &receipt_bob,
        &excerpt,
        "decomposition",
        "Formalize reflection parity obstruction from del-0002",
    )
    .expect("same-project Lean follow-up");
    assert_eq!(followup.project_id, "alpha");
    assert_eq!(followup.target_bench_id, "lean4-proof");
    assert_eq!(followup.source_delivery_id, receipt_bob.delivery_id);
    assert_eq!(followup.source_content_sha256, PINNED_CONTENT_SHA256);
    assert_eq!(followup.source_evidence_level, EVIDENCE_LEVEL_NUMERICAL);
    assert_eq!(followup.verification_status, "unverified");
    assert!(!followup.auto_promote_to_formal);

    assert!(matches!(
        build_lean_followup_work_request(
            "beta",
            &receipt_bob,
            &excerpt,
            "decomposition",
            "Cross-project leak attempt",
        ),
        Err(DeliveryError::CrossProjectReferenceForbidden { .. })
    ));
}

fn two_subtask_campaign_spec(dir: &ScratchDir, campaign_id: &str) -> PathBuf {
    let dual_fixture = lab_fixture("lichtman_2612_01398v1.json")
        .display()
        .to_string();
    let probe_fixture = daemon_fixture("probe_reflection_small.v02.json")
        .display()
        .to_string();
    let spec = json!({
        "schema_version": 1,
        "campaign_id": campaign_id,
        "candidate_budget": 10,
        "tasks": [{
            "task_id": "task-crash",
            "title": "finite parallelogram identity crash recovery test",
            "family_id": "parity725-crash-recovery",
            "candidate_id": "parity725-crash-recovery-candidate",
            "parity_class": "breaks_reflected_hN",
            "shift_regime": "reflected_all_even_N",
            "representation_kind": "dirichlet_conv",
            "target_problem": "finite combinatorial parallelogram identity on a rectangular grid",
            "route_description": "finite combinatorial parallelogram identity on a rectangular grid",
            "missing_inputs": [{
                "text": "Classical Finset cardinality lemma",
                "tier": "R0_classical_established",
                "isolated": false,
            }],
            "subtasks": [
                {
                    "subtask_id": "dual-first",
                    "kind": "dual_rep",
                    "fixture_path": dual_fixture,
                    "target_domain": "FunctionFieldLargeShift",
                    "candidate_cost": 1,
                },
                {
                    "subtask_id": "probe-second",
                    "kind": "probe",
                    "candidate_path": probe_fixture,
                    "max_n": 10006,
                    "timeout_secs": 120,
                    "candidate_cost": 2,
                },
            ],
        }],
    });
    let path = dir.join("campaign.json");
    fs::write(&path, serde_json::to_vec_pretty(&spec).unwrap()).expect("write spec");
    path
}

fn read_events(state: &Path) -> Vec<Value> {
    fs::read_to_string(state.join("campaign_events.jsonl"))
        .expect("read events")
        .lines()
        .filter(|line| !line.trim().is_empty())
        .map(|line| serde_json::from_str::<Value>(line).expect("valid JSONL line"))
        .collect()
}

/// Rewind a completed 2-subtask state directory back to the exact point where
/// `dual-first` is durably checkpointed (`completed`) and `probe-second` is
/// still `pending`.
fn rewind_to_after_first_subtask(state: &Path) -> (String, Vec<Value>) {
    let layout = StateLayout::new(state);
    let mut payload = layout.load_checkpoint().expect("load checkpoint");
    payload.status = STATUS_IN_PROGRESS.to_string();
    payload.stop_reason = None;
    let task = &mut payload.tasks[0];
    task.state = STATUS_IN_PROGRESS.to_string();
    task.request_rel_path = None;
    task.task_summary_rel_path = None;
    task.config_sha256 = None;
    task.source_sha256 = None;
    task.report_sha256 = None;
    task.completed_at_unix_ms = None;

    let second = task.subtask_mut("probe-second").expect("second subtask");
    second.state = STATUS_PENDING.to_string();
    second.result_rel_path = None;
    second.result_sha256 = None;
    second.summary = None;
    second.elapsed_ms = 0;
    second.error = None;
    second.completed_at_unix_ms = None;

    payload.refresh_counters();
    layout
        .persist_checkpoint(&payload)
        .expect("persist rewound checkpoint");

    for rel in [
        "tasks/task-crash/probe-second.json",
        "tasks/task-crash/evidence.json",
        "tasks/task-crash/task_summary.json",
        "requests/parity725-crash-recovery-candidate.json",
    ] {
        let p = state.join(rel);
        if p.exists() {
            fs::remove_file(p).expect("remove post-crash artifact");
        }
    }

    let first_sha = sha256_hex(
        &fs::read(state.join("tasks/task-crash/dual-first.json")).expect("read first result"),
    );
    let events = read_events(state);
    (first_sha, events)
}

#[test]
fn crash_point_1_checkpoint_persisted_before_completion_event_compensates_once() {
    let dir = ScratchDir::new("crash-pt1");
    let state = dir.join("state");
    let spec = two_subtask_campaign_spec(&dir, "crash-point-1");

    run_campaign(
        &spec,
        &state,
        &RunOptions {
            max_seconds: 120,
            max_memory_mb: 4096,
        },
    )
    .expect("initial run succeeds");

    let (first_sha_before, all_events) = rewind_to_after_first_subtask(&state);

    // Truncate campaign_events.jsonl RIGHT BEFORE `subtask_completed` for `dual-first`
    // and append a torn trailing JSON fragment (no newline) to simulate a crash mid-append.
    let mut prefix = String::new();
    for ev in &all_events {
        if ev["event"] == "subtask_completed" && ev["subtask_id"] == "dual-first" {
            break;
        }
        prefix.push_str(&serde_json::to_string(ev).unwrap());
        prefix.push('\n');
    }
    prefix.push_str("{\"event\":\"subtask_completed\",\"subtask_id\":\"dual-fi");
    fs::write(state.join("campaign_events.jsonl"), prefix.as_bytes())
        .expect("write crash-point-1 event log");

    // Resume #1: repairs torn tail, emits ONE compensated subtask_completed for dual-first,
    // skips recomputing dual-first, and finishes probe-second cleanly.
    let resumed1 = resume_campaign(&state).expect("resume after crash point 1");
    assert_eq!(resumed1.status, "completed");
    assert_eq!(resumed1.subtasks_completed, 2);
    assert_eq!(resumed1.candidate_cost_spent, 3);
    assert_eq!(resumed1.promotion_requests, 1);
    assert_eq!(resumed1.promoted, 0);

    let first_sha_after = sha256_hex(
        &fs::read(state.join("tasks/task-crash/dual-first.json")).expect("read first result"),
    );
    assert_eq!(first_sha_before, first_sha_after);

    let events1 = read_events(&state);
    assert!(events1
        .iter()
        .any(|e| e["event"] == "event_log_tail_repaired"));
    let first_completions: Vec<&Value> = events1
        .iter()
        .filter(|e| e["event"] == "subtask_completed" && e["subtask_id"] == "dual-first")
        .collect();
    assert_eq!(
        first_completions.len(),
        1,
        "must emit exactly one compensated completion event"
    );
    assert_eq!(first_completions[0]["compensated"], true);
    assert_eq!(
        first_completions[0]["compensation_reason"],
        "checkpoint_persisted_before_event_append"
    );
    assert_eq!(first_completions[0]["recomputed"], false);
    assert_eq!(first_completions[0]["result_sha256"], first_sha_before);
    assert!(events1.iter().any(|e| {
        e["event"] == "subtask_resumed_skip"
            && e["subtask_id"] == "dual-first"
            && e["recomputed"] == false
    }));

    // Resume #2: strictly idempotent — zero extra compensated events or budget debits.
    let resumed2 = resume_campaign(&state).expect("second resume is idempotent");
    assert_eq!(resumed2.status, "completed");
    assert_eq!(resumed2.candidate_cost_spent, 3);
    let events2 = read_events(&state);
    let first_completions_after_second = events2
        .iter()
        .filter(|e| e["event"] == "subtask_completed" && e["subtask_id"] == "dual-first")
        .count();
    assert_eq!(
        first_completions_after_second, 1,
        "repeated resume must never duplicate compensated completion events"
    );
}

#[test]
fn crash_point_2_mid_next_subtask_resumes_without_recompute_or_double_charge() {
    let dir = ScratchDir::new("crash-pt2");
    let state = dir.join("state");
    let spec = two_subtask_campaign_spec(&dir, "crash-point-2");

    run_campaign(
        &spec,
        &state,
        &RunOptions {
            max_seconds: 120,
            max_memory_mb: 4096,
        },
    )
    .expect("initial run succeeds");

    let (first_sha_before, all_events) = rewind_to_after_first_subtask(&state);

    // Keep events THROUGH `subtask_start` of `probe-second` (so `dual-first`'s
    // `subtask_completed` IS present, while `probe-second` crashed mid-run).
    let mut prefix = String::new();
    for ev in &all_events {
        prefix.push_str(&serde_json::to_string(ev).unwrap());
        prefix.push('\n');
        if ev["event"] == "subtask_start" && ev["subtask_id"] == "probe-second" {
            break;
        }
    }
    fs::write(state.join("campaign_events.jsonl"), prefix.as_bytes())
        .expect("write crash-point-2 event log");

    let resumed = resume_campaign(&state).expect("resume after mid-subtask crash");
    assert_eq!(resumed.status, "completed");
    assert_eq!(resumed.subtasks_completed, 2);
    assert_eq!(resumed.candidate_cost_spent, 3);
    assert_eq!(resumed.promotion_requests, 1);
    assert_eq!(resumed.promoted, 0);

    let first_sha_after = sha256_hex(
        &fs::read(state.join("tasks/task-crash/dual-first.json")).expect("read first result"),
    );
    assert_eq!(first_sha_before, first_sha_after);

    let events = read_events(&state);
    let first_completions: Vec<&Value> = events
        .iter()
        .filter(|e| e["event"] == "subtask_completed" && e["subtask_id"] == "dual-first")
        .collect();
    assert_eq!(
        first_completions.len(),
        1,
        "already-logged subtask_completed must not be duplicated"
    );
    assert!(
        first_completions[0].get("compensated").is_none(),
        "no compensation needed when completion event was already persisted"
    );

    let second_completions = events
        .iter()
        .filter(|e| e["event"] == "subtask_completed" && e["subtask_id"] == "probe-second")
        .count();
    assert_eq!(second_completions, 1);
    assert!(events
        .iter()
        .any(|e| e["event"] == "resume_started" && e["compensated_events"] == 0));

    // Verify hashes.txt matches every artifact on disk.
    let hashes_text = fs::read_to_string(state.join("hashes.txt")).expect("read hashes.txt");
    for line in hashes_text.lines() {
        let (digest, rel) = line.split_once("  ").expect("hash line");
        let actual = sha256_hex(&fs::read(state.join(rel)).expect("artifact exists"));
        assert_eq!(digest, actual, "hash mismatch for {rel}");
    }
}

#[test]
fn hardening_report_digest_tamper_handoff_guards_outbox_invariants_and_multibyte_utf8_tail() {
    // 1. Tampering raw_report fields without recomputing report_sha256 fails closed.
    let fixture_path = lab_fixture("reflection_small.v02.json");
    let raw_bytes = read_candidate_bytes(&fixture_path).unwrap();
    let spec = load_candidate_file(&fixture_path).unwrap();
    let report = run_probe_with_source(
        &spec,
        1006,
        DataSplit::Explore,
        &engine_source_sha256(),
        &Deadline::from_secs(30),
    )
    .unwrap();
    let mut tampered_report = lab_json_to_value(&report);
    tampered_report["rough_control_verdict"] = json!("positive_finding");
    assert!(matches!(
        build_probe_delivery_excerpt(&raw_bytes, &tampered_report),
        Err(DeliveryError::DigestMismatch(_))
    ));

    // 2. prepare_handoff_resubmission rejects non-StaleLease states and work_version regression.
    let dir = ScratchDir::new("harden-725");
    let outbox = DeliveryOutbox::new(dir.join("outbox"));
    let excerpt = run_pinned_reflection_excerpt();
    let binding = default_binding();
    let lease_v2 = default_lease("Alice", 2, 2);
    let budget = Budget {
        max_calls: 10,
        max_tokens: 10_000,
        max_cost_micros: 1_000_000,
    };
    let reserve = TokenCostUsage {
        tokens: 100,
        cost_micros: 100,
    };
    let ledger = Ledger::default();

    // Windows reserved device name rejected.
    assert!(matches!(
        outbox.stage_submission(
            StageSubmission {
                binding: &binding,
                lease: &lease_v2,
                expected_work_version: 2,
                request_id: "CON",
                run_id: "run-1",
                delivery_kind: DEFAULT_DELIVERY_KIND,
                excerpt: &excerpt,
            },
            &ledger,
            &budget,
            reserve,
        ),
        Err(DeliveryError::InvalidInput(_))
    ));

    outbox
        .stage_submission(
            StageSubmission {
                binding: &binding,
                lease: &lease_v2,
                expected_work_version: 2,
                request_id: "req-v2",
                run_id: "run-1",
                delivery_kind: DEFAULT_DELIVERY_KIND,
                excerpt: &excerpt,
            },
            &ledger,
            &budget,
            reserve,
        )
        .unwrap();
    // PendingSend cannot be handed off before lease revocation.
    assert!(matches!(
        outbox.prepare_handoff_resubmission(
            "req-v2",
            "req-v2-handoff",
            &binding,
            &default_lease("Bob", 3, 2),
            2,
            &ledger,
            &budget,
            reserve,
        ),
        Err(DeliveryError::StaleWorkOrLease(_))
    ));

    // Revoke lease so entry enters StaleLease, then reject work_version regression (2 -> 1).
    let mut transport = MockPmTransport::new("Bob", 3, 2);
    assert!(matches!(
        outbox.submit_or_reconcile("req-v2", &mut transport),
        Err(DeliveryError::StaleWorkOrLease(_))
    ));
    assert!(matches!(
        outbox.prepare_handoff_resubmission(
            "req-v2",
            "req-v2-regress",
            &binding,
            &default_lease("Bob", 3, 1),
            1,
            &ledger,
            &budget,
            reserve,
        ),
        Err(DeliveryError::StaleWorkOrLease(_))
    ));

    // 3. Tampered outbox JSON (upgraded evidence_level) fails load().
    let path = outbox.entry_path("req-v2").unwrap();
    let mut on_disk: Value = serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
    on_disk["evidence_level"] = json!("formal");
    fs::write(&path, serde_json::to_vec_pretty(&on_disk).unwrap()).unwrap();
    assert!(matches!(
        outbox.load("req-v2"),
        Err(DeliveryError::EvidenceUpgradeForbidden(_))
    ));

    // 4. Torn multi-byte UTF-8 trailing line in campaign_events.jsonl is cleanly repaired.
    let ev_dir = ScratchDir::new("utf8-tail");
    let layout = StateLayout::new(&ev_dir.path);
    let mut raw_events = b"{\"event\":\"campaign_started\",\"ok\":true}\n{\"note\":\"".to_vec();
    raw_events.extend_from_slice(&[0xE4, 0xB8]); // Truncated 3-byte UTF-8 sequence.
    fs::write(layout.events(), &raw_events).unwrap();
    let (repaired_events, repaired) =
        pm_parity_daemon::state::read_and_repair_events(&layout).expect("repair torn UTF-8 tail");
    assert!(repaired);
    assert_eq!(repaired_events.len(), 1);
    assert_eq!(repaired_events[0]["event"], "campaign_started");

    // 5. manifest_has_pm_service_dep catches renamed & table-form dependencies.
    assert!(manifest_has_pm_service_dep(
        "srv = { package = \"pm-service\", path = \"../pm-service\" }"
    ));
    assert!(manifest_has_pm_service_dep("[dependencies.pm-service]\npath = \"../pm-service\""));
}

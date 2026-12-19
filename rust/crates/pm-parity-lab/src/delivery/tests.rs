use super::*;
use std::path::PathBuf;
use std::time::{SystemTime, UNIX_EPOCH};

struct Temp(PathBuf);
impl Temp {
    fn new() -> Self {
        let id = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let path = std::env::temp_dir().join(format!("lab-{}-{id}", std::process::id()));
        fs::create_dir(&path).unwrap();
        Self(path)
    }

    fn only_run(&self) -> PathBuf {
        let mut dirs = fs::read_dir(&self.0)
            .unwrap()
            .filter(|entry| entry.as_ref().unwrap().file_name() != ".requests");
        let dir = dirs.next().unwrap().unwrap().path();
        assert!(dirs.next().is_none());
        dir
    }
}
impl Drop for Temp {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn inputs() -> (Json, Json) {
    (
        Json::parse(include_str!("../../../../../examples/work.json")).unwrap(),
        Json::parse(include_str!("../../../../../examples/claim.json")).unwrap(),
    )
}

fn cannot_run(_: &CandidateSpec) -> LabResult<Json> {
    panic!("duplicate or unsupported probe execution")
}

fn probe(spec: &CandidateSpec) -> LabResult<Json> {
    run_probe(
        spec,
        MAX_N,
        DataSplit::Explore,
        &Deadline::from_secs(TIMEOUT),
    )
}

#[test]
fn locked_work_keeps_negative_result_and_replays_without_spending_again() {
    let (work, claim) = inputs();
    let root = Temp::new();
    let first = prepare(&work, &claim, "r1", &root.0, probe).unwrap();
    let dir = root.only_run();
    let intent = read_json(&dir.join("intent.json")).unwrap();
    assert_eq!(encode(&intent), first);
    assert_eq!(intent.get("evidence_level"), Some(&string("numerical")));
    let content = intent.get("content").unwrap().as_str().unwrap();
    assert!(content.ends_with('\n'));
    assert!(content.contains("negative_finding") && content.contains("missing_inputs"));
    let digest = sha256_hex(content.as_bytes());
    assert_eq!(
        digest,
        "9c846cfe9838ba1c04a3791244a5c127b7b07f12963d24c2bb188cb9bca7ad31"
    );
    let checkpoint = read_json(&dir.join("checkpoint.json")).unwrap();
    assert_eq!(checkpoint.get("content_sha256"), Some(&string(&digest)));
    assert_eq!(checkpoint.get("report_sha256"), Some(&string(REPORT_PIN)));
    assert_eq!(checkpoint.get("runs_used"), Some(&Json::Int(1)));
    for _ in 0..2 {
        assert_eq!(
            prepare(&work, &claim, "r1", &root.0, cannot_run).unwrap(),
            first
        );
    }
    assert!(prepare(&work, &claim, "r2", &root.0, cannot_run).is_err());
    let mut next = work.clone();
    let mut next_claim = claim.clone();
    next.set("lease_epoch", Json::Int(2));
    next_claim.set("lease_epoch", Json::Int(2));
    assert!(prepare(&next, &next_claim, "r1", &root.0, cannot_run).is_err());
    assert_eq!(fs::read_to_string(dir.join("intent.json")).unwrap(), first);
}

#[test]
fn checks_every_archived_artifact_and_refuses_incomplete_runs() {
    let (work, claim) = inputs();
    let root = Temp::new();
    prepare(&work, &claim, "r1", &root.0, probe).unwrap();
    let dir = root.only_run();
    for name in [
        "input.json",
        "candidate.json",
        "report.json",
        "excerpt.json",
        "checkpoint.json",
        "intent.json",
    ] {
        let path = dir.join(name);
        let original = fs::read(&path).unwrap();
        let mut changed = original.clone();
        changed.pop();
        fs::write(&path, changed).unwrap();
        assert!(
            prepare(&work, &claim, "r1", &root.0, cannot_run).is_err(),
            "{name}"
        );
        fs::write(&path, original).unwrap();
    }
    let path = dir.join("report.json");
    let changed = fs::read_to_string(&path)
        .unwrap()
        .replace("negative_finding", "positive_finding");
    fs::write(path, changed).unwrap();
    let error = prepare(&work, &claim, "r1", &root.0, cannot_run).unwrap_err();
    assert!(error.to_string().contains("report_sha256"));
}

#[test]
fn rejects_wrong_claim_manifest_and_config_before_reserving_budget() {
    let (work, claim) = inputs();
    let root = Temp::new();
    for (key, bad) in [
        ("project_id", string("beta")),
        ("work_id", string("another")),
        ("holder_id", string("Ada")),
        ("work_version", Json::Int(2)),
        ("lease_epoch", Json::Int(2)),
        ("expires_at", Json::Null),
    ] {
        let mut other = claim.clone();
        other.set(key, bad);
        assert!(prepare(&work, &other, "r1", &root.0, cannot_run).is_err());
    }
    for (key, bad) in [
        ("manifest", string("replacement")),
        ("status", string("OPEN")),
        ("kind", string("theorem_node")),
    ] {
        let mut other = work.clone();
        other.set(key, bad);
        assert!(prepare(&other, &claim, "r1", &root.0, cannot_run).is_err());
    }
    for (key, bad) in [
        ("max_n", Json::Int(1008)),
        ("split", string("holdout")),
        ("config_sha256", string(&"0".repeat(64))),
    ] {
        let mut other = work.clone();
        let mut spec = other.get("spec").unwrap().clone();
        spec.set(key, bad);
        other.set("spec", spec);
        assert!(prepare(&other, &claim, "r1", &root.0, cannot_run).is_err());
    }
    assert_eq!(fs::read_dir(&root.0).unwrap().count(), 0);
}

#[test]
fn timeout_is_diagnostic_only_and_cannot_turn_into_a_finding() {
    let (work, claim) = inputs();
    let root = Temp::new();
    let err = prepare(&work, &claim, "r1", &root.0, |spec| {
        run_probe(spec, MAX_N, DataSplit::Explore, &Deadline::from_secs(0))
    })
    .unwrap_err();
    assert!(matches!(err, LabError::Timeout(_)));
    let dir = root.only_run();
    let failure = read_json(&dir.join("failure.json")).unwrap();
    assert_eq!(failure.get("status"), Some(&string("environment_failure")));
    assert_eq!(failure.get("diagnostic"), Some(&string(&err.to_string())));
    assert!(prepare(&work, &claim, "r1", &root.0, cannot_run).is_err());
    assert!(!dir.join("report.json").exists());
    assert!(!dir.join("intent.json").exists());
}

#[test]
fn competing_caller_never_executes_a_second_probe() {
    let (work, claim) = inputs();
    let root = Temp::new();
    let first = prepare(&work, &claim, "r1", &root.0, |spec| {
        assert!(prepare(&work, &claim, "r1", &root.0, cannot_run).is_err());
        probe(spec)
    })
    .unwrap();
    assert_eq!(
        first,
        prepare(&work, &claim, "r1", &root.0, cannot_run).unwrap()
    );
}

fn revision(version: i64, holder: &str) -> (Json, Json) {
    let (mut work, mut claim) = inputs();
    for input in [&mut work, &mut claim] {
        input.set("work_version", Json::Int(version));
        input.set("lease_epoch", Json::Int(version));
        input.set("holder_id", string(holder));
    }
    (work, claim)
}

#[test]
fn request_conflict_preserves_revision_budget_and_is_scoped_to_author() {
    let root = Temp::new();
    let (work, claim) = inputs();
    let first = prepare(&work, &claim, "r1", &root.0, probe).unwrap();
    let (second, second_claim) = revision(2, "Author");
    let err = prepare(&second, &second_claim, "r1", &root.0, cannot_run).unwrap_err();
    assert!(err.to_string().contains("request_id"));
    root.only_run();
    let revised = prepare(&second, &second_claim, "r2", &root.0, probe).unwrap();
    assert_eq!(
        prepare(&second, &second_claim, "r2", &root.0, cannot_run).unwrap(),
        revised
    );
    assert_eq!(
        prepare(&work, &claim, "r1", &root.0, cannot_run).unwrap(),
        first
    );

    let (third, third_claim) = revision(3, "Ada");
    prepare(&third, &third_claim, "r1", &root.0, probe).unwrap();
}

#[test]
fn legacy_intent_is_indexed_once_and_replayed_byte_for_byte() {
    let root = Temp::new();
    let (work, claim) = inputs();
    let first = prepare(&work, &claim, "r1", &root.0, probe).unwrap();
    let path = root.only_run().join("input.json");
    let mut input = read_json(&path).unwrap();
    input.set("runner_sha256", string(LEGACY_RUNNER));
    let legacy = encode(&input);
    fs::write(&path, &legacy).unwrap();
    fs::remove_dir_all(root.0.join(".requests")).unwrap();

    let (next, next_claim) = revision(i64::MAX, "Author");
    assert!(prepare(&next, &next_claim, "r1", &root.0, cannot_run).is_err());
    assert_eq!(
        prepare(&work, &claim, "r1", &root.0, cannot_run).unwrap(),
        first
    );
    assert_eq!(fs::read_to_string(&path).unwrap(), legacy);
    // A new reservation consults the index without rereading unrelated files.
    fs::write(&path, "damaged").unwrap();
    assert!(prepare(&work, &claim, "r1", &root.0, cannot_run).is_err());
    prepare(&next, &next_claim, "r2", &root.0, probe).unwrap();
}

#[test]
fn simultaneous_revisions_can_only_reserve_one_budget_for_a_request() {
    use std::sync::Barrier;
    let root = Temp::new();
    let start = Barrier::new(2);
    let run = |version| {
        let (work, claim) = revision(version, "Author");
        start.wait();
        prepare(&work, &claim, "shared", &root.0, probe)
    };
    let (first, second) = std::thread::scope(|scope| {
        let a = scope.spawn(|| run(1));
        let b = scope.spawn(|| run(2));
        (a.join().unwrap(), b.join().unwrap())
    });
    assert_ne!(first.is_ok(), second.is_ok());
    root.only_run();
    let (loser, claim) = revision(if first.is_err() { 1 } else { 2 }, "Author");
    prepare(&loser, &claim, "new", &root.0, probe).unwrap();
}

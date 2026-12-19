//! Prepare an offline, immutable numerical delivery for the pinned #886 experiment.
//! The Host owns the lease and computes its own digest of the submitted content.

use pm_parity_lab::calibration::validate_split_config;
use pm_parity_lab::json::Json;
use pm_parity_lab::probes::{load_candidate_bytes, run_probe, CandidateSpec};
use pm_parity_lab::provenance::{engine_source_sha256, report_sha256};
use pm_parity_lab::sha256::{normalize_crlf, sha256_hex};
use pm_parity_lab::sieve::Deadline;
use pm_parity_lab::{DataSplit, LabError, LabResult};
use std::fs::{self, File};
use std::io::{ErrorKind, Write};
use std::path::{Path, PathBuf};

const MANIFEST: &str = include_str!("../../../../bench.json");
const CONFIG: &[u8] = include_bytes!("../tests/fixtures/reflection_small.v02.json");
const BASELINE: &str = "86e38ff78014d2fa58d3cff36f1db1d92acf30df";
// 7e0e11a wrote the same artifacts before request indexing was introduced.
const LEGACY_RUNNER: &str = "6ad5510c177f5f5b71945dd6776aa68c114e305b9bef071e21a02bb9eca77fb6";
const MAX_N: u32 = 1006;
const TIMEOUT: u64 = 10;
const REPORT_PIN: &str = "8e75d81f666469bf9bef0a2d605094e681310cce349cfc5ee815964553a58890";

fn string(s: &str) -> Json {
    Json::String(s.to_owned())
}

fn encode(v: &Json) -> String {
    v.to_pretty_sorted_string() + "\n"
}

fn require(ok: bool, message: &str) -> LabResult<()> {
    if ok {
        Ok(())
    } else {
        Err(LabError::Invalid(message.into()))
    }
}

fn field<'a>(v: &'a Json, key: &str) -> LabResult<&'a Json> {
    v.get(key)
        .ok_or_else(|| LabError::Invalid(format!("missing {key}")))
}

fn read_json(path: &Path) -> LabResult<Json> {
    let text = fs::read_to_string(path)?;
    Json::parse(&text).map_err(LabError::Invalid)
}

fn id(s: &str) -> bool {
    (1..=128).contains(&s.len())
        && !matches!(s, "." | "..")
        && s.bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"-_:.".contains(&c))
}

// Compare only the locked manifest, not the project's current binding. A valid lease
// can still deliver after an upgrade or pause. Never use an ID as a path component.
fn freeze(work: &Json, claim: &Json, request: &str, config: &str) -> LabResult<Json> {
    require(id(request), "invalid request_id")?;
    require(
        field(work, "status")? == &string("LEASED"),
        "work is not leased",
    )?;
    require(
        field(work, "kind")? == &string("hypothesis_probe"),
        "wrong work kind",
    )?;
    let manifest = Json::parse(MANIFEST).map_err(LabError::Invalid)?;
    require(
        encode(field(work, "manifest")?) == encode(&manifest)
            && field(work, "bench_id")? == field(&manifest, "bench_id")?
            && field(work, "manifest_version")? == field(&manifest, "version")?,
        "locked bench manifest mismatch",
    )?;
    let spec = field(work, "spec")?;
    let expected = Json::object(vec![
        ("max_n", Json::Int(MAX_N.into())),
        ("split", string("explore")),
        ("config_sha256", string(config)),
    ]);
    require(
        encode(spec) == encode(&expected),
        "unsupported spec or config_sha256 mismatch",
    )?;
    let mut lease = Json::object(vec![]);
    for key in [
        "project_id",
        "work_id",
        "bench_id",
        "manifest_version",
        "work_version",
        "lease_epoch",
        "holder_id",
        "expires_at",
    ] {
        let value = field(work, key)?;
        let valid = match key {
            "work_version" | "lease_epoch" => matches!(value, Json::Int(n) if *n > 0),
            "expires_at" => value.as_str().is_some_and(|v| !v.is_empty()),
            _ => value.as_str().is_some_and(id),
        };
        require(
            valid && field(claim, key)? == value,
            &format!("claim mismatch: {key}"),
        )?;
        lease.set(key, value.clone());
    }
    Ok(Json::object(vec![
        ("schema_version", Json::Int(1)),
        ("claim", lease),
        ("request_id", string(request)),
        ("manifest", manifest),
        ("spec", spec.clone()),
        ("source", work.get("source").cloned().unwrap_or(Json::Null)),
        ("bench_baseline", string(BASELINE)),
        ("engine_sha256", string(&engine_source_sha256())),
        (
            "runner_sha256",
            string(&sha256_hex(include_bytes!("delivery.rs"))),
        ),
        (
            "budget",
            Json::object(vec![
                ("max_runs", Json::Int(1)),
                ("timeout_secs", Json::Int(TIMEOUT as i64)),
            ]),
        ),
    ]))
}

fn excerpt(report: &Json, config: &str) -> LabResult<String> {
    let digest = report_sha256(report)?;
    require(
        digest == REPORT_PIN && field(report, "report_sha256")? == &string(&digest),
        "report_sha256 mismatch",
    )?;
    require(
        field(report, "config_sha256")? == &string(config)
            && field(report, "source_sha256")? == &string(&engine_source_sha256())
            && field(report, "proof_status")? == &string("numerical")
            && field(report, "split")? == &string("explore"),
        "report provenance mismatch",
    )?;
    let rows = field(report, "rows")?
        .as_array()
        .ok_or_else(|| LabError::Invalid("missing rows".into()))?;
    let samples = rows
        .iter()
        .map(|r| field(r, "N").cloned())
        .collect::<LabResult<Vec<_>>>()?;
    let mut out = Json::object(vec![("samples", Json::Array(samples))]);
    for key in [
        "candidate_id",
        "config_sha256",
        "source_sha256",
        "split",
        "control_precondition_match",
        "rough_control_verdict",
        "proof_status",
        "deduction",
        "missing_inputs",
        "report_sha256",
    ] {
        out.set(key, field(report, key)?.clone());
    }
    let content = encode(&out);
    require(content.len() <= 64 * 1024, "excerpt exceeds 64 KiB")?;
    Ok(content)
}

// The directory has exactly one writer. Sync a complete file before exposing it.
// A reader of an interrupted run must stop rather than spend its reservation twice.
fn save(dir: &Path, name: &str, bytes: &[u8]) -> LabResult<()> {
    let tmp = dir.join(format!(".{name}.part"));
    let mut file = File::create_new(&tmp)?;
    file.write_all(bytes)?;
    file.sync_all()?;
    fs::rename(tmp, dir.join(name))?;
    #[cfg(unix)]
    File::open(dir)?.sync_all()?;
    Ok(())
}

fn artifact(dir: &Path, name: &str, bytes: &[u8], replay: bool) -> LabResult<()> {
    if replay {
        let data = fs::read(dir.join(name))
            .map_err(|e| LabError::Io(format!("incomplete run: {name}: {e}")))?;
        require(data == bytes, &format!("run conflict or changed {name}"))
    } else {
        save(dir, name, bytes)
    }
}

// Unlike a probe budget, the Host's request identity spans work versions.
fn request_path(index: &Path, input: &Json) -> LabResult<PathBuf> {
    let claim = field(input, "claim")?;
    let key = Json::Array(vec![
        field(claim, "project_id")?.clone(),
        field(claim, "work_id")?.clone(),
        field(claim, "holder_id")?.clone(),
        field(input, "request_id")?.clone(),
    ]);
    Ok(index.join(sha256_hex(key.to_compact_string().as_bytes())))
}

// Upgrade an existing state directory once. Iterate actual archives, never
// 1..work_version. Concurrent initializers add the same markers idempotently.
fn request_index(root: &Path) -> LabResult<PathBuf> {
    let index = root.join(".requests");
    let ready = index.join("ready");
    if !ready.try_exists()? {
        fs::create_dir_all(&index)?;
        for entry in fs::read_dir(root)? {
            let entry = entry?;
            if !entry
                .file_name()
                .to_str()
                .is_some_and(pm_parity_lab::sha256::is_sha256_hex)
                || !entry.file_type()?.is_dir()
                || !entry.path().join("intent.json").try_exists()?
            {
                continue;
            }
            let input = read_json(&entry.path().join("input.json"))?;
            fs::create_dir_all(request_path(&index, &input)?)?;
        }
        #[cfg(unix)]
        File::open(&index)?.sync_all()?;
        fs::create_dir_all(ready)?;
        #[cfg(unix)]
        File::open(root)?.sync_all()?;
    }
    Ok(index)
}

// Reserve the request before the budget. Two versions racing with one ID
// cannot both start. If another request wins this version, release ours.
fn reserve(root: &Path, dir: &Path, input: &Json) -> LabResult<bool> {
    if dir.try_exists()? {
        return Ok(true);
    }
    let index = request_index(root)?;
    let request = request_path(&index, input)?;
    match fs::create_dir(&request) {
        Ok(()) => {}
        Err(e) if e.kind() == ErrorKind::AlreadyExists => {
            require(
                dir.try_exists()?,
                "request_id already reserved for this author and work",
            )?;
            return Ok(true);
        }
        Err(e) => return Err(e.into()),
    }
    #[cfg(unix)]
    File::open(index)?.sync_all()?;
    match fs::create_dir(dir) {
        Ok(()) => {
            #[cfg(unix)]
            File::open(root)?.sync_all()?;
            Ok(false)
        }
        Err(e) => {
            fs::remove_dir(request)?;
            if e.kind() == ErrorKind::AlreadyExists {
                Ok(true)
            } else {
                Err(e.into())
            }
        }
    }
}

fn prepare(
    work: &Json,
    claim: &Json,
    request: &str,
    root: &Path,
    execute: impl FnOnce(&CandidateSpec) -> LabResult<Json>,
) -> LabResult<String> {
    let candidate = normalize_crlf(CONFIG);
    let spec = load_candidate_bytes(&candidate)?;
    let config = &spec.config_sha256;
    let mut frozen = freeze(work, claim, request, config)?;
    let key = Json::Array(vec![
        field(work, "project_id")?.clone(),
        field(work, "work_id")?.clone(),
        field(work, "work_version")?.clone(),
    ]);
    let dir = root.join(sha256_hex(key.to_compact_string().as_bytes()));
    fs::create_dir_all(root)?;
    let replay = reserve(root, &dir, &frozen)?;
    if replay
        && read_json(&dir.join("input.json"))?.get("runner_sha256") == Some(&string(LEGACY_RUNNER))
    {
        frozen.set("runner_sha256", string(LEGACY_RUNNER));
    }
    artifact(&dir, "input.json", encode(&frozen).as_bytes(), replay)?;
    artifact(&dir, "candidate.json", &candidate, replay)?;
    let result = (|| {
        let report = if replay {
            if dir.join("failure.json").exists() {
                return Err(LabError::Invalid(format!(
                    "previous run failed: {}",
                    fs::read_to_string(dir.join("failure.json"))?
                )));
            }
            read_json(&dir.join("report.json"))?
        } else {
            execute(&spec)?
        };
        let full = encode(&report);
        artifact(&dir, "report.json", full.as_bytes(), replay)?;
        let content = excerpt(&report, config)?;
        artifact(&dir, "excerpt.json", content.as_bytes(), replay)?;
        let intent = encode(&Json::object(vec![
            ("work_version", field(work, "work_version")?.clone()),
            ("lease_epoch", field(work, "lease_epoch")?.clone()),
            ("request_id", string(request)),
            ("kind", string("probe_report")),
            ("input_fingerprint", string(&format!("sha256:{config}"))),
            ("config_sha256", string(config)),
            ("evidence_level", string("numerical")),
            ("content", string(&content)),
        ]));
        let checkpoint = Json::object(vec![
            ("status", string("pending_submission")),
            ("runs_used", Json::Int(1)),
            ("config_sha256", string(config)),
            ("report_sha256", string(REPORT_PIN)),
            ("report_file_sha256", string(&sha256_hex(full.as_bytes()))),
            ("content_sha256", string(&sha256_hex(content.as_bytes()))),
            ("intent_sha256", string(&sha256_hex(intent.as_bytes()))),
        ]);
        artifact(
            &dir,
            "checkpoint.json",
            encode(&checkpoint).as_bytes(),
            replay,
        )?;
        artifact(&dir, "intent.json", intent.as_bytes(), replay)?;
        Ok(intent)
    })();
    if !replay {
        if let Err(error) = &result {
            let status = match error {
                LabError::Invalid(_) => "invalid_result",
                LabError::Io(_) | LabError::Timeout(_) => "environment_failure",
            };
            let failure = Json::object(vec![
                ("status", string(status)),
                ("diagnostic", string(&error.to_string())),
                ("runs_used", Json::Int(1)),
            ]);
            save(&dir, "failure.json", encode(&failure).as_bytes())?;
        }
    }
    result
}

pub fn run(args: &[String]) -> LabResult<()> {
    let [work, claim, request, root] = args else {
        return Err(LabError::Invalid(
            "prepare WORK.json CLAIM.json REQUEST_ID STATE_DIR".into(),
        ));
    };
    let intent = prepare(
        &read_json(Path::new(work))?,
        &read_json(Path::new(claim))?,
        request,
        Path::new(root),
        |spec| {
            validate_split_config(DataSplit::Explore, &spec.config_sha256, None)?;
            run_probe(
                spec,
                MAX_N,
                DataSplit::Explore,
                &Deadline::from_secs(TIMEOUT),
            )
        },
    )?;
    print!("{intent}");
    Ok(())
}

#[cfg(test)]
mod tests;

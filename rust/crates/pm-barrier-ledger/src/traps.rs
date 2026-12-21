//! Explicit, reviewed JSONL overlays. Never change the embedded ledger or its cache.
use super::*;

/// The caller supplies both the reviewed UTF-8 package and its independently pinned digest.
pub fn check_with_traps(
    query: &RouteBarrierQuery,
    jsonl: &str,
    expected_sha256: &str,
) -> Result<BarrierRadarReport, String> {
    if jsonl.len() > 1024 * 1024 || normalized_sha256_hex(jsonl.as_bytes()) != expected_sha256 {
        return Err("trap pack too large or digest mismatch".into());
    }
    let mut entries = Vec::new();
    let base = default_failure_ledger();
    let mut ids: BTreeSet<_> = base
        .entries
        .iter()
        .map(|e| e.id.to_ascii_uppercase())
        .collect();
    for line in jsonl.lines() {
        if line.len() > 16384 || entries.len() >= 512 {
            return Err("trap pack exceeds row limits".into());
        }
        let row: Value = serde_json::from_str(line).map_err(|e| e.to_string())?;
        let id = row["id"].as_str().unwrap_or_default();
        if id.is_empty()
            || id.trim() != id
            || !id.is_ascii()
            || !ids.insert(id.to_ascii_uppercase())
            || !matches!(row["status"].as_str(), Some("BARRIER" | "FALSE" | "LOSS"))
            || ["track", "name", "keywords"]
                .iter()
                .any(|k| row[*k].as_str().is_none_or(|s| s.trim().is_empty()))
            || !row["tags"]
                .as_array()
                .is_some_and(|a| a.iter().all(Value::is_string))
        {
            return Err("duplicate or malformed trap entry".into());
        }
        entries.push(row);
    }
    if entries.is_empty() {
        return Err("empty trap pack".into());
    }
    let pack = serde_json::json!({"source_repo":"overlay","pinned_commit":expected_sha256,"entries":entries});
    let mut combined = base.clone();
    combined
        .entries
        .extend(FailureLedgerSnapshot::from_json_str(&pack.to_string())?.entries);
    combined.entry_count = combined.entries.len();
    let mut report = check_route_barriers(query, &combined);
    report.ledger_source.push_str("+traps-v1");
    report.ledger_snapshot_sha256 = normalized_sha256_hex(
        format!("traps-v1\n{LEDGER_SNAPSHOT_SHA256}\n{expected_sha256}").as_bytes(),
    );
    Ok(report)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn repaired_statuses_preserve_advisory_losses() {
        for id in [166, 167, 171, 179, 178, 181] {
            let name = format!("F-EXP-{id}");
            let e = default_failure_ledger()
                .entries
                .iter()
                .find(|e| e.id == name)
                .unwrap();
            assert_eq!(e.track, "exponent");
            let blocking = !matches!(id, 178 | 181);
            assert_eq!(e.status, if blocking { "BARRIER" } else { "LOSS" });
            assert_eq!(
                check_route_barriers(&RouteBarrierQuery::new(&name), default_failure_ledger())
                    .red_flag,
                blocking
            );
        }
    }

    #[test]
    fn trap_pack_is_pinned_and_isolated() {
        let q = RouteBarrierQuery::new("F-EXP-9898");
        let line = r#"{"id":"F-EXP-9898","name":"probe","keywords":"probe","tags":[],"status":"BARRIER","track":"probe"}"#;
        let check = |s: &str| check_with_traps(&q, s, &normalized_sha256_hex(s.as_bytes()));
        let report = check(line).unwrap();
        assert!(report.red_flag);
        assert_ne!(report.ledger_snapshot_sha256, LEDGER_SNAPSHOT_SHA256);
        assert!(!check_route_barriers(&q, default_failure_ledger()).red_flag);
        assert!(check_with_traps(&q, line, "bad").is_err());
        assert!(check(&format!("{line}\n{line}")).is_err());
        assert!(check(&line.replace("9898", "166")).is_err());
        assert!(check(&line.replace("BARRIER", "NOT_BARRIER")).is_err());
    }
}

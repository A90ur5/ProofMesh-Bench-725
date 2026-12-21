//! Deterministic CLI for `pm-math-core`.
//!
//! Subcommands:
//! * `pm-math-core vaughan-check --n <N> --u <U> --v <V> [--out <FILE>]`
//! * `pm-math-core parity-spectrum --n <N> --rough-z <Z> [--small-cutoff <C>] [--out <FILE>]`
//! * `pm-math-core minor-arc-energy --n <N> --q-max <Q> --shift-len <L> [--rough-z <Z>] [--out <FILE>]`
//! * `pm-math-core verify-farkas --spec <FILE> [--out <FILE>]`

use pm_math_core::adversary::{build_weight_vector, ControlKind, Normalization};
use pm_math_core::arithmetic::{vaughan_decomposition, ArithmeticBasis};
use pm_math_core::cegis::evaluate_cegis;
use pm_math_core::correlate::{compute_minor_arc_energy, evaluate_parity_spectrum};
use pm_math_core::dual_rep::evaluate_dual_representations;
use pm_math_core::exact::{verify_farkas_separator, Rational};
use pm_math_core::exceptional_set::{evaluate_exceptional_set, ExceptionalSetConfig};
use pm_math_core::expander_dispersion::{
    evaluate_expander_and_dispersion, ExpanderDispersionParams,
};
use pm_math_core::harman::evaluate_harman_region_with_deadline;
use pm_math_core::harman_optimizer::{run_harman_optimizer, HarmanOptimizeConfig};
use pm_math_core::identity_synth::synthesize_identity_and_obstruction;
use pm_math_core::inequality_engine::evaluate_inequality_audit;
use pm_math_core::large_sieve::{evaluate_large_sieve, LargeSieveParams};
use pm_math_core::operator_discovery::run_operator_discovery;
use pm_math_core::sieve_integral::evaluate_harman_parity_deficit;
use pm_math_core::tensor_sandbox::evaluate_tensor_sandbox;
use pm_math_core::{sha256_hex, CoreError, CoreResult, Deadline};
use serde::Deserialize;
use serde_json::json;
use std::env;
use std::fs;
use std::path::Path;

#[derive(Deserialize)]
struct FarkasSpec {
    dict_rows: Vec<Vec<String>>,
    target: Vec<String>,
    separator: Vec<String>,
}

fn emit_json(value: serde_json::Value, out_path: Option<&str>) -> CoreResult<()> {
    let body = serde_json::to_string_pretty(&value)
        .map_err(|e| CoreError::Invalid(format!("JSON serialize failed: {e}")))?;
    let digest = sha256_hex(body.as_bytes());
    let mut wrapped = value;
    if let Some(obj) = wrapped.as_object_mut() {
        obj.insert("content_sha256".into(), json!(digest));
    }
    let final_text = serde_json::to_string_pretty(&wrapped)
        .map_err(|e| CoreError::Invalid(format!("JSON serialize failed: {e}")))?
        + "\n";
    if let Some(path) = out_path {
        let p = Path::new(path);
        if let Some(parent) = p.parent() {
            if !parent.as_os_str().is_empty() {
                fs::create_dir_all(parent)?;
            }
        }
        fs::write(p, final_text.as_bytes())?;
    } else {
        print!("{final_text}");
    }
    Ok(())
}

fn take_opt<'a>(args: &'a [String], flag: &str) -> CoreResult<Option<&'a str>> {
    for i in 0..args.len() {
        if args[i] == flag {
            let val = args
                .get(i + 1)
                .ok_or_else(|| CoreError::Invalid(format!("missing value for {flag}")))?;
            return Ok(Some(val.as_str()));
        }
    }
    Ok(None)
}

fn parse_u32(args: &[String], flag: &str, default: Option<u32>) -> CoreResult<u32> {
    match take_opt(args, flag)? {
        Some(v) => v
            .parse::<u32>()
            .map_err(|e| CoreError::Invalid(format!("invalid {flag}={v}: {e}"))),
        None => default.ok_or_else(|| CoreError::Invalid(format!("missing required flag {flag}"))),
    }
}

fn run_cli(args: &[String]) -> CoreResult<()> {
    let Some(cmd) = args.first().map(String::as_str) else {
        return Err(CoreError::Invalid(
            "usage: pm-math-core <vaughan-check|parity-spectrum|minor-arc-energy|verify-farkas> [flags]".into(),
        ));
    };
    let rest = &args[1..];
    let out = take_opt(rest, "--out")?;
    let timeout = parse_u32(rest, "--timeout-secs", Some(120))?;
    let deadline = Deadline::from_secs(u64::from(timeout));

    match cmd {
        "vaughan-check" => {
            let n = parse_u32(rest, "--n", None)?;
            let u = parse_u32(rest, "--u", None)?;
            let v = parse_u32(rest, "--v", None)?;
            let basis = ArithmeticBasis::build(n, &deadline)?;
            let dec = vaughan_decomposition(&basis, n, u, v, &deadline)?;
            emit_json(
                json!({
                    "schema_version": 1,
                    "engine": "pm-math-core",
                    "mode": "vaughan_check",
                    "summary": dec.summary,
                }),
                out,
            )
        }
        "parity-spectrum" => {
            let n = parse_u32(rest, "--n", None)?;
            let rough_z = parse_u32(rest, "--rough-z", Some(10))?;
            let small_cutoff = parse_u32(rest, "--small-cutoff", Some(7))?;
            let basis = ArithmeticBasis::build(n, &deadline)?;
            let rep = evaluate_parity_spectrum(&basis, rough_z, small_cutoff, &deadline)?;
            emit_json(
                json!({
                    "schema_version": 1,
                    "engine": "pm-math-core",
                    "mode": "parity_spectrum",
                    "summary": rep,
                }),
                out,
            )
        }
        "minor-arc-energy" => {
            let n = parse_u32(rest, "--n", None)?;
            let q_max = parse_u32(rest, "--q-max", Some(16))?;
            let shift_len = parse_u32(rest, "--shift-len", Some(8))?;
            let rough_z = match take_opt(rest, "--rough-z")? {
                Some(v) => Some(
                    v.parse::<u32>()
                        .map_err(|e| CoreError::Invalid(format!("invalid --rough-z={v}: {e}")))?,
                ),
                None => None,
            };
            let basis = ArithmeticBasis::build(n, &deadline)?;
            let lam = build_weight_vector(&basis, ControlKind::VonMangoldt, Normalization::Raw)?;
            let lam_rep = compute_minor_arc_energy(
                "von_mangoldt",
                &lam.values,
                n,
                q_max,
                shift_len,
                &deadline,
            )?;
            let mut reports = vec![lam_rep];
            if let Some(z) = rough_z {
                let rough_even = build_weight_vector(
                    &basis,
                    ControlKind::RoughEvenLambda { z },
                    Normalization::MassMatched,
                )?;
                reports.push(compute_minor_arc_energy(
                    &rough_even.label(),
                    &rough_even.values,
                    n,
                    q_max,
                    shift_len,
                    &deadline,
                )?);
            }
            emit_json(
                json!({
                    "schema_version": 1,
                    "engine": "pm-math-core",
                    "mode": "minor_arc_energy",
                    "basis_fingerprint": basis.fingerprint(),
                    "reports": reports,
                }),
                out,
            )
        }
        "verify-farkas" => {
            let spec_path = take_opt(rest, "--spec")?
                .ok_or_else(|| CoreError::Invalid("missing required flag --spec".into()))?;
            let raw = fs::read_to_string(spec_path)?;
            let spec: FarkasSpec = serde_json::from_str(&raw)
                .map_err(|e| CoreError::Invalid(format!("invalid farkas spec JSON: {e}")))?;
            let parse_row = |row: &[String]| -> CoreResult<Vec<Rational>> {
                row.iter().map(|s| Rational::parse(s)).collect()
            };
            let dict_rows: CoreResult<Vec<Vec<Rational>>> =
                spec.dict_rows.iter().map(|r| parse_row(r)).collect();
            let cert = verify_farkas_separator(
                &dict_rows?,
                &parse_row(&spec.target)?,
                &parse_row(&spec.separator)?,
            )?;
            emit_json(
                json!({
                    "schema_version": 1,
                    "engine": "pm-math-core",
                    "mode": "verify_farkas",
                    "certificate": cert,
                }),
                out,
            )
        }
        "harman-eval" => {
            let alpha = take_opt(rest, "--alpha")?
                .ok_or_else(|| CoreError::Invalid("missing required flag --alpha".into()))?
                .parse::<f64>()
                .map_err(|e| CoreError::Invalid(format!("invalid --alpha: {e}")))?;
            let beta = take_opt(rest, "--beta")?
                .ok_or_else(|| CoreError::Invalid("missing required flag --beta".into()))?
                .parse::<f64>()
                .map_err(|e| CoreError::Invalid(format!("invalid --beta: {e}")))?;
            let grid = parse_u32(rest, "--grid", Some(256))? as usize;
            deadline.check("harman-eval")?;
            let rep = evaluate_harman_region_with_deadline(alpha, beta, grid, &deadline)?;
            emit_json(
                json!({
                    "schema_version": 1,
                    "engine": "pm-math-core",
                    "mode": "harman_eval",
                    "summary": rep,
                }),
                out,
            )
        }
        "cegis-eval" => {
            let n = parse_u32(rest, "--n", None)?;
            let rough_z = parse_u32(rest, "--rough-z", Some(10))?;
            let u = parse_u32(rest, "--u", Some(20))?;
            let v = parse_u32(rest, "--v", Some(25))?;
            let basis = ArithmeticBasis::build(n, &deadline)?;
            let rep = evaluate_cegis(&basis, rough_z, u, v, &deadline)?;
            emit_json(
                json!({
                    "schema_version": 1,
                    "engine": "pm-math-core",
                    "mode": "cegis_eval",
                    "summary": rep,
                }),
                out,
            )
        }
        "dual-rep-eval" => {
            let n = parse_u32(rest, "--n", None)?;
            let u = parse_u32(rest, "--u", Some(15))?;
            let v = parse_u32(rest, "--v", Some(20))?;
            let q_max = parse_u32(rest, "--q-max", Some(12))?;
            let rough_z = parse_u32(rest, "--rough-z", Some(10))?;
            let basis = ArithmeticBasis::build(n, &deadline)?;
            let rep = evaluate_dual_representations(&basis, n, u, v, q_max, rough_z, &deadline)?;
            emit_json(
                json!({
                    "schema_version": 1,
                    "engine": "pm-math-core",
                    "mode": "dual_rep_eval",
                    "summary": rep,
                }),
                out,
            )
        }
        "tensor-sandbox" => {
            let n = parse_u32(rest, "--n", None)?;
            let dim = parse_u32(rest, "--dim", Some(32))? as usize;
            let rough_z = parse_u32(rest, "--rough-z", Some(10))?;
            let basis = ArithmeticBasis::build(n, &deadline)?;
            let rep = evaluate_tensor_sandbox(&basis, n, dim, rough_z, &deadline)?;
            emit_json(
                json!({
                    "schema_version": 1,
                    "engine": "pm-math-core",
                    "mode": "tensor_sandbox",
                    "summary": rep,
                }),
                out,
            )
        }
        "sieve-deficit" => {
            let theta = take_opt(rest, "--theta")?
                .unwrap_or("0.5")
                .parse::<f64>()
                .map_err(|e| CoreError::Invalid(format!("invalid --theta: {e}")))?;
            let type2_lo = take_opt(rest, "--type2-lo")?
                .unwrap_or("0.35")
                .parse::<f64>()
                .map_err(|e| CoreError::Invalid(format!("invalid --type2-lo: {e}")))?;
            let type2_hi = take_opt(rest, "--type2-hi")?
                .unwrap_or("0.65")
                .parse::<f64>()
                .map_err(|e| CoreError::Invalid(format!("invalid --type2-hi: {e}")))?;
            let rep = evaluate_harman_parity_deficit(theta, type2_lo, type2_hi)?;
            emit_json(
                json!({
                    "schema_version": 1,
                    "engine": "pm-math-core",
                    "mode": "sieve_deficit",
                    "summary": rep,
                }),
                out,
            )
        }
        "identity-synth" => {
            let n = parse_u32(rest, "--n", None)?;
            let z = parse_u32(rest, "--z", Some(10))?;
            let k = parse_u32(rest, "--k", Some(3))?;
            let basis = ArithmeticBasis::build(n, &deadline)?;
            let rep = synthesize_identity_and_obstruction(&basis, n, z, k, &deadline)?;
            emit_json(
                json!({
                    "schema_version": 1,
                    "engine": "pm-math-core",
                    "mode": "identity_synth",
                    "summary": rep,
                }),
                out,
            )
        }
        "expander-dispersion" => {
            let n = parse_u32(rest, "--n", None)?;
            let p_min = parse_u32(rest, "--p-min", Some(2))?;
            let p_max = parse_u32(rest, "--p-max", Some(29))?;
            let q_max = parse_u32(rest, "--q-max", Some(24))?;
            let u = parse_u32(rest, "--u", Some(15))?;
            let v = parse_u32(rest, "--v", Some(20))?;
            let basis = ArithmeticBasis::build(n, &deadline)?;
            let rep = evaluate_expander_and_dispersion(
                &basis,
                ExpanderDispersionParams {
                    n,
                    p_min,
                    p_max,
                    q_max,
                    u,
                    v,
                },
                &deadline,
            )?;
            emit_json(
                json!({
                    "schema_version": 1,
                    "engine": "pm-math-core",
                    "mode": "expander_dispersion",
                    "summary": rep,
                }),
                out,
            )
        }
        "inequality-audit" => {
            let n = parse_u32(rest, "--n", None)?;
            let q_max = parse_u32(rest, "--q-max", Some(16))?;
            let basis = ArithmeticBasis::build(n, &deadline)?;
            let rep = evaluate_inequality_audit(&basis, n, q_max, &deadline)?;
            emit_json(
                json!({
                    "schema_version": 1,
                    "engine": "pm-math-core",
                    "mode": "inequality_audit",
                    "summary": rep,
                }),
                out,
            )
        }
        "operator-discovery" => {
            let n = parse_u32(rest, "--n", None)?;
            let z = parse_u32(rest, "--z", Some(17))?;
            let u = parse_u32(rest, "--u", Some(15))?;
            let v = parse_u32(rest, "--v", Some(20))?;
            let basis = ArithmeticBasis::build(n, &deadline)?;
            let rep = run_operator_discovery(&basis, n, z, u, v, &deadline)?;
            emit_json(
                json!({
                    "schema_version": 1,
                    "engine": "pm-math-core",
                    "mode": "operator_discovery",
                    "summary": rep,
                }),
                out,
            )
        }
        "large-sieve" => {
            let n = parse_u32(rest, "--n", None)?;
            let q_max = parse_u32(rest, "--q-max", Some(32))?;
            let q_split = parse_u32(rest, "--q-split", Some(8))?;
            let q_char = parse_u32(rest, "--q-char", Some(47))?;
            let rough_z = parse_u32(rest, "--rough-z", Some(10))?;
            let u = parse_u32(rest, "--u", Some(15))?;
            let v = parse_u32(rest, "--v", Some(20))?;
            let basis = ArithmeticBasis::build(n, &deadline)?;
            let rep = evaluate_large_sieve(
                &basis,
                LargeSieveParams {
                    n,
                    q_max,
                    q_split,
                    q_char,
                    rough_z,
                    u,
                    v,
                },
                &deadline,
            )?;
            emit_json(
                json!({
                    "schema_version": 1,
                    "engine": "pm-math-core",
                    "mode": "large_sieve",
                    "summary": rep,
                }),
                out,
            )
        }
        "exceptional-set" => {
            let n = parse_u32(rest, "--n", None)?;
            let rough_z = parse_u32(rest, "--rough-z", Some(17))?;
            let linnik_k = parse_u32(rest, "--linnik-k", Some(10))?;
            let basis = ArithmeticBasis::build(n, &deadline)?;
            let rep = evaluate_exceptional_set(
                &basis,
                ExceptionalSetConfig {
                    n,
                    rough_z,
                    linnik_k,
                },
                &deadline,
            )?;
            emit_json(
                json!({
                    "schema_version": 1,
                    "engine": "pm-math-core",
                    "mode": "exceptional_set",
                    "summary": rep,
                }),
                out,
            )
        }
        "harman-optimize" => {
            let theta_base = take_opt(rest, "--theta-base")?
                .unwrap_or("0.5")
                .parse::<f64>()
                .map_err(|e| CoreError::Invalid(format!("invalid --theta-base: {e}")))?;
            let grid_steps = parse_u32(rest, "--grid-steps", Some(14))? as usize;
            let bisection_iters = parse_u32(rest, "--bisection-iters", Some(14))? as usize;
            let fixed_width = take_opt(rest, "--fixed-width")?
                .unwrap_or("0.40")
                .parse::<f64>()
                .map_err(|e| CoreError::Invalid(format!("invalid --fixed-width: {e}")))?;
            let rep = run_harman_optimizer(
                HarmanOptimizeConfig {
                    theta_base,
                    grid_steps,
                    bisection_iters,
                    fixed_width,
                },
                &deadline,
            )?;
            emit_json(
                json!({
                    "schema_version": 1,
                    "engine": "pm-math-core",
                    "mode": "harman_optimize",
                    "summary": rep,
                }),
                out,
            )
        }
        other => Err(CoreError::Invalid(format!("unknown subcommand '{other}'"))),
    }
}

fn main() {
    let args: Vec<String> = env::args().skip(1).collect();
    if let Err(err) = run_cli(&args) {
        eprintln!("pm-math-core error: {err}");
        std::process::exit(2);
    }
}

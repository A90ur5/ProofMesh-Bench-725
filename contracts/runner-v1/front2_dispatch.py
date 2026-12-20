"""Runner-v1 dispatch helper for Phase 3 Front II modes.

Handles validation and isolated subprocess execution for:
- `front2_cegis` (research/front2/cegis_barrier.py)
- `front2_dual_rep` (research/front2/dual_rep_tracker.py)
- `front2_tensor_sandbox` (research/front2/tensor_sandbox.py)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

FRONT2_RUNNER_KINDS = {
    "front2_cegis",
    "front2_dual_rep",
    "front2_tensor_sandbox",
}

CEGIS_PRESETS = {"selberg_9cell", "farkas_cone"}
SANDBOX_TIERS = {"lite", "standard"}
MAX_SPEC_BYTES = 256 * 1024


def _reject_nonstandard_json_constant(const: str) -> Any:
    raise ValueError(f"non-standard JSON constant forbidden: {const}")


def _validate_spec_file_pre_exec(spec_path: Path) -> None:
    if spec_path.is_symlink():
        raise ValueError(f"symlink spec file forbidden: {spec_path.name}")
    st = spec_path.lstat()
    if st.st_size > MAX_SPEC_BYTES:
        raise ValueError(f"spec_path exceeds {MAX_SPEC_BYTES} bytes limit")
    with spec_path.open("rb") as f:
        raw = f.read(MAX_SPEC_BYTES + 1)
    if len(raw) > MAX_SPEC_BYTES:
        raise ValueError(f"spec_path exceeds {MAX_SPEC_BYTES} bytes limit")
    try:
        parsed = json.loads(raw.decode("utf-8"), parse_constant=_reject_nonstandard_json_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"invalid spec JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("spec JSON root must be an object")


def validate_front2_params(
    runner_kind: str,
    params: dict[str, Any],
    is_safe_relative_path: Callable[[str], bool],
) -> list[str]:
    errs: list[str] = []
    if runner_kind == "front2_cegis":
        has_preset = "preset" in params
        has_spec = "spec_path" in params
        if has_preset == has_spec:
            errs.append("front2_cegis params must specify exactly one of 'preset' or 'spec_path'")
        if has_preset:
            preset_val = params["preset"]
            if not isinstance(preset_val, str) or preset_val not in CEGIS_PRESETS:
                errs.append(f"params.preset must be one of {sorted(CEGIS_PRESETS)}")
        if has_spec:
            sp = params["spec_path"]
            if not isinstance(sp, str) or not is_safe_relative_path(sp):
                errs.append("params.spec_path must be a safe relative path")
    elif runner_kind == "front2_dual_rep":
        use_lichtman = params.get("lichtman", False)
        has_spec = "spec_path" in params
        if not isinstance(use_lichtman, bool):
            errs.append("params.lichtman must be boolean")
        elif bool(use_lichtman) == has_spec:
            errs.append("front2_dual_rep params must specify either lichtman=true or 'spec_path'")
        if has_spec:
            sp = params["spec_path"]
            if not isinstance(sp, str) or not is_safe_relative_path(sp):
                errs.append("params.spec_path must be a safe relative path")
    elif runner_kind == "front2_tensor_sandbox":
        tier = params.get("compute_tier", "lite")
        if not isinstance(tier, str) or tier not in SANDBOX_TIERS:
            errs.append(f"front2_tensor_sandbox params.compute_tier must be one of {sorted(SANDBOX_TIERS)}")
        if "spec_path" in params:
            sp = params["spec_path"]
            if not isinstance(sp, str) or not is_safe_relative_path(sp):
                errs.append("params.spec_path must be a safe relative path")
    return errs


def run_front2_job(
    *,
    job: dict[str, Any],
    raw_sha: str,
    out_path: Path,
    artifacts_dir: Path | None,
    dry_run: bool,
    repo_root: Path,
    start: float,
    adapter_mod: Any,
) -> int:
    runner_kind = job["runner_kind"]
    params = job["params"]
    extra_metrics = adapter_mod.extract_extra_metrics(params)

    script_map = {
        "front2_cegis": ("research/front2/cegis_barrier.py", "front2-cegis-report.json", "B"),
        "front2_dual_rep": ("research/front2/dual_rep_tracker.py", "front2-dual-rep-report.json", "R"),
        "front2_tensor_sandbox": ("research/front2/tensor_sandbox.py", "front2-tensor-sandbox-report.json", "B"),
    }
    script_rel, artifact_name, default_track = script_map[runner_kind]
    script_path = repo_root / script_rel
    track = params.get("track", default_track)

    cli_args: list[str] = []
    repro_parts: list[str] = ["python3", script_rel]
    try:
        if runner_kind == "front2_cegis":
            if "preset" in params:
                cli_args = ["--preset", str(params["preset"])]
                repro_parts.extend(cli_args)
            else:
                sp = adapter_mod.resolve_repo_relative(params["spec_path"], repo_root)
                if not sp.is_file():
                    raise ValueError(f"spec_path not found: {params['spec_path']}")
                _validate_spec_file_pre_exec(sp)
                cli_args = ["--spec", str(sp)]
                repro_parts.extend(["--spec", params["spec_path"]])
        elif runner_kind == "front2_dual_rep":
            if params.get("lichtman"):
                cli_args = ["--lichtman", "--repo-root", str(repo_root)]
                repro_parts.append("--lichtman")
            else:
                sp = adapter_mod.resolve_repo_relative(params["spec_path"], repo_root)
                if not sp.is_file():
                    raise ValueError(f"spec_path not found: {params['spec_path']}")
                _validate_spec_file_pre_exec(sp)
                cli_args = ["--spec", str(sp)]
                repro_parts.extend(["--spec", params["spec_path"]])
        else:
            if "spec_path" in params:
                sp = adapter_mod.resolve_repo_relative(params["spec_path"], repo_root)
                if not sp.is_file():
                    raise ValueError(f"spec_path not found: {params['spec_path']}")
                _validate_spec_file_pre_exec(sp)
                cli_args = ["--spec", str(sp)]
                repro_parts.extend(["--spec", params["spec_path"]])
            else:
                tier = str(params.get("compute_tier", "lite"))
                cli_args = ["--tier", tier]
                repro_parts.extend(cli_args)
    except ValueError as exc:
        elapsed = int((time.monotonic() - start) * 1000)
        res = adapter_mod.build_result(
            job=job,
            raw_input_sha=raw_sha,
            verdict="infra_fault",
            failure_class="invalid_input",
            trusted_execution=False,
            duration_ms=elapsed,
            diagnostics=str(exc),
        )
        adapter_mod.atomic_write_json(out_path, res)
        return 2

    repro_cmd = " ".join(repro_parts)
    if dry_run:
        elapsed = int((time.monotonic() - start) * 1000)
        res = adapter_mod.build_result(
            job=job,
            raw_input_sha=raw_sha,
            verdict="not_run",
            failure_class=None,
            trusted_execution=False,
            duration_ms=elapsed,
            diagnostics=f"dry-run validated {runner_kind} contract without executing script",
            summary={
                "evidence_level": "numerical",
                "track": track,
                "runner_kind": runner_kind,
                "repro_command": repro_cmd,
            },
            extra_metrics=extra_metrics,
        )
        adapter_mod.atomic_write_json(out_path, res)
        return 0

    if not script_path.is_file():
        elapsed = int((time.monotonic() - start) * 1000)
        res = adapter_mod.build_result(
            job=job,
            raw_input_sha=raw_sha,
            verdict="infra_fault",
            failure_class="environment",
            trusted_execution=False,
            duration_ms=elapsed,
            diagnostics=f"front2 script not found: {script_rel}",
        )
        adapter_mod.atomic_write_json(out_path, res)
        return 3

    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("DATABASE_URL")
        and not k.startswith("PROOFMESH_DATABASE_URL")
        and not k.startswith("PG")
    }

    with tempfile.TemporaryDirectory(prefix="pm725-front2-") as work_dir:
        rep_tmp = Path(work_dir) / artifact_name
        cmd = [sys.executable, str(script_path), *cli_args, "--out", str(rep_tmp)]
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(repo_root),
                env=clean_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=job["timeout_secs"] + 5,
            )
        except subprocess.TimeoutExpired:
            elapsed = int((time.monotonic() - start) * 1000)
            res = adapter_mod.build_result(
                job=job,
                raw_input_sha=raw_sha,
                verdict="infra_fault",
                failure_class="timeout",
                trusted_execution=True,
                duration_ms=elapsed,
                diagnostics=f"{runner_kind} exceeded timeout_secs={job['timeout_secs']}",
            )
            adapter_mod.atomic_write_json(out_path, res)
            return 124

        if proc.returncode != 0 or not rep_tmp.is_file():
            elapsed = int((time.monotonic() - start) * 1000)
            err_tail = (proc.stderr or proc.stdout or "").strip()[-2000:]
            res = adapter_mod.build_result(
                job=job,
                raw_input_sha=raw_sha,
                verdict="infra_fault",
                failure_class="environment",
                trusted_execution=True,
                duration_ms=elapsed,
                diagnostics=f"{runner_kind} exited with {proc.returncode}: {err_tail}",
            )
            adapter_mod.atomic_write_json(out_path, res)
            return 3

        rep_bytes = rep_tmp.read_bytes().replace(b"\r\n", b"\n")
        max_out = job["resource_limits"]["max_output_bytes"]
        if len(rep_bytes) > max_out:
            elapsed = int((time.monotonic() - start) * 1000)
            res = adapter_mod.build_result(
                job=job,
                raw_input_sha=raw_sha,
                verdict="infra_fault",
                failure_class="resource_limit",
                trusted_execution=True,
                duration_ms=elapsed,
                diagnostics=f"report bytes {len(rep_bytes)} exceeds max_output_bytes={max_out}",
            )
            adapter_mod.atomic_write_json(out_path, res)
            return 3

        rep_obj = json.loads(rep_bytes.decode("utf-8"))
        artifacts: list[dict[str, Any]] = []
        if artifacts_dir is not None:
            adapter_mod.atomic_write_bytes(artifacts_dir / artifact_name, rep_bytes)
            artifacts.append(
                {
                    "name": artifact_name,
                    "sha256": adapter_mod.sha256_bytes(rep_bytes),
                    "bytes": len(rep_bytes),
                    "media_type": "application/json",
                }
            )

        summary: dict[str, Any] = {
            "evidence_level": "numerical",
            "track": track,
            "engine": rep_obj.get("engine"),
            "spec_id": rep_obj.get("spec_id"),
            "dependency_tier": rep_obj.get("dependency_tier"),
            "engine_config_sha256": rep_obj.get("config_sha256"),
            "engine_result_sha256": rep_obj.get("result_sha256"),
            "repro_command": repro_cmd,
        }
        if runner_kind == "front2_cegis":
            summary["initial_barrier_status"] = rep_obj["initial_barrier"]["status"]
            summary["certificate_verified"] = rep_obj["initial_barrier"]["verification"]["verified"]
            summary["closure_status"] = rep_obj["closure"]["status"]
            summary["candidate_counts"] = rep_obj["candidate_counts"]
        elif runner_kind == "front2_dual_rep":
            gap = rep_obj["function_field_to_integer_gap"]
            summary["function_field_joint_theta"] = gap["function_field_joint_theta"]
            summary["integers_joint_theta"] = gap["integers_joint_theta"]
            summary["transfer_exponent_gap"] = gap["transfer_exponent_gap"]
            summary["transfer_blocked"] = gap["transfer_blocked"]
            summary["fixture_sha256"] = rep_obj.get("fixture_sha256")
        elif runner_kind == "front2_tensor_sandbox":
            summary["compute_tier"] = rep_obj.get("compute_tier")
            summary["sandbox_status"] = rep_obj.get("status")
            summary["worst_reflection_separation"] = rep_obj["decision_summary"]["worst_reflection_separation"]

        elapsed = int((time.monotonic() - start) * 1000)
        res = adapter_mod.build_result(
            job=job,
            raw_input_sha=raw_sha,
            verdict="passed",
            failure_class=None,
            trusted_execution=True,
            duration_ms=elapsed,
            diagnostics=(
                f"{runner_kind} completed (spec_id={rep_obj.get('spec_id')}; "
                "execution-only; does not set PM verification_status=verified)"
            ),
            artifacts=artifacts,
            summary=summary,
            extra_metrics=extra_metrics,
        )
        adapter_mod.atomic_write_json(out_path, res)
        return 0

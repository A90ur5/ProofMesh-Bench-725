"""Offline source-side Lean replay for Issue #55 cross-checks (zero third-party deps).

Command line::

  python3 -m research.antt_crosscheck.replay_source \
      --manifest PATH --lean PATH --out-dir NEW_DIR \
      [--lean-path PATH ...] [--timeout-secs N] [--source-root PATH]

Purpose and safety boundaries
-----------------------------
Replays **only** the source-side Lean check (original declaration ``#check`` and
``#print axioms``) by running an explicitly supplied ``--lean`` executable.  It never
executes AnTT or any translation/target verifier, never touches the network, and never
fills in target results from source outcomes:

- ``source_lean.status`` is ``"passed"`` **only if** the group process finished without
  timeout, exited with code ``0``, and a non-empty multi-line ``#check`` type block paired
  with the immediately following ``#print axioms`` receipt was parsed for that sample's
  ``declaration`` (last complete pair wins).
- Non-zero exit -> ``"failed"`` (``reason="exit_nonzero"``); timeout -> ``"timeout"``
  (``reason="timeout"``); missing/unlaunchable ``--lean`` -> ``"missing"``
  (``reason="tool_missing"``); exit 0 but no complete check+axiom pair -> ``"failed"``
  (``reason="missing_source_pair"``).
- ``translation`` and ``antt`` are ALWAYS ``{"status": "missing", "reason": "not_run"}``,
  and ``semantic`` is ALWAYS ``{"status": "unknown", "evidence": "none"}``.

Grouping and source file binding
--------------------------------
Samples are grouped by ``(category, source.path)`` and processed in lexicographic order
of that key (for the 5-category manifest this yields 5 groups; different categories may
share the same ``source.path`` and still form separate groups).  Groups are named
``g00_<category>``, ``g01_<category>``, ... in sorted order.

Disk source files are located at ``Path(source_root) / source.path`` when ``--source-root``
is given; otherwise ``Path.cwd() / source.path`` is tried first, then the manifest file's
directory / ``source.path``.  **Before** creating ``--out-dir`` or launching any process,
every group's resolved file must exist and its SHA-256 must equal ``source.sha256`` of
**every** sample in that group.  Any mismatch or missing source file refuses the run
(exit code ``2``) without running Lean or creating/modifying ``--out-dir``.

``--out-dir`` overwrite protection: a symlink or non-directory ``--out-dir`` is refused.
An existing ``--out-dir`` must be **empty** (non-empty directories are refused, exit ``2``,
and left completely untouched).  A non-existent ``--out-dir`` is created.

Execution details
-----------------
Each group copies the raw source bytes into ``<out-dir>/groups/<group_id>/source.lean``
(original source directories are never written to), appends ``#check <decl>`` and
``#print axioms <decl>`` (samples sorted by ``sample_id``, one pair per sample), and runs
``[<absolute --lean>, <absolute copied source.lean>]`` with ``cwd`` set to the group
directory.  ``LEAN_PATH`` in the child environment is inherited from ``os.environ`` by
default; if one or more ``--lean-path`` options are given (both repeated flags and
space-separated lists accepted), ``LEAN_PATH`` is set to their ``os.pathsep`` join.

``duration_ms`` is measured with ``time.monotonic()``.  ``max_rss_kb`` is the POSIX
``resource.getrusage(RUSAGE_CHILDREN).ru_maxrss`` value (Linux KiB; converted to KiB on
macOS; cumulative child high-water mark), or ``None``/``null`` where unavailable — never a
fabricated zero.  Each group runs with ``--timeout-secs`` (default 120 seconds); timed-out
process groups are killed and reaped.

Outputs (all files written atomically via temp file + ``os.replace``)
--------------------------------------------------------------------
- ``groups/<group_id>/source.lean``: exact executed source file.
- ``groups/<group_id>/stdout.log`` and ``stderr.log``: raw process streams (or launch
  error text in ``stderr.log`` when the process could not be launched).
- ``groups/<group_id>/group_summary.json``: per-group diagnostics, parsed per-declaration
  types/axioms and statuses, exit/timing/RSS metrics and log SHA-256 digests.
- ``receipts.jsonl``: 20 adapter receipts (validated and bound via ``adapter``).
- ``summary.json``: **deterministic** summary — exactly ``adapter.summarize(manifest,
  receipts)`` (contains no ``duration_ms``/``max_rss_kb``).  Always ``total=20`` and
  ``unknown=20`` because semantic status is never fabricated.
- ``timing.json``: non-deterministic metrics separated from the stable summary (per-group
  ``duration_ms``, ``max_rss_kb``, ``exit_code``, ``timed_out``, plus total wall duration).

Stdout and exit codes
---------------------
On runs that reach execution, stdout prints the exact deterministic JSON written to
``summary.json``.  Exit codes:
  - ``0``: all 20 source receipts are ``passed`` (target stages still ``missing``).
  - ``1``: source replay completed with failures/timeouts/missing tool/unparsed receipts
    (all 20 receipts and summary are still written; ``source_passed < 20``).
  - ``2``: pre-run refusal (invalid manifest/arguments, missing source file or SHA-256
    mismatch, non-empty/linked ``--out-dir``); nothing executed, ``out-dir`` not created
    or left untouched.
"""

from __future__ import annotations

import argparse
import bisect
from collections import defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
from typing import Any

try:
    import resource as _resource
except ImportError:  # pragma: no cover - non-POSIX fallback
    _resource = None

if __package__:
    from . import adapter as _adapter
else:  # pragma: no cover - direct script invocation convenience
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from research.antt_crosscheck import adapter as _adapter

__all__ = [
    "REPLAY_TIMING_SCHEMA",
    "build_arg_parser",
    "main",
    "parse_source_stdout",
    "replay_source",
]

REPLAY_TIMING_SCHEMA = "proofmesh/antt-crosscheck-source-replay-timing/v1"
DEFAULT_TIMEOUT_SECS = 120.0

_DECL_TOKEN = r"[^\s'`\[\]:]+"
_AXIOM_LIST_RE = re.compile(
    r"^[ \t]*['`]?(?P<decl>" + _DECL_TOKEN + r")['`]?[ \t]+depends on axioms:\s*\[(?P<body>[^\]]*)\]",
    re.MULTILINE,
)
_NO_AXIOM_RE = re.compile(
    r"^[ \t]*['`]?(?P<decl>" + _DECL_TOKEN + r")['`]?[ \t]+does not depend on (?:any )?axioms\b",
    re.MULTILINE,
)
_LOCATION_PREFIX_RE = re.compile(r"^[^\r\n]*?:\d+:\d+:\s*(?P<body>.*)$")


def _normalize_lean_stdout(stdout_text: str) -> str:
    """Keep info/raw message lines, dropping ``error``/``warning``/``note`` header lines.

    Lean CLI location prefixes (``file.lean:12:3: info:``) are stripped so multi-line
    continuation lines rejoin their message cleanly.  Error, warning, and note header
    lines are removed altogether so they are never parsed as ``#check`` or
    ``#print axioms`` receipts nor embedded inside captured type blocks.
    """
    kept: list[str] = []
    for raw_line in stdout_text.split("\n"):
        line = raw_line.rstrip("\r")
        m = _LOCATION_PREFIX_RE.match(line)
        body = m.group("body") if m is not None else line
        stripped_left = body.lstrip(" \t")
        if (
            stripped_left.startswith("error:")
            or stripped_left.startswith("error ")
            or stripped_left.startswith("warning:")
            or stripped_left.startswith("note:")
        ):
            continue
        if m is not None:
            if stripped_left.startswith("info:"):
                kept.append(stripped_left[len("info:"):].lstrip(" \t"))
            else:
                kept.append(body)
        else:
            kept.append(line)
    return "\n".join(kept)


class ReplayPreflightError(ValueError):
    """Pre-run refusal: bad manifest/args, source SHA mismatch, or unsafe out-dir."""


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """Atomically write bytes to ``path`` (temp file in same dir + fsync + os.replace)."""
    path = Path(path)
    if path.is_symlink():
        raise OSError(f"refusing to write through symlink: {path}")
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _atomic_write_json(path: Path, obj: Any) -> str:
    text = json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    _atomic_write_bytes(path, text.encode("utf-8"))
    return text


def _child_max_rss_kb() -> int | None:
    """Return RUSAGE_CHILDREN max RSS in KiB if available (cumulative high-water mark)."""
    if _resource is None:
        return None
    try:
        rss = int(_resource.getrusage(_resource.RUSAGE_CHILDREN).ru_maxrss)
    except (AttributeError, OSError, ValueError):
        return None
    if rss < 0:
        return None
    if sys.platform == "darwin":
        return int(math.ceil(rss / 1024))
    return rss


def parse_source_stdout(stdout_text: str, declarations: list[str]) -> dict[str, dict[str, Any]]:
    """Pair each declaration's ``#check`` block with its following ``#print axioms`` receipt.

    Lean 4.36 ``#check <decl>`` pretty-prints ``<decl>`` followed by binders / ``have`` /
    ``let`` / ``: type`` across multiple lines, with no colon immediately after the name.
    A complete pair for ``decl`` consists of:
      1. a line starting with ``decl`` (optionally quoted, followed by space/colon/EOL,
         never an axiom-receipt line and never an error/warning/note header), and
      2. the **next** ``#print axioms`` receipt after that start being for the **same**
         ``decl`` (allowing multi-line axiom lists), with no intervening ``#check``
         start of another group declaration in between,
    and a non-empty captured type block between them.

    Returns ``decl -> {"type_text": str | None, "axioms": list[str] | None}``.
    When several complete pairs exist for ``decl``, the **last complete pair** wins (our
    appended directives sit at EOF, after any ``#print axioms`` already inside source).
    When no complete pair exists, both ``type_text`` and ``axioms`` are ``None`` — a
    ``#check`` block missing its matching axiom tail is never treated as complete.
    ``axioms == []`` means an explicit zero-axioms receipt was parsed.
    """
    text = _normalize_lean_stdout(stdout_text)

    # Pre-collect all axiom receipts in stdout order (multi-line lists supported).
    axiom_matches: list[tuple[int, int, str, list[str]]] = []
    for match in _AXIOM_LIST_RE.finditer(text):
        body = match.group("body")
        items = [part.strip() for part in body.split(",") if part.strip()]
        axiom_matches.append((match.start(), match.end(), match.group("decl"), sorted(set(items))))
    for match in _NO_AXIOM_RE.finditer(text):
        axiom_matches.append((match.start(), match.end(), match.group("decl"), []))
    axiom_matches.sort(key=lambda item: (item[0], item[1]))
    axiom_starts = [item[0] for item in axiom_matches]
    axiom_start_set = set(axiom_starts)

    # Pre-collect #check start positions per declaration (start boundary: space/colon/EOL).
    check_starts_by_decl: dict[str, list[int]] = {}
    all_check_starts: list[int] = []
    for decl in dict.fromkeys(declarations):
        check_re = re.compile(
            r"^[ \t]*['`]?" + re.escape(decl) + r"['`]?(?=[ \t:]|$)",
            re.MULTILINE,
        )
        positions = sorted(
            {m.start() for m in check_re.finditer(text) if m.start() not in axiom_start_set}
        )
        check_starts_by_decl[decl] = positions
        all_check_starts.extend(positions)
    all_check_starts = sorted(set(all_check_starts))

    result: dict[str, dict[str, Any]] = {}
    for decl in declarations:
        best_pair: tuple[str, list[str]] | None = None
        for start in check_starts_by_decl.get(decl, []):
            idx = bisect.bisect_right(axiom_starts, start)
            if idx >= len(axiom_matches):
                continue  # no axiom tail at all after this #check start
            ax_start, _ax_end, ax_decl, ax_list = axiom_matches[idx]
            if ax_decl != decl:
                continue  # immediately next axiom receipt is for a different declaration
            next_check_idx = bisect.bisect_right(all_check_starts, start)
            if (
                next_check_idx < len(all_check_starts)
                and all_check_starts[next_check_idx] < ax_start
            ):
                continue  # another #check block intervened before the axiom receipt
            type_block = text[start:ax_start].strip()
            # A declaration name followed by an axiom line is not a #check receipt;
            # every elaborated type has a colon (possibly after several binders).
            if not type_block or ":" not in type_block:
                continue
            best_pair = (type_block, list(ax_list))

        if best_pair is not None:
            result[decl] = {"type_text": best_pair[0], "axioms": best_pair[1]}
        else:
            result[decl] = {"type_text": None, "axioms": None}
    return result


def _check_out_dir_available(out_dir: Path) -> None:
    if out_dir.is_symlink():
        raise ReplayPreflightError(f"refusing symlink --out-dir: {out_dir}")
    if out_dir.exists():
        if not out_dir.is_dir():
            raise ReplayPreflightError(f"--out-dir exists and is not a directory: {out_dir}")
        if next(out_dir.iterdir(), None) is not None:
            raise ReplayPreflightError(
                f"--out-dir already exists and is non-empty (refusing to overwrite): {out_dir}"
            )


def _resolve_source_file(rel_path: str, manifest_dir: Path, source_root: Path | None) -> Path | None:
    if source_root is not None:
        candidates = [source_root / rel_path]
    else:
        candidates = [Path.cwd() / rel_path, manifest_dir / rel_path]
    seen: set[str] = set()
    for cand in candidates:
        key = str(cand.absolute())
        if key in seen:
            continue
        seen.add(key)
        if cand.is_file():
            return cand.resolve()
    return None


def _build_executed_source(raw_source: bytes, group_samples: list[dict[str, Any]]) -> bytes:
    parts: list[bytes] = [raw_source]
    if not raw_source.endswith(b"\n"):
        parts.append(b"\n")
    parts.append(b"\n-- Begin AnTT crosscheck source replay directives\n")
    for sample in sorted(group_samples, key=lambda s: s["sample_id"]):
        decl = sample["declaration"]
        parts.append(f"#check {decl}\n#print axioms {decl}\n".encode("utf-8"))
    parts.append(b"-- End AnTT crosscheck source replay directives\n")
    return b"".join(parts)


def _run_one_group(
    *,
    group_dir: Path,
    executed_bytes: bytes,
    lean_argv0: str,
    timeout_secs: float,
    env: dict[str, str],
) -> dict[str, Any]:
    """Run one group subprocess, returning process outcome and writing raw logs."""
    lean_file = group_dir / "source.lean"
    _atomic_write_bytes(lean_file, executed_bytes)
    argv = [lean_argv0, str(lean_file.resolve())]

    stdout_bytes = b""
    stderr_bytes = b""
    returncode: int | None = None
    timed_out = False
    launch_error: str | None = None

    start = time.monotonic()
    try:
        proc = subprocess.Popen(
            argv,
            cwd=str(group_dir),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=(os.name == "posix"),
        )
    except (FileNotFoundError, PermissionError, NotADirectoryError, OSError) as exc:
        duration_ms = max(0, int(round((time.monotonic() - start) * 1000)))
        launch_error = f"{type(exc).__name__}: {exc}"
        stderr_bytes = launch_error.encode("utf-8")
        max_rss_kb = _child_max_rss_kb()
        tool_missing = True
    else:
        tool_missing = False
        try:
            stdout_bytes, stderr_bytes = proc.communicate(timeout=timeout_secs)
            returncode = proc.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            if os.name == "posix":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    proc.kill()
            else:  # pragma: no cover - non-POSIX fallback
                proc.kill()
            try:
                stdout_bytes, stderr_bytes = proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:  # pragma: no cover - defensive drain
                stdout_bytes, stderr_bytes = b"", b""
            returncode = proc.returncode
        duration_ms = max(0, int(round((time.monotonic() - start) * 1000)))
        max_rss_kb = _child_max_rss_kb()

    _atomic_write_bytes(group_dir / "stdout.log", stdout_bytes)
    _atomic_write_bytes(group_dir / "stderr.log", stderr_bytes)

    return {
        "argv": argv,
        "duration_ms": duration_ms,
        "max_rss_kb": max_rss_kb,
        "exit_code": returncode,
        "timed_out": timed_out,
        "tool_missing": tool_missing,
        "launch_error": launch_error,
        "stdout_bytes": stdout_bytes,
        "stderr_bytes": stderr_bytes,
        "source_lean_sha256": _sha256_bytes(executed_bytes),
        "stdout_log_sha256": _sha256_bytes(stdout_bytes),
        "stderr_log_sha256": _sha256_bytes(stderr_bytes),
    }


def replay_source(
    manifest_path: str | os.PathLike[str],
    lean: str,
    out_dir: str | os.PathLike[str],
    *,
    lean_paths: list[str] | None = None,
    timeout_secs: float = DEFAULT_TIMEOUT_SECS,
    source_root: str | os.PathLike[str] | None = None,
) -> tuple[int, dict[str, Any], dict[str, Any]]:
    """Execute the source replay and return ``(exit_code, summary, timing_summary)``.

    Raises :class:`ReplayPreflightError` on pre-run refusals (before ``out-dir`` creation
    or process execution).
    """
    if not isinstance(lean, str) or not lean.strip():
        raise ReplayPreflightError("--lean must be a non-empty path")
    if isinstance(timeout_secs, bool) or not isinstance(timeout_secs, (int, float)):
        raise ReplayPreflightError("--timeout-secs must be a positive number")
    if not math.isfinite(timeout_secs) or timeout_secs <= 0:
        raise ReplayPreflightError("--timeout-secs must be finite and > 0")

    manifest_file = Path(manifest_path).resolve()
    try:
        manifest = _adapter.load_manifest(manifest_file)
    except _adapter.CrosscheckError as exc:
        raise ReplayPreflightError(f"invalid manifest: {exc}") from exc
    manifest_digest = _adapter.manifest_sha256(manifest)

    out_path = Path(out_dir)
    _check_out_dir_available(out_path)

    # Group by (category, source.path), deterministic lexicographic order.
    buckets: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for sample in manifest["samples"]:
        buckets[(sample["category"], sample["source"]["path"])].append(sample)
    sorted_keys = sorted(buckets.keys())

    # Preflight disk SHA-256 binding for ALL groups before creating out-dir or running.
    resolved_sources: dict[tuple[str, str], tuple[Path, bytes, str]] = {}
    preflight_errors: list[str] = []
    root_arg = Path(source_root) if source_root is not None else None
    for key in sorted_keys:
        rel_path = key[1]
        group_samples = buckets[key]
        disk_file = _resolve_source_file(rel_path, manifest_file.parent, root_arg)
        if disk_file is None:
            preflight_errors.append(f"source file not found on disk for {rel_path!r} (group {key})")
            continue
        raw = disk_file.read_bytes()
        actual_sha = _sha256_bytes(raw)
        for sample in group_samples:
            expected_sha = sample["source"]["sha256"]
            if actual_sha != expected_sha:
                preflight_errors.append(
                    f"source SHA-256 mismatch for {sample['sample_id']} ({rel_path}): "
                    f"expected {expected_sha}, got {actual_sha}"
                )
        resolved_sources[key] = (disk_file, raw, actual_sha)
    if preflight_errors:
        raise ReplayPreflightError("source binding preflight failed; refusing to run:\n  - " + "\n  - ".join(preflight_errors))

    # Resolve executable path for logging/Popen; bare command names stay PATH-resolvable.
    if os.sep in lean or (os.altsep and os.altsep in lean) or Path(lean).exists():
        lean_argv0 = str(Path(lean).resolve())
    else:
        lean_argv0 = lean

    env = dict(os.environ)
    flat_lean_paths = [p for p in (lean_paths or []) if isinstance(p, str) and p != ""]
    if flat_lean_paths:
        env["LEAN_PATH"] = os.pathsep.join(flat_lean_paths)

    out_path.mkdir(parents=True, exist_ok=True)

    all_receipts: list[dict[str, Any]] = []
    timing_groups: list[dict[str, Any]] = []
    total_start = time.monotonic()

    for index, key in enumerate(sorted_keys):
        category, rel_source_path = key
        group_id = f"g{index:02d}_{category}"
        group_dir = out_path / "groups" / group_id
        group_dir.mkdir(parents=True, exist_ok=False)

        group_samples = sorted(buckets[key], key=lambda s: s["sample_id"])
        disk_file, raw_source, actual_sha = resolved_sources[key]
        executed_bytes = _build_executed_source(raw_source, group_samples)

        proc_info = _run_one_group(
            group_dir=group_dir,
            executed_bytes=executed_bytes,
            lean_argv0=lean_argv0,
            timeout_secs=float(timeout_secs),
            env=env,
        )

        decls = [s["declaration"] for s in group_samples]
        try:
            stdout_text = proc_info["stdout_bytes"].decode("utf-8")
        except UnicodeDecodeError:
            stdout_text = proc_info["stdout_bytes"].decode("utf-8", errors="replace")
        parsed = parse_source_stdout(stdout_text, decls)

        declarations_report: list[dict[str, Any]] = []
        group_status_counts: dict[str, int] = defaultdict(int)
        stage_base: dict[str, Any] = {"duration_ms": proc_info["duration_ms"]}
        if proc_info["max_rss_kb"] is not None:
            stage_base["max_rss_kb"] = proc_info["max_rss_kb"]
        if isinstance(proc_info["exit_code"], int):
            stage_base["exit_code"] = proc_info["exit_code"]
        if proc_info["tool_missing"] is False:
            stage_base["command"] = proc_info["argv"]
        stage_base["log_sha256"] = proc_info["stdout_log_sha256"]

        for sample in group_samples:
            decl = sample["declaration"]
            info = parsed[decl]
            type_text = info["type_text"]
            axioms = info["axioms"]

            reason: str | None = None
            observed_axioms: list[str] | None = None
            if proc_info["tool_missing"]:
                status = "missing"
                reason = "tool_missing"
            elif proc_info["timed_out"]:
                status = "timeout"
                reason = "timeout"
            elif proc_info["exit_code"] != 0:
                status = "failed"
                reason = "exit_nonzero"
            elif type_text is None or axioms is None:
                status = "failed"
                reason = "missing_source_pair"
            else:
                status = "passed"
                observed_axioms = list(axioms)

            sl_stage = dict(stage_base)
            sl_stage["status"] = status
            if reason is not None:
                sl_stage["reason"] = reason
            if observed_axioms is not None:
                sl_stage["axioms"] = observed_axioms

            receipt = _adapter.build_receipt(
                sample_id=sample["sample_id"],
                manifest_sha256=manifest_digest,
                source_sha256=sample["source"]["sha256"],
                source_lean=sl_stage,
                translation={"status": "missing", "reason": "not_run"},
                antt={"status": "missing", "reason": "not_run"},
                semantic={"status": "unknown", "evidence": "none"},
            )
            _adapter.validate_receipt(receipt, manifest)
            all_receipts.append(receipt)

            group_status_counts[status] += 1
            declarations_report.append(
                {
                    "sample_id": sample["sample_id"],
                    "declaration": decl,
                    "source_lean_status": status,
                    "reason": reason,
                    "observed_type": type_text,
                    "observed_axioms": observed_axioms if observed_axioms is not None else axioms,
                    "check_parseable": type_text is not None,
                    "axioms_parseable": axioms is not None,
                }
            )

        group_summary = {
            "group_id": group_id,
            "category": category,
            "source_path": rel_source_path,
            "manifest_source_sha256": group_samples[0]["source"]["sha256"],
            "disk_source_path": str(disk_file),
            "disk_source_sha256": actual_sha,
            "sample_ids": [s["sample_id"] for s in group_samples],
            "source_lean_status_counts": dict(sorted(group_status_counts.items())),
            "declarations": declarations_report,
            "run": {
                "command": proc_info["argv"],
                "exit_code": proc_info["exit_code"],
                "timed_out": proc_info["timed_out"],
                "tool_missing": proc_info["tool_missing"],
                "launch_error": proc_info["launch_error"],
                "duration_ms": proc_info["duration_ms"],
                "max_rss_kb": proc_info["max_rss_kb"],
                "source_lean_sha256": proc_info["source_lean_sha256"],
                "stdout_log_sha256": proc_info["stdout_log_sha256"],
                "stderr_log_sha256": proc_info["stderr_log_sha256"],
            },
        }
        _atomic_write_json(group_dir / "group_summary.json", group_summary)

        timing_groups.append(
            {
                "group_id": group_id,
                "category": category,
                "source_path": rel_source_path,
                "duration_ms": proc_info["duration_ms"],
                "max_rss_kb": proc_info["max_rss_kb"],
                "exit_code": proc_info["exit_code"],
                "timed_out": proc_info["timed_out"],
                "tool_missing": proc_info["tool_missing"],
            }
        )

    # Validate uniqueness/binding and write JSONL atomically through adapter.
    _adapter.write_receipts(out_path / "receipts.jsonl", all_receipts, manifest)
    summary = _adapter.summarize(manifest, all_receipts)
    _atomic_write_json(out_path / "summary.json", summary)

    total_duration_ms = max(0, int(round((time.monotonic() - total_start) * 1000)))
    timing_summary = {
        "schema": REPLAY_TIMING_SCHEMA,
        "manifest_sha256": manifest_digest,
        "groups_total": len(timing_groups),
        "total_duration_ms": total_duration_ms,
        "groups": timing_groups,
    }
    _atomic_write_json(out_path / "timing.json", timing_summary)

    exit_code = 0 if summary["source_passed"] == 20 and summary["total"] == 20 else 1
    return exit_code, summary, timing_summary


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m research.antt_crosscheck.replay_source",
        description="Replay source-side Lean #check / #print axioms and emit adapter receipts (never runs AnTT).",
    )
    parser.add_argument("--manifest", required=True, help="Path to adapter manifest JSON.")
    parser.add_argument("--lean", required=True, help="Explicit Lean executable path/command.")
    parser.add_argument("--out-dir", required=True, help="New (or existing empty) output directory.")
    parser.add_argument(
        "--lean-path",
        action="append",
        nargs="+",
        default=None,
        help="LEAN_PATH entries (repeatable or space-separated; overrides env LEAN_PATH when given).",
    )
    parser.add_argument(
        "--timeout-secs",
        type=float,
        default=DEFAULT_TIMEOUT_SECS,
        help=f"Per-group timeout in seconds (default {DEFAULT_TIMEOUT_SECS:g}).",
    )
    parser.add_argument(
        "--source-root",
        default=None,
        help="Root directory for resolving relative manifest source.path (default: cwd, then manifest dir).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    flat_lean_paths = [item for sub in (args.lean_path or []) for item in sub]
    out_path = Path(args.out_dir)
    try:
        exit_code, summary, _timing = replay_source(
            args.manifest,
            args.lean,
            args.out_dir,
            lean_paths=flat_lean_paths,
            timeout_secs=args.timeout_secs,
            source_root=args.source_root,
        )
    except ReplayPreflightError as exc:
        sys.stderr.write(f"preflight refused: {exc}\n")
        return 2
    except (OSError, UnicodeError) as exc:
        sys.stderr.write(f"I/O error: {exc}\n")
        return 1
    except _adapter.CrosscheckError as exc:
        sys.stderr.write(f"adapter validation error: {exc}\n")
        return 2

    sys.stdout.write(
        json.dumps(summary, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())

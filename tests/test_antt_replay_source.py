"""Unit tests for research.antt_crosscheck.replay_source using fake Lean executables."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from research.antt_crosscheck.adapter import (  # noqa: E402
    MANIFEST_SCHEMA,
    RATTLE_COMMIT,
    load_receipts,
    manifest_sha256,
    summarize,
)

CATEGORIES = ("prime", "convolution", "sieve", "conditional", "multi_premise")

FAKE_LEAN_SCRIPT = r'''#!@PYTHON@
import json
import os
from pathlib import Path
import sys
import time

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")

cfg = json.loads(Path(os.environ["FAKE_LEAN_CONFIG"]).read_text(encoding="utf-8"))
argv = sys.argv[1:]
lean_files = [a for a in argv if a.endswith(".lean")]
if not lean_files:
    sys.stderr.write("fake lean: no .lean file argument\n")
    sys.exit(64)
lean_file = Path(lean_files[-1])

trace_dir = cfg.get("trace_dir")
if trace_dir:
    trace = {
        "argv": sys.argv,
        "cwd": os.getcwd(),
        "lean_path": os.environ.get("LEAN_PATH"),
        "lean_file": str(lean_file),
    }
    Path(trace_dir, f"call_{os.getpid()}.json").write_text(json.dumps(trace), encoding="utf-8")

text = lean_file.read_text(encoding="utf-8")
directives = []
for raw_line in text.splitlines():
    line = raw_line.strip()
    if line.startswith("#check "):
        directives.append(("check", line[len("#check "):].strip()))
    elif line.startswith("#print axioms "):
        directives.append(("axioms", line[len("#print axioms "):].strip()))

mode = cfg.get("mode", "ok")
if mode == "sleep":
    sleep_secs = float(cfg.get("sleep_secs", 5.0))
    if os.name == "nt":
        # On Windows replay_source launches the .cmd shim, so this process is a
        # child of cmd.exe rather than of replay_source.  If the shim is killed
        # on timeout, exit promptly instead of keeping the inherited pipes open.
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(0x00100000, False, os.getppid())  # SYNCHRONIZE
        deadline = time.monotonic() + sleep_secs
        while time.monotonic() < deadline:
            if not handle or kernel32.WaitForSingleObject(handle, 100) == 0:
                break
        if handle:
            kernel32.CloseHandle(handle)
    else:
        time.sleep(sleep_secs)
    sys.exit(0)

if mode == "exit_fail":
    # Emit partial output for one declaration, then fail the process.
    for kind, decl in directives[:2]:
        if kind == "check":
            print(f"{decl} : PartialType")
        else:
            print(f"'{decl}' depends on axioms: [propext]")
    sys.stderr.write("fake lean compile error\n")
    sys.exit(1)

if cfg.get("emit_noise"):
    print("fake Lean 4.12.0 banner (not a directive receipt)")
    sys.stderr.write("fake lean informational warning\n")

omit_axioms = set(cfg.get("omit_axioms_for", []))
omit_checks = set(cfg.get("omit_checks_for", []))
axiom_map = cfg.get("axioms", {})
type_map = cfg.get("types", {})

if cfg.get("multiline_style"):
    # Simulate standalone #print axioms already inside the original source file.
    decls_only = [d for kind, d in directives if kind == "axioms"]
    for d in decls_only:
        print(f"'{d}' depends on axioms: [sorryAx]")
    cli_prefix = cfg.get("cli_prefix", False)
    out_lines = []
    for kind, decl in directives:
        if kind == "check":
            if decl in omit_checks:
                continue
            out_lines.append(f"{decl} {{N p q : ℕ}}")
            out_lines.append(f"  (h₁ : N ≥ 4) (h₂ : p + q = N)")
            out_lines.append(f"  : 4 ≤ N")
        else:
            if decl in omit_axioms:
                continue
            axioms = axiom_map.get(decl)
            if axioms and len(axioms) > 1:
                out_lines.append(f"'{decl}' depends on axioms: [{axioms[0]},")
                for ax in axioms[1:-1]:
                    out_lines.append(f" {ax},")
                out_lines.append(f" {axioms[-1]}]")
            elif axioms:
                out_lines.append(f"'{decl}' depends on axioms: [{axioms[0]}]")
            else:
                out_lines.append(f"'{decl}' does not depend on any axioms")
    for idx, ln in enumerate(out_lines, start=100):
        if cli_prefix and not ln.startswith(" ") and not ln.startswith("]"):
            # Prefix message head lines; continuation lines stay unprefixed like real Lean CLI.
            print(f"source.lean:{idx}:1: info: {ln}")
        else:
            print(ln)
    sys.exit(0)

for kind, decl in directives:
    if kind == "check":
        if decl in omit_checks:
            continue
        typ = type_map.get(decl, f"∀ n : ℕ, {decl}_type n")
        print(f"{decl} : {typ}")
    else:
        if decl in omit_axioms:
            continue
        axioms = axiom_map.get(decl)
        if axioms:
            print(f"'{decl}' depends on axioms: [{', '.join(axioms)}]")
        else:
            print(f"'{decl}' does not depend on any axioms")
sys.exit(0)
'''


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class SourceLayout:
    def __init__(self, root: Path, shared_path: bool = False) -> None:
        self.root = root
        self.source_root = root / "source_root"
        self.source_root.mkdir(parents=True)
        self.trace_dir = root / "trace"
        self.trace_dir.mkdir()
        fake_lean_script = root / "fake_lean.py"
        fake_lean_script.write_text(
            FAKE_LEAN_SCRIPT.replace("@PYTHON@", sys.executable),
            encoding="utf-8",
        )
        if os.name == "nt":
            # Windows cannot launch a shebang script directly (the real Lean is a
            # native lean.exe).  Use a batch shim so the Python test double is
            # directly executable by replay_source exactly like a real Lean binary,
            # without weakening the production Lean invocation.
            self.fake_lean = root / "fake_lean.cmd"
            self.fake_lean.write_text(
                f'@"{sys.executable}" "{fake_lean_script}" %*\r\n',
                encoding="mbcs",
            )
        else:
            self.fake_lean = fake_lean_script
            self.fake_lean.chmod(0o755)

        self.raw_sources: dict[str, bytes] = {}
        samples: list[dict] = []
        for category in CATEGORIES:
            for i in range(4):
                sample_id = f"{category}-{i}"
                rel_path = (
                    "Shared/Combined.lean"
                    if shared_path
                    else f"MathBench/{category}/Category.lean"
                )
                expected_axioms = ["propext", "Classical.choice"] if i % 2 == 0 else []
                samples.append(
                    {
                        "sample_id": sample_id,
                        "category": category,
                        "declaration": f"MathBench.{category}.theorem_{i}",
                        "type": f"∀ n : ℕ, {category}_Pred {i} n → n ≥ {i}",
                        "definition_dependencies": [f"MathBench.{category}.aux"],
                        "expected_axioms": expected_axioms,
                        "source": {
                            "repo": "Example/source-repo",
                            "commit": "0123456789abcdef0123456789abcdef01234567",
                            "path": rel_path,
                            "sha256": "",  # filled after writing files
                            "lean_toolchain": "leanprover/lean4:v4.12.0",
                            "mathlib_rev": "89abcdef0123456789abcdef0123456789abcdef",
                        },
                    }
                )

        if shared_path:
            content = b"-- shared source header\ndef shared_helper : Nat := 1\n"
            full = self.source_root / "Shared" / "Combined.lean"
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_bytes(content)
            self.raw_sources["Shared/Combined.lean"] = content
            for s in samples:
                s["source"]["sha256"] = sha256_hex(content)
        else:
            for s in samples:
                rel_path = s["source"]["path"]
                if rel_path not in self.raw_sources:
                    content = f"-- Lean source for {rel_path}\ndef base_value : Nat := 42\n".encode("utf-8")
                    full = self.source_root / rel_path
                    full.parent.mkdir(parents=True, exist_ok=True)
                    full.write_bytes(content)
                    self.raw_sources[rel_path] = content
                s["source"]["sha256"] = sha256_hex(self.raw_sources[rel_path])

        self.manifest: dict = {
            "schema": MANIFEST_SCHEMA,
            "experiment_id": "issue-55-source-replay-test",
            "rattle_commit": RATTLE_COMMIT,
            "samples": samples,
        }
        self.manifest_path = root / "manifest.json"
        self.manifest_path.write_text(
            json.dumps(self.manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def snapshot_source_tree(self) -> dict[str, tuple[bytes, int]]:
        snap: dict[str, tuple[bytes, int]] = {}
        for p in sorted(self.source_root.rglob("*")):
            if p.is_file():
                snap[str(p.relative_to(self.source_root))] = (p.read_bytes(), p.stat().st_mtime_ns)
        return snap

    def write_config(self, cfg: dict, name: str = "fake_cfg.json") -> Path:
        full = {"trace_dir": str(self.trace_dir), **cfg}
        p = self.root / name
        p.write_text(json.dumps(full), encoding="utf-8")
        return p

    def default_axiom_map(self) -> dict[str, list[str]]:
        return {s["declaration"]: list(s["expected_axioms"]) for s in self.manifest["samples"]}

    def run_cli(
        self,
        out_dir: Path,
        *,
        lean: Path | str | None = None,
        manifest_path: Path | None = None,
        extra_args: list[str] | None = None,
        cwd: Path | None = None,
        env_extra: dict[str, str | None] | None = None,
        timeout: float = 60.0,
    ) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env.pop("LEAN_PATH", None)
        env["PYTHONPATH"] = str(REPO_ROOT) + (
            os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
        )
        for k, v in (env_extra or {}).items():
            if v is None:
                env.pop(k, None)
            else:
                env[k] = v

        args = [
            sys.executable,
            "-m",
            "research.antt_crosscheck.replay_source",
            "--manifest",
            str(manifest_path or self.manifest_path),
            "--lean",
            str(lean if lean is not None else self.fake_lean),
            "--out-dir",
            str(out_dir),
        ]
        args.extend(extra_args or [])
        return subprocess.run(
            args,
            cwd=str(cwd if cwd is not None else REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
        )

    def trace_calls(self) -> list[dict]:
        return [
            json.loads(p.read_text(encoding="utf-8"))
            for p in sorted(self.trace_dir.glob("call_*.json"))
        ]


def assert_targets_never_faked(test: unittest.TestCase, receipts: list[dict]) -> None:
    test.assertEqual(len(receipts), 20)
    for r in receipts:
        test.assertEqual(r["translation"], {"status": "missing", "reason": "not_run"})
        test.assertEqual(r["antt"], {"status": "missing", "reason": "not_run"})
        test.assertEqual(r["semantic"], {"status": "unknown", "evidence": "none"})


class ReplaySourceSuccessTests(unittest.TestCase):
    def test_full_success_20_receipts_5_groups_logs_axioms_and_stability(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            layout = SourceLayout(tdir)
            cfg_path = layout.write_config(
                {"mode": "ok", "axioms": layout.default_axiom_map(), "emit_noise": True}
            )
            before_sources = layout.snapshot_source_tree()
            out1 = tdir / "out1"

            proc1 = layout.run_cli(
                out1,
                extra_args=["--source-root", str(layout.source_root), "--lean-path", str(tdir / "lp_a")],
                env_extra={"FAKE_LEAN_CONFIG": str(cfg_path), "LEAN_PATH": "/should/be/overridden"},
            )
            self.assertEqual(proc1.returncode, 0, proc1.stderr)

            # Original source files untouched (bytes, mtimes, and directory entries).
            self.assertEqual(layout.snapshot_source_tree(), before_sources)

            # 5 group dirs, each with copied source + directives, raw logs, group summary.
            groups_root = out1 / "groups"
            self.assertTrue(groups_root.is_dir())
            group_dirs = sorted(p for p in groups_root.iterdir() if p.is_dir())
            self.assertEqual(len(group_dirs), 5)
            all_decls_in_copied = 0
            for gdir in group_dirs:
                for fname in ("source.lean", "stdout.log", "stderr.log", "group_summary.json"):
                    self.assertTrue((gdir / fname).is_file(), f"missing {fname} in {gdir}")
                gsum = json.loads((gdir / "group_summary.json").read_text(encoding="utf-8"))
                self.assertEqual(len(gsum["sample_ids"]), 4)
                self.assertEqual(gsum["source_lean_status_counts"], {"passed": 4})
                self.assertIn("duration_ms", gsum["run"])
                self.assertIn("max_rss_kb", gsum["run"])
                if gsum["run"]["max_rss_kb"] is not None:
                    self.assertIsInstance(gsum["run"]["max_rss_kb"], int)
                    self.assertGreaterEqual(gsum["run"]["max_rss_kb"], 0)

                rel_path = gsum["source_path"]
                executed = (gdir / "source.lean").read_bytes()
                self.assertTrue(executed.startswith(layout.raw_sources[rel_path]))
                executed_text = executed.decode("utf-8")
                for sid in gsum["sample_ids"]:
                    decl = next(s["declaration"] for s in layout.manifest["samples"] if s["sample_id"] == sid)
                    self.assertIn(f"#check {decl}\n", executed_text)
                    self.assertIn(f"#print axioms {decl}\n", executed_text)
                    all_decls_in_copied += 1
                self.assertIn(b"depends on axioms", (gdir / "stdout.log").read_bytes())
                self.assertIn(b"fake lean informational warning", (gdir / "stderr.log").read_bytes())
            self.assertEqual(all_decls_in_copied, 20)

            # Receipts load cleanly via adapter with manifest binding.
            receipts = load_receipts(out1 / "receipts.jsonl", layout.manifest)
            self.assertEqual(len(receipts), 20)
            assert_targets_never_faked(self, receipts)
            by_id = {r["sample_id"]: r for r in receipts}
            for sample in layout.manifest["samples"]:
                sl = by_id[sample["sample_id"]]["source_lean"]
                self.assertEqual(sl["status"], "passed")
                self.assertEqual(sorted(sl["axioms"]), sorted(sample["expected_axioms"]))
                self.assertIsInstance(sl["duration_ms"], (int, float))
                if "max_rss_kb" in sl:
                    self.assertIsInstance(sl["max_rss_kb"], int)
                    self.assertGreaterEqual(sl["max_rss_kb"], 0)

            # Deterministic summary matches adapter.summarize and has no timing fields.
            summary_file_text = (out1 / "summary.json").read_text(encoding="utf-8")
            summary_file = json.loads(summary_file_text)
            self.assertEqual(summary_file, summarize(layout.manifest, receipts))
            self.assertEqual(json.loads(proc1.stdout), summary_file)
            self.assertEqual(summary_file["total"], 20)
            self.assertEqual(summary_file["source_passed"], 20)
            self.assertEqual(summary_file["target_passed"], 0)
            self.assertEqual(summary_file["translatable"], 0)
            self.assertEqual(summary_file["unknown"], 20)
            self.assertEqual(summary_file["semantic_evidenced"], 0)
            self.assertNotIn("duration_ms", summary_file_text)
            self.assertNotIn("max_rss_kb", summary_file_text)

            # Timing is kept in separate timing.json.
            timing = json.loads((out1 / "timing.json").read_text(encoding="utf-8"))
            self.assertEqual(len(timing["groups"]), 5)
            self.assertTrue(all("duration_ms" in g and "max_rss_kb" in g for g in timing["groups"]))

            # Traces: exactly 5 invocations, explicit --lean used, LEAN_PATH set from --lean-path.
            traces1 = layout.trace_calls()
            self.assertEqual(len(traces1), 5)
            expected_lp = str(tdir / "lp_a")
            for tr in traces1:
                self.assertEqual(tr["lean_path"], expected_lp)
                self.assertTrue(str(tr["lean_file"]).endswith("source.lean"))

            # Second run: default LEAN_PATH inherited; multi-form --lean-path tested below.
            for p in layout.trace_dir.glob("call_*.json"):
                p.unlink()
            out2 = tdir / "out2"
            proc2 = layout.run_cli(
                out2,
                extra_args=["--source-root", str(layout.source_root)],
                env_extra={"FAKE_LEAN_CONFIG": str(cfg_path), "LEAN_PATH": "/inherited/lean/path"},
            )
            self.assertEqual(proc2.returncode, 0, proc2.stderr)
            traces2 = layout.trace_calls()
            self.assertEqual(len(traces2), 5)
            for tr in traces2:
                self.assertEqual(tr["lean_path"], "/inherited/lean/path")

            # Stable summary byte-identical across runs; timing independent.
            self.assertEqual(
                (out1 / "summary.json").read_bytes(),
                (out2 / "summary.json").read_bytes(),
            )
            receipts2 = load_receipts(out2 / "receipts.jsonl", layout.manifest)
            self.assertEqual(summarize(layout.manifest, receipts2), summary_file)

            # Mixed --lean-path forms: --lean-path A B --lean-path C -> os.pathsep join of A,B,C.
            for p in layout.trace_dir.glob("call_*.json"):
                p.unlink()
            out3 = tdir / "out3"
            proc3 = layout.run_cli(
                out3,
                extra_args=[
                    "--source-root",
                    str(layout.source_root),
                    "--lean-path",
                    "/lp/one",
                    "/lp/two",
                    "--lean-path",
                    "/lp/three",
                ],
                env_extra={"FAKE_LEAN_CONFIG": str(cfg_path)},
            )
            self.assertEqual(proc3.returncode, 0, proc3.stderr)
            for tr in layout.trace_calls():
                self.assertEqual(tr["lean_path"], os.pathsep.join(["/lp/one", "/lp/two", "/lp/three"]))

    def test_cwd_relative_source_resolution_and_shared_source_across_categories(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            # All 5 categories point to the SAME source.path -> 5 distinct (category, path) groups.
            layout = SourceLayout(tdir, shared_path=True)
            cfg_path = layout.write_config({"mode": "ok", "axioms": layout.default_axiom_map()})
            # Do NOT pass --source-root: resolve relative to cwd (set cwd=source_root with PYTHONPATH).
            out_dir = tdir / "out_shared"
            proc = layout.run_cli(
                out_dir,
                cwd=layout.source_root,
                env_extra={"FAKE_LEAN_CONFIG": str(cfg_path)},
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            group_dirs = sorted(p for p in (out_dir / "groups").iterdir() if p.is_dir())
            self.assertEqual(len(group_dirs), 5)
            categories_seen = set()
            for gdir in group_dirs:
                gsum = json.loads((gdir / "group_summary.json").read_text(encoding="utf-8"))
                categories_seen.add(gsum["category"])
                self.assertEqual(gsum["source_path"], "Shared/Combined.lean")
            self.assertEqual(categories_seen, set(CATEGORIES))

            receipts = load_receipts(out_dir / "receipts.jsonl", layout.manifest)
            self.assertEqual(len(receipts), 20)
            assert_targets_never_faked(self, receipts)
            self.assertTrue(all(r["source_lean"]["status"] == "passed" for r in receipts))

    def test_axiom_mismatch_reported_by_adapter(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            layout = SourceLayout(tdir)
            amap = layout.default_axiom_map()
            target_decl = layout.manifest["samples"][0]["declaration"]
            amap[target_decl] = ["sorryAx"]  # differs from manifest expected_axioms
            cfg_path = layout.write_config({"mode": "ok", "axioms": amap})
            out_dir = tdir / "out_mismatch"
            proc = layout.run_cli(
                out_dir,
                extra_args=["--source-root", str(layout.source_root)],
                env_extra={"FAKE_LEAN_CONFIG": str(cfg_path)},
            )
            # Process succeeded and axiom receipt parsed -> source status passed; adapter flags mismatch.
            self.assertEqual(proc.returncode, 0, proc.stderr)
            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["source_passed"], 20)
            self.assertEqual(summary["additional_findings"], 1)
            row0 = next(r for r in summary["samples"] if r["sample_id"] == layout.manifest["samples"][0]["sample_id"])
            self.assertIn("axiom_mismatch", row0["findings"])
            self.assertIs(row0["axioms_match"], False)


    def test_cli_end_to_end_multiline_lean436_style_with_prior_axioms(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            layout = SourceLayout(tdir)
            cfg_path = layout.write_config(
                {
                    "mode": "ok",
                    "axioms": layout.default_axiom_map(),
                    "multiline_style": True,
                    "cli_prefix": True,
                }
            )
            out_dir = tdir / "out_multiline"
            proc = layout.run_cli(
                out_dir,
                extra_args=["--source-root", str(layout.source_root)],
                env_extra={"FAKE_LEAN_CONFIG": str(cfg_path)},
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)

            receipts = load_receipts(out_dir / "receipts.jsonl", layout.manifest)
            assert_targets_never_faked(self, receipts)
            by_id = {r["sample_id"]: r for r in receipts}
            for sample in layout.manifest["samples"]:
                sl = by_id[sample["sample_id"]]["source_lean"]
                self.assertEqual(sl["status"], "passed", sample["sample_id"])
                self.assertEqual(
                    sorted(sl["axioms"]),
                    sorted(sample["expected_axioms"]),
                    f"axioms must come from appended pair, not earlier sorryAx line: {sample['sample_id']}",
                )
            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["source_passed"], 20)
            self.assertEqual(summary["total"], 20)
            self.assertEqual(summary["unknown"], 20)
            self.assertEqual(summary["additional_findings"], 0)
            # Verify captured full multi-line block recorded in group summaries.
            for gsum_path in sorted(out_dir.glob("groups/*/group_summary.json")):
                gsum = json.loads(gsum_path.read_text(encoding="utf-8"))
                for decl_rep in gsum["declarations"]:
                    self.assertEqual(len(decl_rep["observed_type"].splitlines()), 3)
                    self.assertIn("{N p q : ℕ}", decl_rep["observed_type"])


class ReplaySourceRefusalAndFailureTests(unittest.TestCase):
    def test_source_sha_mismatch_or_missing_file_refuses_without_running(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            layout = SourceLayout(tdir)
            cfg_path = layout.write_config({"mode": "ok", "axioms": layout.default_axiom_map()})

            victim_rel = layout.manifest["samples"][0]["source"]["path"]
            victim = layout.source_root / victim_rel
            victim.write_bytes(victim.read_bytes() + b"\n-- tampered\n")

            out_dir = tdir / "out_refused"
            proc = layout.run_cli(
                out_dir,
                extra_args=["--source-root", str(layout.source_root)],
                env_extra={"FAKE_LEAN_CONFIG": str(cfg_path)},
            )
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("SHA-256 mismatch", proc.stderr)
            self.assertFalse(out_dir.exists(), "out-dir must not be created on SHA mismatch refusal")
            self.assertEqual(layout.trace_calls(), [], "Lean must not run before SHA binding check")

            # Existing non-empty out-dir also left untouched on refusal.
            nonempty = tdir / "already_there"
            nonempty.mkdir()
            (nonempty / "sentinel.txt").write_text("keep me", encoding="utf-8")
            proc2 = layout.run_cli(
                nonempty,
                extra_args=["--source-root", str(layout.source_root)],
                env_extra={"FAKE_LEAN_CONFIG": str(cfg_path)},
            )
            self.assertEqual(proc2.returncode, 2)
            self.assertEqual((nonempty / "sentinel.txt").read_text(encoding="utf-8"), "keep me")
            self.assertEqual([p.name for p in nonempty.iterdir()], ["sentinel.txt"])

            # Missing source file also refuses pre-run.
            victim.unlink()
            out_missing = tdir / "out_missing_src"
            proc3 = layout.run_cli(
                out_missing,
                extra_args=["--source-root", str(layout.source_root)],
                env_extra={"FAKE_LEAN_CONFIG": str(cfg_path)},
            )
            self.assertEqual(proc3.returncode, 2, proc3.stderr)
            self.assertFalse(out_missing.exists())
            self.assertEqual(layout.trace_calls(), [])

    def test_repeat_out_dir_never_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            layout = SourceLayout(tdir)
            cfg_path = layout.write_config({"mode": "ok", "axioms": layout.default_axiom_map()})
            out_dir = tdir / "out_once"

            p1 = layout.run_cli(
                out_dir,
                extra_args=["--source-root", str(layout.source_root)],
                env_extra={"FAKE_LEAN_CONFIG": str(cfg_path)},
            )
            self.assertEqual(p1.returncode, 0, p1.stderr)
            snapshot = {str(p.relative_to(out_dir)): p.read_bytes() for p in out_dir.rglob("*") if p.is_file()}
            self.assertTrue(snapshot)

            p2 = layout.run_cli(
                out_dir,
                extra_args=["--source-root", str(layout.source_root)],
                env_extra={"FAKE_LEAN_CONFIG": str(cfg_path)},
            )
            self.assertEqual(p2.returncode, 2, p2.stderr)
            self.assertIn("non-empty", p2.stderr)
            snapshot_after = {str(p.relative_to(out_dir)): p.read_bytes() for p in out_dir.rglob("*") if p.is_file()}
            self.assertEqual(snapshot_after, snapshot)
            self.assertEqual(len(layout.trace_calls()), 5, "second run must not invoke Lean")

            # Pre-existing EMPTY out-dir is accepted (fresh destination).
            empty_out = tdir / "precreated_empty"
            empty_out.mkdir()
            p3 = layout.run_cli(
                empty_out,
                extra_args=["--source-root", str(layout.source_root)],
                env_extra={"FAKE_LEAN_CONFIG": str(cfg_path)},
            )
            self.assertEqual(p3.returncode, 0, p3.stderr)
            self.assertTrue((empty_out / "receipts.jsonl").is_file())

    def test_missing_tool_emits_20_tool_missing_receipts_and_nonzero_exit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            layout = SourceLayout(tdir)
            out_dir = tdir / "out_no_tool"
            missing_lean = tdir / "no_such_lean_binary"
            proc = layout.run_cli(
                out_dir,
                lean=missing_lean,
                extra_args=["--source-root", str(layout.source_root)],
            )
            self.assertNotEqual(proc.returncode, 0)
            receipts = load_receipts(out_dir / "receipts.jsonl", layout.manifest)
            assert_targets_never_faked(self, receipts)
            for r in receipts:
                self.assertEqual(r["source_lean"]["status"], "missing")
                self.assertEqual(r["source_lean"]["reason"], "tool_missing")
            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary, summarize(layout.manifest, receipts))
            self.assertEqual(summary["total"], 20)
            self.assertEqual(summary["source_passed"], 0)
            self.assertEqual(summary["unknown"], 20)
            self.assertEqual(json.loads(proc.stdout), summary)

    def test_timeout_marks_timeout_and_keeps_20_denominator(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            layout = SourceLayout(tdir)
            cfg_path = layout.write_config({"mode": "sleep", "sleep_secs": 10.0})
            out_dir = tdir / "out_timeout"
            start = time.monotonic()
            proc = layout.run_cli(
                out_dir,
                extra_args=["--source-root", str(layout.source_root), "--timeout-secs", "0.4"],
                env_extra={"FAKE_LEAN_CONFIG": str(cfg_path)},
                timeout=60.0,
            )
            elapsed = time.monotonic() - start
            self.assertLess(elapsed, 30.0, f"timeout did not bound execution: {elapsed:.1f}s")
            self.assertNotEqual(proc.returncode, 0)

            receipts = load_receipts(out_dir / "receipts.jsonl", layout.manifest)
            assert_targets_never_faked(self, receipts)
            for r in receipts:
                self.assertEqual(r["source_lean"]["status"], "timeout")
                self.assertEqual(r["source_lean"]["reason"], "timeout")
            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["total"], 20)
            self.assertEqual(summary["source_passed"], 0)
            self.assertEqual(summary["source_lean_statuses"]["timeout"], 20)
            self.assertEqual(summary["unknown"], 20)

    def test_exit_nonzero_and_parse_failure_never_counted_as_pass(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            # 1) exit non-zero despite partial parseable output -> all failed.
            layout1 = SourceLayout(tdir / "case_exit")
            cfg1 = layout1.write_config({"mode": "exit_fail"})
            out1 = layout1.root / "out"
            p1 = layout1.run_cli(
                out1,
                extra_args=["--source-root", str(layout1.source_root)],
                env_extra={"FAKE_LEAN_CONFIG": str(cfg1)},
            )
            self.assertNotEqual(p1.returncode, 0)
            r1 = load_receipts(out1 / "receipts.jsonl", layout1.manifest)
            assert_targets_never_faked(self, r1)
            self.assertTrue(all(r["source_lean"]["status"] == "failed" for r in r1))
            self.assertTrue(all(r["source_lean"]["reason"] == "exit_nonzero" for r in r1))
            self.assertIn(b"fake lean compile error", (next(out1.glob("groups/*/stderr.log"))).read_bytes())
            s1 = json.loads((out1 / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(s1["source_passed"], 0)
            self.assertEqual(s1["total"], 20)
            self.assertEqual(s1["unknown"], 20)

            # 2) exit 0 but missing axiom or check output for some decls -> those failed, rest pass.
            layout2 = SourceLayout(tdir / "case_parse")
            omit_ax = [
                layout2.manifest["samples"][0]["declaration"],
                layout2.manifest["samples"][5]["declaration"],
            ]
            omit_ck = [layout2.manifest["samples"][9]["declaration"]]
            cfg2 = layout2.write_config(
                {
                    "mode": "unparsed",
                    "axioms": layout2.default_axiom_map(),
                    "omit_axioms_for": omit_ax,
                    "omit_checks_for": omit_ck,
                }
            )
            out2 = layout2.root / "out"
            p2 = layout2.run_cli(
                out2,
                extra_args=["--source-root", str(layout2.source_root)],
                env_extra={"FAKE_LEAN_CONFIG": str(cfg2)},
            )
            self.assertNotEqual(p2.returncode, 0)
            r2 = load_receipts(out2 / "receipts.jsonl", layout2.manifest)
            assert_targets_never_faked(self, r2)
            by_id = {r["sample_id"]: r for r in r2}
            expected_failed = {
                layout2.manifest["samples"][0]["sample_id"]: True,
                layout2.manifest["samples"][5]["sample_id"]: True,
                layout2.manifest["samples"][9]["sample_id"]: True,
            }
            for sample in layout2.manifest["samples"]:
                sl = by_id[sample["sample_id"]]["source_lean"]
                sid = sample["sample_id"]
                if sid in expected_failed:
                    self.assertEqual(sl["status"], "failed")
                    self.assertEqual(sl["reason"], "missing_source_pair")
                else:
                    self.assertEqual(sl["status"], "passed")
                    self.assertEqual(sorted(sl["axioms"]), sorted(sample["expected_axioms"]))
            s2 = json.loads((out2 / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(s2["source_passed"], 17)
            self.assertEqual(s2["total"], 20)
            self.assertEqual(s2["unknown"], 20)


class StdoutParserTests(unittest.TestCase):
    def test_real_lean_location_prefixed_and_multiline_and_error_lines(self) -> None:
        from research.antt_crosscheck.replay_source import parse_source_stdout

        decl_a = "MathBench.prime.foo"
        decl_b = "MathBench.prime.bar"
        stdout = "\n".join(
            [
                f"/tmp/work/source.lean:11:1: info: {decl_a} : ∀ n : ℕ,",
                f"  Nat.Prime n → n ≥ 2",
                f"/tmp/work/source.lean:12:1: info: '{decl_a}' depends on axioms: [propext,",
                "  Classical.choice]",
                f"/tmp/work/source.lean:13:1: info: {decl_b} : Nat",
                f"/tmp/work/source.lean:14:1: info: '{decl_b}' does not depend on any axioms",
                # Error lines containing lookalike receipts must never be parsed.
                f"/tmp/work/source.lean:15:1: error: {decl_a} : WrongType",
                "/tmp/work/source.lean:16:1: error: 'MathBench.ghost' depends on axioms: [sorryAx]",
            ]
        ) + "\n"
        parsed = parse_source_stdout(stdout, [decl_a, decl_b, "MathBench.ghost"])
        self.assertIsNotNone(parsed[decl_a]["type_text"])
        self.assertIn("Nat.Prime n → n ≥ 2", parsed[decl_a]["type_text"])
        self.assertEqual(parsed[decl_a]["axioms"], ["Classical.choice", "propext"])
        self.assertEqual(parsed[decl_b]["type_text"], f"{decl_b} : Nat")
        self.assertEqual(parsed[decl_b]["axioms"], [])
        self.assertIsNone(parsed["MathBench.ghost"]["type_text"])
        self.assertIsNone(parsed["MathBench.ghost"]["axioms"])

    def test_lean436_binder_multiline_have_let_and_multiline_axioms_shapes(self) -> None:
        from research.antt_crosscheck.replay_source import parse_source_stdout

        d1 = "Parity725.PrimitiveBridgeSample.witness_ge_four"
        d2 = "Parity725.HeathBrownKit.vaughan_four_term_identity"
        d3 = "Parity725.HeathBrownKit.heath_brown_k3_identity"
        d4 = "Parity725.CircleMethodSieveKit.chebyshev_exceptional_set_bound"

        # Exact real-world shapes: binder on first line (no colon after decl), 6-line
        # convolution type, multi-line have bindings, and multi-line axiom list.
        blocks = [
            (
                [
                    f"{d1} {{N p q : ℕ}}",
                    "  (h : Parity725.PrimitiveBridgeSample.GoldbachWitness N p q) : 4 ≤ N",
                ],
                [f"'{d1}' depends on axioms: [propext, Quot.sound]"],
                ["propext", "Quot.sound"],
            ),
            (
                [
                    f"{d2} {{R : Type}} (D : Parity725.HeathBrownKit.DirichletRing R)",
                    "  (mu mu_le mu_gt lam lam_le lam_gt zeta bigL : R) (h_mu_split : D.add mu_le mu_gt = mu)",
                    "  (h_lam_split : D.add lam_le lam_gt = lam) (h_mu_inv : D.mul mu zeta = D.one) :",
                    "  lam =",
                    "    D.add (Parity725.HeathBrownKit.sub D mu_le) (D.mul mu zeta)",
                    "      (D.mul (D.mul lam_gt mu_gt) zeta)",
                ],
                [f"'{d2}' does not depend on any axioms"],
                [],
            ),
            (
                [
                    f"{d3} {{R : Type}} (D : R)",
                    "  (h : R) :",
                    "  let x := D;",
                    "  have t1 := D;",
                    "  have t2 := D;",
                    "  have t3 := D;",
                    "  t1 = t2 ∧ t3 = D",
                ],
                [f"'{d3}' depends on axioms: [propext, Classical.choice, Quot.sound]"],
                ["propext", "Classical.choice", "Quot.sound"],
            ),
            (
                [
                    f"{d4} (delta : Int) (hd : 0 ≤ delta) (xs : List Int) :",
                    "  delta * delta ≤ xs.length",
                ],
                [f"'{d4}' depends on axioms: [propext,", " Classical.choice,", " Quot.sound]"],
                ["propext", "Classical.choice", "Quot.sound"],
            ),
        ]

        # Both bare lines and Lean CLI `file:line:col: info:` prefixed first lines.
        for use_prefix in (False, True):
            lines: list[str] = []
            for idx, (check_lines, ax_lines, _ax) in enumerate(blocks):
                base_line = 40 + idx * 30
                for j, ln in enumerate(check_lines + ax_lines):
                    if use_prefix and j in (0, len(check_lines)):
                        lines.append(f"/tmp/src/sample.lean:{base_line + j}:1: info: {ln}")
                    else:
                        lines.append(ln)
            # Shuffle group declaration order passed to parser vs stdout order.
            parsed = parse_source_stdout(stdout_text="\n".join(lines) + "\n", declarations=[d4, d2, d1, d3])
            for (_cl, _al, expected_ax), d in zip(blocks, (d1, d2, d3, d4)):
                info = parsed[d]
                self.assertIsNotNone(info["type_text"], d)
                self.assertIsNotNone(info["axioms"], d)
                self.assertTrue(info["type_text"].startswith(d), info["type_text"])
                for line in _cl:
                    self.assertIn(line.strip(), info["type_text"])
                self.assertEqual(info["axioms"], sorted(set(expected_ax)), d)

    def test_last_complete_pair_standalone_axioms_and_incomplete_tails(self) -> None:
        from research.antt_crosscheck.replay_source import parse_source_stdout

        da = "Pkg.GroupA.alpha"
        db = "Pkg.GroupB.beta"
        dc = "Pkg.GroupA.gamma"
        dd = "Pkg.GroupB.delta"

        stdout = "\n".join(
            [
                # Source's own earlier standalone #print axioms (must NOT be paired without #check).
                f"'{da}' depends on axioms: [sorryAx]",
                f"'{db}' does not depend on any axioms",
                # Interleaved out-of-order complete pairs (beta before alpha before gamma).
                f"{db} {{a : ℕ}} (hb : a > 0) :",
                "  a + 1 > 1  -- beta-marker",
                f"'{db}' depends on axioms: [propext]",
                f"{da} {{N : ℕ}}",
                "  (ha : N ≥ 4) : N ≥ 4  -- alpha-first-run",
                f"'{da}' depends on axioms: [propext, Quot.sound]",
                f"{dc} (n : ℕ) : n = n  -- gamma-marker",
                f"'{dc}' does not depend on any axioms",
                # A second complete appended pair for alpha later -> must win over first run.
                f"{da} {{N : ℕ}} (ha : N ≥ 5) : N ≥ 5  -- alpha-second-run",
                f"'{da}' depends on axioms: [propext]",
                # Incomplete trailing #check for alpha (no axiom tail) must not count or overwrite.
                f"{da} (incomplete : Bool) : incomplete  -- trailing-incomplete-alpha",
                # An error/warning/note block trying to supply fake pair for delta / alpha.
                f"error: {dd} : FakeType",
                f"warning: '{dd}' depends on axioms: [sorryAx]",
                f"note: {da} : FakeNoteType",
            ]
        ) + "\n"

        parsed = parse_source_stdout(stdout, [da, db, dc, dd])
        # Last COMPLETE pair for alpha wins; trailing incomplete #check ignored.
        self.assertIn("alpha-second-run", parsed[da]["type_text"])
        self.assertNotIn("alpha-first-run", parsed[da]["type_text"])
        self.assertNotIn("trailing-incomplete-alpha", parsed[da]["type_text"])
        self.assertNotIn("FakeNoteType", parsed[da]["type_text"])
        self.assertEqual(parsed[da]["axioms"], ["propext"])

        self.assertIn("beta-marker", parsed[db]["type_text"])
        self.assertEqual(parsed[db]["axioms"], ["propext"])
        self.assertIn("gamma-marker", parsed[dc]["type_text"])
        self.assertEqual(parsed[dc]["axioms"], [])

        # delta only appeared in error/warning lines -> never a receipt.
        self.assertIsNone(parsed[dd]["type_text"])
        self.assertIsNone(parsed[dd]["axioms"])

        # Standalone #check without any axiom tail -> both None.
        only_check = f"{dd} (x : Nat)\n  (y : Nat) : x + y\n"
        p2 = parse_source_stdout(only_check, [dd])
        self.assertEqual(p2[dd], {"type_text": None, "axioms": None})

        # #check for dd followed by axiom receipt for another decl -> no complete pair for either.
        wrong_tail = "\n".join(
            [
                f"{dd} (x : Nat) : x = x",
                f"'{dc}' depends on axioms: [propext]",
            ]
        )
        p3 = parse_source_stdout(wrong_tail, [dd, dc])
        self.assertEqual(p3[dd], {"type_text": None, "axioms": None})
        self.assertEqual(p3[dc], {"type_text": None, "axioms": None})

        # A bare declaration name plus an axiom line is not a typed #check receipt.
        bare_name = f"{dd}\n'{dd}' does not depend on any axioms\n"
        self.assertEqual(
            parse_source_stdout(bare_name, [dd])[dd],
            {"type_text": None, "axioms": None},
        )


if __name__ == "__main__":
    unittest.main()

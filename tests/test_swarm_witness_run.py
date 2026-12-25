"""Execution failures must not become mathematical verdicts (issue #11 F3)."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from research.swarm import swarm_cli as cli
from research.swarm import witness_run as replay


PACK = Path(cli.__file__).parent / "examples" / "case_pack_b1_b2"
CANDIDATE = PACK / "candidate_v1.json"
WITNESS = PACK / "witness_small.json"


class WitnessRunTests(unittest.TestCase):
    def setUp(self):
        self.candidate = cli.load_json_bounded(CANDIDATE)
        self.witness = cli.load_json_bounded(WITNESS)
        self.expected = cli.check_witness(self.candidate, self.witness)

    def check_failed(self, record, reason):
        self.assertEqual(record["status"], "execution_failed")
        self.assertEqual(record["reason"], reason)
        self.assertIsNone(record["result"])
        self.assertNotIn("verdict", record)
        self.assertEqual(record["candidate_digest"], self.expected["candidate_digest"])

    def test_repeat_real_checker_and_recompute_digest(self):
        first = replay.run(CANDIDATE, WITNESS)
        self.assertEqual(first, replay.run(CANDIDATE, WITNESS))
        self.assertEqual(first["status"], "completed")
        self.assertEqual(first["result"], self.expected)
        self.assertEqual(first["result"]["observed"], 1)
        self.assertEqual(first["result"]["verdict"], "strict_counterexample")
        self.assertEqual(first["witness_sha256"], cli.sha256_hex(cli.canonical_bytes(self.witness)))
        digest = first.pop("evidence_sha256")
        self.assertEqual(digest, cli.sha256_hex(cli.canonical_bytes(first)))

    def test_timeout_discards_even_complete_output_then_replays(self):
        error = subprocess.TimeoutExpired("check-witness", 0.125, output=cli.canonical_bytes(self.expected))
        with patch.object(subprocess, "run", side_effect=error) as invoke:
            failed = replay.run(CANDIDATE, WITNESS, timeout_ms=125)
        self.assertEqual(invoke.call_count, 1)
        self.assertEqual(invoke.call_args.kwargs["timeout"], 0.125)
        self.check_failed(failed, "timeout")
        fresh = replay.run(CANDIDATE, WITNESS)
        for key in ("candidate_digest", "candidate_sha256", "witness_sha256", "checker_sha256"):
            self.assertEqual(failed[key], fresh[key])
        self.assertNotEqual(failed["evidence_sha256"], fresh["evidence_sha256"])
        self.assertEqual(fresh["result"], self.expected)

    def test_nonzero_exit_discards_stdout(self):
        proc = subprocess.CompletedProcess([], 7, cli.canonical_bytes(self.expected))
        with patch.object(subprocess, "run", return_value=proc):
            self.check_failed(replay.run(CANDIDATE, WITNESS), "nonzero_exit")

    def test_start_failure(self):
        with patch.object(subprocess, "run", side_effect=OSError("cannot start")):
            self.check_failed(replay.run(CANDIDATE, WITNESS), "launch_error")

    def test_incomplete_or_mismatched_output(self):
        for raw in (b"{", b"[]", b"{}", b"\xff", *(
            cli.canonical_bytes(dict(self.expected, **change))
            for change in ({"candidate_digest": "0" * 64}, {"witness_n": 14},
                           {"verdict": "unknown"}, {"observed": None}, {"expected_bound": 5},
                           {"checker": "other"}, {"candidate_id": "other"})
        )):
            with self.subTest(raw=raw), patch.object(subprocess, "run",
                                                     return_value=subprocess.CompletedProcess([], 0, raw)):
                self.check_failed(replay.run(CANDIDATE, WITNESS), "invalid_output")

    def test_distinguish_out_of_domain_from_failure(self):
        row = replay.run(PACK / "candidate_v2_revised.json", WITNESS)
        self.assertEqual(row["status"], "completed")
        self.assertEqual(row["result"]["verdict"], "inapplicable")

    def test_exact_equality_is_a_completed_check(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "equal.json"
            path.write_bytes(b'{"n":42}')
            row = replay.run(CANDIDATE, path)
        self.assertEqual(row["status"], "completed")
        self.assertEqual(row["result"]["observed"], 4)
        self.assertEqual(row["result"]["verdict"], "no_counterexample_found")

    def test_cannot_reuse_a_result_at_another_point(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "other.json"
            path.write_bytes(b'{"n":42}')
            stale = subprocess.CompletedProcess([], 0, cli.canonical_bytes(self.expected))
            with patch.object(subprocess, "run", return_value=stale):
                self.check_failed(replay.run(CANDIDATE, path), "invalid_output")

    def test_witness_note_is_bound_but_never_executed(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "other.json"
            path.write_text(json.dumps({"n": 12, "note": "raise SystemExit(1)"}), encoding="utf8")
            other = replay.run(CANDIDATE, path)
        self.assertEqual(other["result"], self.expected)
        self.assertNotEqual(other["witness_sha256"], cli.sha256_hex(cli.canonical_bytes(self.witness)))

    def test_bad_budget_rejected_before_launch(self):
        with patch.object(subprocess, "run") as invoke:
            for budget in (0, -1, 1.5, True, 60001):
                with self.assertRaises(ValueError):
                    replay.run(CANDIDATE, WITNESS, timeout_ms=budget)
            invoke.assert_not_called()

    def test_input_size_and_scope_checked_before_launch(self):
        with tempfile.TemporaryDirectory() as root, patch.object(subprocess, "run") as invoke:
            path = Path(root) / "bad.json"
            path.write_bytes(b" " * (cli.MAX_DATA_BYTES + 1))
            with self.assertRaises(ValueError):
                replay.run(CANDIDATE, path)
            path.write_bytes(cli.canonical_bytes(dict(self.candidate, predicate={"kind": "other"})))
            with self.assertRaises(ValueError):
                replay.run(path, WITNESS)
            path.write_bytes(b'{"n":true}')
            with self.assertRaises(ValueError):
                replay.run(CANDIDATE, path)
            invoke.assert_not_called()

    def test_changed_checker_fails_closed(self):
        with patch.object(replay, "CHECKER_SHA256", "0" * 64), patch.object(subprocess, "run") as invoke:
            with self.assertRaises(ValueError):
                replay.run(CANDIDATE, WITNESS)
            invoke.assert_not_called()


if __name__ == "__main__":
    unittest.main()

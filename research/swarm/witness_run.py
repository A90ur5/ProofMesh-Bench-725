"""Replay the repository's finite prime-pair check with a subprocess deadline (#11 F3)."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from research.swarm import swarm_cli as cli


# dev@dfa9ed8, UTF-8 with LF. A checker revision needs a fresh review.
CHECKER_SHA256 = "e81100497f5856fe4b9ce77e65364ffe975d3301b015abf64e8244e0a351c679"


def _matches(result, candidate, n):
    """Check the response envelope. Only swarm_cli performs the prime count."""
    if not isinstance(result, dict):
        return False
    required = {
        "schema_version": 1, "checker": "swarm-f3-pure-data-v1",
        "candidate_digest": candidate["candidate_digest"], "candidate_id": candidate.get("id"),
        "witness_n": n,
    }
    if any(k not in result or type(result[k]) is not type(v) or result[k] != v
           for k, v in required.items()) or not isinstance(result.get("reason"), str):
        return False
    domain = candidate["parameter_domain"]
    outside = (n % 2 or n < candidate["n0"] or not domain["lower"] <= n <= domain["upper"])
    if outside:
        return result.get("verdict") == "inapplicable" and "observed" not in result
    count = result.get("observed")
    bound = candidate["predicate"]["min_pairs"]
    if (result.get("n0_kind") != "explicit" or type(count) is not int or not 0 <= count <= n // 2
            or type(result.get("expected_bound")) is not int or result["expected_bound"] != bound):
        return False
    return result.get("verdict") == ("strict_counterexample" if count < bound else "no_counterexample_found")


def _execute(root, timeout_ms, candidate, n):
    args = [sys.executable, "-I", "-S", "-B", "-X", "utf8", "swarm_cli.py", "check-witness",
            "--candidate", "candidate.json", "--witness", "witness.json"]
    try:
        proc = subprocess.run(args, cwd=root, timeout=timeout_ms / 1000,
                              stdin=subprocess.DEVNULL, capture_output=True, check=False)
    except subprocess.TimeoutExpired:
        return "timeout", None
    except OSError:
        return "launch_error", None
    if proc.returncode:
        return "nonzero_exit", None
    try:
        result = json.loads(proc.stdout.decode("utf-8"))
        if _matches(result, candidate, n):
            cli.canonical_bytes(result)  # refuse non-finite JSON values
            return None, result
    except (ValueError, RecursionError):
        pass
    return "invalid_output", None


def run(candidate_path: Path, witness_path: Path, *, timeout_ms: int = 10000) -> dict:
    """Return deterministic evidence. Reject invalid inputs before starting the worker."""
    if type(timeout_ms) is not int or not 1 <= timeout_ms <= 60000:
        raise ValueError("timeout_ms must be an integer from 1 through 60000")
    source = Path(cli.__file__).read_bytes().replace(b"\r\n", b"\n")
    if cli.sha256_hex(source) != CHECKER_SHA256:
        raise ValueError("unsupported swarm_cli.py revision")
    candidate = cli.load_json_bounded(candidate_path)
    witness = cli.load_json_bounded(witness_path)
    frozen = cli.freeze_candidate(candidate)
    pred, domain, n = candidate.get("predicate"), candidate.get("parameter_domain"), witness.get("n")
    if (not isinstance(pred, dict) or pred.get("kind") != "even_goldbach_lower_bound"
            or type(pred.get("min_pairs")) is not int or pred["min_pairs"] < 0
            or candidate["n0_kind"] != "explicit" or type(candidate.get("n0")) is not int
            or not isinstance(domain, dict) or type(domain.get("lower")) is not int
            or type(domain.get("upper")) is not int or domain["lower"] > domain["upper"]
            or type(n) is not int or not 2 <= n <= cli.MAX_WITNESS_N):
        raise ValueError("expected an explicit finite prime-pair candidate and bounded integer witness")
    inputs = {"candidate": cli.canonical_bytes(candidate), "witness": cli.canonical_bytes(witness)}
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "swarm_cli.py").write_bytes(source)
        for name, raw in inputs.items():
            if len(raw) > cli.MAX_DATA_BYTES:
                raise ValueError("canonical input exceeds size limit")
            (root / f"{name}.json").write_bytes(raw)
        reason, result = _execute(root, timeout_ms, frozen, n)
    record = {
        "python": sys.implementation.name + "-" + sys.version.split()[0],
        "platform": sys.platform, "timeout_ms": timeout_ms, "checker_sha256": CHECKER_SHA256,
        "candidate_digest": frozen["candidate_digest"],
        "candidate_sha256": cli.sha256_hex(inputs["candidate"]),
        "witness_sha256": cli.sha256_hex(inputs["witness"]),
        "status": "completed" if result is not None else "execution_failed",
        "reason": reason, "result": result,
    }
    record["evidence_sha256"] = cli.sha256_hex(cli.canonical_bytes(record))
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--witness", required=True, type=Path)
    parser.add_argument("--timeout-ms", type=int, default=10000)
    args = parser.parse_args()
    try:
        record = run(args.candidate, args.witness, timeout_ms=args.timeout_ms)
    except (OSError, ValueError, RecursionError) as exc:
        parser.error(str(exc))
    cli.write_output(record, None)
    return 0 if record["status"] == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())

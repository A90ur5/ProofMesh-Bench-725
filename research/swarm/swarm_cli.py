#!/usr/bin/env python3
"""MathSwarm pluggable submod CLI (Track-F / #11, zero external dependencies).

Provides deterministic, offline, zero-arbitrary-execution workflows:
- F1: freeze-candidate   (structural-field canonical SHA-256 deduplication)
- F2: commit-review / reveal-review (commit-reveal blind review + recusal + merge)
- F3: check-witness      (pure-data arithmetic predicate checker + Selberg cover)
- F4: replay-case-pack   (v1 -> strict counterexample -> gap -> v2 revise -> ablate)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import stat
import sys
from pathlib import Path
from typing import Any

MAX_DATA_BYTES = 256 * 1024
MAX_WITNESS_N = 1_000_000

# Deterministic merge precedence (highest index wins).
VERDICT_PRECEDENCE = {
    "no_counterexample_found": 0,
    "strict_counterexample": 1,
    "warning": 2,
    "inapplicable": 3,
    "incomplete_input": 4,
    "execution_failed": 5,
}

TIER_RANK = {
    "unconditional": 0,
    "conditional_strong_theorem": 1,
    "conjectural": 2,
}

STRUCTURAL_FIELDS = (
    "quantifiers",
    "hypotheses_used",
    "n0_kind",
    "n0",
    "parameter_domain",
    "required_saving",
    "predicate",
    "parent_digest",
)


def canonical_bytes(obj: Any) -> bytes:
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _reject_nonstandard_json_constant(const: str) -> Any:
    raise ValueError(f"non-standard JSON constant forbidden: {const}")


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def load_json_bounded(path: Path) -> dict[str, Any]:
    if path.is_symlink():
        raise ValueError(f"must be a regular non-symlink file: {path}")
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"must be a regular non-symlink file: {path}")
    if st.st_size > MAX_DATA_BYTES:
        raise ValueError(f"file exceeds {MAX_DATA_BYTES} bytes: {path}")
    with path.open("rb") as f:
        raw = f.read(MAX_DATA_BYTES + 1)
    if len(raw) > MAX_DATA_BYTES:
        raise ValueError(f"file exceeds {MAX_DATA_BYTES} bytes: {path}")
    data = json.loads(raw.decode("utf-8"), parse_constant=_reject_nonstandard_json_constant)
    if not isinstance(data, dict):
        raise ValueError(f"expected JSON object in {path}")
    return data


def write_output(obj: dict[str, Any], out_path: Path | None) -> None:
    text = json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(text.encode("utf-8"))
    else:
        sys.stdout.write(text)


# ---------- F1: Structural candidate freezing ----------

def freeze_candidate(cand: dict[str, Any]) -> dict[str, Any]:
    """Compute canonical digest strictly from structured mathematical fields."""
    n0_kind = cand.get("n0_kind")
    if n0_kind not in ("explicit", "effective_unspecified", "ineffective"):
        raise ValueError(f"invalid n0_kind: {n0_kind!r}")
    hyps = cand.get("hypotheses_used")
    if not isinstance(hyps, list) or not all(isinstance(h, str) and h.strip() for h in hyps):
        raise ValueError("hypotheses_used must be a list of non-empty strings")
    core = {k: cand.get(k) for k in STRUCTURAL_FIELDS}
    # Normalize hypothesis order so reordering cannot bypass deduplication.
    core["hypotheses_used"] = sorted(set(hyps))
    digest = sha256_hex(canonical_bytes(core))
    frozen = dict(cand)
    frozen["canonical_core"] = core
    frozen["candidate_digest"] = digest
    # Match structured candidates across lineages without changing the review binding.
    # This key is advisory, never evidence of mathematical equivalence.
    math_fields = {k: v for k, v in core.items() if k != "parent_digest"}
    frozen["math_fingerprint"] = sha256_hex(canonical_bytes(math_fields))
    return frozen


# ---------- F2: Commit-reveal blind review & merge ----------

def commit_review(verdict_obj: dict[str, Any], salt: str) -> dict[str, Any]:
    payload = canonical_bytes(verdict_obj) + b"|" + salt.encode("utf-8")
    return {
        "schema_version": 1,
        "commitment": sha256_hex(payload),
        "reviewer": verdict_obj.get("reviewer"),
        "candidate_digest": verdict_obj.get("candidate_digest"),
    }


def reveal_and_merge_reviews(
    commitment_a: dict[str, Any],
    reveal_a: dict[str, Any],
    salt_a: str,
    commitment_b: dict[str, Any],
    reveal_b: dict[str, Any],
    salt_b: str,
    *,
    author: str,
    author_holder: str | None = None,
    excluded_parties: list[str] | None = None,
) -> dict[str, Any]:
    excluded = set(excluded_parties or [])
    excluded.add(author)

    for tag, comm, rev, salt in (
        ("A", commitment_a, reveal_a, salt_a),
        ("B", commitment_b, reveal_b, salt_b),
    ):
        expected = sha256_hex(canonical_bytes(rev) + b"|" + salt.encode("utf-8"))
        if expected != comm.get("commitment"):
            raise ValueError(f"reviewer {tag} reveal does not match commitment")
        reviewer = rev.get("reviewer")
        if not reviewer or reviewer in excluded:
            raise ValueError(f"reviewer {tag} ({reviewer!r}) fails recusal check")
        r_holder = rev.get("reviewer_holder")
        if author_holder and r_holder and r_holder == author_holder:
            raise ValueError(f"reviewer {tag} shares holder {r_holder!r} with author")

    if reveal_a.get("reviewer") == reveal_b.get("reviewer"):
        raise ValueError("reviewers A and B must be distinct")
    if reveal_a.get("candidate_digest") != reveal_b.get("candidate_digest"):
        raise ValueError("reviewers evaluated different candidate_digest versions")

    va = reveal_a.get("verdict", "execution_failed")
    vb = reveal_b.get("verdict", "execution_failed")
    pa = VERDICT_PRECEDENCE.get(va, 5)
    pb = VERDICT_PRECEDENCE.get(vb, 5)
    merged = va if pa >= pb else vb
    return {
        "schema_version": 1,
        "candidate_digest": reveal_a["candidate_digest"],
        "reviewer_a": reveal_a["reviewer"],
        "reviewer_b": reveal_b["reviewer"],
        "verdict_a": va,
        "verdict_b": vb,
        "agreed": va == vb,
        "merged_verdict": merged,
        "needs_human_arbitration": va != vb,
    }


# ---------- F3: Pure-data witness checker ----------

def _is_prime(n: int) -> bool:
    if n < 2:
        return False
    if n in (2, 3):
        return True
    if n % 2 == 0 or n % 3 == 0:
        return False
    d = 5
    while d * d <= n:
        if n % d == 0 or n % (d + 2) == 0:
            return False
        d += 6
    return True


def _goldbach_pair_count(even_n: int) -> int:
    if even_n < 4 or even_n % 2 != 0:
        return 0
    cnt = 0
    for p in range(2, even_n // 2 + 1):
        if _is_prime(p) and _is_prime(even_n - p):
            cnt += 1
    return cnt


def _liouville(n: int) -> int:
    if n < 1:
        return 0
    sign = 1
    d = 2
    x = n
    while d * d <= x:
        while x % d == 0:
            x //= d
            sign = -sign
        d += 1 if d == 2 else 2
    if x > 1:
        sign = -sign
    return sign


def _liouville_partial_sum(n: int) -> int:
    return sum(_liouville(k) for k in range(1, n + 1))


def check_selberg_model(cand: dict[str, Any], model: dict[str, Any]) -> dict[str, Any]:
    hyps = sorted(set(cand.get("hypotheses_used", [])))
    if not hyps:
        return {
            "verdict": "incomplete_input",
            "reason": "candidate declares no hypotheses_used; cannot assess model applicability",
            "missing_hypotheses": [],
        }
    verified_map: dict[str, str] = {}
    for item in model.get("verified_hypotheses", []):
        if not isinstance(item, dict):
            continue
        ev = item.get("evidence_level")
        tier = item.get("dependency_tier", "unconditional")
        # Numerical simulations do NOT count as strict hypothesis coverage.
        if ev in ("formal_verified", "theorem_ref"):
            verified_map[item["name"]] = tier
    missing = [h for h in hyps if h not in verified_map]
    if missing:
        return {
            "verdict": "inapplicable",
            "reason": "model does not strictly cover all candidate hypotheses_used",
            "missing_hypotheses": missing,
        }
    max_tier = max((verified_map[h] for h in hyps), key=lambda t: TIER_RANK.get(t, 2))
    return {
        "verdict": "strict_counterexample" if model.get("conclusion_fails") else "no_counterexample_found",
        "reason": "all candidate hypotheses strictly covered by model",
        "missing_hypotheses": [],
        "model_dependency_tier": max_tier,
    }


def check_witness(
    cand: dict[str, Any],
    witness: dict[str, Any],
    model: dict[str, Any] | None = None,
) -> dict[str, Any]:
    frozen = freeze_candidate(cand)
    digest = frozen["candidate_digest"]
    n0_kind = frozen["n0_kind"]
    domain = frozen.get("parameter_domain") or {}
    lower = domain.get("lower")
    upper = domain.get("upper")

    if model is not None:
        mres = check_selberg_model(frozen, model)
        return {
            "schema_version": 1,
            "checker": "swarm-f3-pure-data-v1",
            "candidate_id": frozen.get("id"),
            "candidate_digest": digest,
            "witness_kind": "selberg_model",
            **mres,
        }

    pred = frozen.get("predicate") or {}
    pred_kind = pred.get("kind")
    w_n = witness.get("n")
    if not _is_strict_int(w_n):
        return {
            "schema_version": 1,
            "checker": "swarm-f3-pure-data-v1",
            "candidate_id": frozen.get("id"),
            "candidate_digest": digest,
            "verdict": "incomplete_input",
            "reason": "witness.n must be an integer",
        }
    if w_n < 2 or w_n > MAX_WITNESS_N:
        return {
            "schema_version": 1,
            "checker": "swarm-f3-pure-data-v1",
            "candidate_id": frozen.get("id"),
            "candidate_digest": digest,
            "witness_n": w_n,
            "verdict": "incomplete_input",
            "reason": f"witness.n={w_n} must be in [2, {MAX_WITNESS_N}]",
        }

    # Check domain bounds first (prevents endpoint cheating / out-of-domain falsification).
    if (lower is not None and not isinstance(lower, bool) and w_n < lower) or (
        upper is not None and not isinstance(upper, bool) and w_n > upper
    ):
        return {
            "schema_version": 1,
            "checker": "swarm-f3-pure-data-v1",
            "candidate_id": frozen.get("id"),
            "candidate_digest": digest,
            "witness_n": w_n,
            "verdict": "inapplicable",
            "reason": f"witness n={w_n} is outside declared parameter_domain [{lower}, {upper}]",
        }

    if n0_kind == "explicit" and _is_strict_int(frozen.get("n0")) and w_n < frozen["n0"]:
        return {
            "schema_version": 1,
            "checker": "swarm-f3-pure-data-v1",
            "candidate_id": frozen.get("id"),
            "candidate_digest": digest,
            "witness_n": w_n,
            "verdict": "inapplicable",
            "reason": f"witness n={w_n} is below explicit threshold n0={frozen['n0']}",
        }

    violated = False
    observed: float | int | None = None
    expected_bound: float | int | None = None

    if pred_kind == "even_goldbach_lower_bound":
        if w_n % 2 != 0:
            return {
                "schema_version": 1,
                "checker": "swarm-f3-pure-data-v1",
                "candidate_id": frozen.get("id"),
                "candidate_digest": digest,
                "witness_n": w_n,
                "verdict": "inapplicable",
                "reason": "even_goldbach_lower_bound requires even n",
            }
        min_pairs = pred["min_pairs"]
        observed = _goldbach_pair_count(w_n)
        expected_bound = min_pairs
        violated = observed < min_pairs
    elif pred_kind == "liouville_partial_sum_bound":
        c_bound = pred["max_abs_coeff_sqrt"]
        observed = abs(_liouville_partial_sum(w_n))
        expected_bound = c_bound * math.sqrt(w_n)
        violated = observed > expected_bound
    elif pred_kind == "explicit_point_ineq":
        # Pure-data rational comparison: witness supplies (lhs_num, lhs_den) vs pred (rhs_num, rhs_den).
        ln, ld = witness.get("lhs_num"), witness.get("lhs_den")
        rn, rd = pred.get("rhs_num"), pred.get("rhs_den")
        if not all(_is_strict_int(x) for x in (ln, ld, rn, rd)) or ld <= 0 or rd <= 0:
            return {
                "schema_version": 1,
                "checker": "swarm-f3-pure-data-v1",
                "candidate_id": frozen.get("id"),
                "candidate_digest": digest,
                "verdict": "incomplete_input",
                "reason": "rational numerators/denominators must be integers with positive denominators",
            }
        violated = (ln * rd) < (rn * ld)
        observed = ln / ld
        expected_bound = rn / rd
    else:
        return {
            "schema_version": 1,
            "checker": "swarm-f3-pure-data-v1",
            "candidate_id": frozen.get("id"),
            "candidate_digest": digest,
            "verdict": "incomplete_input",
            "reason": f"unsupported predicate.kind: {pred_kind!r}",
        }

    if violated:
        if n0_kind == "explicit":
            verdict = "strict_counterexample"
            reason = f"exact witness n={w_n} inside explicit domain violates predicate ({observed} vs bound {expected_bound})"
        else:
            verdict = "warning"
            reason = (
                f"finite witness n={w_n} violates predicate, but n0_kind={n0_kind!r} "
                "is non-explicit; cannot refute asymptotic statement"
            )
    else:
        verdict = "no_counterexample_found"
        reason = f"witness n={w_n} satisfies predicate ({observed} vs bound {expected_bound})"

    return {
        "schema_version": 1,
        "checker": "swarm-f3-pure-data-v1",
        "candidate_id": frozen.get("id"),
        "candidate_digest": digest,
        "witness_n": w_n,
        "n0_kind": n0_kind,
        "observed": observed,
        "expected_bound": expected_bound,
        "verdict": verdict,
        "reason": reason,
    }


# ---------- F4: Case pack replay & ablation ----------

def replay_case_pack(pack_dir: Path) -> dict[str, Any]:
    cand_v1 = load_json_bounded(pack_dir / "candidate_v1.json")
    witness = load_json_bounded(pack_dir / "witness_small.json")
    cand_v2 = load_json_bounded(pack_dir / "candidate_v2_revised.json")
    cand_abl = load_json_bounded(pack_dir / "candidate_v2_ablation.json")
    selberg = load_json_bounded(pack_dir / "selberg_model.json")

    f1 = freeze_candidate(cand_v1)
    v1_check = check_witness(cand_v1, witness)
    cand_v2["parent_digest"] = f1["candidate_digest"]
    v2_check = check_witness(cand_v2, witness)
    cand_abl["parent_digest"] = f1["candidate_digest"]
    abl_check = check_witness(cand_abl, witness)
    selberg_check = check_witness(cand_v1, witness, model=selberg)

    gap_card = {
        "first_unproved_step": "uniform lower bound / parity-sensitive estimate beyond finite small-n threshold",
        "available_bound": "finite point check only",
        "required_bound": cand_v1.get("required_saving"),
        "n0_kind": cand_v2.get("n0_kind"),
        "parameter_domain": str(cand_v2.get("parameter_domain")),
        "hypotheses_used": sorted(set(cand_v2.get("hypotheses_used", []))),
    }

    report = {
        "schema_version": 1,
        "case_pack": pack_dir.name,
        "v1_digest": f1["candidate_digest"],
        "v1_verdict": v1_check["verdict"],
        "v2_revised_verdict": v2_check["verdict"],
        "v2_ablation_verdict": abl_check["verdict"],
        "selberg_model_verdict": selberg_check["verdict"],
        "gap_card": gap_card,
        "steps": [v1_check, v2_check, abl_check, selberg_check],
    }
    report["chain_sha256"] = sha256_hex(canonical_bytes(report))
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MathSwarm pluggable submod CLI (F1-F4)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_f = sub.add_parser("freeze-candidate")
    p_f.add_argument("--candidate", type=Path, required=True)
    p_f.add_argument("--out", type=Path, default=None)

    p_c = sub.add_parser("commit-review")
    p_c.add_argument("--verdict", type=Path, required=True)
    p_c.add_argument("--salt", required=True)
    p_c.add_argument("--out", type=Path, default=None)

    p_w = sub.add_parser("check-witness")
    p_w.add_argument("--candidate", type=Path, required=True)
    p_w.add_argument("--witness", type=Path, required=True)
    p_w.add_argument("--model", type=Path, default=None)
    p_w.add_argument("--out", type=Path, default=None)

    p_r = sub.add_parser("replay-case-pack")
    p_r.add_argument("pack_dir", type=Path)
    p_r.add_argument("--out", type=Path, default=None)

    args = parser.parse_args(argv)
    if args.cmd == "freeze-candidate":
        write_output(freeze_candidate(load_json_bounded(args.candidate)), args.out)
    elif args.cmd == "commit-review":
        write_output(commit_review(load_json_bounded(args.verdict), args.salt), args.out)
    elif args.cmd == "check-witness":
        model = load_json_bounded(args.model) if args.model else None
        res = check_witness(load_json_bounded(args.candidate), load_json_bounded(args.witness), model=model)
        write_output(res, args.out)
    elif args.cmd == "replay-case-pack":
        write_output(replay_case_pack(args.pack_dir), args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

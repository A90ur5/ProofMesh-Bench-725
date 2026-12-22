"""Offline #31 A3 example. No Lean, Atlas execution, downloads or KB writes."""

from __future__ import annotations

import argparse
import hashlib
import json
from math import isqrt
from pathlib import Path

REV = "74a700e63781b4368f17f884ac9e849b5e3b043a"
SOURCE = "GoldbachATG/AlphaLeakage.lean"
SHA256 = "9cfbec42066b23bd5d9bfeeec87a32b51ad36b083d10b8c1b499326358100923"
LINE = 26
SLOT = "atg-74a700e"
SYMBOL = "GoldbachATG.alpha_rank_split"
QUERY = "半素数泄漏"
URL = f"https://github.com/murongyunye/goldbach-atg/blob/{REV}/{SOURCE}#L{LINE}-L28"


def check_source(raw: bytes) -> None:
    """Match the full, unmodified upstream file, including line endings."""
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError(f"SHA-256 mismatch for {SOURCE}")


def check_atlas(response: dict) -> None:
    """Only a complete pm-atlas query response can establish a unique hit."""
    hits = response.get("hits") if isinstance(response, dict) else None
    if not isinstance(hits, list) or any(not isinstance(h, dict) for h in hits):
        raise ValueError("expected a list of Atlas hits")
    if response.get("total_matched") != len(hits) or response.get("returned") != len(hits):
        raise ValueError("incomplete Atlas response")
    matches = [h for h in hits if h.get("slot_id") == SLOT and h.get("qualified_name") == SYMBOL]
    if len(matches) != 1:
        raise ValueError(f"expected one {SYMBOL} in {SLOT}, found {len(matches)}")
    expected = {"rel_path": SOURCE, "line_no": LINE, "file_sha256": SHA256, "kind": "theorem"}
    for key, value in expected.items():
        if matches[0].get(key) != value:
            raise ValueError(f"Atlas mismatch: {key}")


def row_witnesses(k: int, d: int, n: int) -> dict[int, list[tuple[int, int]]]:
    """Small examples only. Each first prime is a key, even with several witnesses."""
    if min(k, d, n) < 0:
        raise ValueError("k, d, n must be natural numbers")
    primes = [p for p in range(2, n + 1) if all(p % i for i in range(2, isqrt(p) + 1))]
    rows = {}
    for p in primes:
        for r in [1, *primes]:
            q, remainder = divmod(n - p, r)
            if not remainder and q in primes and r**k <= q**d:
                rows.setdefault(p, []).append((r, q))
    return rows


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query", nargs="?", default=QUERY, choices=[QUERY, SYMBOL, "alpha_rank_split"])
    parser.add_argument("--source", type=Path, help="original AlphaLeakage.lean")
    parser.add_argument("--atlas", type=Path, help="pm-atlas query response JSON")
    args = parser.parse_args(argv)
    try:
        if args.source:
            check_source(args.source.read_bytes())
        if args.atlas:
            check_atlas(json.loads(args.atlas.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    print(f"{args.query} -> {SYMBOL} (k d n : ℕ)\n{URL}\nSHA-256 {SHA256}")
    print("source:", "matched" if args.source else "not checked",
          "| Atlas:", "matched" if args.atlas else "not checked", "| Lean: pending A2")
    rows = row_witnesses(1, 2, 8)
    prime_rows = sorted(p for p, pairs in rows.items() if any(r == 1 for r, q in pairs))
    leakage = sorted(p for p, pairs in rows.items() if any(r != 1 for r, q in pairs))
    print(f"(1, 2, 8): p=2 {rows[2]} | A={sorted(rows)} prime={prime_rows} L={leakage}")
    print("A = R + L still permits R = 0. Missing: independent pointwise positivity.")
    print("S5Input -> StrongGoldbach requires an ATGMain.S5Input instance.")


if __name__ == "__main__":
    main()

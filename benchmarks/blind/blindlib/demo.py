"""离线全流程演示：封存 → 发布 → 泄漏检查 → 冻结 → 评分 → 复算，外加两类篡改探针。

目录分工（与正式流程相同）：
- `custodian/`：封存包、评分报告、复算报告、泄漏报告（保管端，不给候选）；
- `public/`：公开承诺与候选可见包（给候选）；
- `candidate/`：候选作答（候选侧产出）；
- `frozen/`：冻结回执（评测方）。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from .canonical import BlindError, dump_json, load_json, utc_now
from .freeze import freeze_responses
from .leakcheck import leak_report
from .profiles import check_profile
from .publish import build_public_pack
from .score import score_run
from .seal import assert_not_in_git, build_bundle
from .verify import verify_run


def run_demo(
    example_dir: str | Path,
    out_dir: str | Path,
    *,
    now: str | None = None,
    order_seed: str | None = None,
    include_unqualified: bool = True,
) -> dict[str, Any]:
    example = Path(example_dir)
    out = Path(out_dir)
    master = load_json(example / "master.json")
    candidates = load_json(example / "candidates.json")
    profile = check_profile(master)
    if profile["errors"]:
        raise BlindError("example master failed profile check: " + "; ".join(profile["errors"][:8]))
    if master["split"] != "synthetic":
        raise BlindError("demo only runs on split='synthetic' examples")
    stamp = now or utc_now()

    bundle, commitment = build_bundle(master, now=stamp, order_seed=order_seed, deterministic_salts=True)
    pack = build_public_pack(bundle, commitment, include_unqualified=include_unqualified)

    # 公开面：承诺 + 可见包 + 候选侧自带的检索索引/缓存（示例里是干净的）。
    dump_json(out / "public" / "commitment.json", commitment)
    dump_json(out / "public" / "public_pack.json", pack)
    side = example / "candidate_side"
    if side.is_dir():
        for path in sorted(side.iterdir()):
            if path.is_file():
                dump_json(out / "public" / path.name, load_json(path))
    leaks = leak_report(pack, bundle, commitment, directory=out / "public", include_unqualified=include_unqualified)

    # 候选作答必须只针对可见包里的题号。
    pack_ids = {it["item_id"] for it in pack["items"]}
    unknown = sorted({r["item_id"] for r in candidates["responses"]} - pack_ids)
    if unknown:
        raise BlindError(f"example responses reference items outside the public pack: {unknown}")
    frozen = freeze_responses(candidates, pack, now=stamp)
    report = score_run(bundle, commitment, pack, frozen, candidates)
    verified = verify_run(bundle, commitment, pack, frozen, candidates, report)

    # 篡改探针 A：冻结后改作答 → 该题 tampered。
    edited = copy.deepcopy(candidates)
    target = next(r for r in edited["responses"] if r.get("bridge") and r["bridge"].get("premises"))
    target["bridge"]["premises"] = list(target["bridge"]["premises"]) + ["Syn.injected_fact"]
    tamper_response = score_run(bundle, commitment, pack, frozen, edited)
    # 篡改探针 B：改封存答案 → 与承诺不符。
    forged = copy.deepcopy(bundle)
    forged["items"][0]["item"]["answer"]["rationale"] += " (forged)"
    tamper_answer = verify_run(forged, commitment, pack, frozen, candidates, report)

    paths = {
        "custodian/sealed_bundle.json": bundle,
        "candidate/responses.json": candidates,
        "frozen/frozen.json": frozen,
        "custodian/leak_report.json": leaks,
        "custodian/score_report.json": report,
        "custodian/verify_report.json": verified,
        "custodian/tamper_probe_response.json": tamper_response,
        "custodian/tamper_probe_answer.json": tamper_answer,
    }
    for rel, doc in paths.items():
        dump_json(out / rel, doc)
    return {
        "out_dir": str(out),
        "set_id": bundle["set_id"],
        "profile_warnings": profile["warnings"],
        "leak_ok": leaks["ok"],
        "integrity_ok": report["integrity_ok"],
        "verify_ok": verified["ok"],
        "verdict_counts": report["summary"]["verdict_counts"],
        "unmeasurable_reasons": report["summary"]["unmeasurable_reasons"],
        "tamper_probe_response_item": target["item_id"],
        "tamper_probe_response_verdict": next(r["verdict"] for r in tamper_response["items"] if r["item_id"] == target["item_id"]),
        "tamper_probe_answer_ok": tamper_answer["ok"],
        "files": sorted(paths),
    }


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="pm-blind demo: seal → publish → leak-check → freeze → score → verify")
    parser.add_argument("--example-dir", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--now", default=None, help="ISO UTC 时间戳（复现用）")
    parser.add_argument("--order-seed", default=None, help="64 位十六进制顺序种子（复现用）")
    args = parser.parse_args(argv)
    receipt = run_demo(args.example_dir, args.out_dir, now=args.now, order_seed=args.order_seed)
    print(json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if receipt["leak_ok"] and receipt["integrity_ok"] and receipt["verify_ok"] else 3


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

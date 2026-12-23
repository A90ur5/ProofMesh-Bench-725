"""对齐两份报告的确定性段：总装负责人一份，独立复跑者一份。

逐字段比较，打印每一处不同；结论为 match 还要求两边的 `deterministic_sha256` 相等。
任何一边有没执行的步骤时，只有两边的状态与原因代码相同才不算不一致，
并且这些缺口会逐条列出；带缺口的一致（match_with_gaps）不能当作完整复跑。

工具无法证明两份报告出自两个人：角色标记由运行者自己给出，报告没有签名，摘要只防误改。
这里能做的只有排除明显的同一次运行（两份报告的本机段逐步耗时完全相同）；是否真是第二个人，由维护者确认。
"""

from __future__ import annotations

from typing import Any

from .common import AssemblyError, canonical, digest
from .report import REPORT_SCHEMA, envelope_digest

COMPARISON_SCHEMA = "pm725.assembly.comparison/v2"
_KEYED = ("id", "row", "hop", "field", "module")  # 列表元素带这些键时按键对齐，否则按下标


def check_report(report: Any, label: str) -> dict[str, Any]:
    if not isinstance(report, dict) or report.get("schema") != REPORT_SCHEMA or not isinstance(report.get("deterministic"), dict):
        raise AssemblyError(f"{label}: not a {REPORT_SCHEMA} document")
    if digest(report["deterministic"]) != report.get("deterministic_sha256"):
        raise AssemblyError(f"{label}: deterministic_sha256 does not match the deterministic section (edited or truncated report)")
    if not isinstance(report.get("build_dependent"), dict) or not isinstance(report["build_dependent"].get("binaries"), dict):
        raise AssemblyError(f"{label}: build_dependent section is missing")
    if envelope_digest(report) != report.get("report_sha256"):
        raise AssemblyError(f"{label}: report_sha256 does not match role, deterministic_sha256 and build_dependent (edited report)")
    return report


def flatten(obj: Any, path: str = "", out: dict[str, Any] | None = None) -> dict[str, Any]:
    out = {} if out is None else out
    if isinstance(obj, dict):
        if not obj:
            out[path] = {}
        for key in sorted(obj):
            flatten(obj[key], f"{path}.{key}" if path else key, out)
    elif isinstance(obj, list):
        if not obj:
            out[path] = []
        key = next((k for k in _KEYED if all(isinstance(x, dict) and isinstance(x.get(k), str) for x in obj)), None)
        labels = [x[key] for x in obj] if key else []
        unique = key is not None and len(set(labels)) == len(labels)
        for i, item in enumerate(obj):
            flatten(item, f"{path}[{labels[i] if unique else i}]", out)
    else:
        out[path] = obj
    return out


def _same(x: Any, y: Any) -> bool:
    """按规范 JSON 文本比较：true 与 1、0 与 false、1 与 1.0 都算不同。"""
    return canonical(x) == canonical(y)


def same_run_suspected(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """两份报告的逐步耗时完全相同：是同一次运行的副本，不是两次运行。本机段不在摘要内，这只排除误用。"""
    steps_a, steps_b = (a.get("local") or {}).get("steps"), (b.get("local") or {}).get("steps")
    return bool(steps_a) and steps_a == steps_b


def compare_reports(a: dict[str, Any], b: dict[str, Any], *, same_binaries: bool = False) -> dict[str, Any]:
    check_report(a, "report A")
    check_report(b, "report B")
    fa, fb = flatten(a["deterministic"]), flatten(b["deterministic"])
    mismatches = [{"path": p, "a": fa.get(p, "<absent>"), "b": fb.get(p, "<absent>")}
                  for p in sorted(set(fa) | set(fb)) if p not in fa or p not in fb or not _same(fa[p], fb[p])]
    if not mismatches and a["deterministic_sha256"] != b["deterministic_sha256"]:
        # 逐字段看不出差别而摘要不同：只可能是顺序或结构不同（列表次序、带点的键名）。同一版本的工具不会这样。
        mismatches.append({"path": "deterministic_sha256", "a": a["deterministic_sha256"], "b": b["deterministic_sha256"],
                           "note": "逐字段无差异但摘要不同：两份确定性段的顺序或结构不同"})

    steps_a = {s["id"]: s for s in a["deterministic"]["steps"]}
    steps_b = {s["id"]: s for s in b["deterministic"]["steps"]}
    gaps = []
    for step in list(steps_a) + [s for s in steps_b if s not in steps_a]:
        sa, sb = steps_a.get(step, {}), steps_b.get(step, {})
        if sa.get("status") != "passed" or sb.get("status") != "passed":
            gaps.append({"step": step, "a": {"status": sa.get("status"), "reason_code": sa.get("reason_code")},
                         "b": {"status": sb.get("status"), "reason_code": sb.get("reason_code")},
                         "same_on_both_sides": bool(sa) and bool(sb) and (sa["status"], sa["reason_code"]) == (sb["status"], sb["reason_code"])})

    bin_a, bin_b = a["build_dependent"]["binaries"], b["build_dependent"]["binaries"]
    bin_diff = [{"binary": n, "a": (bin_a.get(n) or {}).get("sha256"), "b": (bin_b.get(n) or {}).get("sha256")}
                for n in sorted(set(bin_a) | set(bin_b)) if (bin_a.get(n) or {}).get("sha256") != (bin_b.get(n) or {}).get("sha256")]
    if same_binaries:
        mismatches += [{"path": f"build_dependent.binaries.{d['binary']}.sha256", "a": d["a"], "b": d["b"]} for d in bin_diff]

    verdict = "mismatch" if mismatches else "match_with_gaps" if gaps else "match"
    roles = {"a": a.get("role"), "b": b.get("role")}
    copy_suspected = same_run_suspected(a, b)
    body = {
        "schema": COMPARISON_SCHEMA,
        "a": {"role": roles["a"], "deterministic_sha256": a["deterministic_sha256"], "report_sha256": a["report_sha256"],
              "head_sha": a["deterministic"]["git"]["head_sha"]},
        "b": {"role": roles["b"], "deterministic_sha256": b["deterministic_sha256"], "report_sha256": b["report_sha256"],
              "head_sha": b["deterministic"]["git"]["head_sha"]},
        "same_run_suspected": copy_suspected,
        "independent_pair_claimed": roles == {"a": "assembler", "b": "rerunner"} and not copy_suspected,
        "independence_note": "角色标记由运行者自己给出，报告没有签名；工具无法证明两份报告出自两个人，须由维护者确认（门禁 independent_rerunner）。",
        "verdict": verdict,
        "fields_compared": len(set(fa) | set(fb)),
        "mismatches": mismatches,
        "gaps": gaps,
        "build_dependent": {"compared": same_binaries, "differences": bin_diff,
                            "note": "二进制散列随构建变化；未加 --same-binaries 时只并排列出，不影响结论。"},
    }
    return {**body, "comparison_sha256": digest(body),
            "informational": {"environment_a": a.get("local", {}).get("environment"), "environment_b": b.get("local", {}).get("environment")}}


def render_text(result: dict[str, Any]) -> str:
    lines = [f"A: role={result['a']['role']} head={result['a']['head_sha']} deterministic_sha256={result['a']['deterministic_sha256']}",
             f"B: role={result['b']['role']} head={result['b']['head_sha']} deterministic_sha256={result['b']['deterministic_sha256']}",
             f"compared {result['fields_compared']} deterministic fields: {len(result['mismatches'])} mismatch(es)"]
    for m in result["mismatches"]:
        lines.append(f"MISMATCH {m['path']}\n    A: {m['a']!r}\n    B: {m['b']!r}" + (f"\n    {m['note']}" if m.get("note") else ""))
    for g in result["gaps"]:
        tag = "GAP (same on both sides)" if g["same_on_both_sides"] else "GAP (differs)"
        lines.append(f"{tag} {g['step']}: A {g['a']['status']}/{g['a']['reason_code']}  B {g['b']['status']}/{g['b']['reason_code']}")
    for d in result["build_dependent"]["differences"]:
        lines.append(f"{'MISMATCH' if result['build_dependent']['compared'] else 'INFO'} binary {d['binary']}: A {d['a']}  B {d['b']}")
    env = result["informational"]
    lines.append(f"INFO environment A: {env['environment_a']}")
    lines.append(f"INFO environment B: {env['environment_b']}")
    if result["same_run_suspected"]:
        lines.append("NOTE: 两份报告的逐步耗时完全相同，是同一次运行的副本，不构成独立复跑。")
    elif not result["independent_pair_claimed"]:
        lines.append("NOTE: 两份报告不是一份 assembler、一份 rerunner，不构成独立复跑。")
    lines.append(f"NOTE: {result['independence_note']}")
    lines.append({"match": "VERDICT match: 全部确定性字段一致，两边摘要相同，且没有未执行的步骤。",
                  "match_with_gaps": f"VERDICT match_with_gaps: 字段一致，但有 {len(result['gaps'])} 个步骤两边都没有通过或没有执行；不能当作完整复跑。",
                  "mismatch": "VERDICT mismatch: 确定性字段不一致，见上。"}[result["verdict"]])
    return "\n".join(lines)

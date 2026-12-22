"""`research/amplifier` 统一命令行入口（M1 + M2，零硬编码个人路径）。"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .circuit_breaker import (
    DEFAULT_STATE_LOCK_TIMEOUT_S,
    MAX_ROUTER_STATE_BYTES,
    ROUTER_STATE_SCHEMA_VERSION,
    CircuitBreakerRouter,
    RouterStateError,
    load_barrier_clusters,
    router_state_lock,
)
from .decision_brief import render_decision_brief
from .discovery import TheoremNode, discover_routes
from .ir import load_json_bounded, validate_goldbach_route_ir, validate_theorem_node_fields
from .replay_bench import run_replay_suite
from .tier2_audit import check_cross_slot_bridge
from .tool_discovery import arbitrate_obstacle, discover_new_tools
from .zero_form import translate_zero_form
from .ab_compare import verify_ab_receipt_file
from .atlas_to_graph import (
    DEFAULT_E1_EXCLUDED_REL_PATHS,
    MAX_ATLAS_BYTES,
    AtlasGraphError,
    build_theorem_graph,
    load_atlas,
    verify_atlas_provenance,
)
from .safe_io import UnsafeOutputPath, atomic_write_bytes, write_new_file_exclusive
from .cluster_dispatch import (
    DispatchError,
    FlywheelError,
    build_dispatch_package,
    ingest_closure,
    ingest_failure,
    load_record,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def find_pm_atlas_bin(explicit: str | None = None) -> Path:
    """按 显式参数 -> PM_ATLAS_BIN -> Cargo release/debug -> PATH 顺序探测 `pm-atlas`。"""
    if explicit:
        p = Path(explicit)
        if not p.is_file():
            raise FileNotFoundError(f"explicit --pm-atlas-bin not found: {p}")
        return p
    env_bin = os.environ.get("PM_ATLAS_BIN")
    if env_bin:
        p = Path(env_bin)
        if not p.is_file():
            raise FileNotFoundError(f"PM_ATLAS_BIN not found: {p}")
        return p
    exe = "pm-atlas.exe" if os.name == "nt" else "pm-atlas"
    for cand in (
        REPO_ROOT / "rust" / "target" / "release" / exe,
        REPO_ROOT / "rust" / "target" / "debug" / exe,
    ):
        if cand.is_file():
            return cand
    found = shutil.which("pm-atlas")
    if found:
        return Path(found)
    raise FileNotFoundError("pm-atlas binary not found; set PM_ATLAS_BIN or build rust/crates/pm-atlas")


def _write_json(obj: Any, out: Path | None) -> None:
    text = json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    if out is not None:
        atomic_write_bytes(out, text.encode("utf-8"))
    else:
        # 始终按 UTF-8 输出：GBK 等控制台编码无法表示 `⇒`/`∀` 等记号，直接写文本层会抛 UnicodeEncodeError。
        # 有底层字节缓冲区时写 UTF-8 字节；测试替换成的 StringIO 等纯文本流仍按文本写入。
        buffer = getattr(sys.stdout, "buffer", None)
        if buffer is None:
            sys.stdout.write(text)
        else:
            sys.stdout.flush()
            buffer.write(text.encode("utf-8"))
            buffer.flush()


_ASCII_DIGITS_RE = re.compile(r"[0-9]+")


def _nonnegative_int(text: str) -> int:
    # 只接受纯 ASCII 数字串：拒绝 `1_000`、全角数字、`+5`、前后空格等 int() 会宽容接受的写法。
    if not isinstance(text, str) or _ASCII_DIGITS_RE.fullmatch(text) is None:
        raise argparse.ArgumentTypeError("must be a non-negative integer (ASCII digits only)")
    return int(text, 10)


def _out_path_problem(out: Path | None) -> str | None:
    """加锁前预检 `--out`：不能是目录、不能是 `*.lock`、不能覆盖已有的路由状态文件。"""
    if out is None:
        return None
    if out.name.lower().endswith(".lock"):
        return "--out must not be a lock file (*.lock)"
    if out.is_dir():
        return "--out must not be a directory"
    if out.is_file():
        try:
            if out.stat().st_size <= MAX_ROUTER_STATE_BYTES:
                obj = json.loads(out.read_bytes().decode("utf-8"))
            else:
                obj = None
        except (OSError, ValueError):
            obj = None  # 非 JSON 的普通文件：允许覆盖
        if isinstance(obj, dict) and (
            "state_kind" in obj
            or (obj.get("schema_version") == ROUTER_STATE_SCHEMA_VERSION and "seen_fingerprints" in obj)
        ):
            return "--out must not overwrite an existing router state file"
    return None


def _same_file_path(a: Path, b: Path) -> bool:
    """按真实路径比较（解析符号链接/联接点、`..`；Windows 上大小写不敏感），存在时再用 samefile 兜底。"""
    if os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b)):
        return True
    try:
        return a.exists() and b.exists() and os.path.samefile(a, b)
    except OSError:
        return True  # 无法判定时按冲突处理（fail-closed）


def _out_conflicts_with_state(out: Path | None, state_file: Path) -> bool:
    if out is None:
        return False
    lock = state_file.with_name(state_file.name + ".lock")
    return _same_file_path(out, state_file) or _same_file_path(out, lock)


def _positive_seconds(text: str) -> float:
    value = float(text)
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("must be a positive finite number of seconds")
    return value


def _str_list(value: Any, field: str) -> list[str]:
    """严格的字符串列表：不把单个字符串静默拆成字符。"""
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise TypeError(f"{field} must be a list of strings")
    return list(value)


def _load_derivation_context(
    path: Path | None,
    atlas_path: Path | None,
    corpus_roots: list[str] | None = None,
    *,
    max_atlas_bytes: int = MAX_ATLAS_BYTES,
) -> dict[str, Any] | None:
    """读取闭合路线推导上下文 `{route, goal, available_facts}` + pm-atlas 图谱（复审 P1-A）。

    定理节点不从上下文读取（含 `nodes` 直接拒绝），由校验方从 `--derivation-atlas` 重建。
    """
    if path is None:
        if atlas_path is not None:
            raise ValueError("--derivation-atlas given without --derivation-context")
        return None
    spec = load_json_bounded(path)
    if not isinstance(spec, dict) or not isinstance(spec.get("route"), dict):
        raise ValueError("derivation context must be an object with a 'route' object")
    if "nodes" in spec:
        raise ValueError("derivation context must not carry 'nodes'; theorem nodes are rebuilt from --derivation-atlas")
    if atlas_path is None:
        raise ValueError("--derivation-atlas (pm-atlas JSON) is required with --derivation-context")
    goal = spec.get("goal")
    facts = spec.get("available_facts", [])
    if not isinstance(goal, str) or not goal.strip():
        raise TypeError("derivation context goal must be a non-empty string")
    ctx: dict[str, Any] = {
        "route": spec["route"],
        "goal": goal,
        "available_facts": _str_list(facts, "available_facts"),
        "atlas": load_atlas(atlas_path, max_bytes=max_atlas_bytes),
    }
    roots = _parse_corpus_roots(corpus_roots)
    if not roots:
        # 复审第 4 轮 P1：闭合派发/回流必须能核验 atlas 来源（pm-atlas 重新索引比对）。
        raise ValueError("--corpus-root SLOT=PATH is required with --derivation-context (atlas provenance must be verified)")
    ctx["corpus_roots"] = roots
    return ctx


def _parse_corpus_roots(items: list[str] | None) -> dict[str, str]:
    roots: dict[str, str] = {}
    for item in items or []:
        slot, sep, root = item.partition("=")
        if not sep or not slot or not root:
            raise ValueError(f"--corpus-root must be SLOT=PATH: {item!r}")
        roots[slot] = root
    return roots


def _prepare_discover_call(spec: Any) -> dict[str, Any]:
    if not isinstance(spec, dict):
        raise TypeError("spec must be a JSON object")
    if "goal" not in spec:
        raise KeyError("spec.goal is required")
    goal = spec["goal"]
    if not isinstance(goal, str) or not goal.strip():
        raise TypeError("spec.goal must be a non-empty string")
    raw_nodes = spec.get("nodes", [])
    if not isinstance(raw_nodes, list):
        raise TypeError("spec.nodes must be a list")
    # 形状校验：node_id 非空 str、premises 为 str 列表（不把字符串静默拆成字符）、conclusion 为 str。
    checked = [validate_theorem_node_fields(n) for n in raw_nodes]
    nodes = []
    for n, (nid, prem, conc, rel) in zip(raw_nodes, checked):
        cost = n.get("cost", 1.0)
        if isinstance(cost, bool) or not isinstance(cost, (int, float)) or not math.isfinite(float(cost)) or cost < 0:
            raise TypeError(f"node {nid!r}: cost must be a finite non-negative number")
        nodes.append(
            TheoremNode(
                node_id=nid,
                slot_id=str(n.get("slot_id", "default")),
                qualified_name=str(n.get("qualified_name", nid)),
                premises=tuple(prem),
                conclusion=conc,
                assumptions=tuple(_str_list(n.get("assumptions", []), f"node {nid!r}: assumptions")),
                primitive_only=bool(n.get("primitive_only", True)),
                cost=float(cost),
                tactic_tag=str(n.get("tactic_tag", "CUSTOM")),
                # 未标注关系按 "unspecified"（fail-closed）处理；正例须显式写 "relation": "implication"。
                relation=rel,
            )
        )
    limits = {}
    for key, default in (("max_depth", 3), ("max_bridges", 5)):
        val = spec.get(key, default)
        if isinstance(val, bool) or not isinstance(val, int) or val < 0:
            raise TypeError(f"spec.{key} must be a non-negative integer")
        limits[key] = val
    return {
        "available_facts": _str_list(spec.get("available_facts", []), "spec.available_facts"),
        "goal": goal,
        "nodes": nodes,  # 重复 node_id 由 discover_routes 抛 ValueError
        **limits,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="#26 v2.1 M1+M2 Research Amplifier CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_in = sub.add_parser("intake", help="零表单自然语言转译为 Proposal IR")
    p_in.add_argument("--text", required=True)
    p_in.add_argument("--atlas", type=Path, default=None)
    p_in.add_argument("--query", default="")
    p_in.add_argument("--pm-atlas-bin", default=None)
    p_in.add_argument("--out", type=Path, default=None)

    p_br = sub.add_parser("brief", help="由 GoldbachRoute IR 渲染一页纸决策卡")
    p_br.add_argument("--route", type=Path, required=True)
    p_br.add_argument("--out", type=Path, default=None)
    p_br.add_argument("--markdown-out", type=Path, default=None)

    p_cs = sub.add_parser("check-cross-slot", help="V5 跨槽原语边界核验")
    p_cs.add_argument("--a", type=Path, required=True)
    p_cs.add_argument("--b", type=Path, required=True)
    p_cs.add_argument("--out", type=Path, default=None)

    p_ev = sub.add_parser("eval-assumptions", help="调用 pm-atlas eval-assumptions")
    p_ev.add_argument("--atlas", type=Path, required=True)
    p_ev.add_argument("--truth", type=Path, required=True)
    p_ev.add_argument("--pm-atlas-bin", default=None)
    p_ev.add_argument("--out", type=Path, default=None)

    p_di = sub.add_parser("discover", help="Route Discovery Engine 双向组合搜索")
    p_di.add_argument("--spec", type=Path, required=True)
    p_di.add_argument("--out", type=Path, default=None)

    p_td = sub.add_parser("invent-tools", help="四态判决 + Mathematical Tool Discovery")
    p_td.add_argument("--spec", type=Path, required=True)
    p_td.add_argument("--out", type=Path, default=None)

    p_rg = sub.add_parser("route-gate", help="F1 指纹去重 + 死因簇熔断 + L0-L4 路由")
    p_rg.add_argument("--proposal", type=Path, required=True)
    p_rg.add_argument(
        "--state-file",
        type=Path,
        default=None,
        help="跨进程持久化路由状态（指纹/预算/记录/申诉）；不存在则新建，损坏/篡改则拒绝",
    )
    p_rg.add_argument("--estimated-tokens", type=_nonnegative_int, default=0)
    p_rg.add_argument("--estimated-steps", type=_nonnegative_int, default=1, help="L2 提案须 >= 1")
    p_rg.add_argument("--l2-token-budget", type=_nonnegative_int, default=None, help="新建状态时生效；与已有状态不一致则报错（退出码 2）")
    p_rg.add_argument(
        "--l2-step-budget", type=_nonnegative_int, default=None, help="新建状态时生效；与已有状态不一致则报错（退出码 2）"
    )
    p_rg.add_argument("--appeal-reason", default=None, help="随提交一并申诉（跳过折叠/熔断，升格 L3）")
    p_rg.add_argument("--lock-timeout", type=_positive_seconds, default=DEFAULT_STATE_LOCK_TIMEOUT_S,
                      help="等待状态锁的秒数；超时拒绝（退出码 3）")
    p_rg.add_argument("--out", type=Path, default=None)

    p_ap = sub.add_parser("appeal", help="对已记录的提案发起申诉，升格至 L3 复核（需 --state-file）")
    p_ap.add_argument("--state-file", type=Path, required=True)
    p_ap.add_argument("--appeal-id", required=True, help="被申诉的 proposal_id")
    p_ap.add_argument("--appeal-reason", required=True)
    p_ap.add_argument("--lock-timeout", type=_positive_seconds, default=DEFAULT_STATE_LOCK_TIMEOUT_S)
    p_ap.add_argument("--out", type=Path, default=None)

    p_rb = sub.add_parser("run-replay-bench", help="运行 E1/E2/E3 首要数学实验套件")
    p_rb.add_argument("--seed", type=int, default=20261221)
    p_rb.add_argument("--out", type=Path, default=None)
    p_rb.add_argument(
        "--real-atlas",
        type=Path,
        default=None,
        help="真实 pm-atlas 图谱 JSON（亦可用环境变量 PM_REAL_ATLAS_JSON）；提供时额外运行 E1_real_atlas",
    )
    p_rb.add_argument("--real-atlas-label", default=None, help="真实语料标签（默认取文件名）")
    p_rb.add_argument(
        "--corpus-kind",
        choices=("real", "synthetic"),
        default="synthetic",
        help="语料性质（默认 synthetic）；real 还须通过来源核验（pm-atlas 生成器 + entries_sha256 重算 + "
        "--corpus-root 下源文件摘要复核）才可标 measured_real_corpus，否则降级",
    )
    p_rb.add_argument(
        "--corpus-root",
        action="append",
        default=None,
        metavar="SLOT=PATH",
        help="来源核验用的语料根目录（与 pm-atlas index --root 相同写法，可重复；只读）",
    )
    p_rb.add_argument(
        "--exclude-rel-path",
        action="append",
        default=None,
        help="从 E1_real_atlas 语料中额外剔除的源文件 rel_path（可重复）；"
        "本 PR 自建样例 PrimitiveBridgeSample.lean 默认剔除",
    )
    p_rb.add_argument(
        "--no-default-exclude",
        action="store_true",
        help="显式关闭默认剔除（把本 PR 自建样例也计入 E1_real_atlas，仅用于对照）",
    )
    p_rb.add_argument("--pm-atlas-bin", default=None, help="来源核验重新索引所用 pm-atlas（默认 PM_ATLAS_BIN；不搜索 PATH）")
    p_rb.add_argument(
        "--max-atlas-bytes",
        type=int,
        default=MAX_ATLAS_BYTES,
        help="图谱 JSON 大小上限（默认 256 MiB；完整 Mathlib schema v2 图谱实测约 564 MB，需改用子集）",
    )

    p_ag = sub.add_parser("atlas-to-graph", help="pm-atlas 图谱 -> TheoremNode 有向图（含 V5 跨槽检查）")
    p_ag.add_argument("--atlas", type=Path, required=True)
    p_ag.add_argument(
        "--allow-missing-references",
        action="store_true",
        help="atlas 缺 referenced_decls 时显式降级（degraded=true），否则 fail-closed",
    )
    p_ag.add_argument("--slot", action="append", default=None, help="仅保留这些 slot_id（可重复）")
    p_ag.add_argument("--exclude-rel-path", action="append", default=None, help="剔除这些源文件的声明（可重复）")
    p_ag.add_argument("--max-atlas-bytes", type=int, default=MAX_ATLAS_BYTES)
    p_ag.add_argument("--out", type=Path, default=None)

    p_dd = sub.add_parser("dispatch-dry-run", help="GoldbachRoute IR -> 集群作业包（runner-v1 + pm-bridge dry-run）")
    p_dd.add_argument("--route", type=Path, required=True)
    p_dd.add_argument("--proposal", type=Path, default=None)
    p_dd.add_argument("--project-id", required=True)
    p_dd.add_argument("--work-id", required=True)
    p_dd.add_argument("--request-id", required=True)
    p_dd.add_argument("--timeout-secs", type=int, default=3600)
    p_dd.add_argument("--derivation-context", type=Path, default=None, help="闭合路线推导上下文 JSON：{route（discover 输出的闭合路线，含 derivation）, goal, available_facts}；不得含 nodes")
    p_dd.add_argument("--derivation-atlas", type=Path, default=None, help="与 --derivation-context 配套的 pm-atlas 图谱 JSON；定理节点由此重建")
    p_dd.add_argument("--corpus-root", action="append", default=None, metavar="SLOT=PATH", help="闭合派发必需：图谱来源核验（用 PM_ATLAS_BIN 重新索引比对），缺失或核验失败即阻断")
    p_dd.add_argument("--out", type=Path, default=None)

    p_fw = sub.add_parser("flywheel-ingest", help="证毕/失败回流：图谱补丁+KB 草稿 或 陷阱包+熔断器刷新")
    p_fw.add_argument("--package", type=Path, required=True)
    p_fw.add_argument("--record", type=Path, required=True, help="flywheel-closure/v1 或 flywheel-failure/v1 记录")
    p_fw.add_argument("--route", type=Path, default=None, help="证毕回流必需：原 GoldbachRoute IR")
    p_fw.add_argument("--created-at", default=None, help="证毕草稿 created_at（ISO Z）；默认当前 UTC")
    p_fw.add_argument("--derivation-context", type=Path, default=None, help="闭合派发包证毕回流必需：同 dispatch-dry-run")
    p_fw.add_argument("--derivation-atlas", type=Path, default=None, help="同 dispatch-dry-run")
    p_fw.add_argument("--corpus-root", action="append", default=None, metavar="SLOT=PATH", help="闭合派发包回流必需：同 dispatch-dry-run")
    p_fw.add_argument("--kb-draft-dir", type=Path, default=None, help="证毕草稿写出目录（默认不落盘）")
    p_fw.add_argument("--trap-pack", type=Path, default=None, help="失败回流必需：JSONL 陷阱包路径")
    p_fw.add_argument("--expected-trap-sha256", default=None, help="既有陷阱包的固定 CRLF 归一化 SHA-256")
    p_fw.add_argument("--state-file", type=Path, default=None, help="失败回流必需：熔断器状态文件")
    p_fw.add_argument("--out", type=Path, default=None)

    p_ab = sub.add_parser("verify-ab-receipt", help="确定性离线校验同 Token 预算 A/B 对照回执")
    p_ab.add_argument("--receipt", type=Path, required=True)
    p_ab.add_argument(
        "--evidence-root",
        type=Path,
        default=None,
        help="运行证据文件根目录；提供时逐一核对 run_evidence.sha256，未提供则 measured_online_llm 降级为 not_measured",
    )
    p_ab.add_argument("--out", type=Path, default=None)

    args = parser.parse_args(argv)
    if args.cmd == "intake":
        hits: list[dict[str, Any]] = []
        if args.atlas is not None:
            bin_path = find_pm_atlas_bin(args.pm_atlas_bin)
            proc = subprocess.run(
                [str(bin_path), "query", "--atlas", str(args.atlas), "--query", args.query, "--limit", "5"],
                check=True,
                capture_output=True,
                encoding="utf-8",
            )
            hits = json.loads(proc.stdout).get("hits", [])
        proposal = translate_zero_form(args.text, atlas_hits=hits)
        _write_json(proposal, args.out)
        return 0

    if args.cmd == "brief":
        route_ir = load_json_bounded(args.route)
        validate_goldbach_route_ir(route_ir)
        brief = render_decision_brief(route_ir)
        if args.markdown_out is not None:
            atomic_write_bytes(args.markdown_out, brief["markdown"].encode("utf-8"))
        _write_json(brief, args.out)
        return 0

    if args.cmd == "check-cross-slot":
        entry_a = load_json_bounded(args.a)
        entry_b = load_json_bounded(args.b)
        result = check_cross_slot_bridge(entry_a, entry_b)
        _write_json(result, args.out)
        return 1 if result["cross_slot_unaligned"] else 0

    if args.cmd == "eval-assumptions":
        bin_path = find_pm_atlas_bin(args.pm_atlas_bin)
        cmd = [
            str(bin_path),
            "eval-assumptions",
            "--atlas",
            str(args.atlas),
            "--truth",
            str(args.truth),
        ]
        if args.out is not None:
            cmd.extend(["--out", str(args.out)])
        proc = subprocess.run(cmd, check=False)
        return proc.returncode

    if args.cmd == "discover":
        # 任何输入形状错误（顶层非对象、缺 goal、重复 node_id、cost 非数、字符串冒充列表……）
        # 一律以退出码 2 报错，不打印调用栈。
        # 校验阶段捕获 ValueError/KeyError/TypeError；执行阶段只把 ValueError（输入语义拒绝，
        # 如重复 node_id）报成 invalid spec，其余异常照常抛出，避免掩盖程序缺陷。
        try:
            call = _prepare_discover_call(load_json_bounded(args.spec))
        except (ValueError, KeyError, TypeError) as exc:
            print(f"discover: invalid spec: {exc}", file=sys.stderr)
            return 2
        try:
            res = discover_routes(**call)
        except ValueError as exc:
            print(f"discover: invalid spec: {exc}", file=sys.stderr)
            return 2
        _write_json(res, args.out)
        return 0

    if args.cmd == "invent-tools":
        spec = load_json_bounded(args.spec)
        arbiter = spec.get("arbiter_decision") or arbitrate_obstacle(
            discovery_result=spec.get("discovery_result"),
            barrier_evidence=spec.get("barrier_evidence"),
            dual_rep_report=spec.get("dual_rep_report"),
            ledger_barrier_hits=spec.get("ledger_barrier_hits"),
        )
        res = discover_new_tools(
            arbiter_decision=arbiter,
            barrier_spec=spec.get("barrier_spec"),
            candidate_operators=spec.get("candidate_operators"),
            dual_rep_spec=spec.get("dual_rep_spec"),
            transfer_notes=spec.get("transfer_notes"),
        )
        _write_json({"arbiter": arbiter, "tool_discovery": res}, args.out)
        return 0

    if args.cmd == "route-gate":
        proposal = load_json_bounded(args.proposal)
        barriers = load_barrier_clusters()
        state_file: Path | None = args.state_file
        if state_file is not None and _out_conflicts_with_state(args.out, state_file):
            sys.stderr.write("route-gate: --out must not point to the state file or its lock file\n")
            return 2
        out_problem = _out_path_problem(args.out)
        if out_problem:
            sys.stderr.write(f"route-gate: {out_problem}\n")
            return 2
        if state_file is None:
            kwargs: dict[str, Any] = {}
            if args.l2_token_budget is not None:
                kwargs["l2_token_budget"] = args.l2_token_budget
            if args.l2_step_budget is not None:
                kwargs["l2_step_budget"] = args.l2_step_budget
            router = CircuitBreakerRouter(barriers=barriers, **kwargs)
            try:
                res = router.submit_proposal(
                    proposal,
                    estimated_tokens=args.estimated_tokens,
                    estimated_steps=args.estimated_steps,
                    appeal_reason=args.appeal_reason,
                )
            except ValueError as exc:
                sys.stderr.write(f"route-gate: rejected: {exc}\n")
                return 3
            _write_json(res, args.out)
            return 0
        try:
            # 进程间互斥覆盖“读取—决策—写回”整个临界区，防止并发丢失更新/超预算。
            with router_state_lock(state_file, timeout_s=args.lock_timeout):
                if state_file.exists() or state_file.is_symlink():
                    router = CircuitBreakerRouter.from_state_file(state_file, barriers=barriers)
                    conflicts = [
                        f"{name}={given} (state has {have})"
                        for name, given, have in (
                            ("--l2-token-budget", args.l2_token_budget, router.l2_token_budget),
                            ("--l2-step-budget", args.l2_step_budget, router.l2_step_budget),
                        )
                        if given is not None and given != have
                    ]
                    if conflicts:
                        sys.stderr.write(
                            "route-gate: budget flags conflict with existing state: " + "; ".join(conflicts) + "\n"
                        )
                        return 2
                else:
                    kwargs = {}
                    if args.l2_token_budget is not None:
                        kwargs["l2_token_budget"] = args.l2_token_budget
                    if args.l2_step_budget is not None:
                        kwargs["l2_step_budget"] = args.l2_step_budget
                    router = CircuitBreakerRouter(barriers=barriers, **kwargs)
                res = router.submit_proposal(
                    proposal,
                    estimated_tokens=args.estimated_tokens,
                    estimated_steps=args.estimated_steps,
                    appeal_reason=args.appeal_reason,
                )
                res = {**res, "state_sha256": router.save_state(state_file), "router_summary": router.summary()}
        except RouterStateError as exc:
            sys.stderr.write(f"route-gate: refusing to use router state: {exc}\n")
            return 3
        except ValueError as exc:
            sys.stderr.write(f"route-gate: rejected: {exc}\n")
            return 3
        _write_json(res, args.out)
        return 0

    if args.cmd == "appeal":
        if _out_conflicts_with_state(args.out, args.state_file):
            sys.stderr.write("appeal: --out must not point to the state file or its lock file\n")
            return 2
        out_problem = _out_path_problem(args.out)
        if out_problem:
            sys.stderr.write(f"appeal: {out_problem}\n")
            return 2
        try:
            with router_state_lock(args.state_file, timeout_s=args.lock_timeout):
                router = CircuitBreakerRouter.from_state_file(args.state_file, barriers=load_barrier_clusters())
                appeal = router.submit_appeal(args.appeal_id, args.appeal_reason)
                res = {**appeal, "state_sha256": router.save_state(args.state_file), "router_summary": router.summary()}
        except (RouterStateError, KeyError, ValueError) as exc:
            sys.stderr.write(f"appeal: rejected: {exc}\n")
            return 3
        _write_json(res, args.out)
        return 0

    if args.cmd == "run-replay-bench":
        real_path = args.real_atlas or (Path(os.environ["PM_REAL_ATLAS_JSON"]) if os.environ.get("PM_REAL_ATLAS_JSON") else None)
        real = None
        if real_path is not None:
            try:
                roots = _parse_corpus_roots(args.corpus_root)
                atlas = load_atlas(real_path, max_bytes=args.max_atlas_bytes)
                provenance = verify_atlas_provenance(atlas, corpus_roots=roots, pm_atlas_bin=args.pm_atlas_bin)
                excluded = list(args.exclude_rel_path or [])
                if not args.no_default_exclude:
                    excluded = sorted(set(excluded) | set(DEFAULT_E1_EXCLUDED_REL_PATHS))
                graph = build_theorem_graph(atlas, exclude_rel_paths=excluded)
            except (AtlasGraphError, OSError, ValueError) as exc:
                print(f"real atlas rejected (fail-closed): {exc}", file=sys.stderr)
                return 1
            real = {
                "graph": graph,
                "corpus_kind": args.corpus_kind,
                "corpus_label": args.real_atlas_label or real_path.stem,
                "provenance": provenance,
            }
        res = run_replay_suite(seed=args.seed, real_atlas=real)
        _write_json(res, args.out)
        return 0 if res["pipeline_integrity_passed"] else 1

    if args.cmd == "atlas-to-graph":
        try:
            graph = build_theorem_graph(
                load_atlas(args.atlas, max_bytes=args.max_atlas_bytes),
                allow_missing_references=args.allow_missing_references,
                slots=args.slot,
                exclude_rel_paths=args.exclude_rel_path,
            )
        except (AtlasGraphError, OSError, ValueError) as exc:
            print(f"atlas-to-graph rejected: {exc}", file=sys.stderr)
            return 1
        _write_json(graph, args.out)
        return 0

    if args.cmd == "dispatch-dry-run":
        try:
            route_ir = load_json_bounded(args.route)
            proposal = load_json_bounded(args.proposal) if args.proposal is not None else None
            pkg = build_dispatch_package(
                route_ir=route_ir,
                proposal=proposal,
                project_id=args.project_id,
                work_id=args.work_id,
                request_id=args.request_id,
                timeout_secs=args.timeout_secs,
                route_derivation=_load_derivation_context(
                    args.derivation_context, args.derivation_atlas, args.corpus_root
                ),
            )
            _write_json(pkg, args.out)
        except (DispatchError, OSError, ValueError, TypeError, KeyError, AtlasGraphError) as exc:
            print(f"dispatch rejected: {exc}", file=sys.stderr)
            return 1
        return 0 if pkg["dispatchable"] else 3

    if args.cmd == "flywheel-ingest":
        try:
            package = load_record(args.package)
            record = load_record(args.record)
            if record.get("outcome") == "proved":
                if args.route is None:
                    raise FlywheelError("--route is required for closure ingest")
                import datetime as _dt

                created = args.created_at or _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                res = ingest_closure(
                    package=package,
                    route_ir=load_json_bounded(args.route),
                    closure=record,
                    created_at=created,
                    route_derivation=_load_derivation_context(
                        args.derivation_context, args.derivation_atlas, args.corpus_root
                    ),
                )
                if args.kb_draft_dir is not None:
                    args.kb_draft_dir.mkdir(parents=True, exist_ok=True)
                    target = args.kb_draft_dir / res["kb_draft_filename"]
                    try:
                        write_new_file_exclusive(
                            target,
                            (json.dumps(res["kb_draft"], ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
                        )
                    except (UnsafeOutputPath, FileExistsError) as exc:
                        raise FlywheelError(f"refusing to write KB draft: {exc}") from exc
            elif record.get("outcome") == "failed":
                if args.trap_pack is None or args.state_file is None:
                    raise FlywheelError("--trap-pack and --state-file are required for failure ingest")
                res = ingest_failure(
                    package=package,
                    failure=record,
                    trap_pack_path=args.trap_pack,
                    router_state_path=args.state_file,
                    expected_trap_pack_sha256=args.expected_trap_sha256,
                )
            else:
                raise FlywheelError("record outcome must be 'proved' or 'failed'")
            _write_json(res, args.out)
        except (FlywheelError, DispatchError, RouterStateError, OSError, ValueError, TypeError, KeyError) as exc:
            print(f"flywheel-ingest rejected: {exc}", file=sys.stderr)
            return 1
        return 0

    if args.cmd == "verify-ab-receipt":
        try:
            res = verify_ab_receipt_file(args.receipt, evidence_root=args.evidence_root)
        except (OSError, ValueError) as exc:
            print(f"verify-ab-receipt rejected: {exc}", file=sys.stderr)
            return 1
        _write_json(res, args.out)
        return 0 if res["valid"] else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())

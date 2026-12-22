"""Offline two-round research run using research.amplifier's route discovery API.

Input is a bounded JSON object: goal, nodes (TheoremNode fields), and optional
available_facts. Feedback is an explicit rejection of a candidate route ID.
All artifacts are confined to a caller-selected run directory.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Callable

MAX_INPUT = 1_000_000


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def _candidate_id(route: dict[str, Any]) -> str:
    return "route-" + hashlib.sha256(_canonical(route)).hexdigest()[:16]


def _offline_discover(spec: dict[str, Any], feedback_context: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Fixed deterministic replay backend, available in dev without #34."""
    known = set(spec.get("available_facts", []))
    out = []
    excluded = set((feedback_context or {}).get("rejected_candidate_ids", []))
    for n in sorted(spec.get("nodes", []), key=lambda x: x["node_id"]):
        if n.get("conclusion") == spec["goal"] and set(n.get("premises", [])).issubset(known):
            route = {"node_id": n["node_id"], "premises": n.get("premises", []),
                     "conclusion": n["conclusion"], "relation": n.get("relation", "implication")}
            if _candidate_id(route) not in excluded:
                out.append(route)
    return out


def _m3_discover(spec: dict[str, Any], feedback_context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Adapter to #34's existing theorem route discovery API."""
    from research.amplifier import (
        TheoremNode, arbitrate_obstacle, check_cross_slot_bridge, discover_routes,
    )

    nodes = [TheoremNode(
        node_id=n["node_id"], slot_id=n.get("slot_id", "offline"),
        qualified_name=n.get("qualified_name", n["node_id"]), premises=tuple(n.get("premises", [])),
        conclusion=n["conclusion"], assumptions=tuple(n.get("assumptions", [])),
        primitive_only=bool(n.get("primitive_only", True)), cost=float(n.get("cost", 1)),
        tactic_tag=n.get("tactic_tag", "CUSTOM"), relation=n.get("relation", "unspecified"),
        triple=n.get("triple", {}),
    ) for n in spec.get("nodes", [])]
    result = discover_routes(
        goal=spec["goal"], nodes=nodes, available_facts=spec.get("available_facts", []),
        max_depth=spec.get("max_depth", 3), max_bridges=spec.get("max_bridges", 5),
    )
    arbiter = arbitrate_obstacle(discovery_result=result)
    rejected = set((feedback_context or {}).get("rejected_candidate_ids", []))
    nodes_by_id = {node.node_id: node for node in nodes}
    routes = result.get("routes", [])
    blocked_route_ids: set[int] = set()
    for route in routes:
        native_checks = route.get("v5_checks")
        if native_checks is not None:
            # Native #34 checks follow actual dependency edges; preserve and trust
            # their evidence without rewriting the route or its candidate digest.
            v5_blocked = any(
                bool(check.get("cross_slot_unaligned"))
                or bool(check.get("auto_assembly_blocked"))
                for check in native_checks
            )
        else:
            # M2-compatible fallback: no native V5 evidence exists, so verify each
            # adjacent theorem step independently using its supplied signature triple.
            path_ids = route.get("path_node_ids", [])
            path_nodes = [nodes_by_id[node_id] for node_id in path_ids if node_id in nodes_by_id]
            v5_checks = []
            if len(path_nodes) != len(path_ids):
                v5_checks.append({"cross_slot_unaligned": True, "auto_assembly_blocked": True})
            dependency_pairs: set[tuple[str, str]] = set()
            derivation = route.get("derivation")
            steps = derivation.get("steps") if isinstance(derivation, dict) else None
            step_nodes = {
                step.get("step_id"): step.get("node_id")
                for step in (steps or [])
                if isinstance(step, dict) and step.get("source") == "theorem"
                and isinstance(step.get("node_id"), str)
            }
            complete_edges = isinstance(steps, list) and bool(steps)
            if complete_edges:
                for step in steps:
                    if not isinstance(step, dict) or step.get("source") != "theorem":
                        continue
                    child_id = step.get("node_id")
                    parent_ids = step.get("premise_step_ids")
                    if not isinstance(child_id, str) or not isinstance(parent_ids, list):
                        complete_edges = False
                        break
                    for parent_step_id in parent_ids:
                        parent_id = step_nodes.get(parent_step_id)
                        if parent_id is not None and parent_id != child_id:
                            dependency_pairs.add((parent_id, child_id))
            if not complete_edges:
                # M2 may omit complete derivation edges. Check every cross-slot
                # theorem pair conservatively so non-adjacent dependencies cannot pass.
                dependency_pairs = {
                    (left.node_id, right.node_id)
                    for i, left in enumerate(path_nodes)
                    for right in path_nodes[i + 1:]
                    if left.slot_id != right.slot_id
                }
            for left_id, right_id in sorted(dependency_pairs):
                left, right = nodes_by_id.get(left_id), nodes_by_id.get(right_id)
                if left is None or right is None or left.slot_id == right.slot_id:
                    continue
                left_entry = {"slot_id": left.slot_id, "primitive_only": left.primitive_only,
                              "triple": left.triple}
                right_entry = {"slot_id": right.slot_id, "primitive_only": right.primitive_only,
                              "triple": right.triple}
                try:
                    v5_checks.append(check_cross_slot_bridge(left_entry, right_entry))
                except Exception:
                    v5_checks.append({"cross_slot_unaligned": True, "auto_assembly_blocked": True})
            v5_blocked = any(
                bool(check.get("cross_slot_unaligned"))
                or bool(check.get("auto_assembly_blocked"))
                for check in v5_checks
            )
        if (bool(route.get("v5_blocked")) or bool(route.get("cross_slot_unaligned"))
                or bool(route.get("auto_assembly_blocked")) or v5_blocked):
            blocked_route_ids.add(id(route))
    eligible = [r for r in routes
                if r.get("closed") is True
                and bool(r.get("path_node_ids"))
                and not r.get("v4_trivial_bridge")
                and id(r) not in blocked_route_ids]
    return {"routes": [r for r in eligible if _candidate_id(r) not in rejected],
            "amplifier_check": {
                "tool_discovery": {"status": "called", "decision": arbiter,
                                   "reason": "existing four-state arbiter on actual discovery result"},
                "bridge_gate": {"status": "called", "eligible_closed_routes": len(eligible),
                                "blocked_open_or_unverified": len(result.get("routes", [])) - len(eligible)},
                "circuit_breaker": {"status": "not_applicable", "reason": "no Proposal IR exists for a discovered route"},
                "cluster_dispatch": {"status": "not_applicable", "reason": "discovery route is not a validated GoldbachRoute IR with dispatch contract IDs"},
            }}


def _atomic_json(path: Path, value: Any) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _repair_event_log(path: Path, rounds: list[dict[str, Any]], events: list[dict[str, Any]] | None = None) -> None:
    """Rebuild the event journal from committed state; safe after torn writes."""
    lines = [json.dumps(event, sort_keys=True) for event in (events or [])]
    for item in rounds:
        if "feedback_receipt_id" not in item or "verdict" not in item:
            continue
        lines.append(json.dumps({
            "event": "receipt",
            "round": item["round"],
            "candidate_id": item["candidate_id"],
            "parent_id": item.get("parent_id"),
            "receipt_id": item["feedback_receipt_id"],
            "verdict": item["verdict"],
            "basis": item.get("basis"),
            "mode": "replay",
        }, sort_keys=True))
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    os.replace(tmp, path)


def run(spec: dict[str, Any], run_dir: Path, *, seed: int = 37,
        max_rounds: int = 2, max_seconds: float = 30.0,
        max_candidates: int = 8, feedback: bool = True,
        max_calls: int = 2, cancel_file: Path | None = None,
        discovery: Callable[..., list[dict[str, Any]]] | None = None,
        feedback_receipts: list[dict[str, Any]] | None = None,
        backend: str = "offline") -> dict[str, Any]:
    """Run deterministic replay rounds with atomic recovery and bounded calls."""
    if max_rounds < 1 or max_rounds > 2 or max_candidates < 1 or max_candidates > 32 or max_calls < 1 or max_calls > 2:
        raise ValueError("limits exceed offline runner bounds (rounds/calls 1..2, candidates 1..32)")
    if not isinstance(spec, dict) or not isinstance(spec.get("goal"), str) or not spec["goal"].strip():
        raise ValueError("input requires a non-empty goal")
    if len(_canonical(spec)) > MAX_INPUT:
        raise ValueError("input exceeds 1 MB")
    external_receipts = feedback_receipts is not None
    if not feedback and external_receipts and feedback_receipts:
        raise ValueError("no-feedback control cannot consume feedback receipts")
    for item in feedback_receipts or []:
        if not isinstance(item, dict):
            raise ValueError("feedback receipt must be an object")
        if item.get("verdict") not in ("accepted", "rejected"):
            raise ValueError("feedback receipt verdict must be accepted or rejected")
        if not isinstance(item.get("receipt_id"), str) or not item["receipt_id"].strip():
            raise ValueError("feedback receipt receipt_id must be a non-empty string")
        if external_receipts and (not isinstance(item.get("candidate_id"), str) or not item["candidate_id"].strip()):
            raise ValueError("explicit feedback receipt requires a non-empty candidate_id")
    run_dir.mkdir(parents=True, exist_ok=True)
    state_path = run_dir / "run.json"
    events_path = run_dir / "events.jsonl"
    # Deadline is wall-clock persisted, so restarting cannot reset the budget.
    config = {"spec": spec, "seed": seed, "max_rounds": max_rounds,
              "max_seconds": max_seconds, "max_candidates": max_candidates,
              "max_calls": max_calls, "feedback": feedback,
              "feedback_receipts": feedback_receipts, "backend": backend}
    digest = hashlib.sha256(_canonical(config)).hexdigest()
    now = time.time()
    if state_path.exists():
        saved = json.loads(state_path.read_text(encoding="utf-8"))
        if saved.get("input_sha256") != digest:
            raise ValueError("run directory belongs to different input or run configuration")
        if saved.get("status") in ("complete", "no_candidate", "duplicate_receipt", "round_limit", "timeout", "invalid_receipt"):
            _repair_event_log(events_path, saved.get("rounds", []), saved.get("events", []))
            return saved
    deadline = saved.get("deadline_epoch", now + max_seconds) if state_path.exists() else now + max_seconds
    rounds = list(saved.get("rounds", [])) if state_path.exists() else []
    calls_started = int(saved.get("calls_started", 0)) if state_path.exists() else 0
    feedback_cursor = (int(saved.get("feedback_cursor", len(saved.get("feedback_receipt_ids", []))))
                       if state_path.exists() else 0)
    seen = set(saved.get("seen_candidate_ids", [])) if state_path.exists() else set()
    receipts = set(saved.get("feedback_receipt_ids", [])) if state_path.exists() else set()
    events = list(saved.get("events", [])) if state_path.exists() else []
    if discovery is None:
        if backend == "offline":
            discovery = _offline_discover
        elif backend == "m3":
            discovery = _m3_discover
        else:
            raise ValueError("backend must be offline or m3")
    if feedback_receipts is None and feedback:
        feedback_receipts = [
            {"receipt_id": "replay-reject-first", "verdict": "rejected"},
            {"receipt_id": "replay-accept-second", "verdict": "accepted"},
        ]
    feedback_receipts = feedback_receipts or []
    status = "running"
    initial = {
        "schema": "research-feedback-run/v1", "input_sha256": digest,
        "goal": spec["goal"], "backend": backend, "seed": seed, "mode": "replay", "status": status,
        "deadline_epoch": deadline, "rounds": rounds, "calls_started": calls_started,
        "feedback_cursor": feedback_cursor,
        "events": events,
        "seen_candidate_ids": sorted(seen), "feedback_receipt_ids": sorted(receipts),
        "limits": {"max_rounds": max_rounds, "max_seconds": max_seconds,
                   "max_candidates": max_candidates, "max_concurrency": 1, "max_calls": max_calls},
        "usage": {"tokens": None, "verified": False, "reason": "offline replay; no model calls"},
    }
    if not state_path.exists():
        _atomic_json(state_path, initial)
    while calls_started < min(max_rounds, max_calls):
        if cancel_file and cancel_file.exists():
            status = "cancelled"; break
        if time.time() >= deadline:
            status = "timeout"; break
        if calls_started >= max_calls:
            status = "budget_exhausted"; break
        # Pre-debit is durable before entering an injected/possibly remote call.
        calls_started += 1
        pre_call = {
            "schema": "research-feedback-run/v1", "input_sha256": digest,
            "goal": spec["goal"], "backend": backend, "seed": seed, "mode": "replay", "status": "running",
            "deadline_epoch": deadline, "rounds": rounds,
            "calls_started": calls_started, "feedback_cursor": feedback_cursor,
            "events": events, "seen_candidate_ids": sorted(seen),
            "feedback_receipt_ids": sorted(receipts),
            "limits": {"max_rounds": max_rounds, "max_seconds": max_seconds,
                       "max_candidates": max_candidates, "max_concurrency": 1, "max_calls": max_calls},
            "usage": {"tokens": None, "verified": False, "reason": "offline replay; no model calls"},
        }
        events.append({"event": "discovery_started", "round": calls_started,
                       "backend": backend, "goal": spec["goal"], "seed": seed})
        pre_call["events"] = events
        _atomic_json(state_path, pre_call)
        rejected_ids = [r["candidate_id"] for r in rounds if r.get("verdict") == "rejected"]
        context = {"seed": seed, "round": calls_started,
                   "rejected_candidate_ids": rejected_ids,
                   "previous_feedback": rounds[-1].get("feedback") if rounds else None}
        try:
            discovery_output = discovery(spec, context)
            if isinstance(discovery_output, dict):
                routes = discovery_output.get("routes", [])[:max_candidates]
                amplifier_check = discovery_output.get("amplifier_check", {})
            else:
                routes = discovery_output[:max_candidates]
                amplifier_check = {
                    "tool_discovery": {"status": "not_applicable", "reason": "offline fixed replay backend has no theorem graph evidence"},
                    "circuit_breaker": {"status": "not_applicable", "reason": "offline route fixtures are not Proposal IR"},
                    "cluster_dispatch": {"status": "not_applicable", "reason": "offline route fixtures are not validated route IR"},
                }
        except Exception as exc:
            events.append({"event": "discovery_failed", "round": calls_started,
                           "backend": backend, "goal": spec["goal"],
                           "reason": str(exc), "error_type": type(exc).__name__})
            failed = {
                "schema": "research-feedback-run/v1",
                "input_sha256": digest,
                "goal": spec["goal"], "backend": backend,
                "seed": seed,
                "mode": "replay",
                "status": "interrupted",
                "last_failure": {"round": calls_started, "type": type(exc).__name__, "reason": str(exc)},
                "deadline_epoch": deadline,
                "rounds": rounds, "calls_started": calls_started,
                "feedback_cursor": feedback_cursor, "events": events,
                "seen_candidate_ids": sorted(seen),
                "feedback_receipt_ids": sorted(receipts),
                "limits": {"max_rounds": max_rounds, "max_seconds": max_seconds,
                           "max_candidates": max_candidates, "max_concurrency": 1, "max_calls": max_calls},
                "usage": {"tokens": None, "verified": False, "reason": "offline replay; no model calls"},
            }
            _atomic_json(state_path, failed)
            _repair_event_log(events_path, rounds, events)
            raise
        if time.time() >= deadline:
            events.append({"event": "discovery_timed_out", "round": calls_started,
                           "backend": backend, "goal": spec["goal"], "reason": "result arrived after deadline"})
            status = "timeout"
            break
        events.append({"event": "discovery_result", "round": calls_started,
                       "backend": backend, "goal": spec["goal"],
                       "candidate_ids": [_candidate_id(route) for route in routes],
                       "amplifier_check": amplifier_check})
        first_id = _candidate_id(routes[0]) if routes else None
        fresh = [(routes[0], first_id)] if routes and first_id not in seen else []
        if not fresh:
            duplicate_ids = [first_id] if first_id is not None and first_id in seen else []
            exhausted = calls_started >= min(max_rounds, max_calls)
            rounds.append({"round": calls_started, "status": "duplicate_candidate" if duplicate_ids else "no_candidate",
                           "candidate_ids": duplicate_ids, "counts_as_new_result": False,
                           "feedback": context.get("previous_feedback")})
            status = "no_candidate" if not routes and exhausted else "running"
            _atomic_json(state_path, {**pre_call, "events": events, "rounds": rounds, "status": status})
            if status == "no_candidate" or exhausted:
                break
            continue
        route, cid = fresh[0]
        seen.add(cid)
        has_feedback = feedback_cursor < len(feedback_receipts)
        rec = feedback_receipts[feedback_cursor] if has_feedback else None
        rid = rec["receipt_id"] if rec else None
        if rec is not None:
            if external_receipts and rec.get("candidate_id") != cid:
                status = "invalid_receipt"
                events.append({"event": "receipt_rejected", "round": calls_started,
                               "receipt_id": rid, "candidate_id": cid,
                               "reason": "candidate_id mismatch"})
                rounds.append({"round": calls_started, "candidate_id": cid,
                               "feedback_receipt_id": rid, "status": status,
                               "counts_as_new_result": False})
                _atomic_json(state_path, {**pre_call, "goal": spec["goal"], "backend": backend,
                                          "events": events, "rounds": rounds, "status": status})
                break
            if rec.get("candidate_id", cid) != cid:
                raise ValueError("feedback receipt candidate_id mismatch")
        if rid is not None and rid in receipts:
            rounds.append({"round": calls_started, "status": "duplicate_receipt",
                           "candidate_id": cid, "feedback_receipt_id": rid,
                           "counts_as_new_result": False})
            status = "duplicate_receipt"
            break
        if rec is not None:
            feedback_cursor += 1
        if rid is not None:
            receipts.add(rid)
        parent = next((item["candidate_id"] for item in reversed(rounds)
                       if "candidate_id" in item), None)
        verdict = rec["verdict"] if rec else "unreviewed"
        rounds.append({"round":calls_started,"candidate_id":cid,"parent_id":parent,
          "feedback_receipt_id":rid,"route":route,"verdict":verdict,
          "feedback": rec, "counts_as_new_result": verdict == "accepted",
          "basis":"replay_feedback" if rec else "no_feedback_control"})
        status="complete" if verdict == "accepted" else "running"
        snap={"schema":"research-feedback-run/v1","input_sha256":digest,"goal":spec["goal"],"backend":backend,"seed":seed,"mode":"replay",
          "status":status,"deadline_epoch":deadline,"rounds":rounds,"calls_started":calls_started,"feedback_cursor":feedback_cursor,"events":events,
          "seen_candidate_ids":sorted(seen),
          "feedback_receipt_ids":sorted(receipts),"limits":{"max_rounds":max_rounds,"max_seconds":max_seconds,
          "max_candidates":max_candidates,"max_concurrency":1,"max_calls":max_calls},
          "usage":{"tokens":None,"verified":False,"reason":"offline replay; no model calls"}}
        _atomic_json(state_path,snap)
        _repair_event_log(events_path, rounds, events)
        if verdict in ("rejected", "unreviewed"):
            status = "running"
        else:
            status="complete"; break
    if status == "running": status = "round_limit" if len(rounds) >= max_rounds else "budget_exhausted"
    snap=json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    snap.update(status=status, goal=spec["goal"], backend=backend, events=events,
                rounds=rounds, calls_started=calls_started, feedback_cursor=feedback_cursor,
                seen_candidate_ids=sorted(seen), feedback_receipt_ids=sorted(receipts))
    _atomic_json(state_path,snap)
    _repair_event_log(events_path, rounds, events)
    return snap


def main(argv: list[str] | None = None) -> int:
    p=argparse.ArgumentParser(description="offline bounded two-round amplifier feedback replay")
    p.add_argument("--spec",type=Path,required=True); p.add_argument("--run-dir",type=Path,required=True)
    p.add_argument("--seed",type=int,default=37); p.add_argument("--max-seconds",type=float,default=30)
    p.add_argument("--no-feedback",action="store_true"); p.add_argument("--cancel-file",type=Path)
    p.add_argument("--backend",choices=("offline", "m3"),default="offline")
    a=p.parse_args(argv)
    try: result=run(json.loads(a.spec.read_text(encoding="utf-8")),a.run_dir,seed=a.seed,max_seconds=a.max_seconds,feedback=not a.no_feedback,cancel_file=a.cancel_file,backend=a.backend)
    except Exception as e: p.error(str(e))
    print(json.dumps(result,indent=2,sort_keys=True)); return 0 if result["status"]=="complete" else 1

if __name__ == "__main__": raise SystemExit(main())

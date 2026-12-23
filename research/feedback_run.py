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

    def to_node(n: dict[str, Any]) -> TheoremNode:
        return TheoremNode(node_id=n["node_id"], slot_id=n.get("slot_id", "offline"),
            qualified_name=n.get("qualified_name", n["node_id"]), premises=tuple(n.get("premises", [])),
            conclusion=n["conclusion"], assumptions=tuple(n.get("assumptions", [])),
            primitive_only=bool(n.get("primitive_only", True)), cost=float(n.get("cost", 1)),
            tactic_tag=n.get("tactic_tag", "CUSTOM"), relation=n.get("relation", "unspecified"),
            triple=n.get("triple", {}))
    nodes = [to_node(n) for n in spec.get("nodes", [])]
    selected_ids = (feedback_context or {}).get("selected_node_ids", [])
    library = {n.get("node_id"): n for n in spec.get("candidate_library", []) if isinstance(n, dict)}
    if not isinstance(selected_ids, list) or not all(node_id in library for node_id in selected_ids):
        raise ValueError("feedback candidate_refs must name entries in the frozen candidate_library")
    selected_nodes = [to_node(library[node_id]) for node_id in selected_ids]
    known_ids = {node.node_id for node in nodes}
    if known_ids.intersection(node.node_id for node in selected_nodes):
        raise ValueError("candidate_library node_id duplicates an active node")
    nodes.extend(selected_nodes)
    search_nodes = nodes
    max_depth = spec.get("max_depth", 3)
    result = discover_routes(
        goal=spec["goal"], nodes=search_nodes, available_facts=spec.get("available_facts", []),
        max_depth=max_depth, max_bridges=spec.get("max_bridges", 5),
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
    gap_routes = [r for r in routes if r.get("closed") is False
                  and r.get("bridge_lemma") and not r.get("v4_trivial_bridge")
                  and not r.get("v5_blocked") and not r.get("cross_slot_unaligned")
                  and id(r) not in blocked_route_ids]
    return {"routes": [r for r in eligible if _candidate_id(r) not in rejected],
            "gap_routes": [r for r in gap_routes if _candidate_id(r) not in rejected],
            "amplifier_check": {
                "tool_discovery": {"status": "called", "decision": arbiter,
                                   "reason": "existing four-state arbiter on actual discovery result"},
                "bridge_gate": {"status": "called", "eligible_closed_routes": len(eligible),
                                "blocked_open_or_unverified": len(result.get("routes", [])) - len(eligible)},
                "circuit_breaker": {"status": "not_applicable", "reason": "supply proposal_ir to run() to execute the local proposal gate"},
                "cluster_dispatch": {"status": "not_applicable", "reason": "supply route_ir to run() to execute the local dry-run dispatch gate"},
            }}


def _local_ir_gates(proposal_ir: dict[str, Any] | None, route_ir: dict[str, Any] | None,
                    *, token_budget: int, step_budget: int) -> dict[str, Any]:
    """Validate/route the proposal locally. Dispatch is deferred until a closed candidate exists."""
    if proposal_ir is None and route_ir is None:
        return {"status": "not_requested", "proposal": None, "dispatch": None}
    from research.amplifier import CircuitBreakerRouter, validate_goldbach_route_ir, validate_proposal_ir
    gate: dict[str, Any] = {"status": "checked", "proposal": None, "dispatch": None}
    if proposal_ir is not None:
        validate_proposal_ir(proposal_ir)
        router = CircuitBreakerRouter(l2_token_budget=token_budget, l2_step_budget=step_budget, audit_rate=0)
        gate["proposal"] = router.submit_proposal(proposal_ir, estimated_tokens=1, estimated_steps=1)
        decision = gate["proposal"].get("action")
        gate["proposal"]["decision"] = decision
        if decision not in ("auto_approved", "auto_approved_within_budget"):
            gate["status"] = "budget_rejected" if decision == "paused_budget_exceeded" else "proposal_blocked"
            gate["dispatch"] = {"dispatchable": False, "blocked_reason": decision, "invoked": False}
            return gate
    if route_ir is not None:
        validate_goldbach_route_ir(route_ir)
    gate["status"] = "proposal_approved" if proposal_ir is not None else "route_template_validated"
    return gate


def _dispatch_closed_route(route: dict[str, Any], candidate_id: str, goal: str,
                           proposal: dict[str, Any], route_template: dict[str, Any] | None,
                           nodes: list[dict[str, Any]], route_derivation_base: dict[str, Any] | None) -> dict[str, Any]:
    from research.amplifier import build_dispatch_package, build_goldbach_route_ir
    if not isinstance(route_derivation_base, dict) or not isinstance(route.get("derivation"), dict):
        return {"invoked": False, "discovery_closed": route.get("closed") is True,
                "dispatchable": False, "blocked_reason": "verified_route_derivation_required"}
    theorem_triples = [node.get("triple", {}) for node in nodes
                       if node.get("node_id") in set(route.get("path_node_ids", []))]
    expected_ir = build_goldbach_route_ir(route_id=candidate_id, proposal_id=proposal["proposal_id"],
        tactic_tag=proposal["tactic_tag"], goal_statement=goal,
        explicit_assumptions=list(route.get("assumptions", [])), theorem_triples=theorem_triples,
        bridge_lemmas=[route["bridge_lemma"]] if route.get("bridge_lemma") else [],
        arbiter_state="TOOL_FOUND", autonomy_level=proposal.get("autonomy_level", "L2"),
        cross_slot_unaligned=bool(route.get("cross_slot_unaligned")))
    route_ir = expected_ir
    if route_template is not None:
        claim = route_template["claim"]
        if (route_template.get("claim_sha256") != expected_ir["claim_sha256"]
                or claim != expected_ir["claim"]):
            return {"invoked": False, "discovery_closed": True, "dispatchable": False,
                    "blocked_reason": "route_ir_claim_differs_from_discovered_candidate"}
        route_ir = route_template
    derivation = ({**route_derivation_base, "route": route, "goal": goal}
                  if route_derivation_base is not None else None)
    package = build_dispatch_package(route_ir=route_ir, project_id="local-feedback",
        work_id=candidate_id, request_id=f"feedback-{candidate_id}", proposal=proposal,
        route_derivation=derivation)
    derivation_check = package.get("derivation_check") or {}
    verified_closed = (package.get("route_kind") == "closed_derivation"
                       and derivation_check.get("ok") is True)
    return {"invoked": True, "discovery_closed": route.get("closed") is True,
            "closed_derivation": package.get("route_kind") == "closed_derivation",
            "derivation_check_ok": derivation_check.get("ok") is True,
            "dispatchable": bool(package["dispatchable"]) and verified_closed,
            "blocked_reason": package.get("blocked_reason"), "claim_sha256": package.get("claim_sha256"),
            "package_sha256": package.get("package_sha256"), "dry_run": package.get("dry_run"),
            "route_id": package.get("route_id"),
            "derivation_errors": (package.get("derivation_check") or {}).get("errors", [])}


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
        backend: str = "offline", proposal_ir: dict[str, Any] | None = None,
        route_ir: dict[str, Any] | None = None, local_token_budget: int = 200_000,
        local_step_budget: int = 50, route_derivation_base: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run deterministic replay rounds with atomic recovery and bounded calls."""
    if max_rounds < 1 or max_rounds > 2 or max_candidates < 1 or max_candidates > 32 or max_calls < 1 or max_calls > 2:
        raise ValueError("limits exceed offline runner bounds (rounds/calls 1..2, candidates 1..32)")
    if not isinstance(spec, dict) or not isinstance(spec.get("goal"), str) or not spec["goal"].strip():
        raise ValueError("input requires a non-empty goal")
    if len(_canonical(spec)) > MAX_INPUT:
        raise ValueError("input exceeds 1 MB")
    if route_ir is not None and proposal_ir is None:
        raise ValueError("route_ir requires proposal_ir for bound local gate dispatch")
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
        if "facts" in item:
            raise ValueError("feedback receipts cannot assert facts; select frozen candidate_refs instead")
        if "candidate_refs" in item and (not isinstance(item["candidate_refs"], list) or not all(isinstance(ref, str) and ref.strip() for ref in item["candidate_refs"])):
            raise ValueError("feedback receipt candidate_refs must be non-empty strings")
    run_dir.mkdir(parents=True, exist_ok=True)
    state_path = run_dir / "run.json"
    events_path = run_dir / "events.jsonl"
    # Deadline is wall-clock persisted, so restarting cannot reset the budget.
    config = {"spec": spec, "seed": seed, "max_rounds": max_rounds,
              "max_seconds": max_seconds, "max_candidates": max_candidates,
              "max_calls": max_calls, "feedback": feedback,
              "feedback_receipts": feedback_receipts, "backend": backend,
              "proposal_ir": proposal_ir, "route_ir": route_ir,
              "local_token_budget": local_token_budget, "local_step_budget": local_step_budget,
              "route_derivation_base": route_derivation_base}
    digest = hashlib.sha256(_canonical(config)).hexdigest()
    now = time.time()
    if state_path.exists():
        saved = json.loads(state_path.read_text(encoding="utf-8"))
        if saved.get("input_sha256") != digest:
            raise ValueError("run directory belongs to different input or run configuration")
        migrated = False
        for item in saved.get("rounds", []):
            if item.get("status") != "gap_open" or item.get("verdict") in ("accepted", "rejected", "unreviewed"):
                continue
            old_feedback = item.get("feedback")
            item["verdict"] = (old_feedback.get("verdict")
                               if isinstance(old_feedback, dict) and old_feedback.get("verdict") in ("accepted", "rejected")
                               else "unreviewed")
            migrated = True
        if migrated:
            _atomic_json(state_path, saved)
        if saved.get("status") in ("complete", "no_candidate", "duplicate_receipt", "round_limit", "timeout", "invalid_receipt", "dispatch_blocked", "budget_rejected", "proposal_blocked"):
            _repair_event_log(events_path, saved.get("rounds", []), saved.get("events", []))
            return saved
    local_gate_receipt = (saved.get("local_gate_receipt") if state_path.exists() and "local_gate_receipt" in saved
                          else _local_ir_gates(proposal_ir, route_ir, token_budget=local_token_budget,
                                               step_budget=local_step_budget))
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
        "feedback_cursor": feedback_cursor, "local_gate_receipt": local_gate_receipt,
        "events": events,
        "seen_candidate_ids": sorted(seen), "feedback_receipt_ids": sorted(receipts),
        "limits": {"max_rounds": max_rounds, "max_seconds": max_seconds,
                   "max_candidates": max_candidates, "max_concurrency": 1, "max_calls": max_calls},
        "usage": {"tokens": None, "verified": False, "reason": "offline replay; no model calls"},
    }
    if not state_path.exists():
        _atomic_json(state_path, initial)
    if local_gate_receipt.get("status") in ("budget_rejected", "proposal_blocked"):
        status = local_gate_receipt["status"]
    while status == "running" and calls_started < min(max_rounds, max_calls):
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
            "local_gate_receipt": local_gate_receipt,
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
        previous_feedback = rounds[-1].get("feedback") if rounds else None
        context = {"seed": seed, "round": calls_started,
                   "rejected_candidate_ids": rejected_ids,
                   "previous_feedback": previous_feedback,
                   "selected_node_ids": previous_feedback.get("candidate_refs", []) if isinstance(previous_feedback, dict) else []}
        try:
            discovery_output = discovery(spec, context)
            gap_candidate = False
            if isinstance(discovery_output, dict):
                routes = discovery_output.get("routes", [])[:max_candidates]
                if not routes and discovery_output.get("gap_routes"):
                    routes = discovery_output["gap_routes"][:max_candidates]
                    gap_candidate = bool(routes)
                amplifier_check = discovery_output.get("amplifier_check", {})
                if local_gate_receipt.get("proposal") is not None:
                    amplifier_check["circuit_breaker"] = {"status": "called", "decision": local_gate_receipt["proposal"].get("decision"),
                                                           "budget": {"tokens": local_token_budget, "steps": local_step_budget}}
                if proposal_ir is not None:
                    amplifier_check["cluster_dispatch"] = {"status": "deferred_until_closed_route",
                        "reason": "wait for a closed candidate and verified route_derivation before dry-run dispatch",
                        "route_template_sha256": route_ir.get("claim_sha256") if route_ir else None}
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
                "feedback_cursor": feedback_cursor, "local_gate_receipt": local_gate_receipt,
                "events": events, "seen_candidate_ids": sorted(seen),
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
        if gap_candidate:
            from research.amplifier import normalize_statement_strict
            bridge = route.get("bridge_lemma") or {}
            gap_statement = bridge.get("conclusion")
            gap_key = normalize_statement_strict(gap_statement) if isinstance(gap_statement, str) else None
            selected_refs = [node.get("node_id") for node in spec.get("candidate_library", [])
                             if isinstance(node, dict) and isinstance(node.get("conclusion"), str)
                             and gap_key is not None
                             and normalize_statement_strict(node["conclusion"]) == gap_key]
            explicit_refs = rec.get("candidate_refs", []) if rec else []
            if explicit_refs and sorted(set(explicit_refs)) != sorted(set(selected_refs)):
                status = "invalid_receipt"
                rounds.append({"round": calls_started, "candidate_id": cid, "status": status,
                               "feedback_receipt_id": rid, "counts_as_new_result": False,
                               "reason": "candidate_refs do not match frozen rules that conclude the missing premise"})
                break
            gap_filled = False  # only a later closed route can establish gap closure
            rounds.append({"round": calls_started, "candidate_id": cid, "status": "gap_open",
                           "verdict": rec["verdict"] if rec else "unreviewed",
                           "gap_statement": gap_statement, "feedback_receipt_id": rid,
                           "feedback": ({**rec, "candidate_refs": selected_refs} if rec else None),
                           "candidate_refs": selected_refs, "gap_filled_by_feedback": gap_filled,
                           "counts_as_new_result": False, "basis": "explicit_gap_feedback" if rec else "no_feedback_control"})
            snap={"schema":"research-feedback-run/v1","input_sha256":digest,"goal":spec["goal"],"backend":backend,"seed":seed,"mode":"replay",
              "status":"running","deadline_epoch":deadline,"rounds":rounds,"calls_started":calls_started,"feedback_cursor":feedback_cursor,"local_gate_receipt":local_gate_receipt,"events":events,
              "seen_candidate_ids":sorted(seen),"feedback_receipt_ids":sorted(receipts),"limits":{"max_rounds":max_rounds,"max_seconds":max_seconds,
              "max_candidates":max_candidates,"max_concurrency":1,"max_calls":max_calls},
              "usage":{"tokens":None,"verified":False,"reason":"offline replay; no model calls"}}
            _atomic_json(state_path,snap); _repair_event_log(events_path,rounds,events)
            status="running"
            continue
        parent = next((item["candidate_id"] for item in reversed(rounds)
                       if "candidate_id" in item), None)
        verdict = rec["verdict"] if rec else "unreviewed"
        dispatch_blocked = False
        if verdict == "accepted" and proposal_ir is not None:
            dispatch_receipt = _dispatch_closed_route(route, cid, spec["goal"], proposal_ir, route_ir,
                [*spec.get("nodes", []), *spec.get("candidate_library", [])], route_derivation_base)
            local_gate_receipt["dispatch"] = dispatch_receipt
            dispatch_blocked = not dispatch_receipt.get("dispatchable")
            if dispatch_blocked:
                verdict = "dispatch_blocked"
            events.append({"event": "local_dispatch_gate", "round": calls_started,
                           "candidate_id": cid, **dispatch_receipt})
            if time.time() >= deadline:
                events.append({"event": "discovery_timed_out", "round": calls_started,
                               "backend": backend, "goal": spec["goal"],
                               "reason": "dispatch result arrived after deadline"})
                status = "timeout"
                local_gate_receipt["status"] = "dispatch_timed_out"
                rounds.append({"round": calls_started, "candidate_id": cid,
                               "parent_id": next((item["candidate_id"] for item in reversed(rounds)
                                                  if "candidate_id" in item), None),
                               "feedback_receipt_id": rid, "route": route, "verdict": "timeout",
                               "feedback": rec, "counts_as_new_result": False,
                               "basis": "late_dispatch_result"})
                _atomic_json(state_path, {**pre_call, "events": events, "rounds": rounds,
                                          "status": status, "seen_candidate_ids": sorted(seen),
                                          "feedback_cursor": feedback_cursor,
                                          "feedback_receipt_ids": sorted(receipts),
                                          "local_gate_receipt": local_gate_receipt})
                _repair_event_log(events_path, rounds, events)
                break
            local_gate_receipt["status"] = "dispatch_ready" if dispatch_receipt.get("dispatchable") else "dispatch_blocked"
        rounds.append({"round":calls_started,"candidate_id":cid,"parent_id":parent,
          "feedback_receipt_id":rid,"route":route,"verdict":verdict,
          "feedback": rec, "counts_as_new_result": verdict == "accepted",
          "basis":"replay_feedback" if rec else "no_feedback_control"})
        status="complete" if verdict == "accepted" else ("dispatch_blocked" if dispatch_blocked else "running")
        snap={"schema":"research-feedback-run/v1","input_sha256":digest,"goal":spec["goal"],"backend":backend,"seed":seed,"mode":"replay",
          "status":status,"deadline_epoch":deadline,"rounds":rounds,"calls_started":calls_started,"feedback_cursor":feedback_cursor,"local_gate_receipt":local_gate_receipt,"events":events,
          "seen_candidate_ids":sorted(seen),
          "feedback_receipt_ids":sorted(receipts),"limits":{"max_rounds":max_rounds,"max_seconds":max_seconds,
          "max_candidates":max_candidates,"max_concurrency":1,"max_calls":max_calls},
          "usage":{"tokens":None,"verified":False,"reason":"offline replay; no model calls"}}
        _atomic_json(state_path,snap)
        _repair_event_log(events_path, rounds, events)
        if verdict in ("rejected", "unreviewed"):
            status = "running"
        elif verdict == "dispatch_blocked":
            status = "dispatch_blocked"; break
        else:
            status="complete"; break
    if status == "running": status = "round_limit" if len(rounds) >= max_rounds else "budget_exhausted"
    snap=json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    snap.update(status=status, goal=spec["goal"], backend=backend, events=events,
                rounds=rounds, calls_started=calls_started, feedback_cursor=feedback_cursor,
                local_gate_receipt=local_gate_receipt, seen_candidate_ids=sorted(seen), feedback_receipt_ids=sorted(receipts))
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

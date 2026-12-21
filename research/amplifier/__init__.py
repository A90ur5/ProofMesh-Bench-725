"""ProofMesh-Bench-725 #26 v2.1 人机多智能体科研放大器模块（M1 + M2，零第三方依赖）。"""

from .circuit_breaker import CircuitBreakerRouter, load_barrier_clusters
from .decision_brief import render_decision_brief
from .discovery import (
    TheoremNode,
    backward_expand,
    discover_routes,
    extract_disconnect_feedback,
    forward_expand,
    rank_routes,
)
from .ir import (
    ARBITER_STATES,
    AUTONOMY_LEVELS,
    TACTIC_TAGS,
    build_goldbach_route_ir,
    build_proposal_ir,
    canonical_json_bytes,
    compute_structure_fingerprint,
    detect_trivial_bridge_reduction,
    evaluate_autonomy_gate,
    load_json_bounded,
    sha256_hex,
    validate_goldbach_route_ir,
    validate_proposal_ir,
)
from .replay_bench import (
    DEFAULT_FORBIDDEN_LEAK_TERMS,
    anonymize_proof_graph,
    audit_reasoning_trajectory,
    run_replay_suite,
)
from .tier2_audit import (
    PRIMITIVE_TYPE_PREFIXES,
    check_cross_slot_bridge,
    extract_tier2_signature_triple,
)
from .tool_discovery import arbitrate_obstacle, discover_new_tools
from .zero_form import translate_zero_form

__all__ = [
    "ARBITER_STATES",
    "AUTONOMY_LEVELS",
    "CircuitBreakerRouter",
    "DEFAULT_FORBIDDEN_LEAK_TERMS",
    "PRIMITIVE_TYPE_PREFIXES",
    "TACTIC_TAGS",
    "TheoremNode",
    "anonymize_proof_graph",
    "arbitrate_obstacle",
    "audit_reasoning_trajectory",
    "backward_expand",
    "build_goldbach_route_ir",
    "build_proposal_ir",
    "canonical_json_bytes",
    "check_cross_slot_bridge",
    "compute_structure_fingerprint",
    "detect_trivial_bridge_reduction",
    "discover_new_tools",
    "discover_routes",
    "evaluate_autonomy_gate",
    "extract_disconnect_feedback",
    "extract_tier2_signature_triple",
    "forward_expand",
    "load_barrier_clusters",
    "load_json_bounded",
    "rank_routes",
    "render_decision_brief",
    "run_replay_suite",
    "sha256_hex",
    "translate_zero_form",
    "validate_goldbach_route_ir",
    "validate_proposal_ir",
]

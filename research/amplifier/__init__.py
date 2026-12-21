"""ProofMesh-Bench-725 #26 v2.1 M1 人机多智能体科研放大器闭环模块（零第三方依赖）。"""

from .decision_brief import render_decision_brief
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
from .tier2_audit import (
    PRIMITIVE_TYPE_PREFIXES,
    check_cross_slot_bridge,
    extract_tier2_signature_triple,
)
from .zero_form import translate_zero_form

__all__ = [
    "ARBITER_STATES",
    "AUTONOMY_LEVELS",
    "PRIMITIVE_TYPE_PREFIXES",
    "TACTIC_TAGS",
    "build_goldbach_route_ir",
    "build_proposal_ir",
    "canonical_json_bytes",
    "check_cross_slot_bridge",
    "compute_structure_fingerprint",
    "detect_trivial_bridge_reduction",
    "evaluate_autonomy_gate",
    "extract_tier2_signature_triple",
    "load_json_bounded",
    "render_decision_brief",
    "sha256_hex",
    "translate_zero_form",
    "validate_goldbach_route_ir",
    "validate_proposal_ir",
]

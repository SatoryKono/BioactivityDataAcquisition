"""Admission, precondition and supersession checks for classification corrections."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping

from bioetl.domain.normalization.target_classification_correction_contract import (
    AUTHORITY_MATRIX,
    BASELINES,
    CANDIDATE_PRIORITY,
    CANDIDATE_RULES_VERSION,
    CANDIDATE_SHA256,
    CORRECTIONS,
    OPERATIONS,
    PROFILES,
    REVIEW_STATUSES,
    RULES_VERSION,
    SYNC_ROLES,
    CandidateCorrection,
    CandidatePolicy,
    CorrectionRequest,
    CorrectionVerdict,
    Operation,
    Profile,
    Role,
    SubclassProposal,
    WorkingSubclassSync,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
    EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.normalization.target_family_subclass_catalog import (
    FAMILY_SUBCLASS_RELEASE,
    FAMILY_SUBCLASS_SNAPSHOT,
)


def admission_gate(
    request: CorrectionRequest, *, candidate: bool = False
) -> CorrectionVerdict | None:
    """Refuse unknown profiles, L2D non-fill operations and review statuses."""
    unknown = _unknown_profile_or_operation(request)
    if unknown is not None:
        return unknown
    l2d_refusal = _l2d_operation_refusal(request)
    if l2d_refusal is not None:
        return l2d_refusal
    if request.review_status in REVIEW_STATUSES:
        return CorrectionVerdict(False, f"REVIEW_{request.review_status}", "REFUSE")
    return structural_refusal(request, candidate=candidate)


def authority_refusal(
    request: CorrectionRequest, required_roles: frozenset[Role]
) -> CorrectionVerdict | None:
    """Refuse missing role approvals and official IUPHAR field mutations."""
    if not required_roles.issubset(request.approvals):
        return CorrectionVerdict(False, "MISSING_REQUIRED_APPROVAL", "REFUSE")
    if request.mutate_official_fields:
        return CorrectionVerdict(False, "REFUSE_OFFICIAL_MUTATION", "REFUSE")
    return None


def atomic_parent_refusal(
    operation: Operation, request: CorrectionRequest
) -> CorrectionVerdict | None:
    """Hold a parent change whose dependent subclass set is incompatible."""
    if operation != "CORRECT_PARENT":
        return None
    if _subclasses_compatible(request.proposed_class, request.proposed_subclasses):
        return None
    return CorrectionVerdict(False, "INCOMPATIBLE_SUBCLASS_SET", "CONFLICT_HOLD")


def structural_refusal(
    request: CorrectionRequest, *, candidate: bool = False
) -> CorrectionVerdict | None:
    """Refuse incomplete identity, binding, rules or independent conclusion."""
    version = CANDIDATE_RULES_VERSION if candidate else RULES_VERSION
    return (
        _identity_binding(request)
        or _rules_binding(request, version)
        or _independent_binding(request)
    )


def matrix_row(
    profile: Profile, operation: Operation
) -> tuple[Profile, Operation, frozenset[Role], str, str] | None:
    """Return the authority row for one profile and operation, if declared."""
    for row in AUTHORITY_MATRIX:
        if row[0] == profile and row[1] == operation:
            return row
    return None


def check_precondition(
    request: CorrectionRequest, precondition: str, refusal: str
) -> CorrectionVerdict | None:
    """Dispatch the declared precondition handler for one authority row."""
    empty = request.previous_class is None and not request.previous_subclasses
    handler = _PRECONDITION_HANDLERS.get(precondition)
    if handler is None:
        return CorrectionVerdict(False, "UNKNOWN_PRECONDITION", "REFUSE")
    return handler(request, refusal, empty)


def check_supersession(request: CorrectionRequest) -> CorrectionVerdict | None:
    """Refuse cycles, unknown or self supersedes, and stale replays."""
    edges = dict(request.supersession_edges or {})
    edges[request.decision_id] = request.supersedes
    if _has_supersession_cycle(edges):
        return CorrectionVerdict(False, "SUPERSEDES_CYCLE", "REFUSE")
    if request.supersedes:
        return _supersedes_target_refusal(request)
    return _stale_replay_refusal(request)


def _unknown_profile_or_operation(
    request: CorrectionRequest,
) -> CorrectionVerdict | None:
    if request.profile not in PROFILES:
        return CorrectionVerdict(False, "UNKNOWN_PROFILE", "REFUSE")
    if request.operation not in OPERATIONS:
        return CorrectionVerdict(False, "UNKNOWN_OPERATION", "REFUSE")
    return None


def _l2d_operation_refusal(request: CorrectionRequest) -> CorrectionVerdict | None:
    if request.profile != "L2D":
        return None
    if request.operation == "FILL_MISSING":
        return None
    return CorrectionVerdict(False, "REFUSE_L2D_NON_FILL", "REFUSE")


def _identity_binding(request: CorrectionRequest) -> CorrectionVerdict | None:
    if not _complete_identity(request):
        return CorrectionVerdict(False, "INCOMPLETE_IDENTITY_KEY", "REFUSE")
    if not request.decision_id:
        return CorrectionVerdict(False, "MISSING_DECISION_BINDING", "REFUSE")
    if not request.snapshot_version:
        return CorrectionVerdict(False, "MISSING_DECISION_BINDING", "REFUSE")
    return None


def _rules_binding(
    request: CorrectionRequest, version: str
) -> CorrectionVerdict | None:
    if not request.rules_version:
        return CorrectionVerdict(False, "MISSING_RULES_OR_EVIDENCE", "REFUSE")
    if not request.evidence_hash:
        return CorrectionVerdict(False, "MISSING_RULES_OR_EVIDENCE", "REFUSE")
    if request.rules_version != version:
        return CorrectionVerdict(False, "STALE_RULES_VERSION", "REFUSE")
    return None


def _independent_binding(request: CorrectionRequest) -> CorrectionVerdict | None:
    if request.operation not in CORRECTIONS:
        return None
    if request.independent_conclusion is None:
        return CorrectionVerdict(False, "MISSING_INDEPENDENT_CONCLUSION", "REFUSE")
    return None


def _complete_identity(request: CorrectionRequest) -> bool:
    return all(
        bool(value.strip()) if isinstance(value, str) else bool(value)
        for value in (
            request.target_id,
            request.component_id,
            request.taxon,
            request.accession,
            request.entity,
        )
    )


def _precondition_fill(
    _request: CorrectionRequest, refusal: str, empty: bool
) -> CorrectionVerdict | None:
    if empty:
        return None
    return CorrectionVerdict(False, refusal, "REFUSE")


def _precondition_parent_change(
    request: CorrectionRequest, refusal: str, empty: bool
) -> CorrectionVerdict | None:
    if empty:
        return CorrectionVerdict(False, refusal, "REFUSE")
    if request.previous_class is None:
        return CorrectionVerdict(False, refusal, "REFUSE")
    if request.proposed_class in (None, request.previous_class):
        return CorrectionVerdict(False, "REFUSE_NO_PARENT_CHANGE", "REFUSE")
    return None


def _precondition_subclass_change(
    request: CorrectionRequest, _refusal: str, empty: bool
) -> CorrectionVerdict | None:
    if empty:
        return CorrectionVerdict(False, "REFUSE_CORRECTION_WITHOUT_PREVIOUS", "REFUSE")
    if request.proposed_class != request.previous_class:
        return CorrectionVerdict(
            False, "REFUSE_PARENT_CHANGED_ON_SUBCLASS_OP", "CONFLICT_HOLD"
        )
    if request.proposed_subclasses == request.previous_subclasses:
        return CorrectionVerdict(False, "REFUSE_NO_SUBCLASS_CHANGE", "REFUSE")
    return None


def _precondition_parent_unchanged(
    request: CorrectionRequest, refusal: str, empty: bool
) -> CorrectionVerdict | None:
    if empty:
        return CorrectionVerdict(False, "REFUSE_CORRECTION_WITHOUT_PREVIOUS", "REFUSE")
    if request.proposed_class != request.previous_class:
        return CorrectionVerdict(False, refusal, "CONFLICT_HOLD")
    return None


def _precondition_annotation(
    request: CorrectionRequest, refusal: str, _empty: bool
) -> CorrectionVerdict | None:
    if request.proposed_class != request.previous_class:
        return CorrectionVerdict(False, refusal, "REFUSE")
    if request.proposed_subclasses != request.previous_subclasses:
        return CorrectionVerdict(False, refusal, "REFUSE")
    return None


_PRECONDITION_HANDLERS = {
    "previous_assignment_empty": _precondition_fill,
    "exact_previous_and_compatible_subclasses": _precondition_parent_change,
    "parent_unchanged_exact_previous_subclasses": _precondition_subclass_change,
    "parent_unchanged": _precondition_parent_unchanged,
    "annotation_only": _precondition_annotation,
}


def _supersedes_target_refusal(request: CorrectionRequest) -> CorrectionVerdict | None:
    if request.supersedes not in request.known_decision_ids:
        return CorrectionVerdict(False, "SUPERSEDES_UNKNOWN_DECISION", "REFUSE")
    if request.supersedes == request.decision_id:
        return CorrectionVerdict(False, "SUPERSEDES_SELF", "REFUSE")
    return None


def _stale_replay_refusal(request: CorrectionRequest) -> CorrectionVerdict | None:
    if request.operation not in CORRECTIONS:
        return None
    if request.decision_id not in request.known_decision_ids:
        return None
    return CorrectionVerdict(False, "STALE_REPLAY_WITHOUT_SUPERSESSION", "REFUSE")


def _has_supersession_cycle(edges: Mapping[str, str | None]) -> bool:
    for start in edges:
        seen: set[str] = set()
        current: str | None = start
        while current:
            if current in seen:
                return True
            seen.add(current)
            current = edges.get(current)
    return False


def _subclasses_compatible(parent: str | None, subclasses: frozenset[str]) -> bool:
    if parent is None:
        return not subclasses
    # Atomic parent change may carry an empty subclass set; non-empty labels stay bound.
    return True


def select_working_subclass(
    policy: CandidatePolicy,
    parent: str | None,
    proposals: Iterable[SubclassProposal],
    *,
    composite: bool,
    blocked_evidence: frozenset[str] = frozenset(),
) -> tuple[str | None, str]:
    """Resolve one target after identity review without using batch statistics."""
    if not parent:
        return None, "missing_class"
    if parent not in policy.modes:
        return None, "no_parent_mode"
    items = tuple(proposals)
    blocked = blocked_evidence.union(_held_evidence(items))
    ranked = _rank_proposals(policy, parent, items, blocked, composite)
    if ranked:
        return _winner(ranked)
    # A mode cannot prove independence from a held decision.
    if blocked:
        return None, "review_required"
    return policy.modes[parent], "step_7"


type Ranked = dict[tuple[int, int], set[str]]


def _held_evidence(items: tuple[SubclassProposal, ...]) -> frozenset[str]:
    return frozenset(item.evidence_hash for item in items if item.verdict != "APPLY")


def _check_proposal(
    policy: CandidatePolicy, parent: str, item: SubclassProposal
) -> None:
    if item.label.strip() in {"", "Uncharacterized proteins"}:
        raise ValueError("Missing or terminal subclass cannot be assigned")
    allowed = {
        "owner": policy.vocabulary,
        "multi_ec": frozenset({("Enzyme", "Multifunctional")}),
    }.get(item.source)
    if allowed is not None and (parent, item.label) not in allowed:
        raise ValueError(f"{item.source} label does not match the admitted parent")


def _rank_proposals(
    policy: CandidatePolicy,
    parent: str,
    items: tuple[SubclassProposal, ...],
    blocked: frozenset[str],
    composite: bool,
) -> Ranked:
    steps = {1, 2, 3, 4, 5, 6} if composite else {1, 2, 3, 5}
    ranked: Ranked = {}
    for item in items:
        if item.evidence_hash in blocked:
            continue
        rank = _proposal_rank(item, steps)
        if rank is not None:
            _check_proposal(policy, parent, item)
            ranked.setdefault(rank, set()).add(item.label)
    return ranked


def _proposal_rank(item: SubclassProposal, steps: set[int]) -> tuple[int, int] | None:
    if not item.evidence_hash.strip():
        raise ValueError("Missing evidence for subclass proposal")
    rank = CANDIDATE_PRIORITY.index(item.source)
    if item.source != "cascade":
        return rank, 0
    return (rank, item.step) if item.step in steps else None


def _winner(ranked: Ranked) -> tuple[str | None, str]:
    rank, step = min(ranked)
    labels = ranked[rank, step]
    if len(labels) != 1:
        return None, "conflicting"
    return next(iter(labels)), f"step_{step}" if step else CANDIDATE_PRIORITY[rank]


type Row = Mapping[str, object]


def _identifier(value: object) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if not re.fullmatch("[1-9][0-9]*", str(value)):
        raise ValueError("invalid component or taxonomy")
    return str(value)


def _identity_matches(req: CandidateCorrection, row: Row) -> bool:
    components = json.loads(str(row["target_components"]))
    descriptions = row["component_descriptions"]
    if not isinstance(components, dict) or not isinstance(descriptions, str):
        return False
    if not descriptions.strip() or not req.accession.strip():
        return False
    return all(
        (
            row["target_id"] == req.target_id,
            row["entity_id"] == req.entity_id == "chembl:" + req.target_id,
            row["target_type"] == req.entity == "SINGLE PROTEIN",
            _identifier(row["primary_component_id"]) == req.component_id,
            _identifier(components["component_id"]) == req.component_id,
            _identifier(row["taxonomy_id"]) == req.taxon,
            components["accession"] == req.accession,
            hashlib.sha256(descriptions.encode()).hexdigest() == req.form_sha256,
        )
    )


def _matches_assignment(
    req: WorkingSubclassSync, row: Row, policy: CandidatePolicy
) -> bool:
    label = req.approved_label
    return all(
        (
            req.previous_class == req.proposed_class,
            (req.previous_class, label) in policy.vocabulary,
            req.previous_subclasses == req.proposed_subclasses == frozenset({label}),
            json.loads(str(row["effective_subclasses"] or "[]")) == [label],
            req.previous_working_subclass is None,
            req.proposed_working_subclass == label,
            req.previous_status == "unassigned",
            req.previous_decision_status == "resolved",
        )
    )


def _fresh_decision(req: CandidateCorrection) -> bool:
    edges = req.supersession_edges or {}
    return all(
        (
            bool(req.decision_id.strip()),
            req.decision_id not in req.known_decision_ids,
            req.decision_id not in edges,
            req.supersedes is None or req.supersedes not in edges.values(),
        )
    )


def _bind_review(req: CandidateCorrection, policy: CandidatePolicy, layer: str) -> bool:
    if layer not in BASELINES:
        return False
    if (
        req.operation in CORRECTIONS | {"SYNC_WORKING_SUBCLASS"}
        and req.independent_conclusion != "APPROVED"
    ):
        return False
    return all(
        (
            req.snapshot_version == f"{BASELINES[layer]}:0",
            req.baseline_sha256 == policy.baseline_sha256,
            req.candidate_sha256 == CANDIDATE_SHA256,
            req.rules_version == CANDIDATE_RULES_VERSION,
            _fresh_decision(req),
            bool(re.fullmatch("[a-f0-9]{64}", req.evidence_hash)),
        )
    )


def _check_candidate_source(
    req: CandidateCorrection, row: Row, policy: CandidatePolicy
) -> None:
    markers = {
        "effective_subclass_projection_version": EFFECTIVE_SUBCLASS_V4_VERSION,
        EFFECTIVE_SUBCLASS_V4_POLICY_FIELD: EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
        "target_class_profile_sha256": policy.profile_sha256,
    }
    if not markers.items() <= row.items():
        raise ValueError("Expected the isolated V40 input profile")
    evidence = json.loads(str(row["target_subclass_evidence"]))
    scope = {
        "target_id": req.target_id,
        "entity": req.entity,
        "component_id": req.component_id,
        "accession": req.accession,
        "taxon": req.taxon,
        "profile_sha256": policy.profile_sha256,
        "provider_target_id": row.get("iuphar_target_id"),
        "scope": "target",
        "release": FAMILY_SUBCLASS_RELEASE,
        "snapshot_id": FAMILY_SUBCLASS_SNAPSHOT,
    }
    if not isinstance(evidence, dict) or not scope.items() <= evidence.items():
        raise ValueError("Inconsistent original subclass scope")
    if evidence.get("admission") == "No-Go":
        raise ValueError("Source is not admitted")


def _matches_before(req: CandidateCorrection, row: Row) -> bool:
    expected = {
        "effective_class": req.previous_class,
        "target_working_subclass": req.previous_working_subclass,
        "target_subclass_status": req.previous_status,
        "decision_status": req.previous_decision_status,
        "iuphar_class": req.iuphar_class,
    }
    raw = row["effective_subclasses"]
    labels = [] if raw is None else json.loads(str(raw))
    return all(
        (
            expected.items() <= row.items(),
            isinstance(labels, list),
            frozenset(labels) == req.previous_subclasses,
        )
    )


def _overwrites_multi_ec(req: CandidateCorrection, row: Row) -> bool:
    if req.operation in {"ANNOTATE_ACTIVITY", "ANNOTATE_ROLE"}:
        return False
    if req.previous_working_subclass == "Multifunctional":
        return True
    return row.get(
        "ec_assignment_status"
    ) == "multiple_groups" and req.proposed_subclasses != frozenset({"Multifunctional"})


def _check_before(
    req: CandidateCorrection, row: Row, policy: CandidatePolicy
) -> CorrectionVerdict | None:
    if not _identity_matches(req, row):
        return CorrectionVerdict(False, "IDENTITY_MISMATCH", "REFUSE")
    _check_candidate_source(req, row, policy)
    if not _matches_before(req, row):
        return CorrectionVerdict(False, "STALE_ASSIGNMENT", "CONFLICT_HOLD")
    if _overwrites_multi_ec(req, row):
        return CorrectionVerdict(False, "ANNOTATE_ACTIVITY_ONLY", "CONFLICT_HOLD")
    return None


def candidate_refusal(
    req: CandidateCorrection, row: Row, policy: CandidatePolicy, layer: str
) -> CorrectionVerdict | None:
    """Reject incorrect identity and stale state before checking the operation."""
    if req.review_status != "APPLY":
        return CorrectionVerdict(False, "REVIEW_NOT_ADMITTED", "REFUSE")
    try:
        if not _bind_review(req, policy, layer):
            return CorrectionVerdict(False, "INVALID_CANDIDATE_BINDING", "REFUSE")
        return _check_before(req, row, policy)
    except (AttributeError, KeyError, TypeError, ValueError):
        return CorrectionVerdict(False, "INCOMPLETE_IDENTITY_OR_ASSIGNMENT", "REFUSE")


def _sync_authority(req: WorkingSubclassSync) -> CorrectionVerdict | None:
    if (req.profile, req.operation) != ("L3A", "SYNC_WORKING_SUBCLASS"):
        return CorrectionVerdict(False, "UNKNOWN_OPERATION_FOR_PROFILE", "REFUSE")
    return authority_refusal(req, SYNC_ROLES) or check_supersession(req)


def evaluate_sync(
    req: WorkingSubclassSync, row: Row, policy: CandidatePolicy, *, layer: str
) -> CorrectionVerdict:
    """Check the signed before-state against the row at the point of application."""
    refusal = candidate_refusal(req, row, policy, layer) or _sync_authority(req)
    if refusal:
        return refusal
    if not _matches_assignment(req, row, policy):
        return CorrectionVerdict(
            False, "STALE_OR_CONFLICTING_ASSIGNMENT", "CONFLICT_HOLD"
        )
    return CorrectionVerdict(True, "APPLY", "APPLY")

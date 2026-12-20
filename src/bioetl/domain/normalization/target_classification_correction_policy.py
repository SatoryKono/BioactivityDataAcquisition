"""Admission, precondition and supersession checks for classification corrections."""

from __future__ import annotations

from collections.abc import Mapping

from bioetl.domain.normalization.target_classification_correction_contract import (
    AUTHORITY_MATRIX,
    CORRECTIONS,
    OPERATIONS,
    PROFILES,
    REVIEW_STATUSES,
    RULES_VERSION,
    CorrectionRequest,
    CorrectionVerdict,
    Operation,
    Profile,
    Role,
)


def admission_gate(request: CorrectionRequest) -> CorrectionVerdict | None:
    """Refuse unknown profiles, L2D non-fill operations and review statuses."""
    unknown = _unknown_profile_or_operation(request)
    if unknown is not None:
        return unknown
    l2d_refusal = _l2d_operation_refusal(request)
    if l2d_refusal is not None:
        return l2d_refusal
    if request.review_status in REVIEW_STATUSES:
        return CorrectionVerdict(False, f"REVIEW_{request.review_status}", "REFUSE")
    return structural_refusal(request)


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


def structural_refusal(request: CorrectionRequest) -> CorrectionVerdict | None:
    """Refuse incomplete identity, binding, rules or independent conclusion."""
    for check in (
        _identity_binding,
        _form_binding,
        _rules_binding,
        _independent_binding,
    ):
        verdict = check(request)
        if verdict is not None:
            return verdict
    return None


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


def _rules_binding(request: CorrectionRequest) -> CorrectionVerdict | None:
    if not request.rules_version:
        return CorrectionVerdict(False, "MISSING_RULES_OR_EVIDENCE", "REFUSE")
    if not request.evidence_hash:
        return CorrectionVerdict(False, "MISSING_RULES_OR_EVIDENCE", "REFUSE")
    if request.rules_version != RULES_VERSION:
        return CorrectionVerdict(False, "STALE_RULES_VERSION", "REFUSE")
    return None


def _independent_binding(request: CorrectionRequest) -> CorrectionVerdict | None:
    if request.operation not in CORRECTIONS:
        return None
    if request.independent_conclusion is None:
        return CorrectionVerdict(False, "MISSING_INDEPENDENT_CONCLUSION", "REFUSE")
    return None


def _complete_identity(request: CorrectionRequest) -> bool:
    required = (
        request.target_id,
        request.component_id,
        request.taxon,
        request.accession,
        request.entity,
    )
    if not all(
        bool(value.strip()) if isinstance(value, str) else bool(value)
        for value in required
    ):
        return False
    if request.operation in CORRECTIONS:
        # A correction is bound to one processed component form.
        return _has_bound_forms(request)
    return True


def _has_bound_forms(request: CorrectionRequest) -> bool:
    return all(
        isinstance(value, str) and value.strip()
        for value in (request.form, request.previous_form)
    )


def _form_binding(request: CorrectionRequest) -> CorrectionVerdict | None:
    """Refuse a correction whose processed form differs from the sealed state."""
    if request.operation not in CORRECTIONS:
        return None
    if request.form != request.previous_form:
        return CorrectionVerdict(False, "FORM_SUBSTITUTION_REFUSED", "REFUSE")
    return None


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

"""Executable L2D/L3A authority matrix for classification corrections.

L2D may only fill missing assignments. Corrections of an already assigned
parent or subclass require L3A with bound previous state, supersession,
evidence and approvals. HOLD and REJECT are review statuses, not operations.
Official IUPHAR annotation fields are never mutated by a local inference.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

Profile = Literal["L2D", "L3A"]
Operation = Literal[
    "FILL_MISSING",
    "CORRECT_PARENT",
    "CORRECT_SUBCLASS",
    "REFINE_FAMILY",
    "ANNOTATE_ROLE",
    "ANNOTATE_ACTIVITY",
]
ReviewStatus = Literal["HOLD", "REJECT"]
Role = Literal[
    "owner",
    "scientific_reviewer",
    "independent_reviewer",
    "write_admission",
]

OPERATIONS: Final[frozenset[Operation]] = frozenset(
    {
        "FILL_MISSING",
        "CORRECT_PARENT",
        "CORRECT_SUBCLASS",
        "REFINE_FAMILY",
        "ANNOTATE_ROLE",
        "ANNOTATE_ACTIVITY",
    }
)
REVIEW_STATUSES: Final[frozenset[ReviewStatus]] = frozenset({"HOLD", "REJECT"})
PROFILES: Final[frozenset[Profile]] = frozenset({"L2D", "L3A"})
OFFICIAL_PARENT_MISMATCH: Final = "OFFICIAL_PARENT_MISMATCH"
PARENT_CHANGE_COHORT_SIZE: Final = 67
OFFICIAL_PARENT_MISMATCH_COUNT: Final = 28
# SHA-256 of the 67 parent-change candidate IDs (TC-RF-202 / #14650).
_PARENT_IDS_DIGEST = "a98316035a89501b9cc5c970030d7db7c10315986c958509540a928ea5fb86e9"  # pragma: allowlist secret
PARENT_CHANGE_IDS_SHA256: Final = _PARENT_IDS_DIGEST
RULES_VERSION: Final = "tc-rf-203-correction-1.0.0"

# profile, operation, required roles, precondition code, refusal code
AUTHORITY_MATRIX: Final[
    tuple[tuple[Profile, Operation, frozenset[Role], str, str], ...]
] = (
    (
        "L2D",
        "FILL_MISSING",
        frozenset({"write_admission"}),
        "previous_assignment_empty",
        "REFUSE_NONEMPTY_ASSIGNMENT",
    ),
    (
        "L3A",
        "FILL_MISSING",
        frozenset({"scientific_reviewer", "write_admission"}),
        "previous_assignment_empty",
        "REFUSE_NONEMPTY_ASSIGNMENT",
    ),
    (
        "L3A",
        "CORRECT_PARENT",
        frozenset(
            {
                "owner",
                "scientific_reviewer",
                "independent_reviewer",
                "write_admission",
            }
        ),
        "exact_previous_and_compatible_subclasses",
        "REFUSE_PARENT_CORRECTION",
    ),
    (
        "L3A",
        "CORRECT_SUBCLASS",
        frozenset({"scientific_reviewer", "independent_reviewer", "write_admission"}),
        "parent_unchanged_exact_previous_subclasses",
        "REFUSE_SUBCLASS_CORRECTION",
    ),
    (
        "L3A",
        "REFINE_FAMILY",
        frozenset({"scientific_reviewer", "write_admission"}),
        "parent_unchanged",
        "REFUSE_FAMILY_REFINEMENT",
    ),
    (
        "L3A",
        "ANNOTATE_ROLE",
        frozenset({"scientific_reviewer"}),
        "annotation_only",
        "REFUSE_ROLE_ANNOTATION",
    ),
    (
        "L3A",
        "ANNOTATE_ACTIVITY",
        frozenset({"scientific_reviewer"}),
        "annotation_only",
        "REFUSE_ACTIVITY_ANNOTATION",
    ),
)

_CORRECTIONS: Final[frozenset[Operation]] = frozenset(
    {"CORRECT_PARENT", "CORRECT_SUBCLASS", "REFINE_FAMILY"}
)


@dataclass(frozen=True, slots=True)
class CorrectionRequest:
    """Bound correction or fill proposal evaluated against the authority matrix."""

    decision_id: str
    profile: str
    operation: str
    target_id: str
    component_id: str
    taxon: str
    accession: str
    entity: str
    snapshot_version: str
    previous_class: str | None
    previous_subclasses: frozenset[str]
    proposed_class: str | None
    proposed_subclasses: frozenset[str]
    supersedes: str | None
    rules_version: str
    evidence_hash: str
    independent_conclusion: str | None
    approvals: frozenset[str]
    iuphar_class: str | None
    category: str | None = None
    review_status: str | None = None
    known_decision_ids: frozenset[str] = frozenset()
    supersession_edges: Mapping[str, str | None] | None = None
    mutate_official_fields: bool = False


@dataclass(frozen=True, slots=True)
class CorrectionVerdict:
    """Deterministic apply-or-refuse outcome for one correction request."""

    allowed: bool
    reason: str
    effect: Literal["APPLY", "REFUSE", "CONFLICT_HOLD"]


def normalize_subclasses(
    values: Sequence[str] | frozenset[str] | None,
) -> frozenset[str]:
    """Return a stable frozenset of non-empty stripped subclass labels."""
    if not values:
        return frozenset()
    return frozenset(sorted({item.strip() for item in values if item and item.strip()}))


def matrix_rows_for(
    profile: Profile,
) -> tuple[tuple[Operation, frozenset[Role], str, str], ...]:
    """Return the authority rows that apply to one profile."""
    return tuple(
        (operation, roles, precondition, refusal)
        for row_profile, operation, roles, precondition, refusal in AUTHORITY_MATRIX
        if row_profile == profile
    )


def evaluate_correction(request: CorrectionRequest) -> CorrectionVerdict:
    """Evaluate a correction against profile authority and supersession rules."""
    gate = _admission_gate(request)
    if gate is not None:
        return gate
    profile: Profile = request.profile  # type: ignore[assignment]
    operation: Operation = request.operation  # type: ignore[assignment]
    row = _matrix_row(profile, operation)
    if row is None:
        return CorrectionVerdict(False, "UNKNOWN_OPERATION_FOR_PROFILE", "REFUSE")
    _profile, _operation, required_roles, precondition, refusal = row
    checks: tuple[CorrectionVerdict | None, ...] = (
        _authority_refusal(request, required_roles),
        _check_precondition(request, precondition, refusal),
        _check_supersession(request),
        _atomic_parent_refusal(operation, request),
    )
    for verdict in checks:
        if verdict is not None:
            return verdict
    return CorrectionVerdict(True, "APPLY", "APPLY")


def _admission_gate(request: CorrectionRequest) -> CorrectionVerdict | None:
    if request.profile not in PROFILES:
        return CorrectionVerdict(False, "UNKNOWN_PROFILE", "REFUSE")
    if request.operation not in OPERATIONS:
        return CorrectionVerdict(False, "UNKNOWN_OPERATION", "REFUSE")
    if request.profile == "L2D" and request.operation != "FILL_MISSING":
        return CorrectionVerdict(False, "REFUSE_L2D_NON_FILL", "REFUSE")
    if request.review_status in REVIEW_STATUSES:
        return CorrectionVerdict(False, f"REVIEW_{request.review_status}", "REFUSE")
    return _structural_refusal(request)


def _authority_refusal(
    request: CorrectionRequest, required_roles: frozenset[Role]
) -> CorrectionVerdict | None:
    if not required_roles.issubset(request.approvals):
        return CorrectionVerdict(False, "MISSING_REQUIRED_APPROVAL", "REFUSE")
    if request.mutate_official_fields:
        return CorrectionVerdict(False, "REFUSE_OFFICIAL_MUTATION", "REFUSE")
    return None


def _atomic_parent_refusal(
    operation: Operation, request: CorrectionRequest
) -> CorrectionVerdict | None:
    if operation != "CORRECT_PARENT":
        return None
    if _subclasses_compatible(request.proposed_class, request.proposed_subclasses):
        return None
    return CorrectionVerdict(False, "INCOMPATIBLE_SUBCLASS_SET", "CONFLICT_HOLD")


def _structural_refusal(request: CorrectionRequest) -> CorrectionVerdict | None:
    if not _complete_identity(request):
        return CorrectionVerdict(False, "INCOMPLETE_IDENTITY_KEY", "REFUSE")
    if not request.decision_id or not request.snapshot_version:
        return CorrectionVerdict(False, "MISSING_DECISION_BINDING", "REFUSE")
    if not request.rules_version or not request.evidence_hash:
        return CorrectionVerdict(False, "MISSING_RULES_OR_EVIDENCE", "REFUSE")
    if request.rules_version != RULES_VERSION:
        return CorrectionVerdict(False, "STALE_RULES_VERSION", "REFUSE")
    if request.operation in _CORRECTIONS and request.independent_conclusion is None:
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


def _matrix_row(
    profile: Profile, operation: Operation
) -> tuple[Profile, Operation, frozenset[Role], str, str] | None:
    for row in AUTHORITY_MATRIX:
        if row[0] == profile and row[1] == operation:
            return row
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
    if empty or request.previous_class is None:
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
    if (
        request.proposed_class != request.previous_class
        or request.proposed_subclasses != request.previous_subclasses
    ):
        return CorrectionVerdict(False, refusal, "REFUSE")
    return None


_PRECONDITION_HANDLERS = {
    "previous_assignment_empty": _precondition_fill,
    "exact_previous_and_compatible_subclasses": _precondition_parent_change,
    "parent_unchanged_exact_previous_subclasses": _precondition_subclass_change,
    "parent_unchanged": _precondition_parent_unchanged,
    "annotation_only": _precondition_annotation,
}


def _check_precondition(
    request: CorrectionRequest, precondition: str, refusal: str
) -> CorrectionVerdict | None:
    empty = request.previous_class is None and not request.previous_subclasses
    handler = _PRECONDITION_HANDLERS.get(precondition)
    if handler is None:
        return CorrectionVerdict(False, "UNKNOWN_PRECONDITION", "REFUSE")
    return handler(request, refusal, empty)


def _check_supersession(request: CorrectionRequest) -> CorrectionVerdict | None:
    edges = dict(request.supersession_edges or {})
    edges[request.decision_id] = request.supersedes
    if _has_supersession_cycle(edges):
        return CorrectionVerdict(False, "SUPERSEDES_CYCLE", "REFUSE")
    if request.supersedes:
        return _supersedes_target_refusal(request)
    if (
        request.operation in _CORRECTIONS
        and request.decision_id in request.known_decision_ids
    ):
        return CorrectionVerdict(False, "STALE_REPLAY_WITHOUT_SUPERSESSION", "REFUSE")
    return None


def _supersedes_target_refusal(request: CorrectionRequest) -> CorrectionVerdict | None:
    if request.supersedes not in request.known_decision_ids:
        return CorrectionVerdict(False, "SUPERSEDES_UNKNOWN_DECISION", "REFUSE")
    if request.supersedes == request.decision_id:
        return CorrectionVerdict(False, "SUPERSEDES_SELF", "REFUSE")
    return None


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


def official_fields_unchanged(
    before: Mapping[str, object], after: Mapping[str, object]
) -> bool:
    """Require official IUPHAR annotation fields to stay bit-identical."""
    keys = (
        "iuphar_class",
        "iuphar_subclasses",
        "iuphar_target_id",
        "iuphar_match_status",
    )
    return all(before.get(key) == after.get(key) for key in keys)

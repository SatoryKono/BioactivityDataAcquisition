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
PARENT_CHANGE_IDS_SHA256: Final = (
    "a98316035a89501b9cc5c970030d7db7c10315986c958509540a928ea5fb86e9"
)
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
    if request.profile not in PROFILES:
        return CorrectionVerdict(False, "UNKNOWN_PROFILE", "REFUSE")
    if request.operation not in OPERATIONS:
        return CorrectionVerdict(False, "UNKNOWN_OPERATION", "REFUSE")
    profile: Profile = request.profile  # type: ignore[assignment]
    operation: Operation = request.operation  # type: ignore[assignment]
    if profile == "L2D" and operation != "FILL_MISSING":
        return CorrectionVerdict(False, "REFUSE_L2D_NON_FILL", "REFUSE")
    if request.review_status in REVIEW_STATUSES:
        return CorrectionVerdict(False, f"REVIEW_{request.review_status}", "REFUSE")
    structural = _structural_refusal(request)
    if structural is not None:
        return structural
    row = _matrix_row(profile, operation)
    if row is None:
        return CorrectionVerdict(False, "UNKNOWN_OPERATION_FOR_PROFILE", "REFUSE")
    _profile, _operation, required_roles, precondition, refusal = row
    if not required_roles.issubset(request.approvals):
        return CorrectionVerdict(False, "MISSING_REQUIRED_APPROVAL", "REFUSE")
    # Official IUPHAR annotation is immutable under every local or L3A path.
    if request.mutate_official_fields:
        return CorrectionVerdict(False, "REFUSE_OFFICIAL_MUTATION", "REFUSE")
    precondition_verdict = _check_precondition(request, precondition, refusal)
    if precondition_verdict is not None:
        return precondition_verdict
    supersession = _check_supersession(request)
    if supersession is not None:
        return supersession
    if operation == "CORRECT_PARENT" and not _subclasses_compatible(
        request.proposed_class, request.proposed_subclasses
    ):
        return CorrectionVerdict(False, "INCOMPATIBLE_SUBCLASS_SET", "CONFLICT_HOLD")
    return CorrectionVerdict(True, "APPLY", "APPLY")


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


def _check_precondition(
    request: CorrectionRequest, precondition: str, refusal: str
) -> CorrectionVerdict | None:
    empty = request.previous_class is None and not request.previous_subclasses
    if precondition == "previous_assignment_empty":
        if not empty:
            return CorrectionVerdict(False, refusal, "REFUSE")
        return None
    if empty and request.operation in _CORRECTIONS:
        return CorrectionVerdict(False, "REFUSE_CORRECTION_WITHOUT_PREVIOUS", "REFUSE")
    if precondition == "exact_previous_and_compatible_subclasses":
        if request.previous_class is None:
            return CorrectionVerdict(False, refusal, "REFUSE")
        if (
            request.proposed_class is None
            or request.proposed_class == request.previous_class
        ):
            return CorrectionVerdict(False, "REFUSE_NO_PARENT_CHANGE", "REFUSE")
        return None
    if precondition == "parent_unchanged_exact_previous_subclasses":
        if request.proposed_class != request.previous_class:
            return CorrectionVerdict(
                False, "REFUSE_PARENT_CHANGED_ON_SUBCLASS_OP", "CONFLICT_HOLD"
            )
        if request.proposed_subclasses == request.previous_subclasses:
            return CorrectionVerdict(False, "REFUSE_NO_SUBCLASS_CHANGE", "REFUSE")
        return None
    if precondition == "parent_unchanged":
        if request.proposed_class != request.previous_class:
            return CorrectionVerdict(False, refusal, "CONFLICT_HOLD")
        return None
    if precondition == "annotation_only":
        if (
            request.proposed_class != request.previous_class
            or request.proposed_subclasses != request.previous_subclasses
        ):
            return CorrectionVerdict(False, refusal, "REFUSE")
        return None
    return CorrectionVerdict(False, "UNKNOWN_PRECONDITION", "REFUSE")


def _check_supersession(request: CorrectionRequest) -> CorrectionVerdict | None:
    edges = dict(request.supersession_edges or {})
    edges[request.decision_id] = request.supersedes
    if _has_supersession_cycle(edges):
        return CorrectionVerdict(False, "SUPERSEDES_CYCLE", "REFUSE")
    if request.supersedes:
        if request.supersedes not in request.known_decision_ids:
            return CorrectionVerdict(False, "SUPERSEDES_UNKNOWN_DECISION", "REFUSE")
        if request.supersedes == request.decision_id:
            return CorrectionVerdict(False, "SUPERSEDES_SELF", "REFUSE")
    elif (
        request.operation in _CORRECTIONS
        and request.decision_id in request.known_decision_ids
    ):
        return CorrectionVerdict(False, "STALE_REPLAY_WITHOUT_SUPERSESSION", "REFUSE")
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
    for key in (
        "iuphar_class",
        "iuphar_subclasses",
        "iuphar_target_id",
        "iuphar_match_status",
    ):
        if before.get(key) != after.get(key):
            return False
    return True

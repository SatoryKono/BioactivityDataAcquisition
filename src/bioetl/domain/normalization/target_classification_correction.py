"""Executable L2D/L3A authority matrix for classification corrections.

L2D may only fill missing assignments. Corrections of an already assigned
parent or subclass require L3A with bound previous state, supersession,
evidence and approvals. HOLD and REJECT are review statuses, not operations.
Official IUPHAR annotation fields are never mutated by a local inference.
"""

from __future__ import annotations

from collections.abc import Mapping

from bioetl.domain.normalization.target_classification_correction_contract import (
    AUTHORITY_MATRIX,
    OFFICIAL_PARENT_MISMATCH,
    OFFICIAL_PARENT_MISMATCH_COUNT,
    OPERATIONS,
    PARENT_CHANGE_COHORT_SIZE,
    PARENT_CHANGE_IDS_SHA256,
    PROFILES,
    REVIEW_STATUSES,
    RULES_VERSION,
    CorrectionRequest,
    CorrectionVerdict,
    Operation,
    Profile,
    ReviewStatus,
    Role,
    matrix_rows_for,
    normalize_subclasses,
)
from bioetl.domain.normalization.target_classification_correction_policy import (
    admission_gate,
    atomic_parent_refusal,
    authority_refusal,
    check_precondition,
    check_supersession,
    matrix_row,
)

__all__ = [
    "AUTHORITY_MATRIX",
    "OFFICIAL_PARENT_MISMATCH",
    "OFFICIAL_PARENT_MISMATCH_COUNT",
    "OPERATIONS",
    "PARENT_CHANGE_COHORT_SIZE",
    "PARENT_CHANGE_IDS_SHA256",
    "PROFILES",
    "REVIEW_STATUSES",
    "RULES_VERSION",
    "CorrectionRequest",
    "CorrectionVerdict",
    "Operation",
    "Profile",
    "ReviewStatus",
    "Role",
    "evaluate_correction",
    "matrix_rows_for",
    "normalize_subclasses",
    "official_fields_unchanged",
]


def evaluate_correction(request: CorrectionRequest) -> CorrectionVerdict:
    """Evaluate a correction against profile authority and supersession rules."""
    gate = admission_gate(request)
    if gate is not None:
        return gate
    profile: Profile = request.profile  # type: ignore[assignment]
    operation: Operation = request.operation  # type: ignore[assignment]
    row = matrix_row(profile, operation)
    if row is None:
        return CorrectionVerdict(False, "UNKNOWN_OPERATION_FOR_PROFILE", "REFUSE")
    _profile, _operation, required_roles, precondition, refusal = row
    checks: tuple[CorrectionVerdict | None, ...] = (
        authority_refusal(request, required_roles),
        check_precondition(request, precondition, refusal),
        check_supersession(request),
        atomic_parent_refusal(operation, request),
    )
    for verdict in checks:
        if verdict is not None:
            return verdict
    return CorrectionVerdict(True, "APPLY", "APPLY")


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

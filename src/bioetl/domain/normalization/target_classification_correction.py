"""Executable L2D/L3A authority matrix for classification corrections.

L2D may only fill missing assignments. Corrections of an already assigned
parent or subclass require L3A with bound previous state, supersession,
evidence and approvals. HOLD and REJECT are review statuses, not operations.
Official IUPHAR annotation fields are never mutated by a local inference.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from types import MappingProxyType

from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_classification_correction_contract import (
    AUTHORITY_MATRIX,
    CANDIDATE_RULES_VERSION,
    OFFICIAL_PARENT_MISMATCH,
    OFFICIAL_PARENT_MISMATCH_COUNT,
    OPERATIONS,
    OWNER_STATUS,
    PARENT_CHANGE_COHORT_SIZE,
    PARENT_CHANGE_IDS_SHA256,
    PROFILES,
    REVIEW_STATUSES,
    RULES_VERSION,
    CandidateCorrection,
    CandidatePolicy,
    CorrectionRequest,
    CorrectionVerdict,
    Operation,
    Profile,
    ReviewStatus,
    Role,
    WorkingSubclassSync,
    matrix_rows_for,
    normalize_subclasses,
)
from bioetl.domain.normalization.target_classification_correction_policy import (
    admission_gate,
    atomic_parent_refusal,
    authority_refusal,
    candidate_refusal,
    check_precondition,
    check_supersession,
    evaluate_sync,
    matrix_row,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
)

__all__ = [
    "AUTHORITY_MATRIX",
    "CANDIDATE_RULES_VERSION",
    "OFFICIAL_PARENT_MISMATCH",
    "OFFICIAL_PARENT_MISMATCH_COUNT",
    "OPERATIONS",
    "PARENT_CHANGE_COHORT_SIZE",
    "PARENT_CHANGE_IDS_SHA256",
    "PROFILES",
    "REVIEW_STATUSES",
    "RULES_VERSION",
    "CandidateCorrection",
    "CorrectionRequest",
    "CorrectionVerdict",
    "Operation",
    "Profile",
    "ReviewStatus",
    "Role",
    "WorkingSubclassSync",
    "admitted_working_subclasses",
    "evaluate_correction",
    "matches_working_sync",
    "matrix_rows_for",
    "normalize_subclasses",
    "official_fields_unchanged",
]


def evaluate_correction(
    request: CorrectionRequest,
    *,
    candidate: CandidatePolicy | None = None,
    row: Mapping[str, object] | None = None,
    layer: str = "",
) -> CorrectionVerdict:
    """Evaluate a correction against profile authority and supersession rules."""
    if candidate is None:
        return _evaluate_matrix(request, candidate=False)
    if row is None or not isinstance(request, CandidateCorrection):
        return CorrectionVerdict(False, "MISSING_CANDIDATE_BINDING", "REFUSE")
    return _evaluate_bound(request, row, candidate, layer)


def _evaluate_bound(
    request: CandidateCorrection,
    row: Mapping[str, object],
    candidate: CandidatePolicy,
    layer: str,
) -> CorrectionVerdict:
    if isinstance(request, WorkingSubclassSync):
        return evaluate_sync(request, row, candidate, layer=layer)
    return candidate_refusal(request, row, candidate, layer) or _evaluate_matrix(
        request, candidate=True
    )


def _evaluate_matrix(
    request: CorrectionRequest, *, candidate: bool
) -> CorrectionVerdict:
    gate = admission_gate(request, candidate=candidate)
    if gate is not None:
        return gate
    profile: Profile = request.profile  # type: ignore[assignment]
    operation: Operation = request.operation  # type: ignore[assignment]
    authority = matrix_row(profile, operation)
    if authority is None:
        return CorrectionVerdict(False, "UNKNOWN_OPERATION_FOR_PROFILE", "REFUSE")
    _profile, _operation, required_roles, precondition, refusal = authority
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


type Row = Mapping[str, object]
_FIELDS = target_classification_fields_for_version("4.0.0")
_SEALED: ContextVar[Mapping[str, Row] | None] = ContextVar(
    "candidate_sync", default=None
)


def _project(req: WorkingSubclassSync, row: Row) -> Row:
    evidence = json.loads(str(row["target_subclass_evidence"]))
    evidence.update(
        source="BioETL owner review",
        reason=req.operation,
        rule_version=req.rules_version,
        decision_id=req.decision_id,
        supersedes=req.supersedes,
        evidence_hash=req.evidence_hash,
        baseline_sha256=req.baseline_sha256,
        snapshot_version=req.snapshot_version,
        candidate_sha256=req.candidate_sha256,
        form_sha256=req.form_sha256,
        entity_id=req.entity_id,
    )
    return MappingProxyType(
        {
            **row,
            "target_working_subclass": req.approved_label,
            "target_subgroup": None,
            "target_subclass_status": OWNER_STATUS,
            "target_subclass_evidence": serialize_json_canonical(evidence),
        }
    )


@contextmanager
def admitted_working_subclasses(
    policy: CandidatePolicy,
    decisions: Iterable[tuple[WorkingSubclassSync, Row]],
    *,
    layer: str,
) -> Iterator[Mapping[str, Row]]:
    """Expose only independently admitted projections to the scoped writer and DQ."""
    sealed: dict[str, Row] = {}
    seen: set[str] = set()
    for request, row in decisions:
        if request.target_id in sealed or request.decision_id in seen:
            raise ValueError("Duplicate sync target or decision")
        verdict = evaluate_sync(request, row, policy, layer=layer)
        if not verdict.allowed:
            raise ValueError(verdict.reason)
        sealed[request.target_id] = _project(request, row)
        seen.add(request.decision_id)
    expected = MappingProxyType(sealed)
    token = _SEALED.set(expected)
    try:
        yield expected
    finally:
        _SEALED.reset(token)


def matches_working_sync(row: Row) -> bool:
    """Refuse self-certified evidence, stale aliases and unbound owner labels."""
    scope = _SEALED.get()
    expected = scope.get(str(row.get("target_id"))) if scope else None
    if expected is None:
        return False
    required = {
        "target_class_profile_sha256",
        "target_working_subclass",
        "target_subclass_status",
        "effective_class",
        "effective_subclasses",
        "decision_status",
        "target_subclass_evidence",
        "effective_subclass_projection_version",
        EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
    }
    if not required.issubset(row) or row.get("uniprot_accession") not in (
        None,
        json.loads(str(expected["target_subclass_evidence"]))["accession"],
    ):
        return False
    return _matches_aliases(row, expected)


def _matches_aliases(row: Row, expected: Row) -> bool:
    fields = (
        *_FIELDS,
        "target_id",
        "entity_id",
        "target_type",
        "primary_component_id",
        "taxonomy_id",
        "target_components",
        "component_descriptions",
    )
    return all(
        row[alias] == expected.get(field)
        for field in fields
        for alias in (field, "chembl.target." + field)
        if alias in row
    )

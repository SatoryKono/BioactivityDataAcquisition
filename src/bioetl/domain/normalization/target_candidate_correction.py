"""Candidate identity, source and before-state checks for L3A corrections."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping

from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.normalization.target_candidate_policy import (
    BASELINES,
    CANDIDATE_SHA256,
    CandidatePolicy,
)
from bioetl.domain.normalization.target_classification_correction_contract import (
    CANDIDATE_RULES_VERSION,
    CORRECTIONS,
    SYNC_ROLES,
    CandidateCorrection,
    CorrectionVerdict,
    WorkingSubclassSync,
)
from bioetl.domain.normalization.target_classification_correction_policy import (
    authority_refusal,
    check_supersession,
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
from bioetl.domain.normalization.target_working_subclass_sync import (
    consistent_accessions,
)

type Row = Mapping[str, object]


def _identifier(value: object) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if not re.fullmatch(r"[1-9]\d*", str(value), flags=re.ASCII):
        raise ValueError("invalid component or taxonomy")
    return str(value)


def _consistent_aliases(row: Row) -> bool:
    fields = (
        "target_id",
        "entity_id",
        "target_type",
        "taxonomy_id",
        "primary_component_id",
        "target_components",
        "component_descriptions",
        *target_classification_fields_for_version("4.0.0"),
    )
    return all(
        row["chembl.target." + k] == row.get(k)
        for k in fields
        if "chembl.target." + k in row
    )


def validate_binding(req: CandidateCorrection, row: Row) -> None:
    """Validate the six ChEMBL bindings, including component form and aliases."""
    if not _identity_matches(req, row):
        raise ValueError("Owner registry identity mismatch")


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
            consistent_accessions(row, req.accession),
            _consistent_aliases(row),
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

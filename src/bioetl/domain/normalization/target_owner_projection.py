"""Apply independently authorized RF-003 operations within a qualification scope."""

from __future__ import annotations

import json
from _thread import LockType
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field, replace
from threading import Lock
from types import MappingProxyType
from typing import TYPE_CHECKING

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_candidate_correction import (
    validate_candidate_source,
)
from bioetl.domain.normalization.target_candidate_policy import (
    BASELINES,
    OWNER_STATUS,
    CandidatePolicy,
)
from bioetl.domain.normalization.target_classification_correction import (
    evaluate_correction,
)
from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass_scope import (
    transporter_subgroup,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.normalization.target_working_subclass_sync import (
    _QUALIFIED,
    owner_seal_fields,
    owner_source_row,
)

if TYPE_CHECKING:
    from bioetl.domain.normalization.target_classification_correction_contract import (
        CandidateCorrection,
    )
    from bioetl.domain.normalization.target_owner_release import VerifiedOwnerRelease
    from bioetl.domain.normalization.target_owner_review import OwnerReview


type Row = Mapping[str, object]


@dataclass(frozen=True, slots=True)
class OwnerAuthorization:
    """A review decision and write gate bound to immutable release bytes."""

    decision_id: str
    verdict: str
    evidence_sha256: str
    review_sha256: str
    write_sha256: str
    roles: frozenset[str]
    formal_verdict: str = "APPROVED"
    reason: str = ""
    reason_source_field: str = ""
    supersedes: str = ""
    source_evidence_sha256: str = ""
    historical_reason: str = ""
    signed_verdicts: Mapping[str, str] = field(default_factory=dict)
    reconciliation_reason: str = ""


@dataclass(slots=True)
class OwnerQualification:
    """Keep admitted rows for all physical paths and expose explicit dispositions."""

    authorizations: Mapping[str, OwnerAuthorization]
    sealed: dict[str, dict[str, Row]] = field(default_factory=dict)
    dispositions: dict[str, dict[str, dict[str, object]]] = field(default_factory=dict)
    _lock: LockType = field(default_factory=Lock, repr=False)

    def record(
        self, layers: tuple[str, str], target: str, disposition: dict[str, object]
    ) -> None:
        """Retain the signed rationale and actual outcome for every visited ID."""
        with self._lock:
            for layer in layers:
                records = self.dispositions.setdefault(layer, {})
                if records.get(target, disposition) != disposition:
                    raise ValueError(
                        "Owner disposition changed during qualification replay"
                    )
                records[target] = deepcopy(disposition)

    def seal(self, layers: tuple[str, str], target: str, row: Row) -> None:
        """Register exactly one immutable projection per target and physical layer."""
        projection = owner_seal_fields(row)
        with self._lock:
            for layer in layers:
                rows = self.sealed.setdefault(layer, {})
                expected = rows.get(target)
                if expected is not None and expected != projection:
                    raise ValueError(
                        "Owner projection changed during qualification replay"
                    )
                rows[target] = MappingProxyType(deepcopy(projection))


_ACTIVE: ContextVar[OwnerQualification | None] = ContextVar(
    "owner_qualification", default=None
)


@contextmanager
def _owner_qualification_rows(
    authorizations: Mapping[str, OwnerAuthorization],
) -> Iterator[OwnerQualification]:
    scope = OwnerQualification(MappingProxyType(dict(authorizations)))
    token = _ACTIVE.set(scope)
    sealed_token = _QUALIFIED.set(scope.sealed)
    try:
        yield scope
    finally:
        _QUALIFIED.reset(sealed_token)
        _ACTIVE.reset(token)


@contextmanager
def owner_qualification(release: VerifiedOwnerRelease) -> Iterator[OwnerQualification]:
    """Keep verified release rows live through replay, schema DQ and writers."""
    from bioetl.domain.normalization.target_owner_release import VerifiedOwnerRelease

    if not isinstance(release, VerifiedOwnerRelease):
        raise ValueError(
            "Owner qualification requires the verified independent release"
        )
    with _owner_qualification_rows(release.authorizations) as scope:
        yield scope


def _layers(composite: bool) -> tuple[str, str]:
    if composite:
        return (
            "composite_silver_classification_projection",
            "composite_gold_classification_projection",
        )
    return "target_silver", "target_gold"


def _compatible_subgroup(row: Row, label: str) -> str | None:
    old = row.get("target_subgroup")
    if (
        isinstance(old, str)
        and row.get("effective_class") == "Transporter"
        and transporter_subgroup(row.get("iuphar_family_paths"), label) == old
    ):
        return old
    return None


def _operation_changes(
    review: OwnerReview, row: Row, policy: CandidatePolicy
) -> dict[str, str | None]:
    req = review.request
    label = review.approved_label
    if (
        req.previous_class != req.proposed_class
        or (req.previous_class, label) not in policy.vocabulary
    ):
        raise ValueError("Owner parent or vocabulary conflict")
    subgroup = _compatible_subgroup(row, label)
    match req.operation:
        case "SYNC_WORKING_SUBCLASS":
            return {
                "target_working_subclass": label,
                "target_subgroup": subgroup,
                "target_subclass_status": OWNER_STATUS,
            }
        case "CORRECT_SUBCLASS":
            if req.proposed_subclasses != {label}:
                raise ValueError("Owner subclass must be an exact singleton")
            return {
                "effective_subclasses": serialize_json_canonical([label]),
                "target_working_subclass": label,
                "target_subgroup": subgroup,
                "target_subclass_status": OWNER_STATUS,
            }
        case "REFINE_FAMILY":
            if (
                req.previous_status != "official"
                or req.previous_working_subclass in (None, label)
                or req.previous_subclasses != {label}
                or req.proposed_subclasses != {label}
            ):
                raise ValueError(
                    "Owner family refinement requires the exact prior broad scalar"
                )
            return {
                "target_working_subclass": label,
                "target_subgroup": subgroup,
                "target_subclass_status": OWNER_STATUS,
            }
        case "ANNOTATE_ACTIVITY":
            if (
                req.previous_working_subclass != "Multifunctional"
                or row.get("ec_assignment_status") != "multiple_groups"
                or review.activity != label
                or not valid_ec_decision(row)
            ):
                raise ValueError(
                    "Owner activity requires the verified multifunctional form"
                )
            return {}
        case _:
            raise ValueError("Unsupported owner operation")


def _authorize_layer(
    review: OwnerReview,
    authority: OwnerAuthorization,
    row: Row,
    policy: CandidatePolicy,
    layer: str,
) -> None:
    prior = review.request
    if (
        not {"scientific_reviewer", "independent_reviewer", "write_admission"}
        <= authority.roles
    ):
        raise ValueError("Owner operation lacks formal review and write authority")
    req: CandidateCorrection = replace(
        prior,
        decision_id=authority.decision_id,
        supersedes=prior.decision_id,
        known_decision_ids=prior.known_decision_ids | {prior.decision_id},
        snapshot_version=f"{BASELINES[layer]}:0",
        independent_conclusion="APPROVED",
        approvals=authority.roles,
        review_status="APPLY",
    )
    verdict = evaluate_correction(req, candidate=policy, row=row, layer=layer)
    if not verdict.allowed:
        raise ValueError(verdict.reason)


def _evidence(
    review: OwnerReview,
    authority: OwnerAuthorization,
    row: Row,
    layers: tuple[str, str],
) -> str:
    data = json.loads(str(row["target_subclass_evidence"]))
    req = review.request
    data["owner_admission"] = {
        "decision_id": authority.decision_id,
        "supersedes": req.decision_id,
        "operation": req.operation,
        "approved_label": review.approved_label,
        "activity": review.activity,
        "formal_verdict": authority.formal_verdict,
        "signed_verdicts": dict(authority.signed_verdicts),
        "reconciliation_reason": authority.reconciliation_reason,
        "formal_reason": authority.reason,
        "reason_source_field": authority.reason_source_field,
        "source_evidence_sha256": req.evidence_hash,
        "independent_evidence_sha256": authority.evidence_sha256,
        "review_release_sha256": authority.review_sha256,
        "write_admission_sha256": authority.write_sha256,
        "baseline_sha256": req.baseline_sha256,
        "candidate_sha256": req.candidate_sha256,
        "rules_version": req.rules_version,
        "snapshot_versions": {layer: f"{BASELINES[layer]}:0" for layer in layers},
    }
    if req.operation == "ANNOTATE_ACTIVITY":
        data["owner_admission"]["prior_subclass_evidence"] = row[
            "target_subclass_evidence"
        ]
    return serialize_json_canonical(data)


def _disposition(
    review: OwnerReview,
    authority: OwnerAuthorization,
    outcome: str,
    *,
    detail: str | None = None,
) -> dict[str, object]:
    req = review.request
    return {
        "disposition": outcome,
        "decision_id": authority.decision_id,
        "supersedes": req.decision_id,
        "formal_verdict": authority.formal_verdict,
        "signed_verdicts": dict(authority.signed_verdicts),
        "reconciliation_reason": authority.reconciliation_reason,
        "formal_reason": authority.reason,
        "reason_source_field": authority.reason_source_field,
        "reason": detail or authority.reason,
        "historical_reason": review.historical_reason,
        "historical_hold_reason": review.reason,
        "source_evidence_sha256": req.evidence_hash,
        "independent_evidence_sha256": authority.evidence_sha256,
        "blocked_evidence": [] if outcome == "APPLY" else [req.evidence_hash],
        "review_release_sha256": authority.review_sha256,
        "write_admission_sha256": authority.write_sha256,
    }


def _refusal_projection(
    row: Row, disposition: dict[str, object]
) -> dict[str, str | None]:
    evidence = json.loads(str(row["target_subclass_evidence"]))
    evidence["owner_review_disposition"] = {
        **disposition,
        "prior_subclass_evidence": row["target_subclass_evidence"],
    }
    if row.get("target_working_subclass") is None:
        evidence["candidate_step8"] = {
            "reason": f"OWNER_REVIEW_{disposition['disposition']}",
            "decision": "preserve_nullable",
        }
    return {"target_subclass_evidence": serialize_json_canonical(evidence)}


def _project_authorized(
    scope: OwnerQualification,
    review: OwnerReview,
    authority: OwnerAuthorization,
    row: Row,
    policy: CandidatePolicy,
    layers: tuple[str, str],
) -> dict[str, str | None]:
    req = review.request
    if review.identity_status != "MATCHED_RF112":
        scope.record(
            layers, req.target_id, _disposition(review, authority, "IDENTITY_HOLD")
        )
        return {}
    if req.operation == "ANNOTATE_ACTIVITY" and review.activity is None:
        outcome = (
            "NO_OP_MULTIFUNCTIONAL"
            if authority.verdict in {"APPLY", "NO_OP_MULTIFUNCTIONAL"}
            else authority.verdict
        )
        disposition = _disposition(review, authority, outcome)
        disposition["no_op"] = True
        scope.record(layers, req.target_id, disposition)
        return {}
    row = owner_source_row(row)
    disposition = _disposition(review, authority, authority.verdict)
    try:
        review.check_original(row)
        if (
            authority.verdict != "APPLY" or req.operation == "ANNOTATE_ACTIVITY"
        ) and not valid_effective_subclasses(
            row, projection_version=EFFECTIVE_SUBCLASS_V4_VERSION
        ):
            raise ValueError(
                "Unchanged owner operation cannot authorize an invalid base assignment"
            )
        if authority.verdict == "APPLY":
            for layer in layers:
                _authorize_layer(review, authority, row, policy, layer)
            changes = _operation_changes(review, row, policy)
            changes["target_subclass_evidence"] = _evidence(
                review, authority, row, layers
            )
        else:
            validate_candidate_source(req, row, policy)
            changes = _refusal_projection(row, disposition)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        scope.record(
            layers,
            req.target_id,
            _disposition(review, authority, "CONFLICT_HOLD", detail=str(exc)),
        )
        return {}
    scope.seal(layers, req.target_id, {**row, **changes})
    scope.record(layers, req.target_id, disposition)
    return changes


def project_owner(
    review: OwnerReview | None, row: Row, policy: CandidatePolicy, *, composite: bool
) -> dict[str, str | None] | None:
    """Apply the verified source operation or seal its explicit refusal evidence."""
    scope = _ACTIVE.get()
    if scope is None or review is None:
        return None
    authority = scope.authorizations.get(review.request.target_id)
    if authority is None:
        return None
    return _project_authorized(
        scope, review, authority, row, policy, _layers(composite)
    )

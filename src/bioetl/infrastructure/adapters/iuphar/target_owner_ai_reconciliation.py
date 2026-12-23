"""Reconcile exact independently assessed AI variants, without human signatures."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from bioetl.domain.normalization.target_owner_review import owner_reviews
from bioetl.infrastructure.adapters.iuphar.target_owner_ai_assessment import (
    _provider_identity_matches,
    _supports_activity,
    _supports_classification,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_ai_authority import (
    OwnerAIReviewArtifacts,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_ai_cards import (
    _AI_ONLY,
    _evidence_rows,
    _mapped_csv,
    _primary_cards,
    _validated_case_card_id,
    _verified_assessment,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_ai_cards import (
    _MAPPED_FIELDS as _MAPPED_FIELDS,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_ai_sources import (
    AIReviewSourceBundle,
    verified_ai_sources,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_signed_cards import (
    _canonical,
    _case_map,
    _identity_matches,
    _sha,
    _source_records,
    _supplement,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_signed_reconciliation import (
    _normalized_decisions,
)

if TYPE_CHECKING:
    from bioetl.domain.normalization.target_candidate_policy import CandidatePolicy
    from bioetl.domain.normalization.target_owner_review import OwnerReview

_SUPPORTED = {"SUPPORTED_EXACT_CURATED", "SUPPORTED_EXACT_EXPERIMENTAL"}


@dataclass(frozen=True, slots=True)
class AIReviewReconciliation:
    """Deterministic proposed normalized row; missing independent authority permits no write."""

    target_id: str
    review_card_id: str
    verdict: str
    independent_evidence_sha256: str
    reason_source_field: str
    reason: str
    scientific_verdicts: dict[str, str]
    reconciliation_reason: str


def _reconcile(
    card: Mapping[str, str],
    mapped: Mapping[str, str],
    raw: Mapping[str, object],
    evidence: Mapping[str, object],
    assessment: Mapping[str, object],
    prior: OwnerReview,
    sources: AIReviewSourceBundle,
) -> AIReviewReconciliation:
    identity = _provider_identity_matches(card, raw, sources)
    status = mapped["scientific_disposition"]
    supported = False
    if identity and status in _SUPPORTED:
        source_records = raw["source_records"]
        if not isinstance(source_records, dict) or not isinstance(
            source_records.get("uniprot"), dict
        ):
            raise ValueError(
                "AI molecular function lacks the card's exact UniProt record"
            )
        uniprot = source_records["uniprot"]

        def bound_references(value: object) -> int:
            return sources.exact_protein_references(value, card, uniprot)

        supported = (
            _supports_activity(assessment, prior, bound_references)
            if prior.request.operation == "ANNOTATE_ACTIVITY"
            else _supports_classification(assessment, prior, bound_references)
        )
    verdict = "APPROVED" if supported else "HOLD"
    if supported:
        explanation = "AI_EXACT_OPERATION_SUPPORTED"
    elif not identity:
        explanation = "AI_IDENTITY_UNRESOLVED"
    else:
        explanation = "AI_EXACT_OPERATION_NOT_SUPPORTED"
    return AIReviewReconciliation(
        target_id=card["target_id"],
        review_card_id=card["review_card_id"],
        verdict=verdict,
        independent_evidence_sha256=_sha(_canonical(evidence)),
        reason_source_field="scientific_disposition",
        reason=status,
        scientific_verdicts={
            "scientific_disposition": status,
            "provider_identity": "MATCHED" if identity else "HOLD",
            "candidate_parent": mapped["candidate_parent"],
            "candidate_primary_subclass": mapped["candidate_primary_subclass"],
            "authority_disposition": _AI_ONLY,
        },
        reconciliation_reason=explanation,
    )


def _matches_owner_case(
    case: Mapping[str, object],
    card: Mapping[str, str],
    frozen: Mapping[str, OwnerReview],
    result: Mapping[str, AIReviewReconciliation],
    source_records: Mapping[str, str],
) -> bool:
    target = card["target_id"]
    return (
        case.get("cohort") == "RF-003"
        and target in frozen
        and target not in result
        and _identity_matches(case, card, frozen[target], source_records[target])
    )


def _matches_supplemental_case(
    case: Mapping[str, object],
    card: Mapping[str, str],
    frozen: Mapping[str, OwnerReview],
    supplements: set[str],
) -> bool:
    target = card["target_id"]
    return (
        case.get("cohort") == "RF-004"
        and target not in frozen
        and target not in supplements
        and _supplement(case, card)
    )


def _derive_reconciliations(
    owner_raw: bytes,
    frozen: Mapping[str, OwnerReview],
    artifacts: OwnerAIReviewArtifacts,
) -> dict[str, AIReviewReconciliation]:
    primary = _primary_cards(artifacts)
    mapped = _mapped_csv(artifacts.ai_mapped_output)
    raw = _evidence_rows(artifacts.ai_card_evidence)
    evidence = _evidence_rows(artifacts.ai_mapped_evidence)
    if not (primary.keys() == mapped.keys() == raw.keys() == evidence.keys()):
        raise ValueError(
            "AI review requires complete unique 982-card evidence and output"
        )
    source_records = _source_records(owner_raw)
    cases: set[str] = set()
    supplements: set[str] = set()
    result: dict[str, AIReviewReconciliation] = {}
    with verified_ai_sources(artifacts) as sources:
        for case in _case_map(artifacts.case_map):
            card_id = _validated_case_card_id(case, primary, cases)
            cases.add(card_id)
            card = primary[card_id]
            target = card["target_id"]
            assessment = _verified_assessment(
                card, mapped[card_id], raw[card_id], evidence[card_id], sources
            )
            if _matches_owner_case(case, card, frozen, result, source_records):
                result[target] = _reconcile(
                    card,
                    mapped[card_id],
                    raw[card_id],
                    evidence[card_id],
                    assessment,
                    frozen[target],
                    sources,
                )
            elif _matches_supplemental_case(case, card, frozen, supplements):
                supplements.add(target)
            else:
                raise ValueError(
                    "AI case map differs from immutable owner and supplemental roster"
                )
    if (
        cases != primary.keys()
        or result.keys() != frozen.keys()
        or len(supplements) != 3
    ):
        raise ValueError(
            "AI reconciliation does not account for 979 owner and three supplemental cases"
        )
    return result


def derive_ai_review_reconciliations(
    owner_raw: bytes, policy: CandidatePolicy, artifacts: OwnerAIReviewArtifacts
) -> dict[str, AIReviewReconciliation]:
    """Prepare deterministic draft review decisions without attesting authority or write permission."""
    frozen = owner_reviews(owner_raw, policy, layer="target_gold")
    return _derive_reconciliations(owner_raw, frozen, artifacts)


def verify_ai_reconciliation(
    owner_raw: bytes,
    frozen: Mapping[str, OwnerReview],
    review: Mapping[str, object],
    artifacts: OwnerAIReviewArtifacts,
) -> Mapping[str, tuple[dict[str, str], str]]:
    """Reject any normalized decision differing from the verified AI scientific output."""
    decisions = _normalized_decisions(frozen, review)
    derived = _derive_reconciliations(owner_raw, frozen, artifacts)
    result: dict[str, tuple[dict[str, str], str]] = {}
    for target, computed in derived.items():
        expected = {
            field: getattr(computed, field)
            for field in (
                "review_card_id",
                "verdict",
                "independent_evidence_sha256",
                "reason_source_field",
                "reason",
            )
        }
        if not expected.items() <= decisions[target].items():
            raise ValueError(
                "Normalized owner decision contradicts frozen AI assessment"
            )
        result[target] = (computed.scientific_verdicts, computed.reconciliation_reason)
    return result

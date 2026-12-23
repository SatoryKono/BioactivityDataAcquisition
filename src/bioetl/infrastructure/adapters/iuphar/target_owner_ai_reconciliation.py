"""Reconcile exact independently assessed AI variants, without human signatures."""

from __future__ import annotations

import csv
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from bioetl.domain.normalization.target_owner_review import owner_reviews
from bioetl.infrastructure.adapters.iuphar.target_owner_ai_authority import (
    AI_REVIEW_TYPE,
    OwnerAIReviewArtifacts,
    _object,
    ai_blinded_cards,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_ai_sources import (
    AIReviewSourceBundle,
    verified_ai_sources,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_review_authority import (
    strict_json,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_signed_cards import (
    NEUTRAL,
    _canonical,
    _cards,
    _case_map,
    _identity_matches,
    _neutral,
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

_AI_ONLY = "HOLD_AI_ONLY_NO_HUMAN_AUTHORITY"
_MAPPED_FIELDS = (
    "review_card_id",
    *NEUTRAL,
    "scientific_disposition",
    "authority_disposition",
    "candidate_parent",
    "candidate_primary_subclass",
    "supported_exact_variants_json",
    "candidate_variants_json",
    "ec_activity_groups_json",
    "multifunctional_groups_json",
    "contraindications",
    "literature_review_note",
)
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


def _mapped_csv(raw: bytes) -> dict[str, dict[str, str]]:
    reader = csv.DictReader(raw.decode("utf-8-sig").splitlines(keepends=True))
    if reader.fieldnames is None or tuple(reader.fieldnames) != _MAPPED_FIELDS:
        raise ValueError("AI mapped CSV has unexpected fields")
    rows: dict[str, dict[str, str]] = {}
    for row in reader:
        if None in row or any(value is None for value in row.values()):
            raise ValueError("Malformed AI mapped card")
        card = cast(dict[str, str], row)
        key = card["review_card_id"]
        if key in rows:
            raise ValueError("Repeated AI mapped card")
        rows[key] = card
    return rows


def _evidence_rows(raw: bytes) -> dict[str, dict[str, object]]:
    rows: dict[str, dict[str, object]] = {}
    for line in raw.splitlines():
        row = strict_json(line)
        if not isinstance(row, dict) or not isinstance(row.get("review_card_id"), str):
            raise ValueError("Invalid AI card evidence record")
        key = row["review_card_id"]
        if key in rows:
            raise ValueError("Repeated AI card evidence")
        rows[key] = row
    return rows


def _primary_cards(artifacts: OwnerAIReviewArtifacts) -> dict[str, dict[str, str]]:
    if ai_blinded_cards(artifacts.blinded_archive) != artifacts.blinded_cards_csv:
        raise ValueError("AI blank cards differ from exact archive")
    original = _cards(artifacts.blinded_cards_csv, blank=True)
    primary = _cards(artifacts.ai_primary_output, blank=False)
    reviewer = _object(artifacts.ai_run_receipt, "run receipt").get(
        "primary_csv_reviewer"
    )
    if (
        not isinstance(reviewer, str)
        or not reviewer.strip()
        or primary.keys() != original.keys()
    ):
        raise ValueError(
            "AI review result does not establish the frozen original roster"
        )
    for key, card in original.items():
        row = primary[key]
        if (
            _neutral(row) != _neutral(card)
            or row["reviewer"] != reviewer
            or row["review_type"] != AI_REVIEW_TYPE
            or row["signed_at"]
            or row["approval"] != "HOLD"
            or any(
                row[field] not in {"HOLD", "ABSTAIN"}
                for field in ("identity_verdict", "parent_verdict", "subclass_verdict")
            )
        ):
            raise ValueError(
                "AI primary output substitutes identity or claims human signoff"
            )
    return primary


def _verified_assessment(
    card: Mapping[str, str],
    mapped: Mapping[str, str],
    raw: Mapping[str, object],
    evidence: Mapping[str, object],
    sources: AIReviewSourceBundle,
) -> Mapping[str, object]:
    identity = {key: card[key] for key in ("review_card_id", *NEUTRAL)}
    if (
        _neutral(mapped) != _neutral(card)
        or raw.get("identity") != identity
        or evidence.get("identity") != identity
    ):
        raise ValueError("AI card evidence changes frozen neutral identity")
    if (
        raw.get("authority_verdict") != _AI_ONLY
        or raw.get("human_signed") is not False
        or mapped["authority_disposition"] != _AI_ONLY
    ):
        raise ValueError(
            "AI output misrepresents original scientific-assessment authority"
        )
    assessment = evidence.get("assessment")
    if not isinstance(assessment, dict) or evidence.get(
        "frozen_source_records"
    ) != raw.get("source_records"):
        raise ValueError("AI mapping no longer binds its original source records")
    for field in (
        "scientific_disposition",
        "authority_disposition",
        "candidate_parent",
        "candidate_primary_subclass",
    ):
        if (assessment.get(field) or "") != mapped[field]:
            raise ValueError("AI mapped scientific assessment differs from frozen CSV")
    for csv_field, evidence_field in (
        ("supported_exact_variants_json", "supported_exact_variants"),
        ("ec_activity_groups_json", "ec_group_assessment"),
        ("multifunctional_groups_json", "multifunctional_groups"),
    ):
        if strict_json(mapped[csv_field].encode()) != assessment.get(evidence_field):
            raise ValueError("AI mapped variants or EC evidence differ from frozen CSV")
    if sources.verify_references(raw) < 2 or sources.verify_references(evidence) < 2:
        raise ValueError("AI card lacks provider-bound source evidence")
    return assessment


def _provider_identity_matches(
    card: Mapping[str, str], raw: Mapping[str, object], sources: AIReviewSourceBundle
) -> bool:
    assessment = raw.get("identity_assessment")
    records = raw.get("source_records")
    if (
        not isinstance(assessment, dict)
        or assessment.get("provider_identity_match") is not True
        or not isinstance(records, dict)
    ):
        return False
    chembl_ref, uniprot_ref = records.get("chembl"), records.get("uniprot")
    if not isinstance(chembl_ref, dict) or not isinstance(uniprot_ref, dict):
        return False
    chembl = sources.reference(chembl_ref)
    uniprot = sources.reference(uniprot_ref)
    if not isinstance(chembl, dict) or not isinstance(uniprot, dict):
        return False
    components = chembl.get("target_components")
    organism = uniprot.get("organism")
    if (
        not isinstance(components, list)
        or len(components) != 1
        or not isinstance(components[0], dict)
        or not isinstance(organism, dict)
    ):
        return False
    return (
        chembl.get("target_chembl_id") == card["target_id"]
        and str(chembl.get("tax_id")) == card["taxon"]
        and chembl.get("target_type") == card["type"] == "SINGLE PROTEIN"
        and str(components[0].get("component_id")) == card["component_id"]
        and components[0].get("accession") == card["accession"]
        and uniprot.get("primaryAccession") == card["accession"]
        and str(organism.get("taxonId")) == card["taxon"]
    )


def _exact_variant_evidence(
    assessment: Mapping[str, object],
    parent: str | None,
    label: str,
    bound_references: Callable[[object], int],
) -> bool:
    candidates = assessment.get("candidate_variants")
    if not isinstance(candidates, list):
        return False
    return any(
        isinstance(candidate, dict)
        and candidate.get("parent") == parent
        and candidate.get("subclass") == label
        and type(candidate.get("evidence_tier")) is int
        and candidate["evidence_tier"] >= 2
        and isinstance(candidate.get("evidence"), list)
        and bound_references(candidate["evidence"]) > 0
        for candidate in candidates
    )


def _supports_activity(
    assessment: Mapping[str, object],
    prior: OwnerReview,
    bound_references: Callable[[object], int],
) -> bool:
    # Activity-only support must retain the original multifunctional assignment.
    groups = assessment.get("ec_group_assessment")
    if (
        prior.activity is None
        or prior.request.previous_working_subclass != "Multifunctional"
        or not isinstance(groups, dict)
    ):
        return False
    matching = [
        group
        for group in groups.values()
        if isinstance(group, dict) and group.get("label") == prior.activity
    ]
    return (
        len(matching) == 1
        and isinstance(matching[0].get("explicit_ec"), list)
        and bool(matching[0]["explicit_ec"])
        and matching[0].get("explicit_reaction") is True
        and matching[0].get("direct_ec") is True
        and _exact_variant_evidence(
            assessment, "Enzyme", prior.activity, bound_references
        )
    )


def _supports_classification(
    assessment: Mapping[str, object],
    prior: OwnerReview,
    bound_references: Callable[[object], int],
) -> bool:
    supported = assessment.get("supported_exact_variants")
    if not isinstance(supported, list) or not all(
        isinstance(v, dict) for v in supported
    ):
        return False
    primary = [v for v in supported if v.get("superseded_by") == []]
    req = prior.request
    return (
        len(primary) == 1
        and primary[0].get("parent") == req.proposed_class
        and primary[0].get("subclass") == prior.approved_label
        and assessment.get("candidate_parent") == req.proposed_class
        and assessment.get("candidate_primary_subclass") == prior.approved_label
        and req.proposed_subclasses == frozenset({prior.approved_label})
        and _exact_variant_evidence(
            assessment, req.proposed_class, prior.approved_label, bound_references
        )
    )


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
    explanation = (
        "AI_EXACT_OPERATION_SUPPORTED"
        if supported
        else "AI_IDENTITY_UNRESOLVED"
        if not identity
        else "AI_EXACT_OPERATION_NOT_SUPPORTED"
    )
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
            card_id = case.get("review_card_id")
            if (
                not isinstance(card_id, str)
                or card_id in cases
                or card_id not in primary
            ):
                raise ValueError("Unknown or duplicate AI coordinator case card")
            cases.add(card_id)
            card = primary[card_id]
            target = card["target_id"]
            if case.get("target_id") != target or case.get(
                "neutral_tuple_sha256"
            ) != _sha(_canonical(_neutral(card))):
                raise ValueError("AI case map changes frozen neutral identity")
            assessment = _verified_assessment(
                card, mapped[card_id], raw[card_id], evidence[card_id], sources
            )
            if (
                case.get("cohort") == "RF-003"
                and target in frozen
                and target not in result
                and _identity_matches(
                    case, card, frozen[target], source_records[target]
                )
            ):
                result[target] = _reconcile(
                    card,
                    mapped[card_id],
                    raw[card_id],
                    evidence[card_id],
                    assessment,
                    frozen[target],
                    sources,
                )
            elif (
                case.get("cohort") == "RF-004"
                and target not in frozen
                and target not in supplements
                and _supplement(case, card)
            ):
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

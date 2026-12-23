"""Validate the frozen neutral roster and evidence fields of an AI review."""

from __future__ import annotations

import csv
from collections.abc import Mapping
from typing import cast

from bioetl.infrastructure.adapters.iuphar.target_owner_ai_authority import (
    AI_REVIEW_TYPE,
    OwnerAIReviewArtifacts,
    _object,
    ai_blinded_cards,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_ai_sources import (
    AIReviewSourceBundle,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_review_authority import (
    strict_json,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_signed_cards import (
    NEUTRAL,
    _canonical,
    _cards,
    _neutral,
    _sha,
)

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


def _verify_neutral_authority(
    card: Mapping[str, str],
    mapped: Mapping[str, str],
    raw: Mapping[str, object],
    evidence: Mapping[str, object],
) -> None:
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


def _verify_assessment_csv(
    mapped: Mapping[str, str], assessment: Mapping[str, object]
) -> None:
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


def _verified_assessment(
    card: Mapping[str, str],
    mapped: Mapping[str, str],
    raw: Mapping[str, object],
    evidence: Mapping[str, object],
    sources: AIReviewSourceBundle,
) -> Mapping[str, object]:
    _verify_neutral_authority(card, mapped, raw, evidence)
    assessment = evidence.get("assessment")
    if not isinstance(assessment, dict) or evidence.get(
        "frozen_source_records"
    ) != raw.get("source_records"):
        raise ValueError("AI mapping no longer binds its original source records")
    _verify_assessment_csv(mapped, assessment)
    if sources.verify_references(raw) < 2 or sources.verify_references(evidence) < 2:
        raise ValueError("AI card lacks provider-bound source evidence")
    return assessment


def _validated_case_card_id(
    case: Mapping[str, object],
    primary: Mapping[str, dict[str, str]],
    cases: set[str],
) -> str:
    card_id = case.get("review_card_id")
    if not isinstance(card_id, str) or card_id in cases or card_id not in primary:
        raise ValueError("Unknown or duplicate AI coordinator case card")
    card = primary[card_id]
    if case.get("target_id") != card["target_id"] or case.get(
        "neutral_tuple_sha256"
    ) != _sha(_canonical(_neutral(card))):
        raise ValueError("AI case map changes frozen neutral identity")
    return card_id

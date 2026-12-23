"""Validate the frozen signed cards, source records and private case map."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, cast
from uuid import UUID

from bioetl.infrastructure.adapters.iuphar.target_owner_review_authority import (
    strict_json,
)

if TYPE_CHECKING:
    from bioetl.domain.normalization.target_owner_review import OwnerReview
    from bioetl.infrastructure.adapters.iuphar.target_owner_review_authority import (
        OwnerReviewArtifacts,
    )


NEUTRAL = (
    "target_id",
    "entity_id",
    "name",
    "organism",
    "taxon",
    "type",
    "component_id",
    "accession",
    "component_description",
    "species_group_flag",
    "form_sha256",
)
ANSWERS = (
    "reviewer",
    "review_type",
    "review_date_utc",
    "identity_verdict",
    "independent_parent",
    "parent_verdict",
    "independent_label",
    "subclass_verdict",
    "primary_source",
    "source_id",
    "source_url",
    "source_version",
    "publication",
    "function_and_form",
    "counterevidence",
    "alternative_labels",
    "evidence_requirements",
    "abstention_reason",
    "second_review_ref",
    "approval",
    "signed_at",
    "independent_subclasses_json",
    "independent_activity_json",
    "scope_reason",
)
_FIELDS = ("review_card_id", *NEUTRAL, *ANSWERS)
_VERDICTS = {"APPROVED", "HOLD", "REJECT", "ABSTAIN"}
_UTC_OFFSET = "+00:00"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical(value: object) -> bytes:
    return (
        json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")


def _digest(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def _cards(raw: bytes, *, blank: bool) -> dict[str, dict[str, str]]:
    reader = csv.DictReader(raw.decode("utf-8-sig").splitlines(keepends=True))
    if reader.fieldnames is None or tuple(reader.fieldnames) != _FIELDS:
        raise ValueError("Blinded review CSV has unexpected neutral or response fields")
    cards: dict[str, dict[str, str]] = {}
    for row in reader:
        if None in row or any(value is None for value in row.values()):
            raise ValueError("Malformed blinded review card")
        card = cast(dict[str, str], row)
        key = card["review_card_id"]
        if UUID(key).version != 4 or str(UUID(key)) != key or key in cards:
            raise ValueError("Invalid or repeated review card UUID")
        if blank and any(card[field] for field in ANSWERS):
            raise ValueError("Blinded intake contains completed responses")
        cards[key] = card
    if len(cards) != 982:
        raise ValueError("Blinded review requires all 982 distinct cards")
    return cards


def _neutral(card: Mapping[str, str]) -> dict[str, str]:
    return {name: card[name] for name in NEUTRAL}


def _signed_cards(artifacts: OwnerReviewArtifacts) -> dict[str, dict[str, str]]:
    original = _cards(artifacts.blinded_cards_csv, blank=True)
    signed = _cards(artifacts.signed_result, blank=False)
    if original.keys() != signed.keys() or any(
        _neutral(card) != _neutral(signed[key]) for key, card in original.items()
    ):
        raise ValueError("Signed reviewer changed or substituted a frozen neutral card")
    return signed


def _source_records(raw: bytes) -> dict[str, str]:
    return {
        json.loads(line)["request"]["target_id"]: _sha(line)
        for line in raw.splitlines()
    }


def _case_map(raw: bytes) -> list[Mapping[str, object]]:
    rows = strict_json(raw)
    if (
        not isinstance(rows, list)
        or not all(isinstance(row, dict) for row in rows)
        or len(rows) != 982
    ):
        raise ValueError("Coordinator case map must account for all 982 cases")
    return cast(list[Mapping[str, object]], rows)


def _identity_matches(
    case: Mapping[str, object],
    card: Mapping[str, str],
    prior: OwnerReview,
    record_sha: str,
) -> bool:
    req = prior.request
    expected_case = {
        "case_id": req.decision_id,
        "source_member": "RF-003/owner-decisions-v1.jsonl",
        "source_record_sha256": record_sha,
        "source_evidence_hash": req.evidence_hash,
        "expected_form_sha256": req.form_sha256,
    }
    identity = {
        "target_id": req.target_id,
        "entity_id": req.entity_id,
        "type": req.entity,
        "component_id": req.component_id,
        "taxon": req.taxon,
        "accession": req.accession,
        "form_sha256": req.form_sha256,
    }
    return expected_case.items() <= case.items() and identity.items() <= card.items()


def _supplement(case: Mapping[str, object], card: Mapping[str, str]) -> bool:
    return (
        case.get("case_id") == f"RF004:{card['target_id']}"
        and case.get("source_member") == "RF-004/source-evidence.jsonl"
        and _digest(case.get("source_record_sha256"))
        and _digest(case.get("source_evidence_hash"))
        and _digest(case.get("rf112_record_sha256"))
        and case.get("expected_form_sha256") == card["form_sha256"]
    )


def _signed_verdicts(
    card: Mapping[str, str], reviewer: str, review_type: str, signed_at: str
) -> None:
    if card["reviewer"] != reviewer or card["review_type"] != review_type:
        raise ValueError(
            "Signed card reviewer or review type differs from formal human authority"
        )
    if any(
        card[field] not in _VERDICTS
        for field in (
            "approval",
            "identity_verdict",
            "parent_verdict",
            "subclass_verdict",
        )
    ):
        raise ValueError("Signed card lacks explicit review verdicts")
    review_date = datetime.fromisoformat(
        card["review_date_utc"].replace("Z", _UTC_OFFSET)
    )
    signed = datetime.fromisoformat(card["signed_at"].replace("Z", _UTC_OFFSET))
    frozen = datetime.fromisoformat(signed_at.replace("Z", _UTC_OFFSET))
    later = (
        signed > frozen if frozen.tzinfo is not None else signed.date() > frozen.date()
    )
    if (
        signed.utcoffset() != timedelta(0)
        or review_date.date() > signed.date()
        or later
    ):
        raise ValueError(
            "Signed card must retain UTC signoff before the certified freeze"
        )

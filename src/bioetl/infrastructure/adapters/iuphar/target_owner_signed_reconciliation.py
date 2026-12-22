"""Reconcile the frozen blinded review to the exact RF-003 source decisions."""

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


def _labels(value: str) -> frozenset[str]:
    labels = strict_json(value.encode("utf-8"))
    if (
        not isinstance(labels, list)
        or not all(
            isinstance(label, str) and label and label == label.strip()
            for label in labels
        )
        or len(labels) != len(set(labels))
    ):
        raise ValueError("Signed card must contain exact distinct JSON labels")
    return frozenset(cast(list[str], labels))


def _supports_operation(card: Mapping[str, str], prior: OwnerReview) -> bool:
    if card["approval"] != "APPROVED" or card["identity_verdict"] != "APPROVED":
        return False
    if not (
        all(
            card[field].strip()
            for field in (
                "primary_source",
                "source_id",
                "function_and_form",
                "scope_reason",
            )
        )
        and (card["source_url"].strip() or card["publication"].strip())
        and (card["source_version"].strip() or card["publication"].strip())
    ):
        return False
    req = prior.request
    if req.operation == "ANNOTATE_ACTIVITY":
        # An independently supported activity is a separate axis from the unchanged class.
        expected = (
            frozenset() if prior.activity is None else frozenset({prior.activity})
        )
        return _labels(card["independent_activity_json"]) == expected
    return (
        card["parent_verdict"] == card["subclass_verdict"] == "APPROVED"
        and card["independent_parent"] == req.proposed_class
        and card["independent_label"] == prior.approved_label
        and _labels(card["independent_subclasses_json"]) == req.proposed_subclasses
    )


def _formal_disposition(card: Mapping[str, str], prior: OwnerReview) -> tuple[str, str]:
    relevant = [card["approval"], card["identity_verdict"]]
    if prior.request.operation != "ANNOTATE_ACTIVITY":
        relevant.extend((card["parent_verdict"], card["subclass_verdict"]))
    if "REJECT" in relevant:
        return "REJECT", "SIGNED_REJECT"
    if any(verdict != "APPROVED" for verdict in relevant):
        return "HOLD", "SIGNED_HOLD_OR_ABSTAIN"
    try:
        supported = _supports_operation(card, prior)
    except (TypeError, ValueError):
        supported = False
    return (
        ("APPROVED", "SUPPORTED_APPROVAL")
        if supported
        else ("HOLD", "UNSUPPORTED_OPERATION")
    )


def _reconcile_decision(
    decision: Mapping[str, object], card: Mapping[str, str], prior: OwnerReview
) -> tuple[dict[str, str], str]:
    if decision.get("review_card_id") != card["review_card_id"] or decision.get(
        "independent_evidence_sha256"
    ) != _sha(_canonical(card)):
        raise ValueError(
            "Normalized owner decision does not bind its signed card and exact evidence"
        )
    verdict = decision.get("verdict")
    reason_field = decision.get("reason_source_field")
    allowed_reasons = (
        {"scope_reason", "function_and_form"}
        if verdict == "APPROVED"
        else {
            "scope_reason",
            "counterevidence",
            "abstention_reason",
            "evidence_requirements",
        }
    )
    if (
        not isinstance(reason_field, str)
        or reason_field not in allowed_reasons
        or not card[reason_field].strip()
        or decision.get("reason") != card[reason_field]
    ):
        raise ValueError(
            "Normalized owner disposition lacks the actual signed rationale"
        )
    expected, reconciliation_reason = _formal_disposition(card, prior)
    if verdict != expected:
        raise ValueError(
            "Normalized owner verdict contradicts signed human disposition or scope"
        )
    signed = {
        field: card[field]
        for field in (
            "approval",
            "identity_verdict",
            "parent_verdict",
            "subclass_verdict",
        )
    }
    return signed, reconciliation_reason


def _normalized_decisions(
    frozen: Mapping[str, OwnerReview],
    review: Mapping[str, object],
) -> dict[str, Mapping[str, object]]:
    """Verify the unique and complete roster against the certified digest."""
    raw_decisions = review.get("decisions")
    if not isinstance(raw_decisions, list) or not all(
        isinstance(row, dict) and isinstance(row.get("target_id"), str)
        for row in raw_decisions
    ):
        raise ValueError("Missing normalized owner decision roster")
    decisions = {row["target_id"]: row for row in raw_decisions}
    ordered = sorted(raw_decisions, key=lambda row: row["target_id"])
    if (
        len(decisions) != len(raw_decisions)
        or decisions.keys() != frozen.keys()
        or review.get("normalized_decisions_sha256") != _sha(_canonical(ordered))
    ):
        raise ValueError(
            "Normalized decision roster does not match the certified reconciliation"
        )
    return decisions


def _mapped_card(
    case: Mapping[str, object],
    cards: Mapping[str, Mapping[str, str]],
    mapped_cards: set[str],
    review: Mapping[str, object],
) -> tuple[str, Mapping[str, str]]:
    """Bind one fresh coordinator case to its frozen card and formal reviewer."""
    card_id = case.get("review_card_id")
    if not isinstance(card_id, str) or card_id in mapped_cards or card_id not in cards:
        raise ValueError("Unknown or repeated coordinator-mapped review card")
    card = cards[card_id]
    if case.get("target_id") != card["target_id"] or case.get(
        "neutral_tuple_sha256"
    ) != _sha(_canonical(_neutral(card))):
        raise ValueError("Coordinator case-to-card identity or fingerprint mismatch")
    _signed_verdicts(
        card,
        str(review["independent_reviewer"]),
        str(review["review_type"]),
        str(review["signed_at"]),
    )
    return card_id, card


def verify_signed_reconciliation(
    owner_raw: bytes,
    frozen: Mapping[str, OwnerReview],
    review: Mapping[str, object],
    artifacts: OwnerReviewArtifacts,
) -> Mapping[str, tuple[dict[str, str], str]]:
    """Account for the private case map, signed dispositions and exact normalized roster."""
    decisions = _normalized_decisions(frozen, review)
    cards = _signed_cards(artifacts)
    sources = _source_records(owner_raw)
    owners: set[str] = set()
    supplements: set[str] = set()
    mapped_cards: set[str] = set()
    signed_verdicts: dict[str, tuple[dict[str, str], str]] = {}
    for case in _case_map(artifacts.case_map):
        card_id, card = _mapped_card(case, cards, mapped_cards, review)
        target = card["target_id"]
        mapped_cards.add(card_id)
        if case.get("cohort") == "RF-003" and target in frozen and target not in owners:
            prior = frozen[target]
            if not _identity_matches(case, card, prior, sources[target]):
                raise ValueError(
                    "Coordinator map differs from immutable RF-003 identity and source record"
                )
            signed_verdicts[target] = _reconcile_decision(
                decisions[target], card, prior
            )
            owners.add(target)
        elif (
            case.get("cohort") == "RF-004"
            and target not in frozen
            and target not in supplements
            and _supplement(case, card)
        ):
            supplements.add(target)
        else:
            raise ValueError("Unexpected or repeated coordinator case or cohort")
    if mapped_cards != cards.keys() or owners != frozen.keys() or len(supplements) != 3:
        raise ValueError(
            "Incomplete owner or supplemental signed review reconciliation"
        )
    return signed_verdicts

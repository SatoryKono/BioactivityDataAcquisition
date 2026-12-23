"""Reconcile the formal signed dispositions against the exact owner roster."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, cast

from bioetl.infrastructure.adapters.iuphar.target_owner_review_authority import (
    strict_json,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_signed_cards import (
    _canonical,
    _case_map,
    _identity_matches,
    _neutral,
    _sha,
    _signed_cards,
    _signed_verdicts,
    _source_records,
    _supplement,
)

if TYPE_CHECKING:
    from bioetl.domain.normalization.target_owner_review import OwnerReview
    from bioetl.infrastructure.adapters.iuphar.target_owner_review_authority import (
        OwnerReviewArtifacts,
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

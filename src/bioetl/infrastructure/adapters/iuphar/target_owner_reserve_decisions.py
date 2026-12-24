"""Reconcile the original RF004 frozen holds to separate source-bound reserve conclusions."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from bioetl.domain.normalization.target_candidate_policy import CandidatePolicy
from bioetl.infrastructure.adapters.iuphar.target_owner_ai_authority import (
    OwnerAIReviewArtifacts,
    verify_ai_authority,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_ai_cards import (
    _evidence_rows,
    _mapped_csv,
    _primary_cards,
    _validated_case_card_id,
    _verified_assessment,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_ai_sources import (
    verified_ai_sources,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_reserve_inputs import (
    verified_reserve_native,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_review_authority import (
    strict_json,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_scope_inputs import (
    canonical_scope_digest,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_scope_sources import (
    WAVES,
    _wave_conclusions,
    obj,
    sha,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_signed_cards import (
    _case_map,
    _supplement,
)

if TYPE_CHECKING:
    from bioetl.infrastructure.adapters.iuphar.target_owner_release import (
        VerifiedOwnerRelease,
    )

_HOLD = "HOLD_FORM_SCOPE"
_TARGET = "target_id"


def _original_cards(
    base: VerifiedOwnerRelease,
    review_raw: bytes,
    artifacts: OwnerAIReviewArtifacts,
    native: Mapping[str, dict[str, object]],
) -> dict[str, dict[str, object]]:
    """Read the actual original card and mapped hold from the exact verified base release."""
    base_pins = {row.review_sha256 for row in base.authorizations.values()}
    if base_pins != {sha(review_raw)} or native.keys() & base.authorizations.keys():
        raise ValueError("RF113 reserve is not the exact original RF004 roster")
    verify_ai_authority(obj(strict_json(review_raw)), artifacts)
    cards = _primary_cards(artifacts)
    mapped = _mapped_csv(artifacts.ai_mapped_output)
    raw = _evidence_rows(artifacts.ai_card_evidence)
    evidence = _evidence_rows(artifacts.ai_mapped_evidence)
    result: dict[str, dict[str, object]] = {}
    cases: set[str] = set()
    with verified_ai_sources(artifacts) as sources:
        for case in _case_map(artifacts.case_map):
            card_id = _validated_case_card_id(case, cards, cases)
            cases.add(card_id)
            target = cards[card_id][_TARGET]
            if target not in native:
                continue
            actual = native[target]
            card = cards[card_id]
            _require_original_binding(case, card, actual)
            assessment = _verified_assessment(
                card, mapped[card_id], raw[card_id], evidence[card_id], sources
            )
            if assessment.get("scientific_disposition") != _HOLD or target in result:
                raise ValueError(
                    "RF113 reserve must preserve the frozen original form-scope HOLD"
                )
            result[target] = {
                "original_case_id": case["case_id"],
                "original_review_card_id": card_id,
                "original_ai_disposition": _HOLD,
                "original_evidence_sha256": canonical_scope_digest(evidence[card_id]),
            }
    if result.keys() != native.keys() or cases != cards.keys():
        raise ValueError("RF113 reserve original roster is incomplete")
    return result


def _require_original_binding(
    case: Mapping[str, object], card: Mapping[str, str], actual: Mapping[str, object]
) -> None:
    identity = obj(actual["canonical_identity_before"])
    if not all(
        (
            case.get("cohort") == "RF-004",
            _supplement(case, card),
            actual["original_review_card_id"] == card["review_card_id"],
            card[_TARGET] == identity[_TARGET],
            card["entity_id"] == identity["entity_id"],
            card["component_id"] == identity["component_id"],
            card["taxon"] == identity["taxon"],
            card["accession"] == identity["accession"],
            card["type"] == identity["target_type"],
            card["form_sha256"] == identity["native_form_sha256"],
            identity["descriptions"] == [card["component_description"]],
        )
    ):
        raise ValueError("RF113 reserve original card and native form changed")


@dataclass(frozen=True, slots=True)
class DerivedReserve:
    decisions: list[dict[str, object]]
    native: Mapping[str, dict[str, object]]


def derive_reserve(
    policy: CandidatePolicy,
    base: VerifiedOwnerRelease,
    review_raw: bytes,
    artifacts: OwnerAIReviewArtifacts,
    files: Mapping[str, bytes],
) -> DerivedReserve:
    """Produce the two exact new scientific decisions, with original HOLD provenance."""
    native = verified_reserve_native(files)
    original = _original_cards(base, review_raw, artifacts, native)
    revised = _wave_conclusions(files, native, "supplemental", WAVES["supplemental"])
    if revised.keys() != native.keys():
        raise ValueError("RF113 reserve lacks complete independent revised conclusions")
    rows: list[dict[str, object]] = []
    for target, actual in sorted(native.items()):
        parent, label, reason, evidence = revised[target]
        if (
            (parent, label) not in policy.vocabulary
            or label == "Multifunctional"
            or reason != actual["versioned_supplemental_disposition"]
        ):
            raise ValueError(
                "RF113 reserve has unsupported parent/subclass or authority mismatch"
            )
        rows.append(
            {
                _TARGET: target,
                "decision_id": f"RF113:reserve:v1:{target}",
                "supersedes": original[target]["original_case_id"],
                "operation": "FILL_MISSING",
                "parent": parent,
                "subclass": label,
                "independent_evidence_sha256": evidence,
                "scientific_reason": reason,
                "scope_verdict": "ELIGIBLE",
                "layers": ["target_silver"],
                "before_state_sha256": canonical_scope_digest(
                    actual["pre_owner_state"]
                ),
                "identity_sha256": canonical_scope_digest(
                    actual["canonical_identity_before"]
                ),
                **original[target],
            }
        )
    return DerivedReserve(rows, native)

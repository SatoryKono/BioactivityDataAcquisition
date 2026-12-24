"""Immutable candidate vocabulary, source pins and precedence rules."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from bioetl.domain.config.target_classification import TARGET_GOLD_PAIRS
from bioetl.domain.normalization.target_cascade_contract import (
    COMPOSITE_CASCADE_STEPS,
    STANDALONE_CASCADE_STEPS,
    STEP8_UNCHARACTERIZED,
)
from bioetl.domain.normalization.target_classification_correction_contract import (
    CANDIDATE_RULES_VERSION,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.normalization.target_subclass_reviews import (
    NUCLEAR_HORMONE,
    NUCLEAR_RECEPTOR_SUBCLASS,
    NUCLEAR_WORKING,
    confirmed_nuclear_receptor,
)

# Public SHA-256 of configs/reference/iuphar/candidate-v4/admission-v1.json.
CANDIDATE_SHA256 = "fe38e3e6e3d69d4f3d8596e19ca791170fe1a42defd609e48c945a1c81c97a9a"  # pragma: allowlist secret
OWNER_STATUS = "owner_approved"


@dataclass(frozen=True, slots=True, init=False)
class CandidatePolicy:
    """An immutable read-only view. Never rebuild votes from the current batch."""

    profile_sha256: str
    acceptance_sha256: str
    snapshot_sha256: str
    baseline_sha256: str
    vocabulary: frozenset[tuple[str, str]]
    modes: Mapping[str, str]

    def __init__(self, raw: bytes) -> None:
        data = raw.replace(b"\r\n", b"\n")
        if hashlib.sha256(data).hexdigest() != CANDIDATE_SHA256:
            raise ValueError("Target candidate admission SHA-256 mismatch")
        doc = json.loads(data)
        expected = {
            "authority": "qualification-only",
            "table_contract": "4.0.0",
            "composite_contract": TARGET_GOLD_PAIRS["4.0.0"],
            "family_catalog_sha256": EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
            "projection_version": EFFECTIVE_SUBCLASS_V4_VERSION,
            "correction_rules": CANDIDATE_RULES_VERSION,
        }
        if not expected.items() <= doc.items():
            raise ValueError("Target candidate policy version mismatch")
        source = doc["source"]
        object.__setattr__(self, "profile_sha256", source["profile_sha256"])
        object.__setattr__(self, "acceptance_sha256", source["acceptance_sha256"])
        object.__setattr__(self, "snapshot_sha256", source["snapshot_manifest_sha256"])
        object.__setattr__(
            self, "baseline_sha256", doc["inputs"]["15101/passport.json"]
        )
        labels = _owner_vocabulary(doc["owner_vocabulary"])
        object.__setattr__(self, "vocabulary", labels)
        modes = {key: value["label"] for key, value in doc["donor_modes"].items()}
        object.__setattr__(self, "modes", MappingProxyType(modes))


def _owner_vocabulary(
    values: Mapping[str, Sequence[str]],
) -> frozenset[tuple[str, str]]:
    return frozenset(
        (parent, label) for parent, labels in values.items() for label in labels
    )


type Source = Literal[
    "official", "multi_ec", "owner", "curated", "protein_class", "cascade"
]
CANDIDATE_PRIORITY = (
    "official",
    "multi_ec",
    "owner",
    "curated",
    "protein_class",
    "cascade",
)


@dataclass(frozen=True, slots=True)
class SubclassProposal:
    """A scoped, independently evaluated proposal for a single parent."""

    source: Source
    label: str
    evidence_hash: str
    verdict: Literal["APPLY", "HOLD", "REJECT"]
    step: int = 0


# Immutable Delta IDs in reports/evidence/15101/passport.json, all at version 0.
BASELINES = MappingProxyType(
    {
        "target_silver": "459c236d-0274-4fc3-9287-a092625ae9be",
        "target_gold": "c7398de6-1602-4a86-a1df-894efa019ce7",
        "composite_silver_classification_projection": "8e3edebf-c5c6-4ff8-a41e-4841002051ea",
        "composite_gold_classification_projection": "2743ffb3-0d59-4721-af06-5fa0983b787d",
    }
)


def select_working_subclass(
    policy: CandidatePolicy,
    parent: str | None,
    proposals: Iterable[SubclassProposal],
    *,
    composite: bool,
    blocked_evidence: frozenset[str] = frozenset(),
) -> tuple[str | None, str]:
    """Resolve one target after identity review without using batch statistics."""
    if not parent:
        return None, "missing_class"
    if parent not in policy.modes:
        return None, "no_parent_mode"
    items = tuple(proposals)
    blocked = blocked_evidence.union(_held_evidence(items))
    ranked = _rank_proposals(policy, parent, items, blocked, composite)
    if ranked:
        return _winner(ranked)
    # A mode cannot prove independence from a held decision.
    if blocked:
        return None, "review_required"
    return policy.modes[parent], "step_7"


type Ranked = dict[tuple[int, int], set[str]]


def _held_evidence(items: tuple[SubclassProposal, ...]) -> frozenset[str]:
    return frozenset(item.evidence_hash for item in items if item.verdict != "APPLY")


def _invalid_nuclear_spelling(row: Mapping[str, object], labels: list[object]) -> bool:
    legacy = (NUCLEAR_RECEPTOR_SUBCLASS, f"Receptor.{NUCLEAR_RECEPTOR_SUBCLASS}")
    scalar = (row.get("local_class"), row.get("target_working_subclass"))
    return any(value in legacy for value in scalar) or any(
        label in (*legacy, NUCLEAR_WORKING) for label in labels
    )


def valid_nuclear_membership(row: Mapping[str, object], labels: list[object]) -> bool:
    """Only a matched receptor supports the singular/plural V4 pair."""
    working = row.get("target_working_subclass")
    if _invalid_nuclear_spelling(row, labels):
        return False
    if NUCLEAR_HORMONE not in labels and working not in (
        NUCLEAR_HORMONE,
        NUCLEAR_WORKING,
    ):
        return True
    return (row.get("effective_class"), labels) == (
        "Receptor",
        [NUCLEAR_HORMONE],
    ) and confirmed_nuclear_receptor(row)


def _parsed_subclass_labels(row: Mapping[str, object]) -> list[object] | None:
    raw = row.get("effective_subclasses")
    labels: object = [] if raw is None else json.loads(str(raw))
    return labels if isinstance(labels, list) else None


def _variant_b_labels(row: Mapping[str, object], labels: list[object]) -> bool:
    """ADR-068 1.3.0 Variant B is the only legal Uncharacterized assignment."""
    working = row.get("target_working_subclass")
    return (
        row.get("effective_class") == "Other Protein Target"
        and working == STEP8_UNCHARACTERIZED
        and labels == [STEP8_UNCHARACTERIZED]
        and row.get("target_subclass_status") == "fallback"
    )


def _terminal_label_policy(row: Mapping[str, object], labels: list[object]) -> bool:
    if _variant_b_labels(row, labels):
        return True
    working = row.get("target_working_subclass")
    if not row.get("effective_class"):
        return (labels, working) == ([], None)
    return STEP8_UNCHARACTERIZED not in (*labels, working)


def valid_candidate_labels(row: Mapping[str, object]) -> bool:
    """Validate nuclear spelling, absent parents and excluded terminal labels."""
    labels = _parsed_subclass_labels(row)
    if labels is None or not valid_nuclear_membership(row, labels):
        return False
    return _terminal_label_policy(row, labels)


def _check_nuclear_proposal(parent: str, item: SubclassProposal) -> None:
    if item.label in (NUCLEAR_RECEPTOR_SUBCLASS, NUCLEAR_HORMONE):
        raise ValueError("Invalid nuclear working label")
    if item.label == NUCLEAR_WORKING and (parent, item.source) != (
        "Receptor",
        "official",
    ):
        raise ValueError("Nuclear membership requires official receptor evidence")


def _check_proposal(
    policy: CandidatePolicy, parent: str, item: SubclassProposal
) -> None:
    if item.label.strip() in {"", STEP8_UNCHARACTERIZED}:
        raise ValueError("Missing or terminal subclass cannot be assigned")
    _check_nuclear_proposal(parent, item)
    allowed = {
        "owner": policy.vocabulary,
        "multi_ec": frozenset({("Enzyme", "Multifunctional")}),
    }.get(item.source)
    if allowed is not None and (parent, item.label) not in allowed:
        raise ValueError(f"{item.source} label does not match the admitted parent")


def _rank_proposals(
    policy: CandidatePolicy,
    parent: str,
    items: tuple[SubclassProposal, ...],
    blocked: frozenset[str],
    composite: bool,
) -> Ranked:
    steps = COMPOSITE_CASCADE_STEPS if composite else STANDALONE_CASCADE_STEPS
    ranked: Ranked = {}
    for item in items:
        if item.evidence_hash in blocked:
            continue
        rank = _proposal_rank(item, steps)
        if rank is not None:
            _check_proposal(policy, parent, item)
            ranked.setdefault(rank, set()).add(item.label)
    return ranked


def _proposal_rank(
    item: SubclassProposal, steps: frozenset[int]
) -> tuple[int, int] | None:
    if not item.evidence_hash.strip():
        raise ValueError("Missing evidence for subclass proposal")
    rank = CANDIDATE_PRIORITY.index(item.source)
    if item.source != "cascade":
        return rank, 0
    return (rank, item.step) if item.step in steps else None


def _winner(ranked: Ranked) -> tuple[str | None, str]:
    rank, step = min(ranked)
    labels = ranked[rank, step]
    if len(labels) != 1:
        return None, "conflicting"
    return next(iter(labels)), f"step_{step}" if step else CANDIDATE_PRIORITY[rank]

"""Types, constants and authority matrix for classification corrections."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Literal

from bioetl.domain.config.target_classification import TARGET_GOLD_PAIRS
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
    EFFECTIVE_SUBCLASS_V4_VERSION,
)

Profile = Literal["L2D", "L3A"]
Operation = Literal[
    "FILL_MISSING",
    "CORRECT_PARENT",
    "CORRECT_SUBCLASS",
    "REFINE_FAMILY",
    "ANNOTATE_ROLE",
    "ANNOTATE_ACTIVITY",
    "SYNC_WORKING_SUBCLASS",
]
ReviewStatus = Literal["HOLD", "REJECT"]
Role = Literal[
    "owner",
    "scientific_reviewer",
    "independent_reviewer",
    "write_admission",
]

OPERATIONS: Final[frozenset[Operation]] = frozenset(
    {
        "FILL_MISSING",
        "CORRECT_PARENT",
        "CORRECT_SUBCLASS",
        "REFINE_FAMILY",
        "ANNOTATE_ROLE",
        "ANNOTATE_ACTIVITY",
    }
)
REVIEW_STATUSES: Final[frozenset[ReviewStatus]] = frozenset({"HOLD", "REJECT"})
PROFILES: Final[frozenset[Profile]] = frozenset({"L2D", "L3A"})
OFFICIAL_PARENT_MISMATCH: Final = "OFFICIAL_PARENT_MISMATCH"
PARENT_CHANGE_COHORT_SIZE: Final = 67
OFFICIAL_PARENT_MISMATCH_COUNT: Final = 28
# SHA-256 of the 67 parent-change candidate IDs (TC-RF-202 / #14650).
_PARENT_IDS_DIGEST = "a98316035a89501b9cc5c970030d7db7c10315986c958509540a928ea5fb86e9"  # pragma: allowlist secret
PARENT_CHANGE_IDS_SHA256: Final = _PARENT_IDS_DIGEST
RULES_VERSION: Final = "tc-rf-203-correction-1.0.0"
CANDIDATE_RULES_VERSION: Final = "tc-rf-203-correction-1.1.0"
SYNC_ROLES: Final[frozenset[Role]] = frozenset(
    {"scientific_reviewer", "independent_reviewer", "write_admission"}
)
CORRECTIONS: Final[frozenset[Operation]] = frozenset(
    {"CORRECT_PARENT", "CORRECT_SUBCLASS", "REFINE_FAMILY"}
)

# profile, operation, required roles, precondition code, refusal code
AUTHORITY_MATRIX: Final[
    tuple[tuple[Profile, Operation, frozenset[Role], str, str], ...]
] = (
    (
        "L2D",
        "FILL_MISSING",
        frozenset({"write_admission"}),
        "previous_assignment_empty",
        "REFUSE_NONEMPTY_ASSIGNMENT",
    ),
    (
        "L3A",
        "FILL_MISSING",
        frozenset({"scientific_reviewer", "write_admission"}),
        "previous_assignment_empty",
        "REFUSE_NONEMPTY_ASSIGNMENT",
    ),
    (
        "L3A",
        "CORRECT_PARENT",
        frozenset(
            {
                "owner",
                "scientific_reviewer",
                "independent_reviewer",
                "write_admission",
            }
        ),
        "exact_previous_and_compatible_subclasses",
        "REFUSE_PARENT_CORRECTION",
    ),
    (
        "L3A",
        "CORRECT_SUBCLASS",
        frozenset({"scientific_reviewer", "independent_reviewer", "write_admission"}),
        "parent_unchanged_exact_previous_subclasses",
        "REFUSE_SUBCLASS_CORRECTION",
    ),
    (
        "L3A",
        "REFINE_FAMILY",
        frozenset({"scientific_reviewer", "write_admission"}),
        "parent_unchanged",
        "REFUSE_FAMILY_REFINEMENT",
    ),
    (
        "L3A",
        "ANNOTATE_ROLE",
        frozenset({"scientific_reviewer"}),
        "annotation_only",
        "REFUSE_ROLE_ANNOTATION",
    ),
    (
        "L3A",
        "ANNOTATE_ACTIVITY",
        frozenset({"scientific_reviewer"}),
        "annotation_only",
        "REFUSE_ACTIVITY_ANNOTATION",
    ),
)


@dataclass(frozen=True, slots=True)
class CorrectionRequest:
    """Bound correction or fill proposal evaluated against the authority matrix."""

    decision_id: str
    profile: str
    operation: str
    target_id: str
    component_id: str
    taxon: str
    accession: str
    entity: str
    snapshot_version: str
    previous_class: str | None
    previous_subclasses: frozenset[str]
    proposed_class: str | None
    proposed_subclasses: frozenset[str]
    supersedes: str | None
    rules_version: str
    evidence_hash: str
    independent_conclusion: str | None
    approvals: frozenset[str]
    iuphar_class: str | None
    category: str | None = None
    review_status: str | None = None
    known_decision_ids: frozenset[str] = frozenset()
    supersession_edges: Mapping[str, str | None] | None = None
    mutate_official_fields: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class CandidateCorrection(CorrectionRequest):
    """Bind an approved candidate operation to its full component and snapshot."""

    entity_id: str
    form_sha256: str
    candidate_sha256: str
    baseline_sha256: str
    previous_working_subclass: str | None
    previous_status: str
    previous_decision_status: str


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkingSubclassSync(CandidateCorrection):
    """Additional bindings for the candidate-only L3A scalar projection."""

    proposed_working_subclass: str
    approved_label: str


@dataclass(frozen=True, slots=True)
class CorrectionVerdict:
    """Deterministic apply-or-refuse outcome for one correction request."""

    allowed: bool
    reason: str
    effect: Literal["APPLY", "REFUSE", "CONFLICT_HOLD"]


def normalize_subclasses(
    values: Sequence[str] | frozenset[str] | None,
) -> frozenset[str]:
    """Return a stable frozenset of non-empty stripped subclass labels."""
    if not values:
        return frozenset()
    return frozenset(sorted({item.strip() for item in values if item and item.strip()}))


def matrix_rows_for(
    profile: Profile,
    *,
    rules_version: str = RULES_VERSION,
) -> tuple[tuple[Operation, frozenset[Role], str, str], ...]:
    """Return the authority rows that apply to one profile."""
    if rules_version not in {RULES_VERSION, CANDIDATE_RULES_VERSION}:
        raise ValueError("Unknown correction rules version")
    matrix = AUTHORITY_MATRIX
    if rules_version == CANDIDATE_RULES_VERSION:
        matrix = (
            *matrix,
            (
                "L3A",
                "SYNC_WORKING_SUBCLASS",
                SYNC_ROLES,
                "unchanged_parent_and_singleton",
                "REFUSE_WORKING_SYNC",
            ),
        )
    return tuple(
        (operation, roles, precondition, refusal)
        for row_profile, operation, roles, precondition, refusal in matrix
        if row_profile == profile
    )


CANDIDATE_SHA256 = "fe38e3e6e3d69d4f3d8596e19ca791170fe1a42defd609e48c945a1c81c97a9a"
OWNER_STATUS = "owner_approved"
NUCLEAR_HORMONE = "Nuclear hormone receptor"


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

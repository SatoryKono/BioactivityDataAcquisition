"""Frozen types and pin constants for the 979 subclass approval registry."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Operation = Literal["FILL_MISSING"]

EXPECTED_RAW_SHA = "9090ae652c0ee8950650998779eeff53917bcafa35f12f26b73318c44952b76f"  # pragma: allowlist secret
EXPECTED_SORTED_KEYS_SHA = (
    "8fe3d0204b0f295fcd13435465ad5880"  # pragma: allowlist secret
    "7658b8b0c1a55d0317bf303d066a801b"  # pragma: allowlist secret
)
EXPECTED_PACKETS = {"RF005C_594": 594, "GPCR_42": 42, "EC_343": 343}
EXPECTED_TOTAL = 979
EXPECTED_L2C_OVERLAP = 6
ALLOWED_PARENTS = frozenset(
    {
        "Other Protein Target",
        "Enzyme",
        "Receptor",
        "Transporter",
        "Ion Channel",
    }
)
REQUIRED_FIELDS = (
    "decision_id",
    "target_id",
    "version",
    "operation",
    "proposed_label",
    "canonical_label",
    "parent",
    "target_type",
    "taxon",
    "component_id",
    "accession",
    "source_snapshot_id",
    "packet",
    "source_field",
)
PROPOSED_ONLY_PACKETS = frozenset({"RF005C_594", "GPCR_42"})
EC_SOURCE_FIELDS = frozenset({"ec_class"})


@dataclass(frozen=True)
class ReviewDecision:
    decision_id: str
    target_id: str
    version: str
    previous_class: str | None
    previous_subclasses: tuple[str, ...]
    operation: Operation
    proposed_label: str
    canonical_label: str
    parent: str
    target_type: str
    taxon: str
    component_id: str
    accession: str
    form: str | None
    source_snapshot_id: str
    supersedes: str | None
    evidence_refs: tuple[str, ...]
    evidence_sha256: tuple[str, ...]
    packet: str
    source_field: str
    author: str | None
    decided_at: str | None
    historical_label: str | None
    historical_review: str
    in_l2c: bool
    review_conflict: bool
    ec_candidate: str | None
    production_admitted: Literal[False] = False


@dataclass(frozen=True)
class RegistryManifest:
    version: str
    input_sha256: str
    sorted_keys_sha256: str
    canonical_sha256: str
    total: int
    packets: dict[str, int]
    l2c_overlap: int


@dataclass(frozen=True)
class ReviewedSubclassRegistry:
    manifest: RegistryManifest
    decisions: tuple[ReviewDecision, ...]
    status: str

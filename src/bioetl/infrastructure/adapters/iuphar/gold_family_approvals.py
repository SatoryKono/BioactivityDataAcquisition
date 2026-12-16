"""Load a frozen registry of independently reviewed Gold family decisions."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, fields
from pathlib import Path

from iuphar_target_class.gold_cohort_catalog import (
    GEF,
    GENE_FAMILIES,
    GO_FAMILIES,
    RNA_FAMILIES,
    SPECIFIC_FAMILIES,
)
from iuphar_target_class.gold_family_policy import GoldFamilyApproval
from iuphar_target_class.identifier_normalization import parse_uniprot_isoform
from iuphar_target_class.identifier_roles import GOLD_FAMILY_POLICY_VERSION
from iuphar_target_class.proteasome_candidates import PROTEASOME_CLASSES

from ._manifest import (
    checked_bytes,
    checked_document,
    object_document,
    referenced_path,
    require_sha256,
    sha256,
)

GOLD_FAMILY_ROLE = "gold_family_approvals"
GOLD_FAMILY_FILENAME = "gold-family-approvals-v3.json"
_GOLD_REGISTRIES = (GOLD_FAMILY_FILENAME, "gold-family-approvals-v3.1.json")
_RULE_CLASSES = {
    rule.rule_id: rule.proposed_class
    for rule in (*GO_FAMILIES, *SPECIFIC_FAMILIES, *GENE_FAMILIES, GEF, *RNA_FAMILIES)
}
_RULE_CLASSES.update(PROTEASOME_CLASSES)
_KEYS = {field.name for field in fields(GoldFamilyApproval)}


def _parse_approval(row: object) -> GoldFamilyApproval:
    if (
        not isinstance(row, dict)
        or set(row) != _KEYS
        or any(
            not isinstance(v, str) or not v.strip() or v != v.strip()
            for v in row.values()
        )
    ):
        raise ValueError("invalid Gold family approval fields")
    item = GoldFamilyApproval(**row)
    if (
        re.fullmatch(r"CHEMBL[1-9]\d*", item.target_id, re.ASCII) is None
        or re.fullmatch(r"[1-9]\d*", item.taxon, re.ASCII) is None
        or re.fullmatch(r"[1-9]\d*", item.component_id, re.ASCII) is None
        or not item.accession.isupper()
        or not parse_uniprot_isoform(item.accession).valid
        or _RULE_CLASSES.get(item.rule_id) != item.proposed_class
    ):
        raise ValueError("invalid Gold family approval identity or class")
    return item


def parse_approved_gold_families(
    document: Mapping[str, object],
) -> frozenset[GoldFamilyApproval]:
    """Validate the sorted target/rule registry and retain each approved identity."""
    if (
        set(document) != {"schema_version", "approved"}
        or type(document["schema_version"]) is not int
        or document["schema_version"] != 1
    ):
        raise ValueError("invalid Gold family registry envelope")
    rows = document["approved"]
    if not isinstance(rows, list):
        raise ValueError("Gold family approvals must be an ordered list")
    approved: list[GoldFamilyApproval] = []
    previous: tuple[str, str] | None = None
    for row in rows:
        item = _parse_approval(row)
        key = (item.target_id, item.rule_id)
        if previous is not None and key <= previous:
            raise ValueError(
                "Gold family approvals must have distinct sorted target/rule keys"
            )
        if approved and item.target_id == approved[-1].target_id:
            prior = approved[-1]
            if (item.taxon, item.component_id, item.accession, item.input_sha256) != (
                prior.taxon,
                prior.component_id,
                prior.accession,
                prior.input_sha256,
            ):
                raise ValueError(
                    "one approved target has conflicting source identities"
                )
        previous = key
        approved.append(item)
    return frozenset(approved)


@dataclass(frozen=True, slots=True)
class GoldFamilyRegistry:
    """Exact reviewed bytes and their external pin for a new shadow profile."""

    filename: str
    payload: bytes
    sha256: str

    def __post_init__(self) -> None:
        if self.filename not in _GOLD_REGISTRIES:
            raise ValueError("unsupported Gold family registry filename")
        if not isinstance(self.payload, bytes) or sha256(
            self.payload
        ) != require_sha256(self.sha256):
            raise ValueError("Gold family registry digest mismatch")
        parse_approved_gold_families(object_document(self.payload))


def read_gold_family_registry(
    path: Path | None, expected_sha256: str | None
) -> GoldFamilyRegistry | None:
    """Read a pinned registry without renaming it or inferring its digest."""
    if path is None and expected_sha256 is None:
        return None
    if path is None or expected_sha256 is None:
        raise ValueError("Gold family approvals require a path and SHA-256")
    if path.name not in _GOLD_REGISTRIES or ".." in path.parts:
        raise ValueError("invalid Gold family registry path")
    if path.resolve() != path.absolute() or not path.is_file():
        raise ValueError("Gold family registry must be a regular, unredirected file")
    return GoldFamilyRegistry(
        path.name, checked_bytes(path, expected_sha256), expected_sha256
    )


def validate_species_registry(
    manifest: Mapping[str, object],
    pins: Mapping[str, str],
    required: bool,
    profile: Mapping[str, object],
) -> None:
    """Bind offline species projections to the reviewed Gold registry."""
    if "species_review" not in manifest:
        return
    if manifest.get("species_registry_sha256") != pins.get(GOLD_FAMILY_ROLE):
        raise ValueError("species projection requires its pinned Gold family registry")
    if required or profile.get("acceptance") is not None:
        raise ValueError(
            "species projection is restricted to offline candidate verification"
        )


def load_gold_family_approvals(
    document: Mapping[str, object],
    root: Path,
    matching_policy: str,
) -> tuple[frozenset[GoldFamilyApproval], str, str] | None:
    """Load the v3 registry and its verified reference from the profile directory."""
    if matching_policy != GOLD_FAMILY_POLICY_VERSION:
        if GOLD_FAMILY_ROLE in document:
            raise ValueError("Gold family approvals require the Gold family policy")
        return None
    if document.get("schema_version") != 2:
        raise ValueError("Gold family policy requires profile schema 2")
    reference = document.get(GOLD_FAMILY_ROLE)
    if (
        not isinstance(reference, dict)
        or set(reference) != {"path", "sha256"}
        or reference["path"] not in _GOLD_REGISTRIES
    ):
        raise ValueError(
            "Gold family policy requires a confined relative registry reference"
        )
    path, digest = referenced_path(root, reference)
    if path != root.resolve() / reference["path"]:
        raise ValueError("Gold family registry path cannot be redirected")
    return (
        parse_approved_gold_families(checked_document(path, require_sha256(digest))),
        digest,
        path.as_uri(),
    )

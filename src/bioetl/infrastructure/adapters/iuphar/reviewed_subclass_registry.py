"""Versioned loader for 979 owner-approved subclass decisions (RF-101)."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from iuphar_target_class.primary_component import primary_component_form

from .reviewed_subclass_hashes import canonical_sha256, sorted_keys_sha256
from .reviewed_subclass_io import read_input_rows, read_manifest
from .reviewed_subclass_types import (
    EXPECTED_L2C_OVERLAP,
    EXPECTED_PACKETS,
    EXPECTED_RAW_SHA,
    EXPECTED_SORTED_KEYS_SHA,
    EXPECTED_TOTAL,
    RegistryManifest,
    ReviewDecision,
    ReviewedSubclassRegistry,
)
from .reviewed_subclass_validation import (
    validate_decision,
    validate_manifest_packets,
    validate_packet_counts,
    validate_row_count,
    validate_source_fields,
    validate_supersedes,
    validate_unique_ids,
)

__all__ = [
    "EXPECTED_L2C_OVERLAP",
    "EXPECTED_PACKETS",
    "EXPECTED_RAW_SHA",
    "EXPECTED_SORTED_KEYS_SHA",
    "EXPECTED_TOTAL",
    "RegistryManifest",
    "ReviewDecision",
    "ReviewedSubclassRegistry",
    "load_reviewed_subclass_registry",
]


def load_reviewed_subclass_registry(
    directory: Path,
    *,
    expected_manifest_sha256: str | None = None,
    source: Path | None = None,
) -> ReviewedSubclassRegistry:
    manifest = read_manifest(
        directory, expected_manifest_sha256=expected_manifest_sha256
    )
    if (
        manifest.version,
        manifest.input_sha256,
        manifest.sorted_keys_sha256,
        manifest.total,
        manifest.l2c_overlap,
    ) != (
        "1.0.0",
        EXPECTED_RAW_SHA,
        EXPECTED_SORTED_KEYS_SHA,
        EXPECTED_TOTAL,
        EXPECTED_L2C_OVERLAP,
    ):
        raise ValueError("unexpected registry manifest")
    validate_manifest_packets(manifest)
    input_path = source if source is not None else directory / "input.csv"
    if not input_path.exists():
        return ReviewedSubclassRegistry(
            manifest=manifest, decisions=(), status="BLOCKED"
        )
    decisions = _admit_decisions(input_path, manifest)
    return ReviewedSubclassRegistry(
        manifest=manifest,
        decisions=tuple(sorted(decisions, key=lambda item: item.target_id)),
        status="IMPORTED_PENDING_REVIEW",
    )


def _admit_decisions(
    input_path: Path, manifest: RegistryManifest
) -> list[ReviewDecision]:
    rows = read_input_rows(input_path, manifest)
    validate_row_count(rows, manifest.total)
    validate_manifest_packets(manifest)
    ids = [row["target_id"] for row in rows]
    validate_unique_ids(ids)
    _require_sorted_keys(ids, manifest.sorted_keys_sha256)
    decisions = [normalize_owner_row(row) for row in rows]
    if Counter(d.parent for d in decisions) != COMPOSITION:
        raise ValueError("parent composition mismatch")
    if {d.target_id for d in decisions if d.in_l2c} != L2C:
        raise ValueError("L2C membership mismatch")
    validate_packet_counts(decisions, manifest.packets)
    validate_source_fields(decisions)
    validate_supersedes(decisions)
    _require_canonical_sha(decisions, manifest.canonical_sha256)
    return decisions


def _require_sorted_keys(ids: list[str], expected: str) -> None:
    if sorted_keys_sha256(ids) != expected:
        raise ValueError("sorted keys SHA mismatch")


def _require_canonical_sha(decisions: list[ReviewDecision], expected: str) -> None:
    if canonical_sha256(decisions) != expected:
        raise ValueError("canonical registry SHA mismatch")


COMPOSITION = {
    "Other Protein Target": 501,
    "Enzyme": 367,
    "Receptor": 86,
    "Transporter": 21,
    "Ion Channel": 4,
}
L2C = frozenset(
    {
        "CHEMBL1250349",
        "CHEMBL2311237",
        "CHEMBL4105913",
        "CHEMBL4630804",
        "CHEMBL4680035",
        "CHEMBL5045",
    }
)


def normalize_owner_row(row: dict[str, str]) -> ReviewDecision:
    """Translate the original owner CSV, preserving label history and packet origin."""
    packet = row["approval_batch"]
    key = row["target_id"]
    if packet not in EXPECTED_PACKETS or row["entity_id"] != "chembl:" + key:
        raise ValueError("invalid packet or entity")
    if (row["user_approval"], row["production_admitted"], row["approval_date"]) != (
        "USER_APPROVED",
        "0",
        "2026-12-18",
    ):
        raise ValueError("invalid owner approval")
    if row["in_l2c"] not in ("0", "1") or row["review_conflict"] not in ("0", "1"):
        raise ValueError("invalid review flags")
    field = "ec_class" if packet == "EC_343" else "proposed_only"
    raw = row[field]
    canonical = (
        "G protein-coupled receptors" if packet == "GPCR_42" and raw == "GPCR" else raw
    )
    if not raw.strip() or row["approved_subclass"] != canonical:
        raise ValueError("raw label mismatch")
    if packet == "EC_343" and (row["parent"] != "Enzyme" or not row["ec_candidate"]):
        raise ValueError("missing EC evidence")
    if packet == "GPCR_42" and (row["parent"] != "Receptor" or raw != "GPCR"):
        raise ValueError("invalid GPCR alias")
    return validate_decision(
        dict(
            row,
            decision_id=f"RF101:1.0.0:{key}",
            version="1.0.0",
            operation="FILL_MISSING",
            packet=packet,
            source_field=field,
            proposed_label=raw,
            canonical_label=canonical,
            target_type="SINGLE PROTEIN",
            accession=row["uniprot_accession"],
            source_snapshot_id=EXPECTED_RAW_SHA,
            evidence_refs=f"rf005c-user-approved-979.csv#{key}",
            evidence_sha256=EXPECTED_RAW_SHA,
            author="owner",
            decided_at=row.get("approval_utc") or row["approval_date"],
        )
    )


def bind_gold(decision: ReviewDecision, row: Mapping[str, object]) -> ReviewDecision:
    """Bind only a matching v13 prior state. Never turn review into admission."""
    identity = (
        row["target_id"],
        row["entity_id"],
        row["target_type"],
        row["taxonomy_id"],
        row["primary_component_id"],
        row["effective_class"],
    )
    expected = (
        decision.target_id,
        "chembl:" + decision.target_id,
        decision.target_type,
        int(decision.taxon),
        int(decision.component_id),
        decision.parent,
    )
    if identity != expected or json.loads(str(row["component_accessions"])) != [
        decision.accession
    ]:
        raise ValueError("Gold identity mismatch")
    prior = json.loads(str(row["effective_subclasses"]))
    form = primary_component_form(row)
    if (
        not form
        or not isinstance(prior, list)
        or any(
            label
            not in {
                "Other protein targets",
                "Unresolved enzyme subclass",
                "Unresolved transporter subclass",
            }
            for label in prior
        )
    ):
        raise ValueError("Gold form or prior state mismatch")
    return replace(
        decision,
        previous_class=decision.parent,
        previous_subclasses=tuple(prior),
        form=form,
    )

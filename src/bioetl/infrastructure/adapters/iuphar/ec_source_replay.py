"""Offline EC verification against ChEMBL 37 Bronze, independent of predictions."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256

from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
from bioetl.infrastructure.adapters.iuphar._ec_source import (
    source_id,
)
from bioetl.infrastructure.adapters.iuphar.ec_projection import (
    ec_projection,
    prepare_ec_input,
)


@dataclass(frozen=True, slots=True)
class ChemblECReference:
    """One externally verified manifest entry, never taken from an output row."""

    release: str
    target_id: str
    document_sha256: str


def _read_source(document: bytes, reference: ChemblECReference) -> dict[str, object]:
    """Require one original UTF-8 JSONL record without its line terminator."""
    if (
        reference.release != "37"
        or not isinstance(document, bytes)
        or b"\n" in document
        or b"\r" in document
        or sha256(document).hexdigest() != reference.document_sha256
    ):
        raise ValueError("unverified ChEMBL source")
    raw = json.loads(document.decode("utf-8"))
    if (
        not reference.target_id
        or raw["target_chembl_id"] != reference.target_id
        or raw["target_type"] != "SINGLE PROTEIN"
    ):
        raise ValueError("unexpected target")
    (component,) = raw["target_components"]
    # Target preserves first-seen order. EC reconciliation independently sorts.
    codes = dict.fromkeys(
        item["component_synonym"].strip().replace("|", "\\|")
        for item in component["target_component_synonyms"]
        if item["syn_type"] == "EC_NUMBER"
    )
    if (
        not codes
        or "" in codes
        or not component["accession"]
        or not component["component_description"]
    ):
        raise ValueError("incomplete EC source")
    return {
        "target_id": reference.target_id,
        "taxonomy_id": raw["tax_id"],
        "target_type": raw["target_type"],
        "target_components": [component],
        "species_group_flag": raw["species_group_flag"],
        "pref_name": raw["pref_name"],
        "primary_component_id": component["component_id"],
        "component_accessions": [component["accession"]],
        "component_descriptions": [component["component_description"]],
        "target_ec_numbers": "|".join(codes),
    }


def _matches_scalar_scope(
    row: Mapping[str, object], source: Mapping[str, object]
) -> bool:
    if "target_id" not in row or "taxonomy_id" not in row:
        return False
    return all(
        source_id(row[name]) == source_id(source[key])
        for key in ("target_id", "taxonomy_id", "target_type", "primary_component_id")
        for name in (key, "chembl.target." + key)
        if name in row
    )


def _matches_component_scope(
    row: Mapping[str, object], source: Mapping[str, object]
) -> bool:
    for key in ("component_accessions", "component_descriptions"):
        for name in (key, "chembl.target." + key):
            if name in row:
                value = row[name]
                if (json.loads(value) if isinstance(value, str) else value) != source[
                    key
                ]:
                    return False
    return True


def _matches_scope(row: Mapping[str, object], source: Mapping[str, object]) -> bool:
    if not _matches_scalar_scope(row, source) or not _matches_component_scope(
        row, source
    ):
        return False
    if "uniprot_accession" in row:
        return [row["uniprot_accession"]] == source["component_accessions"]
    return "primary_component_id" in row and "component_accessions" in row


def _matches_source_projection(
    row: Mapping[str, object], expected: Mapping[str, str]
) -> bool:
    """Require the full projection built from separately pinned source bytes."""
    fields = ("ec_top_level_categories", "ec_assignment_status", "ec_evidence")
    return all(
        isinstance(row.get(key), str) and row[key] == expected.get(key)
        for key in fields
    )


def _matches_ec(
    row: Mapping[str, object],
    document: bytes,
    reference: ChemblECReference,
    *,
    historical: bool,
) -> bool:
    try:
        source = _read_source(document, reference)
        if not _matches_scope(row, source):
            return False
        if not historical:
            source["content_hash"] = reference.document_sha256
        prepared = prepare_ec_input(source, joined=False, component_identity_only=True)
        expected = ec_projection(
            prepared, allow_preliminary=True, component_identity_only=True
        )
        return _matches_source_projection(row, expected) and valid_ec_decision(row)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return False


def valid_bound_chembl_ec(
    row: Mapping[str, object], *, document: bytes, reference: ChemblECReference
) -> bool:
    """Rebuild every EC field from a pinned record. New observations require a hash."""
    return _matches_ec(row, document, reference, historical=False)


def matches_historical_005(
    row: Mapping[str, object], *, document: bytes, reference: ChemblECReference
) -> bool:
    """Audit only an authenticated 005 Gold v13 snapshot. Never use for admission."""
    return _matches_ec(row, document, reference, historical=True)

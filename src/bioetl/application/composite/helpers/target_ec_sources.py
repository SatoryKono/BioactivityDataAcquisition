"""Bound provider observations and provenance for EC features on joined targets."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Final

from bioetl.application.composite.helpers.target_classification_values import (
    first_ec,
    first_present,
    first_text,
    has_ec_tokens,
    sha256_text,
)
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_ec_tokens import raw_tokens
from bioetl.domain.types import JsonDict

UNIPROT_EC_COLUMNS: Final = (
    "uniprot.protein.protein_ec_numbers",
    "protein_ec_numbers",
)
CHEMBL_EC_COLUMNS: Final = ("chembl.target.target_ec_numbers", "target_ec_numbers")
_UNIPROT_REACTION_EC_COLUMNS: Final = (
    "uniprot.protein.reaction_ec_numbers",
    "reaction_ec_numbers",
)


def _uniprot_ec_observation(
    row: Mapping[str, object], *, include_reactions: bool
) -> tuple[str | None, object]:
    if not include_reactions:
        return first_present(row, UNIPROT_EC_COLUMNS)
    values = (
        first_ec(row, columns)
        for columns in (UNIPROT_EC_COLUMNS, _UNIPROT_REACTION_EC_COLUMNS)
    )
    observations = [(column, raw) for column, raw in values if column is not None]
    if len(observations) < 2:
        return observations[0] if observations else (None, None)
    tokens = {token for _, raw in observations for token in raw_tokens(raw)}
    return (
        "|".join(column for column, _ in observations),
        serialize_json_canonical(sorted(tokens)),
    )


def _normalize_taxon(value: object) -> str | None:
    """Normalize taxon to canonical integer string; None for missing/NaN."""
    if value is None:
        return None
    if isinstance(value, float):
        if math.isnan(value):
            return None
        if value.is_integer():
            return str(int(value))
        return str(value)
    if isinstance(value, int):
        return str(value)
    text = str(value).strip()
    if not text or text.lower() == "nan":
        return None
    try:
        parsed = float(text)
        if math.isnan(parsed):
            return None
        if parsed.is_integer():
            return str(int(parsed))
        return text
    except ValueError:
        return text


def _matching_taxon(target_taxon: object, protein_taxon: object) -> bool:
    """Reject a known UniProt taxon that cannot be bound to the target taxon.

    Equivalent integral taxons (9606, 9606.0, "9606", "9606.0") match;
    a truly different taxon (9606 vs 9607) and a missing target with a
    known protein taxon are rejected. NaN/None protein taxon is treated
    as unknown and passes.
    """
    protein_norm = _normalize_taxon(protein_taxon)
    if protein_norm is None:
        return True
    target_norm = _normalize_taxon(target_taxon)
    return target_norm is not None and target_norm == protein_norm


def bound_ec_sources(
    row: Mapping[str, object],
    hashes: Mapping[tuple[str, str], str],
    target_id: str | None,
    accession: str | None,
    *,
    include_reactions: bool = False,
) -> JsonDict:
    """Capture both EC source values and their join-specific identity evidence."""
    chembl_column, chembl_value = first_present(row, CHEMBL_EC_COLUMNS)
    uniprot_column, uniprot_value = _uniprot_ec_observation(
        row, include_reactions=include_reactions
    )
    protein = first_text(row, ("uniprot.protein.accession",))[1]
    linked = first_text(row, ("uniprot.idmapping.uniprot_accession",))[1]
    target_taxon = first_present(row, ("chembl.target.taxonomy_id", "taxonomy_id"))[1]
    protein_taxon = row.get("uniprot.protein.taxonomy_id")
    matching_taxon = _matching_taxon(target_taxon, protein_taxon)
    single_protein = (
        first_text(row, ("chembl.target.target_type", "target_type"))[1]
        == "SINGLE PROTEIN"
    )
    component_id = first_present(
        row, ("chembl.target.primary_component_id", "primary_component_id")
    )[1]
    return {
        "chembl": {
            "target_id": target_id,
            "taxonomy_id": target_taxon,
            "primary_component_id": component_id,
            "column": chembl_column,
            "raw": chembl_value,
            "source_hash": hashes.get(("chembl_target", target_id or ""))
            or sha256_text(row.get("chembl.target.content_hash")),
            "bound": bool(target_id and single_protein),
        },
        "uniprot": {
            "target_id": target_id,
            "column": uniprot_column,
            "raw": uniprot_value,
            "accession": protein,
            "taxonomy_id": protein_taxon,
            "primary_component_id": component_id,
            "source_hash": hashes.get(("uniprot_protein", protein or ""))
            or sha256_text(row.get("uniprot.protein.content_hash")),
            "bound": bool(
                single_protein
                and matching_taxon
                and protein
                and protein == linked == accession
            ),
        },
    }


def ec_origins(
    origins: tuple[dict[str, object], ...], ec_sources: JsonDict
) -> tuple[dict[str, object], ...]:
    """Record both EC origins alongside the unchanged non-EC feature origins."""
    observed = tuple(
        feature_origin(
            "ec",
            present=has_ec_tokens(source["raw"]),
            column=source["column"],
            pipeline=pipeline,
            source_hash=source["source_hash"],
            status="source_observed" if source["bound"] else "unbound_source",
        )
        for name, pipeline in (
            ("chembl", "chembl_target"),
            ("uniprot", "uniprot_protein"),
        )
        for source in (ec_sources[name],)
    )
    return (
        *observed,
        *(origin for origin in origins if origin["feature_id"] != "ec"),
    )


def feature_origin(
    feature_id: str,
    *,
    present: bool,
    column: str | None,
    pipeline: str,
    source_hash: str | None,
    status: str | None = None,
) -> dict[str, object]:
    """Describe a feature and attach its source column and hash when available."""
    origin: dict[str, object] = {
        "feature_id": feature_id,
        "present": present,
        "source_pipeline": pipeline,
        "status": status or ("present" if present else "absent"),
    }
    if column is not None and present:
        origin["qualified_column"] = column
    if present and source_hash is not None:
        origin["source_content_hash"] = source_hash
    return origin


def retain_target_ec_scope(
    row: Mapping[str, object],
    business: JsonDict,
    fields: tuple[str, ...],
    policy: str | None,
) -> None:
    """Keep the seed-owned component and any declared provider revisions."""
    if (
        "ec_assignment_status" in fields
        or policy == "hgnc-uniprot-reviewed-target-class-v3"
    ):
        for field in ("target_components", "primary_component_id"):
            qualified = f"chembl.target.{field}"
            value = row[qualified] if qualified in row else row.get(field)
            if value is not None:
                business[field] = value
    if "enzyme_subclass_projection_version" in fields:
        _retain_review_source_versions(row, business)


def _retain_review_source_versions(
    row: Mapping[str, object], business: JsonDict
) -> None:
    """Preserve explicit provider revisions for the reviewed protein form gate."""
    for key, qualified_columns in (
        ("chembl_release", ("chembl.target.chembl_release", "chembl_release")),
        (
            "uniprot_entry_version",
            ("uniprot.protein.entry_version", "uniprot.protein.uniprot_entry_version"),
        ),
    ):
        versions = {
            str(row[column])
            for column in qualified_columns
            if row.get(column) is not None
        }
        if versions:
            business[key] = (
                next(iter(versions)) if len(versions) == 1 else "conflicting_revisions"
            )

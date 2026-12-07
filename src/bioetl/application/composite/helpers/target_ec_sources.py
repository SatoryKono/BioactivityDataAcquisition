"""Bound provider observations and provenance for EC features on joined targets."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from bioetl.application.composite.helpers.target_classification_values import (
    first_present,
    first_text,
    has_ec_tokens,
    sha256_text,
)
from bioetl.domain.types import JsonDict

UNIPROT_EC_COLUMNS: Final = (
    "uniprot.protein.protein_ec_numbers",
    "protein_ec_numbers",
)
CHEMBL_EC_COLUMNS: Final = ("chembl.target.target_ec_numbers", "target_ec_numbers")


def _matching_taxon(target_taxon: object, protein_taxon: object) -> bool:
    """Reject a known UniProt taxon that cannot be bound to the target taxon."""
    return protein_taxon is None or (
        target_taxon is not None and str(protein_taxon) == str(target_taxon)
    )


def bound_ec_sources(
    row: Mapping[str, object],
    hashes: Mapping[tuple[str, str], str],
    target_id: str | None,
    accession: str | None,
) -> JsonDict:
    """Capture both EC source values and their join-specific identity evidence."""
    chembl_column, chembl_value = first_present(row, CHEMBL_EC_COLUMNS)
    uniprot_column, uniprot_value = first_present(row, UNIPROT_EC_COLUMNS)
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

"""V40-only joined features, bound to the actual joined source and release."""

from __future__ import annotations

from collections.abc import Mapping

import polars as pl

from bioetl.application.composite.helpers.target_classification_values import text_value
from bioetl.domain.normalization.reference_ids import normalize_target_taxon_id
from bioetl.domain.normalization.target_reviewed_accession_alias import (
    reviewed_alias_joined_fields,
)
from bioetl.domain.types import JsonDict

_PROJECTION_PREFIX = "chembl.target_protein_classification"
_PROJECTION_LEVELS = (1, 2, 3, 4, 5)
_PROJECTION_PARTS = ("id", "name", "desc")


def _column_lookup(df: pl.DataFrame) -> dict[str, str]:
    return {name.lower(): name for name in df.columns}


def materialize_protein_class_projection(df: pl.DataFrame) -> pl.DataFrame:
    """Copy L1–L5 Composite aliases before classification without dropping sources."""
    columns = _column_lookup(df)
    updates: list[pl.Expr] = []
    payload = "protein_classifications"
    if payload not in df.columns:
        source = columns.get(f"{_PROJECTION_PREFIX}.{payload}")
        if source is not None:
            updates.append(pl.col(source).alias(payload))
    for level in _PROJECTION_LEVELS:
        for part in _PROJECTION_PARTS:
            target = f"target_protein_class_{part}_L{level}"
            if target in df.columns:
                continue
            source = next(
                (
                    columns[name]
                    for name in (
                        f"{_PROJECTION_PREFIX}.target_protein_class_{part}_L{level}",
                        f"{_PROJECTION_PREFIX}.target_protein_class_{part}_l{level}",
                    )
                    if name in columns
                ),
                None,
            )
            if source is not None:
                updates.append(pl.col(source).alias(target))
    return df.with_columns(updates) if updates else df


def protein_class_relations(
    frames: Mapping[str, pl.DataFrame] | None,
) -> dict[str, list[dict[str, object]]]:
    """Keep release and component-level lineage from the original relation rows."""
    frame = (frames or {}).get("chembl_target_protein_classification")
    result: dict[str, list[dict[str, object]]] = {}
    if frame is None or "target_id" not in frame.columns:
        return result
    keys = (
        "chembl_release",
        "component_id",
        "classification_status",
        "leaf_id",
        *(f"l{level}_{field}" for level in range(1, 6) for field in ("id", "name")),
    )
    for row in frame.iter_rows(named=True):
        target = text_value(row.get("target_id"))
        if target is not None:
            result.setdefault(target, []).append({key: row.get(key) for key in keys})
    return result


def retain_candidate_features(
    row: Mapping[str, object],
    business: JsonDict,
    hashes: Mapping[tuple[str, str], str],
    relations: Mapping[str, list[dict[str, object]]],
) -> None:
    """Retain source-bound standalone, ChEMBL relation and joined UniProt inputs."""
    for field in (
        "target_component_synonyms",
        "target_xref_go_function",
        "component_descriptions",
        "target_ec_numbers",
    ):
        qualified = f"chembl.target.{field}"
        value = row.get(qualified) if qualified in row else row.get(field)
        if value is not None:
            business[field] = value
    _retain_reviewed_alias(row, business)
    _retain_protein_classifications(business, hashes, relations)
    accession = text_value(row.get("uniprot.protein.accession"))
    mapped = text_value(row.get("uniprot.idmapping.uniprot_accession"))
    taxon = normalize_target_taxon_id(row.get("uniprot.protein.taxonomy_id"))
    if accession is None or accession != mapped or taxon is None:
        return
    digest = hashes.get(("uniprot_protein", accession))
    if digest is None:
        return
    business["candidate_joined_protein"] = {
        "accession": accession,
        "taxonomy_id": taxon,
        "source_hash": digest,
        **{
            field: row.get(f"uniprot.protein.{field}")
            for field in (
                "protein_ec_numbers",
                "go_terms",
                "similarity_comment",
                "keywords",
                "interpro_xrefs",
                "pfam_xrefs",
            )
        },
    }


def _retain_reviewed_alias(row: Mapping[str, object], business: JsonDict) -> None:
    """Keep actual joined identity witnesses for the precise reviewed alias."""
    for field in reviewed_alias_joined_fields(business.get("target_id")):
        if row.get(field) is not None:
            business[field] = row[field]


def _retain_protein_classifications(
    business: JsonDict,
    hashes: Mapping[tuple[str, str], str],
    relations: Mapping[str, list[dict[str, object]]],
) -> None:
    """Bind complete, release-matched ChEMBL relation rows to their source digest."""
    target = text_value(business.get("target_id"))
    if target is not None:
        evidence = relations.get(target, [])
        digest = hashes.get(("chembl_target_protein_classification", target))
        if (
            evidence
            and digest
            and all(r.get("chembl_release") == "ChEMBL_37" for r in evidence)
        ):
            business["candidate_protein_classifications"] = {
                "release": "ChEMBL_37",
                "target_id": target,
                "source_hash": digest,
                "classifications": sorted(
                    evidence,
                    key=lambda r: (str(r.get("component_id")), str(r.get("leaf_id"))),
                ),
            }

"""Происхождение данных и полнота Protein на границе Composite Target Silver."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Mapping
from itertools import batched

import polars as pl

from bioetl.domain.composite.result import DependencyResult, DependencyStatus
from bioetl.domain.composite.target_classification_hash import TARGET_ID_COLUMNS
from bioetl.domain.normalization.reference_ids import agreed_target_id
from bioetl.domain.ports import LoggerPort


def materialize_v40_composite_lineage(df: pl.DataFrame) -> pl.DataFrame:
    """Fill nullable composite lineage anchors from the qualified join columns.

    Silver schema materialization inserts missing nullable anchors as null.
    The sealed owner projection still binds the qualified seed and mapping
    values, so those anchors must be copied before the post-materialize hash
    check.
    """
    updates: list[pl.Expr] = []
    taxonomy = "chembl.target.taxonomy_id"
    if taxonomy in df.columns:
        source = pl.col(taxonomy)
        if "taxonomy_id" in df.columns:
            updates.append(
                pl.when(pl.col("taxonomy_id").is_null())
                .then(source)
                .otherwise(pl.col("taxonomy_id"))
                .alias("taxonomy_id")
            )
        else:
            updates.append(source.alias("taxonomy_id"))
    accession: pl.Expr | None = None
    for name in (
        "uniprot.idmapping.uniprot_accession",
        "uniprot.protein.accession",
    ):
        if name not in df.columns:
            continue
        column = pl.col(name)
        accession = column if accession is None else pl.coalesce(accession, column)
    if accession is not None:
        if "uniprot_accession" in df.columns:
            updates.append(
                pl.when(pl.col("uniprot_accession").is_null())
                .then(accession)
                .otherwise(pl.col("uniprot_accession"))
                .alias("uniprot_accession")
            )
        else:
            updates.append(accession.alias("uniprot_accession"))
    if not updates:
        return df
    return df.with_columns(updates)


_MAPPING = "uniprot_idmapping"
_PROTEIN = "uniprot_protein"
_MAPPING_FIELDS = ("mapping_status", "uniprot_accession")
# Четыре группы UniProt из target.yaml и допустимый нулевой счётчик Silver.
PROTEIN_FIELDS = (
    "function_comment",
    "catalytic_activity",
    "activity_regulation",
    "pathway",
    "subcellular_location",
    "tissue_specificity",
    "subunit",
    "disease_involvement",
    "drugbank_ids",
    "guidetopharmacology_ids",
    "chembl_ids",
    "go_terms",
    "pdb_xrefs",
    "interpro_xrefs",
    "pfam_xrefs",
    "reactome_xrefs",
    "keywords",
    "protein_name",
    "gene_primary",
    "protein_existence",
    "annotation_score",
    "reviewed",
    "sequence_length",
    "sequence_mass",
    "publication_count",
)
_JOIN_MAPPING = tuple(f"uniprot.idmapping.{name}" for name in _MAPPING_FIELDS)
_JOIN_VALUES = tuple(f"uniprot.protein.{name}" for name in PROTEIN_FIELDS)
_CATEGORIES = (
    "found_values",
    "found_no_record",
    "found_all_null",
    "not_found",
    "multiple",
    "error",
    "unknown",
)
type _Index = dict[str, set[tuple[object, ...]]]


def _index(
    frame: pl.DataFrame, keys: tuple[str, ...], fields: tuple[str, ...]
) -> _Index:
    """Схлопнуть точные повторы, оставив противоречия для UNKNOWN."""
    index: _Index = defaultdict(set)
    available = [key for key in keys if key in frame.columns]
    if not available:
        return {}
    for row in frame.select(*available, *fields).iter_rows(named=True):
        key = agreed_target_id(row) if keys == TARGET_ID_COLUMNS else row[available[0]]
        if not isinstance(key, str) or not key.strip():
            raise ValueError("invalid_identity")
        index[key].add(tuple(row[name] for name in fields))
    return dict(index)


def _fingerprint(index: _Index) -> str:
    """Версия проекции без зависимости от порядка строк."""
    digest = hashlib.sha256()
    for key, records in sorted(index.items()):
        for record in sorted(json.dumps(row, ensure_ascii=False) for row in records):
            digest.update(json.dumps([key, record]).encode())
    return digest.hexdigest()


def _category(
    records: set[tuple[object, ...]],
    mapping: set[tuple[object, ...]],
    proteins: _Index,
) -> str:
    """Сопоставить полную проекцию, включая отсутствующие значения."""
    if len(records) != 1 or len(mapping) != 1:
        return "unknown"
    row = next(iter(records))
    status, accession = next(iter(mapping))
    if row[:2] != (status, accession):
        return "unknown"
    if status in ("multiple", "error", "not_found"):
        return str(status)
    if status != "found" or not isinstance(accession, str) or not accession.strip():
        return "unknown"
    values = row[2:]
    populated = any(value is not None for value in values)
    matches = proteins.get(accession)
    if matches is None:
        return "unknown" if populated else "found_no_record"
    if matches != {values}:
        return "unknown"
    return "found_values" if populated else "found_all_null"


def _source_index(
    frames: Mapping[str, pl.DataFrame],
    pipeline: str,
    key: str,
    fields: tuple[str, ...],
    scope: list[str],
) -> _Index:
    frame = frames.get(pipeline)
    if frame is None or not {key, *fields}.issubset(frame.columns):
        raise ValueError(f"missing_input:{pipeline}")
    selected = frame.filter(pl.col(key).is_in(scope))
    return _index(selected, (key,), fields)


def _measure(
    silver: pl.DataFrame,
    frames: Mapping[str, pl.DataFrame],
    statuses: dict[str, str],
    facts: dict[str, object],
) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {name: [] for name in _CATEGORIES}
    scope = sorted(_index(silver, TARGET_ID_COLUMNS, ()))
    if not scope:
        raise ValueError("missing_scope")
    facts.update(
        scope_ids=len(scope),
        scope_sha256=hashlib.sha256(json.dumps(scope).encode()).hexdigest(),
    )
    groups["unknown"] = scope
    if any(status != DependencyStatus.SUCCESS.value for status in statuses.values()):
        facts["reason"] = "dependency_incomplete"
        return groups
    fields = (*_JOIN_MAPPING, *_JOIN_VALUES)
    if not set(fields).issubset(silver.columns):
        facts["reason"] = "missing_silver_columns"
        return groups
    try:
        mappings = _source_index(frames, _MAPPING, "target_id", _MAPPING_FIELDS, scope)
        accessions = sorted(
            {
                accession
                for rows in mappings.values()
                for _, accession in rows
                if isinstance(accession, str)
            }
        )
        proteins = _source_index(
            frames, _PROTEIN, "accession", PROTEIN_FIELDS, accessions
        )
        merged = _index(silver, TARGET_ID_COLUMNS, fields)
        facts["projection_sha256"] = {
            _MAPPING: _fingerprint(mappings),
            _PROTEIN: _fingerprint(proteins),
            "composite_target": _fingerprint(merged),
        }
    except (ValueError, TypeError, pl.exceptions.PolarsError) as exc:
        facts["reason"] = (
            str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        )
        return groups
    groups["unknown"] = []
    for key in scope:
        category = _category(merged[key], mappings.get(key, set()), proteins)
        groups[category].append(key)
    return groups


def log_target_protein_coverage(
    logger: LoggerPort,
    silver: pl.DataFrame,
    run_id: str,
    frames: Mapping[str, pl.DataFrame] | None,
    results: Mapping[str, DependencyResult] | None,
) -> None:
    """Публиковать наблюдение отдельно от DQ и статуса записи Silver."""
    statuses = {
        name: result.status.value
        if (result := (results or {}).get(name)) and result.pipeline_name == name
        else "missing"
        for name in (_MAPPING, _PROTEIN)
    }
    identity = {"pipeline": "composite_target", "run_id": run_id, "stage": "post_join"}
    facts: dict[str, object] = {
        "version": "protein_coverage_v1",
        "layer": "silver",
        "gold": "N/A",
        "dependencies": statuses,
        "fields": PROTEIN_FIELDS,
        "state": "UNKNOWN",
        "scope_ids": None,
        "counts": None,
        "numerator": None,
        "denominator": None,
    }
    try:
        groups = _measure(silver, frames or {}, statuses, facts)
    except (ValueError, TypeError, pl.exceptions.PolarsError) as exc:
        facts["reason"] = (
            str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        )
    else:
        counts = {name: len(ids) for name, ids in groups.items()}
        facts["counts"] = counts
        if not counts["unknown"] and not counts["error"]:
            found = sum(
                count for name, count in counts.items() if name.startswith("found_")
            )
            facts.update(
                state="MEASURED" if found else "N/A",
                numerator=counts["found_values"],
                denominator=found,
            )
        for category, ids in groups.items():
            for batch in batched(ids, 100):
                logger.debug(
                    "target_protein_coverage_ids",
                    **identity,
                    scope_sha256=facts["scope_sha256"],
                    category=category,
                    target_ids=batch,
                )
    logger.info("target_protein_coverage", **identity, **facts)

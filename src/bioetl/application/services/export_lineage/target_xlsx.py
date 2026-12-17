"""ChEMBL target workbook projection and current Gold row selection."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from bioetl.application.services.export_lineage.export_models import (
    ExportOptions,
    _SelectableTable,
)

# Stable workbook order for both ChEMBL target layers.
COMPACT_TARGET_COLUMNS = (
    "target_id",
    "entity_id",
    "pref_name",
    "target_type",
    "organism",
    "taxonomy_id",
    "organism_class",
    "species_group_flag",
    "primary_component_id",
    "component_ids",
    "component_accessions",
    "target_gene_synonyms",
    "target_ec_numbers",
    "ec_assignment_status",
    "effective_class",
    "effective_source",
    "decision_status",
    "conflict_codes",
    "iuphar_target_id",
    "iuphar_match_status",
    "iuphar_annotation_status",
    "iuphar_source_completeness",
    "iuphar_class",
    "local_class",
    "local_status",
    "effective_subclasses",
    "target_working_subclass",
    "target_subgroup",
    "target_subclass_status",
    "target_class_profile_sha256",
)


def export_projection(
    options: ExportOptions, table_name: str, layer: str
) -> tuple[list[str] | None, int | None]:
    """Push column selection down to the reader, deferring Gold limits."""
    profile = options.target_xlsx_profile
    if profile is None:
        return options.columns, options.limit
    if table_name != "chembl.target" or options.format != "xlsx":
        raise ValueError("Target profiles require chembl.target in XLSX format")
    if options.columns is not None:
        raise ValueError("A target profile cannot be combined with custom columns")
    if profile == "full":
        return None, options.limit
    if profile != "compact":
        raise ValueError("Unknown target XLSX profile")
    if layer == "gold":
        return [*COMPACT_TARGET_COLUMNS, "_is_current"], None
    return list(COMPACT_TARGET_COLUMNS), options.limit


@runtime_checkable
class _GoldTable(_SelectableTable, Protocol):
    def column(self, name: str) -> object: ...

    def filter(self, mask: object) -> _GoldTable: ...

    def slice(self, offset: int, length: int) -> _GoldTable: ...


def current_gold_rows(table: _SelectableTable, limit: int | None) -> _SelectableTable:
    """Select live rows in the same Delta read, before applying the row limit."""
    if not isinstance(table, _GoldTable):
        raise TypeError("Compact Gold export requires a filterable table")
    current = table.filter(table.column("_is_current"))
    if limit is not None:
        current = current.slice(0, limit)
    return current.select(list(COMPACT_TARGET_COLUMNS))

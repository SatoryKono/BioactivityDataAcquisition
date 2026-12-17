"""Data models, audit identity, and snapshot provenance helpers for exports."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from bioetl.domain.types import JsonDict

ExportFormat = Literal["csv", "xlsx", "tsv"]
TargetXlsxProfile = Literal["compact", "full"]
ExportRole = Literal["viewer", "investigator", "exporter", "admin"]
ExportRedactionProfile = Literal["default", "none"]
TableVersionProvenanceStatus = Literal[
    "verified",
    "unversioned_legacy_reader",
]
TargetClassProfileProvenanceStatus = Literal[
    "verified",
    "column_not_present",
    "empty_snapshot",
    "partial_or_null",
    "ambiguous_multiple_values",
    "invalid_sha256",
    "not_collected",
]

_TABLE_VERSION_METADATA_KEY = b"bioetl.table_version"
_SCHEMA_VERSION_METADATA_KEY = b"bioetl.schema_version"
_TARGET_CLASS_PROFILE_COLUMN = "target_class_profile_sha256"
_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")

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


class _SchemaField(Protocol):
    @property
    def name(self) -> str: ...


class _ExportSchema(Protocol):
    def __iter__(self) -> Iterator[_SchemaField]: ...


@runtime_checkable
class _SelectableTable(Protocol):
    """Minimal table surface needed by export redaction helpers."""

    @property
    def schema(self) -> _ExportSchema: ...

    @property
    def num_rows(self) -> int: ...

    def select(self, columns: list[str]) -> _SelectableTable: ...


@dataclass(frozen=True, slots=True)
class ColumnInfo:
    """Information about a table column."""

    name: str
    type: str
    nullable: bool


@dataclass(frozen=True, slots=True)
class TablePreview:
    """Preview of a Delta table for display."""

    table_name: str
    layer: str
    row_count: int
    columns: tuple[ColumnInfo, ...]
    sample_rows: tuple[
        JsonDict, ...  # Any: port contract allows heterogeneous record values
    ]  # Any: port contract allows heterogeneous record values


@dataclass(frozen=True, slots=True)
class TableInfo:
    """Information about a discovered table."""

    name: str
    layer: str
    path: Path


@dataclass(frozen=True, slots=True)
class ExportOptions:
    """Options for export operation."""

    format: ExportFormat = "csv"
    output_path: Path | None = None
    limit: int | None = None
    columns: list[str] | None = None
    table_version: int | None = None
    include_manifests: bool = True
    manifest_strict: bool = False
    manifest_generated_at: str | None = None
    # Deterministic by default: identity-bearing timestamps must be supplied
    # explicitly or via injected ClockPort under an opt-in flag.
    allow_nondeterministic_manifest_timestamp: bool = False
    run_ids: tuple[str, ...] = ()
    code_revision: str | None = None
    requester: str | None = None
    role: ExportRole = "viewer"
    filters_hash: str | None = None
    expires_at: str | None = None
    redaction_profile: ExportRedactionProfile = "default"
    target_xlsx_profile: TargetXlsxProfile | None = None

    def export_projection(
        self, table_name: str, layer: str
    ) -> tuple[list[str] | None, int | None]:
        """Push column selection down to the reader, deferring Gold limits."""
        profile = self.target_xlsx_profile
        if profile is None:
            return self.columns, self.limit
        if table_name != "chembl.target" or self.format != "xlsx":
            raise ValueError("Target profiles require chembl.target in XLSX format")
        if self.columns is not None:
            raise ValueError("A target profile cannot be combined with custom columns")
        if profile == "full":
            return None, self.limit
        if profile != "compact":
            raise ValueError("Unknown target XLSX profile")
        if layer == "gold":
            return [*COMPACT_TARGET_COLUMNS, "_is_current"], None
        return list(COMPACT_TARGET_COLUMNS), self.limit


@dataclass(frozen=True, slots=True)
class ExportSnapshotInfo:
    """Confirmed snapshot metadata extracted once from a read export table."""

    requested_table_version: int | None = None
    table_version: int | None = None
    table_version_status: TableVersionProvenanceStatus = "unversioned_legacy_reader"
    schema_version: str = "not_collected"
    target_class_profile_sha256: str | None = None
    target_class_profile_sha256_status: TargetClassProfileProvenanceStatus = (
        "not_collected"
    )


@dataclass(frozen=True, slots=True)
class ExportResult:
    """Result of an export operation."""

    table_name: str
    layer: str
    format: ExportFormat
    output_path: Path | None
    row_count: int
    error: str | None = None
    manifest_paths: tuple[Path, ...] = ()
    audit_ref: str | None = None
    checksum_manifest_path: Path | None = None
    expires_at: str | None = None
    redaction_profile: ExportRedactionProfile | None = None
    redacted_columns: tuple[str, ...] = ()

    @property
    def success(self) -> bool:
        """Check whether export succeeded."""
        return self.error is None


def build_audit_ref(
    *,
    table_name: str,
    layer: str,
    options: ExportOptions,
    row_count: int,
    output_columns: tuple[str, ...],
    redacted_columns: tuple[str, ...],
    resolved_table_version: int | None = None,
) -> str:
    """Return a stable audit reference without writing from application code."""
    payload = build_audit_ref_payload(
        table_name=table_name,
        layer=layer,
        options=options,
        row_count=row_count,
        output_columns=output_columns,
        redacted_columns=redacted_columns,
        resolved_table_version=resolved_table_version,
    )
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    return f"export-audit:{digest[:24]}"


def build_audit_ref_payload(
    *,
    table_name: str,
    layer: str,
    options: ExportOptions,
    row_count: int,
    output_columns: tuple[str, ...],
    redacted_columns: tuple[str, ...],
    resolved_table_version: int | None = None,
) -> dict[str, object]:
    """Build canonical audit identity material for one export."""
    payload: dict[str, object] = {
        "table_name": table_name,
        "layer": layer,
        "format": options.format,
        "row_count": row_count,
        "columns": output_columns,
        "redacted_columns": redacted_columns,
        "requester": options.requester,
        "role": options.role,
        "filters_hash": options.filters_hash,
        "expires_at": options.expires_at,
        "redaction_profile": options.redaction_profile,
        "run_ids": options.run_ids,
        "code_revision": options.code_revision,
    }
    if options.target_xlsx_profile is not None:
        payload["target_xlsx_profile"] = options.target_xlsx_profile
    if options.table_version is not None:
        if (
            resolved_table_version is not None
            and resolved_table_version != options.table_version
        ):
            raise ValueError(
                "Resolved Delta table version does not match requested table_version"
            )
        payload["table_version"] = options.table_version
    elif resolved_table_version is not None:
        if resolved_table_version < 0:
            raise ValueError("Resolved Delta table version must be non-negative")
        payload["audit_ref_payload_version"] = 2
        payload["resolved_table_version"] = resolved_table_version
    return payload


def _read_schema_metadata(table: object) -> dict[object, object]:
    """Return Arrow-style schema metadata mapping when present."""
    schema = getattr(table, "schema", None)
    raw_metadata = getattr(schema, "metadata", None)
    if raw_metadata is None:
        return {}
    if not isinstance(raw_metadata, dict):
        raise ValueError("Delta reader returned malformed schema metadata")
    return raw_metadata


def _parse_canonical_table_version(raw_version: object) -> int:
    """Parse canonical non-negative ASCII Delta table version bytes."""
    if (
        not isinstance(raw_version, bytes)
        or not raw_version.isascii()
        or not raw_version.isdigit()
    ):
        raise ValueError(
            "Delta reader returned malformed bioetl.table_version metadata"
        )
    parsed = int(raw_version.decode("ascii"))
    if str(parsed).encode("ascii") != raw_version:
        raise ValueError(
            "Delta reader returned non-canonical bioetl.table_version metadata"
        )
    return parsed


def _confirmed_table_version(
    metadata: dict[object, object],
    *,
    requested_version: int | None = None,
) -> int | None:
    """Extract and validate the Delta snapshot version confirmed by the reader."""
    if requested_version is not None:
        if requested_version < 0:
            raise ValueError("Requested Delta table version must be non-negative")
        expected = str(requested_version).encode("ascii")
        if metadata.get(_TABLE_VERSION_METADATA_KEY) != expected:
            raise ValueError("Delta reader did not confirm the requested table version")
        return requested_version
    if _TABLE_VERSION_METADATA_KEY not in metadata:
        return None
    return _parse_canonical_table_version(metadata[_TABLE_VERSION_METADATA_KEY])


def _extract_snapshot_schema_version(metadata: dict[object, object]) -> str:
    """Extract snapshot-proven schema_version when stamped in Arrow metadata."""
    if _SCHEMA_VERSION_METADATA_KEY not in metadata:
        return "not_collected"
    raw_value = metadata[_SCHEMA_VERSION_METADATA_KEY]
    if not isinstance(raw_value, bytes):
        raise ValueError(
            "Delta reader returned malformed bioetl.schema_version metadata"
        )
    try:
        decoded = raw_value.decode("utf-8").strip()
    except UnicodeDecodeError as exc:
        raise ValueError(
            "Delta reader returned non-UTF-8 bioetl.schema_version metadata"
        ) from exc
    if not decoded or decoded == "not_collected":
        return "not_collected"
    return decoded


def _is_missing_profile_value(value: object) -> bool:
    """Return whether a snapshot profile digest cell is null or blank."""
    return value is None or (isinstance(value, str) and not value.strip())


def _is_valid_sha256_text(value: object) -> bool:
    """Return whether a cell contains a 64-hex SHA-256 digest."""
    return isinstance(value, str) and _SHA256_HEX_RE.fullmatch(value) is not None


def _classify_profile_sha256_values(
    values: list[object],
) -> tuple[str | None, TargetClassProfileProvenanceStatus]:
    """Validate that every row in a non-empty snapshot shares one SHA-256 digest."""
    if not values:
        return None, "empty_snapshot"
    if any(_is_missing_profile_value(value) for value in values):
        return None, "partial_or_null"
    if not all(_is_valid_sha256_text(value) for value in values):
        return None, "invalid_sha256"
    distinct_values = {str(value) for value in values}
    if len(distinct_values) != 1:
        return None, "ambiguous_multiple_values"
    return next(iter(distinct_values)), "verified"


def _extract_snapshot_profile_sha256(
    table: object,
) -> tuple[str | None, TargetClassProfileProvenanceStatus]:
    """Extract target_class_profile_sha256 only when proven across the read table."""
    schema = getattr(table, "schema", None)
    if schema is None:
        return None, "not_collected"
    column_names = tuple(getattr(field, "name", "") for field in schema)
    if _TARGET_CLASS_PROFILE_COLUMN not in column_names:
        return None, "column_not_present"
    column_getter = getattr(table, "column", None)
    if not callable(column_getter):
        return None, "not_collected"
    if getattr(table, "num_rows", 0) == 0:
        return None, "empty_snapshot"
    column_obj = column_getter(_TARGET_CLASS_PROFILE_COLUMN)
    to_pylist = getattr(column_obj, "to_pylist", None)
    if not callable(to_pylist):
        return None, "not_collected"
    values = to_pylist()
    if not isinstance(values, list):
        return None, "not_collected"
    return _classify_profile_sha256_values(values)


def extract_snapshot_provenance(
    table: object,
    *,
    requested_version: int | None = None,
) -> ExportSnapshotInfo:
    """Extract confirmed version and snapshot-bound optional fields once."""
    metadata = _read_schema_metadata(table)
    table_version = _confirmed_table_version(
        metadata, requested_version=requested_version
    )
    if table_version is None:
        return ExportSnapshotInfo()
    schema_version = _extract_snapshot_schema_version(metadata)
    profile_sha256, profile_status = _extract_snapshot_profile_sha256(table)
    return ExportSnapshotInfo(
        requested_table_version=requested_version,
        table_version=table_version,
        table_version_status="verified",
        schema_version=schema_version,
        target_class_profile_sha256=profile_sha256,
        target_class_profile_sha256_status=profile_status,
    )


__all__ = [
    "COMPACT_TARGET_COLUMNS",
    "ColumnInfo",
    "ExportFormat",
    "ExportOptions",
    "ExportRedactionProfile",
    "ExportResult",
    "ExportRole",
    "ExportSnapshotInfo",
    "TableInfo",
    "TablePreview",
    "TableVersionProvenanceStatus",
    "TargetClassProfileProvenanceStatus",
    "TargetXlsxProfile",
    "build_audit_ref",
    "build_audit_ref_payload",
    "extract_snapshot_provenance",
]

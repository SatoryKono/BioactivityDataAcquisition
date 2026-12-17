"""Execution helpers for governed table exports."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, cast, runtime_checkable

from bioetl.application.services.export_lineage.export_manifests import (
    ExportManifestAccessInfo,
    write_export_sidecar_manifests,
)
from bioetl.application.services.export_lineage.export_models import (
    COMPACT_TARGET_COLUMNS,
    ExportOptions,
    ExportResult,
    ExportSnapshotInfo,
    _SelectableTable,
    build_audit_ref,
    build_audit_ref_payload,
    extract_snapshot_provenance,
)

if TYPE_CHECKING:
    from bioetl.domain.ports import (
        DeltaReaderPort,
        ExportWriterPort,
        LoggerPort,
    )

_PRIVILEGED_EXPORT_ROLES = frozenset({"admin", "exporter", "investigator"})
_SENSITIVE_COLUMN_TOKENS = frozenset(
    {
        "payload",
        "raw",
        "secret",
        "token",
        "password",
        "credential",
    }
)


@runtime_checkable
class _GoldTable(_SelectableTable, Protocol):
    def column(self, name: str) -> object: ...

    def filter(self, mask: object) -> _GoldTable: ...

    def slice(self, offset: int, length: int) -> _GoldTable: ...


def _current_gold_rows(table: _SelectableTable, limit: int | None) -> _SelectableTable:
    """Select live rows in the same Delta read, before applying the row limit."""
    if not isinstance(table, _GoldTable):
        raise TypeError("Compact Gold export requires a filterable table")
    current = table.filter(table.column("_is_current"))
    if limit is not None:
        current = current.slice(0, limit)
    return current.select(list(COMPACT_TARGET_COLUMNS))


async def export_existing_table(
    *,
    reader: DeltaReaderPort,
    writer: ExportWriterPort,
    logger: LoggerPort,
    export_path: Path,
    table_name: str,
    layer: str,
    options: ExportOptions,
    table_path: Path | str,
    _manifest_writer: Callable[..., tuple[Path, ...]] | None = None,
) -> ExportResult:
    """Export an existing table and build success result."""
    logger.info(
        "Reading table for export",
        table=table_name,
        layer=layer,
        format=options.format,
        limit=options.limit,
    )
    table_path_str = (
        table_path if isinstance(table_path, str) else table_path.as_posix()
    )
    columns, limit = options.export_projection(table_name, layer)
    if options.table_version is None:
        table_payload = await reader.read_table(
            table_path_str, columns=columns, limit=limit
        )
    else:
        table_payload = await reader.read_table_at_version(
            table_path_str,
            options.table_version,
            columns=columns,
            limit=limit,
        )
    if not isinstance(table_payload, _SelectableTable):
        raise TypeError("Delta reader returned a table without export capabilities")
    if options.target_xlsx_profile == "compact" and layer == "gold":
        table_payload = _current_gold_rows(table_payload, limit=options.limit)
    snapshot_provenance = extract_snapshot_provenance(
        table_payload,
        requested_version=options.table_version,
    )
    export_table, redacted_columns = apply_redaction_policy(
        table=table_payload,
        options=options,
    )
    return _materialize_governed_export(
        writer=writer,
        logger=logger,
        export_path=export_path,
        table_name=table_name,
        layer=layer,
        options=options,
        export_table=export_table,
        redacted_columns=redacted_columns,
        snapshot_provenance=snapshot_provenance,
        _manifest_writer=_manifest_writer,
    )


def _materialize_governed_export(
    *,
    writer: ExportWriterPort,
    logger: LoggerPort,
    export_path: Path,
    table_name: str,
    layer: str,
    options: ExportOptions,
    export_table: _SelectableTable,
    redacted_columns: tuple[str, ...],
    snapshot_provenance: ExportSnapshotInfo,
    _manifest_writer: Callable[..., tuple[Path, ...]] | None = None,
) -> ExportResult:
    """Write export artifact, sidecars, completion log, and ExportResult."""
    row_count = export_table.num_rows
    audit_ref = build_audit_ref(
        table_name=table_name,
        layer=layer,
        options=options,
        row_count=row_count,
        output_columns=tuple(field.name for field in export_table.schema),
        redacted_columns=redacted_columns,
        resolved_table_version=snapshot_provenance.table_version,
    )
    raw_table = cast(
        Any, export_table
    )  # Any: export port accepts Arrow/table duck-type
    output_dir = options.output_path or export_path
    if options.target_xlsx_profile is not None:
        output_dir /= options.target_xlsx_profile
    output_path = Path(
        writer.write_export(
            table=raw_table,
            table_name=table_name,
            layer=layer,
            fmt=options.format,
            output_dir=str(output_dir),
        )
    )
    manifest_paths = write_export_manifests_if_enabled(
        writer=writer,
        table=raw_table,
        table_name=table_name,
        layer=layer,
        options=options,
        output_path=output_path,
        row_count=row_count,
        audit_ref=audit_ref,
        redacted_columns=redacted_columns,
        snapshot_provenance=snapshot_provenance,
        _manifest_writer=_manifest_writer,
    )
    logger.info(
        "Export completed",
        table=table_name,
        rows=row_count,
        output=str(output_path),
        audit_ref=audit_ref,
        table_version=snapshot_provenance.table_version,
        requested_table_version=options.table_version,
        role=options.role,
        redaction_profile=options.redaction_profile,
        redacted_columns=list(redacted_columns),
        manifests=[str(path) for path in manifest_paths],
    )
    return create_success_result(
        table_name=table_name,
        layer=layer,
        options=options,
        output_path=output_path,
        row_count=row_count,
        manifest_paths=manifest_paths,
        audit_ref=audit_ref,
        redacted_columns=redacted_columns,
    )


def write_export_manifests_if_enabled(
    *,
    writer: ExportWriterPort,
    table: _SelectableTable,
    table_name: str,
    layer: str,
    options: ExportOptions,
    output_path: Path,
    row_count: int,
    audit_ref: str,
    redacted_columns: tuple[str, ...],
    snapshot_provenance: ExportSnapshotInfo | None = None,
    _manifest_writer: Callable[..., tuple[Path, ...]] | None = None,
) -> tuple[Path, ...]:
    if not options.include_manifests:
        return ()
    manifest_writer = _manifest_writer or write_export_sidecar_manifests
    governance = (
        options.requester,
        options.role,
        options.filters_hash,
        options.expires_at,
        options.redaction_profile,
        audit_ref,
    )
    return manifest_writer(
        writer=writer,
        table=cast(Any, table),  # Any: export port accepts Arrow/table duck-type
        table_name=table_name,
        layer=layer,
        export_format=options.format,
        output_path=output_path,
        row_count=row_count,
        timestamp_opts=(
            options.manifest_generated_at,
            options.allow_nondeterministic_manifest_timestamp,
            None,
        ),
        run_ids=options.run_ids,
        code_revision=options.code_revision,
        access=(
            ExportManifestAccessInfo(governance, snapshot_provenance)
            if snapshot_provenance is not None
            else governance
        ),
        redacted_columns=redacted_columns,
        strict=options.manifest_strict,
    )


def create_missing_table_result(
    *,
    table_name: str,
    layer: str,
    options: ExportOptions,
    table_path: Path | str,
) -> ExportResult:
    """Build result payload for missing table case without read-snapshot claim."""
    return ExportResult(
        table_name=table_name,
        layer=layer,
        format=options.format,
        output_path=None,
        row_count=0,
        error=f"Table not found: {table_path}",
        audit_ref=build_audit_ref(
            table_name=table_name,
            layer=layer,
            options=options,
            row_count=0,
            output_columns=(),
            redacted_columns=(),
            resolved_table_version=None,
        ),
        expires_at=options.expires_at,
        redaction_profile=options.redaction_profile,
    )


def create_success_result(
    *,
    table_name: str,
    layer: str,
    options: ExportOptions,
    output_path: Path,
    row_count: int,
    manifest_paths: tuple[Path, ...] = (),
    audit_ref: str | None = None,
    redacted_columns: tuple[str, ...] = (),
) -> ExportResult:
    """Build result payload for successful export case."""
    return ExportResult(
        table_name=table_name,
        layer=layer,
        format=options.format,
        output_path=output_path,
        row_count=row_count,
        manifest_paths=manifest_paths,
        audit_ref=audit_ref,
        checksum_manifest_path=manifest_paths[-1] if manifest_paths else None,
        expires_at=options.expires_at,
        redaction_profile=options.redaction_profile,
        redacted_columns=redacted_columns,
    )


def create_failed_result(
    *,
    table_name: str,
    layer: str,
    options: ExportOptions,
    error: str,
) -> ExportResult:
    """Build result payload for failed export case without read-snapshot claim."""
    return ExportResult(
        table_name=table_name,
        layer=layer,
        format=options.format,
        output_path=None,
        row_count=0,
        error=error,
        audit_ref=build_audit_ref(
            table_name=table_name,
            layer=layer,
            options=options,
            row_count=0,
            output_columns=(),
            redacted_columns=(),
            resolved_table_version=None,
        ),
        expires_at=options.expires_at,
        redaction_profile=options.redaction_profile,
    )


def get_layer_base_path(*, layer: str, silver_path: Path, gold_path: Path) -> Path:
    """Resolve the root path for one export layer."""
    if layer == "silver":
        return silver_path
    if layer == "gold":
        return gold_path
    raise ValueError(f"Invalid layer: {layer}")


def apply_redaction_policy(
    *,
    table: _SelectableTable,
    options: ExportOptions,
) -> tuple[_SelectableTable, tuple[str, ...]]:
    """Apply deterministic role-sensitive column redaction."""
    column_names = tuple(field.name for field in table.schema)
    sensitive_columns = _sensitive_export_columns(column_names)
    if not _should_redact_columns(sensitive_columns, options=options):
        return table, ()
    retained_columns = _retained_export_columns(
        column_names=column_names,
        sensitive_columns=sensitive_columns,
        role=options.role,
    )
    return table.select(retained_columns), sensitive_columns


def _sensitive_export_columns(column_names: tuple[str, ...]) -> tuple[str, ...]:
    """Return governed sensitive columns from an export schema."""
    return tuple(name for name in column_names if _is_sensitive_export_column(name))


def _should_redact_columns(
    sensitive_columns: tuple[str, ...],
    *,
    options: ExportOptions,
) -> bool:
    """Return whether sensitive columns must be removed for this requester."""
    if not sensitive_columns:
        return False
    if options.role in _PRIVILEGED_EXPORT_ROLES:
        return False
    if options.redaction_profile == "none":
        raise PermissionError(
            f"Role '{options.role}' cannot export raw sensitive fields"
        )
    return True


def _retained_export_columns(
    *,
    column_names: tuple[str, ...],
    sensitive_columns: tuple[str, ...],
    role: str,
) -> list[str]:
    """Return non-sensitive columns, or fail when nothing can be exported."""
    sensitive_names = set(sensitive_columns)
    retained_columns = [name for name in column_names if name not in sensitive_names]
    if not retained_columns:
        raise PermissionError(
            f"Role '{role}' cannot export a table containing only sensitive fields"
        )
    return retained_columns


def _is_sensitive_export_column(column_name: str) -> bool:
    """Return whether a column name is governed as sensitive export material."""
    normalized = column_name.lower()
    return any(token in normalized for token in _SENSITIVE_COLUMN_TOKENS)


__all__ = [
    "apply_redaction_policy",
    "build_audit_ref",
    "build_audit_ref_payload",
    "create_failed_result",
    "create_missing_table_result",
    "create_success_result",
    "export_existing_table",
    "get_layer_base_path",
    "write_export_manifests_if_enabled",
]

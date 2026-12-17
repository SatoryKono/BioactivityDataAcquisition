# Boundary object/payload typing residual at this module.
"""Export commands for BioETL CLI."""

from __future__ import annotations

import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict, Unpack, cast

import click

from bioetl.interfaces.cli.commands.domains.shared.click_options import (
    typed_click_argument,
    typed_click_command,
    typed_click_option,
)
from bioetl.interfaces.cli.commands.export_support import (
    ExportFormat,
    _build_export_options,
    _list_tables_or_exit,
    _require_table_argument,
    _run_export,
    _run_preview,
)

if TYPE_CHECKING:
    from bioetl.application.services.export_lineage.export_models import (
        TargetXlsxProfile,
    )
    from bioetl.application.services.export_lineage.export_service import ExportService

__all__ = ["ExportFormat", "export_command"]


def _scrub_helper_module_binding() -> None:
    """Keep helper-only export_support off the package-root public seam."""
    package = sys.modules.get(__package__)  # pyright: ignore[reportArgumentType]
    if package is not None and hasattr(package, "export_support"):
        delattr(package, "export_support")


_scrub_helper_module_binding()


def get_export_service() -> ExportService:
    """Load the export service through composition on demand."""
    from bioetl.composition.control_plane_service_access import (
        get_export_service as _impl,
    )

    return cast("ExportService", _impl())


def _validate_manifest_timestamp(
    _ctx: click.Context, _param: click.Parameter, value: str | None
) -> str | None:
    """Reject invalid timestamps before any export is started."""
    if value is not None:
        try:
            if len(value) < 19 or value[10] != "T":
                raise ValueError("expected ISO-8601 date-time separator")
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise click.BadParameter("expected an ISO-8601 timestamp") from exc
    return value


class ExportCommandArgs(TypedDict):
    """Click-validated arguments for the export command."""

    table: str | None
    list_tables: bool
    preview: bool
    output_format: str
    layer: str
    output: Path | None
    limit: int | None
    columns: str | None
    profile: TargetXlsxProfile | None
    table_version: int | None
    manifest_generated_at: str | None
    requester: str | None
    role: str
    filters_hash: str | None
    expires_at: str | None
    redaction_profile: str


def _resolve_profile(args: ExportCommandArgs) -> TargetXlsxProfile | None:
    """Scope the compact default to ordinary ChEMBL target workbook exports."""
    profile = args["profile"]
    target_xlsx = args["table"] == "chembl.target" and args["output_format"] == "xlsx"
    if not target_xlsx or args["list_tables"] or args["preview"]:
        if profile is not None:
            raise click.UsageError("--profile requires a chembl.target XLSX export")
        return None
    if args["columns"] is not None:
        if profile is not None:
            raise click.UsageError("Choose either --profile or --columns")
        if not args["columns"].strip():
            raise click.UsageError("--columns requires a nonempty column list")
        return None
    if not args["manifest_generated_at"]:
        raise click.UsageError(
            "Provide --manifest-generated-at for the export manifest"
        )
    return profile or "compact"


@typed_click_command("export")
@typed_click_argument("table", required=False)
@typed_click_option(
    "--list",
    "list_tables",
    is_flag=True,
    help="List all available Delta tables",
)
@typed_click_option(
    "--preview",
    is_flag=True,
    help="Show table schema and sample data",
)
@typed_click_option(
    "--format",
    "-f",
    "output_format",
    type=click.Choice(["csv", "xlsx", "tsv"]),
    default="csv",
    help="Output format (default: csv)",
)
@typed_click_option(
    "--layer",
    "-l",
    type=click.Choice(["silver", "gold"]),
    default="silver",
    help="Medallion layer to export from (default: silver)",
)
@typed_click_option(
    "--output",
    "-o",
    type=click.Path(path_type=Path),
    help="Output directory (default: data/exports)",
)
@typed_click_option(
    "--limit",
    type=int,
    help="Maximum number of rows to export",
)
@typed_click_option(
    "--columns",
    "-c",
    help="Comma-separated list of columns to include",
)
@typed_click_option(
    "--profile",
    type=click.Choice(["compact", "full"]),
    help="chembl.target XLSX only: compact (default, current Gold) or full (all permitted fields and history).",
)
@typed_click_option(
    "--table-version",
    type=click.IntRange(min=0),
    help="Exact historical Delta table version to export",
)
@typed_click_option(
    "--manifest-generated-at",
    callback=_validate_manifest_timestamp,
    help="Explicit ISO-8601 timestamp for deterministic export evidence",
)
@typed_click_option(
    "--requester",
    help="Requester identity for governed export audit metadata",
)
@typed_click_option(
    "--role",
    type=click.Choice(["viewer", "investigator", "exporter", "admin"]),
    default="viewer",
    show_default=True,
    help="Governed export role used for redaction policy",
)
@typed_click_option(
    "--filters-hash",
    help="Stable SHA/hash of the query filters used for parity auditing",
)
@typed_click_option(
    "--expires-at",
    help="ISO-8601 expiry timestamp for governed export download semantics",
)
@typed_click_option(
    "--redaction-profile",
    type=click.Choice(["default", "none"]),
    default="default",
    show_default=True,
    help="Export redaction profile; 'none' requires a privileged role",
)
def export_command(**args: Unpack[ExportCommandArgs]) -> None:
    """Export Delta Lake tables.

    `table` must use `provider.entity` format (for example `chembl.activity`).
    Use `--list` to display available tables and `--preview` for schema/sample.
    """
    profile = _resolve_profile(args)
    service = get_export_service()

    if args["list_tables"]:
        _list_tables_or_exit(service, layer=args["layer"])
        return

    resolved_table = _require_table_argument(args["table"])

    if args["preview"]:
        _run_preview(service=service, table=resolved_table, layer=args["layer"])
        return

    options = _build_export_options(
        output_format=args["output_format"],
        output=args["output"],
        limit=args["limit"],
        columns=args["columns"],
        table_version=args["table_version"],
        manifest_generated_at=args["manifest_generated_at"],
        requester=args["requester"],
        role=args["role"],
        filters_hash=args["filters_hash"],
        expires_at=args["expires_at"],
        redaction_profile=args["redaction_profile"],
    )
    if profile is not None:
        options = replace(options, target_xlsx_profile=profile)
    _run_export(
        service=service, table=resolved_table, layer=args["layer"], options=options
    )

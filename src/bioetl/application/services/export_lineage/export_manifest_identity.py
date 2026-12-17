"""Identity and timestamp helpers for export sidecar manifests.

Shared identity functions live in ``bioetl.domain.value_objects.export_identity``
(ARCH-REF-R2 / #7732). Clock-bound resolution remains application-owned.
"""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING

from bioetl.application.runtime_clock import RuntimeClock
from bioetl.domain.value_objects.export_identity import (
    dataset_bundle_id,
    fingerprint_payload,
    format_utc,
)

if TYPE_CHECKING:
    from bioetl.application.services.export_lineage.export_models import ExportOptions
    from bioetl.domain.ports import ClockPort

__all__ = [
    "build_audit_ref",
    "build_audit_ref_payload",
    "dataset_bundle_id",
    "fingerprint_payload",
    "format_utc",
    "resolve_generated_at",
    "utc_now",
]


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


def resolve_generated_at(
    generated_at: str | None,
    *,
    allow_nondeterministic: bool,
    clock: ClockPort | None,
) -> str:
    """Resolve export manifest timestamp without implicit wall-clock drift.

    Deterministic path (default): requires an explicit ``generated_at``.
    Operator opt-in path: uses injected ``ClockPort`` only (never raw
    ``datetime.now``). When opt-in is set without a clock, ``RuntimeClock``
    is used as the sole classified wall-clock adapter seam.
    """
    if generated_at is not None:
        timestamp = generated_at.strip()
        if timestamp:
            return timestamp
    if allow_nondeterministic:
        resolved_clock = clock if clock is not None else RuntimeClock()
        return format_utc(resolved_clock.now())
    raise ValueError(
        "generated_at must be provided for deterministic export manifests; "
        "operator-only exports must opt into non-deterministic generated_at"
    )


def utc_now() -> str:
    """Return the current UTC time via the RuntimeClock adapter seam.

    Operator-only helper. Prefer :func:`resolve_generated_at` with an injected
    ``ClockPort`` for identity-bearing timestamps.
    """
    return format_utc(RuntimeClock().now())

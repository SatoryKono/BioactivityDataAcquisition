"""Processed Records table endpoint for HealthServer observability routing."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from functools import partial

from bioetl.application.services.evidence_location.resolver import (
    EvidenceLocationResolver,
)
from bioetl.domain.control_plane import RunLedgerEntry, RunManifest
from bioetl.domain.exceptions import BioETLError
from bioetl.domain.types import RunID
from bioetl.interfaces.http._forensic_request_budget import (
    ForensicEndpointUnavailable,
    forensic_unavailable_payload,
    run_bounded_forensic_operation,
)
from bioetl.interfaces.http._health_server_observability_protocols import (
    _HealthObservabilityRoutingHost,
)
from bioetl.interfaces.http._processed_records_value_support import _selector_tokens
from bioetl.interfaces.http._selected_run_live import scope_matches
from bioetl.interfaces.http._selected_run_report_assessment import (
    _IdentityMismatchError,
    _load_report_assessment,
    _RevisionMissingError,
    _selected_pipeline,
)
from bioetl.interfaces.http.processed_records_table import (
    build_processed_records_table_payload_from_ledger,
    build_processed_records_table_payload_from_prometheus,
    read_processed_records_run_id,
)
from bioetl.interfaces.http.run_report_ops import (
    _validated_artifact_paths,
    load_pipeline_run_report_payload,
)

__all__ = ["handle_processed_records_table"]


def _validate_selected_manifest(
    manifest: object,
    *,
    pipeline: str,
    run_id: RunID,
    run_type: str | None,
    workflow: str,
) -> None:
    """Reject missing evidence and mismatched selected identity before ledger reads."""
    if manifest is None:
        raise ForensicEndpointUnavailable(reason="manifest_missing", status_code=404)
    requested_types = _selector_tokens(run_type)
    if (
        not isinstance(manifest, RunManifest)
        or str(manifest.run_id) != str(run_id)
        or manifest.pipeline_name != pipeline
        or not scope_matches(
            {"workflow_id": manifest.workflow_name}, {"workflow": workflow}
        )
        or (requested_types and manifest.run_type.value not in requested_types)
    ):
        raise ForensicEndpointUnavailable(
            reason="selector_context_mismatch", status_code=409
        )


def _selected_ledger_entries(
    host: _HealthObservabilityRoutingHost,
    *,
    pipeline: str,
    run_id: RunID,
    run_type: str | None,
    workflow: str,
) -> tuple[RunLedgerEntry, ...]:
    """Use the same identity-bound evidence root as the other run details."""
    resolver = getattr(host, "_evidence_location_resolver", None)
    if not isinstance(resolver, EvidenceLocationResolver):
        # A ledger alone cannot establish a specific workflow on older hosts.
        if not scope_matches({}, {"workflow": workflow}):
            port = host._run_manifest_port
            _validate_selected_manifest(
                port.get_by_run_id(run_id) if port is not None else None,
                pipeline=pipeline,
                run_id=run_id,
                run_type=run_type,
                workflow=workflow,
            )
        ledger = host._run_ledger_port
        return tuple(ledger.list_entries_by_run_id(run_id)) if ledger else ()
    resolved = resolver.resolve(
        kind="pipeline",
        owner=pipeline,
        run_id=str(run_id),
        expected_runtime_source_id=getattr(host, "_runtime_source_id", None),
    )
    if resolved.context is None or resolved.code.value in {
        "identity_conflict",
        "location_invalid",
    }:
        raise ForensicEndpointUnavailable(reason=resolved.code.value, status_code=409)
    manifest = resolved.context.get_manifest_by_run_id(run_id)
    _validate_selected_manifest(
        manifest, pipeline=pipeline, run_id=run_id, run_type=run_type, workflow=workflow
    )
    entries = resolved.context.get_ledger_entries_by_run_id(run_id)
    if any(str(entry.run_id) != str(run_id) for entry in entries):
        raise ForensicEndpointUnavailable(
            reason="ledger_identity_conflict", status_code=409
        )
    return entries


def _balance_pipeline(
    host: _HealthObservabilityRoutingHost, pipeline: str, run_id: RunID
) -> str:
    try:
        owner = _selected_pipeline(pipeline, str(run_id), None, host._run_report_store)
    except ValueError as exc:
        raise ForensicEndpointUnavailable(reason=str(exc), status_code=409) from exc
    if owner is None:
        raise ForensicEndpointUnavailable(reason="run_not_found", status_code=404)
    return owner


def _verified_funnel(pipeline: str, run_id: RunID) -> object:
    # Keep input counts tied to the same verified saved report as selected-run status.
    try:
        path, _ = _validated_artifact_paths(
            pipeline, str(run_id), "pipeline_run_report_json", None
        )
        report, _, _, _, _ = _load_report_assessment(path, pipeline, str(run_id))
    except (
        _IdentityMismatchError,
        _RevisionMissingError,
        OSError,
        TypeError,
        ValueError,
    ):
        return None
    return report.get("funnel")


def _read_exact_records(
    host: _HealthObservabilityRoutingHost,
    pipeline: str,
    run_type: str | None,
    run_id: RunID,
    *,
    balance: bool,
    workflow: str,
) -> dict[str, object]:
    owner = _balance_pipeline(host, pipeline, run_id) if balance else pipeline
    ledger_entries = _selected_ledger_entries(
        host, pipeline=owner, run_id=run_id, run_type=run_type, workflow=workflow
    )
    # Empty exact-run ledgers stay UNKNOWN; current Prometheus aggregates cannot
    # stand in for a saved run. Report fill is unused when the ledger is empty.
    report = (
        load_pipeline_run_report_payload(pipeline_name=owner, run_id=str(run_id))
        if ledger_entries
        else None
    )
    payload = build_processed_records_table_payload_from_ledger(
        ledger_entries=ledger_entries, pipeline=owner, run_type=run_type, report=report
    )
    if balance:
        payload["stage_inputs"] = _verified_funnel(owner, run_id)
    return payload


def _unavailable_balance() -> dict[str, object]:
    raise ForensicEndpointUnavailable(reason="ledger_unavailable", status_code=503)


async def handle_processed_records_table(
    host: _HealthObservabilityRoutingHost,
    writer: asyncio.StreamWriter,
    query: dict[str, str],
) -> None:
    """Handle formatted Processed Records table rows for Grafana."""
    pipeline = host._read_required_param(query, "pipeline")
    run_type = host._read_optional_param(query, "run_type")
    balance = query.get("view") == "balance"
    selected_run_id = read_processed_records_run_id(
        host._read_optional_param(query, "run_id")
    )
    operation: Callable[[], dict[str, object]]
    has_ledger = host._run_ledger_port is not None or isinstance(
        getattr(host, "_evidence_location_resolver", None), EvidenceLocationResolver
    )
    if selected_run_id is None:

        def build_selection_required() -> dict[str, object]:
            return {
                "contract": "processed_records_table_v1",
                "pipeline": pipeline,
                "run_type": [
                    part for part in (run_type or "").split(",") if part.strip()
                ],
                "selection": "required",
                "rows": [],
            }

        operation = build_selection_required
    elif has_ledger:
        operation = partial(
            _read_exact_records,
            host,
            pipeline,
            run_type,
            selected_run_id,
            balance=balance,
            workflow=query.get("workflow", "") if balance else "",
        )
    elif balance:
        operation = _unavailable_balance
    else:
        operation = partial(
            build_processed_records_table_payload_from_prometheus,
            prometheus_base_url=host._prometheus_base_url,
            pipeline=pipeline,
            run_type=run_type,
        )

    status_code = 200
    try:
        payload = await run_bounded_forensic_operation(
            limiter=host._forensic_endpoint_limiter,
            operation_factory=lambda: asyncio.to_thread(operation),
            endpoint="processed-records",
        )
    except ForensicEndpointUnavailable as exc:
        status_code = exc.status_code
        payload = forensic_unavailable_payload(
            endpoint="processed-records", reason=exc.reason
        )
    except (BioETLError, OSError, RuntimeError, ValueError):
        status_code = 503
        payload = forensic_unavailable_payload(
            endpoint="processed-records", reason="backend_unavailable"
        )
    await host._send_payload_response(writer, 200 if balance else status_code, payload)

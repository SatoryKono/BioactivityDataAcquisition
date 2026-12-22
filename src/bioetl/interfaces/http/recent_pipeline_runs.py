"""Recent launch index combining persisted reports and control-plane evidence."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode
from uuid import UUID

from bioetl.application.runtime_clock import current_utc_time
from bioetl.application.services.evidence_location.resolver import (
    EvidenceLocationResolver,
)
from bioetl.domain.control_plane import RunManifest
from bioetl.domain.ports import RunManifestPort, RunReportStorePort
from bioetl.domain.types import RunID
from bioetl.interfaces.http._control_plane_selector_records import (
    RunLedgerLookup,
    SelectorRecord,
    build_selector_records,
    narrow_manifest_catalog,
)
from bioetl.interfaces.http._recent_run_presentation import (
    RECENT_TIMING_FIELDS as RECENT_TIMING_FIELDS,
)
from bioetl.interfaces.http._recent_run_presentation import (
    TERMINAL_STATUSES,
    apply_recent_presentation,
    apply_unverified_report_status,
    run_timestamp,
    workflow_scope,
)
from bioetl.interfaces.http._recent_run_presentation import (
    refresh_recent_timing as refresh_recent_timing,
)
from bioetl.interfaces.http._recent_run_presentation import (
    timing_fields as _timing_fields,
)
from bioetl.interfaces.http.run_report_index import (
    INDEX_READ_ERROR_MESSAGE,
    PARTIAL_READ_ERROR_MESSAGE,
    _normalize_list_owner,
)
from bioetl.interfaces.http.run_report_ops import (
    ReportArtifactError,
    _diagnostic_index_item,
    _validated_artifact_paths,
    list_pipeline_run_report_payloads,
    load_pipeline_run_report_artifact,
)

REPORT_MISSING = "REPORT MISSING"


def _scope(value: str | None) -> tuple[str, ...]:
    return tuple(
        token
        for part in (value or "").split(",")
        if (token := _normalize_list_owner(part)) is not None
    )


def _catalog_status(*, started: bool, terminal: bool, run_status: object) -> str:
    if terminal:
        return str(run_status)
    if started:
        return "unfinished"
    return "unknown"


def _catalog_row(record: SelectorRecord) -> dict[str, object]:
    """A started event is the last known state, not a live-process health probe."""
    started = record.started_at_source == "run_ledger_started_event"
    terminal = record.terminal_event_type is not None
    processing_status = _catalog_status(
        started=started, terminal=terminal, run_status=record.run_status
    )
    return {
        "pipeline": record.pipeline,
        "provider": record.manifest.provider,
        "run_id": record.run_id,
        "workflow_id": _workflow_name(record),
        "workflow_run_id": _workflow_run_id(record),
        "run_type": record.run_type,
        "started_at": record.started_at.isoformat(),
        "started_at_source": record.started_at_source,
        "completed_at": record.completed_at.isoformat() if terminal else None,
        "completed_at_source": record.completed_at_source if terminal else None,
        "status": processing_status,
        "processing_status": processing_status,
        "status_source": (
            record.completed_at_source if terminal else record.started_at_source
        ),
        "trust_status": "UNKNOWN",
        "report_state": REPORT_MISSING,
        "selected": 0,
        "json_path": None,
        "markdown_path": None,
        "last_event_at": record.last_event_at.isoformat()
        if record.last_event_at
        else None,
    }


def _present_label(value: object) -> str | None:
    if isinstance(value, str) and value.strip() not in {"", "—", "-"}:
        return value.strip()
    return None


def _workflow_name(record: SelectorRecord) -> str:
    # Manifest workflow_name is the parent occurrence. Nested payloads are the
    # older location. Do not fall back to synthesized pipeline aliases.
    parent = _present_label(record.manifest.workflow_name)
    if parent is not None:
        return parent
    for payload in (
        record.manifest.launch_context,
        record.manifest.runtime_config,
        record.manifest.resolved_config,
    ):
        for key in ("workflow_name", "workflow"):
            if label := _present_label(payload.get(key)):
                return label
    return "—"


def _workflow_run_id(record: SelectorRecord) -> str:
    return _present_label(record.manifest.workflow_run_id) or "—"


def row_matches_workflow_scope(
    row: dict[str, object], workflows: tuple[str, ...]
) -> bool:
    """Match declared workflow or pipeline-fallback selector tokens for parentless runs."""
    if not workflows:
        return True
    declared = _present_label(row.get("workflow_id"))
    if declared is not None:
        return declared in workflows
    pipeline = _present_label(row.get("pipeline"))
    return pipeline is not None and (
        pipeline in workflows or f"workflow_{pipeline}" in workflows
    )


def _merge_record(row: dict[str, object], record: SelectorRecord) -> dict[str, object]:
    catalog = _catalog_row(record)
    if not row:
        return catalog
    merged = {**catalog, **row, "report_state": "AVAILABLE"}
    # The launch manifest owns selector identity. Older report previews may
    # contain presentation placeholders instead of the original scope.
    conflicts = []
    for field in ("workflow_id", "workflow_run_id", "run_type"):
        known = _present_label(catalog[field])
        reported = _present_label(row.get(field))
        if known and reported and known != reported:
            conflicts.append(field)
        merged[field] = known or reported or catalog[field]
    if conflicts:
        merged["scope_conflicts"] = conflicts
    if record.started_at_source == "run_ledger_started_event" or not row.get(
        "started_at"
    ):
        merged["started_at"] = catalog["started_at"]
        merged["started_at_source"] = catalog["started_at_source"]
    apply_unverified_report_status(merged, row, catalog, record.terminal_event_type)
    return merged


def _catalog_manifests(
    manifest_port: RunManifestPort, lookup_run_id: str | None
) -> tuple[RunManifest, ...]:
    if lookup_run_id is None:
        return manifest_port.list_all()
    try:
        run_id = RunID(UUID(lookup_run_id))
    except ValueError:
        return ()
    if str(run_id) != lookup_run_id:
        return ()
    get_by_run_id = getattr(manifest_port, "get_by_run_id", None)
    if not callable(get_by_run_id):
        # Older read-only catalogs may expose only enumeration.
        return tuple(
            manifest
            for manifest in manifest_port.list_all()
            if manifest.run_id == run_id
        )
    manifest = manifest_port.get_by_run_id(run_id)
    return (manifest,) if manifest is not None and manifest.run_id == run_id else ()


def _merge_catalog_rows(
    rows: dict[tuple[str, str], dict[str, object]],
    *,
    manifest_port: RunManifestPort,
    ledger_port: RunLedgerLookup | None,
    pipelines: tuple[str, ...],
    run_types: tuple[str, ...],
    lookup_run_id: str | None,
) -> None:
    try:
        manifests = narrow_manifest_catalog(
            _catalog_manifests(manifest_port, lookup_run_id),
            selected_pipelines=pipelines,
            selected_workflows=(),
            selected_run_types=(),
            selected_run_id=None,
            fail_open_when_empty=False,
        )
        for manifest in manifests:
            key = (manifest.pipeline_name, str(manifest.run_id))
            if run_types and manifest.run_type.value not in run_types:
                # Do not let a conflicting report reappear as an orphan.
                rows.pop(key, None)
                continue
            report = rows.get(key, {})
            # Final reports already contain immutable start/status evidence.
            # Read ledger history only for missing/incomplete reports, avoiding
            # an expensive full-history scan on every fleet refresh.
            lookup = None if _has_terminal_identity(report) else ledger_port
            record = build_selector_records((manifest,), lookup)[0]
            rows[key] = _merge_record(report, record)
    except OSError as exc:
        raise RuntimeError("Recent launch catalog could not be read") from exc


def _row_matches_scope(
    row: dict[str, object],
    *,
    workflows: tuple[str, ...],
    run_types: tuple[str, ...],
    lookup_run_id: str,
) -> bool:
    if not row_matches_workflow_scope(row, workflows):
        return False
    if run_types and row.get("run_type") not in run_types:
        return False
    return not lookup_run_id or row["run_id"] == lookup_run_id


def _final_recent_payload(
    *,
    payload: dict[str, object],
    items: list[dict[str, object]],
    pipeline: str | None,
    manifest_port: RunManifestPort | None,
) -> dict[str, object]:
    raw_read_errors = payload.get("index_read_errors", 0)
    index_read_errors = raw_read_errors if isinstance(raw_read_errors, int) else 0
    catalog_state = "available" if manifest_port is not None else "unavailable"
    if index_read_errors > 0 and not items:
        return {
            **payload,
            "items": [
                _diagnostic_index_item(
                    kind="pipeline",
                    owner=_normalize_list_owner(pipeline),
                    index_state="read_error",
                    message=INDEX_READ_ERROR_MESSAGE,
                )
            ],
            "count": 0,
            "index_state": "read_error",
            "index_state_message": INDEX_READ_ERROR_MESSAGE,
            "catalog_state": catalog_state,
            "order_by": "started_at_desc",
        }
    index_state = (
        "partial_read_error"
        if index_read_errors > 0
        else "ok"
        if items
        else "valid_empty"
    )
    index_state_message = (
        PARTIAL_READ_ERROR_MESSAGE
        if index_read_errors > 0
        else "Latest launches by started_at; manifest creation is the explicit fallback."
    )
    return {
        **payload,
        "items": items,
        "count": len(items),
        "index_state": index_state,
        "index_state_message": index_state_message,
        "catalog_state": catalog_state,
        "order_by": "started_at_desc",
    }


def list_recent_pipeline_runs(
    *,
    pipeline: str | None,
    workflow: str | None,
    run_type: str | None,
    selected_run_id: str | None,
    limit: int,
    manifest_port: RunManifestPort | None,
    ledger_port: RunLedgerLookup | None,
    root: Path | None = None,
    lookup_run_id: str | None = None,
    now: datetime | None = None,
    store: RunReportStorePort | None = None,
    resolver: EvidenceLocationResolver | None = None,
    ranked_rows: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    """Look up one run or rank recent identities before taking a bounded page.

    Retention/CLI listing keeps its existing mtime ordering. Report previews
    remain the source for orphan reports; the catalog adds unfinished runs.
    """
    lookup_run_id = (lookup_run_id or "").strip()
    payload: dict[str, object] = list_pipeline_run_report_payloads(
        pipeline_name=pipeline,
        lookup_run_id=lookup_run_id or None,
        limit=None,
        root=root,
        selected_run_id=selected_run_id,
        store=store,
    )
    if payload["index_state"] not in {
        "ok",
        "valid_empty",
        "partial_read_error",
        "read_error",
    }:
        return payload
    if manifest_port is None:
        raise RuntimeError(
            "Recent launch catalog unavailable: manifest port is not configured"
        )
    rows = {
        (str(item["pipeline"]), str(item["run_id"])): {
            **item,
            "report_state": "AVAILABLE",
            "started_at_source": "report_identity"
            if item.get("identity_check") in {None, "", "ok"}
            else None,
        }
        for item in _report_rows(payload)
    }
    pipelines, workflows, run_types = (
        _scope(pipeline),
        _scope(workflow),
        _scope(run_type),
    )
    _merge_catalog_rows(
        rows,
        manifest_port=manifest_port,
        ledger_port=ledger_port,
        pipelines=pipelines,
        run_types=run_types,
        lookup_run_id=lookup_run_id or None,
    )
    items = [
        row
        for row in rows.values()
        if _row_matches_scope(
            row,
            workflows=workflows,
            run_types=run_types,
            lookup_run_id=lookup_run_id,
        )
    ]
    items.sort(
        key=lambda row: (
            run_timestamp(row.get("started_at")),
            str(row["pipeline"]),
            str(row["run_id"]),
        ),
        reverse=True,
    )
    if ranked_rows is not None:
        # Only the fleet refresh requests the complete ordering. Keep raw rows
        # separate from the mutable presentation of the first page.
        ranked_rows.extend(items)
    items = [dict(row) for row in items[:limit]]
    observed_at = now or current_utc_time()
    _present_page(items, root, manifest_port, observed_at, selected_run_id, resolver)
    return _final_recent_payload(
        payload=payload,
        items=items,
        pipeline=pipeline,
        manifest_port=manifest_port,
    )


def _report_rows(payload: dict[str, object]) -> list[dict[str, object]]:
    items = payload.get("items")
    if not isinstance(items, list):
        raise RuntimeError("Run report index returned invalid items")
    return [
        dict(item)
        for item in items
        if isinstance(item, dict) and item.get("row_kind") != "diagnostic"
    ]


def _unavailable_report(label: str, url: str = "") -> dict[str, object]:
    return {
        "report_url": url,
        "report_format": None,
        "report_label": label,
        "report_state": label,
    }


def _report_link(
    row: dict[str, object], root: Path | None, *, check_artifact: bool = True
) -> dict[str, object]:
    """Validate bounded page actions without rereading the summary payload."""
    pipeline, run_id = str(row["pipeline"]), str(row["run_id"])
    url = ""
    try:
        json_path, markdown_path = _validated_artifact_paths(
            pipeline, run_id, "pipeline_run_report_md", root
        )
        fmt = (
            "pipeline_run_report_md"
            if row.get("json_path") and markdown_path.is_file()
            else "pipeline_run_report_json"
        )
        query = urlencode({"pipeline": pipeline, "run_id": run_id, "format": fmt})
        url = (
            "/api/datasources/proxy/uid/bioetl-ops-http/ops/observability/"
            f"pipeline-run-report-artifact?{query}"
        )
        if check_artifact:
            body = load_pipeline_run_report_artifact(
                pipeline=pipeline, run_id=run_id, artifact_format=fmt, root=root
            )
            available = body is not None
        else:
            available = json_path.is_file()
    except ReportArtifactError as exc:
        return _unavailable_report(exc.label, url)
    except OSError:
        return _unavailable_report("REPORT READ ERROR")
    except ValueError:
        return _unavailable_report(REPORT_MISSING)
    if not available:
        # A missing report still links to its exact lookup and explicit 404.
        return _unavailable_report(REPORT_MISSING, url)
    return {
        "report_url": url,
        "report_format": fmt,
        "report_label": "Open report",
        "report_state": "AVAILABLE",
    }


def _has_terminal_identity(row: dict[str, object]) -> bool:
    if row.get("identity_check") not in {None, "", "ok"}:
        return False
    return (
        run_timestamp(row.get("started_at")) != datetime.min.replace(tzinfo=UTC)
        and row.get("status") in TERMINAL_STATUSES
    )


def _present_page(
    items: list[dict[str, object]],
    root: Path | None,
    manifest_port: RunManifestPort,
    observed_at: datetime,
    selected_run_id: str | None,
    resolver: EvidenceLocationResolver | None = None,
) -> None:
    """Enrich only the bounded page after filtering and ranking all identities."""
    for item in items:
        item.update(_report_link(item, root))
        if item.get("scope_conflicts"):
            item["report_label"] = f"SCOPE CONFLICT · {item['report_label']}"
        apply_recent_presentation(item, root, manifest_port, resolver)
        item.update(_timing_fields(item, observed_at))
        run_identity = str(item["run_id"])
        item["run_label"] = (
            run_identity[:4] + "…" + run_identity[-4:]
            if len(run_identity) > 16
            else run_identity
        )
        item["selected"] = int(item["run_id"] == selected_run_id)
        item["workflow_scope"] = workflow_scope(item)
        item["overview_handoff"] = "Open"
        item["diagnostics_handoff"] = "Open"
        item["provider_handoff"] = "Open"
        item["quality_handoff"] = "Open"

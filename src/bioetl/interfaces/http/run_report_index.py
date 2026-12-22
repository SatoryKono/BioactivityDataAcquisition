"""Index item builders for HTTP run-report listing endpoints."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from bioetl.application.services.run_reports.query import ReportIndexEntry
from bioetl.domain.types import JsonDict

IndexKind = Literal["pipeline", "workflow"]
IndexState = Literal[
    "ok",
    "valid_empty",
    "tree_missing",
    "layout_unhealthy",
    "identity_unhealthy",
    "read_error",
    "partial_read_error",
]

INDEX_READ_ERROR_MESSAGE = (
    "Run-report metadata could not be read; catalog may be incomplete."
)
PARTIAL_READ_ERROR_MESSAGE = (
    "Some run-report metadata could not be read; catalog may be incomplete."
)

_VERIFY_BIND_HINT = (
    "From the checkout you are viewing run: "
    "python scripts/ops/runtime/docker/verify_report_bind.py --pipeline chembl_assay"
)
_UNVERIFIED_REPORT_STATUS = {
    "identity_mismatch": "REPORT IDENTITY MISMATCH",
    "unsupported_schema": "UNSUPPORTED REPORT SCHEMA",
    "unreadable": "REPORT INVALID",
}

__all__ = [
    "INDEX_READ_ERROR_MESSAGE",
    "PARTIAL_READ_ERROR_MESSAGE",
    "_VERIFY_BIND_HINT",
    "IndexKind",
    "IndexState",
    "_classify_index_state",
    "_concrete_run_id",
    "_index_optional_label",
    "_normalize_list_owner",
    "_run_index_item",
]


def _normalize_list_owner(name: str | None) -> str | None:
    """Treat Grafana All-scope tokens as unbounded list (all pipelines)."""
    if name is None:
        return None
    text = name.strip()
    if not text:
        return None
    lowered = text.casefold()
    if lowered in {"all", "*"} or text in {"$__all", "__all", "All", ".*"}:
        return None
    return text


def _classify_index_state(
    *,
    kind: IndexKind,
    entry_count: int,
    root: Path,
    diagnostics: Mapping[str, object],
    read_error_count: int = 0,
) -> tuple[IndexState, str]:
    """Distinguish a valid empty index from read errors or an unhealthy tree."""
    if entry_count > 0:
        if read_error_count > 0:
            return "partial_read_error", PARTIAL_READ_ERROR_MESSAGE
        return "ok", f"{kind}-run-report index has matching artifacts."
    if read_error_count > 0:
        return "read_error", INDEX_READ_ERROR_MESSAGE
    kind_root = root / kind
    if not root.exists() or not kind_root.is_dir():
        return (
            "tree_missing",
            (
                f"Ops HTTP has no {kind} run-reports tree at {root.as_posix()}. "
                f"{_VERIFY_BIND_HINT}"
            ),
        )
    if diagnostics.get("layout_status") != "healthy":
        layout_message = diagnostics.get("layout_message") or diagnostics.get("message")
        return (
            "layout_unhealthy",
            f"{layout_message or 'Report-root layout is unhealthy.'} {_VERIFY_BIND_HINT}",
        )
    if diagnostics.get("source_identity_status") != "healthy":
        identity_message = diagnostics.get("source_identity_message")
        return (
            "identity_unhealthy",
            (
                f"{identity_message or 'Report-root source identity is unhealthy.'} "
                f"{_VERIFY_BIND_HINT}"
            ),
        )
    return (
        "valid_empty",
        f"No matching {kind}-run-report artifacts under {kind_root.as_posix()}.",
    )


def _concrete_run_id(value: str | None) -> str | None:
    token = (value or "").strip()
    if token in {"", "-"}:
        return None
    return token


def _pipeline_report_unverified(kind: IndexKind, item: ReportIndexEntry) -> bool:
    """A pipeline row may borrow report fields only after the identity check."""
    if kind != "pipeline":
        return False
    return item.identity_check not in {None, "", "ok"}


def _catalog_execution_status(item: ReportIndexEntry, *, unverified: bool) -> object:
    """Keep an unverified pipeline file from advertising its stored status."""
    if not unverified:
        return item.status
    diagnostic = _UNVERIFIED_REPORT_STATUS.get(item.identity_check)
    if diagnostic is None:
        return item.status
    return diagnostic


def _index_paths(
    item: ReportIndexEntry,
    *,
    selected_run_id: str | None,
    unverified: bool,
) -> JsonDict:
    selected = 0
    if selected_run_id is not None and item.run_id == selected_run_id:
        selected = 1
    status = _catalog_execution_status(item, unverified=unverified)
    completed_at = item.completed_at
    if unverified:
        completed_at = None
    markdown_path = None
    if item.markdown_path is not None:
        markdown_path = str(item.markdown_path.as_posix())
    return {
        "status": status,
        "processing_status": status,
        # The catalog lists execution outcomes. Saved trust is assessed separately.
        "trust_status": "Not assessed in catalog",
        "completed_at": completed_at,
        "selected": selected,
        "json_path": str(item.json_path.as_posix()),
        "markdown_path": markdown_path,
    }


def _workflow_index_item(item: ReportIndexEntry, paths: JsonDict) -> JsonDict:
    if item.schema_version == "workflow_run_report_v1":
        return {"workflow": item.owner, "workflow_run_id": item.run_id, **paths}
    reason = "report_invalid_or_unreadable"
    status = "REPORT_INVALID"
    if item.schema_version is not None:
        reason = "schema_mismatch"
        status = "SCHEMA_MISMATCH"
    return {
        "row_kind": "diagnostic",
        "workflow": item.owner,
        "workflow_run_id": item.run_id,
        **paths,
        "status": status,
        "processing_status": status,
        "trust_status": "QUERY ERROR",
        "reason": reason,
        "expected_schema": "workflow_run_report_v1",
        "actual_schema": item.schema_version,
        "message": (
            "Persisted workflow report does not satisfy "
            "workflow_run_report_v1; the original artifact was preserved."
        ),
    }


def _pipeline_index_item(
    item: ReportIndexEntry,
    paths: JsonDict,
    *,
    unverified: bool,
) -> JsonDict:
    status_source = "report_identity"
    workflow_id = item.workflow_id
    workflow_run_id = item.workflow_run_id
    started_at = item.started_at
    run_type = item.run_type
    if unverified:
        status_source = item.identity_check
        workflow_id = None
        workflow_run_id = None
        started_at = None
        run_type = None
    return {
        "pipeline": item.owner,
        "run_id": item.run_id,
        "workflow_id": _index_optional_label(workflow_id),
        "workflow_run_id": _index_optional_label(workflow_run_id),
        "started_at": started_at,
        "run_type": run_type,
        **paths,
        "identity_check": item.identity_check,
        "status_source": status_source,
    }


def _run_index_item(
    kind: IndexKind,
    item: ReportIndexEntry,
    *,
    selected_run_id: str | None = None,
) -> JsonDict:
    unverified = _pipeline_report_unverified(kind, item)
    paths = _index_paths(
        item,
        selected_run_id=selected_run_id,
        unverified=unverified,
    )
    if kind == "workflow":
        return _workflow_index_item(item, paths)
    return _pipeline_index_item(item, paths, unverified=unverified)


def _index_optional_label(value: str | None) -> str:
    """Compact identity label for the pipeline index; empty is emdash, not VALID EMPTY."""
    token = (value or "").strip()
    return token if token else "—"

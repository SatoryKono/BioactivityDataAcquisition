"""Build optional pipeline run-report enrichment blocks from RunResult/options."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Any

from bioetl.application.services.run_reports.artifact_digest import file_sha256

if TYPE_CHECKING:
    from bioetl.application.services.execution.pipeline_runner_models import (
        RunOptions,
        RunResult,
    )


def build_artifacts_from_result(
    result: RunResult,
    *,
    options: RunOptions | None = None,
) -> tuple[dict[str, Any], ...]:  # Any: artifact payload
    """Collect known artifact refs available at report finalize time."""
    items: list[dict[str, Any]] = []  # Any: artifact payload
    if result.debug_export_uri:
        item: dict[str, Any] = {  # Any: artifact payload
            "kind": "debug_export",
            "ref": str(result.debug_export_uri),
        }
        if result.debug_export_hash:
            item["hash"] = str(result.debug_export_hash)
        items.append(item)
    items.extend(_cached_bronze_batch_artifacts(options))
    return tuple(items)


def _cached_bronze_batch_artifacts(
    options: RunOptions | None,
) -> list[dict[str, object]]:
    if (
        options is None
        or not options.use_cached_bronze
        or not options.cached_bronze_path
    ):
        return []
    bronze_root = Path(options.cached_bronze_path)
    search_root = (
        bronze_root / options.cached_bronze_date
        if options.cached_bronze_date
        else bronze_root
    )
    if not search_root.exists():
        return []
    pattern = (
        "batch_*.jsonl.zst" if options.cached_bronze_date else "**/batch_*.jsonl.zst"
    )
    items: list[dict[str, object]] = []
    for batch_file in sorted(search_root.glob(pattern)):
        if not batch_file.is_file():
            continue
        items.append(
            {
                "kind": "bronze_batch",
                "ref": str(batch_file.as_posix()),
                "sha256": file_sha256(batch_file),
            }
        )
    return items


def build_failure_block(
    result: RunResult,
) -> dict[str, Any] | None:  # Any: failure block
    """Surface failure details when the run did not complete cleanly."""
    status = result.status.value
    if status in {"success", "dry_run"}:
        return None
    message = result.error_message
    if not message:
        message = result.error_type
    block: dict[str, Any] = {  # Any: JSON failure details
        "error_type": result.error_type,
        "error_message": message,
        "failed_stage": result.failed_stage.value if result.failed_stage else None,
        "exit_hint": _exit_hint(status, result.error_type),
    }
    if result.failed_during_extract:
        block.update(
            exit_hint=_extract_hint(result),
            records_fetched=result.records_fetched,
            records_bronze=result.records_bronze,
            records_silver=result.records_silver,
            records_gold=result.records_gold,
        )
        if result.request_failure is not None:
            failure = result.request_failure
            block.update(asdict(failure))
            if (probe_delay := failure.probe_delay_seconds) is not None:
                block["probe_delay_seconds"] = probe_delay
    return block


def _extract_hint(result: RunResult) -> str:
    failure = result.request_failure
    restart = result.pipeline_name == "chembl_subcellular_fraction"
    if failure is not None and failure.probe_delay_seconds is not None:
        hint = (
            "Before a single recovery probe, wait for the longer of "
            "the local cooldown and Retry-After (if present)."
        )
        if not restart:
            return f"{hint} Resume the pending request only after admission."
    elif failure is not None and failure.terminal_reason == "recovery_in_progress":
        hint = "Wait for the active recovery probe to finish."
    else:
        hint = "Inspect source availability and extract request diagnostics."
    if restart:
        return (
            f"{hint} Once admitted, restart the assay scan from the beginning "
            "with the same limit. The source does not pin a snapshot or row order. "
            "The failed page offset is diagnostic only."
        )
    return hint


def _exit_hint(status: str, error_type: str | None) -> str:
    if status == "shutdown":
        return "Run interrupted by shutdown signal; inspect checkpoint/resume options."
    if error_type:
        return (
            f"Investigate {error_type}; check quarantine and gold contract exclusions."
        )
    return "Inspect pipeline logs, quarantine artifacts, and stage funnel removals."


def build_io_block(
    result: RunResult,
    *,
    options: RunOptions | None,
) -> dict[str, Any] | None:  # Any: io block
    """Compact IO selector summary without unbounded ID dumps."""
    if options is None:
        return {
            "pipeline_name": result.pipeline_name,
            "run_type": result.run_type,
        }
    payload: dict[str, Any] = {  # Any: io block
        "pipeline_name": result.pipeline_name,
        "run_type": _resolved_run_type(options.run_type, result.run_type),
        "limit": options.limit,
        "start_offset": options.start_offset,
        "input_csv": options.input_csv,
        "filter_column": _resolved_filter_column(
            options.filter_column,
            options.filter_field,
        ),
        "skip_gold": options.skip_gold,
        "dry_run": options.dry_run,
        "use_cached_bronze": options.use_cached_bronze,
        "cached_bronze_path": options.cached_bronze_path,
    }
    payload.update(_filter_metadata(options.filter_ids, options.multi_filter_ids))
    return _without_none(payload)


def _resolved_run_type(option_value: str | None, result_value: str) -> str:
    return option_value or result_value


def _resolved_filter_column(column: str | None, field: str | None) -> str | None:
    return column or field


def _filter_metadata(
    filter_ids: Sequence[str] | None,
    multi_filter_ids: Mapping[str, Sequence[str]] | None,
) -> dict[str, Any]:  # Any: dynamic filter metadata payload
    ids = filter_ids or ()
    multi = multi_filter_ids or {}
    multi_counts = {key: len(values) for key, values in multi.items()}
    return {
        "filter_id_count": len(ids) if ids else None,
        "filter_id_hash": _hash_ids(ids) if ids else None,
        "multi_filter_id_counts": multi_counts or None,
    }


def _without_none(
    payload: Mapping[str, Any],  # Any: dynamic report payload
) -> dict[str, Any]:  # Any: filtered dynamic report payload
    return {key: value for key, value in payload.items() if value is not None}


def build_quarantine_block(
    result: RunResult,
    *,
    reasons_top_n: Sequence[Mapping[str, Any]],  # Any: reasons
) -> dict[str, Any] | None:  # Any: quarantine block
    """Aggregate quarantine-oriented reason counts when present."""
    quarantined = int(result.records_quarantined or 0)
    quarantine_reasons = [
        {
            "reason_code": item.get("reason_code"),
            "outcome": item.get("outcome"),
            "count": item.get("count"),
        }
        for item in reasons_top_n
        if item.get("outcome") == "quarantined"
    ]
    if quarantined <= 0 and not quarantine_reasons:
        return None
    return {
        "records_quarantined": quarantined,
        "top_reasons": quarantine_reasons,
    }


def build_dq_summary(
    result: RunResult,
    *,
    reasons_top_n: Sequence[Mapping[str, Any]],  # Any: reasons
) -> dict[str, Any] | None:  # Any: dq summary
    """Coarse DQ rollup from known quarantine/filter outcomes."""
    dq_reasons = [
        dict(item)
        for item in reasons_top_n
        if item.get("reason_family") == "dq"
        or str(item.get("reason_code", "")).upper().startswith("DQ_")
        or item.get("reason_code") == "SCHEMA_VALIDATION_FAILURE"
    ]
    filtered = int(result.records_filtered_out or 0)
    quarantined = int(result.records_quarantined or 0)
    if not dq_reasons and filtered <= 0 and quarantined <= 0:
        return None
    return {
        "records_filtered_out": filtered,
        "records_quarantined": quarantined,
        "reasons": dq_reasons,
    }


def build_schema_versions(
    *,
    reason_catalog_version: str,
    package_version: str | None = None,
    config_digest: str | None = None,
    execution_fingerprint: str | None = None,
    entity_contract_id: str | None = None,
) -> dict[str, Any]:  # Any: schema versions
    """Fingerprints available without inventing hashes."""
    payload: dict[str, Any] = {  # Any: schema versions
        "reason_catalog_version": reason_catalog_version,
    }
    if package_version:
        payload["bioetl_version"] = package_version
    if config_digest:
        payload["config_digest"] = config_digest
    if execution_fingerprint:
        payload["execution_fingerprint"] = execution_fingerprint
    if entity_contract_id:
        payload["entity_contract_id"] = entity_contract_id
    return payload


def build_stage_timings(
    timings: Mapping[str, float | int | None] | None,
) -> dict[str, Any] | None:  # Any: timings
    """Pass through stage durations only when at least one value is known."""
    if not timings:
        return None
    cleaned: dict[str, Any] = {}  # Any: timings
    for key, value in timings.items():
        if value is None:
            continue
        try:
            cleaned[str(key)] = float(value)
        except (TypeError, ValueError):
            continue
    return cleaned or None


def build_http_summary(
    summary: Mapping[str, Any] | None,  # Any: http summary
) -> dict[str, Any] | None:  # Any: http summary
    """Pass through HTTP aggregates when instrumented."""
    if not summary:
        return None
    allowed = (
        "request_count",
        "retry_count",
        "status_4xx",
        "status_5xx",
        "rate_limit_hits",
        "bytes_in",
        "bytes_out",
    )
    cleaned = {
        key: summary[key]
        for key in allowed
        if key in summary and summary[key] is not None
    }
    return cleaned or None


def _hash_ids(values: Sequence[str]) -> str:
    digest = hashlib.sha256()
    for value in sorted(str(item) for item in values):
        digest.update(value.encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()[:16]


def build_run_identity(
    result: RunResult,
    *,
    options: RunOptions | None,
    duration: float | None,
) -> dict[str, Any]:  # Any: report/json payload shape is dynamic
    identity: dict[str, Any] = {  # Any: report/json payload shape is dynamic
        "run_id": result.run_id,
        "manifest_id": result.manifest_id,
        "pipeline_name": result.pipeline_name,
        "provider": None,
        "entity": None,
        "run_type": result.run_type,
        "status": result.status.value,
        "started_at": (
            result.started_at.isoformat() if result.started_at is not None else None
        ),
        "completed_at": (
            result.completed_at.isoformat() if result.completed_at is not None else None
        ),
        "duration_seconds": duration,
        "workflow_id": options.workflow_id if options is not None else None,
        "workflow_run_id": options.workflow_run_id if options is not None else None,
        "workflow_step_id": options.workflow_step_id if options is not None else None,
    }
    if "_" in result.pipeline_name:
        provider, _sep, entity = result.pipeline_name.partition("_")
        identity["provider"] = provider or None
        identity["entity"] = entity or None
    return identity

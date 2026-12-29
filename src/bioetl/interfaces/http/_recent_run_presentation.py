"""Bounded, exact-run presentation for the Run Explorer table."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

from bioetl.application.services.evidence_location.resolver import (
    EvidenceLocationResolver,
)
from bioetl.interfaces.http.selected_run_status import load_selected_run_status

_PASSPORT_ROOT = (
    "https://github.com/SatoryKono/BioactivityDataAcquisition/blob/main/"
    "docs/04-reference/passports"
)
_VALUES = {"OK", "WARN", "ERROR", "INCOMPLETE", "N/A", "QUERY ERROR"}


def _status(value: object) -> str:
    """Missing assessment evidence is incomplete, never inferred progress or OK."""
    token = str(value)
    return token if token in _VALUES else "INCOMPLETE"


def _passport(kind: str, name: object) -> str:
    token = str(name or "").strip()
    if token in {"", "—", "N/A", "-"}:
        return ""
    return f"{_PASSPORT_ROOT}/{kind}/{quote(token.replace('_', '-'), safe='')}.md"


def _evidence_status(assessment: dict[str, object]) -> str:
    """Map verified saved evidence to the Saved Evidence column.

    ``N/A`` only marks legacy runs whose report never carried a
    ``selected_run_snapshot`` (``legacy_no_snapshot``): there is nothing
    verified to score. A run with a published snapshot is never ``N/A`` —
    failing artifact probes or incomplete evidence stay ``INCOMPLETE`` and
    only a fully passing, complete assessment becomes ``OK``.
    """
    availability = assessment.get("evidence_availability")
    if availability == "legacy_no_snapshot":
        return "N/A"
    if (
        assessment.get("verdict") in {"ERROR", "QUERY ERROR"}
        and availability != "AVAILABLE"
    ):
        return str(assessment["verdict"])
    artifacts = _artifact_checks(assessment.get("replay_checks"))
    if any(
        item.get("reason")
        in {"digest_mismatch", "artifact_path_escape", "artifact_record_invalid"}
        for item in artifacts
    ):
        return "ERROR"
    if not artifacts or any(item.get("result") != "pass" for item in artifacts):
        return "INCOMPLETE"
    return (
        "OK" if assessment.get("evidence_completeness") == "COMPLETE" else "INCOMPLETE"
    )


def _artifact_checks(checks: object) -> list[dict[str, object]]:
    """Select artifact-backed checks from a verified assessment."""
    return (
        [
            item
            for item in checks
            if isinstance(item, dict)
            and str(item.get("evidence_ref", "")).startswith("#/artifacts/")
        ]
        if isinstance(checks, list)
        else []
    )


def recent_run_presentation(
    row: dict[str, object],
    *,
    root: Path | None,
    manifest_port: object | None,
    resolver: EvidenceLocationResolver | None = None,
) -> dict[str, object]:
    """Reuse verified report/revision/artifact checks only for the bounded page.

    Column semantics (``N/A`` vs ``INCOMPLETE``):

    - ``saved_evidence_status`` — ``N/A`` only for legacy reports without a
      snapshot; snapshot-backed runs score ``OK``/``INCOMPLETE``/``ERROR``
      from verified artifact probes and evidence completeness.
    - ``replay_readiness_status`` — ``N/A`` for legacy runs and for
      ``UNSUPPORTED`` (outside the exact-replay family boundary), so a
      ``degraded_observable`` smoke is never misread as an error;
      ``INSUFFICIENT`` evidence stays ``INCOMPLETE``; ``ERROR`` requires a
      failed verdict with unavailable evidence or a blocked readiness.
    - ``data_quality_status`` — ``N/A`` only for legacy runs whose saved
      quality is unknown; scored runs keep the recorded verdict.
    """
    assessment = load_selected_run_status(
        pipeline=str(row["pipeline"]),
        run_id=str(row["run_id"]),
        root=root,
        manifest_port=manifest_port,
        resolver=resolver,
        recent_page=True,
    )
    quality = _quality_verdict(assessment.get("domains"))
    provider = _assessed_provider(
        assessment.get("provider_checks"), row.get("provider")
    )
    legacy = assessment.get("evidence_availability") == "legacy_no_snapshot"
    replay = _replay_status(assessment)
    return {
        "provider": provider or "N/A",
        "workflow_passport_url": _passport("workflows", row.get("workflow_id")),
        "pipeline_passport_url": _passport("pipelines", row["pipeline"]),
        "saved_evidence_status": _evidence_status(assessment),
        "data_quality_status": "N/A"
        if legacy and quality in {None, "UNKNOWN", "INCOMPLETE"}
        else _status(quality),
        "replay_readiness_status": "N/A" if legacy else replay,
    }


def _quality_verdict(domains: object) -> object:
    """Find the saved Data Quality verdict without inventing a default."""
    return (
        next(
            (
                item.get("verdict")
                for item in domains
                if isinstance(item, dict) and item.get("domain") == "Data Quality"
            ),
            None,
        )
        if isinstance(domains, list)
        else None
    )


def _assessed_provider(checks: object, provider: object) -> object:
    """Prefer the first recorded provider to the catalog fallback."""
    if isinstance(checks, list):
        provider = next(
            (
                item.get("provider")
                for item in checks
                if isinstance(item, dict)
                and item.get("provider") not in {None, "", "—"}
            ),
            provider,
        )
    return provider


def _replay_status(assessment: dict[str, object]) -> str:
    """Map saved replay readiness and unavailable evidence to the table status."""
    replay = {
        "READY": "OK",
        "BLOCKED": "ERROR",
        "INSUFFICIENT": "INCOMPLETE",
        "UNSUPPORTED": "N/A",
        "QUERY ERROR": "QUERY ERROR",
    }.get(str(assessment.get("replay_readiness_now")), "INCOMPLETE")
    if (
        assessment.get("verdict") == "ERROR"
        and assessment.get("evidence_availability") != "AVAILABLE"
    ):
        replay = "ERROR"
    return replay


def workflow_scope(row: dict[str, object]) -> str:
    """Dashboard scope token for one recent-run row."""
    workflow_id = row.get("workflow_id")
    if workflow_id in {None, "", "—"}:
        return "$__all"
    return str(workflow_id)


def apply_recent_presentation(
    item: dict[str, object],
    root: Path | None,
    manifest_port: object | None,
    resolver: EvidenceLocationResolver | None,
) -> None:
    """Attach exact-run presentation fields for one bounded-page row."""
    item.update(
        recent_run_presentation(
            item, root=root, manifest_port=manifest_port, resolver=resolver
        )
    )


TERMINAL_STATUSES = frozenset(
    {"success", "failed", "fail", "partial", "shutdown", "dry_run"}
)


def run_timestamp(value: object) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    return (
        parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    )


def _round_nonneg_half_up(value: float) -> int:
    """Round a non-negative value half away from zero (not banker's rounding)."""
    return int(value + 0.5)


def format_compact_duration(seconds: float) -> str:
    """Format a non-negative age as compact duration with spaced units."""
    total = max(0, _round_nonneg_half_up(seconds))
    hours, remainder = divmod(total, 3600)
    if hours:
        minutes = _round_nonneg_half_up(remainder / 60)
        if minutes == 60:
            hours += 1
            minutes = 0
        if minutes:
            return f"{hours} h {minutes} m"
        return f"{hours} h"
    minutes, secs = divmod(remainder, 60)
    if minutes and secs:
        return f"{minutes} m {secs} s"
    if minutes:
        return f"{minutes} m"
    return f"{secs} s"


def _event_age_display(
    row: dict[str, object], now: datetime, last: datetime, minimum: datetime
) -> str:
    if row.get("status") in TERMINAL_STATUSES:
        last = run_timestamp(row.get("completed_at"))
    if minimum < last <= now:
        return format_compact_duration((now - last).total_seconds())
    return "UNKNOWN"


RECENT_TIMING_FIELDS = (
    "duration_seconds",
    "duration_display",
    "last_event_age_seconds",
    "event_age_display",
)


def refresh_recent_timing(
    row: dict[str, object],
    *,
    now: datetime,
) -> dict[str, object]:
    """Return one recent row with ages measured at ``now``."""
    refreshed = dict(row)
    for key in RECENT_TIMING_FIELDS:
        refreshed.pop(key, None)
    refreshed.update(timing_fields(refreshed, now))
    return refreshed


def apply_unverified_report_status(
    merged: dict[str, object],
    row: dict[str, object],
    catalog: dict[str, object],
    terminal_event_type: object,
) -> None:
    """Keep report status only when the indexed identity check passed."""
    identity_check = row.get("identity_check")
    if identity_check in {None, "", "ok"}:
        merged["status_source"] = row.get("status_source") or "report_identity"
        return
    if terminal_event_type is not None:
        merged["status"] = catalog["status"]
        merged["processing_status"] = catalog["processing_status"]
        merged["completed_at"] = catalog["completed_at"]
        merged["status_source"] = (
            catalog.get("completed_at_source") or "run_ledger_terminal_event"
        )
        return
    merged["status"] = row.get("status")
    merged["processing_status"] = row.get("processing_status")
    merged["status_source"] = identity_check
    merged["completed_at"] = None


def timing_fields(row: dict[str, object], now: datetime) -> dict[str, object]:
    """Use event timestamps, never file mtime or scrape time, for elapsed values."""
    minimum = datetime.min.replace(tzinfo=UTC)
    start, end = (
        run_timestamp(row.get("started_at")),
        run_timestamp(row.get("completed_at")),
    )
    last = run_timestamp(row.get("last_event_at"))
    duration = None
    if start != minimum and end >= start and end != minimum:
        duration = (end - start).total_seconds()
    last_event_age = None
    event = end if row.get("status") in TERMINAL_STATUSES else last
    if minimum < event <= now:
        last_event_age = (now - event).total_seconds()
    return {
        "duration_seconds": duration,
        "duration_display": (
            format_compact_duration(duration) if duration is not None else None
        ),
        "last_event_age_seconds": last_event_age,
        "event_age_display": _event_age_display(row, now, last, minimum),
    }


def apply_report_link_status(item: dict[str, object]) -> None:
    """Reflect identity and scope errors without overriding terminal events."""
    report_state = str(item.get("report_state", ""))
    identity_error = {
        "REPORT IDENTITY MISMATCH": "identity_mismatch",
        "UNSUPPORTED REPORT SCHEMA": "unsupported_schema",
    }.get(report_state)
    if identity_error:
        item["identity_check"] = identity_error
        if item.get("status_source") != "run_ledger_terminal_event":
            item.update(
                status=report_state,
                processing_status=report_state,
                status_source=identity_error,
                completed_at=None,
            )
    if item.get("scope_conflicts"):
        item["report_label"] = f"SCOPE CONFLICT · {item['report_label']}"


def present_recent_rows(
    items: list[dict[str, object]],
    present: Callable[[dict[str, object]], None],
    *,
    background: bool,
) -> None:
    """Run independent checks in parallel only for the bounded snapshot page."""
    if not background:
        for row in items:
            present(row)
        return
    # Composite reports can contain tens of thousands of artifacts. Read those
    # and unclassified launches serially, after the ordinary readers exit.
    ordinary = []
    deferred = []
    for row in items:
        if row.get("run_type") in ("backfill", "incremental", "rebuild") and not str(
            row["pipeline"]
        ).startswith("composite_"):
            ordinary.append(row)
        else:
            deferred.append(row)
    if len(ordinary) < 2:
        for row in items:
            present(row)
        return
    # Each job owns one pre-ranked row. A failed read propagates only after
    # joining the pool, so the publisher cannot expose a partial generation.
    with ThreadPoolExecutor(max_workers=3) as pool:
        tasks = [pool.submit(copy_context().run, present, row) for row in ordinary]
        for task in tasks:
            task.result()
    for row in deferred:
        present(row)

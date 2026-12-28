"""Per-server snapshots for default and filtered Run Explorer pages.

The background scan owns catalog and report-index reads. A default browse
request recomputes event ages from the request clock and does not start a
second full index scan while a snapshot is already published.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import lru_cache
from typing import Protocol

from bioetl.application.runtime_clock import current_utc_time
from bioetl.application.services.evidence_location.resolver import (
    EvidenceLocationResolver,
)
from bioetl.domain.ports import RunLedgerPort, RunManifestPort, RunReportStorePort
from bioetl.interfaces.http import run_report_ops
from bioetl.interfaces.http._control_plane_selector_filters import row_matches_scope
from bioetl.interfaces.http._selected_run_unavailable import bind_runtime_source_id
from bioetl.interfaces.http.recent_pipeline_runs import (
    RECENT_TIMING_FIELDS,
    _present_page,
    _scope,
    list_recent_pipeline_runs,
    refresh_recent_timing,
)
from bioetl.interfaces.http.report_root_config import report_root_readiness_check
from bioetl.interfaces.http.run_report_index import _concrete_run_id

DEFAULT_RECENT_LIMIT = 20
RUN_EXPLORER_SNAPSHOT_INTERVAL_SECONDS = 1.0
_REFRESH_ERRORS = (OSError, RuntimeError, TypeError, ValueError, KeyError)


class _SnapshotSource(Protocol):
    @property
    def _run_report_store(self) -> RunReportStorePort: ...

    @property
    def _run_manifest_port(self) -> RunManifestPort | None: ...

    @property
    def _run_ledger_port(self) -> RunLedgerPort | None: ...

    @property
    def _evidence_location_resolver(self) -> EvidenceLocationResolver | None: ...


# A Docker bind-mounted catalog scan can exceed 30s. Retain the last
# completed generation for at most one Run Explorer refresh interval.
_SCOPED_MAX_AGE_SECONDS = 60.0
_SCOPED_WORKERS = 4
type _Row = dict[str, object]


def _matches_source(meta: _Row) -> bool:
    """Compare the live report root with the source that produced this page."""
    root = run_report_ops._effective_root(None)
    if root.as_posix() != meta.get("report_root"):
        return False
    health = report_root_readiness_check(root=root)
    return health.get("layout_status") == meta.get("marker_status") and all(
        health.get(key) == meta.get(key)
        for key in (
            "source_identity_status",
            "source_identity_actual",
            "source_identity_expected",
            "source_identity_state",
        )
    )


class _ScopedPages:
    """One server's ranked catalog and bounded presentation cache per refresh."""

    def __init__(
        self,
        rows: list[_Row],
        payload: _Row,
        manifest_port: RunManifestPort,
        resolver: EvidenceLocationResolver | None,
    ) -> None:
        self._rows = rows
        self._meta = {k: v for k, v in payload.items() if k != "items"}
        self._pipelines: dict[str, list[int]] = {}
        for index, row in enumerate(rows):
            self._pipelines.setdefault(str(row["pipeline"]), []).append(index)
        self._deadline = time.monotonic() + _SCOPED_MAX_AGE_SECONDS

        root = run_report_ops._effective_root(None)

        def present(index: int, _revision: tuple[int, ...]) -> _Row:
            row = dict(rows[index])
            _present_page(
                [row], root, manifest_port, current_utc_time(), None, resolver
            )
            return row

        cached = lru_cache(maxsize=128)(present)

        def checked_row(index: int) -> _Row:
            row = rows[index]
            # A report can be republished between two catalog refreshes.
            # Invalidate the projection on replacement or revision changes.
            try:
                path, markdown = run_report_ops._validated_artifact_paths(
                    str(row["pipeline"]),
                    str(row["run_id"]),
                    "pipeline_run_report_md",
                    root,
                )
                info = path.stat()
                revision = (
                    info.st_ino,
                    info.st_mtime_ns,
                    info.st_size,
                    markdown.stat().st_mtime_ns if markdown.is_file() else 0,
                    (path.parent / "status-revisions").stat().st_mtime_ns
                    if (path.parent / "status-revisions").is_dir()
                    else 0,
                )
            except (OSError, ValueError):
                # Missing or rejected artifacts use the live link checks.
                # Never reuse a cached URL after path validation fails.
                return present(index, ())
            return cached(index, revision)

        self._present: Callable[[int], _Row] = checked_row

    def read(
        self,
        pipelines: tuple[str, ...],
        workflows: tuple[str, ...],
        run_types: tuple[str, ...],
        limit: int,
    ) -> _Row | None:
        """Read only matching rows, retaining the fleet ordering before limiting."""
        if time.monotonic() >= self._deadline:
            return None
        if (
            self._meta.get("marker_status") != "healthy"
            or self._meta.get("source_identity_status") != "healthy"
            or not _matches_source(self._meta)
        ):
            return None
        return self._page(pipelines, workflows, run_types, limit)

    def _page(
        self,
        pipelines: tuple[str, ...],
        workflows: tuple[str, ...],
        run_types: tuple[str, ...],
        limit: int,
    ) -> _Row | None:
        indices = (
            self._pipelines.get(pipelines[0], [])
            if len(pipelines) == 1
            else range(len(self._rows))
        )
        page = []
        for index in indices:
            row = self._rows[index]
            if pipelines and row["pipeline"] not in pipelines:
                continue
            if not row_matches_scope(
                row, workflows=workflows, run_types=run_types, lookup_run_id=""
            ):
                continue
            page.append(index)
            if len(page) == limit:
                break
        if not page:
            # A newly published run might not have made this snapshot yet.
            return None
        with ThreadPoolExecutor(max_workers=_SCOPED_WORKERS) as pool:
            presented = list(pool.map(self._present, page))
        now = current_utc_time()
        items = [refresh_recent_timing(row, now=now) for row in presented]
        return {**self._meta, "items": items, "count": len(items)}


class RunExplorerSnapshotCache:
    """Last successful default browse payload, without frozen event ages."""

    def __init__(self) -> None:
        self._stored: dict[str, object] | None = None
        self._scoped: _ScopedPages | None = None
        self._read_lock = asyncio.Lock()
        self._refreshing: asyncio.Event | None = None
        self._deadline: float | None = None

    def _refresh_failed(self) -> None:
        self._scoped = None
        if self._stored and self._stored.get("index_state") in {"ok", "valid_empty"}:
            self._stored.update(
                index_state="stale",
                index_state_message="Refresh failed. Showing the last successful scan.",
                refresh_error="catalog_refresh_failed",
            )

    async def read_scoped(
        self,
        *,
        pipeline: str | None,
        workflow: str | None,
        run_type: str | None,
        run_id: str | None,
        lookup_run_id: str | None,
        limit: int,
    ) -> _Row | None:
        """Use the last full ordering only for bounded, non-exact browse requests."""
        scope = (_scope(pipeline), _scope(workflow), _scope(run_type))
        if (
            _concrete_run_id(run_id) is not None
            or (lookup_run_id or "").strip()
            or not 1 <= limit <= DEFAULT_RECENT_LIMIT
        ):
            return None
        if not any(scope):
            # A default browse missed the hot page. Join this one generation
            # without blocking the event loop or cancelling the owner's scan.
            pending = self._refreshing
            if pending is not None:
                await pending.wait()
            # Publication may also have won the race with the first read.
            return await asyncio.to_thread(_first_page, self, limit)
        # Serialize cold pages per server so concurrent requests share work
        # and never multiply the number of artifact readers.
        async with self._read_lock:
            if self._scoped is None:
                return None
            return await asyncio.to_thread(self._scoped.read, *scope, limit)

    def materialize(self, *, now: datetime | None = None) -> dict[str, object] | None:
        """Recheck the source off the event loop before copying a cached page."""
        stored = self._stored
        if stored is None or (
            self._deadline is not None and time.monotonic() >= self._deadline
        ):
            return None
        if "report_root" in stored and not _matches_source(stored):
            return None
        if stored is not self._stored:
            return None
        payload = dict(stored)
        items = payload.get("items")
        if payload.get("order_by") != "started_at_desc" or not isinstance(items, list):
            return payload
        observed = now if now is not None else current_utc_time()
        payload["items"] = [
            refresh_recent_timing(item, now=observed)
            if isinstance(item, dict)
            else item
            for item in items
        ]
        return payload

    async def refresh_once(self, source: _SnapshotSource) -> None:
        """Replace the snapshot from one catalog scan, keeping the last good page."""
        if self._refreshing is not None:
            await self._refreshing.wait()
            return
        pending = self._refreshing = asyncio.Event()
        try:
            await self._publish(source)
        finally:
            self._refreshing = None
            pending.set()

    async def _publish(self, source: _SnapshotSource) -> None:
        manifest_port = source._run_manifest_port
        if manifest_port is None:
            self._refresh_failed()
            return
        ranked_rows: list[_Row] = []
        try:
            resolver = bind_runtime_source_id(
                getattr(source, "_evidence_location_resolver", None),
                getattr(source, "_runtime_source_id", None),
            )
            payload = await asyncio.to_thread(
                list_recent_pipeline_runs,
                pipeline=".*",
                workflow=".*",
                run_type=".*",
                selected_run_id="-",
                lookup_run_id=None,
                limit=DEFAULT_RECENT_LIMIT,
                manifest_port=manifest_port,
                ledger_port=source._run_ledger_port,
                store=source._run_report_store,
                resolver=resolver,
                ranked_rows=ranked_rows,
            )
            scoped = (
                _ScopedPages(ranked_rows, payload, manifest_port, resolver)
                if ranked_rows and payload.get("index_state") == "ok"
                else None
            )
        except _REFRESH_ERRORS:
            self._refresh_failed()
            return
        self._deadline = time.monotonic() + _SCOPED_MAX_AGE_SECONDS
        self._stored = _without_timing(payload)
        if payload.get("index_state") in {"ok", "valid_empty"}:
            self._stored.update(
                snapshot_last_success_at=current_utc_time().isoformat(),
                snapshot_max_age_seconds=_SCOPED_MAX_AGE_SECONDS,
            )
        self._scoped = scoped


def is_default_recent_browse(
    *,
    view: str | None,
    limit: int,
    pipeline: str | None,
    workflow: str | None,
    run_type: str | None,
    run_id: str | None,
    lookup_run_id: str | None,
) -> bool:
    """Match unscoped browse requests covered completely by the bounded snapshot."""
    if view != "recent" or not 1 <= limit <= DEFAULT_RECENT_LIMIT:
        return False
    if _concrete_run_id(run_id) is not None or (lookup_run_id or "").strip():
        return False
    return not (_scope(pipeline) or _scope(workflow) or _scope(run_type))


def take_default_recent_snapshot(
    cache: object,
    *,
    view: str | None,
    limit: int,
    pipeline: str | None,
    workflow: str | None,
    run_type: str | None,
    run_id: str | None,
    lookup_run_id: str | None,
) -> dict[str, object] | None:
    """Return a request-timed page when ``cache`` already holds the default browse."""
    if not isinstance(cache, RunExplorerSnapshotCache):
        return None
    if not is_default_recent_browse(
        view=view,
        limit=limit,
        pipeline=pipeline,
        workflow=workflow,
        run_type=run_type,
        run_id=run_id,
        lookup_run_id=lookup_run_id,
    ):
        return None
    return _first_page(cache, limit)


def _first_page(cache: RunExplorerSnapshotCache, limit: int) -> _Row | None:
    payload = cache.materialize()
    items = payload.get("items") if payload is not None else None
    if payload is not None and isinstance(items, list):
        payload["items"] = items[:limit]
        if payload.get("count") != 0:  # Diagnostic rows are not launches.
            payload["count"] = min(limit, len(items))
    return payload


async def run_periodic_run_explorer_snapshot(
    cache: RunExplorerSnapshotCache,
    source: _SnapshotSource,
    *,
    interval_seconds: float = RUN_EXPLORER_SNAPSHOT_INTERVAL_SECONDS,
) -> None:
    """Keep the normal cadence and let the disk recover after a slow scan."""
    while True:
        started = time.monotonic()
        await cache.refresh_once(source)
        elapsed = time.monotonic() - started
        remaining = interval_seconds - elapsed
        await asyncio.sleep(remaining if remaining > 0 else interval_seconds)


async def stop_run_explorer_snapshot(task: asyncio.Task[None] | None) -> None:
    """Cancel and join the optional snapshot task."""
    if task is None:
        return
    _ = task.cancel()

    async def _join_snapshot() -> None:
        await asyncio.gather(task, return_exceptions=True)
        if not task.cancelled():
            task.result()

    joined = asyncio.create_task(_join_snapshot())
    try:
        # Shield the join so a cancellation of this caller cannot cancel the
        # child again while that child is still inside its own cleanup.
        await asyncio.shield(joined)
    except asyncio.CancelledError:
        while not joined.done():
            try:
                await asyncio.shield(joined)
            except asyncio.CancelledError:  # NOSONAR python:S7497 - re-raised below
                continue
        joined.result()
        raise


def _without_timing(payload: dict[str, object]) -> dict[str, object]:
    stored = dict(payload)
    items = stored.get("items")
    if not isinstance(items, list):
        return stored
    stripped: list[object] = []
    for item in items:
        if not isinstance(item, dict):
            stripped.append(item)
            continue
        row = dict(item)
        for key in RECENT_TIMING_FIELDS:
            row.pop(key, None)
        stripped.append(row)
    stored["items"] = stripped
    return stored


__all__ = [
    "DEFAULT_RECENT_LIMIT",
    "RUN_EXPLORER_SNAPSHOT_INTERVAL_SECONDS",
    "RunExplorerSnapshotCache",
    "is_default_recent_browse",
    "run_periodic_run_explorer_snapshot",
    "stop_run_explorer_snapshot",
    "take_default_recent_snapshot",
]

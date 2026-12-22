"""Read/list/diff/prune helpers for persisted run reports."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from bioetl.application.services.run_reports._report_diff_support import (
    diff_pipeline_reports as diff_pipeline_reports,
)
from bioetl.application.services.run_reports.paths import (
    pipeline_index_identity_check,
    read_identity_snapshot,
    resolve_report_root,
)
from bioetl.application.services.run_reports.writer import _safe_segment
from bioetl.domain.ports import RunReportStorePort


@dataclass(frozen=True, slots=True)
class ReportIndexEntry:
    """One discovered run report."""

    kind: str
    owner: str
    run_id: str
    json_path: Path
    markdown_path: Path | None
    status: str | None
    started_at: str | None
    completed_at: str | None
    mtime: float
    workflow_id: str | None = None
    workflow_run_id: str | None = None
    run_type: str | None = None
    identity_snapshot: dict[str, object] | None = None
    schema_version: str | None = None
    identity_check: str = "ok"


@dataclass(frozen=True, slots=True)
class ReportIndexScanResult:
    """Discovered reports plus count of non-ENOENT metadata/directory read errors."""

    entries: list[ReportIndexEntry]
    read_error_count: int = 0


def _root(root: Path | None) -> Path:
    return resolve_report_root(root=root)


def load_latest_pointer(
    *, kind: str, owner: str, root: Path | None = None, store: RunReportStorePort
) -> dict[str, Any] | None:  # Any: latest pointer
    base = _root(root) / kind / _safe_segment(owner) / "_latest.json"
    if not store.is_file(str(base)):
        return None
    try:
        payload = json.loads(store.read_text(str(base)))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def load_pipeline_report(
    *,
    pipeline_name: str,
    run_id: str | None = None,
    latest: bool = False,
    root: Path | None = None,
    store: RunReportStorePort,
) -> dict[str, Any] | None:  # Any: report payload
    base = _root(root)
    if latest or run_id is None:
        return _load_latest_report(
            kind="pipeline", owner=pipeline_name, root=base, store=store
        )
    path = (
        base
        / "pipeline"
        / _safe_segment(pipeline_name)
        / _safe_segment(run_id)
        / "pipeline-run-report.json"
    )
    return _load_json_dict(path, store=store)


def load_workflow_report(
    *,
    workflow_name: str,
    workflow_run_id: str | None = None,
    latest: bool = False,
    root: Path | None = None,
    store: RunReportStorePort,
) -> dict[str, Any] | None:  # Any: report payload
    base = _root(root)
    if latest or workflow_run_id is None:
        return _load_latest_report(
            kind="workflow", owner=workflow_name, root=base, store=store
        )
    path = (
        base
        / "workflow"
        / _safe_segment(workflow_name)
        / _safe_segment(workflow_run_id)
        / "workflow-run-report.json"
    )
    return _load_json_dict(path, store=store)


def _load_latest_report(
    *, kind: str, owner: str, root: Path, store: RunReportStorePort
) -> dict[str, Any] | None:  # Any: decoded report payload
    pointer = load_latest_pointer(kind=kind, owner=owner, root=root, store=store)
    if pointer is None:
        return None
    return _load_json_dict(Path(str(pointer.get("json_path") or "")), store=store)


def _load_json_dict(
    path: Path, *, store: RunReportStorePort
) -> dict[str, Any] | None:  # Any: decoded JSON object
    if not store.is_file(str(path)):
        return None
    try:
        payload = json.loads(store.read_text(str(path)))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def scan_pipeline_reports(
    *,
    pipeline_name: str | None = None,
    limit: int | None = 20,
    root: Path | None = None,
    store: RunReportStorePort,
    include_markdown: bool = True,
    lookup_run_id: str | None = None,
) -> ReportIndexScanResult:
    """Scan pipeline reports and track non-ENOENT metadata read errors."""
    return _scan_reports(
        kind="pipeline",
        owner=pipeline_name,
        limit=limit,
        root=root,
        store=store,
        include_markdown=include_markdown,
        lookup_run_id=lookup_run_id,
    )


def list_pipeline_reports(
    *,
    pipeline_name: str | None = None,
    limit: int | None = 20,
    root: Path | None = None,
    store: RunReportStorePort,
    include_markdown: bool = True,
    lookup_run_id: str | None = None,
) -> list[ReportIndexEntry]:
    """List pipeline report identities, optionally probing only one run ID."""
    return scan_pipeline_reports(
        pipeline_name=pipeline_name,
        limit=limit,
        root=root,
        store=store,
        include_markdown=include_markdown,
        lookup_run_id=lookup_run_id,
    ).entries


def has_pipeline_reports(
    *, pipeline_name: str | None, root: Path, store: RunReportStorePort
) -> bool:
    """Check whether the report scope has any artifact without reading its body."""
    base = root / "pipeline"
    try:
        if not store.is_dir(str(base)):
            return False
    except OSError:
        return False
    candidates = _iter_report_candidates(
        base=base,
        kind="pipeline",
        owner=pipeline_name,
        store=store,
        require_mtime=False,
    )
    return next(candidates, None) is not None


def scan_workflow_reports(
    *,
    workflow_name: str | None = None,
    limit: int = 20,
    root: Path | None = None,
    store: RunReportStorePort,
) -> ReportIndexScanResult:
    """Scan workflow reports and track non-ENOENT metadata read errors."""
    return _scan_reports(
        kind="workflow", owner=workflow_name, limit=limit, root=root, store=store
    )


def list_workflow_reports(
    *,
    workflow_name: str | None = None,
    limit: int = 20,
    root: Path | None = None,
    store: RunReportStorePort,
) -> list[ReportIndexEntry]:
    return scan_workflow_reports(
        workflow_name=workflow_name, limit=limit, root=root, store=store
    ).entries


def _scan_reports(
    *,
    kind: str,
    owner: str | None,
    limit: int | None,
    root: Path | None,
    store: RunReportStorePort,
    include_markdown: bool = True,
    lookup_run_id: str | None = None,
) -> ReportIndexScanResult:
    """List newest reports by mtime first; skip mtime on exact run lookups."""
    base = _root(root) / kind
    try:
        if not store.is_dir(str(base)):
            return ReportIndexScanResult(entries=[])
    except FileNotFoundError:
        return ReportIndexScanResult(entries=[])
    except OSError:
        return ReportIndexScanResult(entries=[], read_error_count=1)
    read_errors = [0]
    require_mtime = lookup_run_id is None
    candidates = _collect_report_candidates(
        base=base,
        kind=kind,
        owner=owner,
        store=store,
        lookup_run_id=lookup_run_id,
        require_mtime=require_mtime,
        read_errors=read_errors,
    )
    if require_mtime:
        candidates.sort(key=lambda item: item[0], reverse=True)
    entries = [
        _build_report_index_entry(
            kind=kind,
            mtime=mtime,
            owner_name=owner_name,
            run_dir=run_dir,
            json_path=json_path,
            store=store,
            include_markdown=include_markdown,
        )
        for mtime, owner_name, run_dir, json_path in _limit_report_candidates(
            candidates,
            limit,
        )
    ]
    return ReportIndexScanResult(entries=entries, read_error_count=read_errors[0])


def _limit_report_candidates(
    candidates: list[tuple[float, str, Path, Path]],
    limit: int | None,
) -> list[tuple[float, str, Path, Path]]:
    """Return an optional ranked prefix without imposing a retention cap."""
    if limit is None:
        return candidates
    return candidates[: max(0, limit)]


def _collect_report_candidates(
    *,
    base: Path,
    kind: str,
    owner: str | None,
    store: RunReportStorePort,
    lookup_run_id: str | None = None,
    require_mtime: bool = True,
    read_errors: list[int] | None = None,
) -> list[tuple[float, str, Path, Path]]:
    return list(
        _iter_report_candidates(
            base=base,
            kind=kind,
            owner=owner,
            store=store,
            lookup_run_id=lookup_run_id,
            require_mtime=require_mtime,
            read_errors=read_errors,
        )
    )


def _record_read_error(read_errors: list[int] | None) -> None:
    if read_errors is not None:
        read_errors[0] += 1


def _safe_owner_run_dirs(
    owner_dir: Path,
    direct_run_id: str | None,
    store: RunReportStorePort,
    read_errors: list[int] | None,
) -> list[Path]:
    try:
        if not store.is_dir(str(owner_dir)):
            return []
        if direct_run_id is not None:
            return [owner_dir / direct_run_id]
        return [Path(location) for location in store.iterdir(str(owner_dir))]
    except FileNotFoundError:
        return []
    except OSError:
        _record_read_error(read_errors)
        return []


def _iter_report_candidates(
    *,
    base: Path,
    kind: str,
    owner: str | None,
    store: RunReportStorePort,
    lookup_run_id: str | None = None,
    require_mtime: bool = True,
    read_errors: list[int] | None = None,
) -> Iterator[tuple[float, str, Path, Path]]:
    """Yield report paths without hydrating report payloads."""
    report_name = f"{kind}-run-report.json"
    direct_run_id = _canonical_report_run_id(lookup_run_id)
    for owner_dir in _owner_directories(
        base, owner, store=store, read_errors=read_errors
    ):
        for run_dir in _safe_owner_run_dirs(
            owner_dir, direct_run_id, store, read_errors
        ):
            result = _mtime_report_candidate(
                run_dir,
                report_name,
                lookup_run_id,
                store,
                require_mtime=require_mtime,
                read_errors=read_errors,
            )
            if result is not None:
                mtime, json_path = result
                yield mtime, owner_dir.name, run_dir, json_path


def _mtime_report_candidate(
    run_dir: Path,
    report_name: str,
    lookup_run_id: str | None,
    store: RunReportStorePort,
    *,
    require_mtime: bool = True,
    read_errors: list[int] | None = None,
) -> tuple[float, Path] | None:
    """Check a single directory and obtain its report ordering key."""
    if run_dir.name.startswith(".") or (
        lookup_run_id is not None and run_dir.name != lookup_run_id
    ):
        return None
    json_path = run_dir / report_name
    try:
        if not store.is_dir(str(run_dir)) or not store.is_file(str(json_path)):
            return None
    except FileNotFoundError:
        return None
    except OSError:
        _record_read_error(read_errors)
        return None
    if not require_mtime:
        return 0.0, json_path
    try:
        return store.mtime(str(json_path)), json_path
    except FileNotFoundError:
        return None
    except OSError:
        _record_read_error(read_errors)
        return None


def _canonical_report_run_id(run_id: str | None) -> str | None:
    """Use direct paths only for IDs written by the current run ID contract."""
    if run_id is None:
        return None
    try:
        canonical = str(UUID(run_id))
    except ValueError:
        return None
    return canonical if canonical == run_id else None


def _build_report_index_entry(
    *,
    kind: str,
    mtime: float,
    owner_name: str,
    run_dir: Path,
    json_path: Path,
    store: RunReportStorePort,
    include_markdown: bool = True,
) -> ReportIndexEntry:
    """Hydrate one ranked report candidate."""
    meta, identity, schema = read_identity_snapshot(json_path, store=store)
    identity_check = pipeline_index_identity_check(
        kind, owner_name, run_dir.name, identity, schema
    )
    md_path = run_dir / f"{kind}-run-report.md"
    return ReportIndexEntry(
        kind=kind,
        owner=owner_name,
        run_id=run_dir.name,
        json_path=json_path,
        markdown_path=md_path
        if include_markdown and store.is_file(str(md_path))
        else None,
        status=meta.status,
        started_at=meta.started_at,
        completed_at=meta.completed_at,
        mtime=mtime,
        workflow_id=meta.workflow_id if kind == "pipeline" else None,
        workflow_run_id=meta.workflow_run_id if kind == "pipeline" else None,
        run_type=meta.run_type if kind == "pipeline" else None,
        identity_snapshot=identity,
        schema_version=schema,
        identity_check=identity_check,
    )


def _owner_directories(
    base: Path,
    owner: str | None,
    *,
    store: RunReportStorePort,
    read_errors: list[int] | None = None,
) -> list[Path]:
    if owner:
        return [base / _safe_segment(owner)]
    try:
        entries = [Path(location) for location in store.iterdir(str(base))]
    except FileNotFoundError:
        return []
    except OSError:
        _record_read_error(read_errors)
        return []
    dirs: list[Path] = []
    for path in entries:
        try:
            if store.is_dir(str(path)):
                dirs.append(path)
        except FileNotFoundError:
            continue
        except OSError:
            _record_read_error(read_errors)
    return dirs


def prune_reports(
    *,
    kind: str,
    owner: str | None = None,
    max_count: int | None = None,
    max_age_days: int | None = None,
    now: datetime | None = None,
    root: Path | None = None,
    dry_run: bool = True,
    store: RunReportStorePort,
) -> list[str]:
    """Delete old report directories. Returns removed paths (or candidates if dry_run)."""
    _validate_prune_options(kind, max_count, max_age_days, now)
    entries = _reports_for_prune(kind, owner, root, store=store)
    victims = _prune_candidates(entries, max_count, max_age_days, now)
    return _remove_report_directories(victims, dry_run=dry_run, store=store)


def _validate_prune_options(
    kind: str,
    max_count: int | None,
    max_age_days: int | None,
    now: datetime | None,
) -> None:
    if kind not in {"pipeline", "workflow"}:
        raise ValueError("kind must be 'pipeline' or 'workflow'")
    if max_count is None and max_age_days is None:
        raise ValueError("provide max_count and/or max_age_days")
    if max_age_days is not None and now is None:
        raise ValueError("now is required when max_age_days is provided")


def _reports_for_prune(
    kind: str, owner: str | None, root: Path | None, *, store: RunReportStorePort
) -> list[ReportIndexEntry]:
    return _scan_reports(
        kind=kind, owner=owner, limit=None, root=root, store=store
    ).entries


def _prune_candidates(
    entries: list[ReportIndexEntry],
    max_count: int | None,
    max_age_days: int | None,
    now: datetime | None,
) -> list[ReportIndexEntry]:
    """Select victims from entries sorted by modification time descending."""
    victims: list[ReportIndexEntry] = []
    if max_age_days is not None and now is not None:
        cutoff = now.astimezone(UTC).timestamp() - (max_age_days * 86400)
        victims.extend(item for item in entries if item.mtime < cutoff)
    if max_count is not None:
        victims.extend(entries[max_count:])
    return victims


def _remove_report_directories(
    victims: list[ReportIndexEntry], *, dry_run: bool, store: RunReportStorePort
) -> list[str]:
    seen: set[Path] = set()
    removed: list[str] = []
    for item in victims:
        directory = item.json_path.parent
        if directory in seen:
            continue
        seen.add(directory)
        removed.append(str(directory.as_posix()))
        if not dry_run:
            store.remove_tree(str(directory), root=str(directory.parent.parent.parent))
    return removed

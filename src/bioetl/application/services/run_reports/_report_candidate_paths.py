"""Report candidate metadata lookup through the caller-owned store."""

from __future__ import annotations

from pathlib import Path

from bioetl.domain.ports import RunReportStorePort


def mtime_report_candidate(
    run_dir: Path,
    report_name: str,
    lookup_run_id: str | None,
    store: RunReportStorePort,
    *,
    strict_mtime: bool = False,
) -> tuple[float, Path] | None:
    """Check a single directory and obtain its report ordering key."""
    if run_dir.name.startswith(".") or (
        lookup_run_id is not None and run_dir.name != lookup_run_id
    ):
        return None
    json_path = run_dir / report_name
    if not store.is_dir(str(run_dir)) or not store.is_file(str(json_path)):
        return None
    try:
        return store.mtime(str(json_path)), json_path
    except FileNotFoundError:
        return None
    except OSError as exc:
        if strict_mtime:
            raise RuntimeError("Run report index metadata could not be read") from exc
        return None

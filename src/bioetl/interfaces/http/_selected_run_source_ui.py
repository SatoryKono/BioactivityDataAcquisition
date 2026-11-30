"""F-03 operator labels for selected-run source failures (distinct from verdict)."""

from __future__ import annotations

from bioetl.interfaces.http._selected_run_a2_resolve import CATALOG_UNAVAILABLE_REASON

_QUERY_ERROR = "QUERY ERROR"
_SELECT_RUN = "SELECT RUN"
_NO_RUNS = "NO RUNS"
_GAP_STATES = frozenset({_SELECT_RUN, _NO_RUNS})

SOURCE_TIMEOUT = "SOURCE TIMEOUT"
SOURCE_ERROR = "SOURCE ERROR"
SOURCE_QUEUE = "SOURCE QUEUE"

_SOURCE_TIMEOUT_REASONS = frozenset({"deadline_exceeded"})
_SOURCE_QUEUE_REASONS = frozenset({"capacity_exhausted", "shutting_down"})
_SOURCE_FAILURE_REASONS = frozenset(
    {
        "deadline_exceeded",
        "capacity_exhausted",
        "shutting_down",
        "request_failed",
        "evidence_read_failed",
        CATALOG_UNAVAILABLE_REASON,
    }
)
_HTTP_DISPOSITION_BY_REASON: dict[str, int] = {
    "capacity_exhausted": 503,
    "shutting_down": 503,
    "deadline_exceeded": 504,
}


def is_source_failure_reason(reason: str) -> bool:
    """True when ``reason`` names a transport/capacity source failure."""
    return reason in _SOURCE_FAILURE_REASONS


def http_disposition_for_reason(reason: str) -> int:
    """Intended HTTP status for a source-failure reason (payload disposition)."""
    return _HTTP_DISPOSITION_BY_REASON.get(reason, 200)


def source_ui_status(state: str, reason: str) -> str:
    """Map gap/source frames onto TIMEOUT / QUEUE / ERROR without changing verdict."""
    if state in _GAP_STATES:
        return state
    if state == _QUERY_ERROR or is_source_failure_reason(reason):
        if reason in _SOURCE_TIMEOUT_REASONS:
            return SOURCE_TIMEOUT
        if reason in _SOURCE_QUEUE_REASONS:
            return SOURCE_QUEUE
        return SOURCE_ERROR
    return state

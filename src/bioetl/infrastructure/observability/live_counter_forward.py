"""Best-effort forward of live cumulative counters to the health scrape process."""

from __future__ import annotations

import json
import os
import threading
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

from bioetl.domain.ports import MetricLabels

__all__ = [
    "disable_live_counter_forward",
    "forward_live_counter_cumulative",
    "live_counter_forward_enabled",
]

_LIVE_METRICS = frozenset(
    {
        "bioetl_records_processed_total",
        "bioetl_errors_total",
    }
)
_LOCK = threading.Lock()
_FORWARD_ENABLED = True
_SOURCE_ID = f"{os.getpid()}:{time.time_ns()}"
_DEFAULT_URL = "http://127.0.0.1:8000/ops/live-counters"
_TIMEOUT_SECONDS = 0.25


def disable_live_counter_forward() -> None:
    """Stop forwarding after this process becomes the :8000 scrape listener."""
    global _FORWARD_ENABLED
    with _LOCK:
        _FORWARD_ENABLED = False


def live_counter_forward_enabled() -> bool:
    """Return whether this process should POST cumulative live counters."""
    with _LOCK:
        return _FORWARD_ENABLED


def forward_live_counter_cumulative(
    name: str,
    labels: MetricLabels,
    cumulative: int,
) -> None:
    """POST one process-local cumulative value; never raise to the caller."""
    if name not in _LIVE_METRICS or cumulative < 0:
        return
    if not live_counter_forward_enabled():
        return
    url = os.environ.get("BIOETL_LIVE_COUNTER_INGEST_URL", _DEFAULT_URL).strip()
    if not url:
        return
    payload = json.dumps(
        {
            "source_id": _SOURCE_ID,
            "metric": name,
            "labels": dict(labels),
            "cumulative": int(cumulative),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    request = Request(
        url,
        data=payload,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
            response.read(64)
    except (URLError, TimeoutError, OSError, ValueError):
        return

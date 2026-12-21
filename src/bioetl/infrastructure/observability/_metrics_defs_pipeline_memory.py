"""Adaptive-memory runtime metrics."""

from __future__ import annotations

from threading import Lock

from prometheus_client import Counter, Gauge

__all__ = [
    "MEMORY_BATCH_RESIZE_EVENTS_TOTAL",
    "MEMORY_MONITOR_FALLBACK_EVENTS_TOTAL",
    "MEMORY_PRESSURE_EVENTS_TOTAL",
    "MEMORY_PRESSURE_STATE",
]

MEMORY_PRESSURE_EVENTS_TOTAL = Counter(
    "bioetl_memory_pressure_events_total",
    "Total adaptive-memory decisions that observed active pressure",
    ["pipeline", "stage", "reason", "monitor_mode", "status"],
)

MEMORY_BATCH_RESIZE_EVENTS_TOTAL = Counter(
    "bioetl_memory_batch_resize_events_total",
    "Total adaptive-memory decisions that changed batch size",
    ["pipeline", "stage", "reason", "monitor_mode", "status"],
)

MEMORY_MONITOR_FALLBACK_EVENTS_TOTAL = Counter(
    "bioetl_memory_monitor_fallback_events_total",
    "Total adaptive-memory decisions emitted while using fallback monitor modes",
    ["pipeline", "stage", "reason", "monitor_mode", "status"],
)

MEMORY_PRESSURE_STATE = Gauge(
    "bioetl_memory_pressure_state",
    "Current bounded adaptive-memory pressure state for the latest decision",
    ["pipeline", "stage", "reason", "monitor_mode", "status"],
)

# Only the latest decision for a pipeline/stage is a current gauge. Decisions
# may change reason, status or monitoring mode, which are otherwise independent
# Prometheus children and would persist until the process exits.
_pressure_lock = Lock()
_pressure_children: dict[tuple[str, str], tuple[str, ...]] = {}


def set_memory_pressure_state(value: float, labels: dict[str, str]) -> None:
    """Replace the previous decision's gauge child while preserving its mode."""
    key = (labels["pipeline"], labels["stage"])
    child = tuple(
        labels[name]
        for name in ("pipeline", "stage", "reason", "monitor_mode", "status")
    )
    with _pressure_lock:
        previous = _pressure_children.get(key)
        if previous is not None and previous != child:
            MEMORY_PRESSURE_STATE.remove(*previous)
        MEMORY_PRESSURE_STATE.labels(*child).set(value)
        _pressure_children[key] = child

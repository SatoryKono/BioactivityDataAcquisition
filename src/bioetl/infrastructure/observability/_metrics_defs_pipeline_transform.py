"""Pipeline transform and filter Prometheus metrics."""

from __future__ import annotations

from prometheus_client import Counter, Histogram

__all__ = [
    "FILTER_COMBINATIONS_LOADED_TOTAL",
    "STEREOCHEMISTRY_BATCH_DURATION_SECONDS",
    "STEREOCHEMISTRY_RECORDS_TOTAL",
    "STEREOCHEMISTRY_STATE_EVENTS_TOTAL",
    "TRANSFORM_DURATION_SECONDS",
    "TRANSFORM_ERRORS_TOTAL",
]

TRANSFORM_DURATION_SECONDS = Histogram(
    "bioetl_transform_duration_seconds",
    "Duration of data transformation in seconds",
    ["provider", "entity_type"],
    buckets=[0.1, 0.5, 1.0, 5.0, 10.0, 30.0, 60.0, 120.0],
)

TRANSFORM_ERRORS_TOTAL = Counter(
    "bioetl_transform_errors_total",
    "Total transformation errors",
    ["provider", "entity_type", "error_type"],
)

FILTER_COMBINATIONS_LOADED_TOTAL = Counter(
    "bioetl_filter_combinations_loaded_total",
    "Total filter combinations loaded from multi-filter source",
    ["pipeline", "source_kind"],
)

STEREOCHEMISTRY_RECORDS_TOTAL = Counter(
    "bioetl_stereochemistry_records_total",
    "Total compound records processed by stereochemistry calculation",
    ["provider", "status"],
)

STEREOCHEMISTRY_BATCH_DURATION_SECONDS = Histogram(
    "bioetl_stereochemistry_batch_duration_seconds",
    "Duration of stereochemistry calculation per finalized batch in seconds",
    ["provider"],
    buckets=[
        0.001,
        0.005,
        0.01,
        0.025,
        0.05,
        0.1,
        0.25,
        0.5,
        1.0,
        2.5,
        5.0,
        10.0,
        30.0,
    ],
)

STEREOCHEMISTRY_STATE_EVENTS_TOTAL = Counter(
    "bioetl_stereochemistry_state_events_total",
    "Stereochemistry runtime mode and failure state transitions",
    ["provider", "state"],
)

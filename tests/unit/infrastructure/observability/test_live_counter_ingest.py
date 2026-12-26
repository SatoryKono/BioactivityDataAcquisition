"""Unit tests for health live-counter ingest."""

from __future__ import annotations

import json

import pytest

from bioetl.infrastructure.observability import live_counter_forward as forward
from bioetl.infrastructure.observability import live_counter_ingest as ingest
from bioetl.infrastructure.observability.prometheus_metrics import PrometheusMetrics

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset_ingest_cache() -> None:
    ingest._LAST_CUMULATIVE.clear()
    forward.disable_live_counter_forward()
    yield
    forward._FORWARD_ENABLED = True


def _body(pipeline: str, **overrides: object) -> bytes:
    payload = {
        "source_id": "cli-1",
        "metric": "bioetl_records_processed_total",
        "labels": {
            "pipeline": pipeline,
            "stage": "bronze",
            "run_type": "incremental",
        },
        "cumulative": 20,
    }
    payload.update(overrides)
    return json.dumps(payload).encode("utf-8")


def _records_value(pipeline: str) -> float | None:
    from prometheus_client import REGISTRY

    return REGISTRY.get_sample_value(
        "bioetl_records_processed_total",
        {
            "pipeline": pipeline,
            "stage": "bronze",
            "run_type": "incremental",
        },
    )


def _errors_presence(pipeline: str) -> float | None:
    from prometheus_client import REGISTRY

    return REGISTRY.get_sample_value(
        "bioetl_errors_total",
        {
            "pipeline": pipeline,
            "stage": "other",
            "error_code": "none",
        },
    )


def test_bronze_ingest_creates_zero_errors_presence() -> None:
    pipeline = "ingest_bronze_presence"
    metrics = PrometheusMetrics()
    status, message = ingest.apply_live_counter_ingest(metrics, _body(pipeline))
    assert (status, message) == (200, "OK")
    assert _records_value(pipeline) == 20
    assert _errors_presence(pipeline) == 0


def test_retry_same_cumulative_is_noop_and_keeps_zero_errors() -> None:
    pipeline = "ingest_retry_noop"
    metrics = PrometheusMetrics()
    assert ingest.apply_live_counter_ingest(metrics, _body(pipeline))[0] == 200
    assert ingest.apply_live_counter_ingest(metrics, _body(pipeline))[0] == 200
    assert _records_value(pipeline) == 20
    assert _errors_presence(pipeline) == 0


def test_positive_delta_increments_and_real_errors_leave_zero_child() -> None:
    pipeline = "ingest_positive_delta"
    metrics = PrometheusMetrics()
    assert (
        ingest.apply_live_counter_ingest(metrics, _body(pipeline, cumulative=20))[0]
        == 200
    )
    assert (
        ingest.apply_live_counter_ingest(metrics, _body(pipeline, cumulative=25))[0]
        == 200
    )
    error_body = json.dumps(
        {
            "source_id": "cli-1",
            "metric": "bioetl_errors_total",
            "labels": {
                "pipeline": pipeline,
                "stage": "bronze",
                "error_code": "parse",
            },
            "cumulative": 2,
        }
    ).encode("utf-8")
    assert ingest.apply_live_counter_ingest(metrics, error_body)[0] == 200
    from prometheus_client import REGISTRY

    assert _records_value(pipeline) == 25
    assert _errors_presence(pipeline) == 0
    assert (
        REGISTRY.get_sample_value(
            "bioetl_errors_total",
            {
                "pipeline": pipeline,
                "stage": "bronze",
                "error_code": "parse",
            },
        )
        == 2
    )


def test_regression_returns_409_without_changing_registry() -> None:
    pipeline = "ingest_regression"
    metrics = PrometheusMetrics()
    assert (
        ingest.apply_live_counter_ingest(metrics, _body(pipeline, cumulative=20))[0]
        == 200
    )
    status, _message = ingest.apply_live_counter_ingest(
        metrics, _body(pipeline, cumulative=19)
    )
    assert status == 409
    assert _records_value(pipeline) == 20


def test_unknown_metric_and_source_id_are_rejected() -> None:
    pipeline = "ingest_rejected"
    metrics = PrometheusMetrics()
    status, _message = ingest.apply_live_counter_ingest(
        metrics, _body(pipeline, metric="bioetl_pipeline_runs_total")
    )
    assert status == 400
    status, _message = ingest.apply_live_counter_ingest(
        metrics,
        _body(
            pipeline,
            labels={
                "pipeline": pipeline,
                "stage": "bronze",
                "run_type": "incremental",
                "source_id": "cli-1",
            },
        ),
    )
    assert status == 400


def test_peer_allowlist() -> None:
    assert ingest.peer_is_allowed("127.0.0.1")
    assert ingest.peer_is_allowed("::1")
    assert ingest.peer_is_allowed("10.1.2.3")
    assert ingest.peer_is_allowed("172.16.0.1")
    assert ingest.peer_is_allowed("192.168.0.9")
    assert not ingest.peer_is_allowed("8.8.8.8")
    assert not ingest.peer_is_allowed("169.254.1.1")
    assert not ingest.peer_is_allowed("fd00::1")
    assert not ingest.peer_is_allowed("not-an-ip")


def test_invalid_payloads_and_missing_metrics_are_rejected() -> None:
    metrics = PrometheusMetrics()
    assert ingest.apply_live_counter_ingest(None, b"{}") == (
        503,
        "Service Unavailable",
    )
    assert ingest.apply_live_counter_ingest(metrics, b"not-json")[0] == 400
    assert ingest.apply_live_counter_ingest(metrics, b"[]")[0] == 400
    assert (
        ingest.apply_live_counter_ingest(
            metrics,
            _body(
                "ingest_bad_label",
                labels={
                    "pipeline": "",
                    "stage": "bronze",
                    "run_type": "incremental",
                },
            ),
        )[0]
        == 400
    )


def test_composition_seam_forwards_ingest_contract() -> None:
    from bioetl.composition.observability_runtime import (
        apply_live_counter_ingest,
        live_counter_peer_is_allowed,
    )

    pipeline = "ingest_composition_seam"
    metrics = PrometheusMetrics()
    assert apply_live_counter_ingest(metrics, _body(pipeline)) == (200, "OK")
    assert live_counter_peer_is_allowed("127.0.0.1")
    assert _records_value(pipeline) == 20


def test_silver_ingest_does_not_create_bronze_error_presence() -> None:
    pipeline = "ingest_silver_only"
    labels = {"pipeline": pipeline, "stage": "silver", "run_type": "incremental"}
    metrics = PrometheusMetrics()
    assert ingest.apply_live_counter_ingest(
        metrics, _body(pipeline, labels=labels)
    ) == (200, "OK")
    assert _errors_presence(pipeline) is None

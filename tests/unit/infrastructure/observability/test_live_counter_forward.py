"""Unit tests for CLI live-counter forwarding."""

from __future__ import annotations

import json
from http.client import BadStatusLine
from unittest.mock import patch

import pytest

from bioetl.infrastructure.observability import live_counter_forward as forward

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _restore_forward_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(forward, "_FORWARD_ENABLED", True)


def test_forward_posts_cumulative_to_default_url() -> None:
    with patch.object(forward, "HTTPConnection", autospec=True) as mocked:
        connection = mocked.return_value
        response = connection.getresponse.return_value.__enter__.return_value
        response.status = 307
        forward.forward_live_counter_cumulative(
            "bioetl_records_processed_total",
            {
                "pipeline": "chembl_target",
                "stage": "bronze",
                "run_type": "incremental",
            },
            7,
        )
    mocked.assert_called_once_with("127.0.0.1", 8000, timeout=0.25)
    connection.request.assert_called_once()
    assert connection.request.call_args.args == ("POST", "/ops/live-counters")
    kwargs = connection.request.call_args.kwargs
    assert kwargs["headers"] == {"Content-Type": "application/json"}
    payload = json.loads(kwargs["body"])
    assert payload["metric"] == "bioetl_records_processed_total"
    assert payload["cumulative"] == 7
    assert payload["labels"]["pipeline"] == "chembl_target"
    response.read.assert_called_once_with(64)
    connection.close.assert_called_once_with()


def test_disable_stops_forwarding() -> None:
    forward.disable_live_counter_forward()
    with patch.object(forward, "HTTPConnection") as mocked:
        forward.forward_live_counter_cumulative(
            "bioetl_errors_total",
            {
                "pipeline": "chembl_target",
                "stage": "other",
                "error_code": "none",
            },
            0,
        )
    mocked.assert_not_called()


@pytest.mark.parametrize("failure", [OSError("down"), BadStatusLine("not HTTP")])
def test_listener_failure_closes_connection_without_raising(failure: Exception) -> None:
    with patch.object(forward, "HTTPConnection", autospec=True) as mocked:
        connection = mocked.return_value
        connection.getresponse.side_effect = failure
        forward.forward_live_counter_cumulative(
            "bioetl_records_processed_total",
            {
                "pipeline": "chembl_target",
                "stage": "bronze",
                "run_type": "incremental",
            },
            3,
        )
    connection.close.assert_called_once_with()


def test_unknown_metric_and_negative_cumulative_are_ignored() -> None:
    with patch.object(forward, "HTTPConnection") as mocked:
        forward.forward_live_counter_cumulative("bioetl_pipeline_runs_total", {}, 1)
        forward.forward_live_counter_cumulative(
            "bioetl_errors_total",
            {
                "pipeline": "chembl_target",
                "stage": "other",
                "error_code": "none",
            },
            -1,
        )
    mocked.assert_not_called()


def test_composition_disable_stops_forwarding() -> None:
    from bioetl.composition.observability_runtime import disable_live_counter_forward

    disable_live_counter_forward()
    assert forward.live_counter_forward_enabled() is False


def test_forward_helper_ignores_unreadable_children() -> None:
    from bioetl.infrastructure.observability.prometheus_metrics import (
        _forward_live_counter_if_needed,
    )

    class _Broken:
        _value = object()

    class _BadNumber:
        class _Value:
            def get(self) -> str:
                return "nope"

        _value = _Value()

    with patch.object(forward, "forward_live_counter_cumulative") as post:
        _forward_live_counter_if_needed("bioetl_errors_total", {}, object())
        _forward_live_counter_if_needed("bioetl_errors_total", {}, _Broken())
        _forward_live_counter_if_needed("bioetl_errors_total", {}, _BadNumber())
    assert not post.called

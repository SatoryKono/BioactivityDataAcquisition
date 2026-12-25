"""Unit tests for CLI live-counter forwarding."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from bioetl.infrastructure.observability import live_counter_forward as forward

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _restore_forward_flag() -> None:
    forward._FORWARD_ENABLED = True
    yield
    forward._FORWARD_ENABLED = True


def test_forward_posts_cumulative_to_default_url() -> None:
    response = MagicMock()
    response.read.return_value = b"OK"
    response.__enter__.return_value = response
    response.__exit__.return_value = None
    with patch.object(forward, "urlopen", return_value=response) as mocked:
        forward.forward_live_counter_cumulative(
            "bioetl_records_processed_total",
            {
                "pipeline": "chembl_target",
                "stage": "bronze",
                "run_type": "incremental",
            },
            7,
        )
    request = mocked.call_args.args[0]
    assert request.full_url == "http://127.0.0.1:8000/ops/live-counters"
    assert request.get_method() == "POST"


def test_disable_stops_forwarding() -> None:
    forward.disable_live_counter_forward()
    with patch.object(forward, "urlopen") as mocked:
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


def test_url_failure_does_not_raise() -> None:
    with patch.object(forward, "urlopen", side_effect=OSError("down")):
        forward.forward_live_counter_cumulative(
            "bioetl_records_processed_total",
            {
                "pipeline": "chembl_target",
                "stage": "bronze",
                "run_type": "incremental",
            },
            3,
        )


def test_blank_ingest_url_skips_post(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BIOETL_LIVE_COUNTER_INGEST_URL", "  ")
    with patch.object(forward, "urlopen") as mocked:
        forward.forward_live_counter_cumulative(
            "bioetl_records_processed_total",
            {
                "pipeline": "chembl_target",
                "stage": "bronze",
                "run_type": "incremental",
            },
            3,
        )
    mocked.assert_not_called()


def test_unknown_metric_and_negative_cumulative_are_ignored() -> None:
    with patch.object(forward, "urlopen") as mocked:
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
    from bioetl.composition.health_service_access import disable_live_counter_forward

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

    _forward_live_counter_if_needed("bioetl_errors_total", {}, object())
    _forward_live_counter_if_needed("bioetl_errors_total", {}, _Broken())
    _forward_live_counter_if_needed("bioetl_errors_total", {}, _BadNumber())

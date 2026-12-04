"""F-03 / GD-5: distinct source UI labels vs known run verdicts."""

from __future__ import annotations

import pytest

from bioetl.interfaces.http._selected_run_source_ui import (
    SOURCE_ERROR,
    SOURCE_QUEUE,
    SOURCE_TIMEOUT,
    source_ui_status,
)
from bioetl.interfaces.http._selected_run_unavailable import unavailable_status

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("state", "reason", "expected"),
    [
        ("QUERY ERROR", "deadline_exceeded", SOURCE_TIMEOUT),
        ("QUERY ERROR", "capacity_exhausted", SOURCE_QUEUE),
        ("QUERY ERROR", "shutting_down", SOURCE_QUEUE),
        ("QUERY ERROR", "request_failed", SOURCE_ERROR),
        ("QUERY ERROR", "evidence_read_failed", SOURCE_ERROR),
        ("QUERY ERROR", "catalog_unavailable", SOURCE_ERROR),
        ("SELECT RUN", "exact_run_required", "SELECT RUN"),
        ("NO RUNS", "no_runs_in_scope", "NO RUNS"),
        ("OK", "execution_success", "OK"),
        ("ERROR", "evidence_corrupt", "ERROR"),
        ("UNKNOWN", "run_not_found", "UNKNOWN"),
    ],
)
def test_source_ui_status_distinguishes_timeout_queue_error_verdict(
    state: str, reason: str, expected: str
) -> None:
    assert source_ui_status(state, reason) == expected


@pytest.mark.parametrize(
    ("reason", "ui_status", "disposition"),
    [
        ("deadline_exceeded", SOURCE_TIMEOUT, 504),
        ("capacity_exhausted", SOURCE_QUEUE, 503),
        ("request_failed", SOURCE_ERROR, 200),
    ],
)
def test_unavailable_payload_carries_status_display(
    reason: str, ui_status: str, disposition: int
) -> None:
    payload = unavailable_status("chembl_activity", "run-a", "QUERY ERROR", reason)
    assert payload["verdict"] == "QUERY ERROR"
    assert payload["status_display"] == ui_status
    assert payload["display_verdict"] == ui_status
    assert payload["evidence_availability"] == "UNAVAILABLE"
    assert payload["http_disposition"] == disposition
    domain = payload["domains"][0]
    assert domain["verdict"] == "QUERY ERROR"
    assert domain["status_display"] == ui_status
    assert domain["display_verdict"] == ui_status
    assert payload["provider_checks"][0]["check_result_display"] == ui_status
    assert payload["trust"][0]["trust_status"] == ui_status


def test_known_verdict_frame_keeps_ok_label() -> None:
    """Gap helper is not used for saved OK; source_ui_status preserves verdict."""
    assert source_ui_status("OK", "execution_success") == "OK"
    assert source_ui_status("INCOMPLETE", "terminal_event_missing") == "INCOMPLETE"

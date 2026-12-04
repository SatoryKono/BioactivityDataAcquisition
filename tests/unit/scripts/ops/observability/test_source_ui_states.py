"""F-03 Grafana source UI label helpers."""

from __future__ import annotations

import pytest

from scripts.ops.observability.grafana._source_ui_states import (
    SOURCE_ERROR,
    SOURCE_FAILURE_COPY,
    SOURCE_QUEUE,
    SOURCE_TIMEOUT,
    SOURCE_UI_VALUE_MAP,
    jsonata_status_display_expr,
    stamp_source_ui_value_map,
)

pytestmark = pytest.mark.unit


def test_stamp_source_ui_value_map_covers_four_operator_states() -> None:
    options: dict[str, object] = {"OK": {"text": "OK", "color": "green"}}
    stamp_source_ui_value_map(options)
    assert options[SOURCE_TIMEOUT] == SOURCE_UI_VALUE_MAP[SOURCE_TIMEOUT]
    assert options[SOURCE_QUEUE] == SOURCE_UI_VALUE_MAP[SOURCE_QUEUE]
    assert options[SOURCE_ERROR] == SOURCE_UI_VALUE_MAP[SOURCE_ERROR]
    assert options["QUERY ERROR"]["text"] == SOURCE_ERROR
    assert options["OK"] == {"text": "OK", "color": "green"}


def test_jsonata_status_display_prefers_payload_then_reason() -> None:
    expr = jsonata_status_display_expr()
    assert "status_display" in expr
    assert SOURCE_TIMEOUT in expr
    assert SOURCE_QUEUE in expr
    assert SOURCE_ERROR in expr
    assert "deadline_exceeded" in expr
    assert "capacity_exhausted" in expr


def test_source_failure_copy_names_distinct_states() -> None:
    assert SOURCE_TIMEOUT in SOURCE_FAILURE_COPY
    assert SOURCE_QUEUE in SOURCE_FAILURE_COPY
    assert SOURCE_ERROR in SOURCE_FAILURE_COPY
    assert "OK/WARN/ERROR/INCOMPLETE" in SOURCE_FAILURE_COPY

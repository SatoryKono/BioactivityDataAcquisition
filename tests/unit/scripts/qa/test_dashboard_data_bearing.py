"""Negative and positive coverage for the shared data-bearing extractor."""

from __future__ import annotations

from scripts.engineering.qa.dashboard_data_bearing import (
    classify_data_bearing,
    extract_query_bindings,
    index_panels_by_id,
    is_data_bearing,
)


def test_enabled_target_with_expr_is_data_bearing() -> None:
    panel = {
        "id": 1,
        "type": "stat",
        "targets": [
            {
                "refId": "A",
                "expr": "up",
                "datasource": {"type": "prometheus", "uid": "prometheus"},
            }
        ],
    }
    verdict = classify_data_bearing(panel)
    assert verdict.data_bearing is True
    assert verdict.mechanisms == ("targets",)


def test_hidden_or_empty_query_is_not_data_bearing() -> None:
    hidden = {
        "id": 2,
        "type": "stat",
        "targets": [
            {
                "refId": "A",
                "expr": "up",
                "hide": True,
                "datasource": {"type": "prometheus", "uid": "prometheus"},
            }
        ],
    }
    empty = {
        "id": 3,
        "type": "stat",
        "targets": [
            {
                "refId": "A",
                "expr": "  ",
                "datasource": {"type": "prometheus", "uid": "prometheus"},
            }
        ],
    }
    assert is_data_bearing(hidden) is False
    assert is_data_bearing(empty) is False
    assert extract_query_bindings(empty)[0].reason == "empty query payload"


def test_unknown_datasource_is_rejected() -> None:
    panel = {
        "id": 4,
        "type": "stat",
        "targets": [
            {
                "refId": "A",
                "expr": "up",
                "datasource": {"type": "loki", "uid": "loki"},
            }
        ],
    }
    bindings = extract_query_bindings(panel)
    assert bindings[0].valid is False
    assert bindings[0].reason == "unknown datasource"
    assert is_data_bearing(panel) is False


def test_custom_panel_without_source_is_not_data_bearing() -> None:
    panel = {
        "id": 5,
        "type": "bioetl-selectorshell-panel",
        "options": {"viewMode": "current", "currentView": {"queries": []}},
        "targets": [],
    }
    assert is_data_bearing(panel) is False


def test_current_view_queries_count_as_data_bearing() -> None:
    panel = {
        "id": 6,
        "type": "bioetl-selectorshell-panel",
        "targets": [],
        "options": {
            "viewMode": "current",
            "currentView": {
                "queries": [
                    {
                        "refId": "A",
                        "expr": "bioetl_up",
                        "datasource": {"type": "prometheus", "uid": "prometheus"},
                    }
                ]
            },
        },
    }
    verdict = classify_data_bearing(panel)
    assert verdict.data_bearing is True
    assert verdict.mechanisms == ("currentView.queries",)


def test_hidden_current_view_query_is_rejected() -> None:
    panel = {
        "id": 7,
        "type": "bioetl-selectorshell-panel",
        "options": {
            "currentView": {
                "queries": [
                    {
                        "refId": "A",
                        "expr": "up",
                        "hide": True,
                        "datasource": {"type": "prometheus", "uid": "prometheus"},
                    }
                ]
            }
        },
    }
    assert is_data_bearing(panel) is False


def test_replay_request_href_valid_and_invalid() -> None:
    valid = {
        "id": 8,
        "type": "bioetl-selectorshell-panel",
        "targets": [],
        "options": {
            "viewMode": "replay-verdict",
            "replayVerdict": {
                "requestHref": (
                    "/api/datasources/proxy/uid/bioetl-ops-http/"
                    "ops/observability/selected-run-status?pipeline=x"
                )
            },
        },
    }
    invalid = {
        "id": 9,
        "type": "bioetl-selectorshell-panel",
        "targets": [],
        "options": {
            "replayVerdict": {
                "requestHref": "https://evil.example/ops/observability/x",
            }
        },
    }
    missing = {
        "id": 10,
        "type": "bioetl-selectorshell-panel",
        "options": {"replayVerdict": {"requestHref": ""}},
    }
    assert classify_data_bearing(valid).mechanisms == ("replayVerdict.requestHref",)
    assert is_data_bearing(invalid) is False
    assert extract_query_bindings(invalid)[0].reason == (
        "requestHref must be a same-origin absolute path"
    )
    assert is_data_bearing(missing) is False


def test_missing_and_cyclic_donors_fail_closed() -> None:
    missing_consumer = {
        "id": 11,
        "type": "table",
        "datasource": {"type": "datasource", "uid": "-- Dashboard --"},
        "targets": [{"panelId": 999, "refId": "A"}],
    }
    assert extract_query_bindings(missing_consumer, panels_by_id={})[0].reason == (
        "missing donor"
    )

    a = {
        "id": 21,
        "type": "table",
        "datasource": {"type": "datasource", "uid": "-- Dashboard --"},
        "targets": [{"panelId": 22, "refId": "A"}],
    }
    b = {
        "id": 22,
        "type": "table",
        "datasource": {"type": "datasource", "uid": "-- Dashboard --"},
        "targets": [{"panelId": 21, "refId": "A"}],
    }
    panels = {21: a, 22: b}
    binding = extract_query_bindings(a, panels_by_id=panels)[0]
    assert binding.valid is False
    assert binding.reason == "cyclic donor"


def test_resolvable_donor_is_data_bearing() -> None:
    donor = {
        "id": 31,
        "type": "stat",
        "targets": [
            {
                "refId": "A",
                "expr": "up",
                "datasource": {"type": "prometheus", "uid": "prometheus"},
            }
        ],
    }
    consumer = {
        "id": 32,
        "type": "stat",
        "datasource": {"type": "datasource", "uid": "-- Dashboard --"},
        "targets": [{"panelId": 31, "refId": "A"}],
    }
    panels = index_panels_by_id([donor, consumer])
    assert is_data_bearing(consumer, panels_by_id=panels) is True
    assert classify_data_bearing(consumer, panels_by_id=panels).mechanisms == (
        "dashboard_donor",
    )

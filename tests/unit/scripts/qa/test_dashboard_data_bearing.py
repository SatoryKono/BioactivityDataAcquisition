"""Negative and positive coverage for the shared data-bearing extractor."""

from __future__ import annotations

import pytest

from scripts.engineering.qa import check_dashboard_performance_budgets as budgets
from scripts.engineering.qa.dashboard_data_bearing import (
    iter_promql_expressions,
    classify_data_bearing,
    extract_query_bindings,
    index_panels_by_id,
    is_data_bearing,
)
from scripts.engineering.qa.generate_dashboard_audit_roster import _panel_role

pytestmark = pytest.mark.unit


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
        "options": {
            "viewMode": "current",
            "currentView": {"pluginId": "stat", "queries": []},
        },
        "targets": [],
    }
    assert is_data_bearing(panel) is False


def _current(query: dict) -> dict:
    return {
        "type": "bioetl-selectorshell-panel",
        "options": {
            "viewMode": "current",
            "currentView": {"pluginId": "stat", "queries": [query]},
        },
    }


def test_current_view_queries_count_as_data_bearing() -> None:
    panel = _current({"expr": "bioetl_up", "datasource": {"uid": "prometheus"}})
    panel["datasource"] = {"type": "datasource", "uid": "-- Dashboard --"}
    assert classify_data_bearing(panel).mechanisms == ("currentView.queries",)
    assert budgets._panel_exprs(panel) == ["bioetl_up"]
    assert _panel_role(panel) == "data"
    del panel["options"]["currentView"]["queries"][0]["datasource"]
    assert budgets._panel_exprs(panel) == ["bioetl_up"]


@pytest.mark.parametrize(
    "query",
    [
        {"expr": "  "},
        {"expr": "up", "hide": True},
        {"expr": "up", "datasource": {"type": "prometheus", "uid": "unknown"}},
        {"expr": "up", "datasource": {"type": "loki", "uid": "prometheus"}},
        {"expr": "up", "datasource": {"uid": "bioetl-ops-http"}},
    ],
)
def test_invalid_current_queries_cannot_fall_back_to_host_targets(query: dict) -> None:
    panel = _current(query)
    panel["targets"] = [{"expr": "stale"}]
    assert not is_data_bearing(panel)
    assert budgets._panel_exprs(panel) == []
    assert _panel_role(panel) == "chrome"


def test_inactive_or_unsupported_plugin_configuration_is_ignored() -> None:
    panel = _current({"expr": "up"})
    assert not is_data_bearing({**panel, "type": "stat"})
    panel["options"]["viewMode"] = "runs"
    assert not is_data_bearing(panel)
    panel["options"]["viewMode"] = "current"
    panel["options"]["currentView"]["pluginId"] = "unknown"
    assert not is_data_bearing(panel)


_PROXY = (
    "/api/datasources/proxy/uid/bioetl-ops-http/ops/observability/selected-run-status"
)
_EXACT = "?run_id=${run_id:percentencode}&require_exact_run=1"


@pytest.mark.parametrize(
    "href",
    [
        "",
        "https://example.org" + _PROXY + _EXACT,
        "//example.org" + _PROXY + _EXACT,
        _PROXY.replace("bioetl-ops-http", "unknown") + _EXACT,
        _PROXY + "/other" + _EXACT,
        _PROXY + "?run_id=${run_id:percentencode}",
        _PROXY + "?run_id=latest&require_exact_run=1",
        _PROXY + "?run_id=%24%7Brun_id%7D&require_exact_run=1",
        _PROXY + _EXACT + "&require_exact_run=0",
        _PROXY + _EXACT + "&run_id=other",
        _PROXY + _EXACT + "#fragment",
    ],
)
def test_replay_request_href_valid_and_invalid(href: str) -> None:
    panel = {
        "type": "bioetl-selectorshell-panel",
        "options": {
            "viewMode": "replay-verdict",
            "replayVerdict": {"requestHref": _PROXY + _EXACT},
        },
    }
    assert classify_data_bearing(panel).mechanisms == ("replayVerdict.requestHref",)
    assert budgets._is_ops_http_panel(panel)
    panel["options"]["replayVerdict"]["requestHref"] = href
    assert not is_data_bearing(panel)
    assert not budgets._is_ops_http_panel(panel)
    assert extract_query_bindings(panel)[0].reason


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
    assert not list(iter_promql_expressions(a, panels_by_id=panels))
    assert _panel_role(a, panels_by_id=panels) == "chrome"
    assert _panel_role(missing_consumer, panels_by_id={}) == "chrome"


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
    assert list(iter_promql_expressions(consumer, panels_by_id=panels)) == [
        ("dashboard_donor", "up")
    ]
    donor["targets"][0]["hide"] = True
    assert not is_data_bearing(consumer, panels_by_id=panels)


@pytest.mark.parametrize(
    "options",
    [
        {"viewMode": []},
        {
            "viewMode": "current",
            "currentView": {"pluginId": {}, "queries": [{"expr": "up"}]},
        },
        {
            "viewMode": "current",
            "currentView": {
                "pluginId": "stat",
                "clockScope": [],
                "queries": [{"expr": "up"}],
            },
        },
    ],
)
def test_malformed_selector_options_fail_closed(options: dict) -> None:
    panel = {"type": "bioetl-selectorshell-panel", "options": options}
    assert not is_data_bearing(panel)

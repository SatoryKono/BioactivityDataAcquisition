"""Regression guards for scope migration and misleading exact-run telemetry copy."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from scripts.engineering.qa.generate_dashboard_content_contract import (
    _merge_panel_contract,
    _scope,
)

from scripts.ops.observability.grafana.repair_legacy_prometheus_dashboard import (
    collapse_historical_notes,
    repair_dashboard,
)

pytestmark = pytest.mark.unit


def test_prometheus_cannot_claim_exact_run_from_description():
    panel = {
        "type": "stat",
        "description": "SELECTED RUN · exact identity",
        "targets": [{"expr": "bioetl_records_total"}],
        "datasource": {"type": "prometheus", "uid": "prometheus"},
    }
    assert _scope("Review Run Status", panel) == "time_range"


def test_scope_migration_preserves_human_column_contract():
    generated = {
        "title": "Review Saved Evidence",
        "evidence_source": "ops_http",
        "scope": "selected_run",
        "scope_class": "selected_run",
        "role": "evidence_table",
        "empty_state_class": "select_run",
    }
    previous = {
        **generated,
        "scope": "current",
        "scope_class": "current",
        "required_columns": ["Result", "Trust"],
        "role": "identity_table",
    }
    merged = _merge_panel_contract(generated=generated, previous=previous)
    assert merged["scope"] == merged["scope_class"] == "selected_run"
    assert merged["required_columns"] == ["Result", "Trust"]
    assert merged["role"] == "identity_table"


def test_previous_exact_run_scope_cannot_override_prometheus_source():
    generated = {
        "title": "Monitor Fleet",
        "evidence_source": "prometheus",
        "scope": "time_range",
        "scope_class": "time_range",
        "role": "status",
        "empty_state_class": "telemetry_missing",
    }
    previous = {**generated, "scope": "selected_run", "scope_class": "selected_run"}
    merged = _merge_panel_contract(generated=generated, previous=previous)
    assert merged["scope"] == merged["scope_class"] == "time_range"


def test_legacy_migration_preserves_queries_and_explains_absence():
    source = {
        "uid": "rpfmFFz7z",
        "title": "Prometheus Stats",
        "panels": [
            {"id": 6, "targets": [{"expr": "prometheus_local_storage_memory_series"}]},
            {
                "id": 14,
                "title": "Scrape Duration",
                "targets": [{"expr": "prometheus_target_interval_length_seconds"}],
            },
        ],
    }
    result = repair_dashboard(source)
    assert result["uid"] == source["uid"]
    assert result["panels"][1]["targets"] == source["panels"][1]["targets"]
    assert result["panels"][1]["title"] == "Scrape Interval"
    assert result["panels"][1]["fieldConfig"]["defaults"]["unit"] == "s"
    assert result["panels"][0]["fieldConfig"]["defaults"]["noValue"].startswith(
        "UNSUPPORTED"
    )
    assert source["title"] == "Prometheus Stats"
    assert repair_dashboard(result) == result


def test_migration_rejects_an_unrelated_dashboard():
    with pytest.raises(ValueError):
        repair_dashboard({"uid": "bioetl-overview-v2"})


def test_migration_preserves_scope_and_explains_legacy_signals():
    source = {
        "uid": "rpfmFFz7z",
        "panels": [
            {"id": 8, "type": "text", "options": {"content": "old ingestion help"}},
            {"id": 11, "type": "text", "options": {"content": "old scrape help"}},
            {
                "id": 12,
                "targets": [
                    {
                        "expr": 'prometheus_evaluator_duration_seconds{instance=~"$node",quantile="0.99"}'
                    }
                ],
            },
            {"id": 99, "targets": [{"expr": "unrelated_metric"}]},
        ],
    }
    result = repair_dashboard(source)
    assert "unavailable" in result["panels"][0]["options"]["content"]
    assert "scrape_duration_seconds" in result["panels"][1]["options"]["content"]
    assert result["panels"][2]["targets"][0]["expr"] == (
        'prometheus_rule_group_duration_seconds{instance=~"$node",quantile="0.99"}'
    )
    assert result["panels"][2]["fieldConfig"]["defaults"]["unit"] == "s"
    assert result["panels"][3] == source["panels"][3]
    assert source["panels"][0]["options"]["content"] == "old ingestion help"
    assert repair_dashboard(result) == result


def test_legacy_notes_preserve_live_target_queries_and_the_existing_link():
    def panel(panel_id, kind, title):
        return {
            "id": panel_id,
            "type": kind,
            "title": title,
            "gridPos": {"x": 0, "y": panel_id, "w": 6, "h": 2},
        }

    link = panel(40, "text", "")
    link["options"] = {
        "mode": "markdown",
        "content": (
            "[Open Prometheus 2.0 Stats]"
            "(/d/UDdpyzz7z/prometheus-2-0-stats?from=${__from}&to=${__to})"
        ),
    }
    storage = panel(6, "stat", "Local Storage Memory Series")
    storage["targets"] = [{"expr": "prometheus_local_storage_memory_series"}]
    storage["fieldConfig"] = {"defaults": {"noValue": "UNSUPPORTED · Legacy metric"}}
    duration = panel(12, "timeseries", "Rule Eval Duration")
    duration["targets"] = [{"expr": "prometheus_evaluator_duration_seconds"}]
    notes = [panel(panel_id, "text", "") for panel_id in (9, 8, 11, 15)]
    notes[0]["options"] = {"mode": "html", "content": "<p>Prometheus history</p>"}
    notes[-1]["options"] = {"mode": "markdown", "content": "Historical percentiles"}
    source = {
        "uid": "rpfmFFz7z",
        "version": 3,
        "time": {"from": "now-12h", "to": "now"},
        "panels": [link, storage, duration, *notes],
    }

    result = collapse_historical_notes(source)
    assert result["version"] == source["version"]
    assert result["time"] == source["time"]
    visible = {item["id"]: item for item in result["panels"] if item["type"] != "row"}
    assert set(visible) == {6, 12, 40}
    assert visible[40] == link
    assert visible[12] == {
        **duration,
        "description": (
            "Rule evaluation duration by quantile for the selected host "
            "(prometheus_evaluator_duration_seconds)."
        ),
    }
    assert visible[6]["targets"] == storage["targets"]
    assert visible[6]["fieldConfig"] == storage["fieldConfig"]
    assert visible[6]["gridPos"] == {"x": 8, "y": 6, "w": 8, "h": 2}
    assert storage["title"] == "Local Storage Memory Series"
    assert visible[6]["title"] == "UNSUPPORTED · Local Storage Memory Series"

    row = result["panels"][-1]
    assert row["title"] == "Historical notes"
    assert row["collapsed"] is True
    assert row["gridPos"]["y"] > link["gridPos"]["y"]
    children = {item["id"]: item for item in row["panels"]}
    assert set(children) == {8, 9, 11, 15}
    assert all(item["gridPos"]["w"] == 24 for item in children.values())
    assert children[9]["options"] == notes[0]["options"]
    assert children[15]["options"] == notes[-1]["options"]
    assert "unavailable" in children[8]["options"]["content"]
    assert "scrape_duration_seconds" in children[11]["options"]["content"]
    assert collapse_historical_notes(result) == result


@pytest.mark.parametrize(
    ("panel_id", "metric"),
    [
        (6, "prometheus_local_storage_memory_series"),
        (7, "prometheus_local_storage_indexing_queue_length"),
    ],
)
def test_legacy_storage_description_matches_the_queried_metric(panel_id, metric):
    path = (
        Path(__file__).resolve().parents[3]
        / "grafana/service-dashboards/prometheus-stats.json"
    )
    dashboard = json.loads(path.read_text(encoding="utf-8"))
    panel = next(p for p in dashboard["panels"] if p["id"] == panel_id)
    assert panel["targets"][0]["expr"].startswith(metric + "{")
    original = {**panel, "description": "stale"}
    repaired = repair_dashboard({"uid": dashboard["uid"], "panels": [original]})
    assert repaired["panels"][0]["targets"] == panel["targets"]
    description = repaired["panels"][0]["description"]
    assert description.startswith("UNSUPPORTED")
    assert metric in description and description.count("prometheus_local_storage_") == 1
    assert "Prometheus 2.0 Stats" in description
    assert panel["description"] == description


def test_legacy_reference_has_one_selected_host_and_refreshes_on_load():
    path = (
        Path(__file__).resolve().parents[3]
        / "grafana/service-dashboards/prometheus-stats.json"
    )
    dashboard = json.loads(path.read_text(encoding="utf-8"))
    (node,) = [v for v in dashboard["templating"]["list"] if v["name"] == "node"]
    assert node["query"]["query"] == "label_values(prometheus_build_info, instance)"
    assert node["refresh"] == 1
    assert node["multi"] is False and node["includeAll"] is False
    hosts = [option["value"] for option in node["options"]]
    assert hosts and all(hosts) and len(hosts) == len(set(hosts))
    (selected,) = [option for option in node["options"] if option["selected"]]
    assert selected["text"] == selected["value"]
    assert node["current"]["value"] == selected["value"]
    assert node["current"]["text"] == selected["text"]


def test_legacy_reference_keeps_notes_collapsed_and_the_absolute_range_link():
    path = (
        Path(__file__).resolve().parents[3]
        / "grafana/service-dashboards/prometheus-stats.json"
    )
    model = json.loads(path.read_text(encoding="utf-8"))
    panels = {item["id"]: item for item in model["panels"]}
    assert not {8, 9, 11, 15}.intersection(panels)
    content = panels[40]["options"]["content"]
    assert "Open Prometheus 2.0 Stats" in content
    assert "/d/UDdpyzz7z/prometheus-2-0-stats?from=${__from}&to=${__to}" in content
    assert all(
        panels[panel_id]["title"].startswith("UNSUPPORTED") for panel_id in (3, 6, 7)
    )
    row = model["panels"][-1]
    assert row["type"] == "row"
    assert row["collapsed"] is True
    assert {item["id"] for item in row["panels"]} == {8, 9, 11, 15}
    assert collapse_historical_notes(model) == model


_LEGACY_TEXT_11 = (
    "#### Scrape Interval\n"
    "This graph shows the observed scrape interval between target scrapes. For "
    "scrape execution duration and percentiles, use "
    "``scrape_duration_seconds``; this panel does not show duration."
)

_LEGACY_TEXT_15 = (
    "#### Rule Evaluation Duration\n"
    "This graph panel plots the duration for all evaluations to execute. The "
    "50th percentile, 90th percentile and 99th percentile are shown as three "
    "separate series to help identify outliers that may be skewing the data."
)


def test_legacy_notes_describe_text_and_keep_the_duration_query():
    path = (
        Path(__file__).resolve().parents[3]
        / "grafana/service-dashboards/prometheus-stats.json"
    )
    model = json.loads(path.read_bytes())
    graph = next(p for p in model["panels"] if p["id"] == 12)
    original_row = deepcopy(model["panels"][-1])
    notes = {p["id"]: p for p in model["panels"][-1]["panels"]}
    for panel_id, topic in (
        (8, "ingestion"),
        (11, "scrape interval"),
        (15, "percentiles"),
    ):
        note = notes[panel_id]
        assert note["type"] == "text"
        assert topic in note["description"].lower()
        assert "based on" not in note["description"].lower()
        assert "prometheus_" not in note["description"]
        assert "this graph" not in note["options"]["content"].lower()
    assert "prometheus_rule_group_duration_seconds" in graph["description"]
    assert graph["description"] != notes[15]["description"]

    for item in (graph, notes[8], notes[11], notes[15]):
        item["description"] = "based on prometheus_wrong_metric"
    graph["targets"][0]["expr"] = (
        'prometheus_evaluator_duration_seconds{instance=~"$node"}'
    )
    notes[15]["options"]["content"] = _LEGACY_TEXT_15
    restored = collapse_historical_notes(model)
    duration = next(p for p in restored["panels"] if p["id"] == 12)
    assert duration["targets"] == graph["targets"]
    assert "prometheus_evaluator_duration_seconds" in duration["description"]
    assert restored["panels"][-1] == original_row
    assert graph["description"] == "based on prometheus_wrong_metric"
    assert collapse_historical_notes(restored) == restored

    migrated = repair_dashboard(model)
    assert migrated["panels"][-1] == restored["panels"][-1]
    assert (
        "prometheus_rule_group_duration_seconds"
        in next(p for p in migrated["panels"] if p["id"] == 12)["description"]
    )


@pytest.mark.parametrize("transform", [repair_dashboard, collapse_historical_notes])
def test_nested_history_preserves_operator_notes(transform):
    path = (
        Path(__file__).resolve().parents[3]
        / "grafana/service-dashboards/prometheus-stats.json"
    )
    source = json.loads(path.read_bytes())
    children = {p["id"]: p for p in source["panels"][-1]["panels"]}
    children[8]["options"]["content"] = "Custom ingestion notes"
    children[11]["options"]["content"] = _LEGACY_TEXT_11
    children[15]["options"]["content"] = _LEGACY_TEXT_15
    suffix = "\n\nOperator note for case 123"
    for key in (8, 11, 15):
        children[key]["options"]["content"] += suffix
    updated = transform(source)
    notes = {p["id"]: p["options"]["content"] for p in updated["panels"][-1]["panels"]}
    assert notes[8] == "Custom ingestion notes" + suffix
    for key in (11, 15):
        assert notes[key].endswith(suffix)
        assert "This graph" not in notes[key]
    assert transform(updated) == updated
    children[11]["options"]["content"] = "Custom interval notes"
    children[15]["options"]["content"] = "Custom percentiles"
    result = transform(source)
    for note in result["panels"][-1]["panels"]:
        assert note["options"] == children[note["id"]]["options"]


def test_shipped_prometheus_rule_duration_uses_seconds():
    path = (
        Path(__file__).resolve().parents[3]
        / "grafana/service-dashboards/prometheus-stats.json"
    )
    dashboard = json.loads(path.read_text(encoding="utf-8"))
    panel = next(item for item in dashboard["panels"] if item["id"] == 12)
    assert panel["fieldConfig"]["defaults"]["unit"] == "s"
    assert any(
        "prometheus_rule_group_duration_seconds" in target["expr"]
        for target in panel["targets"]
    )

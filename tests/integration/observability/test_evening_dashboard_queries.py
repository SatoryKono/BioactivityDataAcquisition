"""Evaluate shipped alert counts with the Prometheus engine, including absence."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest
import yaml

pytestmark = pytest.mark.integration


def _walk_panels(items):
    return [p for item in items for p in [item, *_walk_panels(item.get("panels", []))]]


def _evaluate(tmp_path, fixture):
    fixture = yaml.safe_dump(fixture)
    executable = os.environ.get("PROMTOOL") or shutil.which("promtool")
    container = os.environ.get("BIOETL_TEST_PROMTOOL_CONTAINER")
    if executable:
        path = tmp_path / "queries.test.yml"
        path.write_text(fixture, encoding="utf-8")
        command, stdin = [executable, "test", "rules", str(path)], None
    elif container:
        command, stdin = (
            [
                "docker",
                "exec",
                "-i",
                container,
                "promtool",
                "test",
                "rules",
                "/dev/stdin",
            ],
            fixture,
        )
    else:
        pytest.skip(
            "promtool unavailable; set PROMTOOL or opt in to an existing BIOETL_TEST_PROMTOOL_CONTAINER"
        )
    result = subprocess.run(
        command, input=stdin, capture_output=True, text=True, timeout=30
    )
    return result


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_blocker_drilldown_scope_matches_condition(tmp_path, profile):
    model = json.loads(Path("grafana", profile, "bioetl-incident-v1.json").read_bytes())
    panels = {p["id"]: p for p in _walk_panels(model["panels"])}
    checks = []
    inputs = []
    for metric in (
        "bioetl_runtime_current_blocker_reason_scoped",
        "bioetl_runtime_alert_condition_no_terminal_run_30m",
    ):
        for pipeline, kind in (
            ("audit", "backfill"),
            ("other", "backfill"),
            ("audit", "incremental"),
        ):
            inputs.append(
                {
                    "series": f'{metric}{{pipeline="{pipeline}",run_type="{kind}"}}',
                    "values": "1x2",
                }
            )
    inputs.append(
        {
            "series": 'bioetl_runtime_current_status_trusted{pipeline="clean",run_type="backfill"}',
            "values": "0x2",
        }
    )
    for name in ("audit", "clean", "other"):
        inputs.append(
            {
                "series": f'bioetl_runtime_pipeline_selector{{pipeline="{name}",pipeline_alias="workflow_{name}"}}',
                "values": "1x2",
            }
        )
    for panel_id, ref_id in ((16, "A"), (242, "F"), (242, "J"), (9101, "A")):
        panel = panels[panel_id]
        queries = panel["targets"] or panel["options"]["currentView"]["queries"]
        expr = next(q["expr"] for q in queries if q["refId"] == ref_id)
        for selection, count in (
            (".*", 2),
            ("audit", 1),
            ("workflow_audit", 1),
            ("workflow_clean", 0),
            ("absent", None),
        ):
            scoped = (
                expr.replace("$pipeline", selection)
                .replace("$trb_pipe", selection.removeprefix("workflow_"))
                .replace("$run_type", "backfill")
            )
            expected = count
            if panel_id != 16:
                scoped = f"count({scoped})"
                if not count:
                    expected = None
            checks.append(
                {
                    "expr": scoped,
                    "eval_time": "2m",
                    "exp_samples": []
                    if expected is None
                    else [{"labels": "{}", "value": expected}],
                }
            )
    result = _evaluate(
        tmp_path,
        {
            "rule_files": [],
            "tests": [
                {"interval": "1m", "input_series": inputs, "promql_expr_test": checks}
            ],
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_overview_alert_list_keeps_more_than_two_firing_alerts(tmp_path):
    overview = json.loads(
        Path("grafana/dashboards/bioetl-overview-v2.json").read_text()
    )
    assert all(panel["id"] != 2005 for panel in _walk_panels(overview["panels"]))
    query = "bioetl_incident_global_alerts"
    result = _evaluate(
        tmp_path,
        {
            "rule_files": [],
            "evaluation_interval": "1m",
            "tests": [
                {
                    "interval": "1m",
                    "input_series": [
                        {
                            "series": f'bioetl_incident_global_alerts{{alertname="BioETLTest{i}",state="FIRING"}}',
                            "values": "1",
                        }
                        for i in range(3)
                    ],
                    "promql_expr_test": [
                        {
                            "expr": f"count({query})",
                            "eval_time": "0m",
                            "exp_samples": [{"labels": "{}", "value": 3}],
                        }
                    ],
                }
            ],
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "panel_id,metric,labels",
    [
        (9996, "bioetl_workflow_runs_total", 'workflow="daily",status="failed"'),
        (
            9997,
            "bioetl_workflow_step_events_total",
            'workflow="daily",step_kind="pipeline",pipeline_context="sample",run_type_context="incremental",status="failed"',
        ),
    ],
)
@pytest.mark.parametrize("observed", [False, True])
def test_workflow_failed_event_counters_distinguish_absence_from_zero(
    tmp_path, panel_id, metric, labels, observed
):
    dashboard = json.loads(
        Path("grafana/dashboards/bioetl-incident-v1.json").read_text()
    )

    def walk(items):
        return [p for item in items for p in [item, *walk(item.get("panels", []))]]

    panel = next(p for p in walk(dashboard["panels"]) if p["id"] == panel_id)
    expr = panel["targets"][0]["expr"]
    for variable in ("workflow", "pipeline", "run_type"):
        expr = expr.replace("$" + variable, ".*")
    expr = expr.replace("$__range", "5m")
    result = _evaluate(
        tmp_path,
        {
            "rule_files": [],
            "tests": [
                {
                    "interval": "1m",
                    "input_series": (
                        [{"series": metric + "{" + labels + "}", "values": "4+0x5"}]
                        if observed
                        else []
                    ),
                    "promql_expr_test": [
                        {
                            "expr": expr,
                            "eval_time": "5m",
                            "exp_samples": [{"labels": "{}", "value": 0}]
                            if observed
                            else [],
                        }
                    ],
                }
            ],
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_signal_drilldown_evaluates_current_operands_not_selected_history(tmp_path):
    dashboard = json.loads(
        Path("grafana/dashboards-adaptive/bioetl-incident-v1.json").read_text()
    )

    def walk(items):
        return [p for item in items for p in [item, *walk(item.get("panels", []))]]

    panel = next(p for p in walk(dashboard["panels"]) if p["id"] == 22011)
    assert "GLOBAL / CURRENT" in panel["description"][:45]
    assert panel["options"]["viewMode"] == "current"
    expr = panel["options"]["currentView"]["queries"][0]["expr"]
    # Measurements appear only at the current clock. The same expression at a
    # selected historical end must remain empty, not synthesize evidence.
    result = _evaluate(
        tmp_path,
        {
            "rule_files": [],
            "evaluation_interval": "1h",
            "tests": [
                {
                    "interval": "1h",
                    "input_series": [
                        {
                            "series": 'bioetl_stage_lag_seconds{pipeline="sample",run_type="incremental",stage="ingestion"}',
                            "values": " ".join(["_"] * 240 + ["407.315231"]),
                        },
                        {
                            "series": 'bioetl_stage_backlog_records{pipeline="sample",run_type="incremental",stage="ingestion"}',
                            "values": " ".join(["_"] * 240 + ["48"]),
                        },
                    ],
                    "promql_expr_test": [
                        {
                            "expr": f"count({expr})",
                            "eval_time": "240h",
                            "exp_samples": [{"labels": "{}", "value": 2}],
                        },
                        {
                            "expr": f"sum({expr})",
                            "eval_time": "240h",
                            "exp_samples": [{"labels": "{}", "value": 455.315231}],
                        },
                        {"expr": expr, "eval_time": "1h", "exp_samples": []},
                    ],
                }
            ],
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("observed", [None, 0, -1, 864001, 863600])
def test_stage_clock_does_not_replace_event_time_with_push_or_scrape(
    tmp_path, observed
):
    from scripts.ops.observability.grafana._incident_explanations import (
        stage_clock_query,
    )

    inputs = [
        {
            "series": 'bioetl_stage_lag_seconds{pipeline="sample",run_type="incremental",stage="ingestion"}',
            "values": "407.315231+0x240",
        },
        {
            "series": 'push_time_seconds{job="bioetl",pipeline="sample",run_type="incremental"}',
            "values": "500000+0x240",
        },
        # A newer backfill publication must not refresh the old incremental.
        {
            "series": 'push_time_seconds{job="bioetl",pipeline="sample",run_type="backfill"}',
            "values": "864000+0x240",
        },
    ]
    if observed is not None:
        inputs.append(
            {
                "series": 'bioetl_stage_snapshot_observed_timestamp_seconds{pipeline="sample",run_type="incremental",stage="ingestion"}',
                "values": f"{observed}+0x240",
            }
        )
    expr = stage_clock_query()
    valid = observed is not None and 0 < observed <= 864000
    tests = [
        {
            "expr": f"count({expr})",
            "eval_time": "240h",
            "exp_samples": [{"labels": "{}", "value": 3}],
        },
        {
            "expr": f"count(({expr}) != -1)",
            "eval_time": "240h",
            "exp_samples": [{"labels": "{}", "value": 2 if valid else 1}],
        },
        {
            "expr": f"count(({expr}) == -1)",
            "eval_time": "240h",
            "exp_samples": [{"labels": "{}", "value": 1 if valid else 2}],
        },
        {
            "expr": f"max(({expr}) != -1)",
            "eval_time": "240h",
            "exp_samples": [
                {"labels": "{}", "value": max(500000, observed if valid else 0) * 1000}
            ],
        },
    ]
    result = _evaluate(
        tmp_path,
        {
            "rule_files": [],
            "evaluation_interval": "1h",
            "tests": [
                {"interval": "1h", "input_series": inputs, "promql_expr_test": tests}
            ],
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_stage_clock_without_gateway_or_crossing_remains_unknown_or_absent(tmp_path):
    from scripts.ops.observability.grafana._incident_explanations import (
        stage_clock_query,
    )

    expr = stage_clock_query()
    result = _evaluate(
        tmp_path,
        {
            "rule_files": [],
            "evaluation_interval": "1h",
            "tests": [
                {
                    "interval": "1h",
                    "input_series": [
                        {
                            "series": 'bioetl_stage_backlog_records{pipeline="sample",run_type="incremental",stage="output"}',
                            "values": "48+0x240",
                        }
                    ],
                    "promql_expr_test": [
                        {
                            "expr": f"count({expr})",
                            "eval_time": "240h",
                            "exp_samples": [{"labels": "{}", "value": 3}],
                        },
                        {
                            "expr": f"count(({expr}) == -1)",
                            "eval_time": "240h",
                            "exp_samples": [{"labels": "{}", "value": 3}],
                        },
                    ],
                },
                {
                    "interval": "1h",
                    "input_series": [],
                    "promql_expr_test": [
                        {"expr": expr, "eval_time": "240h", "exp_samples": []}
                    ],
                },
            ],
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_stage_clock_shows_observed_clocks_when_threshold_is_not_crossed(tmp_path):
    from scripts.ops.observability.grafana._incident_explanations import (
        stage_clock_query,
    )

    expr = stage_clock_query()
    result = _evaluate(
        tmp_path,
        {
            "rule_files": [],
            "evaluation_interval": "1h",
            "tests": [
                {
                    "interval": "1h",
                    "input_series": [
                        {
                            "series": 'bioetl_stage_lag_seconds{pipeline="sample",run_type="incremental",stage="ingestion"}',
                            "values": "0+0x240",
                        },
                        {
                            "series": 'bioetl_stage_backlog_records{pipeline="sample",run_type="incremental",stage="ingestion"}',
                            "values": "0+0x240",
                        },
                        {
                            "series": 'bioetl_stage_snapshot_observed_timestamp_seconds{pipeline="sample",run_type="incremental",stage="ingestion"}',
                            "values": "500000+0x240",
                        },
                    ],
                    "promql_expr_test": [
                        {
                            "expr": f"count({expr})",
                            "eval_time": "240h",
                            "exp_samples": [{"labels": "{}", "value": 4}],
                        },
                        {
                            "expr": f"count(({expr}) == -1)",
                            "eval_time": "240h",
                            "exp_samples": [{"labels": "{}", "value": 3}],
                        },
                    ],
                }
            ],
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr
    dashboard = json.loads(
        Path("grafana/dashboards/bioetl-incident-v1.json").read_text(encoding="utf-8")
    )
    panel = next(p for p in _walk_panels(dashboard["panels"]) if p["id"] == 22012)
    assert "Threshold crossings" in panel["targets"][0]["expr"]
    assert "Threshold crossings" in panel["description"]


def test_rank_score_does_not_masquerade_as_alert_severity():
    rules = yaml.safe_load(
        Path("grafana/prometheus-rules/bioetl_observability.yml").read_text()
    )
    alert = next(
        r
        for g in rules["groups"]
        for r in g["rules"]
        if r.get("alert") == "BioETLStageLagHigh"
    )
    assert alert["labels"]["severity"] == "warning"
    dashboard = json.loads(
        Path("grafana/dashboards/bioetl-incident-v1.json").read_text()
    )
    panel = next(p for p in dashboard["panels"] if p["id"] == 2010)
    override = next(
        o
        for o in panel["fieldConfig"]["overrides"]
        if o["matcher"]["options"] == "Severity"
    )
    props = {p["id"]: p["value"] for p in override["properties"]}
    assert props["displayName"] == "Diagnostic priority"
    assert props["mappings"][0]["options"]["2"]["text"] == "HIGH"
    assert props["mappings"][0]["options"]["1"]["text"] == "ELEVATED"
    assert "Not verified: no event timestamp" in panel["targets"][0]["expr"]
    # The first-window list is a bounded comparison. Its detailed table
    # keeps the age context and event clock available.
    full = next(
        child
        for root in dashboard["panels"]
        for child in root.get("panels", [])
        if child["id"] == 22010
    )
    freshness = next(
        o
        for o in full["fieldConfig"]["overrides"]
        if o["matcher"]["options"] == "Event freshness"
    )
    assert (
        next(p["value"] for p in freshness["properties"] if p["id"] == "custom.hidden")
        is False
    )
    order = next(
        t["options"]["indexByName"]
        for t in full["transformations"]
        if t["id"] == "organize"
    )
    assert order["freshness"] == order["confidence"] + 1


@pytest.mark.parametrize(
    "age",
    [
        0,
        86399,
        86400,
        86401,
        90000,
        259199,
        259200,
        259201,
        262800,
        604800,
        -1,
        None,
        864000,
    ],
)
def test_ingestion_age_obeys_alert_boundary_and_preserves_invalid_or_missing(
    tmp_path, age
):
    dashboard = json.loads(
        Path("grafana/dashboards/bioetl-overview-v2.json").read_text()
    )
    panel = next(p for p in _walk_panels(dashboard["panels"]) if p["id"] == 9606)
    inputs = [
        {
            "series": 'bioetl_data_freshness_seconds{pipeline="other",entity="outside"}',
            "values": "1+0x240",
        }
    ]
    if age is not None:
        inputs.append(
            {
                "series": 'bioetl_data_freshness_seconds{pipeline="chosen",entity="sample"}',
                "values": f"{864000 - age}+0x240",
            }
        )
    observed = age is not None and 0 <= age < 864000
    tests = [
        {
            "expr": panel["targets"][0]["expr"].replace("$pipeline", "chosen"),
            "eval_time": "240h",
            "exp_samples": [{"labels": "{}", "value": age / 3600 if observed else -1}],
        }
    ]
    result = _evaluate(
        tmp_path,
        {
            "rule_files": [],
            "evaluation_interval": "1h",
            "tests": [
                {
                    "interval": "1h",
                    "input_series": inputs,
                    "promql_expr_test": tests,
                }
            ],
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_ingestion_age_thresholds_share_one_prometheus_result():
    dashboard = json.loads(
        Path("grafana/dashboards/bioetl-overview-v2.json").read_text()
    )
    panel = next(p for p in _walk_panels(dashboard["panels"]) if p["id"] == 9606)
    (age,) = panel["targets"]
    assert "bioetl_data_freshness_seconds" in age["expr"]
    calculations = {
        transform["options"]["alias"]: transform["options"]["binary"]["left"]
        for transform in panel["transformations"]
    }
    assert calculations == {
        "Threshold": age["legendFormat"],
        "Evaluated at": "Time",
    }
    (coverage_link,) = panel["links"]
    assert coverage_link["title"] == "Inspect required metric families"
    for scope in ("viewPanel=9491", "${pipeline:queryparam}", "${__url_time_range}"):
        assert scope in coverage_link["url"]
    threshold = next(
        override
        for override in panel["fieldConfig"]["overrides"]
        if override["matcher"]["options"] == "Threshold"
    )
    mappings = next(
        prop["value"] for prop in threshold["properties"] if prop["id"] == "mappings"
    )
    assert mappings[0]["options"]["-1"]["text"] == "UNKNOWN"
    ranges = [
        (
            entry["options"]["from"],
            entry["options"]["to"],
            entry["options"]["result"]["text"],
        )
        for entry in mappings[1:]
    ]
    assert ranges == [(0, 24, "≤24h"), (24, 72, "WARN"), (72, None, "CRIT")]


def test_ingestion_age_deduplicates_sources_before_taking_oldest_entity(tmp_path):
    dashboard = json.loads(
        Path("grafana/dashboards/bioetl-overview-v2.json").read_text()
    )
    panel = next(p for p in _walk_panels(dashboard["panels"]) if p["id"] == 9606)
    inputs = [
        {
            "series": f'bioetl_data_freshness_seconds{{pipeline="chosen",entity="same",job="{job}"}}',
            "values": f"{stamp}+0x240",
        }
        for job, stamp in [("old", 1), ("new", 863900)]
    ] + [
        {
            "series": 'bioetl_data_freshness_seconds{pipeline="chosen",entity="future"}',
            "values": "864001+0x240",
        },
        {
            "series": 'bioetl_data_freshness_seconds{pipeline="chosen",entity="invalid"}',
            "values": "0+0x240",
        },
    ]
    tests = [
        {
            "expr": panel["targets"][0]["expr"].replace("$pipeline", "chosen"),
            "eval_time": "240h",
            "exp_samples": [{"labels": "{}", "value": 100 / 3600}],
        }
    ]
    result = _evaluate(
        tmp_path,
        {
            "rule_files": [],
            "evaluation_interval": "1h",
            "tests": [
                {"interval": "1h", "input_series": inputs, "promql_expr_test": tests}
            ],
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _fleet_targets(profile):
    dashboard = json.loads(
        Path("grafana", profile, "bioetl-overview-v2.json").read_bytes()
    )
    panel = next(p for p in _walk_panels(dashboard["panels"]) if p["id"] == 9605)
    if profile == "dashboards":
        assert "selected period end" in panel["description"]
        return panel["targets"]
    assert panel["options"]["currentView"]["clockScope"] == "global"
    return panel["options"]["currentView"]["queries"]


def test_fleet_profiles_share_short_queries_and_identify_incomplete_totals():
    queries = _fleet_targets("dashboards")
    assert queries == _fleet_targets("dashboards-adaptive")
    assert len(queries) == 2
    for query in queries:
        assert len(query["expr"]) <= 200
        assert "run_id" not in query["expr"]
        assert "{{coverage}}" in query["legendFormat"]
    for profile in ("dashboards", "dashboards-adaptive"):
        dashboard = json.loads(
            Path("grafana", profile, "bioetl-overview-v2.json").read_bytes()
        )
        panel = next(p for p in _walk_panels(dashboard["panels"]) if p["id"] == 9605)
        mappings = panel["fieldConfig"]["defaults"]["mappings"]
        assert any(
            m["options"].get("-1", {}).get("text") == "UNKNOWN" for m in mappings
        )
        assert "INCOMPLETE" in panel["description"]


_ALERT_GROUPS = {
    "bioetl_control_plane_traceability_observability",
    "bioetl_dq_observability",
    "bioetl_monitoring_stack_observability",
    "bioetl_optional_docker_runtime_stability",
    "bioetl_pipeline_runtime_observability",
    "bioetl_provider_health_observability",
}


def _fleet_telemetry(groups, scenario):
    scrape = {"down": "1 1 1 1 0", "stale_scrape": "1 _ _ _ _"}.get(scenario, "1+0x4")
    inputs = [{"series": 'up{job="prometheus",instance="local"}', "values": scrape}]
    if scenario == "no_scrape":
        inputs.clear()
    if scenario == "retired_instead_of_active":
        groups = ["bioetl", *groups[1:]]
    for index, group in enumerate(groups):
        if scenario == "missing" or (scenario == "partial" and not index):
            continue
        instance = "other" if scenario == "split" and not index else "local"
        labels = (
            f'{{job="prometheus",instance="{instance}",rule_group="rules.yml;{group}"}}'
        )
        stale = scenario == "stale_rules" and not index
        failed = scenario == "failure" and not index
        inputs.append(
            {
                "series": "prometheus_rule_group_last_evaluation_timestamp_seconds"
                + labels,
                "values": "180+0x4"
                if scenario == "future_rule" and not index
                else ("0+0x4" if stale else "0+30x4"),
            }
        )
        if scenario != "missing_failures" or index:
            inputs.append(
                {
                    "series": "prometheus_rule_evaluation_failures_total" + labels,
                    "values": "0 0 0 0 1" if failed else "0+0x4",
                }
            )
    return inputs


@pytest.mark.parametrize(
    "scenario",
    [
        "healthy",
        "down",
        "no_scrape",
        "split",
        "stale_scrape",
        "missing",
        "partial",
        "retired_instead_of_active",
        "stale_rules",
        "future_rule",
        "failure",
        "missing_failures",
    ],
)
@pytest.mark.parametrize("events", [True, False])
def test_current_alert_counts_do_not_turn_missing_scrape_into_zero(
    tmp_path, scenario, events
):
    rules_dir = Path("grafana/prometheus-rules")
    groups = [
        group
        for path in sorted(rules_dir.glob("*.yml"))
        for group in yaml.safe_load(path.read_bytes())["groups"]
    ]
    alert_groups = [g["name"] for g in groups if any("alert" in r for r in g["rules"])]
    assert sorted(alert_groups) == sorted(_ALERT_GROUPS)
    expr = next(
        r["expr"]
        for g in groups
        for r in g["rules"]
        if r.get("record") == "bioetl_fleet_alerts"
    )
    coverage_expr = next(
        r["expr"]
        for g in groups
        for r in g["rules"]
        if r.get("record") == "bioetl_alert_rules_coverage"
    )
    expr = expr.replace("bioetl_alert_rules_coverage", f"({coverage_expr})")
    inputs = _fleet_telemetry(alert_groups, scenario)
    inputs.append(
        {
            "series": 'ALERTS{alertname="UnrelatedAlert",alertstate="firing"}',
            "values": "1+0x4",
        }
    )
    inputs.append(
        {
            "series": 'ALERTS{alertname="BioETLOld",alertstate="pending"}',
            "values": "1 _ _ _ _",
        }
    )
    if events:
        inputs.extend(
            {
                "series": f'ALERTS{{alertname="BioETLTest{i}",alertstate="{state}"}}',
                "values": "1+0x4",
            }
            for i, state in enumerate(["firing", "firing", "firing", "pending"])
        )
    coverage = "verified" if scenario == "healthy" else "INCOMPLETE"
    samples = [
        {
            "labels": f'{{alertstate="{state}",coverage="{coverage}"}}',
            "value": value if events else 0,
        }
        for state, value in (("firing", 3), ("pending", 1))
        if events or scenario == "healthy"
    ]
    result = _evaluate(
        tmp_path,
        {
            "rule_files": [],
            "tests": [
                {
                    "interval": "30s",
                    "input_series": inputs,
                    "promql_expr_test": [
                        {"expr": expr, "eval_time": "2m", "exp_samples": samples},
                    ],
                }
            ],
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_fleet_panels_show_unknown_on_missing_or_stale_recording(tmp_path):
    series = 'bioetl_fleet_alerts{alertstate="firing",coverage="verified"}'
    cases = []
    for values in (None, "0 _ _", "0+0x2"):
        checks = []
        for target in _fleet_targets("dashboards"):
            present = values == "0+0x2" and target["refId"] == "A"
            sample = (
                {"labels": series, "value": 0}
                if present
                else {"labels": '{coverage="unverified"}', "value": -1}
            )
            checks.append(
                {"expr": target["expr"], "eval_time": "1m", "exp_samples": [sample]}
            )
        cases.append(
            {
                "interval": "30s",
                "input_series": [{"series": series, "values": values}]
                if values
                else [],
                "promql_expr_test": checks,
            }
        )
    result = _evaluate(tmp_path, {"rule_files": [], "tests": cases})
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
@pytest.mark.parametrize("age", [86399, 86400, 86401, -60, 864000, None])
def test_incident_stale_entities_filters_invalid_timestamps_before_aggregation(
    tmp_path, profile, age
):
    dashboard = json.loads(
        Path("grafana", profile, "bioetl-incident-v1.json").read_bytes()
    )
    panel = next(p for p in _walk_panels(dashboard["panels"]) if p["id"] == 7)
    t = 864000
    inputs = []
    if age is not None:
        inputs.append(
            {
                "series": 'bioetl_data_freshness_seconds{pipeline="audit",entity="one",instance="valid"}',
                "values": f"{t - age}+0x240",
            }
        )
        # A future duplicate must not conceal the valid observation of this entity.
        inputs.append(
            {
                "series": 'bioetl_data_freshness_seconds{pipeline="audit",entity="one",instance="future"}',
                "values": f"{t + 3600}+0x240",
            }
        )
    samples = (
        [{"labels": "{}", "value": int(age > 86400)}]
        if age is not None and 0 <= age < t
        else []
    )
    result = _evaluate(
        tmp_path,
        {
            "rule_files": [],
            "evaluation_interval": "1h",
            "tests": [
                {
                    "interval": "1h",
                    "input_series": inputs,
                    "promql_expr_test": [
                        {
                            "expr": panel["targets"][0]["expr"].replace(
                                "$trb_pipe", "audit"
                            ),
                            "eval_time": "240h",
                            "exp_samples": samples,
                        }
                    ],
                }
            ],
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
@pytest.mark.parametrize("latest", ["incremental", "backfill"])
def test_incident_terminal_ratio_follows_completion_clock(tmp_path, profile, latest):
    dashboard = json.loads(
        Path("grafana", profile, "bioetl-incident-v1.json").read_bytes()
    )
    panel = next(p for p in _walk_panels(dashboard["panels"]) if p["id"] == 220)
    inputs = []
    for run_type, ratio in (("incremental", 0), ("backfill", 0.4)):
        labels = f'pipeline="audit",run_type="{run_type}"'
        inputs.extend(
            [
                {
                    "series": f"bioetl_runtime_terminal_run_error_rate{{{labels}}}",
                    "values": str(ratio) + "+0x30",
                },
                {
                    "series": f"bioetl_runtime_terminal_run_timestamp{{{labels}}}",
                    "values": ("1740" if run_type == latest else "1200") + "+0x30",
                },
            ]
        )
    expr = (
        panel["targets"][0]["expr"]
        .replace("$trb_pipe", "audit")
        .replace("$run_type", ".*")
    )
    result = _evaluate(
        tmp_path,
        {
            "rule_files": [],
            "evaluation_interval": "1m",
            "tests": [
                {
                    "interval": "1m",
                    "input_series": inputs,
                    "promql_expr_test": [
                        {
                            "expr": f"sum(({expr}) and on(run_type) bioetl_runtime_terminal_run_timestamp)",
                            "eval_time": "30m",
                            "exp_samples": [
                                {
                                    "labels": "{}",
                                    "value": 0 if latest == "incremental" else 0.4,
                                }
                            ],
                        }
                    ],
                }
            ],
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
@pytest.mark.parametrize(
    "coverage,events,expected",
    [(True, False, 4), (True, True, 3), (False, False, 5), (False, True, 5)],
)
def test_alert_history_uses_shared_verified_coverage(
    tmp_path, profile, coverage, events, expected
):
    dashboard = json.loads(
        Path("grafana", profile, "bioetl-incident-v1.json").read_bytes()
    )
    panel = next(p for p in _walk_panels(dashboard["panels"]) if p["id"] == 2006)
    inputs = []
    if coverage:
        inputs.append(
            {
                "series": 'bioetl_alert_rules_coverage{instance="local",job="prometheus"}',
                "values": "7+0x2",
            }
        )
    if events:
        inputs.append(
            {
                "series": 'ALERTS{alertname="BioETLTest",alertstate="firing"}',
                "values": "1+0x2",
            }
        )
    expression = panel["targets"][1]["expr"].replace(
        "${alert_history:doublequote}", '""'
    )
    result = _evaluate(
        tmp_path,
        {
            "rule_files": [],
            "evaluation_interval": "30s",
            "tests": [
                {
                    "interval": "30s",
                    "input_series": inputs,
                    "promql_expr_test": [
                        {
                            "expr": expression,
                            "eval_time": "1m",
                            "exp_samples": [{"labels": "{}", "value": expected}],
                        }
                    ],
                }
            ],
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
@pytest.mark.parametrize(
    "signal,gap,expected",
    [(0, None, None), (0, 0, 0), (0, 1, None), (1, None, 1), (1, 1, 1)],
)
def test_replay_and_ledger_require_coverage_for_zero(
    tmp_path, profile, signal, gap, expected
):
    dashboard = json.loads(
        Path("grafana", profile, "bioetl-incident-v1.json").read_bytes()
    )
    inputs = [
        {
            "series": f'{metric}{{pipeline="audit",run_type="backfill"}}',
            "values": str(signal),
        }
        for metric in ("bioetl_cpr", "bioetl_cpl")
    ]
    if gap is not None:
        inputs.append(
            {
                "series": 'bioetl_cpt{pipeline="audit",run_type="backfill"}',
                "values": str(gap),
            }
        )
    queries = []
    for panel_id in (891, 893):
        panel = next(
            p for p in _walk_panels(dashboard["panels"]) if p["id"] == panel_id
        )
        targets = (
            panel["targets"]
            if profile == "dashboards"
            else panel["options"]["currentView"]["queries"]
        )
        expr = (
            targets[0]["expr"]
            .replace("$trb_pipe", "audit")
            .replace("$run_type", "backfill")
        )
        queries.append(
            {
                "expr": expr,
                "eval_time": "0m",
                "exp_samples": []
                if expected is None
                else [{"labels": "{}", "value": expected}],
            }
        )
    result = _evaluate(
        tmp_path,
        {
            "rule_files": [],
            "tests": [
                {
                    "interval": "1m",
                    "input_series": inputs,
                    "promql_expr_test": queries,
                }
            ],
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
@pytest.mark.parametrize(
    "observations,expected",
    [
        ([], None),
        ([("pressure_check", "disabled", "0")], -1),
        ([("pressure_check", "psutil", "0")], 0),
        ([("pressure_check", "psutil", "1")], 1),
        ([("pressure_check", "psutil", "1 0")], 0),
        ([("pressure_check", "disabled", "0"), ("recovery", "psutil", "0")], None),
        ([("pressure_check", "psutil", "1"), ("recovery", "disabled", "0")], 1),
    ],
)
def test_memory_pressure_uses_latest_measured_stage(
    tmp_path, profile, observations, expected
):
    dashboard = json.loads(
        Path("grafana", profile, "bioetl-incident-v1.json").read_bytes()
    )
    panel = next(p for p in _walk_panels(dashboard["panels"]) if p["id"] == 21)
    inputs = [
        {
            "series": f'bioetl_memory_pressure_state{{pipeline="audit",stage="{stage}",monitor_mode="{mode}"}}',
            "values": values,
        }
        for stage, mode, values in observations
    ]
    expression = panel["targets"][0]["expr"].replace("${trb_pipe}", "audit")
    result = _evaluate(
        tmp_path,
        {
            "rule_files": [],
            "tests": [
                {
                    "interval": "1m",
                    "input_series": inputs,
                    "promql_expr_test": [
                        {
                            "expr": expression,
                            "eval_time": "1m",
                            "exp_samples": []
                            if expected is None
                            else [{"labels": "{}", "value": expected}],
                        }
                    ],
                }
            ],
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
@pytest.mark.parametrize(
    "panel_id,domain,scope",
    [
        (4, "dq", 'pipeline="audit"'),
        (5, "control_plane", 'pipeline="audit",run_type="backfill"'),
        (6, "provider", 'provider="audit"'),
    ],
)
def test_incident_observed_count_and_coverage_share_period_end(
    tmp_path, profile, panel_id, domain, scope
):
    dashboard = json.loads(
        Path("grafana", profile, "bioetl-incident-v1.json").read_bytes()
    )
    panel = next(p for p in _walk_panels(dashboard["panels"]) if p["id"] == panel_id)
    assert panel["options"]["reduceOptions"]["calcs"] == ["last"]
    for target in panel["targets"]:
        assert target["instant"] is True and target["range"] is False
    coverage = next(
        item
        for item in panel["fieldConfig"]["overrides"]
        if item["matcher"]["options"] == "Coverage"
    )
    mappings = next(
        item["value"] for item in coverage["properties"] if item["id"] == "mappings"
    )[0]["options"]
    expected_mappings = {
        "-1": "INCOMPLETE",
        "0": "INCOMPLETE",
        "1": "COMPLETE",
    }
    if domain == "provider":
        expected_mappings["2"] = "INCOMPLETE · NO OBSERVATIONS"
    assert {key: value["text"] for key, value in mappings.items()} == expected_mappings

    expressions = [
        target["expr"]
        .replace("$trb_pipe", "audit")
        .replace("$provider", "audit")
        .replace("$run_type", "backfill")
        for target in panel["targets"]
    ]
    stale_incomplete = None if domain == "control_plane" else -1
    observations = [
        ("0", "1", 0, 1),
        ("stale", "0", stale_incomplete, 0),
        ("1", "0", 1, 0),
        ("stale", "stale", None, -1),
        ("1", "stale", 1, -1),
    ]
    if domain == "provider":
        # A sampled histogram with zero observations cannot establish a latency
        # condition. Positive signals from other conditions remain visible.
        observations.extend([("0", "0", -1, 2), ("1", "0", 1, 2)])
    count_metric = (
        "bioetl_cp_alert_scoped"
        if domain == "control_plane"
        else f"bioetl_runtime_{domain}_alert_count"
    )
    cases = []
    for final, final_coverage, expected, expected_coverage in observations:
        inputs = [
            {
                "series": f"{count_metric}{{{scope}}}",
                "values": f"0 {final}",
            },
            {
                "series": f"bioetl_runtime_{domain}_alert_complete{{{scope}}}",
                "values": f"1 {final_coverage}",
            },
        ]
        if domain == "provider" and expected_coverage == 2:
            inputs.append(
                {
                    "series": 'bioetl_provider_hist_observations_30m{provider="audit",histogram="adapter_latency"}',
                    "values": "1 0",
                }
            )
        cases.append(
            {
                "interval": "1m",
                "input_series": inputs,
                "promql_expr_test": [
                    {
                        "expr": expressions[0],
                        "eval_time": "0m",
                        "exp_samples": [{"labels": "{}", "value": 0}],
                    },
                    {
                        "expr": expressions[0],
                        "eval_time": "1m",
                        "exp_samples": []
                        if expected is None
                        else [{"labels": "{}", "value": expected}],
                    },
                    {
                        "expr": expressions[1],
                        "eval_time": "0m",
                        "exp_samples": [{"labels": "{}", "value": 1}],
                    },
                    {
                        "expr": expressions[1],
                        "eval_time": "1m",
                        "exp_samples": [{"labels": "{}", "value": expected_coverage}],
                    },
                ],
            }
        )
    result = _evaluate(tmp_path, {"rule_files": [], "tests": cases})
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_replay_blocker_alias_cutover_preserves_lower_bounds(tmp_path, profile):
    model = json.loads(Path("grafana", profile, "bioetl-incident-v1.json").read_bytes())
    panel = next(p for p in _walk_panels(model["panels"]) if p["id"] == 130)
    expressions = [target["expr"] for target in panel["targets"]]
    cases = []
    for duration, ticks in (("30m", 60), ("12h", 1440)):
        half = ticks // 2
        for pipeline in ("audit", ".*"):
            count, coverage = [
                expr.replace("$trb_pipe", pipeline)
                .replace("$run_type", "backfill")
                .replace("$__range", duration)
                for expr in expressions
            ]
            for complete, events, integrity in (
                (False, 0, 0),
                (False, 1, 1),
                (True, 0, 0),
                (True, 1, 1),
            ):
                labels = 'pipeline="audit",run_type="backfill"'
                # The old counter can coexist in the TSDB and must not contribute.
                inputs = [
                    {
                        "series": f"bioetl_trb_e{{{labels}}}",
                        "values": f"0+5x{ticks}",
                    },
                    {
                        "series": f'bioetl_trb_i{{{labels},family="integrity"}}',
                        "values": f"{integrity * 0.5}x{ticks}",
                    },
                    {
                        "series": f'bioetl_trb_total{{{labels},family="risk"}}',
                        "values": f"0x{half} {events}x{half - 1}",
                    },
                    {
                        "series": f"bioetl_trb_s{{{labels}}}",
                        "values": (
                            f"30x{ticks}" if complete else f"_x{half + 1} 30x{half - 1}"
                        ),
                    },
                ]
                total = events + integrity
                cases.append(
                    {
                        "interval": "30s",
                        "input_series": inputs,
                        "promql_expr_test": [
                            {
                                "expr": count,
                                "eval_time": duration,
                                "exp_samples": [{"labels": "{}", "value": total}]
                                if complete or total
                                else [],
                            },
                            {
                                "expr": coverage,
                                "eval_time": duration,
                                "exp_samples": [
                                    {"labels": "{}", "value": 1 if complete else 0.5}
                                ],
                            },
                        ],
                    }
                )
    result = _evaluate(tmp_path, {"rule_files": [], "tests": cases})
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_replay_blocker_count_distinguishes_missing_coverage(tmp_path, profile):
    dashboard = json.loads(
        Path("grafana", profile, "bioetl-incident-v1.json").read_bytes()
    )
    panel = next(p for p in _walk_panels(dashboard["panels"]) if p["id"] == 130)
    expressions = [
        target["expr"]
        .replace("$trb_pipe", "audit")
        .replace("$run_type", "backfill")
        .replace("$__range", "2m")
        for target in panel["targets"]
    ]
    cases = []
    for signal, coverage, expected, expected_coverage in (
        (None, 1, 0, 1),
        (None, 0, None, 0),
        (1, 0, 1, 0),
        (None, None, None, -1),
        (1, None, 1, -1),
    ):
        inputs = []
        if signal is not None:
            inputs.append(
                {
                    "series": 'bioetl_trb_i{pipeline="audit",run_type="backfill",family="integrity"}',
                    "values": f"{signal}+0x4",
                }
            )
        if coverage is not None:
            inputs.append(
                {
                    "series": 'bioetl_trb_s{pipeline="audit",run_type="backfill"}',
                    "values": f"{coverage * 30}+0x4",
                }
            )
        cases.append(
            {
                "interval": "30s",
                "input_series": inputs,
                "promql_expr_test": [
                    {
                        "expr": expressions[0],
                        "eval_time": "2m",
                        "exp_samples": []
                        if expected is None
                        else [{"labels": "{}", "value": expected}],
                    },
                    {
                        "expr": expressions[1],
                        "eval_time": "2m",
                        "exp_samples": [{"labels": "{}", "value": expected_coverage}],
                    },
                ],
            }
        )
    result = _evaluate(tmp_path, {"rule_files": [], "tests": cases})
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_memory_pressure_does_not_reuse_earlier_ok_when_disabled(tmp_path, profile):
    dashboard = json.loads(
        Path("grafana", profile, "bioetl-incident-v1.json").read_bytes()
    )
    panel = next(p for p in _walk_panels(dashboard["panels"]) if p["id"] == 21)
    assert panel["targets"][0]["instant"] is True
    assert panel["targets"][0]["range"] is False
    assert panel["options"]["reduceOptions"]["calcs"] == ["last"]
    inputs = [
        {
            "series": 'bioetl_memory_pressure_state{pipeline="audit",stage="pressure_check",monitor_mode="psutil"}',
            "values": "0 stale",
        },
        {
            "series": 'bioetl_memory_pressure_state{pipeline="audit",stage="pressure_check",monitor_mode="disabled"}',
            "values": "_ 0",
        },
    ]
    expression = panel["targets"][0]["expr"].replace("${trb_pipe}", "audit")
    result = _evaluate(
        tmp_path,
        {
            "rule_files": [],
            "tests": [
                {
                    "interval": "1m",
                    "input_series": inputs,
                    "promql_expr_test": [
                        {
                            "expr": expression,
                            "eval_time": "0m",
                            "exp_samples": [{"labels": "{}", "value": 0}],
                        },
                        {
                            "expr": expression,
                            "eval_time": "1m",
                            "exp_samples": [{"labels": "{}", "value": -1}],
                        },
                    ],
                }
            ],
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("count", [0, 3, 6, 11, 20, 21, 50])
def test_ranked_rules_retain_all_equal_priority_suspects(tmp_path, count):
    rules = yaml.safe_load(
        Path("grafana/prometheus-rules/bioetl_observability.yml").read_bytes()
    )
    expression = next(
        rule["expr"]
        for group in rules["groups"]
        for rule in group["rules"]
        if rule.get("record") == "bioetl_incident_ranked_runtime"
    )
    inputs = [
        {
            "series": f'bioetl_runtime_current_blocker_reason{{pipeline="audit_{index}",run_type="backfill",reason="failed_run",severity="failing",action_target="runtime"}}',
            "values": "1",
        }
        for index in range(count)
    ]
    result = _evaluate(
        tmp_path,
        {
            "rule_files": [],
            "tests": [
                {
                    "interval": "1m",
                    "input_series": inputs,
                    "promql_expr_test": [
                        {
                            "expr": f"count(({expression}) > 0)",
                            "eval_time": "0m",
                            "exp_samples": [{"labels": "{}", "value": count}]
                            if count
                            else [],
                        }
                    ],
                }
            ],
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "age,bronze,expected", [(1799, 20, 0.4), (1800, 20, None), (1799, 19, None)]
)
def test_terminal_exposure_uses_exact_age_and_record_floor(
    tmp_path, age, bronze, expected
):
    rules = yaml.safe_load(
        Path("grafana/prometheus-rules/bioetl_observability.yml").read_bytes()
    )
    recordings = {
        rule["record"]: rule["expr"]
        for group in rules["groups"]
        for rule in group["rules"]
        if "record" in rule
    }
    timestamp = recordings["bioetl_runtime_terminal_run_timestamp"]
    ratio = recordings["bioetl_runtime_terminal_run_error_rate"].replace(
        "bioetl_runtime_terminal_run_timestamp", f"({timestamp})"
    )
    labels = 'pipeline="audit",run_type="backfill",exposure_source="terminal"'
    inputs = [
        {
            "series": f"bioetl_terminal_run_exposure_timestamp_seconds{{{labels}}}",
            "values": str(3600 - age) + "+0x60",
        },
        {
            "series": f"bioetl_terminal_run_bronze_records{{{labels}}}",
            "values": str(bronze) + "+0x60",
        },
        {"series": f"bioetl_terminal_run_error_events{{{labels}}}", "values": "8+0x60"},
    ]
    result = _evaluate(
        tmp_path,
        {
            "rule_files": [],
            "tests": [
                {
                    "interval": "1m",
                    "input_series": inputs,
                    "promql_expr_test": [
                        {
                            "expr": ratio,
                            "eval_time": "60m",
                            "exp_samples": []
                            if expected is None
                            else [
                                {
                                    "labels": '{pipeline="audit",run_type="backfill"}',
                                    "value": expected,
                                }
                            ],
                        }
                    ],
                }
            ],
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _provisioned_alert_coverage() -> tuple[list[str], str]:
    groups = [
        group
        for path in sorted(Path("grafana/prometheus-rules").glob("*.yml"))
        for group in yaml.safe_load(path.read_bytes())["groups"]
    ]
    alert_groups = [
        group["name"]
        for group in groups
        if any("alert" in rule for rule in group["rules"])
    ]
    (expression,) = (
        rule["expr"]
        for group in groups
        for rule in group["rules"]
        if rule.get("record") == "bioetl_alert_rules_coverage"
    )
    return alert_groups, expression


def test_alert_coverage_requires_the_exact_provisioned_group_set() -> None:
    """A removed group must not keep totals incomplete, or displace a live group."""
    active, expr = _provisioned_alert_coverage()
    (selector,) = re.findall(r'rule_group=~"\.[*];\(([^"]+)\)"', expr)
    assert active and len(active) == len(set(active))
    assert sorted(selector.split("|")) == sorted(active)
    assert re.search(rf"\)\s*==\s*{len(active)}\s*\)", expr)


@pytest.mark.parametrize(
    "age,counter_age,verified",
    [(-60, 0, False), (0, 44, True), (74, 44, True), (75, 44, False), (0, 45, False)],
)
def test_alert_rule_coverage_uses_exact_freshness_boundaries(
    tmp_path, age, counter_age, verified
):
    alert_groups, expression = _provisioned_alert_coverage()
    assert sorted(alert_groups) == sorted(_ALERT_GROUPS)
    inputs = [{"series": 'up{job="prometheus",instance="local"}', "values": "1+0x120"}]
    for index, group in enumerate(alert_groups):
        labels = f'job="prometheus",instance="local",rule_group="rules.yml;{group}"'
        inputs.extend(
            [
                {
                    "series": f"prometheus_rule_group_last_evaluation_timestamp_seconds{{{labels}}}",
                    "values": f"{120 - age if index == 0 else 120}+0x120",
                },
                {
                    "series": f"prometheus_rule_evaluation_failures_total{{{labels}}}",
                    "values": f"0+0x{120 - counter_age if index == 0 else 120}",
                },
            ]
        )
    result = _evaluate(
        tmp_path,
        {
            "rule_files": [],
            "evaluation_interval": "1s",
            "tests": [
                {
                    "interval": "1s",
                    "input_series": inputs,
                    "promql_expr_test": [
                        {
                            "expr": expression,
                            "eval_time": "2m",
                            "exp_samples": [
                                {
                                    "labels": '{instance="local",job="prometheus"}',
                                    "value": len(alert_groups),
                                }
                            ]
                            if verified
                            else [],
                        }
                    ],
                }
            ],
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr

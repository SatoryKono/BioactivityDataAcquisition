"""Incident 9102: Monitoring quality must follow the oldest required rule group."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest
import yaml

pytestmark = pytest.mark.integration

_RULES = Path("grafana/prometheus-rules/bioetl_observability.yml")
_CONTROL_PLANE = Path(
    "grafana/prometheus-rules/bioetl_control_plane_current_status.yml"
)
_REQUIRED_GROUPS = (
    "bioetl_runtime_dashboard_recording",
    "bioetl_monitoring_stack_observability",
    "bioetl_optional_docker_runtime_stability",
    "bioetl_pipeline_runtime_observability",
    "bioetl_control_plane_traceability_observability",
    "bioetl_dq_observability",
    "bioetl_provider_health_observability",
)
_STALE_GROUP = "bioetl_provider_health_observability"


def _walk_panels(items):
    return [
        panel
        for item in items
        for panel in [item, *_walk_panels(item.get("panels", []))]
    ]


def _panel_queries(profile: str) -> dict[str, str]:
    path = Path("grafana") / profile / "bioetl-incident-v1.json"
    dashboard = json.loads(path.read_text(encoding="utf-8"))
    panel = next(
        item for item in _walk_panels(dashboard["panels"]) if item.get("id") == 9102
    )
    if profile == "dashboards":
        targets = panel["targets"]
    else:
        targets = panel["options"]["currentView"]["queries"]
    queries = {target["refId"]: target["expr"] for target in targets}
    return {
        "quality": queries["B"]
        .replace("$pipeline", "chembl_assay")
        .replace("$run_type", "backfill"),
        "rule_age": queries["C"],
    }


def _series(instance: str, group: str, values: str) -> dict[str, str]:
    return {
        "series": (
            "prometheus_rule_group_last_evaluation_timestamp_seconds"
            f'{{job="prometheus",instance="{instance}",'
            f'rule_group="grafana/prometheus-rules/bioetl_observability.yml;{group}"}}'
        ),
        "values": values,
    }


def _inputs(*, stale: bool) -> list[dict[str, str]]:
    rows = [
        {
            "series": (
                'bioetl_pipeline_runs_total{pipeline="chembl_assay",'
                'run_type="backfill",status="success"}'
            ),
            "values": "1+0x20",
        },
        {
            "series": (
                "prometheus_rule_evaluation_failures_total"
                '{job="prometheus",instance="local",'
                'rule_group="grafana/prometheus-rules/bioetl_observability.yml;'
                'bioetl_runtime_dashboard_recording"}'
            ),
            "values": "0+0x20",
        },
    ]
    for group in _REQUIRED_GROUPS:
        values = "0+60x14 840+0x6" if stale and group == _STALE_GROUP else "0+60x20"
        rows.append(_series("local", group, values))
    return rows


def _evaluate(tmp_path: Path, fixture: dict) -> subprocess.CompletedProcess[str]:
    executable = os.environ.get("PROMTOOL") or shutil.which("promtool")
    container = os.environ.get("BIOETL_TEST_PROMTOOL_CONTAINER")
    payload = yaml.safe_dump(fixture, sort_keys=False)
    if executable:
        path = tmp_path / "incident-9102.test.yml"
        path.write_text(payload, encoding="utf-8")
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
            payload,
        )
    else:
        pytest.skip(
            "promtool unavailable; set PROMTOOL or BIOETL_TEST_PROMTOOL_CONTAINER"
        )
    return subprocess.run(
        command, input=stdin, capture_output=True, text=True, timeout=60
    )


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_monitor_coverage_uses_oldest_required_group_age(tmp_path, profile):
    queries = _panel_queries(profile)
    result = _evaluate(
        tmp_path,
        {
            "rule_files": [str(_RULES.resolve()), str(_CONTROL_PLANE.resolve())],
            "evaluation_interval": "1m",
            "tests": [
                {
                    "interval": "1m",
                    "input_series": _inputs(stale=True),
                    "promql_expr_test": [
                        {
                            "expr": queries["rule_age"],
                            "eval_time": "19m",
                            "exp_samples": [
                                {
                                    "labels": (
                                        '{__name__="bioetl_runtime_required_rule_age_seconds"}'
                                    ),
                                    "value": 300,
                                }
                            ],
                        },
                        {
                            "expr": queries["quality"],
                            "eval_time": "19m",
                            "exp_samples": [
                                {
                                    "labels": '{k="stages"}',
                                    "value": -1,
                                },
                                {
                                    "labels": (
                                        '{__name__="bioetl_runtime_trust_gap_active_10m",'
                                        'k="quality"}'
                                    ),
                                    "value": 1,
                                },
                            ],
                        },
                    ],
                }
            ],
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr

# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""INC-01 / #14576: bool + and/unless must not match on value-0 series."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

RULES_PATH = Path("grafana/prometheus-rules/bioetl_observability.yml")
pytestmark = pytest.mark.integration


def _load_rules() -> dict:
    payload = yaml.safe_load(RULES_PATH.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


def _record_map(payload: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for group in payload.get("groups", []):
        for rule in group.get("rules", []):
            name = rule.get("record")
            if isinstance(name, str):
                out[name] = rule
    return out


def test_inc01_incident_conditions_avoid_bool_label_match_traps() -> None:
    """Recording conditions must not treat bool-zero series as and/unless matches."""
    payload = _load_rules()
    records = _record_map(payload)

    ingestion = str(
        records["bioetl_runtime_alert_condition_ingestion_throughput_degraded_15m"].get(
            "expr", ""
        )
    )
    gold = str(
        records["bioetl_runtime_alert_condition_gold_write_missing_15m"].get("expr", "")
    )
    no_terminal = str(
        records["bioetl_runtime_alert_condition_no_terminal_run_30m"].get("expr", "")
    )
    alert_map = {
        rule.get("alert"): rule
        for group in payload.get("groups", [])
        for rule in group.get("rules", [])
        if isinstance(rule, dict) and rule.get("alert")
    }
    ingestion_alert = str(
        alert_map["BioETLIngestionThroughputDegraded"].get("expr", "")
    )

    # Pair backlog and lag on the full producer label set before aggregation.
    assert "* (max_over_time(bioetl_stage_lag_seconds" in ingestion
    for expression in (ingestion, ingestion_alert):
        assert "on (pipeline, run_type)" not in expression
        assert "bioetl_stage_snapshot_observed_timestamp_seconds" in expression
        assert "> time() - 900" in expression and "<= time()" in expression
    assert ">= bool 300" in ingestion
    assert ">= 300" in ingestion_alert
    assert ">= bool 300" not in ingestion_alert
    assert 'bioetl_pipeline_stage_expected{stage="gold"} == 1' in gold
    assert "== bool 1" not in gold
    assert (
        'increase(bioetl_pipeline_runs_total{status=~"success|completed|failed"}[30m])) > 0'
        in no_terminal
    )
    assert "> bool 0)" not in no_terminal.split("unless", 1)[1]

"""#14578: panel 130 pipeline-scoped Trust blockers count once (no run_type fan-out)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tests.integration._grafana_test_support import get_dashboard_panels, load_dashboard

pytestmark = pytest.mark.integration

CONTROL_PLANE_RULES = Path(
    "grafana/prometheus-rules/bioetl_control_plane_current_status.yml"
)
PIPELINE_SCOPED = frozenset(
    {
        "ledger_append_failed",
        "checkpoint_incompatible",
        "not_reconstructable",
        "lineage_refs_missing",
    }
)
RUN_TYPE_SCOPED = frozenset(
    {
        "manifest_write_failed",
        "replay_drift",
        "duplicate_overwrite_risk",
    }
)


def _trust_replay_blocker_rules() -> list[dict]:
    payload = yaml.safe_load(CONTROL_PLANE_RULES.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    rules: list[dict] = []
    for group in payload.get("groups", []):
        for rule in group.get("rules", []):
            if rule.get("record") == "bioetl_trust_replay_blocker_events_total":
                rules.append(rule)
    return rules


def test_incident_panel_130_trust_blocker_rules_preserve_counting_scope() -> None:
    """Pipeline-only Trust sources count once; no group_left fan-out."""
    for rule in _trust_replay_blocker_rules():
        family = str(rule.get("labels", {}).get("family"))
        expr = str(rule.get("expr", ""))
        labels = rule.get("labels", {})
        if family in PIPELINE_SCOPED:
            assert labels.get("counting_scope") == "pipeline"
            assert "label_replace(" in expr
            assert '"run_type"' in expr or "'run_type'" in expr
            assert "unattributed" in expr
            assert "group_left()" not in expr
            assert "sum by (pipeline, run_type)" not in expr
            assert "sum by (pipeline)" in expr
        elif family in RUN_TYPE_SCOPED:
            assert "counting_scope" not in labels
            assert "unattributed" not in expr
            if family == "duplicate_overwrite_risk":
                assert 'risk_type=~"duplicate|overwrite"' in expr
                assert "sum by" not in expr
            else:
                assert "sum by (pipeline, run_type)" in expr


@pytest.mark.parametrize(
    "dashboard_path",
    [
        Path("grafana/dashboards/bioetl-incident-v1.json"),
        Path("grafana/dashboards-adaptive/bioetl-incident-v1.json"),
    ],
)
def test_incident_track_replay_blockers_discloses_pipeline_counting_scope(
    dashboard_path: Path,
) -> None:
    """Native + Adaptive panel 130 disclose pipeline counting scope."""
    dashboard = load_dashboard(dashboard_path)
    panel = next(p for p in get_dashboard_panels(dashboard) if p.get("id") == 130)
    description = str(panel.get("description") or "")
    assert "Counting scope:" in description
    assert "ledger_append_failed" in description
    assert "checkpoint_incompatible" in description
    assert "not_reconstructable" in description
    assert "lineage_refs_missing" in description
    assert "run_type=unattributed" in description
    assert "not attributed to a concrete run_type" in description

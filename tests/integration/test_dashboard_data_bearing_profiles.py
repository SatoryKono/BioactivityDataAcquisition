"""AUD-GF-001: profile-aware data-bearing classification and density report."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from scripts.engineering.qa.dashboard_data_bearing import (
    classify_data_bearing,
    index_panels_by_id,
)
from scripts.engineering.qa.report_dashboard_inventory import (
    _load_all_profile_inventory,
)
from tests.integration._dashboard_layout_budgets import (
    LAYOUT_PROFILES,
    layout_dashboard_files,
    service_files,
)
from tests.integration._grafana_test_support import load_dashboard

pytestmark = pytest.mark.integration

# Tip-locked Adaptive nonstandard surfaces (empty host targets; plugin sources).
EXPECTED_ADAPTIVE_NONSTANDARD = {
    ("bioetl-control-plane-v1.json", 9422, "replayVerdict.requestHref"),
    ("bioetl-incident-v1.json", 9401, "currentView.queries"),
    ("bioetl-incident-v1.json", 2010, "currentView.queries"),
    ("bioetl-incident-v1.json", 2005, "currentView.queries"),
    ("bioetl-incident-v1.json", 9102, "currentView.queries"),
    ("bioetl-incident-v1.json", 907, "currentView.queries"),
    ("bioetl-incident-v1.json", 9491, "currentView.queries"),
    ("bioetl-incident-v1.json", 22010, "currentView.queries"),
    ("bioetl-incident-v1.json", 22005, "currentView.queries"),
    ("bioetl-incident-v1.json", 22011, "currentView.queries"),
    ("bioetl-incident-v1.json", 22012, "currentView.queries"),
    ("bioetl-incident-v1.json", 9701, "currentView.queries"),
    ("bioetl-incident-v1.json", 18940, "currentView.queries"),
    ("bioetl-incident-v1.json", 9101, "currentView.queries"),
    ("bioetl-incident-v1.json", 2460, "currentView.queries"),
    ("bioetl-incident-v1.json", 16, "currentView.queries"),
    ("bioetl-incident-v1.json", 891, "currentView.queries"),
    ("bioetl-incident-v1.json", 892, "currentView.queries"),
    ("bioetl-incident-v1.json", 893, "currentView.queries"),
    ("bioetl-incident-v1.json", 2461, "currentView.queries"),
    ("bioetl-overview-v2.json", 9605, "currentView.queries"),
    ("bioetl-overview-v2.json", 9606, "currentView.queries"),
    ("bioetl-overview-v2.json", 2005, "currentView.queries"),
}


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_full_profile_inventory_counts_effective_sources(profile: str) -> None:
    rows, _, errors = _load_all_profile_inventory()
    assert not errors
    inventory = {
        Path(row["path"]): row
        for row in rows
        if row["profile"] == profile and row["status"] == "provisioned"
    }
    operator = layout_dashboard_files(profile)
    service = service_files(profile)
    assert set(inventory) == {*operator, *service}
    # 142 operator panels (3+13+17+9+100 in Workspace v5: Overview +3 collapsed
    # rows, Incident -10 retired rows/2001) + 30 service panels (14+16) = 172.
    assert sum(row["panel_count"] for row in inventory.values()) == 172
    assert sum(inventory[path]["data_bearing_count"] for path in operator) == 112
    assert sum(inventory[path]["data_bearing_count"] for path in service) == 29
    assert sum(row["data_bearing_count"] for row in inventory.values()) == 141


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_adaptive_nonstandard_panels_use_plugin_mechanisms(profile: str) -> None:
    observed: set[tuple[str, int, str]] = set()
    counts: Counter[str] = Counter()
    for path in (*layout_dashboard_files(profile), *service_files(profile)):
        panels = index_panels_by_id(load_dashboard(path)["panels"])
        for panel_id, panel in panels.items():
            verdict = classify_data_bearing(panel, panels_by_id=panels)
            if not verdict.data_bearing:
                continue
            (mechanism,) = verdict.mechanisms
            counts[mechanism] += 1
            if mechanism in ("currentView.queries", "replayVerdict.requestHref"):
                assert not panel.get("targets")
                observed.add((path.name, panel_id, mechanism))
    if profile == "canonical":
        assert not observed
        assert counts == {"targets": 121, "dashboard_donor": 20}
    else:
        assert observed == EXPECTED_ADAPTIVE_NONSTANDARD
        assert counts == {
            "targets": 101,
            "dashboard_donor": 17,
            "currentView.queries": 22,
            "replayVerdict.requestHref": 1,
        }

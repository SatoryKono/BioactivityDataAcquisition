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
"""Integration tests for Grafana dashboard row visibility policy."""

from pathlib import Path

import pytest

from tests.integration._grafana_test_support import (
    get_dashboard_files,
    get_dashboard_panels,
    load_dashboard,
    materialize_expanded,
    resolve_dashboard_target,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_fk_comparison_uses_a_compact_paginated_band_without_a_gap(profile) -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    dashboard = load_dashboard(root / "grafana" / profile / "bioetl-overview-v2.json")
    all_panels = {panel["id"]: panel for panel in get_dashboard_panels(dashboard)}
    row = next(p for p in dashboard["panels"] if p.get("id") == 9530)
    assert row.get("collapsed") is True
    comparison = all_panels[9483]
    grid = comparison["gridPos"]
    assert 5 <= grid["h"] <= 6, (
        "Single-row FK evidence must not reserve a tall blank band"
    )
    assert comparison["options"]["footer"]["enablePagination"] is True
    assert (
        max(p["gridPos"]["y"] + p["gridPos"]["h"] for p in row["panels"])
        == grid["y"] + grid["h"]
    )
    properties = {
        item["matcher"]["options"]: {
            prop["id"]: prop["value"] for prop in item["properties"]
        }
        for item in comparison["fieldConfig"]["overrides"]
    }
    fixed_width = sum(
        properties[name]["custom.width"]
        for name in (
            "Workflow step",
            "Mode",
            "Row scope",
            "Compared snapshots",
            "Limit",
            "Result",
        )
    )
    # Leave the error a readable remainder at the operator's 1374px viewport;
    # minWidth alone lets Grafana allocate equal wide columns and push it offscreen.
    assert fixed_width + properties["Interpretation"]["custom.minWidth"] <= 1250
    assert "custom.width" not in properties["Interpretation"]


def test_dashboard_rows_follow_progressive_disclosure_shape() -> None:
    """Expanded rows keep children at root; collapsed forensic rows nest them."""
    collapsed_rows = 0
    expanded_rows = 0
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            if panel.get("type") != "row":
                continue
            title = panel.get("title", "")
            collapsed = panel.get("collapsed")
            assert isinstance(collapsed, bool), (
                f"{dashboard_path.name}: row {title!r} must declare collapsed"
            )
            nested = panel.get("panels") or []
            if collapsed:
                collapsed_rows += 1
                assert nested, (
                    f"{dashboard_path.name}: collapsed row {title!r} must nest "
                    "its forensic child panels"
                )
            else:
                expanded_rows += 1
                assert not nested, (
                    f"{dashboard_path.name}: expanded row {title!r} must not nest "
                    "child panels under row.panels (children live at root)"
                )

    # Operator policy: panel groups are EXPANDED at the testing/audit stage and
    # COLLAPSED in production. The shipped ``grafana/dashboards/*.json`` is the
    # production artifact, so every row group must ship collapsed with its
    # children nested (progressive disclosure, design-system §4.3). Test tooling
    # materializes the expanded content in-memory via ``get_dashboard_panels``,
    # which walks nested ``row.panels`` — that does not change the shipped state.
    assert collapsed_rows > 0, "expected at least one collapsed row group"
    assert expanded_rows == 0, (
        f"production dashboards must ship all row groups collapsed; found "
        f"{expanded_rows} expanded row(s). Expansion is a test/audit-time "
        "materialization, not a shipped state."
    )


def test_dashboard_rows_match_flat_and_forensic_surfaces() -> None:
    expected_rows = {
        "bioetl-control-plane-v1.json": 2,
        "bioetl-dq-v2.json": 1,
        "bioetl-incident-v1.json": 7,
        "bioetl-overview-v2.json": 3,
        "bioetl-run-explorer-v1.json": 0,
    }
    observed = {}
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        rows = [
            panel
            for panel in get_dashboard_panels(dashboard)
            if panel.get("type") == "row"
        ]
        observed[dashboard_path.name] = len(rows)
        if dashboard_path.stem == "bioetl-run-explorer-v1":
            assert [panel["id"] for panel in get_dashboard_panels(dashboard)] == [
                1000,
                1,
                3010,
            ]
        if dashboard_path.stem == "bioetl-overview-v2":
            assert [row["id"] for row in rows] == [9510, 9520, 9530]
            comparison = next(
                panel
                for panel in get_dashboard_panels(dashboard)
                if panel["id"] == 9483
            )
            assert comparison["type"] == "table"
            by_id = {panel["id"]: panel for panel in get_dashboard_panels(dashboard)}
            target = comparison["targets"][0]
            assert target["panelId"] == 9002
            source = resolve_dashboard_target(by_id, target)
            assert "reconciliation_display" in source["root_selector"]
            assert "run_id=${run_id}" in source["url"]
            assert comparison["transformations"][0] == {
                "id": "filterByValue",
                "options": {
                    "type": "include",
                    "match": "all",
                    "filters": [
                        {
                            "fieldName": "_bioetl_frame",
                            "config": {
                                "id": "equal",
                                "options": {"value": "reconciliation"},
                            },
                        }
                    ],
                },
            }
    assert observed == expected_rows


def test_row_groups_materialize_expanded_for_test_stage() -> None:
    """Test-stage expansion: every shipped row group expands cleanly.

    Operator policy: EXPANDED at the testing/audit stage, COLLAPSED in
    production. ``materialize_expanded`` produces the test-stage view; verify it
    has no collapsed rows, hoists all children to root, preserves the panel
    count, and never mutates the cached shipped (production) dashboard.
    """
    for dashboard_path in get_dashboard_files():
        shipped = load_dashboard(dashboard_path)
        shipped_total = len(get_dashboard_panels(shipped))

        materialized = materialize_expanded(shipped)
        root_panels = materialized["panels"]
        rows = [panel for panel in root_panels if panel.get("type") == "row"]
        if dashboard_path.stem == "bioetl-run-explorer-v1":
            assert rows == []
            assert len(get_dashboard_panels(materialized)) == shipped_total
            continue
        assert rows, f"{dashboard_path.name}: expected at least one row group"
        for row in rows:
            assert row.get("collapsed") is False, (
                f"{dashboard_path.name}: row {row.get('title')!r} must be "
                "expanded in the materialized test-stage view"
            )
            assert not (row.get("panels") or []), (
                f"{dashboard_path.name}: row {row.get('title')!r} must hoist its "
                "children to root when expanded"
            )

        assert len(get_dashboard_panels(materialized)) == shipped_total, (
            f"{dashboard_path.name}: expansion must not add or drop panels"
        )
        assert all(
            panel.get("collapsed") is True
            for panel in shipped["panels"]
            if panel.get("type") == "row"
        ), (
            f"{dashboard_path.name}: materialize_expanded must not mutate the "
            "shipped (production) dashboard, which stays collapsed"
        )


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_dq_saved_evidence_drops_identity_and_keeps_expanded_geometry(
    profile: str,
) -> None:
    """DQ 9452 stays removed and the expanded saved-evidence group has no gap."""
    dashboard = load_dashboard(Path("grafana") / profile / "bioetl-dq-v2.json")
    panels = {panel["id"]: panel for panel in get_dashboard_panels(dashboard)}
    assert 9452 not in panels
    assert panels[1000]["gridPos"] == {"x": 0, "y": 0, "w": 24, "h": 2}
    assert panels[9400]["gridPos"] == {"x": 0, "y": 2, "w": 14, "h": 5}
    assert panels[9402]["gridPos"] == {"x": 14, "y": 2, "w": 10, "h": 5}
    assert (
        panels[1000]["gridPos"]["y"] + panels[1000]["gridPos"]["h"]
        == panels[9400]["gridPos"]["y"]
    )
    assert (
        panels[9400]["gridPos"]["y"] + panels[9400]["gridPos"]["h"]
        == panels[9402]["gridPos"]["y"] + panels[9402]["gridPos"]["h"]
    )
    row = next(panel for panel in dashboard["panels"] if panel.get("id") == 9450)
    children = sorted(row["panels"], key=lambda panel: panel["gridPos"]["y"])
    assert [child["id"] for child in children] == [9460, 9451, 9473]
    cursor = row["gridPos"]["y"] + 1
    for child in children:
        assert child["gridPos"]["x"] == 0
        assert child["gridPos"]["w"] == 24
        assert child["gridPos"]["y"] == cursor
        cursor += child["gridPos"]["h"]

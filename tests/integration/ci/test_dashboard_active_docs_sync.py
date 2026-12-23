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
"""CI guard: active dashboard docs must stay aligned with shipped JSON contracts."""

from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import re
from typing import Any

import pytest
import yaml

from tests.integration._dashboard_layout_budgets import (
    LAYOUT_PROFILES,
    layout_dashboard_files,
    select_first_window_panels,
    service_files,
)
from tests.integration._grafana_test_support import load_dashboard, panel_display_title

pytestmark = pytest.mark.integration

DASHBOARD_DIR = Path("grafana/dashboards")
PANEL_DOCS_DIR = Path("docs/03-guides/dashboards/panels")


def _iter_dashboard_panels(panels: list[object]) -> list[dict[str, object]]:
    collected: list[dict[str, object]] = []
    for panel in panels:
        if not isinstance(panel, dict):
            continue
        collected.append(panel)
        nested = panel.get("panels")
        if isinstance(nested, list):
            collected.extend(_iter_dashboard_panels(nested))
    return collected


def _dashboard_panel_titles(dashboard_path: Path) -> Counter[str]:
    payload = json.loads(dashboard_path.read_text(encoding="utf-8"))
    panels = _iter_dashboard_panels(list(payload.get("panels", [])))
    titles: list[str] = []
    for panel in panels:
        # Shared nav bus is chrome, not a documented operator panel.
        if panel.get("id") == 1000:
            continue
        display_title = panel_display_title(panel)
        if display_title:
            titles.append(display_title)
    return Counter(titles)


def _documented_panel_titles(doc_path: Path) -> Counter[str]:
    text = doc_path.read_text(encoding="utf-8")
    begin = "<!-- BEGIN SHIPPED PANEL INVENTORY -->"
    end = "<!-- END SHIPPED PANEL INVENTORY -->"
    assert text.count(begin) == text.count(end) == 1, doc_path
    text = text.split(begin, 1)[1].split(end, 1)[0]
    titles: list[str] = []

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) < 2 or cells[0] in {"ID", "---"}:
            continue
        if re.fullmatch(r"\d+", cells[0]):
            titles.append(cells[1])

    return Counter(title for title in titles if title)


def _dashboard_panel_by_title(
    dashboard_path: Path, panel_title: str
) -> dict[str, object]:
    payload = json.loads(dashboard_path.read_text(encoding="utf-8"))
    panels = _iter_dashboard_panels(list(payload.get("panels", [])))
    return next(panel for panel in panels if panel.get("title") == panel_title)


def _dashboard_panel_by_id(dashboard_path: Path, panel_id: int) -> dict[str, object]:
    payload = json.loads(dashboard_path.read_text(encoding="utf-8"))
    panels = _iter_dashboard_panels(list(payload.get("panels", [])))
    return next(panel for panel in panels if panel.get("id") == panel_id)


def _documented_panel_section(doc_text: str, panel_title: str) -> str:
    match = re.search(
        rf"^#{{2,3}}\s+(?:\d+\.\s+)?{re.escape(panel_title)}(?:\s+—\s+\d+)?[ \t]*\r?\n"
        r"(?P<body>.*?)(?=^#{1,3}[ \t]+|\Z)",
        doc_text,
        flags=re.MULTILINE | re.DOTALL,
    )
    assert match is not None, f"Missing panel documentation section: {panel_title}"
    return match.group(0)


def test_active_docs_capture_uniform_responsive_navigation_bus() -> None:
    readme = Path("docs/03-guides/dashboards/README.md").read_text(encoding="utf-8")
    usage = Path("docs/03-guides/dashboards/dashboard-v2-usage.md").read_text(
        encoding="utf-8"
    )

    for token in (
        "bioetl-control-plane-v1",
        "6. Alerts & SLO",
        "Explore Logs",
        "Explore Traces",
        "1024",
    ):
        assert token in readme
        assert token in usage
    assert "намеренным исключением" not in readme
    assert "intentional exception" not in usage


def test_active_docs_sync_workflow_selector_and_cta_titles() -> None:
    variable_reference = Path(
        "docs/03-guides/dashboards/variable-reference.md"
    ).read_text(encoding="utf-8")
    panel_inventory = Path(
        "docs/03-guides/dashboards/panel-title-inventory.md"
    ).read_text(encoding="utf-8")
    changelog = Path("docs/03-guides/dashboards/dashboard-v2-updates.md").read_text(
        encoding="utf-8"
    )

    assert "Single-select with Include All" in variable_reference
    assert "single-select with Include All across primary dashboards" in (
        variable_reference
    )
    # bioetl-workflow-overview.json was retired (#6570/#6647); workflow-band
    # evidence now ships on bioetl-runtime (see panel-title-inventory).
    assert "bioetl-workflow-overview.json" not in panel_inventory
    assert "| bioetl-incident-v1.json |" in panel_inventory
    assert "| bioetl-runtime.json |" not in panel_inventory
    assert "| bioetl-provider-health-v2.json |" not in panel_inventory
    assert "| bioetl-run-explorer-v1.json |" in panel_inventory
    assert (
        "Inspect Recent Runs (last 20) · independent of time range" in panel_inventory
    )
    assert "| bioetl-incident-v1.json | 9996 | Track Failed Workflow Runs |" in (
        panel_inventory
    )

    for token in ("Next Diagnostic Surface", "Workflow Scope"):
        assert token not in panel_inventory
    assert "Переменные overview: `$pipeline`, `$run_type`." not in changelog


def test_active_dashboard_changelog_stays_current_to_shipped_surface() -> None:
    changelog = Path("docs/03-guides/dashboards/dashboard-v2-updates.md").read_text(
        encoding="utf-8"
    )

    required_tokens = (
        "Shipped Surface 2026-05-19",
        "docs/reports/dashboard-ux-checks/2026-05-19.md",
        "shared context shell",
        "$workflow",
        "$pipeline",
        "$run_type",
        "$run_id",
        "bioetl-control-plane-v1",
        "bioetl-workflow-overview",
        "Metrics Evidence",
        "First Action",
    )
    for token in required_tokens:
        assert token in changelog


def test_dashboard_panel_titles_skip_nav_and_prefer_display_title(
    tmp_path: Path,
) -> None:
    payload = {
        "panels": [
            {
                "id": 1000,
                "title": "Navigate Dashboards",
                "options": {"bioetlDisplayTitle": "Navigate Dashboards"},
            },
            {
                "id": 9002,
                "title": "",
                "options": {"bioetlDisplayTitle": "Start Provider Triage"},
            },
            {
                "id": 2,
                "title": "Grafana Chrome",
                "options": {"bioetlDisplayTitle": "Operator Title"},
            },
            {"id": 3, "title": "Native Only"},
        ]
    }
    path = tmp_path / "dash.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    titles = _dashboard_panel_titles(path)
    assert "Navigate Dashboards" not in titles
    assert "Grafana Chrome" not in titles
    assert titles["Start Provider Triage"] == 1
    assert titles["Operator Title"] == 1
    assert titles["Native Only"] == 1


def test_panel_docs_match_shipped_dashboard_panel_titles() -> None:
    """Panel prose docs must stay 1:1 with shipped dashboard JSON titles."""
    offenders: list[str] = []

    for dashboard_path in sorted(DASHBOARD_DIR.glob("*.json")):
        doc_path = PANEL_DOCS_DIR / f"{dashboard_path.stem}-panels.md"
        if not doc_path.exists():
            offenders.append(f"{dashboard_path.name}: missing {doc_path.as_posix()}")
            continue

        live_titles = _dashboard_panel_titles(dashboard_path)
        documented_titles = _documented_panel_titles(doc_path)
        missing = sorted((live_titles - documented_titles).elements())
        obsolete = sorted((documented_titles - live_titles).elements())

        if missing or obsolete:
            offenders.append(
                f"{dashboard_path.name}: "
                f"missing_in_docs={missing or []}; obsolete_in_docs={obsolete or []}"
            )

    assert not offenders, "\n".join(offenders)


@pytest.mark.parametrize(
    (
        "dashboard_name",
        "identity_title",
        "processed_title",
        "identity_panel_id",
        "processed_panel_id",
    ),
    (
        (
            "bioetl-dq-v2",
            "Inspect Run Identity",
            "Inspect Processed Records",
            9402,
            9403,
        ),
        (
            "bioetl-overview-v2",
            "Review Run Identity",
            None,
            9300,
            None,
        ),
    ),
)
def test_http_identity_panel_docs_match_shipped_datasource_contract(
    dashboard_name: str,
    identity_title: str,
    processed_title: str | None,
    identity_panel_id: int,
    processed_panel_id: int | None,
) -> None:
    """Identity docs must track Phase 2.5 handoff / Dashboard-donor wiring."""
    dashboard_path = DASHBOARD_DIR / f"{dashboard_name}.json"
    doc_text = (PANEL_DOCS_DIR / f"{dashboard_name}-panels.md").read_text(
        encoding="utf-8"
    )
    identity_section = _documented_panel_section(doc_text, identity_title)
    processed_section = (
        _documented_panel_section(doc_text, processed_title)
        if processed_title
        else None
    )

    identity_panel = _dashboard_panel_by_id(dashboard_path, identity_panel_id)
    processed_panel = (
        _dashboard_panel_by_id(dashboard_path, processed_panel_id)
        if processed_panel_id
        else None
    )

    if dashboard_name == "bioetl-dq-v2":
        assert identity_panel["type"] == "stat"
        assert identity_panel["targets"][0]["panelId"] == 9406
        for token in (
            "Stat",
            "Run Explorer",
            "Review Run Identity",
            "9300",
            "Not a Prometheus panel",
        ):
            assert token in identity_section
    else:
        assert identity_panel["datasource"] == {
            "type": "datasource",
            "uid": "-- Dashboard --",
        }
        assert identity_panel["targets"][0].get("panelId") == 9002
        for token in (
            "BioETL Ops HTTP",
            "/ops/observability/selected-run-status",
            "this is not a Prometheus panel",
            "9002",
        ):
            assert token in identity_section

    if processed_panel is not None:
        processed_target = processed_panel["targets"][0]
        assert processed_panel["datasource"] == {
            "type": "yesoreyeram-infinity-datasource",
            "uid": "bioetl-ops-http",
        }
        assert str(processed_target["url"]).startswith(
            "/ops/observability/processed-records"
        )
        assert processed_section is not None
        for token in (
            "BioETL Ops HTTP",
            "/ops/observability/processed-records",
            "this is not a Prometheus panel",
        ):
            assert token in processed_section


def test_overview_identity_docs_match_selected_run_status_contract() -> None:
    dashboard_path = DASHBOARD_DIR / "bioetl-overview-v2.json"
    panel = _dashboard_panel_by_id(dashboard_path, 9300)
    doc_text = (PANEL_DOCS_DIR / "bioetl-overview-v2-panels.md").read_text(
        encoding="utf-8"
    )
    section = _documented_panel_section(doc_text, "Review Run Identity")
    assert panel["datasource"] == {
        "type": "datasource",
        "uid": "-- Dashboard --",
    }
    assert panel["targets"][0].get("panelId") == 9002
    for token in (
        "BioETL Ops HTTP",
        "/ops/observability/selected-run-status",
        "this is not a Prometheus panel",
        "9002",
    ):
        assert token in section
    panels = _iter_dashboard_panels(
        json.loads(dashboard_path.read_text(encoding="utf-8"))["panels"]
    )
    assert 9301 not in {item["id"] for item in panels}


@pytest.mark.parametrize(
    "dashboard_name", ("bioetl-runtime", "bioetl-provider-health-v2")
)
def test_retired_dashboard_json_stays_absent(dashboard_name: str) -> None:
    assert not (DASHBOARD_DIR / f"{dashboard_name}.json").exists()


_GUIDES = PANEL_DOCS_DIR.parent
_LIBRARY = "library-panels-inventory.md"
_READINESS = "metrics-readiness-matrix.md"


def _active_rows(text: str) -> dict[tuple[str, int], list[str]]:
    """Read the two active guides, excluding only the historical appendix."""
    rows = {}
    historical = False
    for line in text.splitlines():
        if line.startswith("## "):
            historical = line == "## Historical references"
        if historical or not line.lstrip().startswith("|"):
            continue
        cells = [cell.strip().strip("`") for cell in line.strip().strip("|").split("|")]
        if cells[0] in {"Dashboard UID", "---"}:
            continue
        assert len(cells) == 7 and cells[1].isdigit(), line
        key = cells[0], int(cells[1])
        assert key not in rows, f"Duplicate reference {key}"
        rows[key] = cells[2:]
    assert rows, "Missing active reference table"
    return rows


def _check_binding(
    binding: str, source: str, panel: dict[str, Any], panels: dict[int, dict[str, Any]]
) -> None:
    """Check the actual datasource, including shared results and Adaptive queries."""
    targets = panel.get("targets", [])
    datasource = (panel.get("datasource") or {}).get("uid")
    if source == "grafana_builtin":
        assert binding == "—" and not targets
    elif source == "ops_http":
        if panel.get("options", {}).get("viewMode") == "replay-verdict":
            href = panel["options"]["replayVerdict"]["requestHref"]
            assert (
                href.split("?", 1)[0]
                == f"/api/datasources/proxy/uid/bioetl-ops-http{binding}"
            )
            assert "require_exact_run=1" in href
        elif datasource == "-- Dashboard --":
            donor = targets[0]["panelId"]
            assert binding == f"panel {donor}"
            assert panels[donor]["datasource"]["uid"] == "bioetl-ops-http"
        else:
            assert datasource == "bioetl-ops-http"
            assert targets[0]["url"].split("?", 1)[0] == binding
    else:
        assert source == "prometheus" and datasource == "prometheus"
        if panel["type"] == "bioetl-selectorshell-panel":
            assert panel["options"]["viewMode"] == "current"
            targets = panel["options"]["currentView"]["queries"]
        assert any(
            re.search(rf"\b{re.escape(binding)}\b", t["expr"]) for t in targets
        ), binding


def _profile_value(value: str, profile: str) -> str:
    parts = value.split(" → ")
    assert len(parts) <= 2, value
    return parts[0] if profile == "canonical" else parts[-1]


def _check_references(
    rows: dict[tuple[str, int], list[str]],
    models: dict[str, dict[int, dict[str, Any]]],
    contracts: dict[str, Any],
    profile: str,
) -> None:
    for (uid, panel_id), cells in rows.items():
        assert panel_id in models.get(uid, {}), (
            f"{profile}: unknown panel {uid}/{panel_id}"
        )
        panel = models[uid][panel_id]
        contract = contracts[uid]["panels"][str(panel_id)]
        title, role, scope, source, binding = cells
        expected = _profile_value(title, profile)
        binding = _profile_value(binding, profile)
        assert expected == panel_display_title(panel).split(" · ${__to:", 1)[0], (
            uid,
            panel_id,
        )
        assert (role, scope, source) == (
            contract["role"],
            contract["scope"],
            contract["evidence_source"],
        ), (uid, panel_id)
        _check_binding(binding, source, panel, models[uid])


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_active_panel_references_match_provisioned_profiles(profile: str) -> None:
    """Check all current tables against both full profiles, including service models."""
    contracts = yaml.safe_load(
        (_GUIDES / "contracts/panel-content-contract.yaml").read_text(encoding="utf-8")
    )["dashboards"]
    inventory = yaml.safe_load(
        (_GUIDES / "contracts/dashboard-inventory.yaml").read_text(encoding="utf-8")
    )["dashboards"]
    sizes = {board["uid"]: board["panel_count"] for board in inventory}
    operators = layout_dashboard_files(profile)
    models = {}
    first_window = set()
    for path in (*operators, *service_files(profile)):
        board = load_dashboard(path)
        uid = board["uid"]
        panels = _iter_dashboard_panels(board["panels"])
        assert uid not in models
        models[uid] = {p["id"]: p for p in panels}
        assert len(models[uid]) == len(panels)
        assert not any("libraryPanel" in panel for panel in panels), uid
        assert set(map(str, models[uid])) == set(contracts[uid]["panels"]), uid
        if path in operators:
            assert sizes[uid] == len(panels)
        first_window.update(
            (uid, p["id"]) for p in select_first_window_panels(board["panels"])
        )
    assert set(models) == set(contracts)
    assert len(operators) == len(sizes) == 5
    assert sum(sizes.values()) == 141
    assert {uid: len(model) for uid, model in models.items() if uid not in sizes} == {
        "isFoa0z7k": 14,
        "UDdpyzz7z": 16,
    }
    for guide in (_LIBRARY, _READINESS):
        rows = _active_rows((_GUIDES / guide).read_text(encoding="utf-8"))
        _check_references(rows, models, contracts, profile)
        expected = set()
        for uid, panel_id in first_window:
            source = contracts[uid]["panels"][str(panel_id)]["evidence_source"]
            owner = _LIBRARY if source == "grafana_builtin" else _READINESS
            if guide == owner:
                expected.add((uid, panel_id))
        assert expected <= rows.keys(), (guide, expected - rows.keys())


def test_published_inventory_ids_match_native_display_titles() -> None:
    """Keep active IDs paired with titles, even when dashboard titles repeat."""
    catalog = (_GUIDES / "panel-title-inventory.md").read_text(encoding="utf-8")
    listed = re.findall(r"^\| ([\w-]+)\.json \| (\d+) \| (.+) \|$", catalog, re.M)
    expected = []
    for path in layout_dashboard_files("canonical"):
        board = load_dashboard(path)
        uid = board["uid"]
        current = [
            (str(p["id"]), panel_display_title(p))
            for p in _iter_dashboard_panels(board["panels"])
        ]
        expected.extend((uid, i, title) for i, title in current)
        # Only the generated block is the inventory. Older examples can refer
        # to other dashboards. The per-board lists deliberately omit navigation.
        text = (PANEL_DOCS_DIR / f"{uid}-panels.md").read_text(encoding="utf-8")
        section = text.split("<!-- BEGIN SHIPPED PANEL INVENTORY -->")[1].split(
            "<!-- END SHIPPED PANEL INVENTORY -->"
        )[0]
        documented = re.findall(r"^\| (\d+) \| (.+?) \| [^|]+ \|$", section, re.M)
        assert sorted(documented) == sorted(
            row for row in current if row[0] != "1000"
        ), uid
    assert sorted(listed) == sorted(expected)


def test_active_references_reject_retired_run_explorer_panel() -> None:
    uid = "bioetl-run-explorer-v1"
    board = load_dashboard(DASHBOARD_DIR / f"{uid}.json")
    models = {uid: {p["id"]: p for p in board["panels"]}}
    text = (_GUIDES / _READINESS).read_text(encoding="utf-8")
    row = next(line for line in text.splitlines() if f"`{uid}` | 3010 |" in line)
    stale = row.replace("3010", "3023")
    with pytest.raises(
        AssertionError, match="unknown panel bioetl-run-explorer-v1/3023"
    ):
        _check_references(_active_rows(stale), models, {}, "canonical")
    assert _active_rows(f"{row}\n## Historical references\n{stale}") == _active_rows(
        row
    )

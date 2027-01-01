"""An optional renderer must preserve the native portfolio and exact-run context."""

from __future__ import annotations

import json
import shutil
from copy import deepcopy
from pathlib import Path

import pytest

from scripts.ops.observability.grafana._audit_presentation import (
    project_adaptive_dashboard as project,
)
from scripts.ops.observability.grafana.render_nav_bus import (
    _lf_normalized_sha256,
    build_adaptive_profile_outputs,
    collect_adaptive_profile_drift,
    generate_adaptive_profile,
)

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _seed_adaptive_tree(tmp_path: Path) -> Path:
    """Copy the minimal surfaces generate_adaptive_profile reads and writes."""
    for rel in (
        "grafana/dashboards",
        "grafana/dashboards-adaptive",
        "grafana/provisioning/dashboards",
        "grafana/provisioning/dashboards-adaptive",
        "grafana/plugins/bioetl-selectorshell-panel/dist-adaptive",
    ):
        src = _REPO_ROOT / rel
        dst = tmp_path / rel
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    return tmp_path


def test_lf_normalized_sha256_ignores_crlf() -> None:
    lf = _REPO_ROOT / "grafana/dashboards/bioetl-overview-v2.json"
    digest = _lf_normalized_sha256(lf)
    # Same logical JSON with CRLF must hash identically (F-01).
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as raw:
        crlf = Path(raw) / "crlf.json"
        crlf.write_text(
            lf.read_text(encoding="utf-8"), encoding="utf-8", newline="\r\n"
        )
        assert _lf_normalized_sha256(crlf) == digest


def test_dq_reason_details_keep_full_explanations_available() -> None:
    source = json.loads(
        (_REPO_ROOT / "grafana/dashboards/bioetl-dq-v2.json").read_text(
            encoding="utf-8"
        )
    )
    original = next(p for p in source["panels"] if p["id"] == 9406)
    adaptive = next(p for p in project(source)["panels"] if p["id"] == 9406)
    assert adaptive["options"]["reasonDetailFields"] == ["DQ reason", "Run reason"]
    assert "Full reasons" in adaptive["description"]
    assert "Inspect a long reason cell" in original["description"]
    for panel in (original, adaptive):
        for name in ("DQ reason", "Run reason"):
            override = next(
                item
                for item in panel["fieldConfig"]["overrides"]
                if item["matcher"]["options"] == name
            )
            assert {p["id"]: p["value"] for p in override["properties"]}[
                "custom.inspect"
            ] is True


def test_adaptive_profile_check_passes_on_fresh_tree(tmp_path: Path) -> None:
    root = _seed_adaptive_tree(tmp_path)
    assert generate_adaptive_profile(check=False, root=root) == 0
    assert generate_adaptive_profile(check=True, root=root) == 0


@pytest.mark.parametrize(
    "field",
    ["canonical_sha256", "module_sha256", "plugin_version"],
)
def test_adaptive_profile_check_fails_each_provenance_field_separately(
    tmp_path: Path, field: str, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _seed_adaptive_tree(tmp_path)
    assert generate_adaptive_profile(check=False, root=root) == 0
    profile_path = root / "grafana/dashboards-adaptive/profile.json"
    payload = json.loads(profile_path.read_text(encoding="utf-8"))
    if field == "canonical_sha256":
        first = next(iter(payload["canonical_sha256"]))
        payload["canonical_sha256"][first] = "0" * 64
    elif field == "module_sha256":
        payload["module_sha256"] = "0" * 64
    else:
        payload["plugin_version"] = "0.0.0-drift"
    profile_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    assert generate_adaptive_profile(check=True, root=root) == 1
    err = capsys.readouterr().out
    assert f"{field}:grafana/dashboards-adaptive/profile.json" in err
    for other in ("canonical_sha256", "module_sha256", "plugin_version"):
        if other == field:
            continue
        assert f"{other}:grafana/dashboards-adaptive/profile.json" not in err


def test_collect_adaptive_profile_drift_reports_derived_json(
    tmp_path: Path,
) -> None:
    root = _seed_adaptive_tree(tmp_path)
    outputs = build_adaptive_profile_outputs(root)
    for path, content in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    target = root / "grafana/dashboards-adaptive/bioetl-overview-v2.json"
    target.write_text(target.read_text(encoding="utf-8") + " \n", encoding="utf-8")
    drift = collect_adaptive_profile_drift(outputs, root=root)
    assert drift == ["content:grafana/dashboards-adaptive/bioetl-overview-v2.json"]


@pytest.mark.parametrize(
    "uid,panel_id",
    [
        ("bioetl-overview-v2", 9605),
        ("bioetl-overview-v2", 9606),
        ("bioetl-incident-v1", 22012),
        ("bioetl-incident-v1", 16),
    ],
)
def test_historical_native_snapshot_and_independent_current_are_distinct(uid, panel_id):
    import json
    from pathlib import Path
    from scripts.ops.observability.grafana._audit_presentation import (
        PERIOD_END_TITLE_SUFFIX,
        mark_native_snapshot_clocks,
    )

    def walk(items):
        return [
            panel for item in items for panel in [item, *walk(item.get("panels", []))]
        ]

    source = json.loads(
        Path(f"grafana/dashboards/{uid}.json").read_text(encoding="utf-8")
    )
    native = next(panel for panel in walk(source["panels"]) if panel["id"] == panel_id)
    assert native["type"] in {"stat", "table"}
    assert native["description"].startswith("TIME RANGE SNAPSHOT")
    assert "selected period end" in native["description"]
    assert native["title"].endswith(PERIOD_END_TITLE_SUFFIX)
    base_title = native["title"].removesuffix(PERIOD_END_TITLE_SUFFIX)
    presentation = native["options"]["bioetlCurrentPresentation"]
    if panel_id == 9605:
        assert base_title == "Review Fleet Alerts"
        assert presentation["title"] == "Review Fleet Alerts · Global Now"
        assert "CURRENT" in presentation["description"]
        assert "SNAPSHOT" in native["description"]
    elif panel_id == 9606:
        assert base_title == "Track Processing Start Age"
        assert presentation["title"] == "Track Processing Start Age"
        assert any(
            transform["options"].get("alias") == "Evaluated at"
            for transform in native["transformations"]
        )
    elif panel_id == 16:
        assert base_title == "Monitor Active Blocker Count"
        assert not native.get("transformations")
        assert "CURRENT" not in native["description"]
        assert presentation["description"].startswith("CURRENT · ")
        for copy in (native["description"], presentation["description"]):
            assert "last 15 minutes" not in copy
            assert "15m count" not in copy
            assert "at evaluation time" in copy
            assert "CRIT" in copy and "severity" in copy and "9101" in copy
    else:
        assert "Snapshot" in base_title
    queries = deepcopy(native["targets"])
    transforms = [] if panel_id == 16 else deepcopy(native["transformations"])
    if panel_id == 9606:
        transforms = [
            transform
            for transform in transforms
            if transform["options"].get("alias") != "Evaluated at"
        ]
    # Marking the saved fallback repeatedly cannot accumulate prefixes or data.
    before = deepcopy(source)
    mark_native_snapshot_clocks(source)
    assert source == before
    adaptive = next(
        panel for panel in walk(project(source)["panels"]) if panel["id"] == panel_id
    )
    assert adaptive["options"]["viewMode"] == "current"
    assert adaptive["options"]["currentView"]["queries"] == queries
    assert adaptive["options"]["currentView"]["transformations"] == transforms
    assert adaptive["targets"] == []
    assert not adaptive["description"].startswith("TIME RANGE SNAPSHOT")
    assert "independent clock" in adaptive["description"]
    assert "bioetlCurrentPresentation" not in json.dumps(adaptive)
    if panel_id == 9605:
        assert adaptive["title"] == "Review Fleet Alerts · Global Now"
        assert "CURRENT" in adaptive["description"]
    elif panel_id == 9606:
        assert adaptive["title"] == "Track Processing Start Age"


def test_projection_only_changes_renderer_and_keeps_native_fallback():
    source = {
        "uid": "bioetl-run-explorer-v1",
        "panels": [
            {
                "id": 3010,
                "type": "table",
                "targets": [{"url": "/ops/recent?pipeline=${pipeline}"}],
                "transformations": [
                    {"id": "organize", "options": {"run_id": "hidden identity"}}
                ],
                "options": {"sortBy": [{"displayName": "Started", "desc": True}]},
                "fieldConfig": {
                    "defaults": {"links": [{"url": "?run_id=${__data.fields.run_id}"}]}
                },
            }
        ],
    }
    original = deepcopy(source)
    result = project(source)
    assert source == original
    assert result["uid"] == source["uid"]
    native, adaptive = source["panels"][0], result["panels"][0]
    assert adaptive["type"] == "bioetl-selectorshell-panel"
    assert adaptive["options"]["viewMode"] == "runs"
    for key in ["targets", "transformations", "fieldConfig"]:
        assert adaptive[key] == native[key]
    assert native["type"] == "table"


def test_wide_recent_run_table_exposes_decision_fields_without_changing_data():
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    source = json.loads(
        (root / "grafana/dashboards/bioetl-run-explorer-v1.json").read_text(
            encoding="utf-8"
        )
    )
    native = next(panel for panel in source["panels"] if panel.get("id") == 3010)
    adaptive = next(
        panel for panel in project(source)["panels"] if panel.get("id") == 3010
    )
    renames = next(
        item["options"]["renameByName"]
        for item in native["transformations"]
        if item["id"] == "organize"
    )
    visible = set(renames.values())
    for override in adaptive["fieldConfig"]["overrides"]:
        if any(
            prop["id"] == "custom.hidden" and prop["value"]
            for prop in override["properties"]
        ):
            visible.discard(override["matcher"].get("options"))
    required = {"Workflow", "Duration", "Replay Readiness", "Data Quality"}
    assert required <= visible, f"Wide catalog hides {required - visible}"
    assert {"Pipeline", "Run ID", "Started (browser time)", "Overview"} <= visible
    assert adaptive["options"]["compactFields"] == [
        "Overview",
        "Started (browser time)",
        "Pipeline",
        "Run ID",
    ]
    assert "in the table data inspector" not in adaptive["description"]
    for key in ("targets", "transformations"):
        assert adaptive[key] == native[key]
    assert adaptive["fieldConfig"]["defaults"] == native["fieldConfig"]["defaults"]
    for before, after in zip(
        native["fieldConfig"]["overrides"],
        adaptive["fieldConfig"]["overrides"],
        strict=True,
    ):
        assert before["matcher"] == after["matcher"]
        name = after["matcher"].get("options")
        if name == "Pipeline":
            # Only Native needs a regex mapping for breaks at underscores.
            assert after["properties"] == [
                p for p in before["properties"] if p["id"] != "mappings"
            ]
            continue
        status_fields = {"Overview", "Data Quality", "Replay Readiness"}
        if name not in required | status_fields:
            assert after == before
            continue
        changed = (
            {"custom.hidden", "custom.hideFrom.viz"} if name in required else set()
        )
        if name in status_fields:
            changed.update({"custom.width", "custom.minWidth"})
            props = {p["id"]: p["value"] for p in after["properties"]}
            assert props["custom.minWidth"] >= 104  # 83px UNKNOWN plus table padding
        if name in required:
            assert not any(
                p["id"] == "custom.hideFrom.viz" and p["value"]
                for p in after["properties"]
            )
        if after["matcher"].get("options") in {"Workflow", "Data Quality"}:
            changed.add("links")
        assert [p for p in after["properties"] if p["id"] not in changed] == [
            p for p in before["properties"] if p["id"] not in changed
        ]

    def links(panel, name):
        override = next(
            o
            for o in panel["fieldConfig"]["overrides"]
            if o["matcher"]["options"] == name
        )
        return next(p["value"] for p in override["properties"] if p["id"] == "links")

    # Exercise the actual compact-to-wide projection, including the generated
    # hidden identity fields. Neither action may inherit the global selector.
    for name, title in (
        ("Workflow", "Workflow passport"),
        ("Data Quality", "Open Data Quality"),
    ):
        action = next(
            link for link in links(native, "Run ID") if link["title"] == title
        )
        assert links(native, name) == []
        assert links(adaptive, name) == [action]
        assert action in links(adaptive, "Run ID")
        assert action["includeVars"] is False
    assert (
        "${__data.fields.workflow_passport_url:raw}"
        in links(adaptive, "Workflow")[0]["url"]
    )
    dq = links(adaptive, "Data Quality")[0]
    assert dq["targetBlank"] is False
    assert dq["url"].startswith("/d/bioetl-dq-v2/4-data-quality?")
    for field in ("run_id", "pipeline", "workflow_scope", "run_type"):
        assert "${__data.fields." + field + ":percentencode}" in dq["url"]
    assert "${__url_time_range}" in dq["url"]


def test_other_dashboard_is_an_unchanged_independent_copy():
    source = {"uid": "bioetl-dq-v2", "panels": [{"id": 9400, "type": "table"}]}
    result = project(source)
    assert result == source and result is not source


def test_overview_saved_status_is_first_when_columns_stack():
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    source = json.loads(
        (root / "grafana/dashboards/bioetl-overview-v2.json").read_text(
            encoding="utf-8"
        )
    )
    original = deepcopy(source)
    projected = project(source)
    assert source == original
    ordered = sorted(
        projected["panels"],
        key=lambda p: (p["gridPos"]["y"], p["gridPos"]["x"]),
    )
    assert ordered[0]["id"] == 1000
    first = ordered[1]
    assert first["id"] == 9603
    assert any(
        t["options"].get("renameByName", {}).get("run_reason_brief") == "Reason"
        for t in first["transformations"]
    )

    def walk(panels):
        for panel in panels:
            yield panel
            yield from walk(panel.get("panels", []))

    for before, after in zip(
        walk(source["panels"]), walk(projected["panels"]), strict=True
    ):
        if after.get("options", {}).get("viewMode") == "current":
            view = after["options"]["currentView"]
            _assert_current_queries(view, before["targets"], before["id"])
            transforms = before.get("transformations", [])
            if before["id"] == 9606:
                transforms = [
                    transform
                    for transform in transforms
                    if transform["options"].get("alias") != "Evaluated at"
                ]
            assert view["transformations"] == transforms
            assert view["options"] == {
                key: value
                for key, value in before["options"].items()
                if key != "bioetlCurrentPresentation"
            }
            assert view["pluginId"] == before["type"]
            assert after["fieldConfig"] == before["fieldConfig"]
            assert after["targets"] == []
            assert after["transformations"] == []
        else:
            assert {
                k: v for k, v in before.items() if k not in {"gridPos", "panels"}
            } == {k: v for k, v in after.items() if k not in {"gridPos", "panels"}}
        assert before["gridPos"] == after["gridPos"]
    panels = [
        p["gridPos"]
        for p in projected["panels"]
        if p.get("id") in {99, 9002, 9604, 9603, 9300}
    ]
    for i, a in enumerate(panels):
        assert 0 <= a["x"] and a["x"] + a["w"] <= 24
        for b in panels[i + 1 :]:
            assert (
                a["x"] + a["w"] <= b["x"]
                or b["x"] + b["w"] <= a["x"]
                or a["y"] + a["h"] <= b["y"]
                or b["y"] + b["h"] <= a["y"]
            )


def _assert_current_queries(view, original, panel_id):
    if panel_id not in {2005, 22005}:
        assert "coverageRefId" not in view
        assert view["queries"] == original
        return
    assert view["coverageRefId"] == "Coverage"
    assert view["queries"][:-1] == original
    assert view["queries"][-1] == {
        "refId": "Coverage",
        "expr": "max(bioetl_alert_rules_coverage and (time() - timestamp(bioetl_alert_rules_coverage) < 45)) or vector(0)",
        "instant": True,
        "format": "time_series",
        "datasource": {"type": "prometheus", "uid": "prometheus"},
    }


def test_current_consumer_uses_raw_donor_queries_and_preserves_its_own_transforms():
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    source = json.loads(
        (root / "grafana/dashboards/bioetl-incident-v1.json").read_text(
            encoding="utf-8"
        )
    )

    def walk(panels):
        return [p for item in panels for p in [item, *walk(item.get("panels", []))]]

    before = {p["id"]: p for p in walk(source["panels"])}
    after = {p["id"]: p for p in walk(project(source)["panels"])}
    view = after[22005]["options"]["currentView"]
    _assert_current_queries(view, before[2005]["targets"], 22005)
    assert view["transformations"] == before[22005]["transformations"]
    assert after[22005]["fieldConfig"] == before[22005]["fieldConfig"]
    assert after[9701]["title"] == "Review Current Workflow Evidence · threshold 24h"
    assert after[16]["options"]["currentView"]["queries"][0]["instant"] is True
    assert "workflow_evidence_freshness" not in json.dumps(project(source))
    # The first incident answer uses the same CURRENT clock as its alert list.
    ranked = after[2010]
    ranked_view = ranked["options"]["currentView"]
    assert ranked_view["queries"] == before[2010]["targets"]
    assert ranked_view["transformations"] == before[2010]["transformations"]
    assert ranked["targets"] == [] and ranked["transformations"] == []
    # Only the projected Rank presentation width changes; the data and other
    # field mapping properties are identical to the native panel.
    native_config = deepcopy(before[2010]["fieldConfig"])
    adaptive_config = deepcopy(ranked["fieldConfig"])
    for config in (native_config, adaptive_config):
        rank = next(o for o in config["overrides"] if o["matcher"]["options"] == "Rank")
        rank["properties"] = [
            prop
            for prop in rank["properties"]
            if prop["id"] not in {"custom.width", "custom.minWidth"}
        ]
    assert adaptive_config == native_config
    compact_fields = {
        2010: ["Action", "Scope / object", "Signal"],
        2005: ["Alert", "State", "Pipeline / provider"],
    }
    # Keep the three-row capacity in both tables. Under #14480, the alerts
    # table starts below the first-window triage action.
    approved_heights = {2010: 6, 2005: 7}
    for panel_id, fields in compact_fields.items():
        panel = after[panel_id]
        assert panel["options"]["viewMode"] == "current"
        current = panel["options"]["currentView"]
        assert current["pluginId"] == "table"
        assert current["compactFields"] == fields
        assert current["options"]["enablePagination"] is False
        assert current["transformations"][-1] == {
            "id": "limit",
            "options": {"limitField": 3},
        }
        assert panel["gridPos"] == before[panel_id]["gridPos"]
        assert current["options"]["cellHeight"] == "sm"
        # Three 36 px rows fit alongside the table chrome and Adaptive timestamp.
        assert panel["gridPos"]["h"] >= approved_heights[panel_id]
    # Fixed-window diagnostics are CURRENT even beside historical charts. A
    # historical dashboard date must not hide today's telemetry WARN as UNKNOWN.
    for panel_id in (893, 907, 2460, 22011):
        assert before[panel_id]["description"].startswith("TIME RANGE SNAPSHOT")
        current = after[panel_id]["options"]["currentView"]
        assert current["queries"] == before[panel_id]["targets"]
        assert current["transformations"] == before[panel_id].get("transformations", [])
        assert after[panel_id]["targets"] == []
        assert after[panel_id]["fieldConfig"] == before[panel_id]["fieldConfig"]
    # A native shared frame is resolved before projection removes donor targets.
    full = after[22010]["options"]["currentView"]
    assert full["queries"] == before[2010]["targets"]
    assert full["transformations"] == before[22010]["transformations"]
    assert after[22010]["targets"] == []
    # The true rate chart keeps its historical end and selected rate interval.
    assert "currentView" not in after[8807].get("options", {})
    assert after[8807]["targets"] == before[8807]["targets"]
    stage_view = after[2460]["options"]["currentView"]
    assert all(item["id"] != "limit" for item in stage_view["transformations"])
    assert stage_view["options"]["footer"]["enablePagination"] is True
    assert stage_view["options"]["enablePagination"] is True
    alerts = after[2005]
    nav = after[1000]["gridPos"]
    status = after[9401]["gridPos"]
    scope = after[9400]["gridPos"]
    assert nav == {"x": 0, "y": 0, "w": 24, "h": 2}
    assert status["y"] == scope["y"] == nav["y"] + nav["h"] == 2
    assert status["h"] == 5 and scope["h"] == 5
    assert status["x"] == 0 and status["w"] == 14
    assert scope["x"] == 14 and scope["w"] == 10
    assert ranked["gridPos"]["y"] == status["y"] + status["h"]
    assert 2001 not in after
    assert alerts["gridPos"]["y"] == ranked["gridPos"]["y"] + ranked["gridPos"]["h"]
    for panel in (ranked, alerts):
        assert panel["gridPos"]["w"] == 24


def test_adaptive_title_deltas_match_allowlist_exactly() -> None:
    """RF-004: only the shared clock suffix and contracted title deltas are permitted."""
    import yaml

    from scripts.ops.observability.grafana._audit_presentation import (
        PERIOD_END_TITLE_SUFFIX,
    )

    contract = yaml.safe_load(
        (
            _REPO_ROOT
            / "docs/03-guides/dashboards/contracts/adaptive-title-deltas.yaml"
        ).read_text(encoding="utf-8")
    )
    expected = {
        (row["uid"], int(row["panel_id"])): (
            row["native_title"],
            row["adaptive_title"],
        )
        for row in contract["expected_deltas"]
    }

    def walk(items: list) -> list:
        out: list = []
        for item in items:
            out.append(item)
            out.extend(walk(item.get("panels", [])))
        return out

    observed: dict[tuple[str, int], tuple[str, str]] = {}
    for path in sorted((_REPO_ROOT / "grafana/dashboards").glob("*.json")):
        native_dash = json.loads(path.read_text(encoding="utf-8"))
        uid = str(native_dash.get("uid") or path.stem)
        adaptive_dash = project(native_dash)
        native_titles = {
            int(panel["id"]): str(panel.get("title") or "").removesuffix(
                PERIOD_END_TITLE_SUFFIX
            )
            for panel in walk(native_dash.get("panels", []))
            if "id" in panel
        }
        adaptive_titles = {
            int(panel["id"]): str(panel.get("title") or "")
            for panel in walk(adaptive_dash.get("panels", []))
            if "id" in panel
        }
        for panel_id in sorted(set(native_titles) | set(adaptive_titles)):
            n_title = native_titles.get(panel_id, "")
            a_title = adaptive_titles.get(panel_id, "")
            if n_title != a_title:
                observed[(uid, panel_id)] = (n_title, a_title)

    changed = {
        key: (expected[key], observed[key])
        for key in sorted(set(expected) & set(observed))
        if expected[key] != observed[key]
    }
    assert observed == expected, (
        "Unexpected adaptive title deltas vs "
        "docs/03-guides/dashboards/contracts/adaptive-title-deltas.yaml:\n"
        f"extra={sorted(set(observed) - set(expected))}\n"
        f"missing={sorted(set(expected) - set(observed))}\n"
        f"changed={changed}"
    )


def test_all_native_period_clocks_and_adaptive_current_queries_match_scope() -> None:
    snapshot_clock = (
        " · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z}"
    )
    expected = {
        "bioetl-incident-v1": {
            16,
            891,
            892,
            893,
            907,
            2005,
            2010,
            2460,
            2461,
            9101,
            9102,
            9401,
            9491,
            9701,
            18940,
            22005,
            22010,
            22011,
            22012,
        },
        "bioetl-overview-v2": {9605, 9606},
    }
    global_scope = {
        "bioetl-incident-v1": {2005, 2010, 22005, 22010, 22011, 22012},
        "bioetl-overview-v2": {9605},
    }

    def flatten(items) -> dict:
        result = {p["id"]: p for p in items}
        for p in items:
            result.update(flatten(p.get("panels", [])))
        return result

    for uid, ids in expected.items():
        native, adaptive = (
            flatten(
                json.loads(
                    (_REPO_ROOT / "grafana" / folder / f"{uid}.json").read_bytes()
                )["panels"]
            )
            for folder in ("dashboards", "dashboards-adaptive")
        )
        native_clock_ids = {
            i for i, panel in native.items() if panel["title"].endswith(snapshot_clock)
        }
        current_views = {
            i: view
            for i, panel in adaptive.items()
            if (view := panel.get("options", {}).get("currentView"))
        }
        assert native_clock_ids == current_views.keys() == ids
        for i in ids:
            first, second = native[i], adaptive[i]
            original = first["targets"]
            if len(original) == 1 and "panelId" in original[0]:
                original = native[original[0]["panelId"]]["targets"]
            assert second["targets"] == []
            _assert_current_queries(current_views[i], original, i)
            expected_scope = "global" if i in global_scope[uid] else "selected"
            assert current_views[i]["clockScope"] == expected_scope
            assert first["description"].startswith("TIME RANGE SNAPSHOT · ")
            assert "CURRENT" not in first["description"], (uid, i)
            assert "CURRENT" in second["description"], (uid, i)
            if i in global_scope[uid]:
                assert "GLOBAL" in first["description"].upper()
                assert "GLOBAL / CURRENT" in second["description"]
            if uid == "bioetl-incident-v1" and i == 9401:
                assert "SELECTED SCOPE" in first["description"]
            assert first["gridPos"] == second["gridPos"]
            assert [link["url"] for link in first.get("links", [])] == [
                link["url"] for link in second.get("links", [])
            ]
            assert "Period End" not in second["title"]
        if uid == "bioetl-overview-v2":
            assert "period end" in native[9605]["links"][0]["title"]
            assert "current" in adaptive[9605]["links"][0]["title"]
            assert 9603 not in current_views
            assert "SELECTED RUN" in native[9603]["description"]
        if uid == "bioetl-incident-v1":
            assert "SELECTED SCOPE" in native[9400]["options"]["content"]
            assert "GLOBAL Ranked Suspects" in native[9400]["options"]["content"]
            assert "PERIOD END SNAPSHOT" in native[9400]["options"]["content"]
            assert "CURRENT:" in adaptive[9400]["options"]["content"]
            assert native[9401]["title"].endswith(snapshot_clock)
            assert "publication clock" in adaptive[9401]["description"]
            assert current_views[9401]["clockScope"] == "selected"
            assert current_views[2010]["clockScope"] == "global"
            assert current_views[9401]["queries"] == native[9401]["targets"]
            assert current_views[2010]["queries"] == native[2010]["targets"]


@pytest.mark.parametrize(
    ("panel_id", "field", "measured_text", "floor"),
    [(2010, "Rank", 58, 80), (2005, "alertname", 226, 256)],
)
def test_adaptive_incident_reserves_room_for_long_headers_and_alerts(
    panel_id: int, field: str, measured_text: int, floor: int
) -> None:
    source = json.loads(
        (_REPO_ROOT / "grafana/dashboards/bioetl-incident-v1.json").read_text(
            encoding="utf-8"
        )
    )
    original = deepcopy(source)
    panel = next(p for p in project(source)["panels"] if p["id"] == panel_id)
    override = next(
        o for o in panel["fieldConfig"]["overrides"] if o["matcher"]["options"] == field
    )
    props = {p["id"]: p["value"] for p in override["properties"]}
    assert props["custom.width"] >= floor
    assert props["custom.minWidth"] >= floor > measured_text
    assert source == original


@pytest.mark.parametrize("folder", ["dashboards", "dashboards-adaptive"])
def test_incident_lag_discloses_last_available_window_and_gaps(folder: str) -> None:
    import re

    from scripts.engineering.qa.dashboard_data_bearing import index_panels_by_id

    path = _REPO_ROOT / "grafana" / folder / "bioetl-incident-v1.json"
    panels = index_panels_by_id(json.loads(path.read_bytes())["panels"])
    lag = panels[237]
    target = lag["targets"][0]
    assert not target.get("instant")
    assert "max_over_time(bioetl_stage_lag_seconds" in target["expr"]
    assert "[15m]" in target["expr"]
    assert lag["options"]["reduceOptions"]["calcs"] == ["lastNotNull"]
    copy = lag["description"].lower()
    assert "last available" in copy and "15m" in copy
    assert "gaps" in copy and re.search(r"\b0s\b", copy)
    assert "no data" in copy and "unknown" in copy
    link = next(link for link in lag["links"] if "viewPanel=9105&" in link["url"])
    assert link["title"].lower() in copy and "9105" in copy
    assert "bioetl_stage_lag_seconds" in panels[9105]["targets"][0]["expr"]

# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# pyright: reportUnknownArgumentType=false
# pyright: reportUnknownMemberType=false
# pyright: reportUnknownParameterType=false
# pyright: reportUnknownVariableType=false
# pyright: reportAny=false
# pyright: reportMissingParameterType=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""Operator-approved recent-run column order and exact identity handoffs."""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("pagination", [None, False, True])
def test_generator_restores_unpaginated_twenty_run_catalog(pagination):
    from scripts.ops.observability.grafana._run_explorer_columns import (
        apply_run_explorer_columns,
    )

    dashboard = json.loads(
        Path("grafana/dashboards/bioetl-run-explorer-v1.json").read_text(
            encoding="utf-8"
        )
    )
    panel = next(panel for panel in dashboard["panels"] if panel["id"] == 3010)
    panel["gridPos"]["h"] = 15
    if pagination is None:
        panel["options"].pop("enablePagination", None)
    else:
        panel["options"]["enablePagination"] = pagination
    panel["options"].setdefault("footer", {})["enablePagination"] = True

    apply_run_explorer_columns(dashboard)

    panel = next(panel for panel in dashboard["panels"] if panel["id"] == 3010)
    assert panel["gridPos"]["h"] == 30
    assert panel["options"]["enablePagination"] is False
    assert panel["options"]["footer"]["enablePagination"] is False
    assert "limit=20" in panel["targets"][0]["url"]


def test_ten_columns_keep_full_identity_for_handoffs():
    dashboard = json.loads(
        Path("grafana/dashboards/bioetl-run-explorer-v1.json").read_text(
            encoding="utf-8"
        )
    )
    panel = next(p for p in dashboard["panels"] if p["id"] == 3010)
    organize = next(
        t["options"] for t in panel["transformations"] if t["id"] == "organize"
    )
    assert list(organize["renameByName"].values()) == [
        "Workflow",
        "Pipeline",
        "Provider",
        "Run ID",
        "Started (browser time)",
        "Duration",
        "Overview",
        "Saved Evidence",
        "Data Quality",
        "Replay Readiness",
    ]
    overrides = {
        o["matcher"]["options"]: {p["id"]: p["value"] for p in o["properties"]}
        for o in panel["fieldConfig"]["overrides"]
    }
    run_id_links = overrides["Run ID"]["links"]
    hidden_action_titles = {
        "Provider": "Provider Evidence",
        "Saved Evidence": "Saved Evidence",
        "Data Quality": "Open Data Quality",
    }
    for column in (
        "Overview",
        "Saved Evidence",
        "Data Quality",
        "Replay Readiness",
        "Provider",
    ):
        if column in hidden_action_titles:
            matches = [
                link
                for link in run_id_links
                if link["title"] == hidden_action_titles[column]
            ]
            assert len(matches) == 1
            url = matches[0]["url"]
        else:
            url = overrides[column]["links"][0]["url"]
        assert "${__data.fields.run_id:percentencode}" in url
        assert "${__data.fields.pipeline:percentencode}" in url
        assert "${__data.fields.workflow_scope:percentencode}" in url
    assert run_id_links[0]["title"] == "Select this run"
    assert "var-run_id=${__data.fields.run_id:percentencode}" in run_id_links[0]["url"]
    assert run_id_links[0]["targetBlank"] is False
    assert "report_url:raw" in run_id_links[1]["url"]
    assert overrides["Started (browser time)"]["unit"] == "time:YYYY-MM-DD HH:mm [UTC]Z"
    assert panel["options"]["sortBy"] == [
        {"displayName": "Started (browser time)", "desc": True}
    ]
    assert overrides["run_id"]["custom.hidden"] is True


def test_compact_view_keeps_ten_data_fields_and_every_handoff():
    dashboard = json.loads(
        Path("grafana/dashboards/bioetl-run-explorer-v1.json").read_text(
            encoding="utf-8"
        )
    )
    panel = next(p for p in dashboard["panels"] if p["id"] == 3010)
    organize = next(
        t["options"] for t in panel["transformations"] if t["id"] == "organize"
    )
    columns = list(organize["renameByName"].values())
    overrides = {
        o["matcher"]["options"]: {p["id"]: p["value"] for p in o["properties"]}
        for o in panel["fieldConfig"]["overrides"]
    }
    assert len(columns) == 10
    assert [name for name in columns if not overrides[name].get("custom.hidden")] == [
        "Pipeline",
        "Run ID",
        "Started (browser time)",
        "Overview",
        "Replay Readiness",
    ]
    menu = overrides["Run ID"]["links"]
    assert [link["title"] for link in menu] == [
        "Select this run",
        "${__data.fields.report_label} · ${__data.fields.run_id}",
        "Workflow passport",
        "Provider Evidence",
        "Saved Evidence",
        "Open Data Quality",
    ]
    actions_by_title = {link["title"]: link for link in menu}
    for name, title in (
        ("Workflow", "Workflow passport"),
        ("Provider", "Provider Evidence"),
        ("Saved Evidence", "Saved Evidence"),
        ("Data Quality", "Open Data Quality"),
    ):
        assert overrides[name]["custom.hidden"] is True
        assert overrides[name]["links"] == []
        assert "${__value" not in actions_by_title[title]["url"]
    assert (
        "${__data.fields.workflow_passport_url:raw}"
        in actions_by_title["Workflow passport"]["url"]
    )
    assert overrides["workflow_passport_url"]["noValue"] == ""
    assert overrides["pipeline_passport_url"]["noValue"] == ""
    retained = next(
        t["options"]["include"]["names"]
        for t in panel["transformations"]
        if t["id"] == "filterFieldsByName"
    )
    assert "run_id" in retained
    assert set(organize["renameByName"]) <= set(retained)
    assert (
        next(
            t["options"]["limitField"]
            for t in panel["transformations"]
            if t["id"] == "limit"
        )
        == 20
    )


@pytest.mark.parametrize(
    ("uid", "title"),
    [
        ("bioetl-control-plane-v1", "2. Replay Readiness"),
        ("bioetl-overview-v2", "3. Run Overview"),
        ("bioetl-run-explorer-v1", "1. Run Explorer"),
        ("bioetl-incident-v1", "5. Incident Workspace"),
        ("bioetl-dq-v2", "4. Data Quality"),
    ],
    ids=[
        "bioetl-control-plane-v1-Replay Readiness",
        "bioetl-overview-v2-Run Overview",
        "bioetl-run-explorer-v1-Run Explorer",
        "bioetl-incident-v1-6. Incident Workspace",
        "bioetl-dq-v2-Data Quality",
    ],
)
def test_dashboard_names_preserve_uids(uid, title):
    dashboard = json.loads(
        Path(f"grafana/dashboards/{uid}.json").read_text(encoding="utf-8")
    )
    assert dashboard["title"] == title
    assert dashboard["uid"] == uid


@pytest.mark.parametrize("uid", ["bioetl-runtime", "bioetl-provider-health-v2"])
def test_retired_dashboard_files_remain_absent(uid):
    assert not Path(f"grafana/dashboards/{uid}.json").exists()


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_catalog_sorts_the_transformed_time_field(profile):
    model = Path("grafana", profile, "bioetl-run-explorer-v1.json")
    panel = next(p for p in json.loads(model.read_bytes())["panels"] if p["id"] == 3010)
    transforms = {t["id"]: t["options"] for t in panel["transformations"]}
    assert {"targetField": "started_at", "destinationType": "time"} in (
        transforms["convertFieldType"]["conversions"]
    )
    field = transforms["organize"]["renameByName"]["started_at"]
    assert panel["options"]["sortBy"] == [{"displayName": field, "desc": True}]
    (override,) = [
        item
        for item in panel["fieldConfig"]["overrides"]
        if item["matcher"] == {"id": "byName", "options": field}
    ]
    properties = {item["id"]: item["value"] for item in override["properties"]}
    assert properties.get("displayName", field) == field
    assert not properties.get("custom.hidden")
    assert properties["unit"] == "time:YYYY-MM-DD HH:mm [UTC]Z"
    if profile.endswith("-adaptive"):
        assert field in panel["options"]["compactFields"]

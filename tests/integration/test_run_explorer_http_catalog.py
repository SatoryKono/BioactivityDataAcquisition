# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict.
"""Fail-closed Run Explorer HTTP target catalog (V5 R-B)."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
import yaml

from scripts.ops.observability.grafana.dashboard_context_links import (
    RUN_EXPLORER_RESET_URL,
)
from tests.integration._grafana_test_support import get_dashboard_panels, load_dashboard

pytestmark = pytest.mark.integration

_CATALOG_PATH = Path(
    "docs/03-guides/dashboards/contracts/run-explorer-http-catalog.yaml"
)
_FORBIDDEN_NOVALUE_VARS = ("$pipeline", "$workflow", "$run_id", "$run_type")
_PANEL_3010_ENCODED_URL = (
    "/ops/observability/pipeline-run-reports?pipeline=${pipeline:percentencode}"
    "&limit=20&run_id=${run_id:percentencode}&view=recent"
    "&workflow=${workflow:percentencode}&run_type=${run_type:csv}"
    "&lookup_run_id=${lookup_run_id:percentencode}"
)
_BARE_VAR_RE = re.compile(
    r"\$\{(?!__)([A-Za-z_][A-Za-z0-9_]*)(?::(?!percentencode|csv|raw)\w*)?\}"
)
_RAW_PASSPORT_MARKERS = (
    "pipeline_passport_url:raw",
    "workflow_passport_url:raw",
    "report_url:raw",
)


def _load_catalog() -> dict[str, object]:
    payload = yaml.safe_load(_CATALOG_PATH.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


def test_panel_3010_browse_reset_stays_catalog_reset() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-run-explorer-v1.json"))
    panel = next(p for p in get_dashboard_panels(dashboard) if p["id"] == 3010)
    browse = next(
        link for link in panel["links"] if link["title"] == "Open Run Explorer"
    )
    assert browse["url"] == RUN_EXPLORER_RESET_URL
    assert browse["includeVars"] is False
    values = parse_qs(urlparse(browse["url"]).query, keep_blank_values=True)
    assert values["var-workflow"] == [".*"]
    assert values["var-pipeline"] == [".*"]
    assert values["var-run_type"] == [".*"]
    assert values["var-run_id"] == ["-"]
    assert values["var-lookup_run_id"] == [""]


def test_panel_3010_variable_params_use_percentencode_or_csv() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-run-explorer-v1.json"))
    panel = next(p for p in get_dashboard_panels(dashboard) if p["id"] == 3010)
    target = next(t for t in panel["targets"] if isinstance(t.get("url"), str))
    assert target["url"] == _PANEL_3010_ENCODED_URL

    urls: list[str] = [str(target["url"])]
    for link in panel.get("links") or []:
        if isinstance(link, dict) and isinstance(link.get("url"), str):
            urls.append(str(link["url"]))
    for override in panel.get("fieldConfig", {}).get("overrides") or []:
        for prop in override.get("properties") or []:
            if prop.get("id") != "links":
                continue
            for link in prop.get("value") or []:
                if isinstance(link, dict) and isinstance(link.get("url"), str):
                    urls.append(str(link["url"]))

    for url in urls:
        if url.startswith("https://github.com/") or any(
            marker in url for marker in _RAW_PASSPORT_MARKERS
        ):
            continue
        if url == RUN_EXPLORER_RESET_URL:
            continue
        bare = _BARE_VAR_RE.findall(url)
        assert not bare, f"unencoded Grafana vars in {url}: {bare}"
        if "${" in url and not url.startswith("/ops/"):
            assert ":percentencode" in url or ":queryparam" in url


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_recent_report_link_preserves_row_url_through_transforms(profile: str) -> None:
    dashboard = load_dashboard(
        Path("grafana") / profile / "bioetl-run-explorer-v1.json"
    )
    panel = next(p for p in get_dashboard_panels(dashboard) if p["id"] == 3010)
    assert panel["gridPos"]["h"] == 30
    target = panel["targets"][0]
    assert target["url"] == _PANEL_3010_ENCODED_URL
    # Keep the label contract covered even where the JSONata engine is optional.
    assert '"pipeline_label": $label' in target["root_selector"]
    overrides = {
        item["matcher"]["options"]: {
            prop["id"]: prop["value"] for prop in item["properties"]
        }
        for item in panel["fieldConfig"]["overrides"]
    }
    links = overrides["Run ID"]["links"]
    assert links[0]["title"] == "Select this run"
    assert "var-run_id=${__data.fields.run_id:percentencode}" in links[0]["url"]
    assert links[0]["targetBlank"] is False
    assert links[1]["url"] == "${__data.fields.report_url:raw}"
    assert "${__data.fields.run_id}" in links[1]["title"]
    assert links[1]["targetBlank"] is True
    assert overrides["Run ID"]["custom.inspect"] is True
    assert overrides["report_url"]["custom.hidden"] is True
    organize = next(
        t["options"] for t in panel["transformations"] if t["id"] == "organize"
    )
    fields = next(
        t["options"]["include"]["names"]
        for t in panel["transformations"]
        if t["id"] == "filterFieldsByName"
    )
    required = {
        "pipeline",
        "pipeline_label",
        "run_id",
        "report_url",
        "pipeline_passport_path",
        "workflow_passport_path",
    }
    assert required.issubset(fields)
    assert required.isdisjoint(organize["excludeByName"])
    assert organize["renameByName"]["pipeline_label"] == "Pipeline"
    assert overrides["Pipeline"].get("custom.hidden") is not True
    for name, props in overrides.items():
        assert bool(props.get("custom.hideFrom.viz")) == bool(
            props.get("custom.hidden")
        ), name
    assert overrides["Pipeline"]["custom.wrapText"] is True
    assert overrides["Run ID"]["custom.wrapText"] is True
    assert overrides["Run ID"]["custom.cellOptions"]["wrapText"] is False
    assert overrides["Started (browser time)"]["custom.wrapText"] is True
    if profile == "dashboards-adaptive":
        assert "Pipeline" in panel["options"]["compactFields"]
        assert "mappings" not in overrides["Pipeline"]
        assert "maxRowHeight" not in panel["options"]
        for name in ("Workflow", "Duration", "Data Quality"):
            assert not overrides[name].get("custom.hidden")
    else:
        # Include both the three-line header and the sticky count footer.
        assert panel["options"]["maxRowHeight"] == 36
        assert 20 * (panel["options"]["maxRowHeight"] + 12) + 106 <= 1082
        assert panel["options"]["footer"]["show"] is True
        assert panel["options"]["footer"]["enablePagination"] is False
        assert overrides["Pipeline"]["mappings"] == [
            {
                "type": "regex",
                "options": {"pattern": "/_/g", "result": {"text": "_\u200b"}},
            }
        ]
    assert (
        overrides["Pipeline"]["links"][0]["url"]
        == "${__data.fields.pipeline_passport_url:raw}"
    )
    for name, label in (("catalog_label", "Pipeline"), ("index_label", "Overview")):
        assert name in fields
        assert overrides[name]["displayName"] == label
        assert overrides[name]["links"] == []
    footer = panel["options"]["footer"]
    assert footer["countRows"] is False
    assert footer["fields"] == [organize["renameByName"]["run_label"]]
    assert footer["reducer"] == ["count"]
    assert any(
        link["url"] == "${__data.fields.workflow_passport_url:raw}" for link in links
    )
    overview = urlparse(overrides["Overview"]["links"][0]["url"])
    assert overview.path.startswith("/d/bioetl-overview-v2/")
    for destination in (overview, urlparse(links[0]["url"])):
        params = parse_qs(destination.query)
        assert params["var-pipeline"] == ["${__data.fields.pipeline:percentencode}"]
        assert params["var-run_id"] == ["${__data.fields.run_id:percentencode}"]
    assert "report_label" not in organize["renameByName"]
    assert overrides["report_label"]["custom.hidden"] is True


def _http_targets(panel: dict[str, object]) -> list[dict[str, object]]:
    targets = panel.get("targets")
    if not isinstance(targets, list):
        return []
    http_targets: list[dict[str, object]] = []
    for target in targets:
        if not isinstance(target, dict) or target.get("hide") is True:
            continue
        url = target.get("url")
        if isinstance(url, str) and url.startswith("/ops/"):
            http_targets.append(target)
    return http_targets


def _catalog_target_specs(entry: dict[str, object]) -> list[dict[str, object]]:
    specs = [
        {
            "endpoint": entry["endpoint"],
            "url": entry["url"],
            "root_selector": entry["root_selector"],
        }
    ]
    extra = entry.get("extra_targets") or []
    assert isinstance(extra, list)
    for item in extra:
        assert isinstance(item, dict)
        specs.append(
            {
                "endpoint": item["endpoint"],
                "url": item["url"],
                "root_selector": item["root_selector"],
            }
        )
    return specs


def _assert_infinity_target(
    *,
    panel_id: int,
    target: dict[str, object],
    spec: dict[str, object],
    endpoints: dict[str, object],
    infinity: dict[str, object],
) -> None:
    assert target.get("url") == spec["url"], f"panel {panel_id} url drifted"
    assert target.get("root_selector") == spec["root_selector"], (
        f"panel {panel_id} root_selector drifted"
    )
    for key, value in infinity.items():
        if key == "method":
            options = target.get("url_options")
            assert isinstance(options, dict)
            assert options.get("method") == value
            continue
        assert target.get(key) == value, f"panel {panel_id} infinity {key} drifted"
    endpoint_id = str(spec["endpoint"])
    endpoint = endpoints[endpoint_id]
    assert isinstance(endpoint, dict)
    parsed = urlparse(str(spec["url"]))
    assert parsed.path == endpoint["path"]
    query = {key: values[0] for key, values in parse_qs(parsed.query).items()}
    for required in endpoint["required_query"]:
        assert required in query, f"panel {panel_id} URL missing required {required}"


def test_run_explorer_http_catalog_matches_live_dashboard() -> None:
    catalog = _load_catalog()
    dashboard = load_dashboard(Path(str(catalog["dashboard_path"])))
    assert dashboard.get("uid") == catalog["dashboard_uid"]

    endpoints = catalog["endpoints"]
    assert isinstance(endpoints, dict)
    expected_panels = catalog["panels"]
    assert isinstance(expected_panels, list)

    live_panels = {
        panel.get("id"): panel
        for panel in get_dashboard_panels(dashboard)
        if isinstance(panel.get("id"), int)
    }
    live_http_ids = {
        panel_id for panel_id, panel in live_panels.items() if _http_targets(panel)
    }
    catalog_ids = {int(entry["id"]) for entry in expected_panels}
    assert live_http_ids == catalog_ids, (
        "Run Explorer HTTP panels drifted from the catalog: "
        f"extra={sorted(live_http_ids - catalog_ids)} "
        f"missing={sorted(catalog_ids - live_http_ids)}"
    )

    infinity = catalog["infinity"]
    assert isinstance(infinity, dict)
    for entry in expected_panels:
        assert isinstance(entry, dict)
        panel_id = int(entry["id"])
        panel = live_panels[panel_id]
        live_targets = _http_targets(panel)
        specs = _catalog_target_specs(entry)
        assert live_targets, f"panel {panel_id} lost its Ops HTTP target"
        assert panel.get("title") == entry["title"]
        assert len(live_targets) == len(specs), (
            f"panel {panel_id} HTTP target count drifted: "
            f"live={len(live_targets)} catalog={len(specs)}"
        )
        for target, spec in zip(live_targets, specs, strict=True):
            _assert_infinity_target(
                panel_id=panel_id,
                target=target,
                spec=spec,
                endpoints=endpoints,
                infinity=infinity,
            )

        no_value = str(
            panel.get("fieldConfig", {}).get("defaults", {}).get("noValue", "")
        )
        description = str(panel.get("description") or "")
        copy = f"{no_value}\n{description}"
        for token in entry["no_value_tokens"]:
            assert token in no_value, f"panel {panel_id} noValue missing {token!r}"
        for token in entry["copy_tokens"]:
            assert token in copy, f"panel {panel_id} copy missing {token!r}"
        for forbidden in _FORBIDDEN_NOVALUE_VARS:
            assert forbidden not in no_value, (
                f"panel {panel_id} noValue still interpolates {forbidden}"
            )


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_run_explorer_jsonata_avoids_dashboard_variable_interpolation(
    profile: str,
) -> None:
    path = Path("grafana") / profile / "bioetl-run-explorer-v1.json"
    dashboard = load_dashboard(path)
    variables = dashboard["templating"]["list"]
    dashboard_variables = {variable["name"] for variable in variables}
    selectors = [
        (f"panel {panel['id']}", target.get("root_selector", ""))
        for panel in get_dashboard_panels(dashboard)
        for target in _http_targets(panel)
    ]
    selectors.extend(
        (
            f"filter {variable['name']}",
            variable["query"]["infinityQuery"].get("root_selector", ""),
        )
        for variable in variables
        if isinstance(variable.get("query"), dict)
        and "infinityQuery" in variable["query"]
    )
    for source, selector in selectors:
        # Infinity interpolates dashboard variables inside JSONata selectors.
        references = set(
            re.findall(r"(?:\$\{?|\[\[)([a-zA-Z_][a-zA-Z0-9_]*)", selector)
        )
        collisions = references & dashboard_variables
        assert not collisions, (
            f"{profile} {source} JSONata references Grafana variables: "
            f"{sorted(collisions)}"
        )


def test_run_explorer_duplicate_http_targets_share_endpoint_id() -> None:
    catalog = _load_catalog()
    panels = catalog["panels"]
    assert isinstance(panels, list)
    by_url: dict[str, set[str]] = {}
    for entry in panels:
        assert isinstance(entry, dict)
        for spec in _catalog_target_specs(entry):
            by_url.setdefault(str(spec["url"]), set()).add(str(spec["endpoint"]))
    drifted = {
        url: sorted(endpoint_ids)
        for url, endpoint_ids in by_url.items()
        if len(endpoint_ids) != 1
    }
    assert drifted == {}, (
        f"Duplicate Run Explorer URLs must share one endpoint_id: {drifted}"
    )


def test_recent_timing_null_does_not_inherit_empty_catalog_message() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-run-explorer-v1.json"))
    panel = next(p for p in get_dashboard_panels(dashboard) if p["id"] == 3010)
    properties = {
        o["matcher"]["options"]: {v["id"]: v["value"] for v in o["properties"]}
        for o in panel["fieldConfig"]["overrides"]
    }
    assert properties["Duration"]["noValue"] == "UNKNOWN"
    assert panel["fieldConfig"]["defaults"]["noValue"].startswith("UNKNOWN")


def test_run_explorer_visible_selectors_use_ops_http_catalog() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-run-explorer-v1.json"))
    variables = {
        item["name"]: item
        for item in dashboard["templating"]["list"]
        if isinstance(item, dict)
    }
    datasource = {
        "type": "yesoreyeram-infinity-datasource",
        "uid": "bioetl-ops-http",
    }
    snapshots = {
        "workflow": "workflow_catalog_snapshot",
        "pipeline": "pipeline_catalog_snapshot",
        "run_type": "run_type_catalog_snapshot",
        "run_id": "run_catalog_status",
    }
    for dimension, snapshot_name in snapshots.items():
        variable = variables[dimension]
        snapshot = variables[snapshot_name]
        assert variable["datasource"] == snapshot["datasource"] == datasource
        assert snapshot["hide"] == 2
        query = snapshot["query"]["infinityQuery"]
        assert query["source"] == "url"
        url = urlparse(query["url"])
        assert url.path == "/ops/control-plane/filter-options"
        params = parse_qs(url.query)
        assert params["dimension"] == [dimension]
        assert params["dashboard_snapshot"] == ["1"]
        assert "label_values(" not in query["url"]
        assert "$__all" not in query["url"]
        options = variable["query"]["infinityQuery"]
        assert options["source"] == "inline"
        assert options["data"] == variable["definition"] == f"${{{snapshot_name}:raw}}"
        assert "Selector catalog unavailable" in options["root_selector"]
    assert variables["run_type"]["multi"] is False
    assert variables["workflow"]["allValue"] == ".*"
    scope = next(panel for panel in dashboard["panels"] if panel["id"] == 1)
    reset = scope["options"]["content"]
    assert "Reset filters" in reset
    assert "/d/bioetl-run-explorer-v1/" in reset
    assert "var-run_id=-" in reset
    assert "var-workflow=.*" in reset
    assert "var-lookup_run_id=" in reset
    assert "${__url_time_range}" in reset


def _visible_table_width(widths, min_widths, hidden) -> int:
    return sum(
        max(widths.get(field, 0), min_widths.get(field, 0))
        for field in (widths.keys() | min_widths.keys()) - hidden
    )


@pytest.mark.parametrize(
    ("widths", "min_widths", "hidden", "expected"),
    [
        ({}, {"Pipeline": 80}, set(), 80),
        ({"Replay": 125}, {"Replay": 80}, set(), 125),
        ({"Pipeline": 60}, {"Pipeline": 80}, set(), 80),
        ({"Provider": 500}, {"Provider": 500}, {"Provider"}, 0),
        ({}, {}, set(), 0),
        ({"Started": 170, "Provider": 900}, {"Pipeline": 80}, {"Provider"}, 250),
        ({"Started": 644}, {}, set(), 644),
    ],
)
def test_table_width_counts_minimums_and_excludes_only_hidden_fields(
    widths, min_widths, hidden, expected
) -> None:
    assert _visible_table_width(widths, min_widths, hidden) == expected


def test_run_explorer_flex_columns_omit_custom_width() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-run-explorer-v1.json"))
    panel = next(p for p in get_dashboard_panels(dashboard) if p["id"] == 3010)
    assert panel["gridPos"]["w"] == 24
    assert "custom.width" not in panel["fieldConfig"]["defaults"].get("custom", {})
    widths: dict[str, int] = {}
    min_widths: dict[str, int] = {}
    hidden: set[str] = set()
    for override in panel["fieldConfig"]["overrides"]:
        field = override["matcher"]["options"]
        props = {item["id"]: item["value"] for item in override["properties"]}
        if props.get("custom.hidden") is True:
            hidden.add(field)
        if "custom.width" in props:
            widths[field] = int(props["custom.width"])
        if "custom.minWidth" in props:
            min_widths[field] = int(props["custom.minWidth"])
    for field in ("Workflow", "Pipeline", "Saved Evidence", "Data Quality"):
        assert field not in widths
        assert min_widths[field] >= 80
    assert widths["Replay Readiness"] == 88
    assert widths["Run ID"] == 180
    assert min_widths["Run ID"] == 180
    assert "Started (browser time)" not in widths
    assert min_widths["Started (browser time)"] == 101
    assert min_widths["Pipeline"] == 100
    assert widths["Overview"] == 98
    assert min_widths["Overview"] == 95
    visible_width = _visible_table_width(widths, min_widths, hidden)
    # Native Grafana 13.2.3 reserves 116 px for side controls and gutters.
    budget = (1366 // 2) * panel["gridPos"]["w"] // 24 - 116
    assert visible_width <= budget

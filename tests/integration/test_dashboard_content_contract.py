from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from scripts.engineering.qa import (
    generate_dashboard_content_contract as generator,
)
from scripts.engineering.qa import validate_dashboard_content_contract as subject

pytestmark = pytest.mark.integration


def _write_yaml(path: Path, payload: dict[str, object]) -> None:
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")


def test_shipped_dashboard_content_contract_covers_every_shipped_panel() -> None:
    assert subject.validate_content_contract() == []
    assert subject.main([]) == 0
    contract = yaml.safe_load(subject.CONTENT_CONTRACT_PATH.read_text(encoding="utf-8"))
    assert isinstance(contract, dict)
    contract_records, errors = subject._contract_panel_records(contract)
    dashboard_records, dashboard_errors = subject._dashboard_panel_records()
    assert errors == []
    assert dashboard_errors == []
    assert set(contract_records) == set(dashboard_records)


def test_service_contract_is_bound_to_both_providers() -> None:
    path = subject.CONTENT_CONTRACT_PATH
    contract = yaml.safe_load(path.read_text(encoding="utf-8"))
    records, errors = subject._contract_panel_records(contract)
    assert not errors
    service_models = {
        (uid, panel_id): record["service_observation"]
        for (uid, panel_id), record in records.items()
        if "service_observation" in record
    }
    assert sum(uid == "isFoa0z7k" for uid, _ in service_models) == 14
    assert sum(uid == "UDdpyzz7z" for uid, _ in service_models) == 16
    assert all(uid != "rpfmFFz7z" for uid, _ in records)
    assert subject._service_profile_errors(records) == []
    assert service_models["isFoa0z7k", "40"]["query_timing"][2]["lookbacks"] == ["5m"]


def test_service_gate_rejects_missing_panel_and_excludes_unprovisioned_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    native_root = tmp_path / "dashboards"
    for name in ("dashboards", "dashboards-adaptive"):
        provider_dir = tmp_path / "provisioning" / name
        provider_dir.mkdir(parents=True)
        _write_yaml(
            provider_dir / "bioetl.yaml",
            {
                "providers": [
                    {
                        "options": {
                            "path": f"/var/lib/grafana/{name}/service/active.json"
                        }
                    }
                ]
            },
        )
        service = tmp_path / name / "service"
        service.mkdir(parents=True)
        (service / "archive.json").write_text("ignored", encoding="utf-8")
        panels = (
            [
                {
                    "id": 1,
                    "title": "Active",
                    "type": "stat",
                    "description": "Active count",
                }
            ]
            if name == "dashboards"
            else []
        )
        (service / "active.json").write_text(
            json.dumps({"uid": "service", "panels": panels}), encoding="utf-8"
        )
    monkeypatch.setattr(subject, "DASHBOARD_DIR", native_root)
    assert subject._service_profile_errors({}) == [
        "service provisioning mismatch across profiles: service:1",
        "native service observation contract mismatch: service:1",
    ]


@pytest.mark.parametrize("description", [None, "", "   ", "Active"])
def test_regenerated_contract_cannot_mask_missing_service_description(
    description: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = {"id": 1, "title": "Active", "type": "stat"}
    if description is not None:
        panel["description"] = description
    key = ("service", "1")
    monkeypatch.setattr(
        subject, "_load_panel_records", lambda paths: ({key: panel}, [])
    )
    record = {
        "title": "Active",
        "service_observation": subject.service_observation(panel),
    }
    assert subject._service_profile_errors({key: record}) == [
        "native service description required: service:1",
        "adaptive service description required: service:1",
    ]


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_head_gc_mean_duration_uses_seconds_on_the_duration_axis(profile: str) -> None:
    path = (
        subject.DASHBOARD_DIR.with_name(profile) / "service/prometheus-2-0-stats.json"
    )
    panels = json.loads(path.read_bytes())["panels"]
    panel = next(p for p in panels if p["id"] == 36)
    duration = next(t for t in panel["targets"] if t["refId"] == "A")
    assert duration["legendFormat"] == "duration-avg"
    config = panel["fieldConfig"]
    assert config["defaults"]["unit"] == "suffix: collections/s"
    override = next(
        item
        for item in config["overrides"]
        if item["matcher"] == {"id": "byName", "options": duration["legendFormat"]}
    )
    properties = {item["id"]: item["value"] for item in override["properties"]}
    assert properties["unit"] == "s"
    assert properties["custom.axisPlacement"] == "right"


def _service_expression(root: Path, name: str, panel_id: int, ref: str) -> str:
    path = root / "service" / name
    model = json.loads(path.read_text(encoding="utf-8"))
    panel = next(panel for panel in model["panels"] if panel["id"] == panel_id)
    return next(target["expr"] for target in panel["targets"] if target["refId"] == ref)


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_service_promql_fixtures_bind_to_shipped_expressions(profile: str) -> None:
    root = subject.DASHBOARD_DIR.with_name(profile)
    errors = _service_expression(root, "grafana-metrics.json", 40, "C")
    expected = {
        "http-5xx-share": f"round(({errors}), 0.000001)",
        "http-zero-denominator": f"({errors}) != bool ({errors})",
        "missing-scrape-target": _service_expression(
            root, "prometheus-2-0-stats.json", 40, "A"
        ),
        "ambiguous-timeout-and-threshold": _service_expression(
            root, "prometheus-2-0-stats.json", 40, "A"
        ),
        "p95-without-timeout": _service_expression(
            root, "prometheus-2-0-stats.json", 14, "A"
        ),
        "missing-timeout-reference": _service_expression(
            root, "prometheus-2-0-stats.json", 14, "B"
        ),
    }
    fixture = (
        subject.ROOT / "grafana/prometheus-rules/tests/bioetl_observability.test.yml"
    )
    cases = yaml.safe_load(fixture.read_text(encoding="utf-8"))["tests"]
    found = {
        case["name"].removeprefix("service-dashboard-"): case["promql_expr_test"][0][
            "expr"
        ]
        for case in cases
        if case["name"].startswith("service-dashboard-")
    }
    assert found == expected


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_grafana_goroutines_query_has_no_legacy_fields(profile: str) -> None:
    root = subject.DASHBOARD_DIR.with_name(profile)
    dashboard = json.loads((root / "service/grafana-metrics.json").read_bytes())
    panel = next(p for p in dashboard["panels"] if p["id"] == 7)
    query = next(t for t in panel["targets"] if t["refId"] == "A")
    assert panel["type"] == "timeseries"
    assert query["expr"] == 'sum(go_goroutines{job="grafana"})'
    assert not {"type", "target"} & query.keys()


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_full_alerts_keep_names_readable_and_history_accessible(profile: str) -> None:
    root = subject.DASHBOARD_DIR.with_name(profile)
    dashboard = json.loads((root / "bioetl-incident-v1.json").read_bytes())
    row = next(p for p in dashboard["panels"] if p["id"] == 2020)
    full = next(p for p in row["panels"] if p["id"] == 22005)
    compact = next(p for p in dashboard["panels"] if p["id"] == 2005)
    assert full["gridPos"]["h"] == 11
    for panel, expanded in ((full, True), (compact, False)):
        fields = {
            o["matcher"]["options"]: {p["id"]: p["value"] for p in o["properties"]}
            for o in panel["fieldConfig"]["overrides"]
        }
        name = fields["alertname"]
        assert name["custom.inspect"] is expanded
        assert name["custom.cellOptions"]["wrapText"] is expanded
        assert name["custom.width"] == (300 if expanded else 260)
        assert fields["provider"]["custom.width"] == (132 if expanded else 190)
        assert "viewPanel=2006" in name["links"][0]["url"]
        options = panel["options"]
        if profile == "dashboards-adaptive":
            options = options["currentView"]["options"]
        assert options["enablePagination"] is expanded


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_recorded_losses_share_stage_labels_with_processed_records(
    profile: str,
) -> None:
    root = subject.DASHBOARD_DIR.with_name(profile)
    dashboard = json.loads((root / "bioetl-dq-v2.json").read_bytes())
    panels = {
        p["id"]: p for row in dashboard["panels"] for p in (row, *row.get("panels", []))
    }
    for pid in (9403, 9473):
        panel = panels[pid]
        organize = next(t for t in panel["transformations"] if t["id"] == "organize")
        assert organize["options"]["renameByName"]["parameter"] == "Stage"
        (stage,) = [
            o
            for o in panel["fieldConfig"]["overrides"]
            if o["matcher"] == {"id": "byName", "options": "Stage"}
        ]
        props = {prop["id"]: prop["value"] for prop in stage["properties"]}
        assert props["custom.align"] == "left"
        assert props["mappings"] == [
            {
                "type": "value",
                "options": {
                    "01 Bronze": {"text": "Bronze"},
                    "02 Silver": {"text": "Silver"},
                    "03 Gold": {"text": "Gold"},
                },
            }
        ]


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_recorded_losses_keep_evidence_distinct_at_high_zoom(profile: str) -> None:
    root = subject.DASHBOARD_DIR.with_name(profile)
    dashboard = json.loads((root / "bioetl-dq-v2.json").read_bytes())
    row = next(p for p in dashboard["panels"] if p["id"] == 9450)
    panel = next(p for p in row["panels"] if p["id"] == 9473)
    assert panel["targets"][0]["panelId"] == 9403
    assert panel["options"]["maxRowHeight"] == 36
    transforms = {t["id"]: t["options"] for t in panel["transformations"]}
    assert transforms["filterByRefId"]["include"] == "A"
    names = transforms["organize"]["renameByName"]
    assert names["excluded"] == "Excluded"
    assert names["quarantined"] == "Quaran\u00adtined"
    assert names["deduplicated"] == "Dedupli\u00adcated"
    config = panel["fieldConfig"]
    fields = {
        o["matcher"]["options"]: {p["id"]: p["value"] for p in o["properties"]}
        for o in config["overrides"]
    }
    assert fields["Stage"]["custom.wrapText"] is True
    assert fields["Stage"]["custom.cellOptions"]["wrapText"] is True
    assert fields[names["deduplication_source"]]["custom.width"] == 95
    assert config["defaults"]["custom"]["inspect"] is True
    assert config["defaults"]["noValue"] == "UNKNOWN"
    labels, estimate = config["defaults"]["mappings"]
    assert {k: v["text"] for k, v in labels["options"].items()} == {
        "Run Explorer": "Explorer",
        "SOURCE TIMEOUT": "Timeout",
        "SOURCE QUEUE": "Busy",
        "SOURCE ERROR": "Error",
        "RUN NOT FOUND": "No run",
        "MANIFEST MISSING": "Missing",
        "SELECTOR CONFLICT — correct selection": "Conflict",
        "UNKNOWN": "Unknown",
    }
    assert estimate["type"] == "regex"
    assert estimate["options"] == {
        "pattern": "^Estimated difference: (.+)$",
        "result": {"text": "≈$1"},
    }


def test_shipped_dashboard_content_contract_is_generator_current() -> None:
    assert generator.main(["--check"]) == 0


def test_dq_contract_keeps_context_clocks_and_drops_saved_identity_panel() -> None:
    contract = yaml.safe_load(subject.CONTENT_CONTRACT_PATH.read_text(encoding="utf-8"))
    for uid, pid in (("bioetl-dq-v2", "9400"), ("bioetl-overview-v2", "99")):
        columns = contract["dashboards"][uid]["panels"][pid]["required_columns"]
        assert columns == ["Context", "context_checked_at", "Saved at", "Saved age"]
    dq = contract["dashboards"]["bioetl-dq-v2"]["panels"]
    assert "9402" in dq
    assert "9452" not in dq


def test_generator_check_fails_when_dashboard_title_drifts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dashboard_dir = tmp_path / "dashboards"
    dashboard_dir.mkdir()
    (dashboard_dir / "sample.json").write_text(
        json.dumps(
            {
                "uid": "sample-dashboard",
                "panels": [{"id": 1, "title": "Current title", "type": "stat"}],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(generator, "DASHBOARD_DIR", dashboard_dir)
    generated = generator._full_contract({"dashboards": {}})
    dashboards = generated["dashboards"]
    assert isinstance(dashboards, dict)
    sample = dashboards["sample-dashboard"]
    assert isinstance(sample, dict)
    panels = sample["panels"]
    assert isinstance(panels, dict)
    record = panels["1"]
    assert isinstance(record, dict)
    record["title"] = "Stale title"
    contract_path = tmp_path / "panel-content-contract.yaml"
    _write_yaml(contract_path, generated)

    assert generator.main(["--contract", str(contract_path), "--check"]) == 1


def test_generator_tolerates_malformed_panel_and_target_collections() -> None:
    assert list(generator._iter_panels({"panels": {}})) == []
    assert generator._is_ops_http({"targets": {}}) is False
    assert generator._uses_prometheus({"targets": {}}) is False


def test_content_contract_fails_closed_when_shipped_panel_is_missing(
    tmp_path: Path,
) -> None:
    contract = yaml.safe_load(subject.CONTENT_CONTRACT_PATH.read_text(encoding="utf-8"))
    assert isinstance(contract, dict)
    dashboards = contract["dashboards"]
    assert isinstance(dashboards, dict)
    runtime = dashboards["bioetl-overview-v2"]
    assert isinstance(runtime, dict)
    panels = runtime["panels"]
    assert isinstance(panels, dict)
    panels.pop("9603")
    contract_path = tmp_path / "panel-content-contract.yaml"
    _write_yaml(contract_path, contract)

    errors = subject.validate_content_contract(
        content_contract_path=contract_path,
    )

    assert (
        "panel-content-contract.yaml:bioetl-overview-v2:9603: missing shipped panel"
        in errors
    )


def test_content_contract_fails_closed_when_non_key_shipped_panel_is_missing(
    tmp_path: Path,
) -> None:
    contract = yaml.safe_load(subject.CONTENT_CONTRACT_PATH.read_text(encoding="utf-8"))
    inventory = yaml.safe_load(subject.INVENTORY_PATH.read_text(encoding="utf-8"))
    assert isinstance(contract, dict)
    assert isinstance(inventory, dict)
    contract_records, contract_errors = subject._contract_panel_records(contract)
    inventory_records, inventory_errors = subject._inventory_key_panels(inventory)
    assert contract_errors == []
    assert inventory_errors == []
    uid, panel_id = next(
        key for key in sorted(contract_records) if key not in inventory_records
    )
    dashboards = contract["dashboards"]
    assert isinstance(dashboards, dict)
    dashboard = dashboards[uid]
    assert isinstance(dashboard, dict)
    panels = dashboard["panels"]
    assert isinstance(panels, dict)
    panels.pop(panel_id)
    contract_path = tmp_path / "panel-content-contract.yaml"
    _write_yaml(contract_path, contract)

    errors = subject.validate_content_contract(content_contract_path=contract_path)

    assert (
        f"panel-content-contract.yaml:{uid}:{panel_id}: missing shipped panel" in errors
    )


def test_navigation_bus_cannot_bypass_title_validation_with_contract_role(
    tmp_path: Path,
) -> None:
    contract = yaml.safe_load(subject.CONTENT_CONTRACT_PATH.read_text(encoding="utf-8"))
    assert isinstance(contract, dict)
    dashboards = contract["dashboards"]
    assert isinstance(dashboards, dict)
    overview = dashboards["bioetl-overview-v2"]
    assert isinstance(overview, dict)
    panels = overview["panels"]
    assert isinstance(panels, dict)
    navigation = panels["1000"]
    assert isinstance(navigation, dict)
    navigation["role"] = "indicator"
    contract_path = tmp_path / "panel-content-contract.yaml"
    _write_yaml(contract_path, contract)

    errors = subject.validate_content_contract(content_contract_path=contract_path)

    assert (
        "panel-content-contract.yaml:bioetl-overview-v2:1000: navigation bus must "
        "declare navigation role" in errors
    )


def test_content_contract_fails_closed_when_table_columns_are_omitted(
    tmp_path: Path,
) -> None:
    contract = yaml.safe_load(subject.CONTENT_CONTRACT_PATH.read_text(encoding="utf-8"))
    assert isinstance(contract, dict)
    dashboards = contract["dashboards"]
    assert isinstance(dashboards, dict)
    control_plane = dashboards["bioetl-overview-v2"]
    assert isinstance(control_plane, dict)
    panels = control_plane["panels"]
    assert isinstance(panels, dict)
    records = panels["9300"]
    assert isinstance(records, dict)
    records["role"] = "accounting_table"
    records.pop("required_columns", None)
    contract_path = tmp_path / "panel-content-contract.yaml"
    _write_yaml(contract_path, contract)

    errors = subject.validate_content_contract(
        content_contract_path=contract_path,
    )

    assert (
        "panel-content-contract.yaml:bioetl-overview-v2:9300: table role "
        "requires required_columns" in errors
    )


def test_reused_http_evidence_requires_valid_acyclic_source():
    from scripts.engineering.qa.generate_dashboard_content_contract import (
        _resolved_evidence_source,
    )

    source = {"id": 1, "targets": [{"url": "/ops/observability/selected-run-status"}]}
    mirror = {
        "id": 2,
        "datasource": {"uid": "-- Dashboard --"},
        "targets": [{"panelId": 1}],
    }
    assert _resolved_evidence_source(mirror, {1: source, 2: mirror}) == "ops_http"
    with pytest.raises(ValueError, match="source missing"):
        _resolved_evidence_source(mirror, {2: mirror})
    mirror["targets"] = [{"panelId": 2}]
    with pytest.raises(ValueError, match="cycle"):
        _resolved_evidence_source(mirror, {2: mirror})


def test_incident_full_tables_declare_adaptive_evidence_source() -> None:
    contract = yaml.safe_load(subject.CONTENT_CONTRACT_PATH.read_text(encoding="utf-8"))
    records, errors = subject._contract_panel_records(contract)
    assert not errors
    native, native_errors = subject._load_panel_records(
        [subject.DASHBOARD_DIR / "bioetl-incident-v1.json"]
    )
    adaptive_dir = subject.DASHBOARD_DIR.with_name("dashboards-adaptive")
    adaptive, adaptive_errors = subject._load_panel_records(
        [adaptive_dir / "bioetl-incident-v1.json"]
    )
    assert not native_errors and not adaptive_errors
    for panel_id, donor_id in (("22005", 2005), ("22010", 2010)):
        key = ("bioetl-incident-v1", panel_id)
        record = records[key]
        assert record["evidence_source"] == "grafana_builtin"
        assert record["scope"] == "time_range"
        assert native[key]["targets"][0]["panelId"] == donor_id
        override = record["profile_overrides"]["adaptive"]
        assert override == {
            "scope": "current",
            "scope_class": "current",
            "evidence_source": "prometheus",
        }
        view = adaptive[key]["options"]["currentView"]
        assert view["queries"] and all(
            query["datasource"]["type"] == "prometheus" for query in view["queries"]
        )
        assert view["clockScope"] == "global"

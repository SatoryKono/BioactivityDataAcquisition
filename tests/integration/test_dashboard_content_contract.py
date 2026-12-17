from __future__ import annotations

import json
import shutil
import subprocess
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
            [{"id": 1, "title": "Active", "type": "stat"}]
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


def _service_expression(root: Path, name: str, panel_id: int, ref: str) -> str:
    path = root / "service" / name
    model = json.loads(path.read_text(encoding="utf-8"))
    panel = next(panel for panel in model["panels"] if panel["id"] == panel_id)
    return next(target["expr"] for target in panel["targets"] if target["refId"] == ref)


def _promql_case(
    series: dict[str, str], expression: str, expected: dict[str, int | float]
) -> dict[str, object]:
    return {
        "interval": "1m",
        "input_series": [
            {"series": name, "values": values} for name, values in series.items()
        ],
        "promql_expr_test": [
            {
                "expr": expression,
                "eval_time": "5m",
                "exp_samples": [
                    {"labels": labels, "value": value}
                    for labels, value in expected.items()
                ],
            }
        ],
    }


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_service_promql_against_independent_samples(
    tmp_path: Path, profile: str
) -> None:
    promtool = shutil.which("promtool")
    if promtool is None:
        pytest.skip("promtool is required for offline service panel query evaluation")
    root = subject.DASHBOARD_DIR.with_name(profile)
    errors = _service_expression(root, "grafana-metrics.json", 40, "C")
    healthy = (
        'grafana_http_request_duration_seconds_count{job="grafana",status_code="200"}'
    )
    failed = (
        'grafana_http_request_duration_seconds_count{job="grafana",status_code="500"}'
    )
    websocket = (
        'grafana_http_request_duration_seconds_count{job="grafana",status_code="-1"}'
    )
    scrape_health = _service_expression(root, "prometheus-2-0-stats.json", 40, "A")
    common_timeout = _service_expression(root, "prometheus-2-0-stats.json", 14, "B")
    p95 = _service_expression(root, "prometheus-2-0-stats.json", 14, "A")
    observations = {
        'prometheus_target_scrape_pool_targets{job="prometheus",scrape_job="grafana"}': "2x6",
        'up{job="grafana",instance="first"}': "1x6",
        'scrape_duration_seconds{job="grafana",instance="first"}': "0.5x6",
    }
    timeout = 'scrape_timeout_seconds{job="grafana",instance="first"}'
    cases = [
        # One 5xx for 100 completed requests/min. WebSocket observations are outside the denominator.
        _promql_case(
            {healthy: "0+99x6", failed: "0+1x6", websocket: "0+20x6"},
            f"round(({errors}), 0.000001)",
            {"{}": 1},
        ),
        # NaN is the intended output for a measured zero denominator.
        _promql_case({healthy: "0x6"}, f"({errors}) != bool ({errors})", {"{}": 1}),
        # A healthy observed target is insufficient to attest a two-target pool.
        _promql_case(
            {**observations, timeout: "10x6"}, scrape_health, {'{job="grafana"}': 3}
        ),
        # A p95 measurement is meaningful with no timeout reference.
        _promql_case(observations, p95, {'{job="grafana"}': 0.5}),
        _promql_case(observations, common_timeout, {}),
    ]
    case_path = tmp_path / "service-promql.yml"
    _write_yaml(case_path, {"evaluation_interval": "1m", "tests": cases})
    result = subprocess.run(
        [promtool, "test", "rules", str(case_path)],
        capture_output=True,
        text=True,
        timeout=45,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_shipped_dashboard_content_contract_is_generator_current() -> None:
    assert generator.main(["--check"]) == 0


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

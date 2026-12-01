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
from __future__ import annotations

import pytest

import json
import runpy
from pathlib import Path

import yaml

from scripts.engineering.qa import __main__ as qa_router
from scripts.engineering.qa import report_dashboard_inventory as inventory
from scripts.engineering.common import repo_paths
from tests.helpers import run_main_in_process


pytestmark = pytest.mark.unit


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _write_canonical_test_layout(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    dashboards_dir = tmp_path / "grafana" / "dashboards"
    docs_dir = tmp_path / "docs" / "03-guides" / "dashboards"
    contracts_dir = docs_dir / "contracts"
    provisioning_path = (
        tmp_path / "grafana" / "provisioning" / "dashboards" / "bioetl.yaml"
    )

    dashboards_dir.mkdir(parents=True)
    contracts_dir.mkdir(parents=True)
    provisioning_path.parent.mkdir(parents=True, exist_ok=True)

    dashboard = {
        "uid": "bioetl-overview-v2",
        "title": "Overview",
        "style": "dark",
        "timezone": "browser",
        "refresh": "30s",
        "editable": True,
        "graphTooltip": 1,
        "tags": ["bioetl", "overview"],
        "templating": {"list": [{"name": "pipeline"}, {"name": "run_type"}]},
        "links": [],
        "panels": [
            {
                "id": 1000,
                "datasource": {"type": "prometheus", "uid": "prometheus"},
                "type": "text",
                "title": "Review Dashboard Navigation",
                "links": [
                    {"title": "2. Runtime", "url": "/d/bioetl-runtime/bioetl-runtime"},
                    {
                        "title": "4. Provider Health",
                        "url": "/d/bioetl-provider-health-v2/bioetl-provider-health-v2",
                    },
                    {"title": "5. Data Quality", "url": "/d/bioetl-dq-v2/bioetl-dq-v2"},
                    {
                        "title": "0. Control Plane",
                        "url": "/d/bioetl-control-plane-v1/bioetl-control-plane-v1",
                    },
                    {
                        "title": "5. Workflow",
                        "url": "/d/bioetl-workflow-overview/bioetl-workflow-overview",
                    },
                ],
                "panels": [],
            }
        ],
    }
    _write_json(dashboards_dir / "bioetl-overview-v2.json", dashboard)

    (docs_dir / "variables-guide.md").write_text(
        "| `bioetl-overview-v2` | `$pipeline`, `$run_type` |\n",
        encoding="utf-8",
    )
    (docs_dir / "monitoring-index.md").write_text(
        "bioetl-overview-v2\n", encoding="utf-8"
    )
    selector_contract = {
        "shipped_selector_registry": {
            "bioetl-overview-v2": {
                "visible_selectors": ["pipeline", "run_type"],
                "hidden_context_selectors": [],
                "hidden_detail_selectors": [],
            }
        }
    }
    (contracts_dir / "selector-contracts.yaml").write_text(
        yaml.safe_dump(selector_contract, sort_keys=False), encoding="utf-8"
    )
    dashboard_inventory = {
        "dashboards": [
            {
                "uid": "bioetl-overview-v2",
                "title": "Overview",
                "family": "primary",
                "navigation_id": 1,
                "data_sources": ["Prometheus"],
                "panel_count": 1,
                "key_panels": [
                    {
                        "id": 1000,
                        "title": "Review Dashboard Navigation",
                        "type": "text",
                    }
                ],
                "selector_variables": ["pipeline", "run_type"],
            }
        ]
    }
    (contracts_dir / "dashboard-inventory.yaml").write_text(
        yaml.safe_dump(dashboard_inventory, sort_keys=False), encoding="utf-8"
    )
    provisioning = {
        "apiVersion": 1,
        "providers": [
            {
                "name": "BioETL",
                "folderUid": "bioetl",
                "type": "file",
                "allowUiUpdates": False,
                "updateIntervalSeconds": 30,
                "options": {"path": "/var/lib/grafana/dashboards"},
            }
        ],
    }
    provisioning_path.write_text(
        yaml.safe_dump(provisioning, sort_keys=False), encoding="utf-8"
    )

    return dashboards_dir, docs_dir, contracts_dir, provisioning_path


def test_normalize_dashboard_payload_ignores_root_id_version_and_plugin_version() -> (
    None
):
    payload = {
        "dashboard": {
            "uid": "bioetl-runtime",
            "title": "Runtime",
            "id": 42,
            "version": 99,
            "panels": [
                {
                    "id": 1,
                    "title": "Panel",
                    "pluginVersion": "12.2.0",
                    "type": "stat",
                }
            ],
        },
        "meta": {"folderTitle": "BioETL"},
    }

    normalized = inventory._normalize_dashboard_payload(payload)

    assert normalized == {
        "uid": "bioetl-runtime",
        "title": "Runtime",
        "panels": [{"id": 1, "title": "Panel", "type": "stat"}],
    }


def test_compare_deployed_dashboards_ignores_benign_export_noise(
    tmp_path: Path, monkeypatch
) -> None:
    dashboards_dir, docs_dir, contracts_dir, provisioning_path = (
        _write_canonical_test_layout(tmp_path)
    )
    monkeypatch.setattr(inventory, "DASHBOARDS_DIR", dashboards_dir)
    monkeypatch.setattr(inventory, "VARIABLES_GUIDE", docs_dir / "variables-guide.md")
    monkeypatch.setattr(inventory, "MONITORING_INDEX", docs_dir / "monitoring-index.md")
    monkeypatch.setattr(
        inventory, "SELECTOR_CONTRACT", contracts_dir / "selector-contracts.yaml"
    )
    monkeypatch.setattr(
        inventory,
        "DASHBOARD_INVENTORY_CONTRACT",
        contracts_dir / "dashboard-inventory.yaml",
    )
    monkeypatch.setattr(inventory, "PROVISIONING_CONFIG", provisioning_path)

    deployed_dir = tmp_path / "deployed"
    deployed_dir.mkdir()
    deployed_payload = {
        "dashboard": {
            "uid": "bioetl-overview-v2",
            "title": "Overview",
            "style": "dark",
            "timezone": "browser",
            "refresh": "30s",
            "editable": True,
            "graphTooltip": 1,
            "tags": ["bioetl", "overview"],
            "templating": {"list": [{"name": "pipeline"}, {"name": "run_type"}]},
            "links": [],
            "id": 777,
            "version": 123,
            "panels": [
                {
                    "id": 1000,
                    "datasource": {"type": "prometheus", "uid": "prometheus"},
                    "type": "text",
                    "title": "Review Dashboard Navigation",
                    "pluginVersion": "10.4.0",
                    "links": [
                        {
                            "title": "2. Runtime",
                            "url": "/d/bioetl-runtime/bioetl-runtime",
                        },
                        {
                            "title": "4. Provider Health",
                            "url": "/d/bioetl-provider-health-v2/bioetl-provider-health-v2",
                        },
                        {
                            "title": "5. Data Quality",
                            "url": "/d/bioetl-dq-v2/bioetl-dq-v2",
                        },
                        {
                            "title": "0. Control Plane",
                            "url": "/d/bioetl-control-plane-v1/bioetl-control-plane-v1",
                        },
                        {
                            "title": "5. Workflow",
                            "url": "/d/bioetl-workflow-overview/bioetl-workflow-overview",
                        },
                    ],
                    "panels": [],
                }
            ],
        }
    }
    _write_json(deployed_dir / "overview-export.json", deployed_payload)

    inv = inventory._load_inventory()
    errors, per_dashboard = inventory._compare_deployed_dashboards(
        inv, deployed_dir=deployed_dir
    )

    assert errors == []
    assert per_dashboard == {}


def test_build_health_summary_marks_noncanonical_root_config(
    tmp_path: Path, monkeypatch
) -> None:
    dashboards_dir, docs_dir, contracts_dir, provisioning_path = (
        _write_canonical_test_layout(tmp_path)
    )
    monkeypatch.setattr(inventory, "DASHBOARDS_DIR", dashboards_dir)
    monkeypatch.setattr(inventory, "VARIABLES_GUIDE", docs_dir / "variables-guide.md")
    monkeypatch.setattr(inventory, "MONITORING_INDEX", docs_dir / "monitoring-index.md")
    monkeypatch.setattr(
        inventory, "SELECTOR_CONTRACT", contracts_dir / "selector-contracts.yaml"
    )
    monkeypatch.setattr(
        inventory,
        "DASHBOARD_INVENTORY_CONTRACT",
        contracts_dir / "dashboard-inventory.yaml",
    )
    monkeypatch.setattr(inventory, "PROVISIONING_CONFIG", provisioning_path)

    dashboard_path = dashboards_dir / "bioetl-overview-v2.json"
    payload = json.loads(dashboard_path.read_text(encoding="utf-8"))
    payload["style"] = "light"
    dashboard_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    inv = inventory._load_inventory()
    parity_errors, parity_by_dashboard = inventory._check_parity(inv)
    provisioning_errors, provisioning_metadata = (
        inventory._check_provisioning_contract()
    )
    summary = inventory._build_health_summary(
        inv,
        parity_issues=parity_by_dashboard,
        provisioning_issues=provisioning_errors,
        provisioning_metadata=provisioning_metadata,
    )

    assert parity_errors == []
    assert summary["overall_status"] == "degraded"
    dashboard_summary = summary["dashboards"][0]
    assert dashboard_summary["status"] == "degraded"
    assert "non-canonical style='light'" in dashboard_summary["issues"]


def test_scripts_engineering_qa_router_exposes_report_dashboard_inventory_command() -> (
    None
):
    spec = qa_router.COMMAND_SPECS["report-dashboard-inventory"]
    assert spec.runner == "module"
    assert spec.target == "scripts.engineering.qa.report_dashboard_inventory"


def test_check_parity_detects_dashboard_inventory_key_panel_drift(
    tmp_path: Path, monkeypatch
) -> None:
    dashboards_dir, docs_dir, contracts_dir, provisioning_path = (
        _write_canonical_test_layout(tmp_path)
    )
    monkeypatch.setattr(inventory, "DASHBOARDS_DIR", dashboards_dir)
    monkeypatch.setattr(inventory, "VARIABLES_GUIDE", docs_dir / "variables-guide.md")
    monkeypatch.setattr(inventory, "MONITORING_INDEX", docs_dir / "monitoring-index.md")
    monkeypatch.setattr(
        inventory, "SELECTOR_CONTRACT", contracts_dir / "selector-contracts.yaml"
    )
    monkeypatch.setattr(
        inventory,
        "DASHBOARD_INVENTORY_CONTRACT",
        contracts_dir / "dashboard-inventory.yaml",
    )
    monkeypatch.setattr(inventory, "PROVISIONING_CONFIG", provisioning_path)

    dashboard_inventory = yaml.safe_load(
        (contracts_dir / "dashboard-inventory.yaml").read_text(encoding="utf-8")
    )
    dashboard_inventory["dashboards"][0]["key_panels"][0]["type"] = "stat"
    (contracts_dir / "dashboard-inventory.yaml").write_text(
        yaml.safe_dump(dashboard_inventory, sort_keys=False), encoding="utf-8"
    )

    errors, per_dashboard = inventory._check_parity(inventory._load_inventory())

    assert any(
        "dashboard-inventory: bioetl-overview-v2 key_panel id=1000 type mismatch"
        in error
        for error in errors
    )
    assert "bioetl-overview-v2" in per_dashboard


def test_check_parity_detects_dashboard_inventory_datasource_drift(
    tmp_path: Path, monkeypatch
) -> None:
    dashboards_dir, docs_dir, contracts_dir, provisioning_path = (
        _write_canonical_test_layout(tmp_path)
    )
    monkeypatch.setattr(inventory, "DASHBOARDS_DIR", dashboards_dir)
    monkeypatch.setattr(inventory, "VARIABLES_GUIDE", docs_dir / "variables-guide.md")
    monkeypatch.setattr(inventory, "MONITORING_INDEX", docs_dir / "monitoring-index.md")
    monkeypatch.setattr(
        inventory, "SELECTOR_CONTRACT", contracts_dir / "selector-contracts.yaml"
    )
    monkeypatch.setattr(
        inventory,
        "DASHBOARD_INVENTORY_CONTRACT",
        contracts_dir / "dashboard-inventory.yaml",
    )
    monkeypatch.setattr(inventory, "PROVISIONING_CONFIG", provisioning_path)

    dashboard_inventory = yaml.safe_load(
        (contracts_dir / "dashboard-inventory.yaml").read_text(encoding="utf-8")
    )
    dashboard_inventory["dashboards"][0]["data_sources"] = ["Loki"]
    (contracts_dir / "dashboard-inventory.yaml").write_text(
        yaml.safe_dump(dashboard_inventory, sort_keys=False), encoding="utf-8"
    )

    errors, per_dashboard = inventory._check_parity(inventory._load_inventory())

    assert any(
        "dashboard-inventory: data_sources mismatch for bioetl-overview-v2" in error
        for error in errors
    )
    assert "bioetl-overview-v2" in per_dashboard


def test_qa_cli_report_dashboard_inventory_help_mentions_health_and_deployed_dir() -> (
    None
):
    result = run_main_in_process(inventory.main, "--help")

    assert result.returncode == 0
    assert "--health-summary" in result.stdout
    assert "--deployed-dir" in result.stdout


def test_sync_contract_preserves_reviewed_fields_and_is_idempotent(
    tmp_path, monkeypatch
):
    path = tmp_path / "inventory.yaml"
    reviewed = {
        "uid": "sample",
        "owner": "team",
        "owner_route": "runbook.md",
        "key_panels": [{"id": 1, "title": "Reviewed"}],
        "panel_count": 1,
    }
    path.write_text(
        yaml.safe_dump({"dashboards": [reviewed]}, sort_keys=False), encoding="utf-8"
    )
    monkeypatch.setattr(inventory, "DASHBOARD_INVENTORY_CONTRACT", path)
    inventory.sync_inventory_panel_counts([{"uid": "sample", "panel_count": 3}])
    refreshed = yaml.safe_load(path.read_text())["dashboards"][0]
    assert refreshed == {**reviewed, "panel_count": 3}
    before = path.read_bytes()
    inventory.sync_inventory_panel_counts([{"uid": "sample", "panel_count": 3}])
    assert path.read_bytes() == before


@pytest.mark.parametrize("shadow_contract", [False, True])
def test_sync_contract_uses_repository_path_outside_repo(
    tmp_path, monkeypatch, shadow_contract
):
    repo_root = tmp_path / "repo"
    foreign_cwd = tmp_path / "foreign"
    relative = Path("docs/03-guides/dashboards/contracts/dashboard-inventory.yaml")
    target = repo_root / relative
    target.parent.mkdir(parents=True)
    target.write_text(
        "# Reviewed contract\ndashboards:\n"
        "  - uid: sample\n    owner: team\n    panel_count: 1\n",
        encoding="utf-8",
    )
    foreign_cwd.mkdir()
    shadow = foreign_cwd / relative
    if shadow_contract:
        shadow.parent.mkdir(parents=True)
        shadow.write_text(
            "dashboards:\n  - uid: foreign\n    panel_count: 7\n",
            encoding="utf-8",
        )
    monkeypatch.setattr(repo_paths, "REPO_ROOT", repo_root)
    monkeypatch.chdir(foreign_cwd)
    module = runpy.run_path(inventory.__file__)

    module["sync_inventory_panel_counts"]([{"uid": "sample", "panel_count": 3}])

    assert target.read_text(encoding="utf-8") == (
        "# Reviewed contract\ndashboards:\n"
        "  - uid: sample\n    owner: team\n    panel_count: 3\n"
    )
    if shadow_contract:
        assert yaml.safe_load(shadow.read_text(encoding="utf-8")) == {
            "dashboards": [{"uid": "foreign", "panel_count": 7}]
        }
    else:
        assert not shadow.exists()


@pytest.mark.parametrize(
    "actual",
    [
        [],
        [{"uid": "foreign", "panel_count": 3}],
        [{"uid": "sample", "panel_count": 2}, {"uid": "sample", "panel_count": 3}],
    ],
)
def test_sync_contract_rejects_roster_drift_without_writing(
    tmp_path, monkeypatch, actual
):
    path = tmp_path / "inventory.yaml"
    path.write_text(
        yaml.safe_dump({"dashboards": [{"uid": "sample", "panel_count": 1}]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(inventory, "DASHBOARD_INVENTORY_CONTRACT", path)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="UID roster"):
        inventory.sync_inventory_panel_counts(actual)
    assert path.read_bytes() == before


def test_sync_contract_rejects_non_numeric_panel_count(tmp_path, monkeypatch):
    path = tmp_path / "inventory.yaml"
    path.write_text(
        yaml.safe_dump({"dashboards": [{"uid": "sample", "panel_count": 1}]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(inventory, "DASHBOARD_INVENTORY_CONTRACT", path)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="panel_count"):
        inventory.sync_inventory_panel_counts(
            [{"uid": "sample", "panel_count": "../etc/passwd"}]
        )
    assert path.read_bytes() == before
    assert not path.with_name(path.name + ".tmp").exists()


def test_ops_http_uid_uses_reviewed_datasource_name():
    assert (
        inventory._normalize_datasource_ref(
            {"uid": "bioetl-ops-http", "type": "yesoreyeram-infinity-datasource"}
        )
        == "BioETL Ops HTTP"
    )


def test_inventory_counts_contextual_dashboard_destinations() -> None:
    payload = {
        "panels": [
            {
                "id": 9002,
                "fieldConfig": {
                    "defaults": {
                        "links": [
                            {
                                "url": "/d/bioetl-dq-v2/4-data-quality?var-run_id=selected"
                            }
                        ]
                    }
                },
            }
        ]
    }
    assert inventory._extract_link_uids(payload) == ["bioetl-dq-v2"]


def _write_all_profiles_layout(tmp_path: Path) -> Path:
    """Minimal multi-profile tree with one service JSON for F-13 checks."""
    canonical = tmp_path / "grafana" / "dashboards"
    adaptive = tmp_path / "grafana" / "dashboards-adaptive"
    prometheus_only = tmp_path / "grafana" / "dashboards-prometheus-only"
    service = tmp_path / "grafana" / "service-dashboards"
    provisioning = tmp_path / "grafana" / "provisioning" / "dashboards"
    contracts = tmp_path / "docs" / "03-guides" / "dashboards" / "contracts"
    for directory in (
        canonical,
        adaptive,
        prometheus_only,
        service,
        provisioning,
        contracts,
    ):
        directory.mkdir(parents=True, exist_ok=True)

    shipped = {
        "uid": "bioetl-overview-v2",
        "title": "Overview",
        "panels": [{"id": 1, "type": "text", "title": "Nav"}],
    }
    _write_json(canonical / "bioetl-overview-v2.json", shipped)
    _write_json(adaptive / "bioetl-overview-v2.json", shipped)
    _write_json(adaptive / "profile.json", {"profile": "adaptive-table-v1"})
    _write_json(
        prometheus_only / "bioetl-overview-v2.json",
        {**shipped, "title": "Overview (prometheus_only)"},
    )
    _write_json(
        service / "prometheus-stats.json",
        {
            "uid": "rpfmFFz7z",
            "title": "Prometheus Stats (legacy)",
            "panels": [{"id": 1, "type": "graph", "title": "Uptime"}],
        },
    )
    provisioning_payload = {
        "apiVersion": 1,
        "providers": [
            {
                "name": "BioETL",
                "folderUid": "bioetl",
                "type": "file",
                "allowUiUpdates": False,
                "updateIntervalSeconds": 30,
                "options": {
                    "path": "/var/lib/grafana/dashboards/bioetl-overview-v2.json"
                },
            }
        ],
    }
    (provisioning / "bioetl.yaml").write_text(
        yaml.safe_dump(provisioning_payload, sort_keys=False), encoding="utf-8"
    )
    inventory_contract = {
        "dashboards": [
            {
                "uid": "bioetl-overview-v2",
                "title": "Overview",
                "panel_count": 1,
                "data_sources": [],
                "key_panels": [],
                "selector_variables": [],
            }
        ],
        "file_inventory": [
            {
                "path": "grafana/service-dashboards/prometheus-stats.json",
                "profile": "service",
                "uid": "rpfmFFz7z",
                "status": "not_provisioned",
                "rationale": "Reference-only sample; outside BioETL provisioning.",
            }
        ],
    }
    (contracts / "dashboard-inventory.yaml").write_text(
        yaml.safe_dump(inventory_contract, sort_keys=False), encoding="utf-8"
    )
    return contracts / "dashboard-inventory.yaml"


def _patch_all_profile_roots(tmp_path: Path, monkeypatch, contract_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        inventory,
        "DASHBOARDS_DIR",
        Path("grafana/dashboards"),
    )
    monkeypatch.setattr(
        inventory,
        "PROFILE_ROOTS",
        {
            "canonical": Path("grafana/dashboards"),
            "adaptive": Path("grafana/dashboards-adaptive"),
            "prometheus_only": Path("grafana/dashboards-prometheus-only"),
            "service": Path("grafana/service-dashboards"),
        },
    )
    monkeypatch.setattr(inventory, "PROVISIONING_ROOT", Path("grafana/provisioning"))
    monkeypatch.setattr(
        inventory,
        "PROVISIONING_CONFIG",
        Path("grafana/provisioning/dashboards/bioetl.yaml"),
    )
    monkeypatch.setattr(inventory, "DASHBOARD_INVENTORY_CONTRACT", contract_path)


def test_all_profiles_inventory_keys_path_and_profile(
    tmp_path: Path, monkeypatch
) -> None:
    contract_path = _write_all_profiles_layout(tmp_path)
    _patch_all_profile_roots(tmp_path, monkeypatch, contract_path)

    rows, file_entries, errors = inventory._load_all_profile_inventory()

    assert errors == []
    assert (
        "grafana/service-dashboards/prometheus-stats.json",
        "service",
    ) in file_entries
    by_key = {(row["path"], row["profile"]): row for row in rows}
    assert (
        by_key[("grafana/dashboards/bioetl-overview-v2.json", "canonical")]["status"]
        == "provisioned"
    )
    assert (
        by_key[("grafana/dashboards-adaptive/bioetl-overview-v2.json", "adaptive")][
            "status"
        ]
        == "provisioned"
    )
    service_row = by_key[
        ("grafana/service-dashboards/prometheus-stats.json", "service")
    ]
    assert service_row["status"] == "not_provisioned"
    assert service_row["uid"] == "rpfmFFz7z"
    assert "profile.json" not in {Path(row["path"]).name for row in rows}


def test_all_profiles_check_passes_for_declared_not_provisioned(
    tmp_path: Path, monkeypatch
) -> None:
    contract_path = _write_all_profiles_layout(tmp_path)
    _patch_all_profile_roots(tmp_path, monkeypatch, contract_path)

    rows, file_entries, load_errors = inventory._load_all_profile_inventory()
    errors = inventory._check_file_inventory_delivery(
        rows, file_entries=file_entries, load_errors=load_errors
    )

    assert errors == []


def test_all_profiles_check_fails_when_service_entry_missing(
    tmp_path: Path, monkeypatch
) -> None:
    contract_path = _write_all_profiles_layout(tmp_path)
    payload = yaml.safe_load(contract_path.read_text(encoding="utf-8"))
    payload["file_inventory"] = []
    contract_path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    _patch_all_profile_roots(tmp_path, monkeypatch, contract_path)

    rows, file_entries, load_errors = inventory._load_all_profile_inventory()
    errors = inventory._check_file_inventory_delivery(
        rows, file_entries=file_entries, load_errors=load_errors
    )

    assert any(
        "missing file_inventory entry for grafana/service-dashboards/prometheus-stats.json+service"
        in error
        for error in errors
    )


def test_all_profiles_check_fails_when_not_provisioned_lacks_rationale(
    tmp_path: Path, monkeypatch
) -> None:
    contract_path = _write_all_profiles_layout(tmp_path)
    payload = yaml.safe_load(contract_path.read_text(encoding="utf-8"))
    payload["file_inventory"][0].pop("rationale")
    contract_path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    _patch_all_profile_roots(tmp_path, monkeypatch, contract_path)

    rows, file_entries, load_errors = inventory._load_all_profile_inventory()
    errors = inventory._check_file_inventory_delivery(
        rows, file_entries=file_entries, load_errors=load_errors
    )

    assert any("requires rationale" in error for error in errors)


def test_all_profiles_check_rejects_not_provisioned_for_canonical_profile(
    tmp_path: Path, monkeypatch
) -> None:
    contract_path = _write_all_profiles_layout(tmp_path)
    payload = yaml.safe_load(contract_path.read_text(encoding="utf-8"))
    payload["file_inventory"].append(
        {
            "path": "grafana/dashboards/bioetl-overview-v2.json",
            "profile": "canonical",
            "uid": "bioetl-overview-v2",
            "status": "not_provisioned",
            "rationale": "incorrect disposition for a shipped board",
        }
    )
    contract_path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    _patch_all_profile_roots(tmp_path, monkeypatch, contract_path)

    rows, file_entries, load_errors = inventory._load_all_profile_inventory()
    errors = inventory._check_file_inventory_delivery(
        rows, file_entries=file_entries, load_errors=load_errors
    )

    assert any(
        "status=not_provisioned is invalid for profile canonical" in error
        for error in errors
    )
    assert any(
        "referenced by Grafana dashboard provisioning" in error for error in errors
    )


def test_provider_directory_path_expands_to_dashboard_basenames(
    tmp_path: Path, monkeypatch
) -> None:
    contract_path = _write_all_profiles_layout(tmp_path)
    _patch_all_profile_roots(tmp_path, monkeypatch, contract_path)

    names = inventory._dashboard_basenames_from_provider_path(
        "/var/lib/grafana/service-dashboards"
    )

    assert names == {"prometheus-stats.json"}


def test_all_profiles_check_detects_not_provisioned_via_directory_provider(
    tmp_path: Path, monkeypatch
) -> None:
    """Directory provider paths must expand so not_provisioned cannot hide."""
    contract_path = _write_all_profiles_layout(tmp_path)
    provisioning_path = (
        tmp_path / "grafana" / "provisioning" / "dashboards" / "bioetl.yaml"
    )
    provisioning_payload = {
        "apiVersion": 1,
        "providers": [
            {
                "name": "BioETL",
                "folderUid": "bioetl",
                "type": "file",
                "allowUiUpdates": False,
                "updateIntervalSeconds": 30,
                "options": {
                    "path": "/var/lib/grafana/dashboards/bioetl-overview-v2.json"
                },
            },
            {
                "name": "ServiceDashboards",
                "folderUid": "bioetl",
                "type": "file",
                "allowUiUpdates": False,
                "updateIntervalSeconds": 30,
                "options": {"path": "/var/lib/grafana/service-dashboards"},
            },
        ],
    }
    provisioning_path.write_text(
        yaml.safe_dump(provisioning_payload, sort_keys=False), encoding="utf-8"
    )
    _patch_all_profile_roots(tmp_path, monkeypatch, contract_path)

    rows, file_entries, load_errors = inventory._load_all_profile_inventory()
    errors = inventory._check_file_inventory_delivery(
        rows, file_entries=file_entries, load_errors=load_errors
    )

    assert any(
        "grafana/service-dashboards/prometheus-stats.json+service "
        "status=not_provisioned but basename 'prometheus-stats.json' "
        "is referenced by Grafana dashboard provisioning" in error
        for error in errors
    )


def test_canonical_json_shape_omits_profile_fields_without_all_profiles(
    tmp_path: Path, monkeypatch
) -> None:
    dashboards_dir, docs_dir, contracts_dir, provisioning_path = (
        _write_canonical_test_layout(tmp_path)
    )
    monkeypatch.setattr(inventory, "DASHBOARDS_DIR", dashboards_dir)
    monkeypatch.setattr(inventory, "VARIABLES_GUIDE", docs_dir / "variables-guide.md")
    monkeypatch.setattr(inventory, "MONITORING_INDEX", docs_dir / "monitoring-index.md")
    monkeypatch.setattr(
        inventory, "SELECTOR_CONTRACT", contracts_dir / "selector-contracts.yaml"
    )
    monkeypatch.setattr(
        inventory,
        "DASHBOARD_INVENTORY_CONTRACT",
        contracts_dir / "dashboard-inventory.yaml",
    )
    monkeypatch.setattr(inventory, "PROVISIONING_CONFIG", provisioning_path)

    result = run_main_in_process(inventory.main, "--json")

    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert isinstance(payload, list)
    assert payload
    assert "profile" not in payload[0]
    assert "path" not in payload[0]
    assert "file" in payload[0]
    assert "uid" in payload[0]


def test_qa_cli_report_dashboard_inventory_help_mentions_all_profiles() -> None:
    result = run_main_in_process(inventory.main, "--help")

    assert result.returncode == 0
    assert "--all-profiles" in result.stdout

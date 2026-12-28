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
"""Fail-closed contracts for Grafana dashboard file provisioning."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.ops.observability.grafana.repair_prometheus_stats_dashboard import (
    configure_provisioned_scrapes,
)

pytestmark = pytest.mark.integration

_PROVISIONING_DIR = Path("grafana/provisioning/dashboards")
_CANONICAL_PROVIDER_FILE = _PROVISIONING_DIR / "bioetl.yaml"
_REMOVED_DUPLICATE_PROVIDER_FILE = _PROVISIONING_DIR / "dashboards.yml"
_PROMETHEUS_ONLY_PROVISIONING_FILE = Path(
    "grafana/provisioning/dashboards-prometheus-only/bioetl.yaml"
)
_DASHBOARD_DIR = Path("grafana/dashboards")
_PROMETHEUS_ONLY_DASHBOARD_DIR = Path("grafana/dashboards-prometheus-only")


def _provider_paths(payload: object) -> list[str]:
    assert isinstance(payload, dict), "dashboard provisioning file must be a mapping"
    providers = payload.get("providers")
    assert isinstance(providers, list), "providers must be a list"
    paths: list[str] = []
    for entry in providers:
        assert isinstance(entry, dict), "each provider entry must be a mapping"
        options = entry.get("options")
        assert isinstance(options, dict), "provider options must be a mapping"
        path = options.get("path")
        assert isinstance(path, str) and path, "provider options.path must be a string"
        paths.append(path)
    return paths


@pytest.mark.parametrize(
    "profile", ["dashboards", "dashboards-adaptive", "dashboards-prometheus-only"]
)
def test_each_dashboard_has_one_provider_and_preserves_folder_access(
    profile: str,
) -> None:
    """Providers have disjoint files; only Run Explorer stays in BioETL."""
    directory = Path("grafana/provisioning") / profile
    files = sorted(directory.glob("*.y*ml"))
    assert files == [directory / "bioetl.yaml"]
    providers = yaml.safe_load(files[0].read_text(encoding="utf-8"))["providers"]
    models = Path("grafana") / profile
    portfolio = tuple(models.glob("bioetl-*.json"))
    assert len(portfolio) == 5
    service_models = tuple((models / "service").glob("*.json"))
    expected_services = (
        set()
        if profile == "dashboards-prometheus-only"
        else {"grafana-metrics.json", "prometheus-2-0-stats.json"}
    )
    assert {path.name for path in service_models} == expected_services
    expected = {
        f"/var/lib/grafana/{profile}/{path.relative_to(models).as_posix()}"
        for path in (*portfolio, *service_models)
    }
    paths = _provider_paths({"providers": providers})
    assert len(paths) == len(set(paths)) == len(expected)
    assert set(paths) == expected
    assert len({p["name"] for p in providers}) == len(expected)
    assert providers[0]["name"] == "BioETL"
    for provider in providers:
        path = provider["options"]["path"]
        assert path.startswith(f"/var/lib/grafana/{profile}/")
        explorer = path.endswith("/bioetl-run-explorer-v1.json")
        assert provider["folderUid"] == ("bioetl" if explorer else "bioetl-details")
        assert provider["folder"] == ("BioETL" if explorer else "Details")
        assert provider["type"] == "file"
        assert provider["updateIntervalSeconds"] == 30
        assert provider["allowUiUpdates"] is False
        assert provider["disableDeletion"] is True


def _walk_objects(value: object) -> list[dict[str, Any]]:
    objects: list[dict[str, Any]] = []
    if isinstance(value, dict):
        objects.append(value)
        for nested in value.values():
            objects.extend(_walk_objects(nested))
    elif isinstance(value, list):
        for nested in value:
            objects.extend(_walk_objects(nested))
    return objects


def test_prometheus_only_profile_preserves_uids_without_query_targets() -> None:
    full_dashboards = {
        path.name: json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(_DASHBOARD_DIR.glob("*.json"))
    }
    fallback_dashboards = {
        path.name: json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(_PROMETHEUS_ONLY_DASHBOARD_DIR.glob("*.json"))
    }

    assert fallback_dashboards.keys() == full_dashboards.keys()
    assert len(fallback_dashboards) == 5
    unavailable = {
        "bioetl-run-explorer-v1": "recent run catalog",
        "bioetl-control-plane-v1": "Replay checks",
        "bioetl-overview-v2": "Run identity",
        "bioetl-dq-v2": "processed record counts",
        "bioetl-incident-v1": "Incident signals",
    }
    for name, fallback in fallback_dashboards.items():
        full = full_dashboards[name]
        assert fallback["uid"] == full["uid"]
        assert fallback["title"] == full["title"]
        assert fallback["tags"] == [
            "bioetl",
            "prometheus-only",
            "full-profile-unavailable",
        ]
        assert len(fallback["panels"]) == 1
        panel = fallback["panels"][0]
        assert panel["type"] == "text"
        content = panel["options"]["content"]
        assert unavailable[full["uid"]] in content
        assert "does not report a healthy state" in content
        assert "Full dashboard profile unavailable" in content
        assert "dashboard_reason" in content
        assert "dashboard_profile=full" in content
        assert "No retention, replay, identity, or run verdict" in content
        for item in _walk_objects(fallback):
            assert "datasource" not in item
            assert not item.get("targets")

    import re

    provisioned_uids = {d["uid"] for d in fallback_dashboards.values()}
    for name, fallback in fallback_dashboards.items():
        for link in fallback.get("links", []):
            url = str(link.get("url", ""))
            match = re.match(r"^/d/([^/?#]+)", url)
            assert match is not None, f"{name}: unexpected link url {url!r}"
            assert match.group(1) in provisioned_uids, (
                f"{name}: link targets unprovisioned UID {match.group(1)!r}"
            )
        content = fallback["panels"][0]["options"]["content"]
        for uid in re.findall(r"/d/([^/?#)\s]+)", content):
            assert uid in provisioned_uids, (
                f"{name}: markdown link targets unprovisioned UID {uid!r}"
            )


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-prometheus-only"])
def test_grafana_home_opens_the_provisioned_run_explorer(profile: str) -> None:
    """Home is №1 Run Explorer via GF_USERS_HOME_PAGE (GD-39 / #14108)."""
    compose_file = Path("docker-compose.monitoring.yml")
    compose = yaml.safe_load(compose_file.read_text(encoding="utf-8"))
    environment = compose["services"]["grafana"]["environment"]
    dashboard_file = Path("grafana") / profile / "bioetl-run-explorer-v1.json"
    dashboard = json.loads(dashboard_file.read_text(encoding="utf-8"))
    assert dashboard["uid"] == "bioetl-run-explorer-v1"
    assert f"GF_USERS_HOME_PAGE=/d/{dashboard['uid']}" in environment
    assert "GF_USERS_HOME_PAGE=/d/bioetl-incident-v1" not in environment

    provider_file = Path("grafana/provisioning") / profile / "bioetl.yaml"
    providers = yaml.safe_load(provider_file.read_text(encoding="utf-8"))
    assert f"/var/lib/grafana/{profile}/{dashboard_file.name}" in _provider_paths(
        providers
    )


@pytest.mark.parametrize(
    ("filename", "uid", "refresh"),
    [
        ("grafana-metrics.json", "isFoa0z7k", ""),
        ("prometheus-2-0-stats.json", "UDdpyzz7z", "1m"),
    ],
)
def test_provisioned_service_models_match_across_full_profiles(
    filename: str, uid: str, refresh: str
) -> None:
    source = Path("grafana/dashboards/service") / filename
    adaptive = Path("grafana/dashboards-adaptive/service") / filename
    model = json.loads(source.read_bytes())

    assert model["uid"] == uid
    assert model["timezone"] == "browser"
    assert model["refresh"] == refresh
    assert json.loads(adaptive.read_bytes()) == model


def test_grafana_http_diagnostics_precede_inventory() -> None:
    model = json.loads(
        Path("grafana/dashboards/service/grafana-metrics.json").read_bytes()
    )
    panels = {panel["id"]: panel for panel in model["panels"]}
    inventory = panels[42]
    assert inventory["collapsed"] is True
    assert {panel["id"] for panel in inventory["panels"]} == {8, 9, 10, 17}
    assert not {8, 9, 10, 17}.intersection(panels)
    targets = panels[4]
    assert targets["gridPos"]["y"] == 0
    assert targets["targets"][0]["legendFormat"] == "{{instance}}"
    assert targets["targets"][0]["expr"] == 'up{job="grafana"}'
    mapping = targets["fieldConfig"]["defaults"]["mappings"][0]["options"]
    assert [mapping[key]["text"] for key in ("0", "1")] == ["DOWN", "UP"]
    assert panels[11]["title"] == "Monitor Requests by Channel"
    channels = panels[11]["targets"]
    assert [t["legendFormat"] for t in channels] == ["api", "proxy", "web"]
    assert all("irate(" in t["expr"] for t in channels)
    for panel_id in (15, 11, 12):
        assert panels[panel_id]["gridPos"]["y"] < inventory["gridPos"]["y"]
    assert panels[15]["gridPos"]["y"] == panels[40]["gridPos"]["h"]
    assert panels[11]["fieldConfig"]["defaults"]["unit"] == "suffix: req/s"
    assert all("${__url_time_range}" in link["url"] for link in panels[40]["links"])


def test_prometheus_scrape_health_keeps_inventory_and_observed_availability_separate() -> (
    None
):
    model = json.loads(
        Path("grafana/dashboards/service/prometheus-2-0-stats.json").read_bytes()
    )
    panels = {panel["id"]: panel for panel in model["panels"]}
    health, timeout, inventory = (panels[panel_id] for panel_id in (40, 14, 41))
    assert health["gridPos"]["y"] == timeout["gridPos"]["y"] == 0
    assert inventory["gridPos"]["x"] == health["gridPos"]["x"]
    for panel_id, metric in (
        (29, "prometheus_tsdb_head_active_appenders"),
        (42, "process_open_fds"),
    ):
        resource = panels[panel_id]
        (query,) = resource["targets"]
        assert query["expr"] == f'sum({metric}{{job="prometheus"}})'
        assert resource["gridPos"]["y"] == health["gridPos"]["h"]
        assert inventory["gridPos"]["y"] == (
            resource["gridPos"]["y"] + resource["gridPos"]["h"]
        )
    source = {query["refId"]: query for query in health["targets"]}
    assert "prometheus_target_scrape_pool_targets" in source["B"]["expr"]
    assert source["E"]["expr"] == "sum by (job) (up)"
    assert source["B"]["instant"] is source["E"]["instant"] is True
    transform = next(
        item for item in health["transformations"] if item["id"] == "organize"
    )
    headings = transform["options"]["renameByName"]
    assert headings["Value #B"] == "Targets"
    assert headings["Value #E"] == "Up"
    assert "viewPanel=41&${__url_time_range}" in health["links"][0]["url"]
    assert "viewPanel=40&${__url_time_range}" in inventory["links"][0]["url"]
    assert timeout["fieldConfig"]["defaults"]["unit"] == "suffix: s"
    assert panels[3]["fieldConfig"]["defaults"]["unit"] == "suffix: samples/s"
    assert panels[38]["fieldConfig"]["defaults"]["unit"] == "s"


def test_grafana_active_alerts_preserve_gauge_and_replica_identity() -> None:
    """Keep stable levels, replica labels and gaps intact through rendering."""
    source = Path("grafana/dashboards/service/grafana-metrics.json")
    model = json.loads(source.read_bytes())
    panel = next(item for item in model["panels"] if item["id"] == 6)
    (target,) = panel["targets"]
    assert target["expr"] == 'grafana_alerting_active_alerts{job="grafana"}'
    assert target["legendFormat"] == "{{instance}}"
    assert not panel.get("transformations")
    defaults = panel["fieldConfig"]["defaults"]
    assert defaults["custom"]["stacking"]["mode"] == "none"
    assert defaults["custom"]["spanNulls"] is False
    assert defaults["noValue"] == "UNKNOWN"


def test_grafana_runtime_axes_preserve_query_resolution() -> None:
    source = Path("grafana/dashboards/service/grafana-metrics.json")
    panel = next(p for p in json.loads(source.read_bytes())["panels"] if p["id"] == 7)
    count, memory = panel["targets"]
    assert count["expr"] == 'sum(go_goroutines{job="grafana"})'
    assert memory["expr"] == 'sum(process_resident_memory_bytes{job="grafana"})'
    for target in (count, memory):
        assert target["intervalFactor"] == 4
        assert target["step"] == 8
    config = panel["fieldConfig"]
    assert config["defaults"]["unit"] == "short"
    assert config["defaults"]["custom"]["axisPlacement"] == "left"
    assert config["defaults"]["custom"]["axisLabel"] == "Goroutines (count)"
    (override,) = config["overrides"]
    assert override["matcher"] == {"id": "byName", "options": memory["legendFormat"]}
    props = {item["id"]: item["value"] for item in override["properties"]}
    assert props["unit"] == "decbytes"
    assert props["custom.axisPlacement"] == "right"
    assert props["custom.axisLabel"] == "Resident memory (bytes)"
    assert props["custom.lineStyle"]["fill"] == "dash"


def test_grafana_health_separates_manual_refresh_from_http_window() -> None:
    source = Path("grafana/dashboards/service/grafana-metrics.json")
    model = json.loads(source.read_bytes())
    health = next(panel for panel in model["panels"] if panel["id"] == 40)
    assert model["refresh"] == ""
    assert health["title"].startswith("Manual refresh")
    assert "HTTP window 5m" in health["title"]
    instances, requests, errors = health["targets"]
    assert "[5m]" not in instances["expr"]
    for target in (requests, errors):
        assert "[5m]" in target["expr"]
        assert target["instant"] is True
        assert target["range"] is False


@pytest.mark.parametrize("directory", ["dashboards", "dashboards-adaptive"])
def test_grafana_http_5xx_uses_percent_unit_not_fraction(directory: str) -> None:
    """Panel 40/C is 0..100 with unit percent; empty traffic maps to N/A (#14602)."""
    path = Path("grafana", directory, "service", "grafana-metrics.json")
    health = next(p for p in json.loads(path.read_bytes())["panels"] if p["id"] == 40)
    errors = next(target for target in health["targets"] if target["refId"] == "C")
    assert errors["legendFormat"] == "HTTP 5xx"
    assert errors["expr"].startswith("(100 *")
    assert "or vector(NaN)" in errors["expr"]
    overrides = {
        item["matcher"]["options"]: {
            prop["id"]: prop["value"] for prop in item["properties"]
        }
        for item in health["fieldConfig"]["overrides"]
    }
    assert overrides["HTTP 5xx"]["unit"] == "percent"
    assert overrides["HTTP 5xx"]["unit"] != "percentunit"
    assert "count_over_time" in errors["expr"]
    assert "unless on()" in errors["expr"]
    assert "vector(-1)" in errors["expr"]
    assert overrides["HTTP 5xx"]["mappings"][0]["options"]["-1"]["text"] == "INCOMPLETE"
    defaults = health["fieldConfig"]["defaults"]
    assert defaults["noValue"] == "No telemetry"
    nan = next(
        mapping
        for mapping in defaults["mappings"]
        if mapping.get("type") == "special"
        and mapping.get("options", {}).get("match") == "nan"
    )
    assert nan["options"]["result"]["text"] == "N/A"


@pytest.mark.parametrize("directory", ["dashboards", "dashboards-adaptive"])
def test_grafana_prometheus_alert_states_follow_acceptance_vectors(
    directory: str,
) -> None:
    path = Path("grafana", directory, "service", "grafana-metrics.json")
    panel = next(p for p in json.loads(path.read_bytes())["panels"] if p["id"] == 18)
    targets = {target["refId"]: target for target in panel["targets"]}
    assert set(targets) == {"A", "B"}
    firing, pending = targets["A"], targets["B"]
    assert firing["expr"] == 'sum(ALERTS{alertstate="firing"})'
    assert pending["expr"] == 'sum(ALERTS{alertstate="pending"})'
    assert [firing["legendFormat"], pending["legendFormat"]] == ["FIRING", "PENDING"]
    assert panel["options"]["tooltip"]["mode"] == "multi"
    config = panel["fieldConfig"]
    assert config["defaults"]["custom"]["spanNulls"] is False
    assert config["defaults"]["custom"]["stacking"]["mode"] == "none"
    assert config["defaults"]["noValue"] == "UNKNOWN"
    overrides = {
        override["matcher"]["options"]: {
            prop["id"]: prop["value"] for prop in override["properties"]
        }
        for override in config["overrides"]
        if override["matcher"]["id"] == "byName"
    }
    assert set(overrides) == {firing["legendFormat"], pending["legendFormat"]}
    assert "custom.lineStyle" not in overrides["FIRING"]
    assert overrides["PENDING"]["custom.lineStyle"]["fill"] == "dash"

    cases = yaml.safe_load(
        Path(
            "grafana/prometheus-rules/tests/grafana_runtime_acceptance.test.yml"
        ).read_bytes()
    )["tests"]
    vectors = next(
        case["promql_expr_test"]
        for case in cases
        if case["name"] == "service-panel-18-firing-and-pending"
    )
    assert [test["expr"] for test in vectors] == [firing["expr"], pending["expr"]] * 2
    assert [test["exp_samples"] for test in vectors] == [
        [{"labels": "{}", "value": 2}],
        [{"labels": "{}", "value": 1}],
        [],
        [],
    ]


@pytest.mark.parametrize("folder", ["dashboards", "dashboards-adaptive"])
def test_provisioned_timeout_never_embeds_a_verified_reload(folder: str) -> None:
    path = Path("grafana") / folder / "service/prometheus-2-0-stats.json"
    model = json.loads(path.read_bytes())
    regenerated = deepcopy(model)
    configure_provisioned_scrapes(regenerated)
    assert regenerated == model
    queries = {
        (panel["id"], query["refId"]): query["expr"]
        for panel in model["panels"]
        for query in panel.get("targets", [])
    }
    assert "scrape_timeout_seconds" in queries[40, "D"]
    assert "scrape_duration_seconds" in queries[14, "A"]
    assert all(
        "prometheus_config_last_reload" not in query for query in queries.values()
    )
    assert all("1796815537.6714857" not in query for query in queries.values())
    assert "quantile" in queries[38, "A"] and "0.99" in queries[38, "A"]


def test_provisioned_scrape_budget_uses_observed_limits() -> None:
    config = yaml.safe_load(Path("grafana/prometheus.yml").read_bytes())
    assert config["global"]["extra_scrape_metrics"] is True
    assert all(
        job.get("extra_scrape_metrics", True) for job in config["scrape_configs"]
    )


@pytest.mark.parametrize("folder", ["dashboards", "dashboards-adaptive"])
def test_service_scrape_labels_and_rule_series_remain_distinguishable(
    folder: str,
) -> None:
    path = Path("grafana") / folder / "service/prometheus-2-0-stats.json"
    panels = {p["id"]: p for p in json.loads(path.read_bytes())["panels"]}
    fields = panels[40]["fieldConfig"]
    assert fields["defaults"]["custom"]["cellOptions"]["wrapText"] is True
    (targets,) = (
        o for o in fields["overrides"] if o["matcher"]["options"] == "Targets"
    )
    assert any(
        p["id"] == "custom.width" and p["value"] >= 68 for p in targets["properties"]
    )

    graph = panels[39]
    queries = {q["refId"]: q for q in graph["targets"]}
    assert "prometheus_rule_group_iterations_missed_total" in queries["B"]["expr"]
    assert "prometheus_rule_group_iterations_total" in queries["A"]["expr"]
    assert queries["B"]["legendFormat"] == "Missed · {{rule_group}}"
    assert queries["A"]["legendFormat"] == "Scheduled · {{rule_group}}"
    defaults = graph["fieldConfig"]["defaults"]
    assert defaults["custom"]["fillOpacity"] == 0
    (missed,) = graph["fieldConfig"]["overrides"]
    assert missed["matcher"] == {"id": "byFrameRefID", "options": "B"}
    props = {p["id"]: p["value"] for p in missed["properties"]}
    assert props["custom.lineStyle"]["fill"] == "dash"
    assert props["color"]["fixedColor"] != defaults["color"]["fixedColor"]
    assert graph["options"]["tooltip"]["mode"] == "multi"

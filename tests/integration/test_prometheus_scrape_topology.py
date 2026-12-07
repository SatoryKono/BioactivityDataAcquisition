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
"""Fail-closed contracts for the shipped Prometheus scrape topology."""

from __future__ import annotations

from pathlib import Path

import pytest
from scripts.engineering.qa import check_prometheus_rules
import yaml

pytestmark = pytest.mark.integration

_PROMETHEUS_CONFIG = Path("grafana/prometheus.yml")
_GRAFANA_README = Path("grafana/README.md")
MONITORING_COMPOSE_PATH = Path("docker-compose.monitoring.yml")
PUSHGATEWAY_RUNTIME_PATH = Path("src/bioetl/infrastructure/observability/server.py")


def _load_prometheus_config() -> dict[str, object]:
    payload = yaml.safe_load(_PROMETHEUS_CONFIG.read_text(encoding="utf-8"))
    assert isinstance(payload, dict), "prometheus.yml must deserialize to a mapping"
    return payload


def test_canonical_bioetl_scrape_target_is_compose_network_dns() -> None:
    """Shipped Prometheus config must scrape bioetl:8000 as the default topology."""
    payload = _load_prometheus_config()
    scrape_configs = payload.get("scrape_configs")
    assert isinstance(scrape_configs, list)
    bioetl_jobs = [
        job
        for job in scrape_configs
        if isinstance(job, dict) and job.get("job_name") == "bioetl"
    ]
    assert len(bioetl_jobs) == 1, "exactly one bioetl scrape job is required"
    job = bioetl_jobs[0]
    assert job.get("scrape_interval") == "30s", (
        "bioetl job must pin scrape_interval=30s (distinct from global defaults)"
    )
    static_configs = job.get("static_configs")
    assert isinstance(static_configs, list) and static_configs
    targets = static_configs[0].get("targets")
    assert targets == ["bioetl:8000"], (
        "canonical bioetl scrape target must be bioetl:8000 on the monitoring network"
    )


def test_operator_docs_document_canonical_target_and_optional_host_override() -> None:
    """README must not present host.docker.internal as the default bioetl scrape."""
    readme = _GRAFANA_README.read_text(encoding="utf-8")
    assert "targets: ['bioetl:8000']" in readme or 'targets: ["bioetl:8000"]' in readme
    assert "scrape_interval: 30s" in readme
    assert "host.docker.internal:8000" in readme
    # Host topology must be marked optional/override, not the primary default.
    assert "Host override" in readme or "host override" in readme.lower()
    assert (
        "canonical compose network" in readme.lower()
        or "bioetl:8000 (canonical" in readme
    )


def _load_monitoring_compose() -> dict:
    payload = yaml.safe_load(MONITORING_COMPOSE_PATH.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


def test_monitoring_stack_scrape_jobs_and_grafana_metrics_are_enabled() -> None:
    prometheus_config = _load_prometheus_config()
    compose = _load_monitoring_compose()

    scrape_jobs = {
        job.get("job_name")
        for job in prometheus_config.get("scrape_configs", [])
        if isinstance(job, dict)
    }
    assert {
        "bioetl",
        "prometheus",
        "grafana",
        "pushgateway",
        "grafana-image-renderer",
    } <= scrape_jobs
    assert "quarantine-explorer" not in scrape_jobs
    assert "loki" not in scrape_jobs

    grafana_service = compose.get("services", {}).get("grafana", {})
    environment = grafana_service.get("environment", [])
    assert "GF_METRICS_ENABLED=true" in environment, (
        "Grafana metrics must be enabled so the monitoring stack can self-monitor."
    )


def test_monitoring_images_match_documented_qa_compatibility_series() -> None:
    compose = _load_monitoring_compose()
    services = compose["services"]

    assert services["prometheus"]["image"] == check_prometheus_rules.PROMETHEUS_IMAGE
    assert services["pushgateway"]["image"] == (
        "prom/pushgateway:v1.11.3@sha256:"
        "74fa117cef2d7e383112d25139ff1c2d2e309c35389a9e0554a47136a1482e48"
    )
    assert check_prometheus_rules.PROMETHEUS_COMPATIBILITY_SERIES == "3.13.x"
    assert check_prometheus_rules.PUSHGATEWAY_COMPATIBILITY_SERIES == "1.11.x"


def test_prometheus_config_loads_repo_rule_directory() -> None:
    prometheus_config = _load_prometheus_config()
    rule_files = prometheus_config.get("rule_files", [])

    assert "/etc/prometheus/rules/*.yml" in rule_files


def test_prometheus_routes_alerts_to_the_optional_alertmanager_helper() -> None:
    """The helper is optional, but its configured transport must be usable."""
    prometheus_config = _load_prometheus_config()
    alertmanagers = prometheus_config.get("alerting", {}).get("alertmanagers", [])

    assert alertmanagers == [{"static_configs": [{"targets": ["alertmanager:9093"]}]}]


def test_pushgateway_default_target_has_bounded_replace_and_cleanup_lifecycle() -> None:
    """Default Pushgateway must be backed by bounded replace/delete semantics."""
    prometheus_config = _load_prometheus_config()
    compose = _load_monitoring_compose()
    server_source = PUSHGATEWAY_RUNTIME_PATH.read_text(encoding="utf-8")

    pushgateway_jobs = [
        job
        for job in prometheus_config.get("scrape_configs", [])
        if isinstance(job, dict) and job.get("job_name") == "pushgateway"
    ]
    assert pushgateway_jobs, "Default Prometheus config must scrape Pushgateway."
    assert "pushgateway" in compose.get("services", {}), (
        "Default monitoring compose stack must provision the Pushgateway service."
    )
    assert '_PUSHGATEWAY_GROUPING_LABELS = ("pipeline", "run_type")' in server_source
    assert "pushadd_to_gateway" not in server_source, (
        "Pushgateway publication must use replace-style push_to_gateway, not "
        "additive pushadd_to_gateway."
    )
    # Check that replace-style functions are imported for dependency injection
    assert (
        "from prometheus_client.exposition import delete_from_gateway, push_to_gateway"
        in server_source
    )
    # Check that wrapper functions are used (dependency injection pattern)
    assert "publish_metrics_to_gateway" in server_source
    assert "remove_metrics_from_gateway" in server_source
    assert "push_gateway=push_to_gateway" in server_source
    assert "delete_gateway=delete_from_gateway" in server_source

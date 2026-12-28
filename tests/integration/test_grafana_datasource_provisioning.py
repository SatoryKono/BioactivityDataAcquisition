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
"""Integration checks for Grafana datasource provisioning assets."""

from __future__ import annotations

import json
import hashlib
from io import BytesIO
import os
import shlex
from pathlib import Path
import shutil
import subprocess

import pytest
import yaml

pytestmark = pytest.mark.integration

RENDERER_IMAGE = (
    "grafana/grafana-image-renderer"
    "@sha256:c0c920e6974b0d30ae25313051344afcd2054362529968ebd9545a4b2bc8119b"
)
INFINITY_PLUGIN_VERSION = "3.8.0"


def _assert_host_source_hashes(source: str, artifacts: dict[str, str]) -> None:
    """Read exact release blobs in manifest order with one Git process."""
    paths = [path for path in artifacts if "/dist/" not in path]
    assert paths and all("\n" not in path and "\r" not in path for path in paths)
    batch = "".join(f"{source}:{path}\n" for path in paths).encode()
    blobs = BytesIO(
        subprocess.check_output(["git", "cat-file", "--batch"], input=batch)
    )
    for path in paths:
        header = blobs.readline().split()
        assert len(header) == 3 and header[1] == b"blob", (path, header)
        size = int(header[2])
        data = blobs.read(size)
        assert len(data) == size and blobs.read(1) == b"\n", path
        assert hashlib.sha256(data).hexdigest() == artifacts[path], path
    assert not blobs.read(1)


def test_private_host_delivery_binds_source_and_survives_data_volume() -> None:
    """A compose digest alone must not sever patched host/plugin provenance."""
    owner = Path("grafana/tooling/router-v7-bridge")
    manifest = json.loads((owner / "host-image.json").read_text(encoding="utf-8"))
    assert (
        manifest["image"]
        == yaml.safe_load(
            (owner / "compose.acceptance.yml").read_text(encoding="utf-8")
        )["services"]["grafana"]["image"]
    )
    assert manifest["grafana_version"] == "13.2.3"
    assert manifest["router_version"] == "7.18.4"
    assert manifest["upstream_sha"] == "6193dc03311b631b9727b560d24369e683dc396e"
    # This immutable host image is a released snapshot. The adaptive plugin
    # candidate has its own build-provenance and is not installed by this test.
    binding = manifest["release_promotion"]
    source = binding["source_commit"]
    assert source == manifest["delivery_source"]["source_ref"]
    assert binding["qualification"] == "CI_CANDIDATE_IMAGE_ARTIFACT_PARITY"
    assert binding["default_delivery_ci_claimed"] is False
    assert binding["runtime_rollout_claimed"] is False
    historical = manifest["ci_source_revalidations"][-1]
    assert historical["qualification"] == "image_artifact_parity"
    assert historical["browser_acceptance_claimed"] is False
    assert (
        subprocess.check_output(
            ["git", "rev-parse", source + "^{tree}"], text=True
        ).strip()
        == binding["source_tree"]
    )
    _assert_host_source_hashes(source, manifest["artifact_sha256"])
    patch = "grafana/tooling/router-v7-bridge/grafana-alert-instance-link.patch"
    assert patch in manifest["artifact_sha256"]
    assert patch in manifest["delivery_source"]["inputs"]
    recipe = (owner / "Dockerfile.host").read_text(encoding="utf-8")
    assert "FROM " + manifest["base_image"] in recipe
    assert "runtime-probe" not in recipe
    copies = [
        tuple(shlex.split(line, comments=True))
        for line in recipe.splitlines()
        if line.lstrip().upper().startswith("COPY ")
    ]
    assert (
        "COPY",
        "--chown=root:root",
        "host-build/",
        "/usr/share/grafana/public/build/",
    ) in copies
    active = [
        tuple(shlex.split(line, comments=True))
        for line in recipe.replace("\\\n", " ").splitlines()
        if line.lstrip().upper().startswith(("RUN ", "COPY "))
    ]
    assert active.index(
        ("RUN", "rm", "-rf", "/usr/share/grafana/public/build")
    ) < active.index(
        ("COPY", "--chown=root:root", "host-build/", "/usr/share/grafana/public/build/")
    )
    for plugin in ("bioetl-scenes-app", "bioetl-selectorshell-panel"):
        metadata = json.loads(
            Path(f"grafana/plugins/{plugin}/src/plugin.json").read_text()
        )
        assert metadata["info"]["updated"] == manifest["plugin_release_date"]

        assert (
            "COPY",
            "--chown=root:root",
            plugin + "/",
            "/usr/share/grafana/data/plugins-bundled/" + plugin + "/",
        ) in copies


_REMOVED_MONITORING_SERVICES = (
    "loki",
    "promtail",
    "tempo",
    "quarantine-explorer",
    "quarantine-explorer-audit",
)


def _load_monitoring_compose() -> dict[str, object]:
    compose_path = Path("docker-compose.monitoring.yml")
    return yaml.safe_load(compose_path.read_text(encoding="utf-8"))


def test_ops_http_datasource_is_repo_provisioned() -> None:
    """Control-plane HTTP datasource replaces removed Quarantine Explorer UI."""
    path = Path("grafana/provisioning/datasources-core/bioetl-ops-http.yml")
    assert path.exists(), "Missing datasource provisioning file for BioETL Ops HTTP"

    content = path.read_text(encoding="utf-8")
    assert "name: BioETL Ops HTTP" in content
    assert "uid: bioetl-ops-http" in content
    assert "type: yesoreyeram-infinity-datasource" in content
    assert "BIOETL_OPS_HTTP_URL" in content
    assert "http://bioetl:8000" in content

    payload = yaml.safe_load(content)
    datasource = payload["datasources"][0]
    expected_backend_url = "${BIOETL_OPS_HTTP_URL:-http://bioetl:8000}"
    assert datasource["uid"] == "bioetl-ops-http"
    assert datasource["access"] == "proxy"
    assert datasource["url"] == expected_backend_url
    assert datasource["jsonData"]["allowedHosts"] == [expected_backend_url]


def test_managed_host_disables_sql_expressions_in_both_profiles() -> None:
    """The flag key is case sensitive. Both profiles share the same service."""
    grafana = _load_monitoring_compose()["services"]["grafana"]
    settings = [
        entry
        for entry in grafana["environment"]
        if entry.partition("=")[0].casefold() == "gf_feature_toggles_sqlexpressions"
    ]
    assert settings == ["GF_FEATURE_TOGGLES_sqlExpressions=false"]
    for name in ("dashboards", "dashboards-adaptive"):
        for path in (Path("grafana") / name).rglob("*.json"):
            if path.name != "profile.json":
                _check_no_sql_expressions(json.loads(path.read_bytes()), path)


def _check_no_sql_expressions(node: object, path: Path) -> None:
    if isinstance(node, list):
        for item in node:
            _check_no_sql_expressions(item, path)
    elif isinstance(node, dict):
        source = node.get("datasource")
        uid = source.get("uid") if isinstance(source, dict) else source
        if uid in ("__expr__", "-100"):
            assert str(node.get("type", "")).lower() not in ("sql", "sqlexpr"), path
        for item in node.values():
            _check_no_sql_expressions(item, path)


def test_ops_http_compose_targets_main_health_server() -> None:
    """Grafana Infinity reaches main bioetl health server on the monitoring network."""
    monitoring = _load_monitoring_compose()
    grafana = monitoring["services"]["grafana"]
    root = yaml.safe_load(Path("docker-compose.yml").read_text(encoding="utf-8"))
    bioetl = root["services"]["bioetl"]

    assert any(
        str(item).startswith("BIOETL_OPS_HTTP_URL=") for item in grafana["environment"]
    )
    assert any(
        str(item).startswith("BIOETL_EXPECTED_RUNTIME_SOURCE_ID=")
        for item in grafana["environment"]
    )
    assert "GF_DATE_FORMATS_FULL_DATE=YYYY-MM-DD HH:mm" in [
        str(item) for item in grafana["environment"]
    ]
    assert "host.docker.internal:host-gateway" in grafana["extra_hosts"]
    for name in _REMOVED_MONITORING_SERVICES:
        assert name not in monitoring["services"]

    assert bioetl["entrypoint"] == ["bioetl"]
    command = bioetl["command"]
    assert command == ["health", "server", "--host", "0.0.0.0", "--port", "8000"]
    assert "quarantine" not in str(command)
    assert any("8000:8000" in str(port) for port in bioetl["ports"])
    assert not any("8081:8081" in str(port) for port in bioetl["ports"])
    assert "quarantine-explorer" not in str(bioetl.get("networks", {}))


def test_monitoring_stack_excludes_loki_tempo_quarantine() -> None:
    """Opt-in monitoring ships Prometheus/Pushgateway/Grafana/renderer only."""
    monitoring = _load_monitoring_compose()
    services = set(monitoring["services"])
    assert services == {"prometheus", "pushgateway", "grafana", "renderer"}
    for name in _REMOVED_MONITORING_SERVICES:
        assert name not in services


def test_audit_overlay_no_longer_ships_loki_or_quarantine() -> None:
    compose_path = Path("scripts/ops/observability/docker-compose.monitoring.audit.yml")
    payload = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    services = payload.get("services") or {}
    assert services == {} or services is None or services == {}
    for name in _REMOVED_MONITORING_SERVICES:
        assert name not in (services or {})


def test_grafana_compose_pins_compatible_infinity_plugin() -> None:
    """Grafana must enforce the Infinity version used in host acceptance."""
    monitoring = _load_monitoring_compose()
    grafana_environment = monitoring["services"]["grafana"]["environment"]
    assert (
        "BIOETL_INFINITY_PLUGIN_VERSION="
        "${BIOETL_INFINITY_PLUGIN_VERSION:-3.8.0}" in grafana_environment
    )
    assert not any(
        str(item).startswith("GF_INSTALL_PLUGINS=") for item in grafana_environment
    )

    bootstrap = Path("grafana/scripts/bootstrap-datasources.sh").read_text(
        encoding="utf-8"
    )
    assert (
        'INFINITY_PLUGIN_VERSION="${BIOETL_INFINITY_PLUGIN_VERSION:-3.8.0}"'
        in bootstrap
    )
    assert '"${INFINITY_PLUGIN_ID}" "${INFINITY_PLUGIN_VERSION}"' in bootstrap
    assert INFINITY_PLUGIN_VERSION in bootstrap


def test_monitoring_images_are_pinned_and_pushgateway_is_not_a_datasource() -> None:
    monitoring = _load_monitoring_compose()
    assert monitoring["services"]["grafana"]["image"] == (
        "satorykono/bioetl-grafana-router7-canvas@sha256:"
        "23447d1dec5d1f9fda446c0b8adc290ddbd225953f3be2ef57aba05c9a1e2108"
    )
    managed = json.loads(
        Path("grafana/tooling/router-v7-bridge/managed-image.json").read_text()
    )
    capture = json.loads(
        Path("grafana/tooling/router-v7-bridge/host-image.json").read_text()
    )["release_promotion"]
    assert managed["delivery_source"]["candidate_ci"] == capture
    assert managed["delivery_source"]["source_ref"] == capture["source_commit"]
    assert monitoring["services"]["grafana"]["image"] == managed["image"]
    assert managed["installed_bioetl_plugins"] == ["bioetl-selectorshell-panel"]
    unsigned = [
        entry
        for entry in monitoring["services"]["grafana"]["environment"]
        if entry.startswith("GF_PLUGINS_ALLOW_LOADING_UNSIGNED_PLUGINS=")
    ]
    assert unsigned == [
        "GF_PLUGINS_ALLOW_LOADING_UNSIGNED_PLUGINS=bioetl-selectorshell-panel"
        ",bioetl-compactchrome-app"
    ]
    assert (
        "./grafana/plugins/bioetl-compactchrome-app:"
        "/var/lib/grafana/plugins/bioetl-compactchrome-app:ro"
    ) in monitoring["services"]["grafana"]["volumes"]
    app_config = Path("grafana/provisioning/plugins/bioetl-compactchrome.yaml")
    assert yaml.safe_load(app_config.read_text(encoding="utf-8"))["apps"] == [
        {"type": "bioetl-compactchrome-app", "org_id": 1, "disabled": False}
    ]
    assert monitoring["services"]["prometheus"]["image"] == (
        "prom/prometheus:v3.13.7@sha256:51c6c8c4b7866c76507995b1a16559e32ea8e96a75f77aba60d681ff40a973b9"
    )
    assert monitoring["services"]["pushgateway"]["image"] == (
        "prom/pushgateway:v1.11.4@sha256:"
        "91a56b89b97dd8a5e1e4fa8b5bbbd86dd57a87a2a3cee3a3ce3368b40ef158ef"
    )

    legacy = yaml.safe_load(
        Path("grafana/provisioning/datasources-local/grafana-datasource.yml").read_text(
            encoding="utf-8"
        )
    )
    assert legacy["datasources"] == []

    core = yaml.safe_load(
        Path("grafana/provisioning/datasources-core/prometheus.yml").read_text(
            encoding="utf-8"
        )
    )
    assert [datasource["name"] for datasource in core["datasources"]] == ["Prometheus"]
    prometheus = core["datasources"][0]
    assert prometheus["uid"] == "prometheus"
    assert prometheus["url"] == "http://prometheus:9090"
    assert prometheus["jsonData"]["timeInterval"] == "30s"
    assert "pushgateway:9091" not in str(core).lower()


def test_grafana_uses_remote_renderer_sidecar() -> None:
    """Grafana monitoring stack should use a supported remote renderer service."""
    monitoring = _load_monitoring_compose()
    grafana = monitoring["services"]["grafana"]
    renderer = monitoring["services"]["renderer"]

    assert (
        "GF_RENDERING_SERVER_URL=${GF_RENDERING_SERVER_URL:-http://renderer:8081/render}"
        in grafana["environment"]
    )
    assert (
        "GF_RENDERING_CALLBACK_URL=${GF_RENDERING_CALLBACK_URL:-http://grafana:3000/}"
        in grafana["environment"]
    )
    assert (
        "GF_RENDERING_RENDERER_TOKEN=${GF_RENDERING_RENDERER_TOKEN:?GF_RENDERING_RENDERER_TOKEN is required}"
        in grafana["environment"]
    )
    assert "127.0.0.1:3000:3000" in grafana["ports"]
    assert renderer.get("extra_hosts") == ["host.docker.internal:host-gateway"]
    assert "ports" not in renderer
    assert grafana["entrypoint"] == [
        "/bin/sh",
        "/usr/local/bin/bioetl-bootstrap-grafana.sh",
    ]
    assert renderer["image"] == RENDERER_IMAGE
    # Local budget: small shm (BROWSER_FLAGS disables /dev/shm); was 2gb.
    assert renderer["shm_size"] == "512mb"
    flags = next(
        item
        for item in renderer["environment"]
        if str(item).startswith("BROWSER_FLAGS=")
    )
    assert "--disable-dev-shm-usage" not in flags
    assert "--disable-software-rasterizer" not in flags
    assert renderer["healthcheck"]["test"] == [
        "CMD",
        "grafana-image-renderer",
        "healthcheck",
    ]
    assert renderer["healthcheck"]["start_period"] == "45s"


def test_render_hairpin_overlay_keeps_base_localhost_defaults() -> None:
    """Broken-bridge hosts use an optional overlay; base compose stays loopback-only."""
    overlay_text = Path("docker-compose.monitoring.render-hairpin.yml").read_text(
        encoding="utf-8"
    )
    # Compose merge uniqueness for ports is {ip,target,published,protocol}.
    # Without !override, 0.0.0.0:3000 appends beside 127.0.0.1:3000 and conflicts.
    assert overlay_text.count("    ports: !override\n") == 2
    # Strip the Compose-only tag so SafeLoader can parse structural asserts.
    overlay = yaml.safe_load(
        overlay_text.replace("    ports: !override\n", "    ports:\n")
    )
    grafana = overlay["services"]["grafana"]
    renderer = overlay["services"]["renderer"]
    assert grafana["ports"] == ["0.0.0.0:3000:3000"]
    assert renderer["ports"] == ["0.0.0.0:8081:8081"]
    assert (
        "GF_RENDERING_SERVER_URL=http://host.docker.internal:8081/render"
        in grafana["environment"]
    )
    assert (
        "GF_RENDERING_CALLBACK_URL=http://host.docker.internal:3000/"
        in grafana["environment"]
    )
    base = _load_monitoring_compose()
    assert "127.0.0.1:3000:3000" in base["services"]["grafana"]["ports"]
    assert "ports" not in base["services"]["renderer"]

    if shutil.which("docker") is None:
        pytest.skip("docker CLI required to assert Compose merge of hairpin ports")
    env = {
        **os.environ,
        "GF_SECURITY_ADMIN_PASSWORD": "test-password",
        "GF_RENDERING_RENDERER_TOKEN": "test-token",
    }
    merged = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            "docker-compose.monitoring.yml",
            "-f",
            "docker-compose.monitoring.render-hairpin.yml",
            "config",
            "--format",
            "json",
        ],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    config = json.loads(merged.stdout)
    grafana_ports = config["services"]["grafana"]["ports"]
    assert len(grafana_ports) == 1
    assert grafana_ports[0]["host_ip"] in {"0.0.0.0", ""}
    assert int(grafana_ports[0]["published"]) == 3000
    assert int(grafana_ports[0]["target"]) == 3000
    renderer_ports = config["services"]["renderer"]["ports"]
    assert len(renderer_ports) == 1
    assert renderer_ports[0]["host_ip"] in {"0.0.0.0", ""}
    assert int(renderer_ports[0]["published"]) == 8081


def test_grafana_does_not_hard_depend_on_renderer_health() -> None:
    """UI must start without waiting for Chromium renderer (optional screenshots)."""
    monitoring = _load_monitoring_compose()
    depends = monitoring["services"]["grafana"].get("depends_on") or {}
    assert "renderer" not in depends
    assert depends.get("prometheus", {}).get("condition") == "service_healthy"
    assert depends.get("pushgateway", {}).get("condition") == "service_started"


def test_grafana_renderer_fail_fast_and_recovery_contract() -> None:
    """Dead renderer must not hang Grafana; recovery is renderer-only."""
    monitoring = _load_monitoring_compose()
    grafana_env = monitoring["services"]["grafana"]["environment"]
    renderer = monitoring["services"]["renderer"]

    assert (
        "GF_RENDERING_RENDERING_TIMEOUT=${GF_RENDERING_RENDERING_TIMEOUT:-60s}"
        in grafana_env
    )
    renderer_env = renderer["environment"]
    assert any(
        str(item).startswith("BROWSER_READINESS_DISABLE_NETWORK_WAIT=")
        for item in renderer_env
    )
    assert any(
        str(item).startswith("BROWSER_READINESS_GIVE_UP_ON_ALL_QUERIES=")
        for item in renderer_env
    )
    assert any(
        str(item).startswith("BROWSER_WS_URL_READ_TIMEOUT=") for item in renderer_env
    )
    assert (
        "GF_RENDERING_CONCURRENT_RENDER_REQUEST_LIMIT="
        "${GF_RENDERING_CONCURRENT_RENDER_REQUEST_LIMIT:-1}" in grafana_env
    )
    assert renderer["restart"] == "on-failure:3"
    assert renderer.get("oom_score_adj") == 800

    recover_ps1 = Path("scripts/ops/observability/grafana/recover_renderer.ps1")
    recover_sh = Path("scripts/ops/observability/grafana/recover_renderer.sh")
    assert recover_ps1.is_file()
    assert recover_sh.is_file()
    ps1 = recover_ps1.read_text(encoding="utf-8")
    assert "force-recreate" in ps1
    assert "renderer" in ps1
    assert "UI stays up" in ps1


def test_prometheus_scrapes_remote_renderer_and_bioetl_only() -> None:
    """Scrape jobs must not include removed quarantine-explorer or loki targets."""
    prometheus = yaml.safe_load(
        Path("grafana/prometheus.yml").read_text(encoding="utf-8")
    )
    jobs = {item["job_name"]: item for item in prometheus["scrape_configs"]}

    assert "quarantine-explorer" not in jobs
    assert "loki" not in jobs
    assert "tempo" not in jobs
    assert jobs["bioetl"]["static_configs"] == [{"targets": ["bioetl:8000"]}]
    assert jobs["grafana-image-renderer"]["static_configs"] == [
        {"targets": ["renderer:8081"]}
    ]


def test_bootstrap_prunes_retired_and_non_query_datasources() -> None:
    """Bootstrap must delete retired datasources from persistent grafana-data volumes."""
    content = Path("grafana/scripts/bootstrap-datasources.sh").read_text(
        encoding="utf-8"
    )
    assert "deleteDatasources:" in content
    assert "name: Loki" in content
    assert "name: Tempo" in content
    assert "name: Quarantine Explorer" in content
    assert "name: Pushgateway" in content
    assert "BIOETL_ENABLE_TRACING_DATASOURCES" not in content


def test_bootstrap_script_prunes_stale_local_renderer_plugin_in_remote_mode() -> None:
    """Remote renderer mode must delete stale local plugin installs from the Grafana data volume."""
    content = Path("grafana/scripts/bootstrap-datasources.sh").read_text(
        encoding="utf-8"
    )
    assert 'RENDERING_SERVER_URL="${GF_RENDERING_SERVER_URL:-}"' in content
    assert (
        'STALE_RENDERER_PLUGIN_DIR="/var/lib/grafana/plugins/grafana-image-renderer"'
        in content
    )
    assert 'rm -rf "${STALE_RENDERER_PLUGIN_DIR}"' in content


def test_bootstrap_ops_http_identity_gate_is_soft_by_default() -> None:
    """Ops HTTP trust is optional; Grafana UI start is not blocked by default.

    Soft mode: short ready poll (5×1s), Prometheus first, then defer Ops on
    timeout/mismatch/unmanaged identity and still exec /run.sh.
    Fail-closed only when BIOETL_GRAFANA_REQUIRE_OPS_HTTP=1 (longer poll + exit 1).
    """
    content = Path("grafana/scripts/bootstrap-datasources.sh").read_text(
        encoding="utf-8"
    )

    assert "BIOETL_EXPECTED_RUNTIME_SOURCE_ID" in content
    assert "/ops/control-plane/ready" in content
    assert 'REQUIRE_OPS_HTTP="${BIOETL_GRAFANA_REQUIRE_OPS_HTTP:-0}"' in content
    # Soft defaults are short; fail-closed uses 30×2s.
    assert 'OPS_READY_ATTEMPTS="${BIOETL_GRAFANA_OPS_READY_ATTEMPTS:-5}"' in content
    assert 'OPS_READY_SLEEP_SEC="${BIOETL_GRAFANA_OPS_READY_SLEEP_SEC:-1}"' in content
    assert 'OPS_READY_ATTEMPTS="${BIOETL_GRAFANA_OPS_READY_ATTEMPTS:-30}"' in content
    assert 'OPS_READY_SLEEP_SEC="${BIOETL_GRAFANA_OPS_READY_SLEEP_SEC:-2}"' in content
    assert "fail_or_defer_ops" in content
    assert (
        "provision_prometheus_only" in content
        or "starting Grafana with Prometheus only" in content
    )
    # Prometheus must be provisioned before the Ops ready poll (no 60s block).
    prom_idx = content.index("provision_prometheus_only")
    poll_idx = content.index("Ops HTTP ready poll:")
    assert prom_idx < poll_idx
    assert "is_valid_ops_http_url" in content
    assert (
        "invalid_or_unmanaged_identity" in content or "invalid_ops_http_url" in content
    )
    assert (
        "identity_mismatch_or_timeout" in content
        or "identity_mismatch" in content
        or "identity_timeout_or_unreachable" in content
    )
    assert "bioetl-bootstrap-status.json" in content
    assert "exec /run.sh" in content
    # Hard fail only when audit/render explicitly requires Ops HTTP.
    assert 'if [ "${REQUIRE_OPS_HTTP}" = "1" ]' in content
    assert (
        "Ops HTTP required but unavailable" in content or "REQUIRE_OPS_HTTP" in content
    )


def test_monitoring_compose_exposes_ops_http_soft_gate_env() -> None:
    monitoring = _load_monitoring_compose()
    grafana = monitoring["services"]["grafana"]
    grafana_environment = grafana["environment"]
    assert (
        "BIOETL_GRAFANA_REQUIRE_OPS_HTTP=${BIOETL_GRAFANA_REQUIRE_OPS_HTTP:-0}"
        in grafana_environment
    )
    # Empty compose defaults: bootstrap picks soft 5×1s or fail-closed 30×2s.
    assert any(
        "BIOETL_GRAFANA_OPS_READY_ATTEMPTS=" in item for item in grafana_environment
    )
    assert any(
        "BIOETL_GRAFANA_OPS_READY_SLEEP_SEC=" in item for item in grafana_environment
    )
    volumes = {str(item) for item in grafana["volumes"]}
    assert (
        "${BIOETL_GRAFANA_DASHBOARD_PROFILE_DIR:-./grafana/provisioning/dashboards}:"
        "/etc/bioetl-grafana/dashboard-providers/full:ro" in volumes
    )
    assert (
        "./grafana/provisioning/dashboards-prometheus-only:"
        "/etc/bioetl-grafana/dashboard-providers/prometheus-only:ro" in volumes
    )
    assert (
        "BIOETL_GRAFANA_DASHBOARD_MODEL_SOURCE_DIR=/etc/bioetl-grafana/dashboard-models"
        in grafana_environment
    )
    for profile in ("dashboards", "dashboards-adaptive", "dashboards-prometheus-only"):
        assert (
            f"./grafana/{profile}:/etc/bioetl-grafana/dashboard-models/{profile}:ro"
            in volumes
        )
        assert f"./grafana/{profile}:/var/lib/grafana/{profile}:ro" not in volumes
    assert not any(
        item.endswith(":/etc/grafana/provisioning/dashboards:ro") for item in volumes
    )


def _require_posix_sh() -> str:
    shell = shutil.which("sh")
    if shell is None:
        pytest.skip("POSIX sh is required for the Grafana bootstrap integration test")
    return shell


# Synthetic Ops HTTP URL token for BOOT-URL leakage checks (never a real host).
_BOOT_URL_DIAG_MARKER = "BOOT-URL-DIAG-MARKER-9f3c"
_BOOT_URL_ESCAPE_MARKER = 'BOOT-URL-DIAG-MARKER-9f3c\\"\\n'


def _run_bootstrap_profile(
    tmp_path: Path,
    *,
    runtime_source_id: str,
    ready: bool,
    catalog_prepared: bool | None = None,
    require_ops: bool = False,
    fail_write: bool = False,
    missing_plugin: bool = False,
    missing_dashboard_model: str | None = None,
    fail_copy: str | None = None,
    ops_http_url: str = "http://bioetl:8000",
) -> tuple[subprocess.CompletedProcess[str], Path, Path, Path]:
    shell = _require_posix_sh()

    datasource_target = tmp_path / "datasources"
    datasource_core = tmp_path / "datasources-core"
    provider_target = tmp_path / "dashboard-providers-target"
    provider_full = tmp_path / "dashboard-providers-full"
    provider_fallback = tmp_path / "dashboard-providers-prometheus-only"
    status_file = tmp_path / "bootstrap-status.json"
    datasource_core.mkdir()
    provider_full.mkdir()
    provider_fallback.mkdir()
    (datasource_core / "prometheus.yml").write_text(
        "apiVersion: 1\ndatasources: []\n", encoding="utf-8"
    )
    (provider_full / "bioetl.yaml").write_text(
        "apiVersion: 1\nprofile: full\n"
        "options:\n  path: /var/lib/grafana/dashboards-adaptive/bioetl-test.json\n"
        "service:\n  path: /var/lib/grafana/dashboards-adaptive/service/grafana-metrics.json\n",
        encoding="utf-8",
    )
    (provider_fallback / "bioetl.yaml").write_text(
        "apiVersion: 1\nprofile: prometheus_only\n"
        "options:\n  path: /var/lib/grafana/dashboards-prometheus-only/bioetl-test.json\n",
        encoding="utf-8",
    )

    model_source = tmp_path / "dashboard-models"
    model_target = tmp_path / "grafana-data"
    model_target.mkdir()
    for profile in ("dashboards", "dashboards-adaptive", "dashboards-prometheus-only"):
        profile_dir = model_source / profile
        profile_dir.mkdir(parents=True)
        old_snapshot = model_target / profile
        old_snapshot.mkdir()
        (old_snapshot / "retired.json").write_text("{}", encoding="utf-8")
        (profile_dir / "unreferenced.json").write_text("{}", encoding="utf-8")
        (profile_dir / "bioetl-test.json").write_text(
            json.dumps({"uid": "bioetl-test", "title": profile}),
            encoding="utf-8",
        )

    # Exercise the real static operator notices as well as the synthetic provider.
    for model in Path("grafana/dashboards-prometheus-only").glob("bioetl-*.json"):
        shutil.copyfile(model, model_source / "dashboards-prometheus-only" / model.name)

    service = model_source / "dashboards-adaptive/service/grafana-metrics.json"
    service.parent.mkdir()
    service.write_text('{"uid":"isFoa0z7k"}', encoding="utf-8")
    if missing_dashboard_model:
        (model_source / missing_dashboard_model).unlink()

    env = os.environ.copy()
    env.update(
        {
            "BIOETL_GRAFANA_DASHBOARD_MODEL_SOURCE_DIR": str(model_source),
            "BIOETL_GRAFANA_DASHBOARD_MODEL_TARGET_DIR": str(model_target),
            "BIOETL_GRAFANA_DATASOURCE_TARGET_DIR": str(datasource_target),
            "BIOETL_GRAFANA_DATASOURCE_CORE_DIR": str(datasource_core),
            "BIOETL_GRAFANA_DASHBOARD_PROVIDER_TARGET_DIR": str(provider_target),
            "BIOETL_GRAFANA_DASHBOARD_PROVIDER_FULL_DIR": str(provider_full),
            "BIOETL_GRAFANA_DASHBOARD_PROVIDER_FALLBACK_DIR": str(provider_fallback),
            "BIOETL_GRAFANA_BOOTSTRAP_STATUS_FILE": str(status_file),
            "BIOETL_GRAFANA_RUN_SCRIPT": str(tmp_path / "bin" / "start-grafana"),
            "BIOETL_INFINITY_PLUGIN_VERSION": "3.8.0",
            "BIOETL_EXPECTED_RUNTIME_SOURCE_ID": runtime_source_id,
            "BIOETL_OPS_HTTP_URL": ops_http_url,
            "BIOETL_GRAFANA_REQUIRE_OPS_HTTP": "1" if require_ops else "0",
            "BIOETL_GRAFANA_OPS_READY_ATTEMPTS": "1",
            "BIOETL_GRAFANA_OPS_READY_SLEEP_SEC": "0",
            "GF_RENDERING_SERVER_URL": "",
        }
    )
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    wget = fake_bin / "wget"
    ready_payload: dict[str, object] = {"runtime_source_id": runtime_source_id}
    if catalog_prepared is not None:
        ready_payload["catalog_prepared"] = catalog_prepared
    wget.write_text(
        (
            f"#!/bin/sh\nprintf '%s\\n' '{json.dumps(ready_payload)}'\n"
            if ready
            else "#!/bin/sh\nexit 1\n"
        ),
        encoding="utf-8",
    )
    wget.chmod(0o755)
    env["PATH"] = f"{fake_bin}{os.pathsep}{env.get('PATH', '')}"
    if fail_copy:
        cp = fake_bin / "cp"
        cp.write_text(
            f'#!/bin/sh\ncase "$1" in {fail_copy})\n'
            '  if [ -d "$2" ]; then echo partial > "$2/$(basename "$1")"; '
            'else echo partial > "$2"; fi\n'
            '  exit 1 ;; esac\nexec /bin/cp "$@"\n',
            encoding="utf-8",
            newline="\n",
        )
        cp.chmod(0o755)
    for name, command in (
        ("start-grafana", "echo TEST_GRAFANA_STARTED"),
        ("grafana", "exit 1"),  # No real plugin install in any scenario.
    ):
        stub = fake_bin / name
        stub.write_text(f"#!/bin/sh\n{command}\n", encoding="utf-8", newline="\n")
        stub.chmod(0o755)
    plugin_dir = tmp_path / "plugins" / "yesoreyeram-infinity-datasource"
    env["BIOETL_INFINITY_PLUGIN_DIR"] = str(plugin_dir)
    if ready and not missing_plugin:
        plugin_dir.mkdir(parents=True)
        (plugin_dir / "plugin.json").write_text(
            '{\n  "version": "3.8.0"\n}\n', encoding="utf-8"
        )

    script = Path("grafana/scripts/bootstrap-datasources.sh").resolve()
    if fail_write:
        before, after = script.read_text(encoding="utf-8").split(
            "# --- Always provision Prometheus first", 1
        )
        script = tmp_path / "bootstrap-write-failure.sh"
        script.write_text(
            before
            + 'provision_ops_http() { echo partial > "$TARGET_DIR/bioetl-ops-http.yml"; return 1; }\n'
            + "# --- Always provision Prometheus first"
            + after,
            encoding="utf-8",
            newline="\n",
        )
    # Git for Windows prepends its own tools when starting the shell. Put
    # the fixture's cp and wget first inside that shell, before bootstrap.
    bootstrap_argv = [shell, str(script)]
    if os.name == "nt":
        bootstrap_argv = [
            shell,
            "-c",
            'PATH="$(cd "$1" && pwd):$PATH"; export PATH; exec /bin/sh "$2"',
            "bootstrap-test",
            fake_bin.as_posix(),
            script.as_posix(),
        ]
    result = subprocess.run(
        bootstrap_argv,
        cwd=Path.cwd(),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    return result, datasource_target, provider_target, status_file


@pytest.mark.parametrize("prepared", [False, True])
@pytest.mark.parametrize("require_ops", [False, True], ids=["soft", "strict"])
def test_bootstrap_full_profile_waits_for_catalog_preparation(
    tmp_path, prepared, require_ops
) -> None:
    source_id = "a" * 64
    if not require_ops and not prepared:
        # Keep the optional late-recovery watcher from surviving this fixture.
        (tmp_path / "bioetl-late-cutover" / f"{source_id}.claim").mkdir(parents=True)
    result, datasources, providers, status_file = _run_bootstrap_profile(
        tmp_path,
        runtime_source_id=source_id,
        ready=True,
        catalog_prepared=prepared,
        require_ops=require_ops,
    )
    status = json.loads(status_file.read_text(encoding="utf-8"))
    assert status["source_id_matched"] == "1"
    assert status["catalog_prepared"] == ("1" if prepared else "0")
    assert status["reason"] == ("identity_matched" if prepared else "catalog_not_ready")
    assert result.returncode == int(require_ops and not prepared)
    assert (datasources / "bioetl-ops-http.yml").exists() is prepared
    if not require_ops or prepared:
        profile = "full" if prepared else "prometheus_only"
        assert status["dashboard_profile"] == profile
        assert f"profile: {profile}" in (providers / "bioetl.yaml").read_text(
            encoding="utf-8"
        )


@pytest.mark.parametrize("require_ops", [False, True], ids=["soft", "strict"])
@pytest.mark.parametrize(
    ("scenario", "reason"),
    [
        ("write", "ops_http_provision_failed"),
        ("timeout", "identity_timeout_or_unreachable"),
        ("plugin", "infinity_plugin_install_failed"),
        ("success", "identity_matched"),
    ],
)
def test_bootstrap_ops_gate_controls_startup_and_files(
    tmp_path: Path, require_ops: bool, scenario: str, reason: str
) -> None:
    source_id = "a" * 64
    if not require_ops and scenario == "timeout":
        # An existing recovery claim keeps the timeout case in the foreground.
        (tmp_path / "bioetl-late-cutover" / f"{source_id}.claim").mkdir(parents=True)
    result, datasources, providers, status_file = _run_bootstrap_profile(
        tmp_path,
        runtime_source_id=source_id,
        ready=scenario != "timeout",
        require_ops=require_ops,
        fail_write=scenario == "write",
        missing_plugin=scenario == "plugin",
        ops_http_url=f"http://{_BOOT_URL_DIAG_MARKER}.invalid",
    )
    diagnostics = (
        result.stdout + result.stderr + status_file.read_text(encoding="utf-8")
    )
    assert _BOOT_URL_DIAG_MARKER not in diagnostics
    success = scenario == "success"
    blocked = require_ops and not success
    status = json.loads(status_file.read_text(encoding="utf-8"))
    assert result.returncode == int(blocked), result.stderr
    assert ("TEST_GRAFANA_STARTED" in result.stdout) is not blocked
    assert status["reason"] == reason
    assert status["source_id_matched"] == ("0" if scenario == "timeout" else "1")
    expected = {"prometheus.yml", "00-retired-prune.yml"}
    if success:
        expected.add("bioetl-ops-http.yml")
    assert {path.name for path in datasources.iterdir()} == expected
    if blocked:
        assert status["ops_http"] == "failed"
        assert status["dashboard_profile"] == "not_selected"
        assert status["late_recovery_state"] == "disabled"
        assert not providers.exists()
    else:
        profile = "full" if success else "prometheus_only"
        assert status["ops_http"] == ("ready" if success else "deferred")
        assert status["dashboard_profile"] == profile
        assert f"profile: {profile}" in (providers / "bioetl.yaml").read_text(
            encoding="utf-8"
        )


@pytest.mark.parametrize("require_ops", [False, True], ids=["soft", "strict"])
@pytest.mark.parametrize(
    ("fail_copy", "reason", "prometheus"),
    [
        ("*datasources-core/prometheus.yml", "prometheus_provision_failed", "failed"),
        ("*/provider-full/bioetl.yaml", "full_provider_provision_failed", "ready"),
    ],
)
def test_bootstrap_distinguishes_copy_failure_from_ops_readiness(
    tmp_path: Path, require_ops: bool, fail_copy: str, reason: str, prometheus: str
) -> None:
    result, datasources, providers, status_file = _run_bootstrap_profile(
        tmp_path,
        runtime_source_id="a" * 64,
        ready=True,
        require_ops=require_ops,
        fail_copy=fail_copy,
    )
    status = json.loads(status_file.read_text(encoding="utf-8"))
    assert status["ops_http"] == "ready"
    assert status["reason"] == "identity_matched"
    assert status["prometheus"] == prometheus
    assert (datasources / "prometheus.yml").exists() is (prometheus == "ready")
    assert status["dashboard_reason"] == reason
    assert int(status["bootstrap_errors"]) > 0
    assert result.returncode == int(require_ops), result.stderr
    assert ("TEST_GRAFANA_STARTED" in result.stdout) is not require_ops
    assert "provisioned Prometheus + BioETL Ops HTTP" not in result.stdout
    if require_ops:
        assert status["dashboard_profile"] != "full"
        assert not (providers / "bioetl.yaml").exists()
    else:
        assert status["dashboard_profile"] == "prometheus_only"
        assert "profile: prometheus_only" in (providers / "bioetl.yaml").read_text()
        assert f"dashboard_reason={reason}" in result.stderr


def test_bootstrap_distinguishes_failed_fallback_provider(tmp_path: Path) -> None:
    result, _, providers, status_file = _run_bootstrap_profile(
        tmp_path,
        runtime_source_id="unmanaged",
        ready=False,
        fail_copy="*/provider-fallback/bioetl.yaml",
    )
    status = json.loads(status_file.read_text(encoding="utf-8"))
    assert status["prometheus"] == "ready"
    assert status["ops_http"] == "deferred"
    assert status["dashboard_profile"] == "failed"
    assert status["dashboard_reason"] == "fallback_provider_provision_failed"
    assert not (providers / "bioetl.yaml").exists()
    assert "dashboard_reason=fallback_provider_provision_failed" in result.stderr
    assert result.returncode == 0


def test_bootstrap_selects_static_dashboard_profile_when_ops_http_is_deferred(
    tmp_path: Path,
) -> None:
    result, datasource_target, provider_target, status_file = _run_bootstrap_profile(
        tmp_path,
        runtime_source_id="unmanaged",
        ready=False,
    )

    assert result.returncode == 0, result.stderr
    assert "profile: prometheus_only" in (provider_target / "bioetl.yaml").read_text(
        encoding="utf-8"
    )
    assert not (datasource_target / "bioetl-ops-http.yml").exists()
    status = json.loads(status_file.read_text(encoding="utf-8"))
    assert status["ops_http"] == "deferred"
    assert status["reason"] == "invalid_or_unmanaged_identity"
    assert status["dashboard_profile"] == "prometheus_only"
    relative = Path("dashboards-prometheus-only") / "bioetl-test.json"
    source = tmp_path / "dashboard-models" / relative
    published = tmp_path / "grafana-data" / relative
    assert published.read_bytes() == source.read_bytes()
    assert not (published.parent / "retired.json").exists()
    source.write_text(
        '{"uid":"bioetl-test","title":"checkout changed"}', encoding="utf-8"
    )
    assert json.loads(published.read_text(encoding="utf-8"))["title"] == (
        "dashboards-prometheus-only"
    )


def test_bootstrap_selects_full_dashboard_profile_after_identity_match(
    tmp_path: Path,
) -> None:
    runtime_source_id = "a" * 64
    result, datasource_target, provider_target, status_file = _run_bootstrap_profile(
        tmp_path,
        runtime_source_id=runtime_source_id,
        ready=True,
    )

    assert result.returncode == 0, result.stderr
    assert "profile: full" in (provider_target / "bioetl.yaml").read_text(
        encoding="utf-8"
    )
    assert (datasource_target / "bioetl-ops-http.yml").exists()
    status = json.loads(status_file.read_text(encoding="utf-8"))
    assert status["ops_http"] == "ready"
    assert status["reason"] == "identity_matched"
    assert status["dashboard_profile"] == "full"
    service = Path("dashboards-adaptive/service/grafana-metrics.json")
    assert (tmp_path / "grafana-data" / service).read_bytes() == (
        tmp_path / "dashboard-models" / service
    ).read_bytes()


@pytest.mark.parametrize(
    "missing_model",
    [
        "dashboards-adaptive/bioetl-test.json",
        "dashboards-adaptive/service/grafana-metrics.json",
    ],
)
def test_bootstrap_refuses_to_start_with_an_incomplete_model_snapshot(
    tmp_path: Path, missing_model: str
) -> None:
    result, _, provider_target, status_file = _run_bootstrap_profile(
        tmp_path,
        runtime_source_id="unmanaged",
        ready=False,
        missing_dashboard_model=missing_model,
    )
    assert result.returncode == 1
    assert "has an unavailable model path" in result.stderr
    assert "dashboard model snapshot failed" in result.stderr
    assert not provider_target.exists()
    root = tmp_path / "grafana-data"
    assert sorted(file.name for file in root.glob("*/*.json")) == ["retired.json"] * 3
    assert json.loads(status_file.read_text(encoding="utf-8"))["dashboard_profile"] == (
        "failed"
    )


def test_bootstrap_strict_timeout_never_launches_late_recovery(tmp_path: Path) -> None:
    result, _, _, status_file = _run_bootstrap_profile(
        tmp_path, runtime_source_id="a" * 64, ready=False, require_ops=True
    )
    assert result.returncode == 1
    status = json.loads(status_file.read_text(encoding="utf-8"))
    assert status["ops_http"] == "failed"
    assert status["late_recovery_state"] == "disabled"
    assert not list((tmp_path / "bioetl-late-cutover").glob("*.lease"))


@pytest.mark.parametrize(
    (
        "require_ops",
        "ops_http_url",
        "runtime_source_id",
        "expected_reason",
        "expected_ops_http",
    ),
    [
        # Rejected input with JSON metacharacters (escape coverage).
        (
            False,
            f"http://{_BOOT_URL_ESCAPE_MARKER}.invalid:65535",
            "unmanaged",
            "invalid_ops_http_url",
            "deferred",
        ),
        (
            True,
            f"http://user:{_BOOT_URL_ESCAPE_MARKER}@host.invalid",
            "a" * 64,
            "invalid_ops_http_url",
            "failed",
        ),
        # Accepted URL shape: soft unmanaged skips late recovery; strict times out.
        (
            False,
            f"http://{_BOOT_URL_DIAG_MARKER.lower()}.invalid:65535",
            "unmanaged",
            "invalid_or_unmanaged_identity",
            "deferred",
        ),
        (
            True,
            f"http://{_BOOT_URL_DIAG_MARKER.lower()}.invalid:65535",
            "a" * 64,
            "identity_timeout_or_unreachable",
            "failed",
        ),
    ],
)
def test_bootstrap_status_omits_ops_http_url_and_stays_valid_json(
    tmp_path: Path,
    require_ops: bool,
    ops_http_url: str,
    runtime_source_id: str,
    expected_reason: str,
    expected_ops_http: str,
) -> None:
    """BOOT-URL: diagnostics keep reason/mode; raw URL and marker never leak."""
    result, _, _, status_file = _run_bootstrap_profile(
        tmp_path,
        runtime_source_id=runtime_source_id,
        ready=False,
        require_ops=require_ops,
        ops_http_url=ops_http_url,
    )

    combined = f"{result.stdout}\n{result.stderr}"
    assert _BOOT_URL_DIAG_MARKER not in combined
    assert _BOOT_URL_DIAG_MARKER.lower() not in combined
    assert _BOOT_URL_ESCAPE_MARKER not in combined
    assert "Ops HTTP URL=" not in combined

    raw_status = status_file.read_text(encoding="utf-8")
    assert _BOOT_URL_DIAG_MARKER not in raw_status
    assert _BOOT_URL_DIAG_MARKER.lower() not in raw_status
    assert _BOOT_URL_ESCAPE_MARKER not in raw_status
    assert '"ops_url"' not in raw_status
    status = json.loads(raw_status)
    assert "ops_url" not in status
    assert status["reason"] == expected_reason
    assert status["ops_http"] == expected_ops_http
    assert status["require_ops_http"] == ("1" if require_ops else "0")
    if require_ops:
        assert result.returncode == 1
    else:
        assert result.returncode == 0, combined
    # Schema-only report: approved keys, no raw configuration echo.
    approved = {
        "ops_http",
        "reason",
        "ops_url_valid",
        "require_ops_http",
        "expected_runtime_source_id_valid",
        "source_id_matched",
        "catalog_prepared",
        "dashboard_profile",
        "dashboard_reason",
        "prometheus",
        "ready_attempts",
        "ready_sleep_sec",
        "bootstrap_errors",
        "late_recovery_state",
        "late_recovery_source_id",
        "late_recovery_instance",
        "late_recovery_deadline",
    }
    assert set(status) == approved


@pytest.mark.parametrize("require_ops", ["0", "1"])
def test_bootstrap_status_round_trips_approved_strings(
    tmp_path: Path, require_ops: str
) -> None:
    """Exercise the serializer itself, including control bytes and empty fields."""
    source = Path("grafana/scripts/bootstrap-datasources.sh").read_text(
        encoding="utf-8"
    )
    definitions = source.split("# --- Always provision Prometheus first", 1)[0]
    value = 'quote" slash\\path ' + "".join(chr(i) for i in range(1, 32)) + "\n"
    result = subprocess.run(
        [_require_posix_sh(), "-s"],
        input=definitions + "\nwrite_bootstrap_status\n",
        cwd=tmp_path,
        env={
            **os.environ,
            "BIOETL_OPS_HTTP_URL": f"http://{_BOOT_URL_DIAG_MARKER}.invalid",
            "BIOETL_GRAFANA_BOOTSTRAP_STATUS_FILE": "status.json",
            "BIOETL_GRAFANA_REQUIRE_OPS_HTTP": require_ops,
            "BIOETL_GRAFANA_OPS_READY_SLEEP_SEC": value,
        },
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    raw_status = (tmp_path / "status.json").read_bytes().decode("utf-8")
    assert _BOOT_URL_DIAG_MARKER not in result.stdout + result.stderr + raw_status
    status = json.loads(raw_status)
    assert status["ready_sleep_sec"] == value
    assert status["require_ops_http"] == require_ops
    assert status["late_recovery_source_id"] == ""


def _run_late_recovery_case(tmp_path: Path, scenario: str) -> dict:
    """Execute production watcher functions with deterministic clock/HTTP/PID seams."""
    shell = _require_posix_sh()
    source = Path("grafana/scripts/bootstrap-datasources.sh").read_text(
        encoding="utf-8"
    )
    definitions = source.split("# --- Always provision Prometheus first", 1)[0]
    status_path = tmp_path / "status.json"
    clock_path = tmp_path / "clock"
    signals_path = tmp_path / "signals"
    clock_path.write_text("100", encoding="utf-8")
    harness = tmp_path / "watcher.sh"
    harness.write_text(
        definitions
        + r"""
LATE_RECOVERY_FOREGROUND=424242
LATE_RECOVERY_PROCESS_START=123
LATE_RECOVERY_INSTANCE="424242:123:test-boot"
LATE_RECOVERY_STARTED=100
LATE_RECOVERY_DEADLINE=$((LATE_RECOVERY_STARTED + LATE_RECOVERY_WINDOW))
case "${SCENARIO}" in unreachable|full_unhealthy|http_failed|catalog_pending) LATE_RECOVERY_DEADLINE=130 ;; esac
LATE_RECOVERY_LEASE_VALUE="424242 123 test-boot ${LATE_RECOVERY_DEADLINE}"
LATE_RECOVERY_STATE=waiting
IDENTITY_VALID=1
OPS_HTTP_STATE=deferred
OPS_HTTP_REASON=identity_timeout_or_unreachable
DASHBOARD_PROFILE=prometheus_only
OPS_READY_URL=http://bioetl:8000/ops/control-plane/ready
mkdir -p "${LATE_RECOVERY_ROOT}"
printf '%s' "${LATE_RECOVERY_LEASE_VALUE}" > "${LATE_RECOVERY_LEASE}"
case "${SCENARIO}" in
  claimed|claimed_nonexclusive|full|full_unhealthy|full_health_delayed|full_health_flap)
    mkdir "${LATE_RECOVERY_CLAIM}"
    : > "${LATE_RECOVERY_CLAIM}/owner"
    ;;
esac
if [ "${SCENARIO}" = claimed_nonexclusive ]; then
  mkdir() { command mkdir "$@" 2>/dev/null || true; }
fi
case "${SCENARIO}" in
  full|full_unhealthy|full_health_delayed|full_health_flap) LATE_RECOVERY_STATE=confirming_full; OPS_HTTP_STATE=ready; DASHBOARD_PROFILE=full ;;
esac
late_recovery_now() { read -r _time < "${CLOCK_PATH}" || true; printf '%s\n' "${_time}"; }
late_recovery_alive() { [ "${SCENARIO}" != stopped ]; }
sleep() {
  read -r _time < "${CLOCK_PATH}" || true
  _next=$((_time + $1))
  if [ "${SCENARIO}" = cold_start ]; then
    # Skip identical failed probes on Git Bash. Keep a real interval on
    # each side of the backoff, readiness and consecutive health boundaries.
    case "${_time}:$1" in
      100:5) _next=155 ;;
      160:30) _next=670 ;;
      700:30) _next=2050 ;;
      155:5|670:30|2050:30|2080:5|2085:5) ;;
      *) echo "unexpected delay $1 at ${_time}" >&2; exit 1 ;;
    esac
  fi
  printf '%s' "${_next}" > "${CLOCK_PATH}"
}
kill() { printf '%s %s\n' "$1" "$2" >> "${SIGNALS_PATH}"; [ "${SCENARIO}" != kill_failed ]; }
wget() {
  case "$*" in
    *api/health*)
      [ "${SCENARIO}" != full_unhealthy ] || return 1
      read -r _time < "${CLOCK_PATH}" || true
      case "${SCENARIO}" in
        cold_start) [ "${_time}" -ge 2080 ] || return 1 ;;
        health_delayed|full_health_delayed) [ "${_time}" -ge 120 ] || return 1 ;;
        health_flaps) [ "${_time}" -ne 105 ] || return 1 ;;
        health_flap|full_health_flap) [ "${_time}" -ge 110 ] && [ "${_time}" -ne 115 ] || return 1 ;;
      esac
      printf '%s' '{"database":"ok"}'
      ;;
    *)
      read -r _time < "${CLOCK_PATH}" || true
      _count=0
      [ ! -f "${CLOCK_PATH}.calls" ] || read -r _count < "${CLOCK_PATH}.calls" || true
      _count=$((_count + 1))
      printf '%s\n' "${_count}" > "${CLOCK_PATH}.calls"
      case "${SCENARIO}" in
        unreachable) return 1 ;;
        mismatch) printf '%s' '{"runtime_source_id":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}'; return ;;
        changed) if [ "${_count}" -ge 4 ]; then printf '%s' '{"runtime_source_id":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}'; return; fi ;;
        delayed) [ "${_time}" -ge 110 ] || return 1 ;;
        cold_start) [ "${_time}" -ge 700 ] || return 1 ;;
        deadline) printf '%s' "${LATE_RECOVERY_DEADLINE}" > "${CLOCK_PATH}" ;;
        catalog_delayed|catalog_pending)
          _prepared=false
          if [ "${SCENARIO}" = catalog_delayed ] && [ "${_time}" -ge 120 ]; then _prepared=true; fi
          printf '{"runtime_source_id":"%s","catalog_prepared":%s}' "${BIOETL_EXPECTED_RUNTIME_SOURCE_ID}" "${_prepared}"
          return ;;
      esac
      printf '{"runtime_source_id":"%s"}' "${BIOETL_EXPECTED_RUNTIME_SOURCE_ID}"
      [ "${SCENARIO}" != http_failed ] || return 1
      ;;
  esac
}
late_recovery_watch
""",
        encoding="utf-8",
    )
    env = os.environ.copy()
    env.update(
        {
            "BIOETL_GRAFANA_BOOTSTRAP_STATUS_FILE": str(status_path),
            "BIOETL_EXPECTED_RUNTIME_SOURCE_ID": "a" * 64,
            "CLOCK_PATH": str(clock_path),
            "SIGNALS_PATH": str(signals_path),
            "SCENARIO": scenario,
        }
    )
    result = subprocess.run(
        [shell, str(harness)], env=env, capture_output=True, text=True, timeout=15
    )
    assert result.returncode == 0, result.stderr
    return {
        "finished_at": int(clock_path.read_text(encoding="utf-8")),
        "status": json.loads(status_path.read_text(encoding="utf-8")),
        "signals": signals_path.read_text(encoding="utf-8").splitlines()
        if signals_path.exists()
        else [],
        "claim_exists": (
            tmp_path / "bioetl-late-cutover" / ("a" * 64 + ".claim")
        ).is_dir(),
        "lease_exists": (
            tmp_path / "bioetl-late-cutover" / ("a" * 64 + ".lease")
        ).exists(),
    }


@pytest.mark.parametrize(
    "scenario",
    [
        "health_delayed",
        "health_flap",
        "full_health_delayed",
        "full_health_flap",
        "catalog_delayed",
    ],
)
def test_late_recovery_waits_for_ten_seconds_of_consecutive_health(
    tmp_path: Path, scenario: str
) -> None:
    result = _run_late_recovery_case(tmp_path, scenario)
    assert result["finished_at"] == 130
    if scenario.startswith("full_"):
        assert result["status"]["late_recovery_state"] == "complete"
        assert result["signals"] == []
        assert not result["claim_exists"]
    else:
        assert result["status"]["late_recovery_state"] == "restart_requested"
        assert result["signals"] == ["-TERM 424242"]
        assert result["claim_exists"]


def test_late_recovery_survives_slow_docker_desktop_boot(tmp_path: Path) -> None:
    """Ops is ready after 10m, Grafana after 33m, then verify ten healthy seconds."""
    result = _run_late_recovery_case(tmp_path, "cold_start")
    assert result["finished_at"] == 2090
    assert result["signals"] == ["-TERM 424242"]
    assert result["status"]["late_recovery_state"] == "restart_requested"
    assert result["claim_exists"]
    assert not result["lease_exists"]


def test_late_recovery_restarts_saved_foreground_once_after_delayed_match(
    tmp_path: Path,
) -> None:
    result = _run_late_recovery_case(tmp_path, "delayed")
    assert result["signals"] == ["-TERM 424242"]
    assert result["status"]["late_recovery_state"] == "restart_requested"
    assert result["claim_exists"]
    assert not result["lease_exists"]


@pytest.mark.parametrize(
    ("scenario", "state"),
    [
        ("unreachable", "expired"),
        ("mismatch", "mismatch"),
        ("changed", "mismatch"),
        ("http_failed", "expired"),
        ("catalog_pending", "expired"),
        ("stopped", "stopped"),
        ("claimed", "blocked"),
        ("claimed_nonexclusive", "blocked"),
        ("deadline", "expired"),
    ],
)
def test_late_recovery_does_not_restart_without_proof(
    tmp_path: Path, scenario: str, state: str
) -> None:
    result = _run_late_recovery_case(tmp_path, scenario)
    assert result["signals"] == []
    assert result["status"]["late_recovery_state"] == state
    assert not result["lease_exists"]


@pytest.mark.parametrize(
    ("scenario", "cleared"), [("full", True), ("full_unhealthy", False)]
)
def test_late_recovery_claim_clears_only_after_full_health_and_identity(
    tmp_path: Path, scenario: str, cleared: bool
) -> None:
    result = _run_late_recovery_case(tmp_path, scenario)
    assert result["signals"] == []
    assert result["claim_exists"] is not cleared
    assert result["status"]["late_recovery_state"] == (
        "complete" if cleared else "expired"
    )


def test_late_recovery_failed_signal_preserves_claim(tmp_path: Path) -> None:
    result = _run_late_recovery_case(tmp_path, "kill_failed")
    assert result["signals"] == ["-TERM 424242"]
    assert result["claim_exists"]
    assert result["status"]["late_recovery_state"] == "failed"


def test_monitoring_compose_local_resource_budget() -> None:
    """Grafana+renderer must not reserve ~32 GiB peak on local hosts."""
    monitoring = _load_monitoring_compose()
    prom = monitoring["services"]["prometheus"]
    grafana = monitoring["services"]["grafana"]
    renderer = monitoring["services"]["renderer"]
    pushgateway = monitoring["services"]["pushgateway"]

    assert prom["mem_limit"] == "3g"
    assert prom.get("memswap_limit") == "3g"
    prom_env = prom.get("environment") or []
    assert any("GOMEMLIMIT=" in str(item) for item in prom_env)
    assert any("GOGC=" in str(item) for item in prom_env)
    prom_cmd = prom.get("command") or []
    assert "--query.max-concurrency=2" in prom_cmd
    assert "--storage.tsdb.retention.size=2GB" in prom_cmd
    assert grafana["mem_limit"] == "2g"
    assert renderer["mem_limit"] == "3g"
    assert pushgateway["mem_limit"] == "512m"
    assert renderer["shm_size"] == "512mb"
    assert (
        "RENDERING_CLUSTERING_MAX_CONCURRENCY="
        "${GRAFANA_IMAGE_RENDERER_MAX_CONCURRENCY:-1}" in renderer["environment"]
    )
    assert (
        "GOMEMLIMIT=${GRAFANA_IMAGE_RENDERER_GOMEMLIMIT:-1GiB}"
        in renderer["environment"]
    )
    assert (
        "BIOETL_GRAFANA_REQUIRE_OPS_HTTP=${BIOETL_GRAFANA_REQUIRE_OPS_HTTP:-0}"
        in grafana["environment"]
    )


def test_bootstrap_validates_ops_http_url_before_probe() -> None:
    content = Path("grafana/scripts/bootstrap-datasources.sh").read_text(
        encoding="utf-8"
    )
    fn_idx = content.index("is_valid_ops_http_url()")
    gate_idx = content.index('if is_valid_ops_http_url "${BIOETL_OPS_HTTP_URL}"')
    wget_idx = content.index('wget -qO- -T 3 "${OPS_READY_URL}"')
    assert fn_idx < gate_idx < wget_idx


@pytest.mark.parametrize(
    ("scenario", "earliest"), [("health_delayed", 130), ("health_flaps", 120)]
)
def test_late_recovery_requires_ten_continuous_healthy_seconds(
    tmp_path: Path, scenario: str, earliest: int
) -> None:
    result = _run_late_recovery_case(tmp_path, scenario)
    assert result["signals"] == ["-TERM 424242"]
    assert result["finished_at"] >= earliest


def test_readme_tracks_managed_grafana_image_and_provisioning() -> None:
    """Check operator instructions against the shipped image and Compose defaults."""
    readme = Path("grafana/README.md").read_text(encoding="utf-8")
    managed = json.loads(
        Path("grafana/tooling/router-v7-bridge/managed-image.json").read_bytes()
    )
    service = _load_monitoring_compose()["services"]["grafana"]
    version = managed["grafana_version"]
    assert service["image"] == managed["image"]
    assert f"[Grafana {version}](tooling/router-v7-bridge/managed-image.json)" in readme
    section = readme.split("### 4.1 ", 1)[1].split("**Metrics emission topology", 1)[0]
    assert f"Управляемый образ Grafana {version} — `{service['image']}`" in section
    assert f"`{service['ports'][0]}`" in section

    expected = set()
    for mount in service["volumes"]:
        if mount.startswith("${"):
            mount = mount.split(":-", 1)[1].replace("}:", ":", 1)
        source, target, *mode = mount.split(":")
        expected.add((source, target, mode[0] if mode else "rw"))
    rows = {
        tuple(cell.strip(" `") for cell in line.strip("|").split("|"))
        for line in section.splitlines()
        if line.startswith("| `")
    }
    assert rows == expected
    for obsolete in (
        "datasources-tracing",
        "monitoring-tracing-up",
        "--profile tracing",
        "BIOETL_ENABLE_TRACING_DATASOURCES",
        "mirror.gcr.io/grafana/grafana:",
    ):
        assert obsolete not in readme


def test_readme_tracks_snapshot_paths_for_each_grafana_profile() -> None:
    readme = Path("grafana/README.md").read_text(encoding="utf-8")
    for provider in Path("grafana/provisioning").glob("dashboards*/bioetl.yaml"):
        config = yaml.safe_load(provider.read_bytes())
        directories = {
            Path(item["options"]["path"]).parent.as_posix()
            for item in config["providers"]
            if "/service/" not in item["options"]["path"]
        }
        (directory,) = directories
        assert f"| `./{provider.parent.as_posix()}` | `{directory}` |" in readme
    assert "dashboard_profile=full" in readme
    assert "dashboard_profile=prometheus_only" in readme
    assert "BIOETL_GRAFANA_REQUIRE_OPS_HTTP=1" in readme


@pytest.mark.parametrize("ops_ready", [False, True])
def test_static_fallback_notices_identify_the_reason(
    tmp_path: Path, ops_ready: bool
) -> None:
    result, _, _, status_file = _run_bootstrap_profile(
        tmp_path,
        runtime_source_id="a" * 64 if ops_ready else "unmanaged",
        ready=ops_ready,
        fail_copy="*/provider-full/bioetl.yaml" if ops_ready else None,
    )
    assert result.returncode == 0, result.stderr
    status = json.loads(status_file.read_text(encoding="utf-8"))
    assert status["dashboard_profile"] == "prometheus_only"
    assert status["ops_http"] == ("ready" if ops_ready else "deferred")
    models = list(
        (tmp_path / "grafana-data" / "dashboards-prometheus-only").glob("bioetl-*.json")
    )
    models = [model for model in models if model.name != "bioetl-test.json"]
    assert len(models) == 5
    for model in models:
        payload = json.loads(model.read_text(encoding="utf-8"))
        panel = payload["panels"][0]
        content = panel["options"]["content"]
        assert panel["type"] == "text" and not panel.get("targets")
        assert status["dashboard_reason"] in content
        assert (
            "Ops HTTP is ready" if ops_ready else "Ops HTTP datasource is unavailable"
        ) in content

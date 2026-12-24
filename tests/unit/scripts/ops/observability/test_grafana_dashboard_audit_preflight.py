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
"""Unit contracts for Grafana dashboard audit preflight readiness."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.ops.observability.grafana import (
    check_grafana_dashboard_audit_preflight as preflight,
)

pytestmark = pytest.mark.unit


def test_native_browser_zoom_is_reflow_evidence() -> None:
    state = {
        "requestedZoom": 200,
        "actualKiosk": "full",
        "cssZoom": "1",
        "zoomEmulation": None,
        "zoomMethod": (
            "chrome.tabs.setZoom/getZoom; native content viewport; no device emulation"
        ),
        "layoutViewport": {"width": 683, "height": 384},
    }
    assert (
        preflight._browser_state_error(
            "bioetl-overview-v2",
            state,
            requested_zoom=200,
            requested_kiosk="full",
        )
        is None
    )
    state["zoomMethod"] = ""
    assert (
        preflight._browser_state_error(
            "bioetl-overview-v2",
            state,
            requested_zoom=200,
            requested_kiosk="full",
        )
        == "render manifest dashboard bioetl-overview-v2 lacks reflow zoom evidence"
    )


def test_forbidden_default_password_is_empty() -> None:
    assert preflight.DEFAULT_GRAFANA_PASSWORD == ""


def test_resolve_grafana_password_prefers_runtime_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GF_SECURITY_ADMIN_PASSWORD", raising=False)
    monkeypatch.delenv("GRAFANA_PASSWORD", raising=False)
    monkeypatch.delenv("GRAFANA_ADMIN_PASSWORD", raising=False)
    assert preflight._resolve_grafana_password() == ""

    monkeypatch.setenv("GRAFANA_PASSWORD", "from-grafana-password")
    assert preflight._resolve_grafana_password() == "from-grafana-password"

    monkeypatch.setenv("GF_SECURITY_ADMIN_PASSWORD", "from-gf-security")
    assert preflight._resolve_grafana_password() == "from-gf-security"


def test_main_fails_closed_without_credentials(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("GF_SECURITY_ADMIN_PASSWORD", raising=False)
    monkeypatch.delenv("GRAFANA_PASSWORD", raising=False)
    monkeypatch.delenv("GRAFANA_ADMIN_PASSWORD", raising=False)
    monkeypatch.delenv("GRAFANA_SERVICE_ACCOUNT_TOKEN", raising=False)

    code = preflight.main(
        [
            "--json",
            "--skip-screenshot-check",
        ]
    )
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert code == preflight.EXIT_CREDENTIALS
    assert payload["checks"][0]["name"] == "credentials"
    assert payload["checks"][0]["status"] == "error"


def test_exit_code_mapping_is_distinct_per_failure_class() -> None:
    assert (
        preflight._exit_code_for_checks(
            [preflight.PreflightCheck("grafana", "error", "down")]
        )
        == preflight.EXIT_GRAFANA_HEALTH
    )
    assert (
        preflight._exit_code_for_checks(
            [preflight.PreflightCheck("grafana-render-auth", "error", "401")]
        )
        == preflight.EXIT_RENDER_AUTH
    )
    assert (
        preflight._exit_code_for_checks(
            [preflight.PreflightCheck("playwright-runtime", "error", "browser")]
        )
        == preflight.EXIT_PLAYWRIGHT
    )
    assert (
        preflight._exit_code_for_checks(
            [preflight.PreflightCheck("bioetl-prometheus-target", "error", "down")]
        )
        == preflight.EXIT_BIOETL_TARGET
    )
    assert (
        preflight._exit_code_for_checks(
            [
                preflight.PreflightCheck(
                    "bioetl-control-plane-source", "error", "mismatch"
                )
            ]
        )
        == preflight.EXIT_BIOETL_SOURCE
    )
    assert (
        preflight._exit_code_for_checks(
            [preflight.PreflightCheck("ops-http-bootstrap", "error", "deferred")]
        )
        == preflight.EXIT_OPS_HTTP_BOOTSTRAP
    )
    assert (
        preflight._exit_code_for_checks(
            [preflight.PreflightCheck("ops-http-datasource", "error", "404")]
        )
        == preflight.EXIT_OPS_HTTP_BOOTSTRAP
    )


def test_retired_quarantine_does_not_mask_missing_screenshot_exit_code(
    tmp_path: Path,
) -> None:
    screenshot = preflight._check_screenshot_artifacts(tmp_path)
    retired = preflight.PreflightCheck("quarantine-explorer", "not_applicable", "")
    assert screenshot.status == "error"
    assert "rerender-grafana before the full preflight" in screenshot.detail
    assert "--skip-screenshot-check" in screenshot.detail
    assert preflight._exit_code_for_checks([retired, screenshot]) == (
        preflight.EXIT_SCREENSHOTS
    )


def test_ops_http_bootstrap_deferred_is_error() -> None:
    check = preflight.classify_ops_http_bootstrap(
        {"ops_http": "deferred", "reason": "identity_mismatch"}
    )
    assert check.name == "ops-http-bootstrap"
    assert check.status == "error"
    assert "deferred" in check.detail


def test_ops_http_bootstrap_ready_is_ok() -> None:
    check = preflight.classify_ops_http_bootstrap(
        {"ops_http": "ready", "reason": "identity_matched"}
    )
    assert check.status == "ok"


def test_ops_http_datasource_missing_uid_is_error() -> None:
    check = preflight.classify_ops_http_datasource_uid(http_status=404, payload=None)
    assert check.name == "ops-http-datasource"
    assert check.status == "error"
    assert "404" in check.detail


def test_ops_http_datasource_present_is_ok() -> None:
    check = preflight.classify_ops_http_datasource_uid(
        http_status=200,
        payload={
            "uid": "bioetl-ops-http",
            "type": "yesoreyeram-infinity-datasource",
        },
    )
    assert check.status == "ok"


def test_panel_3010_terminal_contract_documents_playwright_states() -> None:
    check = preflight.classify_panel_3010_terminal_contract()
    assert check.status == "ok"
    assert "valid-empty" in check.detail
    assert "TREE_MISSING" in check.detail
    assert "explicit-error" in check.detail
    assert "--fallback playwright" in check.detail


def test_bioetl_prometheus_target_check_requires_up_health(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _ok_targets(_url: str, _timeout: float) -> dict[str, object]:
        return {
            "data": {
                "activeTargets": [
                    {
                        "health": "down",
                        "scrapeUrl": "http://bioetl:8000/metrics",
                        "labels": {"job": "bioetl", "instance": "bioetl:8000"},
                        "lastError": "connection refused",
                    }
                ]
            }
        }

    monkeypatch.setattr(preflight, "_fetch_json", _ok_targets)
    check = preflight._check_bioetl_prometheus_target(
        prometheus_base_url="http://localhost:9090",
        timeout_seconds=1.0,
    )
    assert check.name == "bioetl-prometheus-target"
    assert check.status == "error"
    assert "not UP" in check.detail


def test_bioetl_prometheus_target_check_passes_when_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _ok_targets(_url: str, _timeout: float) -> dict[str, object]:
        return {
            "data": {
                "activeTargets": [
                    {
                        "health": "up",
                        "scrapeUrl": "http://bioetl:8000/metrics",
                        "labels": {"job": "bioetl", "instance": "bioetl:8000"},
                        "lastError": "",
                    }
                ]
            }
        }

    monkeypatch.setattr(preflight, "_fetch_json", _ok_targets)
    check = preflight._check_bioetl_prometheus_target(
        prometheus_base_url="http://localhost:9090",
        timeout_seconds=1.0,
    )
    assert check.status == "ok"


def test_bioetl_control_plane_source_rejects_mismatched_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        preflight,
        "_fetch_json",
        lambda _url, _timeout: {"runtime_source_id": "b" * 64},
    )

    check = preflight._check_bioetl_control_plane_source(
        ops_http_base_url="http://localhost:8000",
        expected_runtime_source_id="a" * 64,
        timeout_seconds=1.0,
    )

    assert check.status == "error"
    assert "another checkout" in check.detail


def test_bioetl_control_plane_source_accepts_matching_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_id = "a" * 64
    monkeypatch.setattr(
        preflight,
        "_fetch_json",
        lambda _url, _timeout: {"runtime_source_id": source_id},
    )

    check = preflight._check_bioetl_control_plane_source(
        ops_http_base_url="http://localhost:8000",
        expected_runtime_source_id=source_id,
        timeout_seconds=1.0,
    )

    assert check.status == "ok"


def test_expected_source_identity_prefers_computed_runtime_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stale_process_identity = "f" * 64
    monkeypatch.setenv("BIOETL_RUNTIME_SOURCE_ID", stale_process_identity)

    resolution = preflight._resolve_expected_runtime_source_identity()

    assert resolution.source == "runtime_root"
    assert resolution.value is not None
    assert resolution.value != stale_process_identity
    assert "process_environment" in resolution.conflicts
    assert resolution.state == "foreign"


def test_control_plane_source_fails_before_http_when_expected_resolution_foreign(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        preflight,
        "_fetch_json",
        lambda *_args, **_kwargs: pytest.fail("HTTP must not be queried"),
    )

    check = preflight._check_bioetl_control_plane_source(
        ops_http_base_url="http://localhost:8000",
        expected_runtime_source_id="a" * 64,
        expected_resolution_state="foreign",
        timeout_seconds=1.0,
    )

    assert check.status == "error"
    assert "not aligned: foreign" in check.detail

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

import hashlib
import json
from pathlib import Path

import pytest

from scripts.ops.observability.grafana import (
    check_grafana_dashboard_audit_preflight as preflight,
)
from scripts.ops.observability.grafana import (
    rerender_grafana_screenshots as rerender,
)
from scripts.ops.observability.grafana import (
    run_grafana_render_matrix as render_matrix,
)

pytestmark = pytest.mark.unit


def _layout_manifest(expanded: bool) -> tuple[dict, dict]:
    panel = {"id": 1, "type": "table", "gridPos": {"y": 0}}
    child = {"id": 3, "type": "table", "gridPos": {"y": 19}}
    source = {
        "one": {
            "panels": [
                panel,
                {
                    "id": 2,
                    "type": "row",
                    "title": "Details",
                    "collapsed": True,
                    "panels": [child],
                },
            ]
        }
    }
    measured = {
        "id": 1,
        "status": "ok",
        "missing": False,
        "clientHeight": 100,
        "scrollHeight": 100,
        "clientWidth": 300,
        "scrollWidth": 300,
        "bbox": {"x": 16, "y": 80, "width": 300, "height": 132},
        "fold": 768,
        "enforceFold": not expanded,
    }
    dashboard = {
        "uid": "one",
        "panelContainment": {"panels": [measured]},
        "layoutFit": {
            "cssViewport": {"width": 1366, "height": 768},
            "devicePixelRatio": 1,
            "fold": 768,
        },
        "preCaptureTerminalStateValidation": {
            "status": "ok",
            "panelStates": [{"id": 1}],
        },
        "rowExpansion": [{"title": "Details", "clicked": True}],
        "scrollCapture": {
            "tiles": [{"panels": [{"panel": "panel-1"}, {"panel": "panel-3"}]}]
        },
    }
    if expanded:
        dashboard["preCaptureTerminalStateValidation"]["panelStates"].append({"id": 3})
    return {
        "requested": {
            "viewport": {"width": 1366, "height": 768},
            "browser_zoom": 100,
            "capture_surface": "full" if expanded else "viewport",
        },
        "expand_collapsed_rows": expanded,
        "dashboards": [dashboard],
    }, source


@pytest.mark.parametrize("expanded", [False, True])
def test_layout_surface_requires_its_own_panel_scope(expanded: bool) -> None:
    manifest, source = _layout_manifest(expanded)
    assert (
        preflight.validate_layout_surface(
            manifest, source_models=source, expanded=expanded
        )
        == []
    )
    assert preflight.validate_layout_surface(
        manifest, source_models=source, expanded=not expanded
    )


@pytest.mark.parametrize("defect", ["missing", "overflow", "fold", "unmeasured_fold"])
def test_layout_first_viewport_rejects_missing_or_uncontained_panel(
    defect: str,
) -> None:
    manifest, source = _layout_manifest(False)
    dashboard = manifest["dashboards"][0]
    panel = dashboard["panelContainment"]["panels"][0]
    if defect == "missing":
        dashboard["panelContainment"]["panels"].clear()
    elif defect == "overflow":
        panel["scrollHeight"] = 110
    elif defect == "fold":
        panel["bbox"]["y"] = 700
    else:
        panel["enforceFold"] = False
    assert preflight.validate_layout_surface(
        manifest, source_models=source, expanded=False
    )


def test_layout_straddle_keeps_other_viewport_constraints() -> None:
    manifest, source = _layout_manifest(False)
    dashboard = manifest["dashboards"][0]
    uid = "bioetl-run-explorer-v1"
    dashboard["uid"] = uid
    source[uid] = source.pop("one")
    source[uid]["panels"][0]["id"] = 3010
    dashboard["preCaptureTerminalStateValidation"]["panelStates"][0]["id"] = 3010
    panel = dashboard["panelContainment"]["panels"][0]
    panel["id"] = 3010
    panel["bbox"]["height"] = 900
    assert (
        preflight.validate_layout_surface(
            manifest, source_models=source, expanded=False
        )
        == []
    )
    panel["bbox"]["y"] = 800
    assert preflight.validate_layout_surface(
        manifest, source_models=source, expanded=False
    )
    panel["bbox"]["y"] = 150
    panel["bbox"]["x"] = 1200
    assert preflight.validate_layout_surface(
        manifest, source_models=source, expanded=False
    )
    panel["bbox"]["x"] = 16
    panel["scrollHeight"] = 110
    assert preflight.validate_layout_surface(
        manifest, source_models=source, expanded=False
    )


@pytest.mark.parametrize("defect", ["row", "tile", "terminal"])
def test_layout_expanded_requires_rows_and_observed_descendants(defect: str) -> None:
    manifest, source = _layout_manifest(True)
    dashboard = manifest["dashboards"][0]
    if defect == "row":
        dashboard["rowExpansion"][0]["clicked"] = False
    elif defect == "tile":
        dashboard["scrollCapture"]["tiles"][0]["panels"].pop()
    else:
        dashboard["preCaptureTerminalStateValidation"]["panelStates"].pop()
    assert preflight.validate_layout_surface(
        manifest, source_models=source, expanded=True
    )


@pytest.mark.parametrize("write_manifest", [True, False])
def test_selected_layout_matrix_binds_immutable_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, write_manifest: bool
) -> None:
    captured: list[list[str]] = []

    def render(argv: list[str]) -> int:
        captured.append(list(argv))
        if write_manifest:
            root = Path(argv[argv.index("--output-dir") + 1])
            root.mkdir(parents=True)
            immutable = "render-manifest--full-set--unit.json"
            raw = json.dumps({"immutable_manifest": immutable})
            (root / "render-manifest.json").write_text(raw)
            (root / immutable).write_text(raw)
        return 0

    monkeypatch.setattr(render_matrix.rerender, "main", render)
    result = render_matrix.main(
        [
            "--output-dir",
            str(tmp_path),
            "--range-from",
            "1000",
            "--range-to",
            "2000",
            "--profiles",
            "1366x768-dark",
            "--no-include-kiosk",
            "--dashboard-profile",
            "adaptive",
        ]
    )
    manifest = json.loads((tmp_path / "matrix-manifest.json").read_text())
    assert result == (0 if write_manifest else 1)
    assert manifest["scope"] == "selected-profiles"
    assert manifest["dashboard_profile"] == "adaptive"
    assert manifest["consistency"]["status"] == "not-applicable"
    assert captured
    assert captured[0][captured[0].index("--dashboard-profile") + 1] == "adaptive"
    if write_manifest:
        profile = manifest["profiles"][0]
        assert (
            profile["manifest_sha256"]
            == hashlib.sha256(Path(profile["manifest"]).read_bytes()).hexdigest()
        )


def _png(width: int = 1024, height: int = 900) -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        + b"\x00\x00\x00\rIHDR"
        + width.to_bytes(4, "big")
        + height.to_bytes(4, "big")
    )


def _manifest(*, classification: str = "incomplete") -> dict[str, object]:
    return {
        "engine": "playwright",
        "expand_collapsed_rows": True,
        "requested": {
            "viewport": {"width": 1024, "height": 2200},
            "theme": "light",
        },
        "terminal_state_validation": {
            "status": "ok",
            "dashboards": {"bioetl-overview-v2": "ok"},
        },
        "dashboards": [
            {
                "uid": "bioetl-overview-v2",
                "file": "bioetl-overview-v2.png",
                "renderStatus": "rendered",
                "actualViewport": {"width": 1024, "height": 1900},
                "actualTheme": "light",
                "typographyValidation": {
                    "status": "ok",
                    "bodyMinimumPx": 16.0,
                    "panelTitleMinimumPx": 14.0 * 4.0 / 3.0,
                    "grafanaBodyMinimumPx": 12.0,
                    "grafanaPanelTitleMinimumPx": 14.0,
                    "violations": [],
                },
                "terminalStateValidation": {
                    "status": "ok",
                    "checkedPanelCount": 1,
                    "requiredPanelCount": 1,
                    "panelStates": [{"id": 1, "classification": classification}],
                },
            }
        ],
    }


def _bind_provenance(tmp_path: Path, manifest: dict[str, object]) -> None:
    source = rerender._dashboard_source_by_uid()["bioetl-overview-v2"]
    dashboards = manifest["dashboards"]
    assert isinstance(dashboards, list)
    dashboard = dashboards[0]
    assert isinstance(dashboard, dict)
    dashboard["dashboardSource"] = source
    dashboard["browserState"] = {
        "requestedZoom": 100,
        "cssZoom": "1",
        "actualKiosk": "off",
    }
    requested = manifest["requested"]
    assert isinstance(requested, dict)
    requested.update({"browser_zoom": 100, "kiosk_mode": "off"})
    manifest.update(
        {
            "capture_id": "unit-capture",
            "manifest_kind": "selected-subset",
            "immutable_manifest": (
                "render-manifest--selected-subset--unit-capture.json"
            ),
            "file_count": 1,
            "file_set": ["bioetl-overview-v2.png"],
            "source": {
                "commit_sha": "a" * 40,
                "working_tree_dirty": False,
                "dashboards": {"bioetl-overview-v2": source},
            },
            "capture_context": {
                "time_range": {
                    "from": "now-12h",
                    "to": "now",
                    "timezone": "UTC",
                },
                "variables": {
                    "workflow": "",
                    "pipeline": "",
                    "run_type": "",
                    "run_id": "",
                },
                "row_state": {"expand_collapsed_rows": True},
            },
        }
    )
    text = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    (tmp_path / "render-manifest.json").write_text(text, encoding="utf-8")
    (tmp_path / str(manifest["immutable_manifest"])).write_text(text, encoding="utf-8")


@pytest.mark.parametrize("mutation", ["digest", "path", "missing", "changed"])
def test_source_binding_rejects_stale_or_misbound_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mutation: str
) -> None:
    relative = Path("grafana/dashboards/bioetl-overview-v2.json")
    source_file = tmp_path / relative
    source_file.parent.mkdir(parents=True)
    source_file.write_text('{"uid":"bioetl-overview-v2","version":1}', encoding="utf-8")
    source = {
        "path": relative.as_posix(),
        "sha256": hashlib.sha256(source_file.read_bytes()).hexdigest(),
        "version": 1,
    }
    monkeypatch.setattr(preflight, "_REPO_ROOT", tmp_path)
    assert (
        preflight._dashboard_source_error("bioetl-overview-v2", source, source) is None
    )
    if mutation == "digest":
        source["sha256"] = "0" * 64
    elif mutation == "path":
        source["path"] = "grafana/dashboards/bioetl-dq-v2.json"
    elif mutation == "missing":
        source_file.unlink()
    else:
        source_file.write_text(
            '{"uid":"bioetl-overview-v2","version":2}', encoding="utf-8"
        )
    assert (
        preflight._dashboard_source_error("bioetl-overview-v2", source, source)
        is not None
    )


def test_git_capture_keeps_commit_when_dirty_probe_times_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(rerender, "_repo_root", lambda: tmp_path)

    def check_output(command: list[str], **_kwargs: object) -> str:
        if command[1:3] == ["rev-parse", "HEAD"]:
            return f"{'c' * 40}\n"
        raise rerender.subprocess.TimeoutExpired(command, timeout=15)

    monkeypatch.setattr(rerender.subprocess, "check_output", check_output)

    assert rerender._git_capture_source() == {
        "commit_sha": "c" * 40,
        "working_tree_dirty": None,
    }


@pytest.mark.parametrize(
    "classification", ["telemetry-absent", "not-applicable", "incomplete"]
)
def test_manifest_accepts_explicit_terminal_evidence_gaps(
    classification: str,
) -> None:
    error = preflight._validate_manifest_render_contract(
        _manifest(classification=classification),
        expected_uids=("bioetl-overview-v2",),
        expected_panel_ids={"bioetl-overview-v2": (1,)},
    )

    assert error is None


def test_manifest_accepts_and_validates_optional_fixture_state_provenance(
    tmp_path: Path,
) -> None:
    manifest = _manifest()
    _bind_provenance(tmp_path, manifest)
    capture_context = manifest["capture_context"]
    assert isinstance(capture_context, dict)
    fixture_state = rerender._fixture_state_evidence_from_path(
        rerender._repo_root() / "tests/fixtures/grafana/dashboard_states/INDEX.json"
    )
    capture_context["fixture_state"] = fixture_state

    dashboards = manifest["dashboards"]
    assert isinstance(dashboards, list)
    dashboard = dashboards[0]
    assert isinstance(dashboard, dict)
    indexed_dashboards = {"bioetl-overview-v2": dashboard}
    (tmp_path / "bioetl-overview-v2.png").write_bytes(_png())
    assert (
        preflight._validate_manifest_provenance(
            manifest,
            expected_uids=("bioetl-overview-v2",),
            dashboards=indexed_dashboards,
            screenshot_dir=tmp_path,
        )
        is None
    )

    capture_context["fixture_state"] = {**fixture_state, "sha256": "f" * 64}
    assert (
        preflight._validate_manifest_provenance(
            manifest,
            expected_uids=("bioetl-overview-v2",),
            dashboards=indexed_dashboards,
            screenshot_dir=tmp_path,
        )
        == "render manifest fixture-state SHA does not match registry"
    )

    capture_context["fixture_state"] = {**fixture_state, "cases": ["ok"]}
    assert (
        preflight._validate_manifest_provenance(
            manifest,
            expected_uids=("bioetl-overview-v2",),
            dashboards=indexed_dashboards,
            screenshot_dir=tmp_path,
        )
        == "render manifest fixture-state cases do not match registry"
    )

    capture_context["fixture_state"] = {
        **fixture_state,
        "path": "../outside/INDEX.json",
    }
    assert (
        preflight._validate_manifest_provenance(
            manifest,
            expected_uids=("bioetl-overview-v2",),
            dashboards=indexed_dashboards,
            screenshot_dir=tmp_path,
        )
        == "render manifest fixture-state path is outside repository root"
    )


def test_manifest_requires_expanded_rows_and_exact_panel_coverage() -> None:
    manifest = _manifest()
    manifest["expand_collapsed_rows"] = False

    expansion_error = preflight._validate_manifest_render_contract(
        manifest,
        expected_uids=("bioetl-overview-v2",),
        expected_panel_ids={"bioetl-overview-v2": (1,)},
    )

    assert expansion_error == "render manifest must prove expand_collapsed_rows=true"

    manifest["expand_collapsed_rows"] = True
    coverage_error = preflight._validate_manifest_render_contract(
        manifest,
        expected_uids=("bioetl-overview-v2",),
        expected_panel_ids={"bioetl-overview-v2": (1, 2)},
    )

    assert coverage_error is not None
    assert "panel coverage drift" in coverage_error


def test_manifest_binds_panel_evidence_to_png_hash_and_dimensions(
    tmp_path: Path,
) -> None:
    screenshot = tmp_path / "bioetl-overview-v2.png"
    screenshot.write_bytes(_png())
    manifest = _manifest(classification="healthy")
    dashboards = manifest["dashboards"]
    assert isinstance(dashboards, list)
    dashboard = dashboards[0]
    assert isinstance(dashboard, dict)
    dashboard["screenshotEvidence"] = {
        "file": screenshot.name,
        "bytes": screenshot.stat().st_size,
        "width": 1024,
        "height": 900,
        "sha256": hashlib.sha256(screenshot.read_bytes()).hexdigest(),
    }
    _bind_provenance(tmp_path, manifest)

    error = preflight._validate_manifest_render_contract(
        manifest,
        expected_uids=("bioetl-overview-v2",),
        expected_panel_ids={"bioetl-overview-v2": (1,)},
        screenshot_dir=tmp_path,
    )

    assert error is None

    evidence = dashboard["screenshotEvidence"]
    assert isinstance(evidence, dict)
    evidence["sha256"] = "0" * 64
    hash_error = preflight._validate_manifest_render_contract(
        manifest,
        expected_uids=("bioetl-overview-v2",),
        expected_panel_ids={"bioetl-overview-v2": (1,)},
        screenshot_dir=tmp_path,
    )

    assert hash_error is not None
    assert "sha256 drift" in hash_error


def test_immutable_manifest_rejects_occurrence_overwrite(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config = rerender.RenderConfig(
        base_url="http://localhost:3000",
        username="admin",
        password="",
        service_account_token="",
        output_dir=tmp_path,
        width=1024,
        height=900,
        timeout_seconds=30,
        selected_uids=("bioetl-overview-v2",),
        fallback="playwright",
        occurrence_id="same-occurrence",
    )
    monkeypatch.setattr(
        rerender,
        "_dashboard_source_by_uid",
        lambda *_: {
            "bioetl-overview-v2": {
                "path": "grafana/dashboards/bioetl-overview-v2.json",
                "sha256": "b" * 64,
                "version": 1,
            },
            "other": {
                "path": "grafana/dashboards/other.json",
                "sha256": "c" * 64,
                "version": 1,
            },
        },
    )
    monkeypatch.setattr(
        rerender,
        "_git_capture_source",
        lambda: {"commit_sha": "a" * 40, "working_tree_dirty": False},
    )
    payload: dict[str, object] = {
        "dashboards": [{"uid": "bioetl-overview-v2", "file": "bioetl-overview-v2.png"}]
    }

    rerender._finalize_manifest(config, payload)
    with pytest.raises(FileExistsError):
        rerender._finalize_manifest(config, payload)


def test_playwright_retry_gate_rejects_unbound_or_dimension_drifted_png(
    tmp_path: Path,
) -> None:
    screenshot = tmp_path / "bioetl-overview-v2.png"
    screenshot.write_bytes(_png())
    config = rerender.RenderConfig(
        base_url="http://localhost:3000",
        username="admin",
        password="changeme",
        service_account_token="",
        output_dir=tmp_path,
        width=1024,
        height=2200,
        timeout_seconds=30.0,
        selected_uids=("bioetl-overview-v2",),
        fallback="playwright",
    )
    dashboard = {
        "uid": "bioetl-overview-v2",
        "file": screenshot.name,
        "renderStatus": "rendered",
        "renderedPanelCount": 1,
    }
    manifest: dict[str, object] = {"dashboards": [dashboard]}

    missing_error = rerender._playwright_manifest_screenshot_problem(config, manifest)

    assert missing_error is not None
    assert "lacks screenshotEvidence" in missing_error

    dashboard["screenshotEvidence"] = {
        "file": screenshot.name,
        "bytes": screenshot.stat().st_size,
        "width": 1600,
        "height": 900,
    }
    dimension_error = rerender._playwright_manifest_screenshot_problem(config, manifest)

    assert dimension_error is not None
    assert "dimension evidence drift" in dimension_error


def test_render_matrix_covers_standard_full_repeat_and_kiosk_profiles() -> None:
    names = {profile.name for profile in render_matrix.build_profiles()}

    assert names == {
        "900x768-dark",
        "900x768-light",
        "1366x768-dark",
        "1366x768-light",
        "1440x900-dark",
        "1440x900-light",
        "1920x1080-dark",
        "1920x1080-light",
        "1440x900-dark-full",
        "1366x768-dark-full",
        "1366x768-light-full",
        "1440x900-light-full",
        "1920x1080-dark-full",
        "1920x1080-light-full",
        "1440x900-dark-repeat",
        "1366x768-dark-zoom-200",
        "1366x768-light-zoom-200",
        "2560x1440-dark-kiosk",
        "2560x1440-light-kiosk",
        "3840x2160-dark-kiosk",
        "3840x2160-light-kiosk",
    }
    narrow = {
        profile.name: profile
        for profile in render_matrix.build_profiles()
        if profile.name in {"900x768-dark", "900x768-light"}
    }
    assert narrow["900x768-dark"].capture_surface == "viewport"
    assert narrow["900x768-light"].capture_surface == "viewport"
    assert narrow["900x768-dark"].width == 900
    assert narrow["900x768-dark"].height == 768


def test_operator_header_matrix_covers_320_base_combinations() -> None:
    profiles = render_matrix.build_operator_header_profiles()
    assert len(profiles) == 32
    assert {profile.width for profile in profiles} == {1280, 1440, 1920, 2560}
    assert {profile.browser_zoom for profile in profiles} == {100, 125, 150, 200}
    assert {profile.theme for profile in profiles} == {"dark", "light"}
    assert all(profile.capture_surface == "viewport" for profile in profiles)
    assert render_matrix.OPERATOR_HEADER_BASE_COMBINATIONS == 320
    parsed = render_matrix._parse_args(
        [
            "--range-from",
            "1",
            "--range-to",
            "2",
            "--matrix",
            "operator-header-v3",
            "--dashboard-profile",
            "both",
            "--adaptive-base-url",
            "http://127.0.0.1:39001",
        ]
    )
    assert parsed.matrix == "operator-header-v3"
    assert parsed.dashboard_profile == "both"


@pytest.mark.parametrize("matrix", ["rf005", "operator-header-v3"])
def test_matrix_selects_native_tab_zoom_only_for_operator_header(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, matrix: str
) -> None:
    monkeypatch.delenv("GRAFANA_NATIVE_BROWSER_ZOOM", raising=False)
    args = render_matrix._parse_args(
        ["--matrix", matrix, "--range-from", "1", "--range-to", "2"]
    )
    observed = []

    def record_render(argv: list[str]) -> int:
        config = rerender._parse_args(argv)
        assert config.fallback == "playwright"
        observed.append(
            rerender._playwright_env(config).get("GRAFANA_NATIVE_BROWSER_ZOOM")
        )
        return 0

    monkeypatch.setattr(rerender, "main", record_render)
    render_matrix._render_one_profile(
        args,
        render_matrix._selected_profiles(args)[0],
        output_dir=tmp_path,
        profile_root=tmp_path,
        dashboard_profile="native",
    )
    assert observed == ["1" if matrix == "operator-header-v3" else None]


def test_render_contract_rejects_missing_typography_evidence() -> None:
    manifest = _manifest(classification="data")
    dashboard = manifest["dashboards"][0]
    assert isinstance(dashboard, dict)
    dashboard.pop("typographyValidation")

    problem = preflight._validate_manifest_render_contract(
        manifest,
        expected_uids=("bioetl-overview-v2",),
    )

    assert (
        problem
        == "render manifest dashboard bioetl-overview-v2 lacks typography evidence"
    )


def test_render_contract_rejects_title_font_floor_drift() -> None:
    manifest = _manifest(classification="data")
    dashboard = manifest["dashboards"][0]
    assert isinstance(dashboard, dict)
    typography = dashboard["typographyValidation"]
    assert isinstance(typography, dict)
    typography["panelTitleMinimumPx"] = 18.0

    problem = preflight._validate_manifest_render_contract(
        manifest,
        expected_uids=("bioetl-overview-v2",),
    )

    assert (
        problem
        == "render manifest dashboard bioetl-overview-v2 title typography floor drift"
    )


def test_render_contract_rejects_grafana_title_floor_drift() -> None:
    manifest = _manifest(classification="data")
    dashboard = manifest["dashboards"][0]
    assert isinstance(dashboard, dict)
    typography = dashboard["typographyValidation"]
    assert isinstance(typography, dict)
    typography["grafanaPanelTitleMinimumPx"] = 13.0

    problem = preflight._validate_manifest_render_contract(
        manifest,
        expected_uids=("bioetl-overview-v2",),
    )

    assert problem == (
        "render manifest dashboard bioetl-overview-v2 Grafana title typography floor drift"
    )


def test_repeat_geometry_comparison_ignores_values_and_detects_layout_drift() -> None:
    baseline: dict[str, object] = {
        "dashboards": [
            {
                "uid": "bioetl-overview-v2",
                "layoutGeometry": {
                    "panelGeometry": {"1": {"x": 0, "y": 0, "width": 100, "height": 40}}
                },
                "terminalStateValidation": {
                    "panelStates": [{"id": 1, "bodyText": "10"}]
                },
            }
        ]
    }
    repeat: dict[str, object] = {
        "dashboards": [
            {
                "uid": "bioetl-overview-v2",
                "layoutGeometry": {
                    "panelGeometry": {"1": {"x": 0, "y": 0, "width": 100, "height": 40}}
                },
                "terminalStateValidation": {
                    "panelStates": [{"id": 1, "bodyText": "11"}]
                },
            }
        ]
    }

    assert render_matrix.compare_repeat_geometry(baseline, repeat)["status"] == "ok"

    repeat_dashboards = repeat["dashboards"]
    assert isinstance(repeat_dashboards, list)
    repeat_dashboard = repeat_dashboards[0]
    assert isinstance(repeat_dashboard, dict)
    repeat_dashboard["layoutGeometry"] = {
        "panelGeometry": {"1": {"x": 0, "y": 0, "width": 101, "height": 40}}
    }
    assert render_matrix.compare_repeat_geometry(baseline, repeat)["status"] == "error"


def test_retired_quarantine_explorer_is_not_applicable() -> None:
    assert preflight._quarantine_explorer_is_applicable() is False
    checks = [
        preflight.PreflightCheck("grafana", "ok", "reachable"),
        preflight.PreflightCheck("quarantine-explorer", "not_applicable", "retired"),
    ]

    assert preflight._exit_code_for_checks(checks) == preflight.EXIT_OK

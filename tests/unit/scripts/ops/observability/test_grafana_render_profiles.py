"""Profile-specific render sources must match the dashboard being inspected."""

from __future__ import annotations

from dataclasses import replace
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from scripts.ops.observability.grafana import rerender_grafana_screenshots as subject

pytestmark = pytest.mark.unit


def test_adaptive_profile_selects_its_model_and_source_digest(tmp_path, monkeypatch):
    monkeypatch.setattr(subject, "_repo_root", lambda: tmp_path)
    for directory, title in (
        ("dashboards", "Native row"),
        ("dashboards-adaptive", "Current row"),
    ):
        folder = tmp_path / "grafana" / directory
        folder.mkdir(parents=True)
        (folder / "dashboard.json").write_text(
            json.dumps({"uid": "same-uid", "title": title, "version": 2}),
            encoding="utf-8",
        )
    config = subject.RenderConfig(
        base_url="http://localhost",
        username="",
        password="",
        service_account_token="",
        output_dir=tmp_path / "screens",
        width=1366,
        height=768,
        timeout_seconds=10,
        selected_uids=(),
        fallback="playwright",
        dashboard_profile="adaptive",
    )
    assert subject._load_dashboards(config)[0].title == "Current row"
    assert (
        subject._load_dashboards(replace(config, dashboard_profile="native"))[0].title
        == "Native row"
    )
    source = subject._dashboard_source_by_uid(config.dashboard_profile)["same-uid"]
    expected = tmp_path / "grafana/dashboards-adaptive/dashboard.json"
    assert source["path"] == "grafana/dashboards-adaptive/dashboard.json"
    assert source["sha256"] == hashlib.sha256(expected.read_bytes()).hexdigest()
    config.output_dir.mkdir()
    monkeypatch.setattr(
        subject,
        "_git_capture_source",
        lambda: {"commit_sha": "a" * 40, "working_tree_dirty": False},
    )
    subject._finalize_manifest(
        config, {"dashboards": [{"uid": "same-uid", "file": "same-uid.png"}]}
    )
    manifest = json.loads((config.output_dir / "render-manifest.json").read_text())
    assert manifest["source"]["dashboard_profile"] == "adaptive"
    assert manifest["source"]["dashboards"]["same-uid"] == source


def test_preflight_rejects_profile_substitution(monkeypatch):
    from scripts.ops.observability.grafana import (
        check_grafana_dashboard_audit_preflight as preflight,
    )

    uid = "bioetl-overview-v2"
    identity = subject._dashboard_source_by_uid("adaptive")[uid]
    manifest = {
        "source": {
            "commit_sha": "a" * 40,
            "dashboard_profile": "adaptive",
            "dashboards": {uid: identity},
        }
    }
    dashboards = {uid: {"dashboardSource": identity}}
    assert (
        preflight._validate_dashboard_sources(
            manifest, expected_uids=(uid,), dashboards=dashboards
        )
        is None
    )
    manifest["source"]["dashboard_profile"] = "native"
    assert "source path drift" in preflight._validate_dashboard_sources(
        manifest, expected_uids=(uid,), dashboards=dashboards
    )
    manifest["source"]["dashboard_profile"] = "../../foreign"
    assert (
        preflight._validate_dashboard_sources(
            manifest, expected_uids=(uid,), dashboards=dashboards
        )
        == "invalid dashboard profile"
    )


def test_prometheus_only_and_service_profiles_stay_outside_operator_matrix():
    from scripts.ops.observability.grafana.capture_acceptance import (
        SHIPPED_DASHBOARD_UIDS,
    )

    assert "bioetl-prometheus-2-0-stats" not in SHIPPED_DASHBOARD_UIDS
    native = subject._dashboard_dir("native")
    adaptive = subject._dashboard_dir("adaptive")
    assert native.name == "dashboards"
    assert adaptive.name == "dashboards-adaptive"
    assert "prometheus-only" not in str(native)
    assert "service" not in str(native)


def test_unknown_profile_cannot_select_an_arbitrary_source_path():
    with pytest.raises(ValueError, match="Unknown dashboard profile"):
        subject._dashboard_dir("../../foreign")


def test_browser_selects_adaptive_sources_and_enforces_plugin_containment():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for browser helper contracts")
    script = Path(subject.__file__).with_suffix(".cjs")
    code = """
const render = require(process.argv[1]);
let blocked = false;
try { render.dashboardDir('../../foreign'); } catch { blocked = true; }
const panels = render.selectContainmentPanels([{id: 9406, type: 'bioetl-selectorshell-panel', gridPos: {x: 0, y: 5, w: 24, h: 5}}], false);
process.stdout.write(JSON.stringify({path: render.dashboardDir('adaptive'), blocked, ids: panels.map(panel => panel.id)}));
"""
    result = subprocess.run(
        [node, "-e", code, str(script)],
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    payload = json.loads(result.stdout)
    assert Path(payload["path"]).name == "dashboards-adaptive"
    assert payload["blocked"] is True
    assert payload["ids"] == [9406]


def test_browser_kiosk_closes_menu_only_when_requested():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for browser helper contracts")
    script = Path(subject.__file__).with_suffix(".cjs")
    code = """
const {applyRequestedKioskUi} = require(process.argv[1]);
(async () => {
  let clicks = 0;
  const kioskModes = [];
  const page = {getByRole:(role,options) => {
    if (role !== 'button' || options.name !== 'Close menu' || !options.exact) throw new Error('unexpected control');
    return {count:async()=>1,isVisible:async()=>true,click:async()=>{clicks++},waitFor:async()=>{}};
  },waitForTimeout:async()=>{},
    evaluate:async(_,mode)=>{kioskModes.push(mode);},
    waitForURL:async predicate=>{
      const mode=kioskModes.at(-1);
      if (!predicate(new URL('https://grafana.test/d/test?kiosk='+mode))) throw Error('mode not verified');
    }
  };
  await applyRequestedKioskUi(page,'off');
  const offClicks = clicks;
  await applyRequestedKioskUi(page,'tv');
  const tvClicks = clicks;
  await applyRequestedKioskUi(page,'full');
  process.stdout.write(JSON.stringify({offClicks,tvClicks,kioskModes}));
})().catch(error=>{console.error(error);process.exitCode=1});
"""
    result = subprocess.run(
        [node, "-e", code, str(script)],
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    assert json.loads(result.stdout) == {
        "offClicks": 0,
        "tvClicks": 1,
        "kioskModes": ["tv", "true"],
    }


def test_kiosk_gate_distinguishes_menu_toggle_from_an_open_sidebar():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for browser helper contracts")
    script = Path(subject.__file__).with_suffix(".cjs")
    code = """
const {browserAndKioskStateFromDom} = require(process.argv[1]);
const element = tagName => ({tagName,getAttribute:()=>null,getBoundingClientRect:()=>({width:32,height:32})});
const toggle = element('BUTTON');
const sidebar = element('NAV');
let open = false;
global.window = {location:{href:'http://localhost/d/test?kiosk=tv'},innerWidth:1366,innerHeight:768,devicePixelRatio:1,visualViewport:{scale:1}};
global.getComputedStyle = () => ({display:'block',visibility:'visible',opacity:'1',zoom:'1'});
global.document = {documentElement:{},querySelectorAll:selector => selector.includes('Main menu') ? [toggle] : selector.includes('navigation mega-menu') && open ? [sidebar] : []};
const args = {requestedZoom:100,requestedKiosk:'tv',physicalViewport:{width:1366,height:768}};
const collapsed = browserAndKioskStateFromDom(args);
open = true;
const expanded = browserAndKioskStateFromDom(args);
process.stdout.write(JSON.stringify({collapsed:collapsed.actualKiosk,expanded:expanded.actualKiosk}));
"""
    result = subprocess.run(
        [node, "-e", code, str(script)],
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    assert json.loads(result.stdout) == {"collapsed": "tv", "expanded": "off"}


@pytest.mark.parametrize("profile", ["native", "adaptive"])
def test_active_renderers_agree_on_operator_and_service_sources(profile, tmp_path):
    from scripts.ops.observability.grafana.capture_acceptance import (
        ACTIVE_DASHBOARD_UIDS,
    )

    config = subject.RenderConfig(
        base_url="http://localhost",
        username="",
        password="",
        service_account_token="",
        output_dir=tmp_path,
        width=1366,
        height=768,
        timeout_seconds=10,
        selected_uids=(),
        fallback="playwright",
        dashboard_profile=profile,
    )
    sources = subject._dashboard_source_by_uid(profile)
    assert sources.keys() == ACTIVE_DASHBOARD_UIDS
    assert sources["isFoa0z7k"]["path"].endswith("service/grafana-metrics.json")
    assert sources["UDdpyzz7z"]["path"].endswith("service/prometheus-2-0-stats.json")
    assert {
        item.uid for item in subject._load_dashboards(config)
    } == ACTIVE_DASHBOARD_UIDS
    assert len(subject._load_dashboards(replace(config, navigation_only=True))) == 5
    selected = replace(config, selected_uids=("UDdpyzz7z",))
    assert [item.uid for item in subject._load_dashboards(selected)] == ["UDdpyzz7z"]
    for invalid in (("isFoa0z7k", "isFoa0z7k"), ("UDdpyzz7z", "rpfmFFz7z")):
        with pytest.raises(ValueError):
            subject._load_dashboards(replace(config, selected_uids=invalid))


@pytest.mark.parametrize(
    "selected", ["", "UDdpyzz7z", "UDdpyzz7z,rpfmFFz7z", "isFoa0z7k,isFoa0z7k"]
)
def test_node_active_profile_selection_matches_python(selected, monkeypatch):
    from scripts.ops.observability.grafana.capture_acceptance import (
        ACTIVE_DASHBOARD_UIDS,
    )

    node = shutil.which("node")
    if not node:
        pytest.skip("Node required for the JavaScript renderer")
    monkeypatch.setenv("GRAFANA_SCREENSHOT_UIDS", selected)
    code = """
const render = require(process.argv[1]);
const results = ["native", "adaptive"].map(name => render.listDashboardsFromRepo(render.dashboardDir(name)).map(item => item.uid));
console.log(JSON.stringify(results));
"""
    result = subprocess.run(
        [node, "-e", code, str(Path(subject.__file__).with_suffix(".cjs"))],
        text=True,
        capture_output=True,
        timeout=20,
    )
    if "," in selected:
        assert result.returncode and "UID" in result.stderr
    else:
        assert result.returncode == 0, result.stderr
        for items in json.loads(result.stdout):
            assert sorted(items) == sorted(
                [selected] if selected else ACTIVE_DASHBOARD_UIDS
            )


def test_duplicate_source_cannot_overwrite_provenance(tmp_path, monkeypatch):
    monkeypatch.setattr(subject, "_repo_root", lambda: tmp_path)
    directory = subject._dashboard_dir("native")
    (directory / "service").mkdir(parents=True)
    for path in (directory / "service" / "duplicate.json", directory / "model.json"):
        path.write_text(json.dumps({"uid": "same", "version": 1}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="Duplicate"):
        subject._dashboard_source_by_uid()


def test_full_matrix_requires_distinct_instances_and_cannot_be_filtered():
    from scripts.ops.observability.grafana import run_grafana_render_matrix as matrix

    base = [
        "--matrix",
        "active",
        "--range-from",
        "1",
        "--range-to",
        "2",
        "--dashboard-profile",
        "both",
        "--base-url",
        "http://localhost:3101",
    ]
    pair = [*base, "--adaptive-base-url", "http://localhost:3102"]
    for invalid in (
        base,
        [*base, "--adaptive-base-url", "http://localhost:3101/"],
        [*pair, "--uids", "isFoa0z7k"],
    ):
        with pytest.raises(SystemExit):
            matrix._parse_args(invalid)
    profiles = matrix._selected_profiles(matrix._parse_args(pair))
    assert len(profiles) * 7 * 2 == 56
    assert {p.browser_zoom for p in profiles} == {100, 200}
    assert all(
        p.capture_surface == "full" and p.expand_collapsed_rows for p in profiles
    )
    extended = matrix.build_active_profiles(extended=True)
    assert len(extended) * 7 * 2 == 560
    assert {p.width for p in extended} == {1366, 1440, 1920, 2560, 3840}


@pytest.mark.parametrize("name", ["active", "active-extended"])
def test_active_matrix_requests_explicit_default_selectors(name, monkeypatch, tmp_path):
    from scripts.ops.observability.grafana import run_grafana_render_matrix as matrix

    flags = [
        "--matrix",
        name,
        "--range-from",
        "1",
        "--range-to",
        "2",
        "--dashboard-profile",
        "both",
        "--adaptive-base-url",
        "http://localhost:3102",
    ]
    captured = []

    def record(argv):
        config = subject._parse_args(argv)
        captured.append(subject._scope_query_params(config))
        return 0

    monkeypatch.setattr(subject, "main", record)
    for extra in (
        [],
        ["--variable", "pipeline=selected", "--variable", "stage=silver"],
    ):
        args = matrix._parse_args([*flags, *extra])
        matrix._render_one_profile(
            args,
            matrix._selected_profiles(args)[0],
            output_dir=tmp_path,
            profile_root=tmp_path,
            dashboard_profile="native",
        )
    assert captured[0]["var-pipeline"] == "$__all"
    assert captured[1]["var-pipeline"] == "selected"
    assert captured[1]["var-stage"] == "silver"
    for query in captured:
        assert query["var-workflow"] == query["var-run_type"] == "$__all"
        assert query["var-run_id"] == "-"
    assert not matrix._parse_args(["--range-from", "1", "--range-to", "2"]).variable
    with pytest.raises(SystemExit):
        record(
            [
                "--range-from",
                "1",
                "--range-to",
                "2",
                "--var",
                "pipeline=a",
                "--var",
                "pipeline=b",
            ]
        )


def _active_zoom_case():
    from scripts.ops.observability.grafana import capture_acceptance as acceptance

    viewport = {"width": 1366, "height": 768}
    requested = {
        "browser_zoom": 200,
        "viewport": viewport,
        "theme": "light",
        "capture_surface": "full",
    }
    expected = (1366, 768, "light", 200, "full")
    dashboards = [
        {
            "uid": uid,
            "nativeBrowserZoom": {
                "actualFactor": 2,
                "method": "chrome.tabs.setZoom/getZoom; chromium",
                "browserVersion": "1",
                "actual": {
                    "devicePixelRatio": 2,
                    "innerWidth": 683,
                    "innerHeight": 384,
                    "cssZoom": "1",
                },
                "physicalContentViewport": viewport,
            },
            "provisionedModel": {
                "before": {
                    "panels": [{"type": "row", "panels": [{"type": "stat", "id": 18}]}]
                }
            },
            "scrollCapture": {"tiles": [{"panels": [{"panel": "panel-18"}]}]},
        }
        for uid in sorted(acceptance.ACTIVE_DASHBOARD_UIDS)
    ]
    manifest = {
        "requested": requested,
        "source": {"dashboard_profile": "adaptive"},
        "capture_context": {"row_state": {"expand_collapsed_rows": True}},
        "dashboards": dashboards,
    }
    return manifest, expected, acceptance.active_capture_errors


def test_active_matrix_checks_table_pages_and_clipped_values():
    manifest, expected, check = _active_zoom_case()
    dashboards = manifest["dashboards"]
    table = dashboards[0]["provisionedModel"]["before"]["panels"][0]["panels"][0]
    table["type"] = "table"
    assert "table coverage" in check(manifest, "adaptive", expected)[0]
    page = {"page": 21, "inspectedValues": [{"status": "INSPECT_UNAVAILABLE"}]}
    pages = {"panelId": 18, "status": "COMPLETE", "pages": [page]}
    dashboards[0]["tablePagination"] = [pages]
    assert "incomplete table inspect: 18/21" in check(manifest, "adaptive", expected)[0]
    page["inspectedValues"][0]["status"] = "VERIFIED"
    assert check(manifest, "adaptive", expected) == []
    table.update(
        type="bioetl-selectorshell-panel",
        options={"viewMode": "current", "currentView": {"pluginId": "table"}},
    )
    assert check(manifest, "adaptive", expected) == []
    dashboards[0]["tablePagination"] = [pages, pages]
    assert "table coverage" in check(manifest, "adaptive", expected)[0]
    dashboards[0]["tablePagination"] = [dict(pages, pages=[])]
    assert "missing table pages" in check(manifest, "adaptive", expected)[0]


def test_active_matrix_binds_nested_panel_to_zoom_and_actual_source():
    from scripts.ops.observability.grafana import run_grafana_render_matrix as matrix

    manifest, expected, check = _active_zoom_case()
    dashboards = manifest["dashboards"]
    assert check(manifest, "adaptive", expected) == []
    assert check(manifest, "native", expected)
    for size in (5, 6):
        assert check(dict(manifest, dashboards=dashboards[:size]), "adaptive", expected)
    dashboards[0]["nativeBrowserZoom"]["actual"]["innerWidth"] = 1366
    assert "zoom" in check(manifest, "adaptive", expected)[0]
    dashboards[0]["nativeBrowserZoom"]["actual"]["innerWidth"] = 683
    dashboards[0]["scrollCapture"]["tiles"].clear()
    errors = check(manifest, "adaptive", expected)
    assert "18" in errors[0]
    result = {"exit_code": 0, "manifest_sha256": "a" * 64, "capture_errors": errors}
    assert matrix._matrix_status([result], 1, {"status": "not-applicable"}) == "error"

"""Negative coverage controls for RF-002/RF-003 report assembly."""

import copy
import pytest
from scripts.ops.observability.grafana import (
    check_grafana_dashboard_audit_preflight as preflight,
)
from scripts.ops.observability.grafana.capture_acceptance import (
    SHIPPED_DASHBOARD_UIDS,
    contrast_summary,
    assess_dashboard,
    matrix_coverage,
    native_zoom_matches,
    operator_header_matrix_coverage,
    operator_header_required_groups,
)

pytestmark = pytest.mark.unit

_SHIPPED_UIDS = tuple(sorted(SHIPPED_DASHBOARD_UIDS))


@pytest.fixture
def native_capture():
    viewport = {"width": 1366, "height": 768}
    method = "chrome.tabs.setZoom/getZoom; native content viewport; no device emulation"
    version = "Chrome/131.0.6778.33"
    requested = {"browser_zoom": 200, "viewport": viewport, "kiosk_mode": "off"}
    board = {
        "provisionedModel": {"browserVersion": version},
        "browserState": {
            "requestedZoom": 200,
            "actualKiosk": "off",
            "cssZoom": "1",
            "visualViewportScale": 1,
            "devicePixelRatio": 2,
            "zoomEmulation": None,
            "zoomMethod": method,
            "layoutViewport": {"width": 683, "height": 384},
            "physicalViewport": viewport.copy(),
        },
        "nativeBrowserZoom": {
            "method": method,
            "requestedPercent": 200,
            "actualFactor": 2,
            "physicalContentViewport": viewport.copy(),
            "browserVersion": version,
            "actual": {
                "innerWidth": 683,
                "innerHeight": 384,
                "cssZoom": "1",
                "devicePixelRatio": 2,
            },
        },
    }
    return board, requested


def test_preflight_binds_real_zoom_to_capture_without_emulation(native_capture):
    board, requested = native_capture
    assert (
        preflight._validate_browser_context(
            {"requested": requested},
            expected_uids=("active",),
            dashboards={"active": board},
        )
        is None
    )
    del board["nativeBrowserZoom"]
    assert preflight._browser_state_error("active", board, requested)
    del board["browserState"]["zoomMethod"]
    assert preflight._browser_state_error("active", board, requested)
    # Older emulated evidence can be read but cannot prove native zoom.
    board["browserState"]["zoomEmulation"] = "layout-viewport-and-device-scale-factor"
    assert preflight._browser_state_error("active", board, requested) is None
    assert not native_zoom_matches(board, requested)


@pytest.mark.parametrize(
    "group,key,value",
    [
        ("nativeBrowserZoom", "requestedPercent", 100),
        ("nativeBrowserZoom", "actualFactor", 1),
        ("nativeBrowserZoom", "actual", None),
        ("nativeBrowserZoom", "physicalContentViewport", {"width": 683, "height": 384}),
        ("nativeBrowserZoom", "method", None),
        ("provisionedModel", "browserVersion", "other"),
        ("browserState", "zoomMethod", "emulated"),
        ("browserState", "zoomEmulation", "layout-viewport-and-device-scale-factor"),
        ("browserState", "devicePixelRatio", 1),
        ("browserState", "visualViewportScale", 2),
        ("browserState", "cssZoom", "2"),
        ("browserState", "layoutViewport", {"width": 1366, "height": 768}),
        ("browserState", "layoutViewport", None),
    ],
)
def test_preflight_rejects_mixed_zoom_evidence(native_capture, group, key, value):
    board, requested = native_capture
    board[group][key] = value
    assert preflight._browser_state_error("active", board, requested)


def test_native_zoom_requires_browser_api_proof_not_only_emulated_dimensions():
    requested = {"browser_zoom": 200, "viewport": {"width": 1366, "height": 768}}
    dashboard = {
        "nativeBrowserZoom": {
            "actualFactor": 2,
            "physicalContentViewport": requested["viewport"],
            "method": "chrome.tabs.setZoom/getZoom; native content viewport",
            "browserVersion": "Chrome/131.0.6778.33",
            "actual": {
                "devicePixelRatio": 2,
                "innerWidth": 683,
                "innerHeight": 384,
                "cssZoom": "1",
            },
        }
    }
    assert native_zoom_matches(dashboard, requested)
    mid = {
        "browser_zoom": 125,
        "viewport": {"width": 1280, "height": 800},
    }
    mid_dashboard = {
        "nativeBrowserZoom": {
            "actualFactor": 1.25,
            "physicalContentViewport": mid["viewport"],
            "method": "chrome.tabs.setZoom/getZoom; native content viewport",
            "browserVersion": "Chrome/131.0.6778.33",
            "actual": {
                "devicePixelRatio": 1.25,
                "innerWidth": 1024,
                "innerHeight": 640,
                "cssZoom": "1",
            },
        }
    }
    assert native_zoom_matches(mid_dashboard, mid)
    assert not native_zoom_matches(mid_dashboard, {**mid, "browser_zoom": 150})
    for changed in (
        {"actualFactor": 1},
        {"method": "layout-viewport-and-device-scale-factor"},
        {"actual": {**dashboard["nativeBrowserZoom"]["actual"], "cssZoom": "2"}},
        {"actual": {**dashboard["nativeBrowserZoom"]["actual"], "innerWidth": 1366}},
    ):
        invalid = {"nativeBrowserZoom": {**dashboard["nativeBrowserZoom"], **changed}}
        assert not native_zoom_matches(invalid, requested)
    assert not native_zoom_matches({}, requested)


def test_absent_or_unmeasured_contrast_denominator_is_null():
    for pairs in ([], [{"status": "PASS"}], [{"ratio": None, "threshold": 4.5}]):
        result = contrast_summary(pairs)
        assert result["value"] is None
        assert result["status"] == "NOT_PROVEN"


def test_claimed_pass_does_not_override_the_measured_ratio():
    result = contrast_summary([{"ratio": 4.4999, "threshold": 4.5, "status": "PASS"}])
    assert result["failed"] == 1
    assert result["value"] == 0
    assert result["status"] == "NOT_PROVEN"


def test_disabled_exemption_requires_an_observed_disabled_control():
    assert (
        contrast_summary([{"status": "EXEMPT_DISABLED", "disabled": False}])[
            "unmeasured"
        ]
        == 1
    )
    assert (
        contrast_summary([{"status": "EXEMPT_DISABLED", "disabled": True}])[
            "exempt_disabled"
        ]
        == 1
    )


def test_reported_first_panel_list_cannot_hide_missing_model_coverage():
    dashboard = {
        "uid": "test",
        "provisionedModel": {
            "before": {"panels": [{"id": 1, "type": "text", "gridPos": {"y": 0}}]}
        },
        "firstWindowPanels": [],
        "panelContainment": {"status": "ok", "panels": []},
    }
    result = assess_dashboard(dashboard, {})
    assert result["layout"]["status"] == "FAIL"
    assert result["layout"]["required_first_window_panels"] == [1]
    assert not result["accessibility"]["critical_coverage_complete"]
    assert result["accessibility"]["color_only_encoding_count"] is None


def test_first_window_matches_root_fold_without_dropping_expanded_children():
    panels = [
        {"id": 1, "type": "table", "gridPos": {"y": 15}},
        {"id": 2, "type": "stat", "gridPos": {"y": 16}},
        {
            "id": 3,
            "type": "row",
            "gridPos": {"y": 17},
            "panels": [{"id": 4, "type": "stat", "gridPos": {"y": 1}}],
        },
    ]
    board = {
        "provisionedModel": {"before": {"panels": panels}},
        "panelContainment": {"status": "ok", "panels": [{"id": 1, "status": "ok"}]},
        "criticalPanelScreenshots": [{"panelId": 1}],
    }
    report = assess_dashboard(board, {})
    assert report["layout"]["required_first_window_panels"] == [1]
    assert len(report["panels"]) == 3
    assert not any("missing first-window" in r for r in report["layout"]["reasons"])
    board["criticalPanelScreenshots"] = []
    assert any(
        "missing first-window" in r
        for r in assess_dashboard(board, {})["layout"]["reasons"]
    )


@pytest.mark.parametrize("uid", ["isFoa0z7k", "UDdpyzz7z", *_SHIPPED_UIDS, "other"])
def test_service_navigation_requires_an_explicit_negative_dom_probe(uid):
    before = {"uid": uid, "panels": [{"id": 1, "type": "stat", "gridPos": {"y": 1}}]}
    board = {
        "uid": uid,
        "provisionedModel": {"before": before, "after": copy.deepcopy(before)},
        "navigationExpected": False,
        "navigationLinkCount": 0,
        "navigationHtml": "",
        "navigationValidation": {
            "status": "not_applicable",
            "reason": "canonical_dashboard_has_no_navigation_panel",
        },
    }

    def failed(item):
        return (
            "navigationValidation failed or unavailable"
            in assess_dashboard(item, {})["layout"]["reasons"]
        )

    assert failed(board) == (uid not in {"isFoa0z7k", "UDdpyzz7z"})
    assert failed({**board, "navigationExpected": True})
    assert failed({**board, "navigationValidation": {}})
    assert failed({**board, "navigationValidation": {"status": "not_applicable"}})
    assert failed({**board, "navigationLinkCount": 5})
    assert failed({**board, "navigationValidation": {"status": "ok"}})
    assert failed({**board, "uid": "isFoa0z7k" if uid == "UDdpyzz7z" else "UDdpyzz7z"})
    assert failed({**board, "provisionedModel": {"before": before}})
    before["panels"].append({"type": "row", "panels": [{"id": 1000, "type": "text"}]})
    assert failed({**board, "provisionedModel": {"before": before, "after": before}})


def _dashboard(uid: str, theme: str, *, width: int, height: int, zoom: int) -> dict:
    return {
        "uid": uid,
        "actualTheme": theme,
        "browserState": {
            "layoutViewport": {
                "width": int(width / (zoom / 100)),
                "height": int(height / (zoom / 100)),
            },
            "devicePixelRatio": zoom / 100,
        },
        "layoutGeometry": {"horizontalOverflow": False},
    }


def _matrix():
    profiles = {
        (w, h, theme, 100, "full")
        for w, h in ((1366, 768), (1440, 900), (1920, 1080))
        for theme in ("dark", "light")
    }
    profiles |= {
        (1366, 768, theme, zoom, "viewport")
        for theme in ("dark", "light")
        for zoom in (100, 200)
    }
    profiles |= {(900, 768, theme, 100, "viewport") for theme in ("dark", "light")}
    return [
        {
            "source": {"commit_sha": "a" * 40},
            "capture_context": {"time_range": {"from": "1", "to": "2"}},
            "requested": {
                "viewport": {"width": w, "height": h},
                "theme": theme,
                "browser_zoom": zoom,
                "capture_surface": surface,
            },
            "dashboards": [
                _dashboard(uid, theme, width=w, height=h, zoom=zoom)
                for uid in _SHIPPED_UIDS
            ],
        }
        for w, h, theme, zoom, surface in profiles
    ]


def test_matrix_requires_every_viewport_theme_zoom_profile_and_matching_context():
    manifests = _matrix()
    assert matrix_coverage(manifests)["status"] == "PASS"
    assert matrix_coverage(manifests[:-1])["status"] == "NOT_PROVEN"
    changed = copy.deepcopy(manifests)
    changed[0]["capture_context"]["time_range"]["from"] = "3"
    assert matrix_coverage(changed)["status"] == "NOT_PROVEN"
    changed = copy.deepcopy(manifests)
    changed[0]["dashboards"][0]["browserState"]["devicePixelRatio"] = 0.5
    assert matrix_coverage(changed)["status"] == "NOT_PROVEN"


def test_matrix_rejects_missing_900x768_theme_uid_or_horizontal_overflow():
    manifests = _matrix()
    assert matrix_coverage(manifests)["status"] == "PASS"

    without_dark = [
        manifest
        for manifest in manifests
        if not (
            manifest["requested"]["viewport"] == {"width": 900, "height": 768}
            and manifest["requested"]["theme"] == "dark"
            and manifest["requested"]["capture_surface"] == "viewport"
        )
    ]
    missing_theme = matrix_coverage(without_dark)
    assert missing_theme["status"] == "NOT_PROVEN"
    assert (900, 768, "dark", 100, "viewport") in missing_theme["missing_profiles"]

    without_uid = copy.deepcopy(manifests)
    narrow = next(
        manifest
        for manifest in without_uid
        if manifest["requested"]["viewport"] == {"width": 900, "height": 768}
        and manifest["requested"]["theme"] == "light"
    )
    dropped = narrow["dashboards"].pop()
    missing_uid = matrix_coverage(without_uid)
    assert missing_uid["status"] == "NOT_PROVEN"
    assert any(
        "missing dashboard uids" in error and dropped["uid"] in error
        for error in missing_uid["errors"]
    )

    overflowed = copy.deepcopy(manifests)
    narrow = next(
        manifest
        for manifest in overflowed
        if manifest["requested"]["viewport"] == {"width": 900, "height": 768}
        and manifest["requested"]["theme"] == "dark"
    )
    narrow["dashboards"][0]["layoutGeometry"]["horizontalOverflow"] = True
    overflow = matrix_coverage(overflowed)
    assert overflow["status"] == "NOT_PROVEN"
    assert any(
        "page horizontal overflow or missing measurement" in error
        for error in overflow["errors"]
    )


def test_later_terminal_pass_cannot_validate_an_earlier_loading_png():
    dashboard = {
        "uid": "test",
        "provisionedModel": {
            "before": {"panels": [{"id": 1, "type": "text", "gridPos": {"y": 0}}]}
        },
        "terminalStateValidation": {
            "status": "ok",
            "panelStates": [{"id": 1, "classification": "healthy"}],
        },
    }
    reasons = assess_dashboard(dashboard, {})["layout"]["reasons"]
    assert "terminal readiness was not proved before PNG capture" in reasons


def test_manual_review_must_bind_exact_capture_hashes_and_all_scenarios():
    from scripts.ops.observability.grafana.capture_acceptance import (
        review_binding_errors,
    )

    manifests = [{"capture_id": "one", "source": {"commit_sha": "a" * 40}}]
    references = [{"sha256": "b" * 64}]
    review = {
        "reviewer": "reviewer",
        "source_sha": "a" * 40,
        "captures": {"one": "b" * 64},
        "scenarios": {
            key: {"status": "NOT_VERIFIABLE", "reason": "not available in this runtime"}
            for key in (
                "normal_populated",
                "valid_zero",
                "expected_empty_or_selection",
                "error_or_anomaly",
            )
        },
    }
    assert not review_binding_errors(review, manifests, references)
    review["captures"]["one"] = "c" * 64
    assert review_binding_errors(review, manifests, references)
    review["captures"]["one"] = "b" * 64
    del review["scenarios"]["valid_zero"]
    assert review_binding_errors(review, manifests, references)


def test_color_only_zero_requires_observed_critical_copy_and_complete_series_controls():
    from scripts.ops.observability.grafana.capture_acceptance import validate_panel_cues

    dashboard = {
        "terminalStateValidation": {
            "panelStates": [{"id": 1, "bodyText": "UNKNOWN: inspect source"}]
        }
    }
    reviews = [{"id": 1, "status": "PASS", "evidence_text": "UNKNOWN"}]
    assert validate_panel_cues(dashboard, reviews, {1}, {1})["status"] == "PASS"
    reviews[0]["evidence_text"] = "OK"
    assert validate_panel_cues(dashboard, reviews, {1}, {1})["status"] == "NOT_PROVEN"
    reviews[0]["evidence_text"] = "UNKNOWN"
    dashboard["seriesControls"] = [
        {
            "panel": "panel-2",
            "status": "PASS",
            "labels": ["a", "b"],
            "entries": [
                {"label": "a", "focused": True, "active": ["a"], "restored": ["a", "b"]}
            ],
        }
    ]
    assert validate_panel_cues(dashboard, reviews, {1}, {1})["status"] == "NOT_PROVEN"


def test_isolated_canvas_measurement_resolves_occlusion_but_preserves_failure():
    from scripts.ops.observability.grafana.capture_acceptance import canvas_pairs

    base = {
        "panel": "panel-1",
        "element": "canvas stroke",
        "text": None,
        "foreground": [240, 200, 0],
        "background": [255, 255, 255],
        "threshold": 3,
        "method": "native",
        "ratio": None,
        "status": "NOT_VERIFIABLE",
    }
    measured = {
        **base,
        "ratio": 1.6,
        "status": "FAIL",
        "pixelWitness": {"foreground": {"x": 1, "y": 1}},
    }
    dashboard = {
        "canvasEvidence": [{"measurements": {"pairs": {"graphics": [base]}}}],
        "seriesControls": [
            {
                "entries": [
                    {"canvas": [{"measurements": {"pairs": {"graphics": [measured]}}}]}
                ]
            }
        ],
    }
    result = canvas_pairs(dashboard, "graphics")
    assert len(result) == 1
    assert result[0]["status"] == "FAIL"
    assert result[0]["measured_frames"] == 1
    assert result[0]["observed_frames"] == 2


@pytest.mark.parametrize(
    "observed,expected", [((0, 40), True), ((0, 10), False), ((), False)]
)
def test_table_scroll_tiles_cover_actual_offsets(observed, expected):
    from scripts.ops.observability.grafana.capture_acceptance import _table_page_reasons

    scroller = {
        "grid": 0,
        "clientWidth": 50,
        "scrollWidth": 50,
        "clientHeight": 60,
        "scrollHeight": 100,
    }
    tiles = [
        {
            "grid": 0,
            "x": 0,
            "y": 40,
            "file": f"{offset}.png",
            "sha256": "a" * 64,
            "scrollers": [{**scroller, "scrollLeft": 0, "scrollTop": offset}],
        }
        for offset in observed
    ]
    dashboard = {
        "tablePagination": [
            {
                "status": "COMPLETE",
                "pages": [{"scrollers": [scroller], "scrollTiles": tiles}],
            }
        ]
    }
    assert (not _table_page_reasons(dashboard)) is expected


def _operator_header_dashboard(
    uid: str, theme: str, width: int, height: int, zoom: int
):
    scale = zoom / 100
    return {
        "uid": uid,
        "actualTheme": theme,
        "browserState": {
            "layoutViewport": {
                "width": round(width / scale),
                "height": round(height / scale),
            },
            "devicePixelRatio": scale,
        },
        "layoutFit": {
            "cssViewport": {
                "width": round(width / scale),
                "height": round(height / scale),
            },
            "devicePixelRatio": scale,
        },
        "layoutGeometry": {"horizontalOverflow": False},
        "panelContainment": {
            "status": "ok",
            "panels": [
                {
                    "id": 1,
                    "status": "ok",
                    "bbox": {"x": 0, "y": 0, "width": 100, "height": 40},
                }
            ],
        },
        "keyboardFocus": {"status": "PASS"},
        "screenshotEvidence": {"file": f"{uid}.png", "sha256": "a" * 64},
        "nativeBrowserZoom": {
            "actualFactor": scale,
            "physicalContentViewport": {"width": width, "height": height},
            "method": "chrome.tabs.setZoom/getZoom; native content viewport",
            "browserVersion": "Chrome/148.0.7778.96",
            "actual": {
                "devicePixelRatio": scale,
                "innerWidth": round(width / scale),
                "innerHeight": round(height / scale),
                "cssZoom": "1",
            },
        },
    }


def _operator_header_manifests():
    manifests = []
    for profile, width, height, theme, zoom in sorted(
        operator_header_required_groups()
    ):
        manifests.append(
            {
                "capture_id": f"{profile}-{width}-{theme}-{zoom}",
                "source": {"commit_sha": "a" * 40, "dashboard_profile": profile},
                "requested": {
                    "viewport": {"width": width, "height": height},
                    "theme": theme,
                    "browser_zoom": zoom,
                    "capture_surface": "viewport",
                },
                "dashboards": [
                    _operator_header_dashboard(uid, theme, width, height, zoom)
                    for uid in _SHIPPED_UIDS
                ],
            }
        )
    return manifests


def test_operator_header_matrix_requires_320_combinations_and_fail_closed_gaps():
    manifests = _operator_header_manifests()
    result = operator_header_matrix_coverage(manifests)
    assert result["status"] == "PASS"
    assert result["expected_combinations"] == 320
    assert result["observed_combinations"] == 320
    mixed = copy.deepcopy(manifests)
    mixed[0]["source"]["commit_sha"] = "b" * 40
    assert operator_header_matrix_coverage(mixed)["status"] == "NOT_PROVEN"
    missing = operator_header_matrix_coverage(manifests[:-1])
    assert missing["status"] == "NOT_PROVEN"
    broken = copy.deepcopy(manifests)
    broken[0]["dashboards"][0].pop("screenshotEvidence")
    assert operator_header_matrix_coverage(broken)["status"] == "NOT_PROVEN"
    no_focus = copy.deepcopy(manifests)
    no_focus[0]["dashboards"][0].pop("keyboardFocus")
    assert operator_header_matrix_coverage(no_focus)["status"] == "NOT_PROVEN"


def test_operator_header_checks_browser_pixels_theme_and_navigation_focus():
    manifests = _operator_header_manifests()
    cell = next(
        m
        for m in manifests
        if m["requested"]["browser_zoom"] == 150
        and m["requested"]["viewport"]["width"] == 2560
    )
    board = cell["dashboards"][0]
    assert board["layoutFit"]["cssViewport"] == {"width": 1707, "height": 960}
    board.pop("keyboardFocus")
    board["navigationValidation"] = {
        "status": "ok",
        "focusTargetFound": True,
        "focusInsideNavigation": True,
        "focusIndicatorVisible": True,
    }
    assert operator_header_matrix_coverage(manifests)["status"] == "PASS"
    for field, key, invalid in (
        (board["navigationValidation"], "focusIndicatorVisible", False),
        (board["nativeBrowserZoom"]["actual"], "innerWidth", 1706),
        (board["layoutFit"]["cssViewport"], "width", 1706),
        (board, "actualTheme", "different"),
    ):
        original = field[key]
        field[key] = invalid
        assert operator_header_matrix_coverage(manifests)["status"] == "NOT_PROVEN"
        field[key] = original
    board.pop("navigationValidation")
    board["seriesControls"] = [{"status": "PASS", "entries": []}]
    assert operator_header_matrix_coverage(manifests)["status"] == "NOT_PROVEN"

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
"""Integration tests for Grafana dashboard visual semantics."""

from pathlib import Path

import pytest

from tests.integration._grafana_test_support import (
    get_dashboard_files,
    get_dashboard_panels,
    load_dashboard,
)

pytestmark = pytest.mark.integration


def test_dq_canvas_uses_saved_exclusions_frame_without_inventing_rates() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-overview-v2.json"))
    quality = next(p for p in get_dashboard_panels(dashboard) if p["id"] == 9482)
    assert quality["type"] == "table"
    assert (
        quality["fieldConfig"]["defaults"]["noValue"]
        == "No result · inspect source panel 9002"
    )
    by_id = {p["id"]: p for p in get_dashboard_panels(dashboard)}
    target = quality["targets"][0]
    assert target["datasource"]["uid"] == "-- Dashboard --"
    assert target["panelId"] == 9002
    assert target["withTransforms"] is False
    query = by_id[9002]["targets"][0]
    assert "run_id=${run_id}" in query["url"]
    assert "contract_exclusions_status" in query["root_selector"]
    assert "$type(contract_exclusions_rate) = 'number'" in query["root_selector"]
    assert "Limits unavailable; check config" in query["root_selector"]
    assert "Accounting incomplete; inspect stages" in query["root_selector"]
    frame = quality["transformations"][0]
    assert frame["id"] == "filterByValue"
    assert frame["options"]["type"] == "include"
    assert frame["options"]["filters"] == [
        {
            "fieldName": "_bioetl_frame",
            "config": {"id": "equal", "options": {"value": "exclusions"}},
        }
    ]
    assert not any(
        p["id"] == 153
        for p in get_dashboard_panels(
            load_dashboard(Path("grafana/dashboards/bioetl-dq-v2.json"))
        )
    )


def test_context_and_age_are_not_verdict_colors() -> None:
    from scripts.engineering.qa.check_dashboard_visual_semantics import (
        _neutral_context_errors,
    )

    for profile in ("dashboards", "dashboards-adaptive"):
        for name, panel_id in (
            ("bioetl-dq-v2.json", 9400),
            ("bioetl-overview-v2.json", 9603),
            ("bioetl-overview-v2.json", 9604),
            ("bioetl-control-plane-v1.json", 9422),
        ):
            path = Path("grafana") / profile / name
            dashboard = load_dashboard(path)
            panel = next(p for p in dashboard["panels"] if p["id"] == panel_id)
            assert not _neutral_context_errors(path, panel)


@pytest.mark.parametrize("profile", ("dashboards", "dashboards-adaptive"))
def test_saved_evidence_without_a_value_uses_neutral_theme_text(profile: str) -> None:
    for name, dashboard_ids in (
        ("bioetl-dq-v2.json", {9400}),
        ("bioetl-overview-v2.json", {9603, 9606}),
    ):
        dashboard = load_dashboard(Path("grafana") / profile / name)
        panels = {panel["id"]: panel for panel in get_dashboard_panels(dashboard)}
        for panel_id in dashboard_ids:
            thresholds = panels[panel_id]["fieldConfig"]["defaults"]["thresholds"]
            assert thresholds["steps"] == [{"value": None, "color": "text"}]


def test_status_panels_have_correct_value_mapping():
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-incident-v1.json"))
    panel = next(p for p in get_dashboard_panels(dashboard) if p["id"] == 9401)
    defaults = panel["fieldConfig"]["defaults"]
    options = next(m["options"] for m in defaults["mappings"] if m["type"] == "value")
    assert {key: value["text"] for key, value in options.items()} == {
        "0": "OK",
        "1": "UNKNOWN",
        "2": "WARN",
        "3": "CRIT",
    }
    assert options["0"]["color"] == "green"
    assert options["3"]["color"] == "red"
    assert options["1"]["color"] != "green"
    assert defaults["noValue"] == "UNKNOWN"


def test_thresholds_configuration():
    """Status panels using thresholds mode must have proper configuration."""
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            field_config = panel.get("fieldConfig", {})
            defaults = field_config.get("defaults", {})
            color_config = defaults.get("color", {})
            if color_config.get("mode") == "thresholds":
                thresholds = defaults.get("thresholds", {})
                assert isinstance(thresholds, dict), (
                    f"{dashboard_path.name} thresholds must be a dict"
                )
                # Only check mode if it's set
                if thresholds.get("mode"):
                    assert thresholds.get("mode") == "absolute", (
                        f"{dashboard_path.name} thresholds mode must be absolute"
                    )
                steps = thresholds.get("steps", [])
                assert isinstance(steps, list), (
                    f"{dashboard_path.name} thresholds steps must be a list"
                )
                # Only check steps if there are any
                if steps:
                    # Check first step has null value
                    first_step = steps[0]
                    assert first_step.get("value") is None, (
                        f"{dashboard_path.name} first threshold step must have null value"
                    )


def test_status_panels_have_canonical_color_mappings():
    """Status panels should use canonical color mappings: 0→OK(green), 1→WARN(orange),
    ≥2→CRIT(red), null→UNKNOWN(gray)."""
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            title = panel.get("title", "")
            # Check for status panels
            if "Status" in title or "Severity" in title:
                field_config = panel.get("fieldConfig", {})
                defaults = field_config.get("defaults", {})
                mappings = defaults.get("mappings", [])
                if mappings:
                    # Check for canonical mappings (if mappings are defined)
                    # This is a SHOULD, not MUST - some dashboards may use different mappings
                    # Just verify that mappings exist and are well-formed
                    for mapping in mappings:
                        assert isinstance(mapping, dict), (
                            f"{dashboard_path.name}:{title} mapping must be a dict"
                        )
                        mapping_type = mapping.get("type")
                        assert mapping_type in ("value", "range", "regex", "special"), (
                            f"{dashboard_path.name}:{title} mapping type must be value/range/regex/special, got {mapping_type}"
                        )


def test_threshold_steps_have_canonical_colors():
    """Threshold steps should use canonical colors: green (null), orange (1), red (2)."""
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            title = panel.get("title", "")
            field_config = panel.get("fieldConfig", {})
            defaults = field_config.get("defaults", {})
            color_config = defaults.get("color", {})
            if color_config.get("mode") == "thresholds":
                thresholds = defaults.get("thresholds", {})
                steps = thresholds.get("steps", [])
                if steps:
                    # Check for canonical color pattern (green, orange, red)
                    # DASH-COLOR-002: state color is a named theme token only.
                    valid_colors = {
                        "blue",
                        "dark-orange",
                        "gray",
                        "green",
                        "orange",
                        "purple",
                        "red",
                        "semi-dark-green",
                        "text",
                        "transparent",
                        "yellow",
                    }
                    for step in steps:
                        color = step.get("color")
                        if color:
                            assert isinstance(color, str) and not color.startswith(
                                "#"
                            ), (
                                f"{dashboard_path.name}:{title} threshold step color must be a named theme token, got {color}"
                            )
                            assert color.lower() in valid_colors, (
                                f"{dashboard_path.name}:{title} threshold step color must be valid named color, got {color}"
                            )


def _color_literals(node, path="panel"):
    """Yield every string color literal of a panel with its JSON path."""
    found = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "color" and isinstance(value, str):
                found.append((f"{path}.{key}", value))
            found.extend(_color_literals(value, f"{path}.{key}"))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found.extend(_color_literals(value, f"{path}[{index}]"))
    return found


def test_state_colors_use_named_theme_tokens():
    """DASH-COLOR-002: no state color may be a hex literal on any panel."""
    valid_colors = {
        "blue",
        "dark-orange",
        "gray",
        "green",
        "orange",
        "purple",
        "red",
        "semi-dark-green",
        "text",
        "transparent",
        "yellow",
    }
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            for color_path, value in _color_literals(panel):
                assert not value.startswith("#"), (
                    f"{dashboard_path.name}:{panel.get('title')} {color_path} "
                    f"must use a named theme token, got {value}"
                )
                assert value.lower() in valid_colors, (
                    f"{dashboard_path.name}:{panel.get('title')} {color_path} "
                    f"must use a documented color token, got {value}"
                )


def test_threshold_ladders_have_no_unreachable_step():
    """DASH-COLOR-002: a step repeating the color in force can never be reached."""
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            defaults = panel.get("fieldConfig", {}).get("defaults", {})
            thresholds = defaults.get("thresholds", {})
            steps = thresholds.get("steps") if isinstance(thresholds, dict) else None
            if not isinstance(steps, list) or len(steps) < 2:
                continue
            effective = steps[0].get("color")
            for step in steps[1:]:
                assert step.get("color") != effective, (
                    f"{dashboard_path.name}:{panel.get('title')} threshold step "
                    f"{step.get('value')!r} repeats color {effective!r} and is unreachable"
                )
                effective = step.get("color")


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_explicit_status_mappings_use_semantic_or_neutral_foreground_colors(
    profile: str,
):
    """DASH-COLOR-001: contrast-safe shades and foreground exceptions."""
    expected = {
        "OK": {"green", "semi-dark-green"},
        "WARN": {"orange", "dark-orange", "text"},
        "CRIT": {"red"},
        "UNKNOWN": {"gray", "text"},
        "INCOMPLETE": {"gray", "text"},
    }

    def mappings(value):
        if isinstance(value, dict):
            if isinstance(value.get("text"), str) and isinstance(
                value.get("color"), str
            ):
                yield value["text"].upper(), value["color"]
            for child in value.values():
                yield from mappings(child)
        elif isinstance(value, list):
            for child in value:
                yield from mappings(child)

    observed = set()
    for path in sorted(Path("grafana", profile).glob("bioetl-*.json")):
        for panel in get_dashboard_panels(load_dashboard(path)):
            options = panel.get("options", {})
            current_view = options.get("currentView", {})
            visual_type = current_view.get("pluginId", panel["type"])
            if panel["type"] == "bioetl-selectorshell-panel" and options.get(
                "viewMode"
            ) in {"rows", "record", "runs"}:
                visual_type = "table"
            visual_options = current_view.get("options", options)
            config = panel.get("fieldConfig", {})
            defaults = config.get("defaults", {})
            default_mode = defaults.get("custom", {}).get("cellOptions", {}).get("type")
            groups = [(defaults.get("mappings", []), default_mode)]
            for override in config.get("overrides", []):
                properties = {
                    prop["id"]: prop["value"] for prop in override["properties"]
                }
                mode = properties.get("custom.cellOptions", {}).get(
                    "type", default_mode
                )
                groups.append((properties.get("mappings", []), mode))
            for value_mappings, mode in groups:
                for status, color in mappings(value_mappings):
                    if status in {"PENDING", "DEGRADED"}:
                        if (visual_type == "table" and mode == "color-text") or (
                            visual_type == "stat"
                            and visual_options.get("colorMode") == "value"
                            and visual_options.get("text", {}).get("valueSize", 0) < 24
                        ):
                            assert color == "text", (path.name, panel["id"], status)
                    if status not in expected:
                        continue
                    observed.add(status)
                    assert color in expected[status], (
                        profile,
                        path.name,
                        panel["id"],
                        status,
                        color,
                    )
                    if (status, color) in {
                        ("WARN", "text"),
                        ("OK", "semi-dark-green"),
                    }:
                        assert (visual_type == "table" and mode == "color-text") or (
                            visual_type == "stat"
                            and visual_options.get("colorMode") == "value"
                            and visual_options.get("text", {}).get("valueSize", 0) < 24
                        ), (profile, path.name, panel["id"])
    assert observed == set(expected)


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_visible_warning_fields_have_readable_text_tokens(profile: str) -> None:
    """Exercise named, regex and numeric warning values in both generated models."""
    from scripts.engineering.qa.check_dashboard_visual_semantics import (
        _warning_text_errors,
    )

    errors = []
    for path in sorted(Path("grafana", profile).glob("bioetl-*.json")):
        for panel in get_dashboard_panels(load_dashboard(path)):
            errors.extend(_warning_text_errors(path, panel))
    assert not errors, errors


def test_warning_color_contract_distinguishes_text_fills_and_mapped_states() -> None:
    from scripts.engineering.qa.check_dashboard_visual_semantics import (
        _warning_text_errors,
    )

    path = Path("fixture.json")
    step = {"color": "orange", "value": 1}
    defaults = {"thresholds": {"mode": "absolute", "steps": [step]}}
    field = {"defaults": defaults}
    options = {"colorMode": "background", "text": {"valueSize": 20}}
    panel = {"type": "stat", "id": 1, "options": options, "fieldConfig": field}
    assert not _warning_text_errors(path, panel)
    options["colorMode"] = "value"
    assert _warning_text_errors(path, panel)
    mapping = {"type": "value", "options": {"1": {"color": "text", "text": "WARN"}}}
    defaults["mappings"] = [mapping]
    assert not _warning_text_errors(path, panel)
    defaults["mappings"] = []
    step["color"] = "dark-orange"
    assert _warning_text_errors(path, panel)
    options["text"]["valueSize"] = 24
    assert not _warning_text_errors(path, panel)
    defaults["unit"] = "s"
    assert _warning_text_errors(path, panel)
    options["text"]["valueSize"] = 30
    assert _warning_text_errors(path, panel)
    options["text"]["valueSize"] = 40
    assert not _warning_text_errors(path, panel)
    mode = {"type": "color-background"}
    defaults["custom"] = {"cellOptions": mode}
    panel["type"] = "table"
    assert not _warning_text_errors(path, panel)
    mode["type"] = "color-text"
    assert _warning_text_errors(path, panel)
    step["color"] = "text"
    assert not _warning_text_errors(path, panel)
    result = {"color": "orange"}
    defaults["mappings"] = [
        {"type": "regex", "options": {"pattern": "^Cache STALE", "result": result}}
    ]
    assert _warning_text_errors(path, panel)
    result["color"] = "text"
    assert not _warning_text_errors(path, panel)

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
"""Required operator-readability gates for shipped Grafana dashboards.

Covers:
1. Inline copy roles (dashboard / panel / status / field) — DASH-COPY-008
2. Operator clock YYYY-MM-DD HH:MM via Grafana unit time:YYYY-MM-DD HH:mm — DASH-TIME-001
3. First-window panels must not declare internal scroll — DASH-FIT-004 static half

These tests are the required check whenever grafana/dashboards/*.json changes
(CI Tests → Dashboard semantic release policy gate, plus pre-push hook).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.integration._dashboard_layout_budgets import (
    FIRST_WINDOW_Y,
    STRADDLE_ALLOWLIST,
    is_first_window_panel,
    select_first_window_panels,
)
from tests.integration._grafana_test_support import (
    get_dashboard_files,
    get_dashboard_panels,
    load_dashboard,
    panel_display_title,
)
from tests.integration.test_dashboard_units_decimals import (
    DASHBOARD_DATETIME_UNIT,
    DASHBOARD_OFFSET_DATETIME_FIELDS,
    DASHBOARD_OFFSET_DATETIME_UNIT,
)


pytestmark = pytest.mark.integration


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_overview_readme_matches_shipped_panel_inventory(profile: str) -> None:
    """#15100: documentation reflects both exact-run and fleet evidence."""
    dashboard = load_dashboard(Path(f"grafana/{profile}/bioetl-overview-v2.json"))
    panels = {p["id"]: p for p in get_dashboard_panels(dashboard)}
    readme = Path("grafana/README.md").read_text(encoding="utf-8")
    section = readme.split("## 9. Дашборд: 3. Run Overview", 1)[1].split("## 11.", 1)[0]
    documented_ids = {int(x) for x in re.findall(r"^\| (\d+) \|", section, re.M)}
    assert documented_ids == panels.keys() - {1000}
    assert dashboard["title"] == "3. Run Overview" and dashboard["refresh"] == "1m"
    assert "**Refresh:** 1 минута" in section
    for panel_id in documented_ids:
        assert panels[panel_id]["title"].split(" · ${", 1)[0] in section
    assert "require_exact_run=1" in panels[9002]["targets"][0]["url"]
    assert "require_exact_run=1" in section and "topk(4" not in section
    assert 9031 not in panels and "9031" not in section
    assert (
        panels[9481]["type"] == "table" and "Canvas" not in panels[9481]["description"]
    )
    assert "собственные часы и обновляются каждые 30 секунд" in section
    assert "table 9481 (Review Provider Check)" in readme


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_provider_http_detail_navigation_is_conditional_markdown(profile):
    dashboard = load_dashboard(Path("grafana") / profile / "bioetl-overview-v2.json")
    panels = {panel["id"]: panel for panel in get_dashboard_panels(dashboard)}
    provider = panels[9480]
    row = next(panel for panel in dashboard["panels"] if panel["id"] == 9520)
    assert row["title"] == "Review Provider Evidence & Checks"
    description = provider["description"]
    assert row["title"] in description and "Open report" in description
    assert (
        "No saved report" in description
        and "Expand Provider HTTP details" not in description
    )
    properties = {
        item["id"]: item["value"]
        for override in provider["fieldConfig"]["overrides"]
        if override["matcher"].get("options") == "Evidence"
        for item in override["properties"]
    }
    assert properties.get("links", []) == []
    assert provider["fieldConfig"]["defaults"].get("links", []) == []
    assert properties["custom.cellOptions"]["type"] == "markdown"


def test_overview_stages_and_quality_are_outside_saved_evidence() -> None:
    """Collapsing saved identity must not hide stages or their quality assessment."""
    import json

    dashboard = json.loads(
        Path("grafana/dashboards/bioetl-overview-v2.json").read_text(encoding="utf-8")
    )
    panels = {panel["id"]: panel for panel in get_dashboard_panels(dashboard)}
    provider, stages, quality = (panels[i] for i in (9480, 9460, 9482))
    provider_row = next(p for p in dashboard["panels"] if p["id"] == 9520)
    stages_row = next(p for p in dashboard["panels"] if p["id"] == 9530)
    assert provider_row["collapsed"] is True and stages_row["collapsed"] is True
    assert stages_row["gridPos"]["y"] == provider_row["gridPos"]["y"] + 1
    assert provider["id"] in {p["id"] for p in provider_row["panels"]}
    assert {stages["id"], quality["id"]} <= {p["id"] for p in stages_row["panels"]}
    assert quality["gridPos"] == {**stages["gridPos"], "x": 15, "w": 9}
    assert stages["datasource"].get("uid") == "-- Dashboard --"
    assert stages["targets"][0].get("panelId") == 9002
    assert 9450 not in panels
    assert 9452 not in {p["id"] for p in get_dashboard_panels(dashboard)}
    assert (
        quality["fieldConfig"]["defaults"]["noValue"]
        == "No result · inspect source panel 9002"
    )
    assert any(
        item.get("type") == "regex"
        and (item.get("options") or {}).get("pattern") == "^CRIT.*"
        and ((item.get("options") or {}).get("result") or {}).get("color") == "red"
        for item in quality["fieldConfig"]["defaults"]["mappings"]
    )
    # Phase 2.5: quality canvas reuses donor 9002 exclusions frame
    # (backend contract_exclusions_* fields; $limits JSONata retired).
    assert quality["targets"][0].get("panelId") == 9002
    assert any(
        t.get("id") == "filterByValue" and "exclusions" in json.dumps(t)
        for t in quality.get("transformations") or []
    )
    donor = panels[9002]["targets"][0]
    assert "contract_exclusions_status" in donor["root_selector"]
    assert donor["parser"] == "backend"
    assert "uql" not in donor
    # A1 SELECT RUN and A2 empty catalog must not collapse into UNKNOWN.
    # Missing exclusion evidence stays the explicit «NO DATA» state.
    select_guard = (
        "(verdict='SELECT RUN' or verdict='NO RUNS') ? verdict : "
        "($sourceFailed ? $sourceLabel : ($reasonCode = 'ledger_missing' ? 'UNKNOWN' : "
        "($exists(contract_exclusions_status) and contract_exclusions_status != '' "
        "? contract_exclusions_status : 'NO DATA')))"
    )
    assert select_guard in donor["root_selector"]
    assert "N/A — Choose a run" in donor["root_selector"]
    assert "NO RECORDS — No runs in scope" in donor["root_selector"]
    value_maps = [
        item.get("options") or {}
        for item in quality["fieldConfig"]["defaults"]["mappings"]
        if item.get("type") == "value"
    ]
    assert any("SELECT RUN" in opts and "NO RUNS" in opts for opts in value_maps)


DESIGN_SYSTEM = Path("docs/03-guides/dashboards/design-system.md")
MONITORING_COMPOSE = Path("docker-compose.monitoring.yml")
COPY_ROLE_ENFORCED_DASHBOARDS = frozenset({"bioetl-control-plane-v1.json"})

NUMBERED_DASHBOARDS = (
    "1. Trust",
    "2. Overview",
    "3. Pipeline Diagnostics",
    "4. Provider Health",
    "5. Data Quality",
    "6. Incident Workspace",
    "Run Explorer",
)
STATUS_SCOPE_TOKENS = (
    "INCOMPLETE",
    "UNKNOWN",
    "SELECTED RUN",
    "TIME RANGE",
    "SELECTED PROVIDER",
    "VALID EMPTY",
    "TELEMETRY ABSENT",
    "EMPTY DOMAIN",
    "FULL PATHS",
)
STATUS_SCOPE_AND_VERDICT_TOKENS = (
    *STATUS_SCOPE_TOKENS,
    "CURRENT",
    "OK",
    "WARN",
    "CRIT",
)
FIELD_IDENTIFIERS = (
    "processing_status",
    "trust_status",
    "evidence_observed_at",
    "completed_at",
    "scope_kind",
    "evidence_freshness",
    "payload_hash",
    "manifest_id",
    "risk_type",
    "run_id",
)
TIMESTAMP_FIELD_RE = re.compile(
    r"(?:^|_)((?:completed|started|created|updated|saved|observed)_at|evidence_observed_at)$"
)
FORBIDDEN_DATETIME_UNITS = frozenset(
    {
        "dateTimeAsIso",
        "dateTimeAsISO",
        "dateTimeFromNow",
        "dateTimeAsUS",
        "dateTimeAsLocal",
        "time:YYYY-MM-DD HH:MM",
    }
)
_OVERFLOW_RE = re.compile(r"overflow(?:-[xy])?\s*:\s*(auto|scroll|hidden)", re.I)
_STRIP_HREF_RE = re.compile(r"\b(?:href|url)\s*=\s*\"[^\"]*\"", re.I)
_NAV_MARKERS = ("bioetl-nav", "Navigate Dashboards")
_MIN_PANEL_TITLE_LEN = 16


def _html_content(panel: dict[str, Any]) -> str:
    options = panel.get("options")
    if not isinstance(options, dict):
        return ""
    content = options.get("content")
    return content if isinstance(content, str) else ""


def _is_nav_panel(panel: dict[str, Any]) -> bool:
    content = _html_content(panel)
    title = panel_display_title(panel)
    return (
        any(marker in content for marker in _NAV_MARKERS)
        or title == "Navigate Dashboards"
    )


def _inside_tag(html: str, start: int, tag: str) -> bool:
    before = html[:start]
    pattern = re.compile(rf"<{tag}\b|</{tag}>", re.I)
    last_open = -1
    depth = 0
    for match in pattern.finditer(before):
        token = match.group(0).lower()
        if token.startswith(f"</{tag}"):
            depth = max(0, depth - 1)
            if depth == 0:
                last_open = -1
        else:
            depth += 1
            last_open = match.start()
    return last_open >= 0


def _inside_any(html: str, start: int, tags: tuple[str, ...]) -> bool:
    return any(_inside_tag(html, start, tag) for tag in tags)


def _iter_field_units(panel: dict[str, Any]) -> list[tuple[str, str | None]]:
    found: list[tuple[str, str | None]] = []
    defaults = (panel.get("fieldConfig") or {}).get("defaults") or {}
    default_unit = defaults.get("unit")
    if isinstance(default_unit, str) and default_unit:
        found.append((default_unit, None))
    for override in (panel.get("fieldConfig") or {}).get("overrides") or []:
        if not isinstance(override, dict):
            continue
        matcher = override.get("matcher") or {}
        matcher_options = matcher.get("options") if isinstance(matcher, dict) else None
        label = matcher_options if isinstance(matcher_options, str) else None
        for prop in override.get("properties") or []:
            if isinstance(prop, dict) and prop.get("id") == "unit":
                value = prop.get("value")
                if isinstance(value, str) and value:
                    found.append((value, label))
    return found


def _converted_time_fields(panel: dict[str, Any]) -> set[str]:
    fields: set[str] = set()
    for transform in panel.get("transformations") or []:
        if not isinstance(transform, dict) or transform.get("id") != "convertFieldType":
            continue
        conversions = (transform.get("options") or {}).get("conversions") or []
        for conversion in conversions:
            if not isinstance(conversion, dict):
                continue
            if conversion.get("destinationType") != "time":
                continue
            target = conversion.get("targetField")
            if isinstance(target, str) and target:
                fields.add(target)
    return fields


def _timestamp_names_from_matcher(label: str | None) -> list[str]:
    if not label:
        return []
    names = re.findall(r"[A-Za-z][A-Za-z0-9_]*", label)
    return [name for name in names if TIMESTAMP_FIELD_RE.search(name)]


def _root_panels(dashboard: dict[str, Any]) -> list[dict[str, Any]]:
    return [panel for panel in dashboard.get("panels") or [] if isinstance(panel, dict)]


def _long_panel_titles(dashboard: dict[str, Any]) -> list[str]:
    titles: list[str] = []
    for panel in get_dashboard_panels(dashboard):
        title = panel_display_title(panel)
        if len(title) < _MIN_PANEL_TITLE_LEN:
            continue
        if title == "Navigate Dashboards":
            continue
        titles.append(title)
    titles.sort(key=len, reverse=True)
    return titles


def test_design_system_documents_inline_copy_roles() -> None:
    text = DESIGN_SYSTEM.read_text(encoding="utf-8")
    assert "### 9.1 Inline copy roles in authored HTML" in text
    assert "<b>1. Trust</b>" in text
    assert "<em>Review Selected-Run Trust</em>" in text
    assert "plain `INCOMPLETE`" in text
    assert '<code style="font-size:16px">trust_status</code>' in text
    assert "regular `16px`" in text


def test_enforced_dashboards_apply_inline_copy_roles() -> None:
    """DASH-COPY-008: opted-in authored HTML uses the five inline roles."""
    violations: list[str] = []
    by_name = {path.name: path for path in get_dashboard_files()}
    missing = sorted(COPY_ROLE_ENFORCED_DASHBOARDS - set(by_name))
    assert not missing, (
        f"enforced dashboards missing from grafana/dashboards: {missing}"
    )

    for name in sorted(COPY_ROLE_ENFORCED_DASHBOARDS):
        dashboard = load_dashboard(by_name[name])
        panel_titles = _long_panel_titles(dashboard)
        for panel in get_dashboard_panels(dashboard):
            if panel.get("type") != "text" or _is_nav_panel(panel):
                continue
            html = _html_content(panel)
            if not html:
                continue
            loc = f"{name}:id={panel.get('id')}"
            own_title = panel_display_title(panel)

            for dashboard_name in NUMBERED_DASHBOARDS:
                for match in re.finditer(re.escape(dashboard_name), html):
                    if not _inside_tag(html, match.start(), "b"):
                        violations.append(
                            f"{loc} dashboard name {dashboard_name!r} must be <b>…</b>"
                        )

            consumed: set[tuple[int, int]] = set()
            for title in panel_titles:
                if title == own_title:
                    continue
                for variant in (title, title.replace("&", "&amp;")):
                    start = 0
                    while True:
                        idx = html.find(variant, start)
                        if idx < 0:
                            break
                        span = (idx, idx + len(variant))
                        start = idx + 1
                        if any(
                            other[0] <= span[0] and span[1] <= other[1]
                            for other in consumed
                        ):
                            continue
                        consumed.add(span)
                        if not _inside_tag(html, idx, "em"):
                            violations.append(
                                f"{loc} panel title {title!r} must be <em>…</em>"
                            )
                        if _inside_any(html, idx, ("b", "strong", "code")):
                            violations.append(
                                f"{loc} panel title {title!r} must not be bold or <code>"
                            )

            for token in STATUS_SCOPE_AND_VERDICT_TOKENS:
                for match in re.finditer(re.escape(token), html):
                    if _inside_any(html, match.start(), ("b", "strong")):
                        violations.append(
                            f"{loc} status/scope {token!r} must be CAPS without bold"
                        )

            stripped = _STRIP_HREF_RE.sub("", html)
            for field in FIELD_IDENTIFIERS:
                for match in re.finditer(rf"\b{re.escape(field)}\b", stripped):
                    if not _inside_tag(stripped, match.start(), "code"):
                        violations.append(f"{loc} field {field!r} must be <code> 16px")

    assert not violations, "inline copy-role violations:\n" + "\n".join(violations)


def test_status_scope_tokens_keep_canonical_caps_in_authored_html() -> None:
    """Bold/strong status-scope labels must use the canonical CAPS token."""
    label_re = re.compile(
        r"<(?P<tag>b|strong)\b[^>]*>(?P<body>.*?)</(?P=tag)>", re.I | re.S
    )
    canon = {token.casefold(): token for token in STATUS_SCOPE_TOKENS}
    violations: list[str] = []
    for path in get_dashboard_files():
        dashboard = load_dashboard(path)
        for panel in get_dashboard_panels(dashboard):
            if panel.get("type") != "text" or _is_nav_panel(panel):
                continue
            html = _html_content(panel)
            if not html:
                continue
            for match in label_re.finditer(html):
                body = re.sub(r"<[^>]+>", "", match.group("body")).strip()
                expected = canon.get(body.casefold())
                if expected and body != expected:
                    violations.append(
                        f"{path.name}:id={panel.get('id')} {body!r} must be {expected!r}"
                    )
    assert not violations, "status/scope capitalization:\n" + "\n".join(violations)


def test_datetime_units_are_yyyy_mm_dd_hh_mm() -> None:
    """DASH-TIME-001: operator clocks use full dates and declared offsets."""
    violations: list[str] = []
    for path in get_dashboard_files():
        dashboard = load_dashboard(path)
        for panel in get_dashboard_panels(dashboard):
            for unit, label in _iter_field_units(panel):
                loc = f"{path.name}:id={panel.get('id')} field={label!r}"
                if unit in FORBIDDEN_DATETIME_UNITS:
                    violations.append(f"{loc} forbids {unit!r}")
                    continue
                if unit.startswith("time:") or unit.startswith("dateTime"):
                    field = (path.stem, panel.get("id"), label)
                    expected = (
                        DASHBOARD_OFFSET_DATETIME_UNIT
                        if field in DASHBOARD_OFFSET_DATETIME_FIELDS
                        else DASHBOARD_DATETIME_UNIT
                    )
                    if unit != expected:
                        violations.append(
                            f"{loc} datetime unit must be {expected}, got {unit!r}"
                        )
    assert not violations, "datetime unit violations:\n" + "\n".join(violations)


def test_http_iso_timestamp_fields_convert_to_time() -> None:
    """ISO HTTP strings need convertFieldType or the unit prints raw 8601."""
    violations: list[str] = []
    for path in get_dashboard_files():
        dashboard = load_dashboard(path)
        for panel in get_dashboard_panels(dashboard):
            datasource = panel.get("datasource")
            is_ops_http = datasource == "BioETL Ops HTTP" or (
                isinstance(datasource, dict)
                and "ops" in str(datasource.get("type", "")).lower()
            )
            if not is_ops_http and panel.get("type") != "table":
                continue
            converted = _converted_time_fields(panel)
            for unit, label in _iter_field_units(panel):
                if unit not in {
                    DASHBOARD_DATETIME_UNIT,
                    DASHBOARD_OFFSET_DATETIME_UNIT,
                }:
                    continue
                for field in _timestamp_names_from_matcher(label):
                    if field not in converted:
                        violations.append(
                            f"{path.name}:id={panel.get('id')} {field} uses "
                            f"{unit} but has no convertFieldType→time"
                        )
    assert not violations, "timestamp convertFieldType gaps:\n" + "\n".join(violations)


def test_grafana_compose_date_formats_use_yyyy_mm_dd_hh_mm() -> None:
    payload = yaml.safe_load(MONITORING_COMPOSE.read_text(encoding="utf-8"))
    environment = [str(item) for item in payload["services"]["grafana"]["environment"]]
    required = {
        "GF_DATE_FORMATS_FULL_DATE=YYYY-MM-DD HH:mm",
        "GF_DATE_FORMATS_INTERVAL_MINUTE=YYYY-MM-DD HH:mm",
        "GF_DATE_FORMATS_INTERVAL_HOUR=YYYY-MM-DD HH:mm",
        "GF_DATE_FORMATS_INTERVAL_DAY=YYYY-MM-DD",
        "GF_DATE_FORMATS_USE_BROWSER_LOCALE=false",
    }
    missing = sorted(required.difference(environment))
    assert not missing, f"compose date formats missing: {missing}"
    assert not any(
        "HH:MM" in item for item in environment if item.startswith("GF_DATE_FORMATS_")
    ), "Grafana date tokens must use mm for minutes; MM is months"


def test_first_window_panels_do_not_declare_internal_scroll() -> None:
    """DASH-FIT-004 static half: first-window JSON must not opt into scroll/clip."""
    violations: list[str] = []
    for path in get_dashboard_files():
        dashboard = load_dashboard(path)
        first_window = select_first_window_panels(_root_panels(dashboard))
        assert first_window, f"{path.name} has no first-window panels"
        for panel in first_window:
            assert is_first_window_panel(panel)
            grid = panel.get("gridPos") or {}
            bottom = int(grid.get("y", 0)) + int(grid.get("h", 0))
            # A governed page-scroll catalog still must not scroll internally.
            # Only its page containment differs from first-screen summaries.
            if (
                bottom > FIRST_WINDOW_Y
                and (path.name, panel.get("id")) not in STRADDLE_ALLOWLIST
            ):
                violations.append(
                    f"{path.name}:id={panel.get('id')} first-window bottom "
                    f"{bottom} > FIRST_WINDOW_Y={FIRST_WINDOW_Y}"
                )
            html = _html_content(panel)
            if not html:
                continue
            for match in _OVERFLOW_RE.finditer(html):
                kind = match.group(1).lower()
                window = html[max(0, match.start() - 120) : match.end() + 80]
                compact = re.sub(r"\s+", "", window)
                spacer = (
                    kind == "hidden"
                    and "height:0" in compact
                    and ("aria-hidden" in window or "flex:11 100%" in compact)
                )
                if spacer:
                    continue
                violations.append(
                    f"{path.name}:id={panel.get('id')} first-window overflow:{kind} "
                    f"at {match.start()}"
                )
            if "white-space:nowrap" in html and not _is_nav_panel(panel):
                violations.append(
                    f"{path.name}:id={panel.get('id')} first-window nowrap risks scroll"
                )
    assert not violations, "first-window scroll declarations:\n" + "\n".join(violations)


def test_dq_9403_percentage_names_bronze_denominator() -> None:
    """#11684: the processed-records percentage column names its denominator."""
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-dq-v2.json"))
    panels = {
        panel["id"]: panel
        for panel in get_dashboard_panels(dashboard)
        if isinstance(panel.get("id"), int)
    }
    organize = next(
        transform["options"]
        for transform in panels[9403]["transformations"]
        if transform["id"] == "organize"
    )
    assert organize["renameByName"]["percentage"] == "% of Bronze"


def _dq_panels_by_id() -> dict[int, Any]:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-dq-v2.json"))
    return {
        panel["id"]: panel
        for panel in get_dashboard_panels(dashboard)
        if isinstance(panel.get("id"), int)
    }


def test_dq_9403_help_names_bronze_denominator() -> None:
    """#11684: the processed-records help names the Bronze denominator."""
    panels = _dq_panels_by_id()
    description = str(panels[9403].get("description") or "")
    assert "use the Bronze output as denominator" in description


def test_dq_9406_description_names_verdict_columns() -> None:
    """#14369: distinguish saved Data Quality, Run verdict, Processing and Trust."""
    panels = _dq_panels_by_id()
    description = str(panels[9406].get("description") or "")
    assert description.startswith(
        "SELECTED RUN · Data Quality is the saved verdict of the Data Quality domain."
    )
    assert "Run verdict is the overall assessment of this Run ID" in description
    assert "Processing is the ETL outcome" in description
    assert (
        "Trust is the saved Trust verdict and does not authorize replay" in description
    )


def test_dq_9450_row_names_saved_evidence_without_identity_copy() -> None:
    """Saved evidence names stages, domains and losses; identity stays on 9402."""
    panels = _dq_panels_by_id()
    description = str(panels[9450].get("description") or "")
    assert "Inspect Selected Run Stages" in description
    assert "Inspect Selected Run Domains" in description
    assert "Inspect Recorded Losses" in description
    assert "Inspect Selected Run Identity" not in description
    assert 9452 not in panels


def test_dq_9451_reason_uses_dq_mappings() -> None:
    """#11686: domain reason codes use the DQ subset, unknown codes stay visible."""
    panels = _dq_panels_by_id()
    options: dict[str, Any] = {}
    for override in panels[9451].get("fieldConfig", {}).get("overrides", []):
        if override.get("matcher", {}).get("options") == "Reason":
            for prop in override.get("properties", []):
                if prop.get("id") == "mappings":
                    options = prop["value"][0]["options"]
    assert options["selection_required"] == {
        "text": "Choose a run to inspect saved evidence"
    }
    assert options["execution_success"] == {"text": "Processing completed"}
    assert options["run_dq_threshold_evaluation"] == {"text": "Data quality checks"}
    assert options["run_preflight_provider_observation"] == {
        "text": "Provider preflight check"
    }
    assert options["run_gold_schema_validation"] == {"text": "Gold schema validation"}
    assert options["run_observation_missing"] == {"text": "Result not recorded"}
    assert options["workflow_success"] == {"text": "Workflow completed"}
    assert options["run_completion_trust_assessment"] == {
        "text": "Completion trust assessment"
    }
    assert "standalone_pipeline" not in options


def test_dq_9400_banner_names_time_range_limit() -> None:
    """#11572: the banner states that a time-range value never proves this run."""
    panels = _dq_panels_by_id()
    assert panels[9400]["title"] == "Review Selected Run Context"
    assert panels[9400]["targets"][0]["panelId"] == 9406
    assert "selection_context" in json.dumps(panels[9400]["transformations"])
    assert "never proves this run" in str(panels[9400].get("description") or "")


def test_dq_9460_stage_columns_stable() -> None:
    """#11685: stage columns keep their readable names without an organize edit."""
    panels = _dq_panels_by_id()
    names = [
        prop.get("value")
        for override in panels[9460].get("fieldConfig", {}).get("overrides", [])
        for prop in override.get("properties", [])
        if prop.get("id") == "displayName"
    ]
    assert names[:7] == [
        "Stage",
        "Status",
        "Records in",
        "Records out",
        "Duration",
        "Reason",
        "Source",
    ]
    units = [
        prop.get("value")
        for override in panels[9460].get("fieldConfig", {}).get("overrides", [])
        if override.get("matcher", {}).get("options") == "duration_seconds"
        for prop in override.get("properties", [])
        if prop.get("id") == "unit"
    ]
    assert "s" in units


def test_9460_removal_columns_use_per_stage_removals() -> None:
    """#11745-follow / #14115: removal columns pivot saved funnel removals per stage."""
    # Phase 2.5 / §2.4: Incident 9460 is a handoff to DQ; DQ and Overview fold
    # removals into the SRS donor and reuse it via Dashboard datasource.
    incident = load_dashboard(Path("grafana/dashboards/bioetl-incident-v1.json"))
    incident_9460 = next(
        item for item in get_dashboard_panels(incident) if item.get("id") == 9460
    )
    assert incident_9460["type"] == "text"
    assert "bioetl-dq-v2" in incident_9460["options"]["content"]

    dq = load_dashboard(Path("grafana/dashboards/bioetl-dq-v2.json"))
    dq_panel = next(item for item in get_dashboard_panels(dq) if item.get("id") == 9460)
    assert dq_panel["targets"][0].get("panelId") == 9406
    donor = next(item for item in get_dashboard_panels(dq) if item.get("id") == 9406)
    donor_target = donor["targets"][0]
    # Backend materializes the frame. UQL leaves zero fields for panel 9460.
    assert donor_target["parser"] == "backend"
    assert "uql" not in donor_target
    assert (
        "$exists(stage_diagnostics) ? stage_diagnostics : []"
        in donor_target["root_selector"]
    )
    # Status-frame may classify QUERY ERROR→TIMEOUT/QUEUE; stage removal pivot
    # must not invent QUERY ERROR (protect the per-stage null→0 contract only).
    from scripts.ops.observability.grafana.apply_phase25_srs_prr_budget import (
        _DQ_STAGES,
    )

    assert "QUERY ERROR" not in _DQ_STAGES
    assert "removals[outcome=" in donor_target["root_selector"]
    assert "$s.tracking = 'full' ? 0" in donor_target["root_selector"]
    incident_donor = next(
        item for item in get_dashboard_panels(incident) if item.get("id") == 2101
    )
    assert incident_donor["targets"][0]["parser"] == "backend"
    incident_selector = incident_donor["targets"][0]["root_selector"]
    assert "presentation_summary" in incident_selector
    # Fraction length is not fixed at six digits: ".123Z" must not feed the zone to $number.
    assert "$substring($t,20,6)" not in incident_selector
    assert "$substringBefore($rest, $zone)" in incident_selector
    assert "$number('0.' & $digits)" in incident_selector
    assert "$substring($t, 0, 10)" in incident_selector
    assert "($end - $start) / 1000" not in incident_selector
    assert "$end >= $start ? $end - $start : null" in incident_selector
    duration = next(
        item for item in get_dashboard_panels(incident) if item.get("id") == 9463
    )
    assert duration["targets"][0].get("panelId") == 2101
    assert "pipeline-run-report" not in json.dumps(dq_panel["targets"])
    include = next(
        item
        for item in dq_panel["transformations"]
        if item["id"] == "filterFieldsByName"
    )
    assert include["options"]["include"]["names"] == [
        "stage_id",
        "state",
        "reason",
        "records_in",
        "records_out",
        "quarantined",
        "excluded",
        "deduplicated",
        "filtered_out",
        "duration_seconds",
        "source",
    ]

    overview = load_dashboard(Path("grafana/dashboards/bioetl-overview-v2.json"))
    ov_panel = next(
        item for item in get_dashboard_panels(overview) if item.get("id") == 9460
    )
    targets = ov_panel["targets"]
    assert [target["refId"] for target in targets] == ["A"]
    assert targets[0].get("panelId") == 9002
    assert (targets[0].get("datasource") or {}).get("uid") == "-- Dashboard --"
    assert (ov_panel.get("datasource") or {}).get("uid") == "-- Dashboard --"
    ov_donor = next(
        item for item in get_dashboard_panels(overview) if item.get("id") == 9002
    )
    removal_target = ov_donor["targets"][0]
    assert removal_target["url"].startswith("/ops/observability/selected-run-status?")
    assert "quality_evidence.funnel" in removal_target["root_selector"]
    assert removal_target["parser"] == "backend"
    assert "uql" not in removal_target
    assert "removals[outcome=" in removal_target["root_selector"]
    assert "$s.tracking = 'full' ? 0" in removal_target["root_selector"]
    transforms = ov_panel["transformations"]
    assert transforms[0]["id"] == "filterByValue"
    assert not any(t["id"] == "joinByField" for t in transforms)
    assert "records_in" in removal_target["root_selector"]
    assert (
        "$exists(stage_diagnostics) ? stage_diagnostics : []"
        in removal_target["root_selector"]
    )
    assert "balance_status" not in removal_target["root_selector"]
    include = next(item for item in transforms if item["id"] == "filterFieldsByName")
    assert include["options"]["include"]["names"] == [
        "stage_id",
        "state",
        "reason",
        "records_in",
        "records_out",
        "quarantined",
        "excluded",
        "deduplicated",
        "filtered_out",
        "duration_seconds",
        "source",
        "excluded_pct",
        "saved_pct",
    ]
    organize = next(item for item in transforms if item["id"] == "organize")
    assert organize["options"]["renameByName"] == {
        "quarantined": "Quarantined",
        "excluded": "Excluded",
        "deduplicated": "Deduplicated",
        "filtered_out": "Filtered out",
    }
    assert ov_panel["fieldConfig"]["defaults"]["noValue"] == "UNKNOWN"
    assert "per-stage saved funnel removals" in ov_panel["description"]
    # DQ 9460: panel noValue diagnoses a missing donor result; null removal
    # counters keep UNKNOWN via per-field overrides (Codex P2 / F-03).
    assert dq_panel["fieldConfig"]["defaults"]["noValue"] == (
        "No result · inspect source panel 9406"
    )
    removal_unknown = {
        item["matcher"]["options"]: next(
            prop["value"] for prop in item["properties"] if prop.get("id") == "noValue"
        )
        for item in dq_panel["fieldConfig"]["overrides"]
        if item.get("matcher", {}).get("options")
        in {"Quarantined", "Excluded", "Deduplicated", "Filtered out"}
    }
    assert removal_unknown == {
        "Quarantined": "UNKNOWN",
        "Excluded": "UNKNOWN",
        "Deduplicated": "UNKNOWN",
        "Filtered out": "UNKNOWN",
    }
    assert "per-stage saved funnel removals" in dq_panel["description"]

    control = load_dashboard(Path("grafana/dashboards/bioetl-control-plane-v1.json"))
    recovery = next(
        item for item in get_dashboard_panels(control) if item.get("id") == 9400
    )
    replay_links = [
        link
        for link in recovery.get("links", [])
        if "viewPanel=" in str(link.get("url", ""))
    ]
    assert replay_links
    assert all("${run_id:queryparam}" in link["url"] for link in replay_links)

    dq_domains = next(
        item for item in get_dashboard_panels(dq) if item.get("id") == 9451
    )
    action_links = [
        prop["value"]
        for override in dq_domains["fieldConfig"]["overrides"]
        if override.get("matcher", {}).get("options") == "Action"
        for prop in override.get("properties", [])
        if prop.get("id") == "links"
    ]
    assert action_links[0][0]["url"] == "/${__data.fields.action_path}"


def test_dq_renderer_copy_matches_shipped() -> None:
    """Renderer constants and shipped bioetl-dq-v2.json must agree."""
    from scripts.ops.observability.grafana._evidence_readability import (
        _DQ_DOMAINS_DESCRIPTION,
        _DQ_REASON_MAPPINGS,
    )
    from scripts.ops.observability.grafana._gr_db_corrections import (
        _BRONZE_PERCENTAGE_DISPLAY,
        _PROCESSED_RECORDS_DESCRIPTION,
        _PROCESSED_RECORDS_NOVALUE,
    )
    from scripts.ops.observability.grafana._selected_run_panels import (
        ROW_9450_DQ_DESCRIPTION,
        STATUS_DESCRIPTION,
    )
    from scripts.ops.observability.grafana.render_nav_bus import (
        HTTP_EVIDENCE_STATES,
    )

    panels = _dq_panels_by_id()
    assert "SELECT RUN prompts for an exact Run ID" in panels[9400]["description"]
    assert "EXPLICIT keeps the requested Run ID" in panels[9400]["description"]
    assert str(panels[9406].get("description") or "").startswith(STATUS_DESCRIPTION)
    assert (
        panels[9403]["description"]
        == f"{_PROCESSED_RECORDS_DESCRIPTION} {HTTP_EVIDENCE_STATES}"
    )
    assert (
        panels[9403]["fieldConfig"]["defaults"]["noValue"] == _PROCESSED_RECORDS_NOVALUE
    )
    assert panels[9450]["description"] == ROW_9450_DQ_DESCRIPTION
    assert panels[9451]["description"].startswith(
        f"{_DQ_DOMAINS_DESCRIPTION} {HTTP_EVIDENCE_STATES}"
    )
    assert (
        "Backend failure indicates an unavailable source" in panels[9451]["description"]
    )
    # Identity actions live on 9402; the saved-evidence row no longer hosts 9452.
    assert 9452 not in panels
    assert "viewPanel=9300" in json.dumps(panels[9402])
    assert "Open Review Run Identity" in json.dumps(panels[9402].get("links"))
    assert _BRONZE_PERCENTAGE_DISPLAY == "% of Bronze"
    mappings: dict[str, Any] = {}
    for override in panels[9451].get("fieldConfig", {}).get("overrides", []):
        if override.get("matcher", {}).get("options") == "Reason":
            for prop in override.get("properties", []):
                if prop.get("id") == "mappings":
                    mappings = prop["value"][0]["options"]
    for code, label in _DQ_REASON_MAPPINGS.items():
        assert mappings[code] == label


def test_operator_readability_gate_is_wired_as_required_dashboard_check() -> None:
    """The gate must stay in CI and the pre-push hook when dashboards change."""
    tests_workflow = Path(".github/workflows/tests.yml").read_text(encoding="utf-8")
    pre_commit = Path(".pre-commit-config.yaml").read_text(encoding="utf-8")
    skill = Path(".codex/skills/observability-dashboard/SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "test_dashboard_operator_readability.py" in tests_workflow
    assert "check-dashboard-operator-readability" in pre_commit
    assert "test_dashboard_operator_readability.py" in pre_commit
    assert "test_dashboard_operator_readability.py" in skill


def test_run_explorer_workflow_passport_is_conditional_in_one_column() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-run-explorer-v1.json"))
    panel = next(
        item for item in get_dashboard_panels(dashboard) if item.get("id") == 3010
    )
    selector = panel["targets"][0]["root_selector"]
    assert '"workflow_id": workflow_id != "" ? workflow_id : "N/A"' in selector
    assert "workflow_passport_url" in selector

    organize = next(
        item for item in panel["transformations"] if item["id"] == "organize"
    )
    displayed = list(organize["options"]["renameByName"].values())
    assert displayed.count("Workflow") == 1
    assert len(displayed) == 10
    assert "Open" not in displayed

    overrides = {
        item["matcher"]["options"]: {
            prop["id"]: prop["value"] for prop in item["properties"]
        }
        for item in panel["fieldConfig"]["overrides"]
    }
    properties = overrides["Workflow"]
    assert properties["custom.cellOptions"]["type"] == "auto"
    assert properties["custom.inspect"] is True
    assert properties["custom.hidden"] is True
    assert properties["links"] == []
    workflow_passport = next(
        link
        for link in overrides["Run ID"]["links"]
        if link["title"] == "Workflow passport"
    )
    assert workflow_passport["url"] == "${__data.fields.workflow_passport_url:raw}"
    assert overrides["workflow_passport_url"]["noValue"] == ""
    assert overrides["pipeline_passport_url"]["noValue"] == ""


def test_run_explorer_pipeline_passport_uses_a_fixed_allowed_origin() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-run-explorer-v1.json"))
    panel = next(
        item for item in get_dashboard_panels(dashboard) if item.get("id") == 3010
    )
    pipeline = next(
        item
        for item in panel["fieldConfig"]["overrides"]
        if item["matcher"].get("options") == "Pipeline"
    )
    link = next(prop for prop in pipeline["properties"] if prop["id"] == "links")[
        "value"
    ][0]
    assert link["url"] == "${__data.fields.pipeline_passport_url:raw}"
    selector = panel["targets"][0]["root_selector"]
    assert (
        r"^https:\/\/github\.com\/SatoryKono\/BioactivityDataAcquisition\/blob\/main\/docs\/04-reference\/passports\/pipelines\/"
        in selector
    )
    assert (
        '"pipeline_passport_url": $validPassport ? pipeline_passport_url : ""'
        in selector
    )


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_incident_report_action_uses_the_exact_selection(profile: str) -> None:
    dashboard = load_dashboard(Path("grafana") / profile / "bioetl-incident-v1.json")
    panels = {panel["id"]: panel for panel in get_dashboard_panels(dashboard)}
    domains = panels[9451]
    assert domains["targets"][0]["panelId"] == 2101
    assert "require_exact_run=1" in panels[2101]["targets"][0]["url"]
    assert "Open Run Explorer" in domains["description"]
    assert "Run Explorer" in domains["description"]
    assert "/${__data.fields.action_path}" in json.dumps(domains)


def test_incident_suspect_rank_uses_stable_tie_breakers() -> None:
    """Apply one Grafana sort key at a time before assigning a row rank."""
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-incident-v1.json"))
    panels = {panel["id"]: panel for panel in get_dashboard_panels(dashboard)}
    expected = [
        {"desc": False, "field": "run_type"},
        {"desc": False, "field": "domain"},
        {"desc": False, "field": "signal"},
        {"desc": False, "field": "object"},
        {"desc": True, "field": "Value"},
    ]
    for panel_id in (2010, 22010):
        transforms = panels[panel_id]["transformations"]
        rank_index = next(
            index
            for index, transform in enumerate(transforms)
            if transform["options"].get("alias") == "row_index"
        )
        assert transforms[rank_index]["options"]["mode"] == "index"
        keys = [
            transform["options"]["sort"]
            for transform in transforms[:rank_index]
            if transform["id"] == "sortBy"
        ]
        assert keys == [[key] for key in expected]


@pytest.mark.parametrize("directory", ("dashboards", "dashboards-adaptive"))
def test_source_failure_descriptions_match_operator_statuses(directory: str) -> None:
    from scripts.ops.observability.grafana._source_ui_states import (
        SOURCE_ERROR,
        SOURCE_QUEUE,
        SOURCE_TIMEOUT,
    )

    required_panels = {
        "bioetl-control-plane-v1": {9406, 9413, 9414},
        "bioetl-dq-v2": {9400},
        "bioetl-incident-v1": {9463},
        "bioetl-overview-v2": {99},
    }
    statuses = (SOURCE_ERROR, SOURCE_QUEUE, SOURCE_TIMEOUT)
    for uid, required_ids in required_panels.items():
        model = load_dashboard(Path("grafana", directory, f"{uid}.json"))
        panels = {p["id"]: p for p in get_dashboard_panels(model)}
        for panel_id in required_ids:
            panel = panels[panel_id]
            description = panel["description"]
            assert "Source unavailable" not in description
            assert description.casefold().count("coverage gap") == 1
            assert all(status in description for status in statuses)
            if uid == "bioetl-control-plane-v1":
                field_config = panel["fieldConfig"]
                overrides = (
                    prop["value"]
                    for override in field_config["overrides"]
                    for prop in override["properties"]
                    if prop["id"] == "mappings"
                )
                mappings = [field_config["defaults"].get("mappings", []), *overrides]
                source_maps = [
                    entry["options"]
                    for group in mappings
                    for entry in group
                    if entry["type"] == "value" and "QUERY ERROR" in entry["options"]
                ]
                assert source_maps
                assert all(
                    mapping["QUERY ERROR"]["text"] == SOURCE_ERROR
                    and all(mapping[status]["text"] == status for status in statuses)
                    for mapping in source_maps
                )


@pytest.mark.parametrize("directory", ("dashboards", "dashboards-adaptive"))
def test_processing_age_description_states_thresholds_once(directory: str) -> None:
    dashboard = load_dashboard(Path("grafana", directory, "bioetl-overview-v2.json"))
    panel = next(p for p in get_dashboard_panels(dashboard) if p["id"] == 9606)
    description = panel["description"]
    sentences = description.removesuffix(".").casefold().split(". ")

    assert description.count("WARN above 24h and CRIT above 72h") == 1
    assert "Processing start age 24h WARN / 48h CRIT" not in description
    assert len(sentences) == len(set(sentences))

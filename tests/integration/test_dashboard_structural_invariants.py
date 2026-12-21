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
"""Structural and integrity invariants for shipped Grafana dashboards.

These tests lock in JSON-structural, datasource, link, visualization, and
fail-closed invariants that are cheap to verify statically and were previously
uncovered by the existing dashboard test surface. They enforce the normative
contract in ``docs/01-requirements/DASHBOARD_REQUIREMENTS.md``:
``DASH-DATA-003``/``DASH-DATA-004``, ``DASH-SEC-001``, ``DASH-STATE-003``,
``DASH-META-002``, ``DASH-LAYOUT-002``, ``DASH-LINK-001``/``DASH-LINK-002``,
``DASH-VIZ-001``/``DASH-VIZ-002``, ``DASH-PERF-002``, and ``DASH-COPY-002``.

Scope note: assertions are calibrated against the currently shipped dashboards
so they encode known-good behaviour and act as regression guards (not
aspirational rewrites).
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml
from typing import Any

import pytest

from scripts.engineering.qa.dashboard_data_bearing import (
    datasource_uid,
    extract_query_bindings,
    index_panels_by_id,
    iter_enabled_target_dicts,
)
from tests.integration._dashboard_layout_budgets import (
    LAYOUT_PROFILES,
    layout_dashboard_files,
    service_files,
)
from tests.integration._grafana_dashboard_links_support import (
    _RANKED_ACTION_LINK,
    _ranked_action_routes,
)
from tests.integration._grafana_test_support import (
    _collect_dashboard_links,
    get_dashboard_files,
    get_dashboard_panels,
    load_dashboard,
)

pytestmark = pytest.mark.integration


# --- Allowlists calibrated from the shipped surface -------------------------

# Canonical modern panel plugin types used by the shipped suite. Legacy `graph`
# and unknown/typo plugin types are intentionally rejected.
ALLOWED_PANEL_TYPES = frozenset(
    {
        "text",
        "canvas",
        "row",
        "stat",
        "gauge",
        "bargauge",
        "table",
        "timeseries",
        "state-timeline",
        "heatmap",
    }
)

# Deterministic single/aggregate reducers permitted for stat/gauge panels.
ALLOWED_REDUCER_CALCS = frozenset(
    {
        "lastNotNull",
        "last",
        "first",
        "firstNotNull",
        "min",
        "max",
        "mean",
        "sum",
        "count",
        "range",
        "delta",
        "diff",
    }
)

# Link URL schemes allowed anywhere in a shipped dashboard. The single absolute
# HTTP exception is the local Prometheus targets UI (BioETL is local-only).
_ALLOWED_URL_PREFIXES = (
    "/",
    "https://github.com/SatoryKono/BioactivityDataAcquisition/",
    "data:text/plain,",
    "http://localhost:9090/",
)

# HTML text panels must not carry executable or embedding vectors.
_FORBIDDEN_HTML_PATTERNS = (
    re.compile(r"<\s*script", re.IGNORECASE),
    re.compile(r"<\s*iframe", re.IGNORECASE),
    re.compile(r"<\s*object", re.IGNORECASE),
    re.compile(r"<\s*embed", re.IGNORECASE),
    re.compile(r"javascript:", re.IGNORECASE),
    re.compile(r"\son[a-z]+\s*=", re.IGNORECASE),
)

_D_UID_RE = re.compile(r"/d/([^/?&#]+)")
# action_path producers. The Data Quality donor (panel 9406) projects two
# dashboard handoffs; the Ops HTTP selected-run supplier returns two path
# templates. A link may only bind one of these contracted values.
_ACTION_PATH_DONOR_TEMPLATES = (
    "/d/bioetl-overview-v2/3-run-overview",
    "/d/bioetl-run-explorer-v1/1-run-explorer",
)
_ACTION_PATH_SUPPLIER_TEMPLATES = (
    "d/bioetl-run-explorer-v1/1-run-explorer?var-run_id=-",
    "api/datasources/proxy/uid/bioetl-ops-http/ops/observability/"
    "pipeline-run-report-artifact?",
)
_ACTION_PATH_QUERY_LINK = (
    "${__data.fields.action_path:raw}"
    "?${workflow:queryparam}&${pipeline:queryparam}&${run_type:queryparam}"
    "&${run_id:queryparam}&${__data.fields.action_query:raw}&${__url_time_range}"
)
_ACTION_PATH_ARTIFACT_LINK = "/${__data.fields.action_path}"
_DONOR_ACTION_PATH_RE = re.compile(r"'action_path':([^,]+)")
_PIPELINE_PASSPORT_ORIGIN_GUARD = (
    r"^https:\/\/github\.com\/SatoryKono\/BioactivityDataAcquisition\/"
    r"blob\/main\/docs\/04-reference\/passports\/pipelines\/[A-Za-z0-9_-]+\.md$"
)
_PIPELINE_PASSPORT_FAIL_CLOSED = (
    '"pipeline_passport_url": $validPassport ? pipeline_passport_url : ""'
)
_WORKFLOW_PASSPORT_ORIGIN_GUARD = _PIPELINE_PASSPORT_ORIGIN_GUARD.replace(
    "pipelines", "workflows"
)
_WORKFLOW_PASSPORT_FAIL_CLOSED = (
    '"workflow_passport_url": $validWorkflowPassport ? workflow_passport_url : ""'
)


def _supplier_action_path_templates() -> tuple[str, ...]:
    """Return the path templates the Ops HTTP supplier may hand to a link."""
    from bioetl.interfaces.http._selected_run_presentation import (
        PIPELINE_RUN_REPORT_ARTIFACT_PROXY_PATH,
        RUN_EXPLORER_SELECT_PATH,
    )

    return (RUN_EXPLORER_SELECT_PATH, PIPELINE_RUN_REPORT_ARTIFACT_PROXY_PATH)


_MAX_DATA_POINTS_CEILING = 5000
_GRID_COLUMNS = 24


def _panel_datasources(panel: dict[str, Any]):
    """Yield panel/target datasources including Adaptive currentView queries."""
    if "datasource" in panel:
        yield panel.get("datasource")
    for _, target in iter_enabled_target_dicts(panel):
        if target is not None and "datasource" in target:
            yield target.get("datasource")


def _datasource_probe(datasource: Any) -> str:
    """Lowercased type|uid|string probe used for removed-datasource checks."""
    if isinstance(datasource, str):
        return datasource.lower()
    if isinstance(datasource, dict):
        return f"{datasource.get('type', '')}|{datasource.get('uid', '')}".lower()
    return ""


def _shipped_uids() -> set[str]:
    uids: set[str] = set()
    for dashboard_path in get_dashboard_files():
        uid = load_dashboard(dashboard_path).get("uid")
        if isinstance(uid, str) and uid:
            uids.add(uid)
    return uids


def _is_background_verdict_stat(panel: dict[str, Any]) -> bool:
    """Designated first-screen current-status severity card (design §2.1)."""
    return panel.get("type") == "stat" and (
        (panel.get("options") or {}).get("colorMode") == "background"
    )


# --- 1. Unique panel ids ----------------------------------------------------


def test_panel_ids_are_unique_within_each_dashboard() -> None:
    """Duplicate panel ids break data links, repeats, and row expansion."""
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        seen: dict[int, str] = {}
        for panel in get_dashboard_panels(dashboard):
            panel_id = panel.get("id")
            if panel_id is None:
                continue
            assert panel_id not in seen, (
                f"{dashboard_path.name} has duplicate panel id={panel_id} "
                f"({seen.get(panel_id)!r} and {panel.get('title')!r})"
            )
            seen[panel_id] = str(panel.get("title"))


# --- 2. Root id must be null (provisioning-safe) ----------------------------


def test_dashboard_root_id_is_null() -> None:
    """Provisioned JSON must not carry a numeric root id (import collisions)."""
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        assert dashboard.get("id") is None, (
            f"{dashboard_path.name} root 'id' must be null, got {dashboard.get('id')!r}"
        )


# --- 3. Panels fit inside the 24-column grid --------------------------------


def test_panels_fit_within_grid_columns() -> None:
    """gridPos must stay within the 24-column grid with positive extents."""
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            grid = panel.get("gridPos")
            if not isinstance(grid, dict):
                continue
            x = int(grid.get("x", 0))
            y = int(grid.get("y", 0))
            w = int(grid.get("w", 0))
            h = int(grid.get("h", 0))
            ident = f"{dashboard_path.name}:id={panel.get('id')} {panel.get('title')!r}"
            assert x >= 0 and y >= 0, f"{ident} gridPos x/y must be non-negative"
            assert w >= 1 and h >= 1, f"{ident} gridPos w/h must be positive"
            assert x + w <= _GRID_COLUMNS, (
                f"{ident} exceeds the {_GRID_COLUMNS}-column grid (x={x}, w={w})"
            )


# --- 4. Datasource allowlist ------------------------------------------------


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_panel_datasources_use_allowed_identities(profile: str) -> None:
    """Check every active binding, including invalid siblings of a valid one."""
    for dashboard_path in (*layout_dashboard_files(profile), *service_files(profile)):
        dashboard = load_dashboard(dashboard_path)
        panels = index_panels_by_id(dashboard["panels"])
        for panel in panels.values():
            ident = f"{profile}:{dashboard_path.name}:id={panel['id']}"
            for source in _panel_datasources(panel):
                assert datasource_uid(source) is not None, (
                    f"{ident} unknown datasource {source!r}"
                )
            for binding in extract_query_bindings(panel, panels_by_id=panels):
                assert binding.valid, f"{ident} {binding}"


# --- 5. Removed Loki/Tempo/quarantine-explorer datasources stay gone --------


def test_no_removed_loki_tempo_or_quarantine_datasources() -> None:
    """ADR-010: Loki/Tempo and the :8081 quarantine explorer were removed."""
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            for datasource in _panel_datasources(panel):
                probe = _datasource_probe(datasource)
                assert "loki" not in probe and "tempo" not in probe, (
                    f"{dashboard_path.name}:id={panel.get('id')} references removed "
                    f"datasource {datasource!r}"
                )
            for target in panel.get("targets", []) or []:
                if not isinstance(target, dict):
                    continue
                url = str(target.get("url") or "")
                assert ":8081" not in url, (
                    f"{dashboard_path.name}:id={panel.get('id')} references removed "
                    f"quarantine-explorer endpoint {url!r}"
                )


# --- 6. HTML text panels are sanitizer-safe ---------------------------------


def test_html_text_panels_have_no_executable_or_embed_vectors() -> None:
    """HTML panels must not carry <script>/<iframe>/js:/on*= vectors."""
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            options = panel.get("options") or {}
            if options.get("mode") != "html":
                continue
            content = str(options.get("content") or "")
            for pattern in _FORBIDDEN_HTML_PATTERNS:
                assert not pattern.search(content), (
                    f"{dashboard_path.name}:id={panel.get('id')} HTML content matches "
                    f"forbidden pattern {pattern.pattern!r}"
                )


# --- 7. Link URLs are relative, canonical GitHub, or allowlisted ------------


def test_link_urls_use_allowlisted_schemes() -> None:
    """All dashboard/panel/data links must use safe, non-arbitrary URLs."""
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for link in _collect_dashboard_links(dashboard):
            url = str(link.get("url") or "")
            if not url:
                continue
            if url == "${__data.fields.report_url:raw}":
                # This field is produced by the bounded Ops report index, whose
                # unit contract fixes the proxy endpoint and encodes row identity.
                assert dashboard_path.name in {
                    "bioetl-run-explorer-v1.json",
                    "bioetl-dq-v2.json",
                }
                report_table = next(
                    p
                    for p in dashboard["panels"]
                    if p["id"]
                    == (
                        3010
                        if dashboard_path.name == "bioetl-run-explorer-v1.json"
                        else 9406
                    )
                )
                assert report_table["datasource"] == {
                    "type": "yesoreyeram-infinity-datasource",
                    "uid": "bioetl-ops-http",
                }
                assert report_table["targets"][0]["url"].startswith(
                    "/ops/observability/pipeline-run-report"
                )
                continue
            if url in {
                "${__data.fields.pipeline_passport_url:raw}",
                "${__data.fields.workflow_passport_url:raw}",
            }:
                # Run Explorer bounds pipeline_passport_url in JSONata to the
                # canonical GitHub pipelines passport directory and falls back
                # to "" when absent/invalid so broken links never target root.
                assert dashboard_path.name == "bioetl-run-explorer-v1.json"
                report_table = next(p for p in dashboard["panels"] if p["id"] == 3010)
                assert report_table["datasource"] == {
                    "type": "yesoreyeram-infinity-datasource",
                    "uid": "bioetl-ops-http",
                }
                assert report_table["targets"][0]["url"].startswith(
                    "/ops/observability/pipeline-run-report"
                )
                root_selector = str(
                    report_table["targets"][0].get("root_selector") or ""
                )
                if url == "${__data.fields.pipeline_passport_url:raw}":
                    assert _PIPELINE_PASSPORT_ORIGIN_GUARD in root_selector
                    assert _PIPELINE_PASSPORT_FAIL_CLOSED in root_selector
                else:
                    assert _WORKFLOW_PASSPORT_ORIGIN_GUARD in root_selector
                    assert _WORKFLOW_PASSPORT_FAIL_CLOSED in root_selector
                continue
            if url.startswith("${__data.fields.action_path:raw}"):
                # Identity handoff: the donor projects dashboard paths, and the
                # link must bind the exact contracted template.
                assert dashboard_path.name == "bioetl-dq-v2.json"
                assert url == _ACTION_PATH_QUERY_LINK
                donor = next(p for p in dashboard["panels"] if p["id"] == 9406)
                assert donor["targets"][0]["url"].startswith(
                    "/ops/observability/selected-run-status"
                )
                root_selector = str(donor["targets"][0].get("root_selector") or "")
                donor_paths = {
                    path
                    for segment in _DONOR_ACTION_PATH_RE.findall(root_selector)
                    for path in re.findall(r"'([^']+)'", segment)
                }
                assert donor_paths == set(_ACTION_PATH_DONOR_TEMPLATES)
                continue
            if url == _ACTION_PATH_ARTIFACT_LINK:
                # Saved-run report handoff: the Ops HTTP selected-run supplier
                # owns the path in both donor dashboards.
                assert dashboard_path.name in {
                    "bioetl-dq-v2.json",
                    "bioetl-incident-v1.json",
                }
                assert (
                    _supplier_action_path_templates() == _ACTION_PATH_SUPPLIER_TEMPLATES
                )
                assert any(
                    str(target.get("url") or "").startswith(
                        "/ops/observability/selected-run-status"
                    )
                    for panel in get_dashboard_panels(dashboard)
                    for target in panel.get("targets") or []
                ), "action_path handoff needs the selected-run-status supplier"
                continue
            assert url.startswith(_ALLOWED_URL_PREFIXES), (
                f"{dashboard_path.name} link {link.get('title')!r} uses a "
                f"non-allowlisted URL: {url!r}"
            )


# --- 8. Internal /d/<uid> links resolve to a shipped dashboard --------------


def test_internal_dashboard_links_resolve_to_shipped_uids() -> None:
    """Every /d/<uid> handoff must point to an actually shipped dashboard."""
    shipped = _shipped_uids()
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for link in _collect_dashboard_links(dashboard):
            url = str(link.get("url") or "")
            match = _D_UID_RE.search(url)
            if not match:
                continue
            target_uid = match.group(1)
            if url == _RANKED_ACTION_LINK:
                assert dashboard["uid"] == "bioetl-incident-v1"
                panel = next(p for p in dashboard["panels"] if p.get("id") == 2010)
                expr = panel["targets"][0]["expr"]
                resolved = set(re.findall(r'"action","([a-z0-9-]+)/', expr))
                assert resolved == {
                    _D_UID_RE.search(route).group(1)
                    for route in _ranked_action_routes()
                }
                assert resolved <= shipped
                continue
            if target_uid == "${__data.fields.action_dashboard_uid}":
                # Dynamic First Action handoffs appear on several boards; the
                # ranked-incident label contract applies only on Incident Workspace.
                if dashboard["uid"] != "bioetl-incident-v1":
                    continue
                panel = next(p for p in dashboard["panels"] if p.get("id") == 2010)
                sources = re.findall(
                    r"\bbioetl_incident_ranked_[a-z_]+\b",
                    panel["targets"][0]["expr"],
                )
                rules = yaml.safe_load(
                    Path("grafana/prometheus-rules/bioetl_observability.yml").read_text(
                        encoding="utf-8"
                    )
                )
                # Resolve transitive recording-rule dependencies, not only inline expressions.
                for _ in range(10):
                    expanded = set(sources)
                    for group in rules["groups"]:
                        for rule in group["rules"]:
                            if rule.get("record") in sources:
                                expanded.update(
                                    re.findall(
                                        r"\bbioetl_incident_ranked_[a-z_]+\b",
                                        rule["expr"],
                                    )
                                )
                    if expanded == set(sources):
                        break
                    sources = list(expanded)
                resolved = {
                    target
                    for group in rules["groups"]
                    for rule in group["rules"]
                    if rule.get("record") in sources
                    for target in (
                        [rule["labels"]["action_dashboard_uid"]]
                        if "action_dashboard_uid" in rule.get("labels", {})
                        else re.findall(
                            r'"action_dashboard_uid", "([a-z0-9-]+)"', rule["expr"]
                        )
                    )
                }
                assert resolved == {
                    "bioetl-overview-v2",
                    "bioetl-dq-v2",
                }
                assert resolved <= shipped
                continue
            assert target_uid in shipped, (
                f"{dashboard_path.name} link {link.get('title')!r} points to "
                f"unknown dashboard uid {target_uid!r} (dangling handoff)"
            )


# --- 9. reduceOptions.calcs use deterministic reducers ----------------------


def test_reduce_option_calcs_are_deterministic() -> None:
    """stat/gauge reducers must be a known deterministic reducer set."""
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            reduce_options = (panel.get("options") or {}).get("reduceOptions") or {}
            calcs = reduce_options.get("calcs")
            if calcs is None:
                continue
            assert isinstance(calcs, list) and calcs, (
                f"{dashboard_path.name}:id={panel.get('id')} reduceOptions.calcs "
                "must be a non-empty list when present"
            )
            for calc in calcs:
                assert calc in ALLOWED_REDUCER_CALCS, (
                    f"{dashboard_path.name}:id={panel.get('id')} uses non-deterministic "
                    f"reducer {calc!r}"
                )


# --- 10. maxDataPoints stays bounded when set -------------------------------


def test_max_data_points_are_bounded_when_present() -> None:
    """A set maxDataPoints must be a sane positive bound (performance guard)."""
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            mdp = panel.get("maxDataPoints")
            if mdp is None:
                continue
            assert isinstance(mdp, int) and not isinstance(mdp, bool), (
                f"{dashboard_path.name}:id={panel.get('id')} maxDataPoints must be int"
            )
            assert 1 <= mdp <= _MAX_DATA_POINTS_CEILING, (
                f"{dashboard_path.name}:id={panel.get('id')} maxDataPoints={mdp} "
                f"out of bounds [1, {_MAX_DATA_POINTS_CEILING}]"
            )


# --- 11. Panel type allowlist (ban legacy graph / unknown plugins) ----------


def test_panel_types_are_allowlisted() -> None:
    """Panels must use canonical modern plugin types; legacy graph is banned."""
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            panel_type = panel.get("type")
            assert panel_type in ALLOWED_PANEL_TYPES, (
                f"{dashboard_path.name}:id={panel.get('id')} uses non-allowlisted "
                f"panel type {panel_type!r}"
            )


# --- 12. Current-status verdict cards fail closed (noValue) ------------------


def test_current_status_cards_fail_closed_no_value() -> None:
    """Missing data cannot masquerade as successful background severity."""
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            if not _is_background_verdict_stat(panel):
                continue
            defaults = (panel.get("fieldConfig") or {}).get("defaults") or {}
            no_value = defaults.get("noValue")
            ident = f"{dashboard_path.name}:id={panel.get('id')} {panel.get('title')!r}"
            assert no_value is not None, (
                f"{ident} background verdict card must set fieldConfig.defaults.noValue"
            )
            if (
                dashboard_path.name == "bioetl-control-plane-v1.json"
                and panel.get("id") == 9422
            ):
                assert no_value == (
                    "SELECT RUN if no Run ID is selected. "
                    "SOURCE TIMEOUT / SOURCE QUEUE / SOURCE ERROR if the source failed."
                )
                mappings = defaults["mappings"]
                values = next(m["options"] for m in mappings if m["type"] == "value")
                assert values["QUERY ERROR"] == {
                    "text": "SOURCE ERROR",
                    "color": "red",
                }
                assert values["SOURCE TIMEOUT"] == {
                    "text": "SOURCE TIMEOUT",
                    "color": "orange",
                }
                assert values["SOURCE QUEUE"] == {
                    "text": "SOURCE QUEUE",
                    "color": "orange",
                }
                null = next(m["options"] for m in mappings if m["type"] == "special")
                assert null["match"] == "null"
                assert null["result"]["text"] == "UNKNOWN"
            else:
                assert str(no_value).startswith("UNKNOWN"), (
                    f"{ident} verdict noValue must fail closed to UNKNOWN, got {no_value!r}"
                )


# --- 13. Current-status verdict cards carry interpretation guidance ---------


def test_current_status_cards_have_guidance_and_state_mappings() -> None:
    """Background severity cards need a description and explicit state mappings."""
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            if not _is_background_verdict_stat(panel):
                continue
            ident = f"{dashboard_path.name}:id={panel.get('id')} {panel.get('title')!r}"
            description = str(panel.get("description") or "").strip()
            assert description, (
                f"{ident} verdict card must document operator interpretation"
            )
            mappings = (
                (panel.get("fieldConfig") or {}).get("defaults", {}).get("mappings")
            )
            assert isinstance(mappings, list) and mappings, (
                f"{ident} verdict card must define explicit value mappings "
                "(no bare numbers)"
            )

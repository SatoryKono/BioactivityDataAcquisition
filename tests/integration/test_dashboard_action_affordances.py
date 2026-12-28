"""Required action-affordance gates for the shipped Grafana fleet (#14304).

1. Every answer panel exposes a visible next step (DASH-CTA-001).
2. No panel hides its next step behind a long hover-only description
   (DASH-CTA-002).
3. A contracted panel keeps exactly one panel-level link, so Grafana
   renders the label as the accessible name of the always-visible icon
   next to the panel title (DASH-CTA-003).
4. Every list that can be cut shows its row counter and its disclosure,
   rows included (DASH-LIST-001).
5. A table footer declares its reducer, so the Grafana 12.2.5 footer
   migration cannot crash the panel (DASH-LIST-002).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from bs4 import BeautifulSoup, Tag

from bioetl.interfaces.http.control_plane_identity.specs import CHECKPOINT_ANCHORS
from scripts.ops.observability.grafana._action_affordances import (
    apply_action_affordances,
    board_link_url,
    load_action_affordances,
)
from scripts.ops.observability.grafana.dashboard_context_links import PATH_BY_UID
from tests.integration._dashboard_layout_budgets import (
    LAYOUT_PROFILES,
    layout_dashboard_files,
    load_layout_dashboard,
    panel_declared_row_cap,
)
from tests.integration._grafana_test_support import (
    get_dashboard_files,
    load_dashboard,
    panel_links,
)

pytestmark = pytest.mark.integration

CONTRACT_PATH = Path("docs/03-guides/dashboards/contracts/action-affordances.yaml")
_LIMIT_RE = re.compile(r"[?&]limit=(\d+)")
_TOPK_RE = re.compile(r"topk\(\s*(\d+)\s*,", re.IGNORECASE)
_ALLOWLIST_KEYS = ("owner", "rationale", "retire_when")


def _contract() -> dict[str, Any]:
    payload = yaml.safe_load(CONTRACT_PATH.read_text(encoding="utf-8"))
    assert isinstance(payload, dict), "the action-affordance contract must be a mapping"
    return payload


def _profiles() -> list[tuple[str, list[Path], Any]]:
    """The canonical boards plus every shipped layout profile."""
    return [
        ("canonical", list(get_dashboard_files()), load_dashboard),
    ] + [
        (profile, list(layout_dashboard_files(profile)), load_layout_dashboard)
        for profile in LAYOUT_PROFILES
        if profile != "canonical"
    ]


def _walk_panels(items: object):
    """Yield every panel of a dashboard, nested rows included."""
    if not isinstance(items, list):
        return
    for item in items:
        if not isinstance(item, dict):
            continue
        yield item
        yield from _walk_panels(item.get("panels"))


def _description(panel: dict[str, Any]) -> str:
    return str(panel.get("description") or "").strip()


def _limit_field(panel: dict[str, Any]) -> int | None:
    for transform in panel.get("transformations") or []:
        if transform.get("id") == "limit":
            value = (transform.get("options") or {}).get("limitField")
            if isinstance(value, int) and not isinstance(value, bool):
                return value
    return None


def _is_bounded_list(panel: dict[str, Any]) -> bool:
    """A table that can hold more rows than the panel shows."""
    if panel.get("type") != "table":
        return False
    options = panel.get("options") or {}
    footer = options.get("footer") or {}
    if options.get("enablePagination") or footer.get("enablePagination"):
        return True
    blob = str(panel.get("targets") or "")
    for pattern in (_LIMIT_RE, _TOPK_RE):
        match = pattern.search(blob)
        if match and int(match.group(1)) > 1:
            return True
    limit = _limit_field(panel)
    return bool(limit and limit > 1)


def _has_visible_link(panel: dict[str, Any]) -> bool:
    return any(str(link.get("title") or "").strip() for link in panel_links(panel))


_BOARD_TARGETS = frozenset(board_link_url(uid) for uid in PATH_BY_UID)
_HIDDEN_STYLE = re.compile(
    r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*(?:hidden|collapse)"
    r"|opacity\s*:\s*0(?:\.0+)?|font-size\s*:\s*0(?:px|rem|em)?)"
    r"\s*(?:!important\s*)?(?:;|$)",
    re.IGNORECASE,
)


def _hidden_content(tag: Tag) -> bool:
    return (
        tag.name in {"script", "style", "template", "noscript"}
        or tag.has_attr("hidden")
        or tag.has_attr("inert")
        or str(tag.get("aria-hidden")).lower() == "true"
        or bool(_HIDDEN_STYLE.search(str(tag.get("style", ""))))
    )


def _has_html_action(panel: dict[str, Any]) -> bool:
    """DASH-CTA-002 only. Count readable, keyboard-reachable scope links."""
    options = panel.get("options") or {}
    if panel.get("type") != "text" or options.get("mode") != "html":
        return False
    markup = BeautifulSoup(options.get("content") or "", "html.parser")
    for node in markup.find_all(_hidden_content):
        node.extract()
    return any(
        anchor.get("href") in _BOARD_TARGETS
        and not str(anchor.get("tabindex", "")).strip().startswith("-")
        and anchor.get_text(strip=True).strip("\u200b\ufeff")
        for anchor in markup.find_all("a", href=True)
    )


@pytest.mark.parametrize(
    ("markup", "expected"),
    [
        ('<a href="{url}"><b>Data Quality</b></a>', True),
        ('<a hidden href="{url}">Hidden</a><a href="{url}">Open</a>', True),
        ("No action", False),
        ('<a href="{url}">&nbsp;</a>', False),
        ('<a href="{url}"><b hidden>Open</b></a>', False),
        ('<div style="display: none"><a href="{url}">Open</a></div>', False),
        ('<a style="visibility:hidden" href="{url}">Open</a>', False),
        ('<a aria-hidden="true" href="{url}">Open</a>', False),
        ('<a tabindex="-1" href="{url}">Open</a>', False),
        ('<a href="#">Open</a>', False),
        ('<a href="javascript:void(0)">Open</a>', False),
        ('<a href="/d/unknown/unknown">Open</a>', False),
    ],
)
def test_html_action_requires_a_visible_scoped_destination(
    markup: str, expected: bool
) -> None:
    url = board_link_url("bioetl-dq-v2").replace("&", "&amp;")
    options = {"mode": "html", "content": markup.format(url=url)}
    panel = {"type": "text", "options": options}
    assert _has_html_action(panel) is expected
    assert not _has_visible_link(panel)
    options["mode"] = "code"
    assert not _has_html_action(panel)


def _panel_level_links(panel: dict[str, Any]) -> list[dict[str, Any]]:
    """The panel-level next steps, rendered next to the panel title."""
    return [link for link in panel.get("links") or [] if isinstance(link, dict)]


def _all_rows_visible(panel: dict[str, Any], limit: int) -> bool:
    return panel_declared_row_cap(panel) == limit and _fits_without_paging(panel, limit)


def _fits_without_paging(panel: dict[str, Any], limit: int) -> bool:
    """Use the same small-row and header budgets as the first-window checks."""
    options = panel["options"]
    panel_px = panel["gridPos"]["h"] * 38 - 8
    return (
        limit > 0
        and options.get("cellHeight") == "sm"
        and not options.get("enablePagination")
        and not options["footer"].get("enablePagination")
        and panel_px >= limit * 36 + 64 + 40
    )


def _list_completeness_violations(
    panel: dict[str, Any],
    key: tuple[str, int],
    contracted: dict[tuple[str, int], dict[str, Any]],
) -> list[str]:
    """Return the list-completeness violations of one bounded panel."""
    violations: list[str] = []
    options = panel.get("options") or {}
    footer = options.get("footer") or {}
    count_field = (contracted.get(key) or {}).get("count_field")
    counter = footer.get("countRows")
    if count_field:
        counter = (
            counter is False
            and footer.get("fields") == [count_field]
            and footer.get("reducer") == ["count"]
        )
    if not counter or not footer.get("show"):
        violations.append(f"{key[0]}:id={panel.get('id')} must show the row counter")
        return violations
    if not footer.get("reducer"):
        violations.append(
            f"{key[0]}:id={panel.get('id')} must declare a footer reducer so "
            "the Grafana 12.2.5 footer migration cannot crash"
        )
        return violations
    entry = contracted.get(key) or {}
    disclosure = entry.get("disclosure")
    if disclosure == "title":
        limit = str(entry.get("limit") or "")
        if not limit or limit not in str(panel.get("title") or ""):
            violations.append(
                f"{key[0]}:id={panel.get('id')} title must state {limit!r}"
            )
    elif disclosure == "link":
        label = str(entry.get("disclosure_label") or "")
        if not any(
            str(link.get("title") or "") == label for link in panel_links(panel)
        ):
            violations.append(f"{key[0]}:id={panel.get('id')} must expose {label!r}")
    elif disclosure == "counter":
        if not _all_rows_visible(panel, int(entry["limit"])):
            violations.append(
                f"{key[0]}:id={panel.get('id')} must fit all rows without pagination"
            )
    elif disclosure == "pagination":
        if not (options.get("enablePagination") or footer.get("enablePagination")):
            violations.append(
                f"{key[0]}:id={panel.get('id')} must keep pagination visible"
            )
    return violations


def _complete_scroll_violations(
    panel: dict[str, Any],
    key: tuple[str, int],
    contracted: dict[tuple[str, int], dict[str, Any]],
) -> list[str]:
    """Require the explicitly contracted full list, without query-side truncation."""
    if panel.get("type") != "table":
        return [f"{key[0]}:id={key[1]} must be a table"]
    violations = _list_completeness_violations(panel, key, contracted)
    if _is_bounded_list(panel) or panel_declared_row_cap(panel) is not None:
        violations.append(f"{key[0]}:id={key[1]} truncates the complete list")
    description = _description(panel).lower()
    if (
        "all matching cause keys are included" not in description
        or "scroll" not in description
    ):
        violations.append(f"{key[0]}:id={key[1]} must disclose complete scrolling")
    return violations


def _list_completeness_report(
    dashboard_name: str,
    dashboard: dict[str, Any],
    contracted: dict[tuple[str, int], dict[str, Any]],
) -> tuple[list[str], list[str]]:
    """Return (missing, offenders) for one dashboard payload.

    Every panel of the board is visited, rows included, so a bounded
    table nested in a row is checked like a root panel.
    """
    missing: list[str] = []
    offenders: list[str] = []
    for panel in _walk_panels(dashboard.get("panels")):
        if not isinstance(panel, dict) or panel.get("type") == "row":
            continue
        key = (dashboard_name, int(panel.get("id") or -1))
        entry = contracted.get(key) or {}
        if entry.get("mode") == "checkpoint_anchors":
            offenders.extend(_list_completeness_violations(panel, key, contracted))
            if (
                panel.get("type") != "table"
                or entry["limit"] != len(CHECKPOINT_ANCHORS)
                or panel_declared_row_cap(panel) is not None
                or _is_bounded_list(panel)
                or not _fits_without_paging(panel, len(CHECKPOINT_ANCHORS))
            ):
                offenders.append(f"{key} must display all checkpoint anchors together")
            continue
        if entry.get("mode") == "complete_scroll":
            offenders.extend(_complete_scroll_violations(panel, key, contracted))
            continue
        if not _is_bounded_list(panel):
            if key in contracted:
                offenders.append(
                    f"{dashboard_name}:id={panel.get('id')} is contracted but not bounded"
                )
            continue
        if key not in contracted:
            missing.append(f"{dashboard_name}:id={panel.get('id')}")
            continue
        offenders.extend(_list_completeness_violations(panel, key, contracted))
    return missing, offenders


@pytest.mark.parametrize(("profile", "paths", "loader"), _profiles())
def test_answer_panels_expose_a_visible_next_step(
    profile: str, paths: list[Path], loader: Any
) -> None:
    """DASH-CTA-001: an answer panel never hides its next step in a tooltip."""
    contract = _contract()
    answer_panels = contract.get("answer_panels") or {}
    assert answer_panels, "the contract must declare the answer panels"
    for path in paths:
        dashboard = loader(path)
        expected = answer_panels.get(path.name) or []
        for panel in _walk_panels(dashboard.get("panels")):
            if panel.get("id") not in expected:
                continue
            assert _has_visible_link(panel), (
                f"{profile}:{path.name}:id={panel.get('id')} answer panel must "
                "expose a visible link"
            )


@pytest.mark.parametrize(("profile", "paths", "loader"), _profiles())
def test_long_description_panels_expose_a_visible_next_step(
    profile: str, paths: list[Path], loader: Any
) -> None:
    """DASH-CTA-002: a long description never replaces the visible next step."""
    contract = _contract()
    budget = int(contract.get("description_budget_chars") or 200)
    allowlist = {
        (str(entry["dashboard"]), int(entry["id"])): entry
        for entry in (contract.get("allowlists") or {}).get(
            "long_description_without_link"
        )
        or []
    }
    for entry in allowlist.values():
        for key in _ALLOWLIST_KEYS:
            assert str(entry.get(key) or "").strip(), (
                f"{entry.get('dashboard')}:{entry.get('id')} allowlist entry "
                f"needs {key}"
            )
    offenders: list[str] = []
    stale: list[str] = []
    for path in paths:
        dashboard = loader(path)
        for panel in _walk_panels(dashboard.get("panels")):
            if panel.get("type") == "row":
                # A collapsed row header carries its own expansion hint.
                continue
            if len(_description(panel)) <= budget:
                continue
            key = (path.name, int(panel.get("id") or -1))
            if _has_visible_link(panel) or _has_html_action(panel):
                if key in allowlist:
                    stale.append(f"{path.name}:id={panel.get('id')}")
                continue
            if key not in allowlist:
                offenders.append(
                    f"{path.name}:id={panel.get('id')} title={panel.get('title')!r}"
                )
    assert not offenders, (
        "panels with a long description must expose a visible link:\n"
        + "\n".join(offenders)
    )
    assert not stale, (
        "allowlist entries whose panel already exposes a link:\n" + "\n".join(stale)
    )


@pytest.mark.parametrize(("profile", "paths", "loader"), _profiles())
def test_contracted_next_steps_are_shipped(
    profile: str, paths: list[Path], loader: Any
) -> None:
    """Every contracted next step ships with the promised label and target."""
    contract = _contract()
    entries = contract.get("cta_links") or []
    assert entries, "the contract must declare the visible next steps"
    by_dashboard: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        by_dashboard.setdefault(str(entry["dashboard"]), []).append(entry)
    for path in paths:
        dashboard = loader(path)
        panels = {
            int(panel["id"]): panel
            for panel in _walk_panels(dashboard.get("panels"))
            if isinstance(panel.get("id"), int)
        }
        for entry in by_dashboard.get(path.name, []):
            panel = panels.get(int(entry["id"]))
            assert panel is not None, (
                f"{profile}:{path.name}:id={entry['id']} contracted panel is missing"
            )
            label = str(entry["label"])
            links = [
                link
                for link in _panel_level_links(panel)
                if str(link.get("title") or "") == label
            ]
            assert links, (
                f"{profile}:{path.name}:id={entry['id']} must expose {label!r}"
            )
            if entry.get("url"):
                expected = str(entry["url"])
            else:
                target = entry.get("target") or {}
                panel_id = target.get("panel")
                expected = board_link_url(
                    str(target.get("uid")),
                    int(panel_id) if panel_id is not None else None,
                )
            assert {str(link.get("url")) for link in links} == {expected}, (
                f"{profile}:{path.name}:id={entry['id']} {label!r} must point "
                f"to {expected}"
            )


def test_bounded_lists_show_the_row_counter_and_the_disclosure() -> None:
    """DASH-LIST-001: a list always shows whether it is cut.

    The adaptive profile renders the same tables through the managed
    selectorshell panel, so the row counter is a canonical-model contract.
    """
    contract = _contract()
    contracted = {
        (str(entry["dashboard"]), int(entry["id"])): entry
        for entry in contract.get("list_completeness") or []
    }
    assert contracted, "the contract must declare the bounded lists"
    offenders: list[str] = []
    missing: list[str] = []
    for path in get_dashboard_files():
        dashboard = load_dashboard(path)
        board_missing, board_offenders = _list_completeness_report(
            path.name, dashboard, contracted
        )
        missing.extend(board_missing)
        offenders.extend(board_offenders)
    assert not missing, "bounded lists missing from the contract:\n" + "\n".join(
        missing
    )
    assert not offenders, "bounded list affordance violations:\n" + "\n".join(offenders)


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_complete_suspect_lists_keep_all_keys_and_row_counter(profile: str) -> None:
    board = "bioetl-incident-v1.json"
    dashboard = load_dashboard(Path("grafana") / profile / board)
    contracted = {
        (entry["dashboard"], entry["id"]): entry
        for entry in _contract()["list_completeness"]
        if entry.get("mode") == "complete_scroll"
    }
    assert set(contracted) == {(board, 2002), (board, 2003), (board, 2004)}
    panels = {panel["id"]: panel for panel in _walk_panels(dashboard["panels"])}
    for key in contracted:
        panel = panels[key[1]]
        assert not _complete_scroll_violations(panel, key, contracted)
        truncated = {
            **panel,
            "transformations": [{"id": "limit", "options": {"limitField": 10}}],
        }
        assert _complete_scroll_violations(truncated, key, contracted)


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_provider_link_leaves_room_for_table_hover_actions(profile: str) -> None:
    """Grafana draws the cell inspector and filters over the provider link."""
    board = Path("grafana") / profile / "bioetl-incident-v1.json"
    panels = _walk_panels(load_dashboard(board)["panels"])
    suspects = next(panel for panel in panels if panel["id"] == 2003)
    provider = next(
        rule
        for rule in suspects["fieldConfig"]["overrides"]
        if rule["matcher"] == {"id": "byName", "options": "provider"}
    )
    props = {item["id"]: item["value"] for item in provider["properties"]}
    assert any("viewPanel=6&" in link["url"] for link in props["links"])
    # Chromium at 100% measured 110.75 px for semanticscholar and 79 px
    # for the hover toolbar plus cell padding. Keep the whole name clickable.
    assert props["custom.width"] >= 111 + 79


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_overview_domain_counter_requires_six_visible_rows(profile: str) -> None:
    board = "bioetl-overview-v2.json"
    dashboard = load_dashboard(Path("grafana") / profile / board)
    panel = next(p for p in dashboard["panels"] if p["id"] == 9002)
    key = (board, panel["id"])
    entry = next(
        item
        for item in _contract()["list_completeness"]
        if (item["dashboard"], item["id"]) == key
    )
    assert entry["disclosure"] == "counter" and entry["limit"] == 6
    assert not _list_completeness_violations(panel, key, {key: entry})
    short = {**panel, "gridPos": {**panel["gridPos"], "h": 8}}
    assert _list_completeness_violations(short, key, {key: entry})


def test_bounded_lists_inside_rows_are_checked() -> None:
    """DASH-LIST-001: a bounded table nested in a row is checked too.

    A row hides its children until the operator expands it, so a bounded
    table inside a row must disclose the cut as strictly as a root table.
    """
    entry = {"dashboard": "bioetl-demo-v1.json", "id": 7, "disclosure": "pagination"}
    contracted = {("bioetl-demo-v1.json", 7): entry}
    nested_table = {
        "id": 7,
        "type": "table",
        "title": "Bounded list",
        "options": {
            "footer": {"show": True, "countRows": True, "reducer": ["count"]},
            "enablePagination": True,
        },
        "transformations": [{"id": "limit", "options": {"limitField": 20}}],
    }
    dashboard = {
        "panels": [
            {
                "id": 5,
                "type": "row",
                "title": "Collapsed shelf",
                "panels": [nested_table],
            }
        ]
    }
    missing, offenders = _list_completeness_report(
        "bioetl-demo-v1.json", dashboard, contracted
    )
    assert not missing, "the nested bounded list must be contracted"
    assert not offenders, "a nested bounded list with a counter must pass"

    without_counter = {
        **nested_table,
        "options": {"footer": {"show": True, "reducer": ["count"]}},
    }
    nested = {
        **dashboard,
        "panels": [
            {
                "id": 5,
                "type": "row",
                "title": "Collapsed shelf",
                "panels": [without_counter],
            }
        ],
    }
    _, offenders = _list_completeness_report("bioetl-demo-v1.json", nested, contracted)
    assert offenders, "a nested bounded list without the row counter must fail"


def test_contracted_next_steps_keep_one_panel_link() -> None:
    """DASH-CTA-003: a contracted panel keeps exactly one panel link.

    Grafana renders a single panel-level link next to the panel title as
    an always-visible icon whose accessible name is the link label. Several
    panel links collapse into a menu, so every label disappears behind a
    click and the next step is no longer visible.
    """
    contract = _contract()
    entries = contract.get("cta_links") or []
    assert entries, "the contract must declare the visible next steps"
    by_dashboard: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        by_dashboard.setdefault(str(entry["dashboard"]), []).append(entry)
    offenders: list[str] = []
    for path in get_dashboard_files():
        dashboard = load_dashboard(path)
        panels = {
            int(panel["id"]): panel
            for panel in _walk_panels(dashboard.get("panels"))
            if isinstance(panel.get("id"), int)
        }
        for entry in by_dashboard.get(path.name, []):
            panel = panels.get(int(entry["id"]))
            assert panel is not None, (
                f"{path.name}:id={entry['id']} contracted panel is missing"
            )
            links = _panel_level_links(panel)
            if len(links) != 1:
                offenders.append(
                    f"{path.name}:id={entry['id']} keeps {len(links)} panel links"
                )
    assert not offenders, "contracted panels must keep one panel link:\n" + "\n".join(
        offenders
    )


def test_contract_is_loadable_by_the_generator() -> None:
    """The generator and the gate read the same shipped contract."""
    contract = load_action_affordances()
    assert contract.get("cta_links"), "the shipped contract must declare next steps"


def test_contracted_cta_relabel_replaces_old_link_to_same_destination() -> None:
    """A label migration cannot append a second action to the same panel."""
    dashboard = "bioetl-control-plane-v1.json"
    uid = "bioetl-control-plane-v1"
    url = board_link_url(uid, 9423)
    payload = {
        "panels": [{"id": 9406, "links": [{"title": "View replay checks", "url": url}]}]
    }
    contract = {
        "cta_links": [
            {
                "dashboard": dashboard,
                "id": 9406,
                "label": "Review Exact Replay Checks",
                "target": {"uid": uid, "panel": 9423},
            }
        ],
    }
    apply_action_affordances(payload, dashboard_name=dashboard, contract=contract)
    apply_action_affordances(payload, dashboard_name=dashboard, contract=contract)
    assert payload["panels"][0]["links"] == [
        {
            "title": "Review Exact Replay Checks",
            "url": url,
            "includeVars": False,
            "targetBlank": False,
        }
    ]

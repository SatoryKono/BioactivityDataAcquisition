"""Required action-affordance gates for the shipped Grafana fleet (#14304).

1. Every answer panel exposes a visible next step (DASH-CTA-001).
2. No panel hides its next step behind a long hover-only description
   (DASH-CTA-002).
3. Every list that can be cut shows its row counter and its disclosure
   (DASH-LIST-001).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.ops.observability.grafana._action_affordances import (
    board_link_url,
    load_action_affordances,
)
from tests.integration._dashboard_layout_budgets import (
    LAYOUT_PROFILES,
    layout_dashboard_files,
    load_layout_dashboard,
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


def _panel_level_links(panel: dict[str, Any]) -> list[dict[str, Any]]:
    """The panel-level next steps, rendered next to the panel title."""
    return [
        link for link in panel.get("links") or [] if isinstance(link, dict)
    ]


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
            if _has_visible_link(panel):
                if key in allowlist:
                    stale.append(f"{path.name}:id={panel.get('id')}")
                continue
            if key not in allowlist:
                offenders.append(
                    f"{path.name}:id={panel.get('id')} "
                    f"title={panel.get('title')!r}"
                )
    assert not offenders, (
        "panels with a long description must expose a visible link:\n"
        + "\n".join(offenders)
    )
    assert not stale, (
        "allowlist entries whose panel already exposes a link:\n"
        + "\n".join(stale)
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
        for panel in dashboard.get("panels") or []:
            if not isinstance(panel, dict):
                continue
            key = (path.name, int(panel.get("id") or -1))
            if not _is_bounded_list(panel):
                if key in contracted:
                    offenders.append(
                        f"{path.name}:id={panel.get('id')} is contracted but not bounded"
                    )
                continue
            entry = contracted.get(key)
            if entry is None:
                missing.append(f"{path.name}:id={panel.get('id')}")
                continue
            options = panel.get("options") or {}
            footer = options.get("footer") or {}
            if not footer.get("countRows") or not footer.get("show"):
                offenders.append(
                    f"{path.name}:id={panel.get('id')} must show the row counter"
                )
                continue
            disclosure = entry.get("disclosure")
            if disclosure == "title":
                limit = str(entry.get("limit") or "")
                assert limit and limit in str(panel.get("title") or ""), (
                    f"{path.name}:id={panel.get('id')} title must state {limit!r}"
                )
            elif disclosure == "link":
                label = str(entry.get("disclosure_label") or "")
                assert any(
                    str(link.get("title") or "") == label
                    for link in panel_links(panel)
                ), (
                    f"{path.name}:id={panel.get('id')} must expose {label!r}"
                )
            elif disclosure == "pagination":
                assert options.get("enablePagination") or footer.get(
                    "enablePagination"
                ), (
                    f"{path.name}:id={panel.get('id')} must keep pagination visible"
                )
    assert not missing, (
        "bounded lists missing from the contract:\n" + "\n".join(missing)
    )
    assert not offenders, (
        "bounded list affordance violations:\n" + "\n".join(offenders)
    )


def test_contract_is_loadable_by_the_generator() -> None:
    """The generator and the gate read the same shipped contract."""
    contract = load_action_affordances()
    assert contract.get("cta_links"), "the shipped contract must declare next steps"

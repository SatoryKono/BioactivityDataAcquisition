# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportAbstractUsage=false
# pyright: reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false
# pyright: reportAny=false
# pyright: reportExplicitAny=false
"""Shared loader for the cross-board design-coherence contract (#14308).

SSOT: ``docs/03-guides/dashboards/contracts/design-consistency.yaml``.
The contract declares the invariants that compare the five shipped boards
with each other; the gate in ``test_dashboard_design_consistency.py`` asserts
them against the shipped models of both layout profiles.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

CONTRACT_PATH = Path("docs/03-guides/dashboards/contracts/design-consistency.yaml")
_REQUIRED_ALLOWLIST_KEYS = ("owner", "rationale", "retire_when")


@lru_cache(maxsize=1)
def load_design_consistency() -> dict[str, Any]:
    """Load the shipped design-coherence contract."""
    payload = yaml.safe_load(CONTRACT_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{CONTRACT_PATH} must be a mapping")
    return payload


def fleet_uids() -> tuple[str, ...]:
    """Return the boards the coherence contract compares with each other."""
    uids = load_design_consistency().get("fleet_uids")
    if not isinstance(uids, list) or not all(isinstance(uid, str) for uid in uids):
        raise ValueError(f"{CONTRACT_PATH}:fleet_uids must be a list of strings")
    if not uids:
        raise ValueError(f"{CONTRACT_PATH}:fleet_uids must not be empty")
    return tuple(uids)


def invariant(name: str) -> dict[str, Any]:
    """Return one declared invariant of the coherence contract."""
    invariants = load_design_consistency().get("invariants")
    if not isinstance(invariants, dict):
        raise ValueError(f"{CONTRACT_PATH}:invariants must be a mapping")
    payload = invariants.get(name)
    if not isinstance(payload, dict):
        raise ValueError(f"{CONTRACT_PATH}:invariants.{name} must be a mapping")
    return payload


def link_label_allowlist() -> dict[tuple[str, str, int], list[str]]:
    """Map an allowed addressee to the exact label set it may carry."""
    allowlists = load_design_consistency().get("allowlists")
    if not isinstance(allowlists, dict):
        raise ValueError(f"{CONTRACT_PATH}:allowlists must be a mapping")
    entries = allowlists.get("link_label_addressees")
    if not isinstance(entries, list):
        raise ValueError(
            f"{CONTRACT_PATH}:allowlists.link_label_addressees must be a list"
        )
    allowed: dict[tuple[str, str, int], list[str]] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError(f"{CONTRACT_PATH}:allowlists entries must be maps")
        dashboard = entry.get("dashboard")
        uid = entry.get("uid")
        panel = entry.get("panel")
        labels = entry.get("labels")
        if not isinstance(dashboard, str) or not isinstance(uid, str):
            raise ValueError(f"{CONTRACT_PATH}:allowlists entries need dashboard+uid")
        if not isinstance(panel, int) or isinstance(panel, bool):
            raise ValueError(f"{CONTRACT_PATH}:allowlists entries need an int panel")
        if not isinstance(labels, list) or not all(
            isinstance(label, str) for label in labels
        ):
            raise ValueError(f"{CONTRACT_PATH}:allowlists entries need a label list")
        for key in _REQUIRED_ALLOWLIST_KEYS:
            if not str(entry.get(key) or "").strip():
                raise ValueError(
                    f"{CONTRACT_PATH}:allowlists {dashboard}:{panel} needs {key}"
                )
        allowed[(dashboard, uid, panel)] = sorted(labels)
    return allowed


def iter_panels(items: object):
    """Yield every panel of a dashboard, nested rows included."""
    if not isinstance(items, list):
        return
    for item in items:
        if not isinstance(item, dict):
            continue
        yield item
        yield from iter_panels(item.get("panels"))


def panel_links(panel: dict) -> list[dict]:
    """Collect every link a panel exposes, including field overrides."""
    from tests.integration._grafana_test_support import (
        panel_links as support_panel_links,
    )

    return support_panel_links(panel)


def addressee_of(url: str) -> tuple[str, int] | None:
    """Return the addressed board and panel of a dashboard link."""
    if "/d/" not in url:
        return None
    remainder = url.split("/d/", 1)[1]
    uid = remainder.split("/", 1)[0]
    if not uid:
        return None
    panel = 0
    if "viewPanel=" in url:
        raw = url.split("viewPanel=", 1)[1].split("&", 1)[0].strip()
        if raw.isdigit():
            panel = int(raw)
    return uid, panel

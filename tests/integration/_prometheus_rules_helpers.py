"""Shared loaders for Prometheus recording-rule configuration tests."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

import yaml

RULES_PATH = Path("grafana/prometheus-rules/bioetl_observability.yml")
CONTROL_PLANE_CURRENT_STATUS_RULES_PATH = Path(
    "grafana/prometheus-rules/bioetl_control_plane_current_status.yml"
)


def load_yaml_mapping(path: Path) -> dict[str, Any]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


def load_observability_rules() -> dict[str, Any]:
    return load_yaml_mapping(RULES_PATH)


def load_control_plane_current_status_rules() -> dict[str, Any]:
    return load_yaml_mapping(CONTROL_PLANE_CURRENT_STATUS_RULES_PATH)


def build_record_map(
    payload: dict[str, Any],
    *,
    extra_groups: list[Any] | None = None,
) -> dict[str, dict[str, Any]]:
    record_map: dict[str, dict[str, Any]] = {}
    groups = list(payload.get("groups", []))
    if extra_groups:
        groups.extend(extra_groups)
    for group in groups:
        for rule in group.get("rules", []):
            record_name = rule.get("record")
            if isinstance(record_name, str):
                record_map[record_name] = rule
    return record_map


def recording_rules_named(
    payload: dict[str, Any],
    record_name: str,
) -> list[dict[str, Any]]:
    rules: list[dict[str, Any]] = []
    for group in payload.get("groups", []):
        for rule in group.get("rules", []):
            if rule.get("record") == record_name:
                rules.append(rule)
    return rules


def infer_raw_alert_history_labels(expr: str) -> frozenset[str]:
    """A raw ALERTS projection keeps the labels named in its history key."""
    if "ALERTS{" not in expr:
        return frozenset()
    match = re.search(r',\s*"history_key"\s*,\s*";"\s*,([^)]*)\)', expr)
    if match is None:
        return frozenset()
    return frozenset(re.findall(r'"(\w+)"', match.group(1))) | {
        "history_key",
        "alertstate",
    }

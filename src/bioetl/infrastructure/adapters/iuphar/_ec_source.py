"""Normalize ChEMBL catalytic source identifiers and component values."""

from __future__ import annotations

import json
from collections.abc import Mapping


def source_id(value: object) -> str | None:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, (int, str)) and not isinstance(value, bool):
        return str(value).strip() or None
    return None


def source_component(data: Mapping[str, object]) -> Mapping[str, object]:
    value = data.get("target_components")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    if isinstance(value, (tuple, list)) and len(value) == 1:
        value = value[0]
    return value if isinstance(value, Mapping) else {}


def source_component_codes(component: Mapping[str, object]) -> list[str]:
    synonyms = component.get("target_component_synonyms")
    if not isinstance(synonyms, (list, tuple)):
        return []
    return sorted(
        {
            entry["component_synonym"]
            for entry in synonyms
            if isinstance(entry, Mapping)
            and entry.get("syn_type") == "EC_NUMBER"
            and isinstance(entry.get("component_synonym"), str)
        }
    )

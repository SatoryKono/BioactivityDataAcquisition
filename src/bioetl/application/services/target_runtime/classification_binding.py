"""Comparison of persisted target classification bindings."""

from __future__ import annotations

from collections.abc import Mapping

_BINDING_PROFILE_FIELDS = frozenset(
    {
        "acceptance_sha256",
        "acceptance_uri",
        "reference_pins",
        "reference_uris",
        "classification_schema_version",
        "table_contract",
    }
)


def equivalent_target_binding(
    stored: Mapping[str, object], binding: Mapping[str, object]
) -> bool:
    """Compare persisted pins, allowing older bindings of the same profile."""
    previous = _normalize_target_binding(stored)
    current = _normalize_target_binding(binding)
    if previous.get("profile_sha256") and previous.get("snapshot_manifest_sha256"):
        # These fields can be reconstructed from the verified profile and config.
        # Every field present in the stored binding still has to match.
        for field_name in _BINDING_PROFILE_FIELDS.difference(previous):
            current.pop(field_name, None)
    return previous == current


def _normalize_target_binding(value: Mapping[str, object]) -> dict[str, object]:
    rendered = dict(value)
    config = rendered.get("target_config")
    if not isinstance(config, dict):
        return rendered
    classification = config.get("target_classification")
    if (
        not isinstance(classification, dict)
        or classification.get("table_contract") is not None
    ):
        return rendered
    config = dict(config)
    config["target_classification"] = {
        key: item for key, item in classification.items() if key != "table_contract"
    }
    rendered["target_config"] = config
    return rendered

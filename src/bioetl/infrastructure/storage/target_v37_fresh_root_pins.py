"""RF-113 release pins and four-table readback helpers for fresh-root baselines."""

from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256
from typing import cast

from deltalake import DeltaTable

from bioetl.infrastructure.storage.target_v37_fresh_root_types import (
    COMPOSITE_GOLD_CONTRACT,
    STANDALONE_CONTRACT,
    FreshRootBaseline,
    ReleasePins,
)


def key_set_digest(table: DeltaTable) -> str | None:
    """Hash the sorted business key set used for RF-113 readback compare."""
    names = frozenset(field.name for field in table.schema().fields)
    if "target_id" not in names:
        return None
    keys = {
        None if value is None else str(value)
        for value in table.to_pyarrow_table(columns=["target_id"])
        .column("target_id")
        .to_pylist()
    }
    if None in keys:
        raise ValueError("target_id key set must not contain nulls")
    payload = "\n".join(sorted(cast(set[str], keys))).encode()
    return sha256(payload).hexdigest()


def _referenced_sha256(document: Mapping[str, object], field: str) -> str:
    reference = document.get(field)
    if not isinstance(reference, Mapping):
        raise ValueError(f"candidate IUPHAR profile missing {field}")
    digest = reference.get("sha256")
    if not isinstance(digest, str) or not digest.strip():
        raise ValueError(f"candidate IUPHAR profile missing {field}.sha256")
    return digest


def _text_field(document: Mapping[str, object], field: str) -> str:
    value = document.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"candidate IUPHAR profile missing {field}")
    return value


def release_pins_from_document(
    document: Mapping[str, object], digest: str
) -> ReleasePins:
    """Build RF-113 identity pins from an already-loaded IUPHAR profile document."""
    return {
        "profile_sha256": digest,
        "acceptance_sha256": _referenced_sha256(document, "acceptance"),
        "snapshot_manifest_sha256": _referenced_sha256(document, "snapshot"),
        "rules_version": _text_field(document, "rules_version"),
        "matching_policy_version": _text_field(document, "matching_policy_version"),
        "classification_schema_version": _text_field(
            document, "classification_schema_version"
        ),
        "normalization_version": _text_field(document, "normalization_version"),
        "gold_family_approvals_sha256": _referenced_sha256(
            document, "gold_family_approvals"
        ),
        "table_contract": STANDALONE_CONTRACT,
        "composite_contract": COMPOSITE_GOLD_CONTRACT,
    }


def require_release_pins(baseline: FreshRootBaseline) -> ReleasePins:
    """Fail closed unless the candidate baseline carries RF-113 release pins."""
    pins = baseline.get("release_pins")
    if pins is None:
        raise ValueError("candidate baseline is missing RF-113 release pins")
    values = (
        pins["profile_sha256"],
        pins["acceptance_sha256"],
        pins["snapshot_manifest_sha256"],
        pins["rules_version"],
        pins["matching_policy_version"],
        pins["classification_schema_version"],
        pins["normalization_version"],
        pins["gold_family_approvals_sha256"],
        pins["table_contract"],
        pins["composite_contract"],
    )
    for field, value in zip(
        (
            "profile_sha256",
            "acceptance_sha256",
            "snapshot_manifest_sha256",
            "rules_version",
            "matching_policy_version",
            "classification_schema_version",
            "normalization_version",
            "gold_family_approvals_sha256",
            "table_contract",
            "composite_contract",
        ),
        values,
        strict=True,
    ):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"candidate release pin missing: {field}")
    return pins


def readback_matches_baseline(
    expected: FreshRootBaseline, current: FreshRootBaseline
) -> None:
    """Require full four-table identity equality after interrupt or rollback."""
    if len(expected["tables"]) != 4 or len(current["tables"]) != 4:
        raise ValueError("readback must cover all four Target destinations")
    fields = (
        "owner",
        "layer",
        "delta_version",
        "delta_table_id",
        "delta_schema_sha256",
        "row_count",
        "marker",
        "path_sha256",
        "key_set_sha256",
        "content_sha256",
    )
    for before, after in zip(expected["tables"], current["tables"], strict=True):
        for field in fields:
            if before.get(field) != after.get(field):
                raise ValueError(
                    "four-table readback differs from the recovery baseline: "
                    f"{before['owner']}/{before['layer']}.{field}"
                )
    if expected.get("config_sha256") != current.get("config_sha256"):
        raise ValueError("configuration digest differs from the recovery baseline")
    if expected.get("release_pins") != current.get("release_pins"):
        raise ValueError("release pins differ from the recovery baseline")


__all__ = [
    "key_set_digest",
    "readback_matches_baseline",
    "release_pins_from_document",
    "require_release_pins",
]

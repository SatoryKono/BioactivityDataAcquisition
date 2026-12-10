"""Resolve the post-join fields for a compatible pair of target contracts."""

from __future__ import annotations

from bioetl.domain.composite.enriched_target_features import (
    TARGET_CLASSIFICATION_V33_FIELDS,
    target_classification_fields_for_version,
)


def composite_classification_fields(
    table_contract: str, gold_contract_version: str | None
) -> tuple[str, ...]:
    """Resolve the versioned set accepted at the post-join/write boundary."""
    try:
        selected_fields = target_classification_fields_for_version(table_contract)
    except ValueError as exc:
        raise ValueError(
            f"unknown target classification contract: {table_contract}"
        ) from exc
    if gold_contract_version == "1.4.0" and table_contract != "3.4.0":
        raise ValueError(
            "Composite Gold 1.4.0 requires the target subclass contract 3.4.0"
        )
    for gold_version, target_version in (
        ("2.0.0", "4.0.0"),
        ("1.7.0", "3.7.0"),
        ("1.6.0", "3.6.0"),
    ):
        if (gold_contract_version == gold_version) != (
            table_contract == target_version
        ):
            raise ValueError(
                f"Composite Gold {gold_version} and target contract {target_version} must be paired"
            )
    if gold_contract_version == "1.5.0" and table_contract != "3.5.0":
        raise ValueError("Composite Gold 1.5.0 requires the catalytic contract 3.5.0")
    if gold_contract_version == "1.3.0" and table_contract == "3.2.0":
        # V32 computes no scoped scalars. Seal explicit nulls for Gold.
        selected_fields = (*selected_fields, *TARGET_CLASSIFICATION_V33_FIELDS)
    return selected_fields

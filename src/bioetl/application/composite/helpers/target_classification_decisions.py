"""Collect and restore row-level post-join classification decisions."""

from __future__ import annotations

from collections.abc import Callable, Mapping

import polars as pl

from bioetl.application.composite.helpers.target_classification_features import (
    METADATA_FIELDS,
    project_row,
    write_columns,
)
from bioetl.application.composite.helpers.target_classification_values import text_value
from bioetl.application.services.target_runtime.classification import (
    TargetClassificationRunState,
)
from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
from bioetl.domain.normalization.target_effective_enzyme_subclass import (
    valid_effective_enzyme_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_VERSION,
    valid_effective_subclasses,
)
from bioetl.domain.types import JsonDict


def collect(
    df: pl.DataFrame,
    *,
    session: TargetClassificationRunState,
    occurrence: str,
    started_at: str,
    hashes: Mapping[tuple[str, str], str],
    classification_fields: tuple[str, ...],
    capture_input: Callable[[str, JsonDict], None] | None = None,
    target_ec_policy: str | None = None,
) -> tuple[dict[str, list[str | None]], dict[str, dict[str, str | None]]]:
    """Project joined rows and retain decisions by target identifier."""
    write_fields = (*classification_fields, *METADATA_FIELDS)
    updates: dict[str, list[str | None]] = {name: [] for name in write_fields}
    decisions: dict[str, dict[str, str | None]] = {}
    seen: set[str] = set()
    for row in df.iter_rows(named=True):
        projected = project_row(
            row,
            source_hashes_index=hashes,
            session=session,
            classification_fields=classification_fields,
            occurrence=occurrence,
            started_at=started_at,
            seen=seen,
            capture_input=capture_input,
            target_ec_policy=target_ec_policy,
        )
        target_id = text_value(row.get("target_id")) or text_value(
            row.get("chembl.target.target_id")
        )
        if target_id is not None:
            decisions[target_id] = projected
        for name in write_fields:
            updates[name].append(projected.get(name))
    return updates, decisions


def sealed_columns(
    df: pl.DataFrame,
    decisions: Mapping[str, dict[str, str | None]],
    fields: tuple[str, ...],
) -> dict[str, list[str | None]]:
    """Restore decisions after coalescing, preserving explicit null values."""
    updates: dict[str, list[str | None]] = {name: [] for name in fields}
    for row in df.iter_rows(named=True):
        target_id = text_value(row.get("target_id")) or text_value(
            row.get("chembl.target.target_id")
        )
        decision = decisions.get(target_id or "")
        for name in fields:
            if decision is None:
                updates[name].append(text_value(row.get(name)))
            else:
                updates[name].append(decision.get(name))
    return updates


def seal_decisions(
    df: pl.DataFrame,
    decisions: Mapping[str, dict[str, str | None]],
    fields: tuple[str, ...],
    *,
    validate_ec: bool,
    validate_effective_enzyme: bool,
    validate_effective_subclass: bool = False,
    projection_version: str = EFFECTIVE_SUBCLASS_VERSION,
) -> pl.DataFrame:
    """Restore, then validate the exact row still destined for Silver."""
    sealed = write_columns(df, sealed_columns(df, decisions, fields))
    if validate_ec and not all(
        valid_ec_decision(row) for row in sealed.iter_rows(named=True)
    ):
        raise ValueError("invalid joined target EC evidence before merged Silver write")
    if validate_effective_enzyme and not all(
        valid_effective_enzyme_subclasses(row) for row in sealed.iter_rows(named=True)
    ):
        raise ValueError("invalid effective Enzyme subclass before merged Silver write")
    if validate_effective_subclass and not all(
        valid_effective_subclasses(row, projection_version=projection_version)
        for row in sealed.iter_rows(named=True)
    ):
        raise ValueError("invalid effective target subclass before merged Silver write")
    return sealed

"""Collect and restore row-level post-join classification decisions."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Protocol

import polars as pl

from bioetl.application.composite.helpers.target_classification_features import (
    METADATA_FIELDS,
    SOURCE_HASH_FIELD,
    TARGET_ID_COLUMNS,
    project_row,
    write_columns,
)
from bioetl.application.composite.helpers.target_classification_values import text_value
from bioetl.application.services.target_runtime.classification import (
    TargetClassificationRunState,
)
from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_OWNER,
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


class _JoinedClassification(Protocol):
    """Only the post-join projection operation is needed by the optional dispatch."""

    def apply(
        self,
        df: pl.DataFrame,
        *,
        run_id: str,
        started_at: datetime | None,
        dependency_frames: Mapping[str, pl.DataFrame] | None,
    ) -> pl.DataFrame: ...


_Decisions = Mapping[str, Mapping[str, str | None]]


def with_source_hash(df: pl.DataFrame) -> pl.DataFrame:
    """Preserve provenance when reclassifying and initialize it only on new rows."""
    if SOURCE_HASH_FIELD in df.columns:
        return df
    if (
        "target_classification_owner" in df.columns
        and (df["target_classification_owner"] == COMPOSITE_CLASSIFICATION_OWNER).any()
    ):
        raise ValueError("classified target row lacks source hash provenance")
    source = (
        pl.col("content_hash")
        if "content_hash" in df.columns
        else pl.lit(None, dtype=pl.String)
    )
    return df.with_columns(source.alias(SOURCE_HASH_FIELD))


def has_targets(df: pl.DataFrame) -> bool:
    """Return whether a joined frame carries target identifiers."""
    return not df.is_empty() and any(name in df.columns for name in TARGET_ID_COLUMNS)


def apply_joined_classification(
    stage: _JoinedClassification | None,
    df: pl.DataFrame,
    *,
    run_id: str,
    started_at: datetime | None,
    dependency_frames: Mapping[str, pl.DataFrame] | None,
) -> pl.DataFrame:
    """Classify when a post-join stage is bound."""
    if stage is None:
        return df
    return stage.apply(
        df, run_id=run_id, started_at=started_at, dependency_frames=dependency_frames
    )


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
    candidate_relations: Mapping[str, list[dict[str, object]]] | None = None,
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
            candidate_relations=candidate_relations,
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
    decisions: _Decisions,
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


def _agreed_target(row: Mapping[str, object]) -> str:
    values = [row[key] for key in TARGET_ID_COLUMNS if row.get(key) is not None]
    target = text_value(values[0]) if values else None
    if not target or any(value != target for value in values):
        raise ValueError("missing or inconsistent candidate target identity")
    return target


@dataclass(frozen=True, slots=True)
class TargetDecisionSnapshot:
    """Keep verified projections independent of the mutable post-join cache."""

    _rows: _Decisions
    _sources: Mapping[str, str | None]
    _projection_version: str = EFFECTIVE_SUBCLASS_VERSION

    def restore(
        self, df: pl.DataFrame, decisions: _Decisions, fields: tuple[str, ...]
    ) -> pl.DataFrame:
        """Overwrite seed values, including present qualified aliases and nulls."""
        updates = sealed_columns(df, self._rows, fields)
        for name in fields:
            qualified = f"chembl.target.{name}"
            if qualified in df.columns:
                updates[qualified] = updates[name]
        sealed = write_columns(df, updates)
        self.validate(sealed, decisions)
        return sealed

    def validate(self, df: pl.DataFrame, decisions: _Decisions) -> None:
        """Check the whole frame before computing even the first content hash."""
        if self._rows != decisions or len(self._rows) != df.height:
            raise ValueError("candidate target decisions changed after classification")
        seen: set[str] = set()
        for row in df.iter_rows(named=True):
            target = _agreed_target(row)
            if target in seen or target not in self._rows:
                raise ValueError("unknown or repeated candidate target identity")
            seen.add(target)
            if (
                SOURCE_HASH_FIELD not in row
                or row[SOURCE_HASH_FIELD] != self._sources[target]
            ):
                raise ValueError("candidate target source hash changed")
            accepted = self._rows[target]
            # Candidate validation covers all persisted fields, aliases and EC.
            if not valid_effective_subclasses(
                row,
                accepted=accepted,
                projection_version=self._projection_version,
                owner_layer="composite_silver_classification_projection",
            ):
                raise ValueError("invalid candidate target decision before hashing")


def snapshot_decisions(
    frame: pl.DataFrame,
    decisions: _Decisions,
    *,
    projection_version: str = EFFECTIVE_SUBCLASS_VERSION,
) -> TargetDecisionSnapshot:
    """Copy both mapping levels and bind each target to its original source hash."""
    rows = {key: MappingProxyType(dict(value)) for key, value in decisions.items()}
    sources = {
        _agreed_target(row): row[SOURCE_HASH_FIELD]
        for row in frame.iter_rows(named=True)
    }
    return TargetDecisionSnapshot(
        MappingProxyType(rows), MappingProxyType(sources), projection_version
    )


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
        valid_effective_subclasses(
            row,
            projection_version=projection_version,
            owner_layer="composite_silver_classification_projection",
        )
        for row in sealed.iter_rows(named=True)
    ):
        raise ValueError("invalid effective target subclass before merged Silver write")
    return sealed

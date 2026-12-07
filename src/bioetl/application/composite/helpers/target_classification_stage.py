"""Post-join target classification kept out of the composite top-level freeze."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from typing import Protocol, cast

import polars as pl

from bioetl.application.composite.helpers.target_classification_decisions import (
    collect as _collect,
)
from bioetl.application.composite.helpers.target_classification_decisions import (
    sealed_columns as _sealed_columns,
)
from bioetl.application.composite.helpers.target_classification_features import (
    HASH_ANCHOR,
    METADATA_FIELDS,
    SOURCE_HASH_FIELD,
    TARGET_ID_COLUMNS,
)
from bioetl.application.composite.helpers.target_classification_features import (
    row_hash as _row_hash,
)
from bioetl.application.composite.helpers.target_classification_features import (
    write_columns as _write_columns,
)
from bioetl.application.composite.helpers.target_classification_replay import (
    CompositeTargetReplayRecorder,
)
from bioetl.application.composite.helpers.target_classification_values import (
    source_hashes,
)
from bioetl.application.services.target_runtime.classification import (
    TargetClassificationRunState,
)
from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_OWNER,
    TARGET_CLASSIFICATION_V33_FIELDS,
    composite_classification_run_id,
    target_classification_fields_for_version,
)
from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
from bioetl.domain.types.merged_transaction import MergedTransactionTargets


class SealIdentity(Protocol):
    """Identity returned by the classification evidence seal."""

    run_id: str
    attempt_id: str
    seal_digest: str


class CompositeTargetClassification:
    """Apply one pure classification pass and retain its evidence until commit."""

    def __init__(
        self,
        session: TargetClassificationRunState,
        *,
        table_contract: str = "3.1.0",
        replay_capture: CompositeTargetReplayRecorder | None = None,
        gold_contract_version: str | None = None,
        capture_ec_sources: bool = False,
    ) -> None:
        if table_contract not in {"3.0.0", "3.1.0", "3.2.0", "3.3.0", "3.4.0", "3.5.0"}:
            raise ValueError(
                f"unknown target classification contract: {table_contract}"
            )
        if gold_contract_version == "1.4.0" and table_contract != "3.4.0":
            raise ValueError(
                "Composite Gold 1.4.0 requires the target subclass contract 3.4.0"
            )
        if gold_contract_version == "1.5.0" and table_contract != "3.5.0":
            raise ValueError(
                "Composite Gold 1.5.0 requires the catalytic contract 3.5.0"
            )
        self._ec_axis = table_contract == "3.5.0"
        self._capture_ec_sources = capture_ec_sources or self._ec_axis
        self._session = session
        selected_fields = target_classification_fields_for_version(table_contract)
        if gold_contract_version == "1.3.0" and table_contract == "3.2.0":
            # V32 computes no scoped scalars. Seal explicit nulls for Gold.
            selected_fields = (*selected_fields, *TARGET_CLASSIFICATION_V33_FIELDS)
        fields = selected_fields if session.mode == "enrich" else ()
        self._classification_fields = fields
        self._write_fields = (*fields, *METADATA_FIELDS)
        self._decisions: dict[str, dict[str, str | None]] = {}
        self._replay_capture = replay_capture

    def apply(
        self,
        df: pl.DataFrame,
        *,
        run_id: str,
        started_at: datetime | None,
        dependency_frames: Mapping[str, pl.DataFrame] | None = None,
    ) -> pl.DataFrame:
        """Classify joined rows and keep the evidence detached."""
        self._decisions = {}
        if not _has_targets(df):
            return df
        anchor = _started_at(started_at)
        if self._replay_capture is not None:
            self._replay_capture._begin(df, run_id, anchor)
        if SOURCE_HASH_FIELD not in df.columns:
            if (
                "target_classification_owner" in df.columns
                and (
                    df["target_classification_owner"] == COMPOSITE_CLASSIFICATION_OWNER
                ).any()
            ):
                raise ValueError("classified target row lacks source hash provenance")
            source = (
                pl.col("content_hash")
                if "content_hash" in df.columns
                else pl.lit(None, dtype=pl.String)
            )
            df = df.with_columns(source.alias(SOURCE_HASH_FIELD))
        updates, decisions = _collect(
            df,
            session=self._session,
            occurrence=composite_classification_run_id(run_id),
            started_at=anchor,
            hashes=source_hashes(dependency_frames),
            classification_fields=self._classification_fields,
            capture_ec_sources=self._capture_ec_sources,
            capture_input=self._replay_capture._record_input
            if self._replay_capture is not None
            else None,
        )
        self._decisions = decisions
        return _write_columns(df, updates)

    def seal_decision(self, df: pl.DataFrame) -> pl.DataFrame:
        """Rewrite the decision after seed coalesce, including explicit nulls."""
        if not _can_seal(df, self._decisions):
            return df
        sealed = _write_columns(
            df, _sealed_columns(df, self._decisions, self._write_fields)
        )
        if self._ec_axis and not all(
            valid_ec_decision(row) for row in sealed.iter_rows(named=True)
        ):
            raise ValueError(
                "invalid joined target EC evidence before merged Silver write"
            )
        return sealed

    def refresh_content_hash(self, df: pl.DataFrame) -> pl.DataFrame:
        """Bind the surviving classification fields into ``content_hash``."""
        if df.is_empty() or "target_classification_owner" not in df.columns:
            return df
        result = df.with_columns(
            pl.Series(
                name="content_hash",
                values=[_row_hash(row) for row in df.iter_rows(named=True)],
                dtype=pl.Utf8,
            )
        )
        if self._replay_capture is not None:
            self._replay_capture._record_sealed(df)
        return result

    def commit(self, run_id: str) -> None:
        """Publish evidence after the merge write has succeeded."""
        self._session.commit_detached(composite_classification_run_id(run_id))
        if self._replay_capture is not None:
            self._replay_capture._finish(run_id)

    def seal(
        self, run_id: str, targets: MergedTransactionTargets
    ) -> SealIdentity | None:
        """Seal the evidence set before the associated merge write."""
        return cast(
            "SealIdentity | None",
            self._session.seal_detached(
                composite_classification_run_id(run_id), targets
            ),
        )

    def abandon(self, run_id: str) -> None:
        """Drop unpublished evidence when persistence fails."""
        try:
            self._session.abandon_detached(composite_classification_run_id(run_id))
        finally:
            if self._replay_capture is not None:
                self._replay_capture._abort()

    def record_write_failure(self, run_id: str, error: BaseException) -> None:
        """Preserve a recovery marker for the ambiguous sealed write."""
        try:
            self._session.record_detached_write_failure(
                composite_classification_run_id(run_id), error
            )
        finally:
            if self._replay_capture is not None:
                self._replay_capture._abort()


def apply_joined_classification(
    stage: CompositeTargetClassification | None,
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
        df,
        run_id=run_id,
        started_at=started_at,
        dependency_frames=dependency_frames,
    )


async def commit_joined_classification(
    stage: CompositeTargetClassification | None,
    run_id: str,
    write: Callable[[], Awaitable[None]],
    *,
    targets: MergedTransactionTargets | None,
    on_seal: Callable[[SealIdentity | None], None] | None = None,
) -> None:
    """Preserve sealed evidence on an ambiguous write failure."""
    if stage is not None:
        if targets is None:
            raise ValueError("classified merge requires physical output targets")
        identity = stage.seal(run_id, targets)
        if on_seal is not None:
            on_seal(identity)
    try:
        await write()
    except BaseException as error:
        if stage is not None:
            stage.record_write_failure(run_id, error)
        raise
    if stage is not None:
        stage.commit(run_id)


def _has_targets(df: pl.DataFrame) -> bool:
    if df.is_empty():
        return False
    return any(column in df.columns for column in TARGET_ID_COLUMNS)


def _can_seal(df: pl.DataFrame, decisions: Mapping[str, object]) -> bool:
    if df.is_empty() or not decisions:
        return False
    return any(column in df.columns for column in TARGET_ID_COLUMNS)


def _started_at(value: datetime | None) -> str:
    if value is None:
        return HASH_ANCHOR
    return value.isoformat()


__all__ = [
    "CompositeTargetClassification",
    "apply_joined_classification",
    "commit_joined_classification",
]

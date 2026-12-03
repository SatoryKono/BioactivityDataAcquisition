"""Post-join target classification kept out of the composite top-level freeze."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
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
from bioetl.application.composite.helpers.target_classification_values import (
    source_hashes,
    text_value,
)
from bioetl.application.services.target_runtime.classification import (
    TargetClassificationRunState,
)
from bioetl.domain.behavior.identity_service import generate_content_hash
from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_OWNER,
    composite_classification_run_id,
    target_classification_fields_for_version,
)
from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from bioetl.domain.types import JsonDict
from bioetl.domain.types.merged_transaction import MergedTransactionTargets


class SealIdentity(Protocol):
    """Identity returned by the classification evidence seal."""

    run_id: str
    attempt_id: str
    seal_digest: str


@dataclass(frozen=True, slots=True)
class CompositeTargetReplaySnapshot:
    """In-memory observations from one completed target merge."""

    run_id: str
    started_at: str
    pre_classification: pl.DataFrame
    sealed_before_hash: pl.DataFrame
    classifier_inputs: tuple[TargetClassificationInput, ...]


class CompositeTargetReplayCapture:
    """Collect one merge's observations, without proving their origin.

    This opt-in diagnostic is not an authenticated or persisted replay bundle,
    a candidate admission, or proof of a live run. The caller must separately
    bind the input snapshot, profile, implementation and persisted outputs.
    """

    def __init__(self, *, max_rows: int) -> None:
        if type(max_rows) is not int or max_rows < 1:
            raise ValueError("target replay capture requires a positive row limit")
        self._max_rows = max_rows
        self._begun = False
        self._committed = False
        self._deferred = False
        self._run_id = ""
        self._started_at = ""
        self._before: pl.DataFrame | None = None
        self._sealed: pl.DataFrame | None = None
        self._inputs: list[TargetClassificationInput] = []

    def _begin(self, frame: pl.DataFrame, run_id: str, started_at: str) -> None:
        if self._begun:
            raise ValueError("target replay capture is single-use")
        self._begun = True
        if len(frame) > self._max_rows:
            raise ValueError("target replay capture exceeds its row limit")
        self._run_id = run_id
        self._started_at = started_at
        self._before = frame.clone()

    def _record_input(self, row_id: str, business: JsonDict) -> None:
        self._inputs.append(TargetClassificationInput(row_id, business))

    def _record_sealed(self, frame: pl.DataFrame) -> None:
        if self._sealed is not None:
            raise ValueError("target replay capture already has a sealed frame")
        self._sealed = frame.clone()

    def _finish(self, run_id: str) -> None:
        self._committed = (
            run_id == self._run_id
            and self._before is not None
            and self._sealed is not None
            and bool(self._inputs)
        )

    def _abort(self) -> None:
        self._committed = False
        self._before = None
        self._sealed = None
        self._inputs.clear()

    def defer_snapshot(self) -> None:
        """Hold observations until an enclosing replay finishes its checks."""
        if self._begun or self._deferred:
            raise ValueError("target replay capture is single-use")
        self._deferred = True

    def release_snapshot(self) -> None:
        """Release a committed capture after the enclosing replay succeeds."""
        if not self._deferred or not self._committed:
            raise ValueError("target replay capture is incomplete")
        self._deferred = False

    def discard(self) -> None:
        """Permanently discard observations after an unsuccessful replay."""
        self._begun = True
        self._abort()

    def snapshot(self) -> CompositeTargetReplaySnapshot:
        """Return observations only after commit and any deferred release."""
        if (
            self._deferred
            or not self._committed
            or self._before is None
            or self._sealed is None
        ):
            raise ValueError("target replay capture is incomplete")
        return CompositeTargetReplaySnapshot(
            run_id=self._run_id,
            started_at=self._started_at,
            pre_classification=self._before.clone(),
            sealed_before_hash=self._sealed.clone(),
            classifier_inputs=tuple(self._inputs),
        )


class CompositeTargetClassification:
    """Apply one pure classification pass and retain its evidence until commit."""

    def __init__(
        self,
        session: TargetClassificationRunState,
        *,
        table_contract: str = "3.1.0",
        replay_capture: CompositeTargetReplayCapture | None = None,
    ) -> None:
        if table_contract not in {"3.0.0", "3.1.0", "3.2.0", "3.3.0"}:
            raise ValueError(
                f"unknown target classification contract: {table_contract}"
            )
        self._session = session
        selected_fields = target_classification_fields_for_version(table_contract)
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
        return _write_columns(
            df, _sealed_columns(df, self._decisions, self._write_fields)
        )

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


def _write_columns(
    df: pl.DataFrame, updates: Mapping[str, list[str | None]]
) -> pl.DataFrame:
    result = df
    for name, values in updates.items():
        result = result.with_columns(pl.Series(name=name, values=values, dtype=pl.Utf8))
    return result


def _row_hash(row: Mapping[str, object]) -> str | None:
    if row.get("target_classification_owner") != COMPOSITE_CLASSIFICATION_OWNER:
        return text_value(row.get("content_hash"))
    if SOURCE_HASH_FIELD not in row:
        raise ValueError("classified target row lacks source hash provenance")
    payload: JsonDict = {
        name: value
        for name, value in row.items()
        if name != "content_hash" and not name.startswith("_")
    }
    payload["source_content_hash"] = row[SOURCE_HASH_FIELD]
    return str(generate_content_hash(payload, "composite_target"))


__all__ = [
    "CompositeTargetClassification",
    "CompositeTargetReplayCapture",
    "CompositeTargetReplaySnapshot",
    "apply_joined_classification",
    "commit_joined_classification",
]

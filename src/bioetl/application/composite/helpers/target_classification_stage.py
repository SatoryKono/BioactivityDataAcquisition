"""Post-join target classification kept out of the composite top-level freeze."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime

import polars as pl

from bioetl.application.composite.helpers.target_classification_decisions import (
    TargetDecisionSnapshot,
    collect,
    seal_decisions,
    snapshot_decisions,
)
from bioetl.application.composite.helpers.target_classification_features import (
    HASH_ANCHOR,
    METADATA_FIELDS,
    SOURCE_HASH_FIELD,
    TARGET_ID_COLUMNS,
    composite_classification_fields,
    row_hash,
    write_columns,
)
from bioetl.application.composite.helpers.target_classification_replay import (
    CompositeTargetReplayRecorder,
)
from bioetl.application.composite.helpers.target_classification_values import (
    source_hashes,
)
from bioetl.application.composite.helpers.target_classification_write import (
    commit_joined_classification,
)
from bioetl.application.services.target_runtime.classification import (
    TargetClassificationRunState,
)
from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_OWNER,
    composite_classification_run_id,
)
from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_VERSION,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.types.merged_transaction import (
    MergedTransactionIdentity as SealIdentity,
)
from bioetl.domain.types.merged_transaction import MergedTransactionTargets


class CompositeTargetClassification:
    """Apply one pure classification pass and retain its evidence until commit."""

    def __init__(
        self,
        session: TargetClassificationRunState,
        *,
        table_contract: str = "3.1.0",
        replay_capture: CompositeTargetReplayRecorder | None = None,
        gold_contract_version: str | None = None,
        target_ec_policy: str | None = None,
    ) -> None:
        self._ec_axis = table_contract in {"3.5.0", "3.6.0", "3.7.0", "4.0.0"}
        self._effective_subclass = table_contract in {"3.7.0", "4.0.0"}
        self._projection_version = (
            EFFECTIVE_SUBCLASS_V4_VERSION
            if table_contract == "4.0.0"
            else EFFECTIVE_SUBCLASS_VERSION
        )
        self._effective_enzyme = table_contract == "3.6.0"
        self._check_pair: Callable[[MergedTransactionTargets], None] | None = None
        self._target_ec_policy = (
            "complete_subclass_ec_v1" if self._effective_subclass else target_ec_policy
        ) or ("validated_sources_v1" if self._ec_axis else None)
        self._session = session
        selected_fields = composite_classification_fields(
            table_contract, gold_contract_version
        )
        fields = selected_fields if session.mode == "enrich" else ()
        self._classification_fields = fields
        self._write_fields = (*fields, *METADATA_FIELDS)
        self._decisions: dict[str, dict[str, str | None]] = {}
        self._candidate_reference = (
            session.candidate_reference
            if isinstance(session, TargetClassificationRunState)
            else None
        )
        if self._candidate_reference is not None and (
            table_contract != "3.7.0" or session.mode != "enrich"
        ):
            raise ValueError("candidate target verification requires V37 enrichment")
        self._accepted: TargetDecisionSnapshot | None = None
        self._replay_capture = replay_capture

    def bind_destination_validator(
        self, validator: Callable[[MergedTransactionTargets], None]
    ) -> None:
        """Validate the resolved writer destinations under the merged pair lock."""
        self._check_pair = validator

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
        self._accepted = None
        if (
            isinstance(self._session, TargetClassificationRunState)
            and self._session.candidate_reference is not self._candidate_reference
        ):
            raise ValueError("candidate target verifier changed")
        if not _has_targets(df):
            return df
        anchor = HASH_ANCHOR if started_at is None else started_at.isoformat()
        if self._replay_capture is not None:
            self._replay_capture._begin(df, run_id, anchor)
        df = _with_source_hash(df)
        updates, decisions = collect(
            df,
            session=self._session,
            occurrence=composite_classification_run_id(run_id),
            started_at=anchor,
            hashes=source_hashes(dependency_frames),
            classification_fields=self._classification_fields,
            target_ec_policy=self._target_ec_policy,
            capture_input=self._replay_capture._record_input
            if self._replay_capture is not None
            else None,
        )
        self._decisions = decisions
        if self._candidate_reference is not None:
            self._accepted = snapshot_decisions(df, decisions)
        return write_columns(df, updates)

    def _accepted_rows(self) -> TargetDecisionSnapshot:
        if self._accepted is None:
            raise ValueError("candidate targets have not been classified")
        return self._accepted

    def seal_decision(self, df: pl.DataFrame) -> pl.DataFrame:
        """Rewrite the decision after seed coalesce, including explicit nulls."""
        if self._candidate_reference is not None:
            return self._accepted_rows().restore(
                df, self._decisions, self._write_fields
            )
        if df.is_empty() or not self._decisions or not _has_targets(df):
            return df
        return seal_decisions(
            df,
            self._decisions,
            self._write_fields,
            validate_ec=self._ec_axis,
            validate_effective_enzyme=self._effective_enzyme,
            validate_effective_subclass=self._effective_subclass,
            projection_version=self._projection_version,
        )

    def refresh_content_hash(self, df: pl.DataFrame) -> pl.DataFrame:
        """Bind the surviving classification fields into ``content_hash``."""
        if self._candidate_reference is not None:
            self._accepted_rows().validate(df, self._decisions)
        if df.is_empty() or "target_classification_owner" not in df.columns:
            return df
        result = df.with_columns(
            pl.Series(
                name="content_hash",
                values=[row_hash(row) for row in df.iter_rows(named=True)],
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
        if self._check_pair is not None:
            try:
                self._check_pair(targets)
            except BaseException as refusal:
                try:
                    self.abandon(run_id)
                except (OSError, ValueError, RuntimeError) as cleanup_error:
                    refusal.add_note(
                        f"Unsealed classification abandonment failed: {cleanup_error}"
                    )
                raise
        return self._session.seal_detached(
            composite_classification_run_id(run_id), targets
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


def _with_source_hash(df: pl.DataFrame) -> pl.DataFrame:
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


def _has_targets(df: pl.DataFrame) -> bool:
    return not df.is_empty() and any(name in df.columns for name in TARGET_ID_COLUMNS)


__all__ = [
    "CompositeTargetClassification",
    "SealIdentity",
    "apply_joined_classification",
    "commit_joined_classification",
]

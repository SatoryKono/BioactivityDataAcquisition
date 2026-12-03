"""Ports for pure classification and application-owned evidence publication."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Protocol, runtime_checkable

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationArtifactReference,
    TargetClassificationBatch,
    TargetClassificationInput,
    TargetClassificationResult,
)
from bioetl.domain.types.merged_transaction import MergedTransactionTargets


@runtime_checkable
class TargetClassificationPort(Protocol):
    """Classify normalized rows using an already loaded immutable snapshot."""

    profile_sha256: str
    snapshot_id: str
    snapshot_manifest_sha256: str
    immutable_uri: str

    def classify_record(
        self,
        business_data: Mapping[str, object],
        *,
        input_row_id: str,
        run_id: str,
        run_started_at: str,
    ) -> TargetClassificationResult:
        """Classify one normalized row.

        Args:
            business_data: Normalized business fields.
            input_row_id: Stable source-row identity.
            run_id: Owning pipeline run.
            run_started_at: UTC start timestamp for the run.
        """

    def classify_batch(
        self,
        inputs: tuple[TargetClassificationInput, ...],
        *,
        run_id: str,
        run_started_at: str,
    ) -> TargetClassificationBatch:
        """Classify one immutable batch.

        Args:
            inputs: Normalized rows for this batch.
            run_id: Owning pipeline run.
            run_started_at: UTC start timestamp for the run.
        """


@runtime_checkable
class TargetClassificationEvidencePort(Protocol):
    """Persist evidence without hiding a conflict or an incomplete run."""

    def list_attempt_ids(self, *, run_id: str) -> tuple[str, ...]:
        """List persisted attempt identities, rejecting inconsistent records.

        Args:
            run_id: Owning pipeline run.
        """

    def sealed_targets(
        self, *, run_id: str, attempt_id: str
    ) -> MergedTransactionTargets:
        """Read physical targets from a verified sealed attempt.

        Args:
            run_id: Owning pipeline run.
            attempt_id: Durable write attempt identity.
        """

    def begin_attempt(self, *, run_id: str, attempt_id: str) -> None:
        """Record an attempt before preparing its first row.

        Args:
            run_id: Owning pipeline run.
            attempt_id: Durable write attempt identity.
        """

    def prepare_result(
        self,
        result: TargetClassificationResult,
        *,
        run_id: str,
        batch_id: str,
        attempt_id: str,
    ) -> None:
        """Durably record a row before its associated data write.

        Args:
            result: Classified row and evidence.
            run_id: Owning pipeline run.
            batch_id: Source batch identity.
            attempt_id: Durable write attempt identity.
        """

    def seal_attempt(
        self,
        *,
        run_id: str,
        attempt_id: str,
        rows: tuple[tuple[str, str], ...],
        targets: MergedTransactionTargets,
    ) -> str:
        """Seal the expected set and return its SHA-256 digest.

        Args:
            run_id: Owning pipeline run.
            attempt_id: Durable write attempt identity.
            rows: Expected batch and row identity pairs.
            targets: Physical output identities.
        """

    def commit_attempt(self, *, run_id: str, attempt_id: str) -> None:
        """Record the successful return of the associated data write.

        Args:
            run_id: Owning pipeline run.
            attempt_id: Durable write attempt identity.
        """

    def abandon_attempt(self, *, run_id: str, attempt_id: str) -> None:
        """Permanently prevent publication for a failed write attempt.

        Args:
            run_id: Owning pipeline run.
            attempt_id: Durable write attempt identity.
        """

    def recover_run(self, *, run_id: str, attempt_id: str) -> tuple[str, ...]:
        """Replay a sealed attempt only when its commit marker exists.

        Args:
            run_id: Owning pipeline run.
            attempt_id: Durable write attempt identity.
        """

    def recover_verified_run(
        self,
        *,
        run_id: str,
        attempt_id: str,
        silver_uri: str,
        gold_uri: str,
        silver_table: str,
        gold_table: str,
        verify: Callable[..., bool],
    ) -> tuple[str, ...]:
        """Verify both physical targets before reconciling an uncertain attempt.

        Args:
            run_id: Owning pipeline run.
            attempt_id: Durable write attempt identity.
            silver_uri: Physical Silver location.
            gold_uri: Physical Gold location.
            silver_table: Logical Silver table name.
            gold_table: Logical Gold table name.
            verify: Physical commit verification callback.
        """

    def publish_result(
        self,
        result: TargetClassificationResult,
        *,
        run_id: str,
        batch_id: str,
    ) -> TargetClassificationArtifactReference:
        """Publish one classified row without replacing a conflicting artifact.

        Args:
            result: Classified row to persist.
            run_id: Owning pipeline run.
            batch_id: Source batch that produced the row.
        """

    def finalize_run(
        self, *, run_id: str, expected_row_ids: tuple[str, ...]
    ) -> TargetClassificationArtifactReference:
        """Close the run only when every expected row is present.

        Args:
            run_id: Owning pipeline run.
            expected_row_ids: Row identities the run must have published.
        """


__all__ = [
    "TargetClassificationEvidencePort",
    "TargetClassificationInput",
    "TargetClassificationPort",
]

"""Persistence tail of composite post-join finalization."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import cast

import polars as pl

from bioetl.application.composite.helpers.target_classification_stage import (
    SealIdentity,
    commit_joined_classification,
)
from bioetl.application.composite.merger_output_mixin import (
    MergeOutputWriterMixin,
    _MergeOutputHostProtocol,
)
from bioetl.application.composite.merger_post_join import (
    MergePostJoinWorkflowContext,
    _bound_classification_stage,
)
from bioetl.application.runtime_timestamps import derive_completion_timestamp
from bioetl.domain.composite import EnricherConfig
from bioetl.domain.composite.cross_validation import CrossValidationStats
from bioetl.domain.composite.result import MergeResult
from bioetl.domain.types.merged_transaction import MergedTransactionTargets


async def persist_and_build_result(
    host: MergePostJoinWorkflowContext,
    *,
    merged_df: pl.DataFrame,
    enrichers: Sequence[EnricherConfig],
    records_merged: int,
    records_from_seed: int,
    records_enriched: int,
    sources_used: list[str],
    cv_stats: CrossValidationStats | None,
    quarantine_payloads: list[dict[str, object]],
    metadata_timestamp: datetime | None,
    run_id: str,
    started_at: datetime,
    started_monotonic: float,
) -> MergeResult:
    """Persist merge outputs and build the domain ``MergeResult``."""
    stage = _bound_classification_stage(host)
    if stage is not None and merged_df.is_empty():
        raise ValueError("classified merge cannot commit an empty output")
    identity: SealIdentity | None = None

    def _capture_seal(value: SealIdentity | None) -> None:
        nonlocal identity
        identity = value

    async def _write() -> None:
        if identity is not None:
            await host._write_outputs(
                merged_df,
                metadata_timestamp=metadata_timestamp,
                run_id=run_id,
                sources_used=sources_used,
                seal_identity=identity,
            )
            return
        await host._write_outputs(
            merged_df,
            metadata_timestamp=metadata_timestamp,
            run_id=run_id,
            sources_used=sources_used,
        )

    output_host = cast(_MergeOutputHostProtocol, host)
    silver_table = MergeOutputWriterMixin._path_to_table_name(
        output_host._config.output_silver_path
    )
    gold_table = MergeOutputWriterMixin._path_to_table_name(
        output_host._config.output_gold_path
    )
    async with output_host._storage.merged_write_pair_lock(silver_table, gold_table):
        targets = None
        if stage is not None:
            targets = MergedTransactionTargets(
                silver_uri=str(
                    output_host._storage.get_table_path(
                        silver_table, "silver"
                    ).resolve()
                ),
                gold_uri=str(
                    output_host._storage.get_table_path(gold_table, "gold").resolve()
                ),
                silver_table=silver_table,
                gold_table=gold_table,
            )
        await commit_joined_classification(
            stage, run_id, _write, targets=targets, on_seal=_capture_seal
        )
    _, duration = derive_completion_timestamp(
        started_at=started_at,
        started_monotonic=started_monotonic,
    )
    host._logger.info(
        "Merge completed",
        records_merged=records_merged,
        sources_used=sources_used,
        duration_seconds=duration,
    )
    return host._build_merge_result(
        merged_df=merged_df,
        enrichers=enrichers,
        records_merged=records_merged,
        records_from_seed=records_from_seed,
        records_enriched=records_enriched,
        sources_used=sources_used,
        duration_seconds=duration,
        cv_stats=cv_stats,
        quarantine_payloads=quarantine_payloads,
    )

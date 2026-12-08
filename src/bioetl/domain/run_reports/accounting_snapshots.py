# Host attrs/methods are initialized by concrete classes (PD2 W1 host surface).
"""Snapshot/projection helpers for stage accounting accumulators."""

from __future__ import annotations

from typing import Any, cast

from bioetl.domain.run_reports._stage_bucket import _StageBucket
from bioetl.domain.run_reports.accounting_projections import (
    _prefer_conserving_projection,
    _resolve_balance_status,
)
from bioetl.domain.run_reports.models import (
    BalanceStatus,
    LayerCounts,
    ReasonRemoval,
    StageFunnelRow,
    StageId,
    TrackingCoverage,
)
from bioetl.domain.run_reports.reason_catalog import ReasonCatalog


class StageAccountingSnapshotsMixin:
    """Projection methods shared by StageAccountingAccumulator."""

    _catalog: ReasonCatalog = cast(Any, None)  # Any: host attr default (PD3)
    _instrumented_stages: frozenset[str] = cast(Any, None)  # Any: host field
    _stages: dict[str, _StageBucket] = cast(Any, None)  # Any: host attr default (PD3)
    _touched_instrumented: bool = cast(Any, None)  # Any: host attr default (PD3)
    _extract_measurements: tuple[int | None, int | None] | None = None

    def _sum_outcome(self, stage: str, outcome: str) -> int | None:
        raise NotImplementedError

    def measured_record_metrics(self) -> dict[str, int]:
        """Project observed counters for one run; omit missing buckets, keep zeros."""
        metrics = {
            f"records_{stage}": bucket.records_out
            for stage, bucket in self._stages.items()
            if _is_observed_write(stage, bucket)
        }
        for metric, stage, outcome in (
            ("records_filtered_out", "silver", "filtered_out"),
            ("records_quarantined", "silver", "quarantined"),
            ("records_gold_excluded_by_contract", "gold", "excluded_by_contract"),
        ):
            count = self._sum_outcome(stage, outcome)
            if count is not None:
                metrics[metric] = count
        return metrics

    def snapshot_layers_from_metrics(self, metrics: dict[str, int]) -> LayerCounts:
        """Build layer rollup from coarse metrics + removal maps."""
        silver_filtered = int(metrics.get("records_filtered_out", 0))
        silver_quarantined = int(metrics.get("records_quarantined", 0))
        gold_excluded = int(metrics.get("records_gold_excluded_by_contract", 0))

        mapped_filtered = self._sum_outcome(StageId.SILVER.value, "filtered_out")
        mapped_quarantined = self._sum_outcome(StageId.SILVER.value, "quarantined")
        mapped_dedup = self._sum_outcome(StageId.SILVER.value, "deduplicated")
        mapped_skipped = self._sum_outcome(StageId.SILVER.value, "skipped")
        mapped_gold_excluded = self._sum_outcome(
            StageId.GOLD.value, "excluded_by_contract"
        )
        mapped_gold_quarantined = self._sum_outcome(StageId.GOLD.value, "quarantined")
        mapped_gold_dedup = self._sum_outcome(StageId.GOLD.value, "deduplicated")
        mapped_gold_skipped = self._sum_outcome(StageId.GOLD.value, "skipped")

        return LayerCounts(
            bronze_records=int(metrics.get("records_bronze", 0)),
            silver_valid=int(metrics.get("records_silver", 0)),
            silver_filtered_out=_prefer_mapped_count(mapped_filtered, silver_filtered),
            silver_quarantined=_prefer_mapped_count(
                mapped_quarantined, silver_quarantined
            ),
            silver_skipped=_prefer_mapped_count(mapped_skipped, 0),
            silver_deduplicated=_prefer_mapped_count(mapped_dedup, 0),
            gold_written=int(metrics.get("records_gold", 0)),
            gold_excluded_by_contract=_prefer_mapped_count(
                mapped_gold_excluded, gold_excluded
            ),
            gold_quarantined=_prefer_mapped_count(mapped_gold_quarantined, 0),
            gold_skipped=_prefer_mapped_count(mapped_gold_skipped, 0),
            gold_deduplicated=_prefer_mapped_count(mapped_gold_dedup, 0),
        )

    def snapshot_funnel(self, layers: LayerCounts) -> tuple[StageFunnelRow, ...]:
        """Project ordered funnel rows with conservation checks."""
        order = (
            StageId.EXTRACT.value,
            StageId.BRONZE.value,
            StageId.SILVER.value,
            StageId.GOLD.value,
        )
        return tuple(
            self._build_funnel_row(
                stage_id,
                self._stages.get(stage_id, _StageBucket()),
                layers,
            )
            for stage_id in order
        )

    def _build_funnel_row(
        self,
        stage_id: str,
        bucket: _StageBucket,
        layers: LayerCounts,
    ) -> StageFunnelRow:
        removals = self._removals_for_bucket(bucket)
        removed_mapped = sum(item.count for item in removals)
        records_in, records_out, removed_total, balance_known = (
            self._project_funnel_counts(stage_id, bucket, layers, removed_mapped)
        )
        unaccounted = (
            max(0, records_in - records_out - removed_total) if balance_known else 0
        )
        tracking = self._tracking_for(stage_id, bucket)
        return StageFunnelRow(
            stage_id=stage_id,
            records_in=records_in,
            records_out=records_out,
            removed_total=removed_total,
            removals=removals,
            balance_status=self._balance_status(
                records_in=records_in,
                records_out=records_out,
                removed_total=removed_total,
                unaccounted=unaccounted,
                tracking=tracking,
            )
            if balance_known
            else BalanceStatus.UNKNOWN,
            tracking=tracking,
            unaccounted=unaccounted,
        )

    def _project_funnel_counts(
        self,
        stage_id: str,
        bucket: _StageBucket,
        layers: LayerCounts,
        removed_mapped: int,
    ) -> tuple[int, int, int, bool]:
        default_in, default_out, default_removed = self._stage_defaults(
            stage_id, layers
        )
        records_in = bucket.records_in or default_in
        records_out = bucket.records_out or default_out
        removed_total = removed_mapped or default_removed
        if stage_id == StageId.EXTRACT.value:
            return self._extract_projection(
                bucket, (records_in, records_out, removed_total)
            )
        projected = _prefer_conserving_projection(
            records_in=records_in,
            records_out=records_out,
            removed_total=removed_total,
            default_in=default_in,
            default_out=default_out,
            default_removed=default_removed,
            removed_mapped=removed_mapped,
        )
        return *projected, True

    def _extract_projection(
        self, bucket: _StageBucket, fallback: tuple[int, int, int]
    ) -> tuple[int, int, int, bool]:
        if self._extract_measurements is None:
            return *fallback, True
        fetched, bronze = self._extract_measurements
        fetched = self._observed_extract_input(bucket, fetched)
        return (
            fetched or 0,
            bronze or 0,
            fallback[2],
            fetched is not None and bronze is not None,
        )

    @staticmethod
    def _observed_extract_input(
        bucket: _StageBucket, fetched: int | None
    ) -> int | None:
        if fetched is not None:
            return fetched
        return bucket.records_in if bucket.instrumented or bucket.records_in else None

    @staticmethod
    def _stage_defaults(
        stage_id: str,
        layers: LayerCounts,
    ) -> tuple[int, int, int]:
        silver_removed = (
            layers.silver_filtered_out
            + layers.silver_quarantined
            + layers.silver_skipped
            + layers.silver_deduplicated
        )
        gold_removed = (
            layers.gold_excluded_by_contract
            + layers.gold_quarantined
            + layers.gold_skipped
            + layers.gold_deduplicated
        )
        return {
            StageId.EXTRACT.value: (
                layers.bronze_records,
                layers.bronze_records,
                0,
            ),
            StageId.BRONZE.value: (
                layers.bronze_records,
                layers.bronze_records,
                0,
            ),
            StageId.SILVER.value: (
                layers.bronze_records,
                layers.silver_valid,
                silver_removed,
            ),
            StageId.GOLD.value: (
                layers.silver_valid,
                layers.gold_written,
                gold_removed,
            ),
        }[stage_id]

    def _removals_for_bucket(self, bucket: _StageBucket) -> tuple[ReasonRemoval, ...]:
        items: list[ReasonRemoval] = []
        for (outcome, code), count in sorted(
            bucket.removals.items(), key=lambda item: (-item[1], item[0][0], item[0][1])
        ):
            entry = self._catalog.resolve(code)
            samples = tuple(bucket.samples.get((outcome, code), ()))
            items.append(
                ReasonRemoval(
                    outcome=outcome,
                    reason_code=code,
                    count=count,
                    reason_family=entry.family,
                    sample_refs=samples,
                )
            )
        return tuple(items)

    def _tracking_for(self, stage_id: str, bucket: _StageBucket) -> TrackingCoverage:
        if self._is_configured(stage_id, bucket) and self._is_touched(bucket):
            return self._configured_tracking(bucket)
        if self._is_configured(stage_id, bucket):
            return TrackingCoverage.PARTIAL
        if stage_id == StageId.EXTRACT.value:
            return TrackingCoverage.PARTIAL
        return TrackingCoverage.NOT_TRACKED

    def _is_configured(self, stage_id: str, bucket: _StageBucket) -> bool:
        return bucket.instrumented or stage_id in self._instrumented_stages

    def _is_touched(self, bucket: _StageBucket) -> bool:
        return self._touched_instrumented or bool(bucket.removals)

    @staticmethod
    def _configured_tracking(bucket: _StageBucket) -> TrackingCoverage:
        return (
            TrackingCoverage.FULL if bucket.instrumented else TrackingCoverage.PARTIAL
        )

    @staticmethod
    def _balance_status(
        *,
        records_in: int,
        records_out: int,
        removed_total: int,
        unaccounted: int,
        tracking: TrackingCoverage,
    ) -> BalanceStatus:
        """Delegate balance resolution to the module projector."""
        return _resolve_balance_status(
            records_in=records_in,
            records_out=records_out,
            removed_total=removed_total,
            unaccounted=unaccounted,
            tracking=tracking,
        )

    def overall_tracking_coverage(
        self, funnel: tuple[StageFunnelRow, ...]
    ) -> TrackingCoverage:
        statuses = {row.tracking for row in funnel}
        if statuses == {TrackingCoverage.FULL}:
            return TrackingCoverage.FULL
        if statuses & {TrackingCoverage.FULL, TrackingCoverage.PARTIAL}:
            return TrackingCoverage.PARTIAL
        return TrackingCoverage.NOT_TRACKED

    def top_reasons(self, limit: int = 10) -> tuple[dict[str, object], ...]:
        totals: dict[tuple[str, str, str | None], int] = {}
        for stage_bucket in self._stages.values():
            for (outcome, code), count in stage_bucket.removals.items():
                family = self._catalog.family_for(code)
                key = (code, outcome, family)
                totals[key] = totals.get(key, 0) + count
        ranked = sorted(totals.items(), key=lambda item: (-item[1], item[0][0]))
        return tuple(
            {
                "reason_code": code,
                "outcome": outcome,
                "reason_family": reason_family,
                "count": count,
            }
            for (code, outcome, reason_family), count in ranked[:limit]
        )


def _is_observed_write(stage: str, bucket: _StageBucket) -> bool:
    return stage in {"bronze", "silver", "gold"} and bucket.instrumented


def _prefer_mapped_count(mapped: int | None, coarse: int) -> int:
    """Keep a measured zero; fall back to coarse only when unmapped."""
    return coarse if mapped is None else mapped

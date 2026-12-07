"""Merged storage port for composite pipeline operations."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from datetime import datetime
from typing import Protocol, runtime_checkable

from bioetl.domain.types import BronzeRecord, GoldRecord
from bioetl.domain.types.gold_contracts import GoldWriteReceipt
from bioetl.domain.types.merged_transaction import (
    MergedTransactionMetadata,
    MergedTransactionTargets,
)

__all__ = ["MergedStoragePort"]


@runtime_checkable
class MergedStoragePort(Protocol):
    """Port for composite pipeline merged writes.

    Silver merged writes infer their schema from records. Production Gold
    merged writes require an explicit strict schema.
    """

    def merged_transaction_targets(
        self, silver_table: str, gold_table: str
    ) -> MergedTransactionTargets:
        """Resolve the canonical identities of both merged outputs.

        Args:
            silver_table: Logical Silver table name.
            gold_table: Logical Gold table name.
        """
        ...

    def merged_write_pair_lock(
        self, silver_table: str, gold_table: str
    ) -> AbstractAsyncContextManager[None]:
        """Fence cooperating writers for the two physical output tables.

        Args:
            silver_table: Logical Silver table name.
            gold_table: Logical Gold table name.
        """
        ...

    async def write_silver_merged(
        self,
        table_name: str,
        records: list[BronzeRecord],  # BronzeRecord: merged Silver records
        primary_keys: list[str] | None = None,
        *,
        schema: object | None = None,
        completed_at: datetime | None = None,
        run_id: str | None = None,
        sources_used: list[str] | None = None,
        preserve_column_order: bool = False,
        transaction_metadata: MergedTransactionMetadata | None = None,
    ) -> None:
        """Write merged records to Silver layer with optional core-schema validation.

        Used by composite pipelines where merged Silver records may carry
        layer-specific extra columns but must still satisfy a registered
        core contract before write.

        Args:
            table_name: The name of the table to write to.
            records: A list of dictionaries representing merged records.
            primary_keys: Optional list of column names for sorting.
            schema: Optional strict-schema payload used as a non-strict
                validation surface for core merged columns before Silver write.
            completed_at: Optional deterministic metadata timestamp for merged sidecars.
            run_id: Optional composite run ID for metadata tracking.
            sources_used: Optional list of source pipelines used in merge.
            preserve_column_order: If True, skip canonical_column_order()
                and preserve the column order from records (e.g. semantic
                ordering applied by ColumnOrderService in composite pipelines).
            transaction_metadata: Optional sealed evidence identity for this write.
        """
        ...

    async def write_gold_merged(
        self,
        table_name: str,
        records: list[GoldRecord],
        primary_keys: list[str] | None = None,
        *,
        schema: object,
        completed_at: datetime | None = None,
        run_id: str | None = None,
        sources_used: list[str] | None = None,
        preserve_column_order: bool = False,
        transaction_metadata: MergedTransactionMetadata | None = None,
    ) -> GoldWriteReceipt:
        """Write merged records to Gold layer with mandatory strict schema.

        Used by composite pipelines only when a registered composite Gold
        contract is available.

        Args:
            table_name: The name of the table to write to.
            records: A list of dictionaries representing merged records.
            primary_keys: Optional list of column names for sorting.
            completed_at: Optional deterministic metadata timestamp for merged sidecars.
            run_id: Optional composite run ID for metadata tracking.
            sources_used: Optional list of source pipelines used in merge.
            preserve_column_order: If True, skip canonical_column_order()
                and preserve the column order from records (e.g. semantic
                ordering applied by ColumnOrderService in composite pipelines).
            schema: Opaque strict-schema payload used for contract validation.
            transaction_metadata: Optional sealed evidence identity for this write.
        """
        ...

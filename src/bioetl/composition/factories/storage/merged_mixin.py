# Host attrs/methods are initialized by concrete classes (PD2 W1 host surface).
"""Merged write and read operations mixin for StorageBundle."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager

from bioetl.domain.types.gold_contracts import GoldWriteReceipt
from bioetl.domain.types.merged_transaction import (
    MergedTransactionMetadata,
    MergedTransactionTargets,
)
from bioetl.infrastructure.storage.delta.merged_write_lock import merged_write_lock

from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Literal, cast

from bioetl.domain.types import JsonDict

if TYPE_CHECKING:
    from pandera.polars import DataFrameSchema

    from bioetl.infrastructure.storage.gold_writer import GoldWriter
    from bioetl.infrastructure.storage.silver_writer import SilverWriter

from bioetl.application.ports.storage import (
    SilverMergedWriteProtocol as _SilverMergedWriteProtocol,
)
from bioetl.application.ports.storage import (
    GoldMergedWriteProtocol as _GoldMergedWriteProtocol,
)


__all__ = ["StorageBundleMergedMixin"]

# Pandera DataFrameModel classes (or resolved DataFrameSchema) used as providers.
CompositeSchemaProvider = (
    Any  # Any: accepts schema classes and resolved schema instances.
)


class StorageBundleMergedMixin:
    """Mixin providing merged write and read operations for composite pipelines."""

    # ARCH-CR2-06: typed host attributes (set by StorageBundle.__init__).
    silver: SilverWriter = cast(Any, None)  # Any: host attr default (PD5)
    gold: GoldWriter = cast(Any, None)  # Any: host attr default (PD5)
    _COMPOSITE_GOLD_SCHEMAS: ClassVar[dict[str, CompositeSchemaProvider]] = {}

    def merged_transaction_targets(
        self, silver_table: str, gold_table: str
    ) -> MergedTransactionTargets:
        """Resolve the actual output identities before sealing evidence."""
        return MergedTransactionTargets(
            silver_uri=str(self.get_table_path(silver_table, "silver").resolve()),
            gold_uri=str(self.get_table_path(gold_table, "gold").resolve()),
            silver_table=silver_table,
            gold_table=gold_table,
        )

    @asynccontextmanager
    async def merged_write_pair_lock(
        self, silver_table: str, gold_table: str
    ) -> AsyncIterator[None]:
        """Fence cooperating local writers for the physical output table pair.

        This advisory lock does not fence writers that do not participate.
        """
        silver_path = self.get_table_path(silver_table, "silver")
        gold_path = self.get_table_path(gold_table, "gold")
        loop = asyncio.get_running_loop()
        acquired = loop.create_future()
        release = threading.Event()

        def signal_acquired() -> None:
            if not acquired.done():
                acquired.set_result(None)

        def hold_lock() -> None:
            with merged_write_lock(silver_path, gold_path):
                if not release.is_set():
                    loop.call_soon_threadsafe(signal_acquired)
                release.wait()

        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="merged-lock")
        worker = loop.run_in_executor(executor, hold_lock)
        try:
            done, _ = await asyncio.wait(
                (acquired, worker), return_when=asyncio.FIRST_COMPLETED
            )
            if worker in done:
                await worker
                raise RuntimeError("merged write lock exited before acquisition")
            yield
        finally:
            release.set()
            executor.shutdown(wait=False)
            if acquired.done():
                await asyncio.shield(worker)
            else:
                # A cancelled waiter cannot interrupt a blocking OS lock.  The
                # worker releases immediately if it subsequently acquires it.
                def consume_result(future: asyncio.Future[None]) -> None:
                    if not future.cancelled():
                        future.exception()

                worker.add_done_callback(consume_result)

    def get_table_path(
        self,
        table_name: str,
        layer: Literal["silver", "gold"] = "silver",
    ) -> Path:
        """Resolve the full path to a Delta table.

        Delegates to the underlying writer implementation.

        Args:
            table_name: Database table name.
            layer: Storage layer path resolver (``"silver"`` or ``"gold"``).

        Returns:
            Table path.
        """
        if layer == "gold":
            return self.gold.get_table_path(table_name)
        return self.silver.get_table_path(table_name)

    async def read_silver(
        self,
        table_name: str,
        columns: list[str] | None = None,
    ) -> list[
        JsonDict  # Any: record/metadata values are heterogeneous
    ]:
        """Read records from a Silver layer Delta table.

        Args:
            table_name: The name of the table to read (e.g., 'chembl/activity').
            columns: Optional list of columns to select. If None, reads all columns.

        Returns:
            List of dictionaries, where each dictionary represents a record.

        Raises:
            FileNotFoundError: If the table does not exist.
        """
        return list(await self.silver.read_silver(table_name, columns=columns))

    async def write_silver_merged(
        self,
        table_name: str,
        records: list[
            JsonDict  # Any: record/metadata values are heterogeneous
        ],
        primary_keys: list[str] | None = None,
        *,
        schema: DataFrameSchema | None = None,
        completed_at: datetime | None = None,
        run_id: str | None = None,
        sources_used: list[str] | None = None,
        preserve_column_order: bool = False,
        transaction_metadata: MergedTransactionMetadata | None = None,
    ) -> None:
        """Write merged records to Silver layer with mandatory core-schema validation.

        Composite pipelines validate merged Silver outputs against a registered
        core schema in non-strict mode before persisting layer-specific extras.

        Args:
            table_name: The name of the table to write to.
            records: A list of dictionaries representing merged records.
            primary_keys: Optional list of column names for sorting.
            schema: Optional caller-provided validation schema. If omitted, a
                registered composite schema must exist for ``table_name``.
            completed_at: Optional deterministic metadata timestamp for merged sidecars.
            run_id: Optional composite run ID for metadata tracking.
            sources_used: Optional list of source pipelines used in merge.
            preserve_column_order: If True, skip canonical reordering.
        """
        composite_schema = schema or self._COMPOSITE_GOLD_SCHEMAS.get(table_name)
        if composite_schema is None:
            raise ValueError(
                "Composite Silver write requires a registered validation schema: "
                f"table_name={table_name}"
            )
        await cast(
            _SilverMergedWriteProtocol,
            self.silver,
        ).write_silver_merged(
            table_name,
            records,
            primary_keys,
            schema=composite_schema,
            completed_at=completed_at,
            run_id=run_id,
            sources_used=sources_used,
            preserve_column_order=preserve_column_order,
            **(
                {"transaction_metadata": transaction_metadata}
                if transaction_metadata
                else {}
            ),
        )

    async def write_gold_merged(
        self,
        table_name: str,
        records: list[
            JsonDict  # Any: record/metadata values are heterogeneous
        ],
        primary_keys: list[str] | None = None,
        *,
        completed_at: datetime | None = None,
        run_id: str | None = None,
        sources_used: list[str] | None = None,
        preserve_column_order: bool = False,
        schema: DataFrameSchema | None = None,
        transaction_metadata: MergedTransactionMetadata | None = None,
    ) -> GoldWriteReceipt:
        """Write merged records to Gold layer with a required composite schema.

        Used by composite pipelines where the schema is resolved from the
        registered composite Gold contract surface.

        Args:
            table_name: The name of the table to write to.
            records: A list of dictionaries representing merged records.
            primary_keys: Optional list of column names for sorting.
            completed_at: Optional deterministic metadata timestamp for merged sidecars.
            run_id: Optional composite run ID for metadata tracking.
            sources_used: Optional list of source pipelines used in merge.
            preserve_column_order: If True, skip canonical reordering.
            schema: Optional caller-provided Pandera schema. If omitted, a
                registered composite schema must exist for ``table_name``.
        """
        composite_schema = schema or self._COMPOSITE_GOLD_SCHEMAS.get(table_name)
        if composite_schema is None:
            raise ValueError(
                "Composite Gold write requires a registered strict schema: "
                f"table_name={table_name}"
            )

        return await cast(
            _GoldMergedWriteProtocol,
            self.gold,
        ).write_gold_merged(
            table_name,
            records,
            primary_keys,
            schema=composite_schema,
            completed_at=completed_at,
            run_id=run_id,
            sources_used=sources_used,
            preserve_column_order=preserve_column_order,
            **(
                {"transaction_metadata": transaction_metadata}
                if transaction_metadata
                else {}
            ),
        )

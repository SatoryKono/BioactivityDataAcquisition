"""Filtered Data Source wrapper.

Decorates a DataSourcePort with input filtering capability.
Loads filter IDs from external sources (CSV) and passes them to the adapter.
"""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING

from bioetl.application.core.data_source_mixins import _SourceMetadataDelegationMixin
from bioetl.application.core.filtered_data_source_mixins import (
    _FilteredDataSourceFetchMixin,
    _FilteredDataSourceLifecycleMixin,
)
from bioetl.domain.ports import FilterableDataSourcePort
from bioetl.domain.types import JsonDict

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping

    from bioetl.domain.filtering import FilterLoadResult, InputFilterConfig
    from bioetl.domain.ports import (
        DataSourcePort,
        InputFilterPort,
        LoggerPort,
        MetricsPort,
    )

__all__ = ["FilteredDataSource"]


def _digest(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class FilteredResumeState:
    """Verify the ordered prefix before continuing a ChEMBL ID stream.

    Keep only digests after the last checkpoint. The batch writer can confirm
    fewer rows than the adapter has yielded when extraction is interrupted.
    """

    def __init__(self, identity: str, offset: int, expected: str | None) -> None:
        self._identity = identity
        self._offset = offset
        self._prefix = identity
        self._position = 0
        self._digests: dict[int, str] = {}
        self._expected = expected
        if expected is not None:
            self._digests[offset] = expected

    @classmethod
    def restore(cls, identity: str, offset: int, saved: object) -> FilteredResumeState:
        """Validate checkpoint ownership before creating the per-run state."""
        if offset < 0:
            raise ValueError("Filtered checkpoint position must be non-negative")
        expected = None
        if offset:
            if (
                not isinstance(saved, dict)
                or saved.get("input_sha256") != identity
                or saved.get("confirmed") != offset
                or not isinstance(saved.get("prefix_sha256"), str)
            ):
                raise ValueError(
                    "Missing or incompatible filtered ID checkpoint. "
                    "Manual offsets cannot resume a filtered ID stream."
                )
            expected = saved["prefix_sha256"]
        return cls(identity, offset, expected)

    def checkpoint(self, confirmed: int) -> JsonDict:
        """Bind exactly the Bronze watermark, even during a failed replay."""
        prefix = self._digests[confirmed] if confirmed else self._identity
        self._digests = {
            n: value for n, value in self._digests.items() if n >= confirmed
        }
        return {
            "input_sha256": self._identity,
            "confirmed": confirmed,
            "prefix_sha256": prefix,
        }

    async def replay(
        self, records: AsyncIterator[JsonDict], offset: int
    ) -> AsyncIterator[JsonDict]:
        """Skip only verified output rows, preserving the adapter's total limit."""
        if offset != self._offset or self._position:
            raise ValueError("Filtered checkpoint does not match this extraction")
        async for record in records:
            self._prefix = _digest((self._prefix, record))
            self._position += 1
            if self._position <= self._offset:
                if self._position == self._offset and self._prefix != self._expected:
                    raise ValueError("Filtered checkpoint prefix changed during replay")
                continue
            self._digests[self._position] = self._prefix
            yield record
        if self._position < self._offset:
            raise ValueError("Filtered checkpoint prefix is shorter than expected")


class FilteredDataSource(
    _FilteredDataSourceFetchMixin,
    _FilteredDataSourceLifecycleMixin,
    _SourceMetadataDelegationMixin,
):
    """Wraps a DataSourcePort to add CSV-based filtering.
    Decorator pattern: loads filter IDs from CSV, calls fetch_filtered() on
    adapters that support it, delegates all other operations to wrapped adapter.
    Multi-column filtering uses hybrid approach (server + client-side filtering).
    """

    def __init__(
        self,
        data_source: DataSourcePort,
        filter_reader: InputFilterPort | None,
        filter_config: InputFilterConfig,
        metrics: MetricsPort | None = None,
        pipeline_name: str = "unknown",
        logger: LoggerPort | None = None,
    ) -> None:
        """Initialize filtered data source wrapper."""
        self._data_source = data_source
        self._filter_reader = filter_reader
        self._filter_config = filter_config
        self._metrics = metrics
        self._pipeline_name = pipeline_name
        self._logger = logger
        self._filter_cursor: FilteredResumeState | None = None
        self._filter_ids: list[str] | None = None
        self._filter_result: FilterLoadResult | None = None
        self._multi_filter_ids: Mapping[str, list[str]] | None = None
        self._valid_combinations: frozenset[tuple[str, ...]] | None = None
        self._filter_fields: tuple[str, ...] | None = None
        self._fallback_mapping: dict[str, str] | None = None

    @property
    def provider_name(self) -> str:
        """Provider name from the wrapped data source."""
        provider_name: str = self._data_source.provider_name
        return provider_name

    @property
    def filter_result(self) -> FilterLoadResult | None:
        """Access to filter load result with duplicate statistics."""
        return self._filter_result

    def prepare_filter_resume(
        self,
        *,
        offset: int,
        saved: object,
        limit: int | None,
        query: str | None,
    ) -> FilteredResumeState | None:
        """Fingerprint effective input order and filter options without storing IDs."""
        self._filter_cursor = None
        config = self._filter_config
        if not (
            config.enabled
            and self._filter_ids
            and self._data_source.provider_name == "chembl"
        ):
            return None
        identity = _digest(
            (
                "chembl-single-id-v1",
                self._filter_ids,
                config.filter_field,
                config.column_name,
                config.source_path,
                config.batch_size,
                config.fallback_column,
                self._fallback_mapping,
                limit,
                query,
            )
        )
        self._filter_cursor = FilteredResumeState.restore(identity, offset, saved)
        return self._filter_cursor

    def _ensure_filterable_adapter(self, mode: str) -> None:
        """Check that adapter implements FilterableDataSourcePort."""
        if not isinstance(self._data_source, FilterableDataSourcePort):
            raise TypeError(
                f"Adapter {self._data_source.provider_name} does not implement "
                f"FilterableDataSourcePort. {mode} requires an adapter with "
                "fetch_filtered() method."
            )

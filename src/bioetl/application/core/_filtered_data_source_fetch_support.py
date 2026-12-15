"""Fetch strategy helpers for FilteredDataSource."""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING, Protocol, cast

from bioetl.application.core._target_data_source_fetch_support import (
    yield_plain_wrapped_fetch_records as _yield_plain_wrapped_fetch_records,
)
from bioetl.domain.types import JsonDict

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping

    from bioetl.domain.filtering import InputFilterConfig
    from bioetl.domain.ports import DataSourcePort, FilterableDataSourcePort


def _digest(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class FilteredResumeCursor:
    """Verify the ordered prefix before continuing a ChEMBL ID stream.

    Keep only digests after the last checkpoint. The batch writer can confirm
    fewer rows than the adapter has yielded when extraction is interrupted.
    """

    def __init__(self, identity: str, offset: int, saved: object) -> None:
        if offset < 0:
            raise ValueError("Filtered checkpoint position must be non-negative")
        self._identity = identity
        self._offset = offset
        self._prefix = identity
        self._position = 0
        self._digests: dict[int, str] = {}
        self._expected: str | None = None
        if offset:
            if (
                not isinstance(saved, dict)
                or saved.get("input_sha256") != identity
                or saved.get("confirmed") != offset
                or not isinstance(saved.get("prefix_sha256"), str)
            ):
                raise ValueError("Missing or incompatible filtered ID checkpoint")
            self._expected = saved["prefix_sha256"]
            self._digests[offset] = self._expected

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


class _FilteredFetchState(Protocol):
    """Structural contract for FilteredDataSource fetch helpers."""

    _filter_cursor: FilteredResumeCursor | None
    _data_source: DataSourcePort
    _filter_config: InputFilterConfig
    _filter_ids: list[str] | None
    _multi_filter_ids: Mapping[str, list[str]] | None
    _valid_combinations: frozenset[tuple[str, ...]] | None
    _filter_fields: tuple[str, ...] | None
    _fallback_mapping: dict[str, str] | None

    def _ensure_filterable_adapter(self, mode: str) -> None:
        """Check adapter supports the requested filtering mode."""
        ...


def prepare_filter_cursor(
    state: _FilteredFetchState,
    *,
    offset: int,
    saved: object,
    limit: int | None,
    query: str | None,
) -> FilteredResumeCursor | None:
    """Fingerprint effective input order and filter options without storing IDs."""
    config = state._filter_config
    if not (
        config.enabled
        and state._filter_ids
        and state._data_source.provider_name == "chembl"
    ):
        return None
    identity = _digest(
        (
            "chembl-single-id-v1",
            state._filter_ids,
            config.filter_field,
            config.column_name,
            config.source_path,
            config.batch_size,
            config.fallback_column,
            state._fallback_mapping,
            limit,
            query,
        )
    )
    return FilteredResumeCursor(identity, offset, saved)


def matches_valid_combination(
    state: _FilteredFetchState,
    record: JsonDict,  # Any: filter record values vary (str|int|float|list)
) -> bool:  # Any: filter record values vary (str|int|float|list)
    """Check whether a record matches one of the valid multi-column filters."""
    if not state._valid_combinations or not state._filter_fields:
        return True
    record_values = tuple(str(record.get(field, "")) for field in state._filter_fields)
    return record_values in state._valid_combinations


async def fetch_multi_column(
    state: _FilteredFetchState,
    entity_type: str,
    limit: int | None,
) -> AsyncIterator[
    JsonDict  # Any: filter record values vary (str|int|float|list)
]:  # Any: filter record values vary (str|int|float|list)
    """Fetch records using multi-column server-side filtering plus local validation."""
    state._ensure_filterable_adapter("Multi-column filtering")
    adapter = cast("FilterableDataSourcePort", state._data_source)
    if state._multi_filter_ids is None:
        raise ValueError("multi_filter_ids must be loaded before multi-column fetch.")
    fetched_count = 0
    async for record in adapter.fetch_multi_filtered(
        entity_type=entity_type,
        filters=dict(state._multi_filter_ids),
        limit=None,
    ):
        if matches_valid_combination(state, record):
            yield record
            fetched_count += 1
            if limit and fetched_count >= limit:
                return


async def fetch_single_column(
    state: _FilteredFetchState,
    entity_type: str,
    limit: int | None,
) -> AsyncIterator[
    JsonDict  # Any: filter record values vary (str|int|float|list)
]:  # Any: filter record values vary (str|int|float|list)
    """Fetch records using a single configured filter column."""
    state._ensure_filterable_adapter("Filtering")
    adapter = cast("FilterableDataSourcePort", state._data_source)
    config_filter_field = state._filter_config.filter_field
    if config_filter_field is None:
        raise ValueError(
            "filter_field must be specified in InputFilterConfig "
            "when filtering is enabled."
        )
    if state._filter_ids is None:
        raise ValueError("filter_ids must be loaded before single-column fetch.")
    if state._fallback_mapping:
        async for record in adapter.fetch_filtered_with_fallback(
            entity_type=entity_type,
            filter_ids=state._filter_ids,
            filter_field=config_filter_field,
            fallback_mapping=state._fallback_mapping,
            limit=limit,
        ):
            yield record
        return
    async for record in adapter.fetch_filtered(
        entity_type=entity_type,
        filter_ids=state._filter_ids,
        filter_field=config_filter_field,
        limit=limit,
    ):
        yield record


def fetch_without_internal_filters(
    state: _FilteredFetchState,
    entity_type: str,
    limit: int | None,
    query: str | None,
    offset: int | None,
) -> AsyncIterator[
    JsonDict  # Any: filter record values vary (str|int|float|list)
]:  # Any: filter record values vary (str|int|float|list)
    """Delegate unfiltered fetches to the wrapped adapter unchanged."""
    return _yield_plain_wrapped_fetch_records(
        state._data_source,
        entity_type=entity_type,
        limit=limit,
        query=query,
        offset=offset,
    )


def _single_column_stream(
    state: _FilteredFetchState,
    entity_type: str,
    limit: int | None,
    offset: int | None,
) -> AsyncIterator[JsonDict]:
    """Apply a cursor only to its original single-column stream."""
    records = fetch_single_column(state, entity_type, limit)
    if state._filter_cursor is not None:
        return state._filter_cursor.replay(records, offset or 0)
    if offset and state._data_source.provider_name == "chembl":
        raise ValueError("A filtered ID offset requires a verified checkpoint")
    return records


def fetch_records(
    state: _FilteredFetchState,
    entity_type: str,
    limit: int | None = None,
    query: str | None = None,
    filter_ids: list[str] | None = None,
    filter_field: str | None = None,
    offset: int | None = None,
) -> AsyncIterator[
    JsonDict  # Any: filter record values vary (str|int|float|list)
]:  # Any: filter record values vary (str|int|float|list)
    """Select the fetch strategy based on loaded filter state."""
    if filter_ids is not None or filter_field is not None:
        raise ValueError(
            "filter_ids and filter_field must not be passed to "
            "FilteredDataSource.fetch; filtering is driven by preloaded "
            "InputFilterConfig state."
        )
    enabled = state._filter_config.enabled
    if enabled and state._multi_filter_ids:
        return fetch_multi_column(state, entity_type, limit)
    if enabled and state._filter_ids:
        return _single_column_stream(state, entity_type, limit, offset)
    return fetch_without_internal_filters(
        state,
        entity_type,
        limit,
        query,
        offset,
    )

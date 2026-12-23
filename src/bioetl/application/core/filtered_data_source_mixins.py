"""Shared mixins for FilteredDataSource behavior."""

from __future__ import annotations

from abc import ABC
from typing import TYPE_CHECKING, ClassVar, Self

from bioetl.application.core import (
    _filtered_data_source_fetch_support as fetch_support,
)
from bioetl.application.core import _filtered_data_source_support as lifecycle_support
from bioetl.application.core.data_source_mixins import (
    _WrappedAdapterHealthDelegationMixin,
)
from bioetl.domain.types import JsonDict

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from bioetl.application.core._filtered_data_source_support import (
        _FilteredDataSourceState as _FilteredDataSourceStateBase,
    )

    _ColumnFetch = Callable[
        ["_FilteredDataSourceStateMixin", str, int | None], AsyncIterator[JsonDict]
    ]
else:

    class _FilteredDataSourceStateBase:
        """Runtime placeholder for the type-checking-only state protocol."""


class _FilteredDataSourceStateMixin(_FilteredDataSourceStateBase, ABC):
    """Attribute contract shared by FilteredDataSource mixins."""

    def _ensure_filterable_adapter(self, mode: str) -> None:
        """Check adapter supports filtering mode."""
        raise NotImplementedError


class _FilteredDataSourceLifecycleMixin(_FilteredDataSourceStateMixin, ABC):
    """Lifecycle and filter-loading behavior for FilteredDataSource."""

    async def __aenter__(self) -> Self:
        """Enter async context and preload filters when enabled."""
        await lifecycle_support.enter_filtered_data_source(self)
        return self


class _FilteredDataSourceFetchMixin(
    _FilteredDataSourceStateMixin,
    _WrappedAdapterHealthDelegationMixin,
    ABC,
):
    """Fetch and filtering behavior for FilteredDataSource."""

    _matches_valid_combination: ClassVar[
        Callable[[_FilteredDataSourceStateMixin, JsonDict], bool]
    ] = fetch_support.matches_valid_combination
    _fetch_multi_column: ClassVar[_ColumnFetch] = fetch_support.fetch_multi_column
    _fetch_single_column: ClassVar[_ColumnFetch] = fetch_support.fetch_single_column
    _fetch_without_internal_filters: ClassVar[
        Callable[
            [_FilteredDataSourceStateMixin, str, int | None, str | None, int | None],
            AsyncIterator[JsonDict],
        ]
    ] = fetch_support.fetch_without_internal_filters

    def fetch(
        self,
        entity_type: str,
        limit: int | None = None,
        query: str | None = None,
        filter_ids: list[str] | None = None,
        filter_field: str | None = None,
        offset: int | None = None,
    ) -> AsyncIterator[
        JsonDict  # Any: filter record values vary (str|int|float|list)
    ]:  # Any: filter record values vary (str|int|float|list)
        """Fetch records with optional filtering from internal config.
        Args:
            entity_type: Entity type string passed through to the underlying adapter.
            limit: Maximum number of records to fetch, or None for all.
            query: Optional query string passed through to the adapter.
            filter_ids: Must be omitted; filtering uses preloaded filter_ids.
            filter_field: Must be omitted; filtering uses preloaded filter_field.
            offset: Optional pagination offset passed through to the adapter.
        """
        return fetch_support.fetch_records(
            self,
            entity_type,
            limit=limit,
            query=query,
            filter_ids=filter_ids,
            filter_field=filter_field,
            offset=offset,
        )

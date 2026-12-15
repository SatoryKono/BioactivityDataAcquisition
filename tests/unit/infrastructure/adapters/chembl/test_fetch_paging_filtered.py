# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# pyright: reportUndefinedVariable=false
# pyright: reportPossiblyUnboundVariable=false
# pyright: reportTypedDictNotRequiredAccess=false
# pyright: reportOptionalSubscript=false
# pyright: reportOptionalOperand=false
# pyright: reportOptionalCall=false
# pyright: reportOptionalIterable=false
# pyright: reportIncompatibleMethodOverride=false
# pyright: reportIncompatibleVariableOverride=false
# pyright: reportUninitializedInstanceVariable=false
# pyright: reportReturnType=false
# pyright: reportInvalidCast=false
# pyright: reportAssignmentType=false
# pyright: reportImplicitAbstractClass=false
# pyright: reportFunctionMemberAccess=false
# pyright: reportConstantRedefinition=false
# pyright: reportInvalidTypeForm=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from tests.async_utils import collect_async_iterator

from bioetl.domain.resilience import AdapterConfig
from bioetl.domain.types import CircuitBreakerState
from bioetl.infrastructure.adapters.chembl import ChemblAdapter
from bioetl.infrastructure.adapters.chembl._fetch_paging_filtered import (
    _ChemblFetchPagingFilteredMixin,
)


pytestmark = pytest.mark.unit


class _PagingFilteredAdapter(_ChemblFetchPagingFilteredMixin):
    CHEMBL_ADAPTER_ERRORS = (RuntimeError,)

    def __init__(self) -> None:
        self._logger = MagicMock()
        self._adapter_metrics = MagicMock()
        self._mapper = SimpleNamespace(
            get_resource_url=lambda entity_type: f"https://example.test/{entity_type}"
        )
        self._page_size = 2
        self.fetch_calls: list[dict[str, object]] = []
        self.page_responses: list[tuple[list[dict[str, object]], bool]] = []

    def _build_params(self, offset: int, entity_type: str) -> dict[str, object]:
        return {"offset": offset, "limit": self._page_size, "entity_type": entity_type}

    def _build_filter_params(
        self,
        entity_type: str,
        filter_field: str,
        id_batch: list[str],
    ) -> dict[str, str]:
        del entity_type
        return {f"{filter_field}__in": ",".join(id_batch)}

    def _get_api_pk_field(self, entity_type: str) -> str:
        del entity_type
        return "chembl_id"

    def _get_api_dedup_fields(self, entity_type: str) -> tuple[str, ...]:
        del entity_type
        return ("chembl_id",)

    def _normalize_filter_field(self, entity_type: str, filter_field: str) -> str:
        del entity_type
        return filter_field

    def _compute_composite_key(
        self,
        record: dict[str, object],
        composite_fields: tuple[str, ...],
    ) -> str:
        return "|".join(str(record.get(field, "")) for field in composite_fields)

    async def _fetch_page(
        self,
        url: str,
        params: dict[str, object],
        entity_type: str,
    ) -> tuple[list[dict[str, object]], bool]:
        self.fetch_calls.append(
            {"url": url, "params": params.copy(), "entity_type": entity_type}
        )
        return self.page_responses.pop(0)


def test_yield_deduplicated_filters_duplicate_records() -> None:
    adapter = _PagingFilteredAdapter()
    records = list(
        adapter._yield_deduplicated(
            [{"chembl_id": "1"}, {"chembl_id": "1"}, {"chembl_id": "2"}],
            seen_ids=set(),
            pk_field="chembl_id",
            entity_type="activity",
            filter_field="molecule",
        )
    )

    assert records == [{"chembl_id": "1"}, {"chembl_id": "2"}]


@pytest.mark.asyncio
async def test_fetch_with_filter_skips_explicit_pagination_for_small_pk_batches() -> (
    None
):
    adapter = _PagingFilteredAdapter()
    adapter.page_responses = [([{"chembl_id": "1"}], False)]

    rows = await collect_async_iterator(
        adapter._fetch_with_filter(
            entity_type="activity",
            id_batch=["CHEMBL1"],
            filter_field="chembl_id",
            limit=None,
        )
    )

    assert rows == [{"chembl_id": "1"}]
    assert adapter.fetch_calls[0]["params"] == {
        "entity_type": "activity",
        "chembl_id__in": "CHEMBL1",
    }


@pytest.mark.asyncio
async def test_fetch_with_filter_continues_when_more_pages_are_available() -> None:
    adapter = _PagingFilteredAdapter()
    adapter.page_responses = [([{"chembl_id": "1"}], True)]

    async def _paginate(*args, **kwargs):
        del args, kwargs
        yield {"chembl_id": "2"}

    adapter._paginate_filter_results = _paginate  # type: ignore[method-assign]

    rows = await collect_async_iterator(
        adapter._fetch_with_filter(
            entity_type="activity",
            id_batch=["CHEMBL1", "CHEMBL2"],
            filter_field="molecule",
            limit=None,
        )
    )

    assert rows == [{"chembl_id": "1"}, {"chembl_id": "2"}]


@pytest.mark.asyncio
async def test_paginate_filter_results_yields_records_until_last_page() -> None:
    adapter = _PagingFilteredAdapter()
    adapter.page_responses = [
        ([{"chembl_id": "1"}], True),
        ([{"chembl_id": "2"}], False),
    ]

    rows = await collect_async_iterator(
        adapter._paginate_filter_results(
            "https://example.test/activity",
            ["CHEMBL1"],
            "molecule",
            "activity",
            "chembl_id",
            set(),
            0,
            None,
        )
    )

    assert rows == [{"chembl_id": "1"}, {"chembl_id": "2"}]
    assert [call["params"]["offset"] for call in adapter.fetch_calls] == [0, 1]


@pytest.mark.asyncio
async def test_paginate_filter_results_stops_when_offset_reaches_limit() -> None:
    adapter = _PagingFilteredAdapter()

    rows = await collect_async_iterator(
        adapter._paginate_filter_results(
            "https://example.test/activity",
            ["CHEMBL1"],
            "molecule",
            "activity",
            "chembl_id",
            set(),
            2,
            2,
        )
    )

    assert rows == []
    assert adapter.fetch_calls == []


@pytest.mark.asyncio
async def test_paginate_filter_results_logs_and_propagates_adapter_error() -> None:
    adapter = _PagingFilteredAdapter()

    async def _boom(*args, **kwargs):
        del args, kwargs
        raise RuntimeError("stop")

    adapter._fetch_page = _boom  # type: ignore[method-assign]

    with pytest.raises(RuntimeError, match="stop"):
        await collect_async_iterator(
            adapter._paginate_filter_results(
                "https://example.test/activity",
                ["CHEMBL1"],
                "molecule",
                "activity",
                "chembl_id",
                set(),
                0,
                None,
            )
        )
    adapter._logger.warning.assert_called_once_with(
        "chembl_pagination_interrupted",
        entity_type="activity",
        offset=0,
        records_yielded=0,
    )


@pytest.mark.asyncio
async def test_fetch_with_filter_returns_early_when_first_page_is_empty() -> None:
    adapter = _PagingFilteredAdapter()
    adapter.page_responses = [([], False)]

    rows = await collect_async_iterator(
        adapter._fetch_with_filter(
            entity_type="activity",
            id_batch=["CHEMBL1"],
            filter_field="molecule",
            limit=None,
        )
    )

    assert rows == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("offset", "limit", "expected", "pages"),
    [
        (None, 2, [1, 3], 2),
        (1, 2, [3], 2),
        (2, 3, [5], 3),
        (2, None, [5, 6], 4),
        (2, 2, [], 0),
        (3, 2, [], 0),
        (0, 0, [], 0),
    ],
)
async def test_filtered_resume_counts_unique_rows_across_pages_and_batches(
    offset: int | None, limit: int | None, expected: list[int], pages: int
) -> None:
    """IDs 2 and 4 are absent. IDs 1 and 3 repeat within and across batches."""
    client = MagicMock()
    client.circuit_breaker.get_state.return_value = CircuitBreakerState.CLOSED
    client.circuit_breaker.get_failure_count.return_value = 0
    client.get = AsyncMock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "target_components": [{"component_id": key} for key in keys],
                    "page_meta": {"next": next_page},
                },
            )
            for keys, next_page in [
                ([1, 1], "/next"),
                ([3], None),
                ([3, 5], None),
                ([6], None),
            ]
        ]
    )
    adapter = ChemblAdapter(
        http_client=client,
        logger=MagicMock(),
        adapter_config=AdapterConfig(batch_size=3),
    )
    ids = ["1", "2", "3", "3", "4", "5", "6"]
    if offset is None:
        stream = adapter.fetch_filtered("target_component", ids, "component_id", limit)
    else:
        stream = adapter.fetch(
            "target_component",
            filter_ids=ids,
            filter_field="component_id",
            limit=limit,
            offset=offset,
        )

    assert await collect_async_iterator(stream) == [
        {"component_id": key} for key in expected
    ]
    requests = [call.kwargs["params"] for call in client.get.await_args_list]
    assert [(p["component_id__in"], p.get("offset", 0)) for p in requests] == [
        ("1,2,3", 0),
        ("1,2,3", 2),
        ("3,4,5", 0),
        ("6", 0),
    ][:pages]


@pytest.mark.asyncio
async def test_filtered_resume_validates_inputs_before_sending() -> None:
    client = MagicMock()
    client.get = AsyncMock()
    adapter = ChemblAdapter(http_client=client, logger=MagicMock())

    with pytest.raises(ValueError, match="offset"):
        await collect_async_iterator(
            adapter.fetch(
                "target_component",
                filter_ids=["1"],
                filter_field="component_id",
                offset=-1,
            )
        )
    assert (
        await collect_async_iterator(
            adapter.fetch(
                "target_component", filter_ids=[], filter_field="component_id"
            )
        )
        == []
    )
    client.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_unfiltered_fetch_keeps_page_offset_and_count_limit() -> None:
    client = MagicMock()
    client.circuit_breaker.get_state.return_value = CircuitBreakerState.CLOSED
    client.circuit_breaker.get_failure_count.return_value = 0
    client.get = AsyncMock(
        return_value=httpx.Response(
            200, json={"target_components": [{"component_id": 9}]}
        )
    )
    adapter = ChemblAdapter(http_client=client, logger=MagicMock())

    rows = await collect_async_iterator(
        adapter.fetch("target_component", offset=8, limit=1)
    )

    assert rows == [{"component_id": 9}]
    client.get.assert_awaited_once()
    params = client.get.await_args.kwargs["params"]
    assert (params["offset"], params["limit"]) == (8, 1)
    assert "component_id__in" not in params

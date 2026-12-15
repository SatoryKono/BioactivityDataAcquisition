"""Unit tests for subcellular_fraction_support (#7787)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from bioetl.domain.types import JsonDict

import pytest

from bioetl.application.core.subcellular_fraction_support import (
    extract_unique_fraction_records,
    normalize_fraction,
)

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_extract_unique_fraction_records_consumes_full_stream_with_limit() -> (
    None
):
    """limit caps unique fractions but still aggregates counts from later assays."""

    async def _assays() -> AsyncIterator[JsonDict]:
        yield {
            "assay_chembl_id": "A1",
            "assay_subcellular_fraction": "cytosol",
        }
        yield {
            "assay_chembl_id": "A2",
            "assay_subcellular_fraction": "nucleus",
        }
        # Same fraction as first — must update assay_count even after limit==1.
        yield {
            "assay_chembl_id": "A3",
            "assay_subcellular_fraction": "cytosol",
        }
        # New fraction after limit — must be ignored as a *new* unique, stream continues.
        yield {
            "assay_chembl_id": "A4",
            "assay_subcellular_fraction": "membrane",
        }

    seen: set[str] = set()
    records = [
        record
        async for record in extract_unique_fraction_records(
            _assays(),
            limit=1,
            seen_fractions=seen,
        )
    ]

    assert len(records) == 1
    assert records[0]["subcellular_fraction"].lower() == "cytosol"
    assert records[0]["assay_count"] == 2
    assert records[0]["example_assay_id"] == "A1"
    assert "cytosol" in seen or any(k == "cytosol" for k in seen)


@pytest.mark.asyncio
async def test_extract_unique_fraction_records_can_stop_after_limit() -> None:
    """Bounded runs may stop upstream once the unique-fraction quota is filled."""

    emitted = 0

    async def _assays() -> AsyncIterator[JsonDict]:
        nonlocal emitted
        for assay_id, fraction in (
            ("A1", "cytosol"),
            ("A2", "nucleus"),
            ("A3", "cytosol"),
            ("A4", "membrane"),
        ):
            emitted += 1
            yield {
                "assay_chembl_id": assay_id,
                "assay_subcellular_fraction": fraction,
            }

    seen: set[str] = set()
    records = [
        record
        async for record in extract_unique_fraction_records(
            _assays(),
            limit=1,
            seen_fractions=seen,
            continue_after_limit=False,
        )
    ]

    assert len(records) == 1
    assert records[0]["subcellular_fraction"].lower() == "cytosol"
    assert records[0]["assay_count"] == 1
    assert emitted == 1


@pytest.mark.asyncio
async def test_cancelled_scan_does_not_publish_partial_keys() -> None:
    seen = {"stale"}

    async def assays() -> AsyncIterator[JsonDict]:
        yield {"assay_subcellular_fraction": "cytosol"}
        assert not seen
        raise asyncio.CancelledError

    stream = extract_unique_fraction_records(assays(), limit=None, seen_fractions=seen)
    with pytest.raises(asyncio.CancelledError):
        await anext(stream)
    assert not seen


def test_normalize_fraction_accepts_object_and_returns_str_or_none() -> None:
    assert normalize_fraction(None) is None
    assert normalize_fraction(123) is None or isinstance(normalize_fraction(123), str)

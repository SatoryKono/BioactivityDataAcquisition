"""Private support helpers for CachedBronzeDataSource."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from bioetl.domain.exceptions import CachedBronzeEmptyError
from bioetl.domain.ports import LoggerPort
from bioetl.domain.types import JsonDict


class BronzeBatchReader(Protocol):
    """Minimal reader surface required by CachedBronzeDataSource helpers."""

    base_path: Path
    _flat_structure: bool

    async def list_batches(
        self,
        provider: str,
        entity: str,
        date: datetime | None = None,
    ) -> list[str]:
        """Return available Bronze batch paths for the requested scope."""
        ...

    def read_bronze(
        self,
        path: str,
    ) -> AsyncIterator[JsonDict]:
        """Stream Bronze records from one persisted batch path."""
        ...


def parse_bronze_date(date_str: str | None) -> datetime | None:
    """Parse YYYY-MM-DD bronze date to a UTC-aware datetime."""
    if date_str is None:
        return None
    return datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=UTC)


async def list_sorted_batches(
    reader: BronzeBatchReader,
    *,
    provider: str,
    entity_type: str,
    bronze_date: str | None,
) -> list[str]:
    """Return batch paths in deterministic sorted order."""
    if getattr(reader, "_flat_structure", False):
        batches = await reader.list_batches(
            provider="",
            entity="",
            date=parse_bronze_date(bronze_date),
        )
    else:
        batches = await reader.list_batches(
            provider=provider,
            entity=entity_type,
            date=parse_bronze_date(bronze_date),
        )
    return sorted(batches)


# Derived ChEMBL relations keep target_id, unlike raw API responses.
_BRONZE_ID_FIELDS = {
    ("uniprot", "protein", "accession"): "primaryAccession",
    ("chembl", "cell_line", "cell_id"): "cell_chembl_id",
    ("chembl", "tissue", "tissue_id"): "tissue_chembl_id",
    ("chembl", "target", "target_id"): "target_chembl_id",
    ("chembl", "assay", "assay_id"): "assay_chembl_id",
    ("chembl", "molecule", "molecule_id"): "molecule_chembl_id",
    ("chembl", "publication", "publication_id"): "document_chembl_id",
}


def resolve_cached_filter(
    provider: str,
    entity: str,
    field: str | None,
    ids: list[str] | tuple[str, ...] | None,
    query: str | None,
    offset: int | None,
) -> tuple[str, frozenset[str]] | None:
    """Translate only documented API-to-Bronze field names."""
    if ids is None:
        return None
    if not field or not all(ids) or query or offset:
        raise ValueError("Cached IDs require a field and cannot use query or offset")
    raw_field = _BRONZE_ID_FIELDS.get((provider, entity, field), field)
    return raw_field, frozenset(ids)


def matches_cached_filter(
    record: JsonDict, selection: tuple[str, frozenset[str]]
) -> bool:
    """Compare scalar IDs without normalizing case or removing leading zeros."""
    field, ids = selection
    value = record.get(field)
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(f"Missing or non-scalar cached Bronze ID field: {field}")
    return str(value) in ids


def resolve_bronze_path(
    reader: BronzeBatchReader,
    *,
    provider: str,
    entity_type: str,
) -> str:
    """Resolve effective bronze directory path for empty-cache errors."""
    bronze_path = str(reader.base_path)
    if getattr(reader, "_flat_structure", False):
        return bronze_path
    return str(Path(bronze_path) / provider / entity_type)


def raise_if_empty_batches(
    batches: list[str],
    *,
    reader: BronzeBatchReader,
    provider: str,
    entity_type: str,
    bronze_date: str | None,
) -> None:
    """Raise CachedBronzeEmptyError when no batch files are available."""
    if batches:
        return
    raise CachedBronzeEmptyError(
        provider=provider,
        entity_type=entity_type,
        bronze_path=resolve_bronze_path(
            reader,
            provider=provider,
            entity_type=entity_type,
        ),
        date_filter=bronze_date,
    )


async def iter_batch_records(
    reader: BronzeBatchReader,
    logger: LoggerPort,
    batches: list[str],
) -> AsyncIterator[JsonDict]:
    """Iterate records from sorted batch paths."""
    for batch_path in batches:
        logger.debug("cached_bronze_reading_batch", batch_path=batch_path)
        records = reader.read_bronze(batch_path)
        try:
            async for record in records:
                yield record
        finally:
            aclose = getattr(records, "aclose", None)
            if callable(aclose):
                from collections.abc import Awaitable, Callable
                from typing import cast

                aclose_fn = cast(Callable[[], Awaitable[object]], aclose)
                await aclose_fn()


async def fetch_cached_bronze_records(
    reader: BronzeBatchReader,
    logger: LoggerPort,
    batches: list[str],
    *,
    bronze_date: str | None,
    limit: int | None,
    selection: tuple[str, frozenset[str]] | None = None,
) -> AsyncIterator[JsonDict]:
    """Yield cached Bronze records with start/limit/complete logging."""
    logger.info(
        "cached_bronze_fetch_start",
        batch_count=len(batches),
        date_filter=bronze_date,
        limit=limit,
    )
    if limit is not None and limit <= 0:
        logger.info("cached_bronze_fetch_limit_reached", records_yielded=0, limit=limit)
        return
    count = 0
    async for record in iter_batch_records(reader, logger, batches):
        if selection is not None and not matches_cached_filter(record, selection):
            continue
        yield record
        count += 1
        if limit is not None and count >= limit:
            logger.info(
                "cached_bronze_fetch_limit_reached",
                records_yielded=count,
                limit=limit,
            )
            return
    logger.info(
        "cached_bronze_fetch_complete",
        records_yielded=count,
        batches_processed=len(batches),
    )


async def count_batch_records(
    reader: BronzeBatchReader,
    logger: LoggerPort,
    batches: list[str],
) -> int:
    """Count records across all cached bronze batches."""
    total = 0
    logger.info(
        "Estimating total records in Bronze cache...",
        batch_count=len(batches),
    )
    for batch_path in batches:
        records = reader.read_bronze(batch_path)
        try:
            async for _ in records:
                total += 1
        finally:
            aclose = getattr(records, "aclose", None)
            if callable(aclose):
                from collections.abc import Awaitable, Callable
                from typing import cast

                aclose_fn = cast(Callable[[], Awaitable[object]], aclose)
                await aclose_fn()
    logger.info("Total records estimated", total=total)
    return total

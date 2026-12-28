"""Synthetic cached dependency streams, including date-scoped replay."""

from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest

from bioetl.domain.filtering import InputFilterConfig
from bioetl.infrastructure.adapters.cached_bronze_data_source import (
    CachedBronzeDataSource,
)

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]


def _source(
    batches: Mapping[str, Sequence[Mapping[str, object]]],
    provider: str = "chembl",
    entity: str = "target_protein_classification",
    *,
    filter_config: InputFilterConfig | None = None,
    logger: MagicMock | None = None,
) -> CachedBronzeDataSource:
    reader = MagicMock()
    reader._flat_structure = True

    async def list_batches(
        provider: str, entity: str, date: datetime | None
    ) -> list[str]:
        assert date == datetime(2026, 1, 2, tzinfo=UTC)
        return sorted(batches, reverse=True)

    async def read_bronze(path: str) -> AsyncIterator[Mapping[str, object]]:
        for row in batches[path]:
            yield row

    reader.list_batches = list_batches
    reader.read_bronze = read_bronze
    return CachedBronzeDataSource(
        bronze_reader=reader,
        provider=provider,
        entity_type=entity,
        logger=logger or MagicMock(),
        bronze_date="2026-01-02",
        filter_config=filter_config,
    )


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("split", [1, 3, 5])
async def test_relations_across_batches(reverse: bool, split: int) -> None:
    rows: list[dict[str, object]] = [
        {"target_id": "A", "component_id": 7, "leaf": 1},
        {"target_id": "A", "component_id": 7, "leaf": 2},
        {"target_id": "X", "component_id": 7, "leaf": 3},
        {"target_id": "A", "component_id": 7, "leaf": 1},
        {"target_id": "B", "component_id": 8, "leaf": 5},
    ]
    if reverse:
        rows.reverse()
    source = _source({"a": rows[:split], "b": rows[split:]})
    expected = [row.copy() for row in rows if row["target_id"] in {"A", "B"}]
    for limit in (None, 2):
        stream = source.fetch(
            "target_protein_classification",
            filter_ids=["B", "A", "A"],
            filter_field="target_id",
            limit=limit,
        )
        actual = [row async for row in stream]
        assert actual == expected[:limit]


async def test_component_empty_absent_and_numeric_ids() -> None:
    rows: list[dict[str, object]] = [
        {"component_id": 9},
        {"component_id": 1},
        {"component_id": "01"},
        {"component_id": 1},
    ]
    source = _source({"a": rows}, entity="target_component")
    assert [r async for r in source.fetch("target_component", filter_ids=[])] == []
    assert [r async for r in source.fetch("target_component")] == rows
    assert [
        r
        async for r in source.fetch(
            "target_component", filter_ids=["1"], filter_field="component_id"
        )
    ] == [rows[1], rows[3]]
    assert [r async for r in source.fetch("target_component", limit=0)] == []


async def test_mapping_status_is_selected_upstream_of_protein() -> None:
    mappings: list[dict[str, object]] = [
        {"target_id": "A", "mapping_status": "found", "uniprot_accession": "P1"},
        {"target_id": "B", "mapping_status": "multiple", "uniprot_accession": "P2"},
        {"target_id": "C", "mapping_status": "not_found", "uniprot_accession": None},
        {"target_id": "X", "mapping_status": "found", "uniprot_accession": "P3"},
    ]
    mapping = _source({"a": mappings}, "uniprot", "idmapping")
    selected = [
        r
        async for r in mapping.fetch(
            "idmapping", filter_ids=["A", "B", "C"], filter_field="target_id"
        )
    ]
    assert selected == mappings[:3]
    ids = tuple(
        row["uniprot_accession"] for row in selected if row["mapping_status"] == "found"
    )
    proteins = [{"primaryAccession": key} for key in ("P2", "P3", "P1")]
    source = _source(
        {"a": proteins},
        "uniprot",
        "protein",
        filter_config=InputFilterConfig(
            enabled=True, filter_field="accession", direct_filter_ids=ids
        ),
    )
    metadata = source.get_source_metadata()
    assert metadata.type == "cached_bronze"
    assert [r async for r in source.fetch("protein")] == [{"primaryAccession": "P1"}]
    assert source.get_source_metadata() == metadata
    with pytest.raises(ValueError, match="override"):
        await anext(
            source.fetch("protein", filter_ids=["P2"], filter_field="accession")
        )


async def test_late_invalid_key_does_not_log_success() -> None:
    logger = MagicMock()
    source = _source({"a": [{"target_id": "A"}], "b": [{"other": "A"}]}, logger=logger)
    stream = source.fetch(
        "target_protein_classification", filter_ids=["A"], filter_field="target_id"
    )
    assert await anext(stream) == {"target_id": "A"}
    with pytest.raises(ValueError, match="target_id"):
        await anext(stream)
    assert [call.args[0] for call in logger.bind.return_value.info.call_args_list] == [
        "cached_bronze_fetch_start"
    ]


async def test_fetch_uses_configured_entity_for_accession_filter() -> None:
    logger = MagicMock()
    rows = [{"primaryAccession": "P1"}, {"primaryAccession": "P2"}]
    source = _source({"a": rows}, "uniprot", "protein", logger=logger)
    stream = source.fetch(
        entity_type="alias", filter_ids=["P2"], filter_field="accession"
    )
    assert [record async for record in stream] == [rows[1]]
    logger.bind.return_value.debug.assert_any_call(
        "cached_bronze_entity_ignored", requested_entity_type="alias"
    )


@pytest.mark.parametrize(
    ("entity", "field", "raw_field"),
    [
        ("cell_line", "cell_id", "cell_chembl_id"),
        ("tissue", "tissue_id", "tissue_chembl_id"),
        ("target", "target_id", "target_chembl_id"),
        ("assay", "assay_id", "assay_chembl_id"),
        ("molecule", "molecule_id", "molecule_chembl_id"),
        ("publication", "publication_id", "document_chembl_id"),
    ],
)
async def test_direct_chembl_ids_use_raw_accessions(
    entity: str, field: str, raw_field: str
) -> None:
    rows: list[dict[str, object]] = [
        {field: 1, raw_field: "CHEMBL1"},
        {raw_field: "CHEMBL2"},
    ]
    source = _source({"a": rows}, entity=entity)
    stream = source.fetch(entity, filter_ids=["CHEMBL1"], filter_field=field)
    assert [record async for record in stream] == [rows[0]]

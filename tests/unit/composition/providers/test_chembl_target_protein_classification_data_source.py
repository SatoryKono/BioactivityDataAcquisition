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
"""Tests for snapshot-backed target protein classification data source."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pyarrow as pa
import pytest

from bioetl.composition.providers._chembl_target_protein_classification_data_source import (
    TargetProteinClassificationSnapshotDataSource,
)
from bioetl.infrastructure.adapters.chembl.protein_classification_source_manifest import (
    load_status_receipt,
    resolve_status_receipt_path,
    source_manifest,
    with_source_manifest,
)
from bioetl.domain.mapping.protein_class_target_type import (
    ProteinClassTargetTypeMappingData,
    ProteinClassTopLevelMappingEntry,
)
from bioetl.domain.types import HealthStatus

pytestmark = pytest.mark.unit


class _FakeDeltaReader:
    def __init__(self) -> None:
        self.closed = False
        self.tables = {
            "chembl.target": pa.table(
                {
                    "target_id": ["CHEMBL_T1", "CHEMBL_T2"],
                    "component_ids": ["[10]", "[]"],
                    "primary_component_id": [10, None],
                    "target_components": ['[{"component_id":10}]', "[]"],
                }
            ),
            "chembl.target_component": pa.table(
                {
                    "component_id": [10],
                    "protein_classification_ids": ["[3]"],
                    "protein_classifications": ['[{"protein_classification_id":3}]'],
                }
            ),
            "chembl.protein_class": pa.table(
                {
                    "protein_class_id": [1, 2, 3],
                    "parent_id": [None, 1, 2],
                    "class_level": [1, 2, 3],
                    "pref_name": ["Enzyme", "Kinase", "Serine/threonine kinase"],
                    "protein_class_desc": ["Root", "Branch", "Leaf"],
                    "replaced_by": [None, None, None],
                }
            ),
        }

    async def read_table(
        self,
        table_path: str,
        columns: list[str] | None = None,
        limit: int | None = None,
    ) -> pa.Table:
        table = self.tables[table_path]
        if columns is not None:
            table = table.select(columns)
        if limit is not None:
            table = table.slice(0, limit)
        return table

    async def table_exists(self, table_path: str) -> bool:
        return table_path in self.tables

    async def get_schema(self, table_path: str) -> object:
        return self.tables[table_path].schema

    async def get_row_count(self, table_path: str) -> int:
        return self.tables[table_path].num_rows

    async def aclose(self) -> None:
        self.closed = True


@pytest.fixture
def data_source() -> TargetProteinClassificationSnapshotDataSource:
    logger = MagicMock()
    return TargetProteinClassificationSnapshotDataSource(
        delta_reader=_FakeDeltaReader(),
        logger=logger,
        target_type_mapping_data=ProteinClassTargetTypeMappingData(
            mapping_version="protein_class_l1_map_v1",
            entries=(
                ProteinClassTopLevelMappingEntry("Enzyme", "enzyme", True),
                ProteinClassTopLevelMappingEntry(
                    "Unclassified protein",
                    "unclassified_protein",
                    False,
                ),
            ),
        ),
    )


@pytest.mark.asyncio
async def test_relation_data_source_derives_rows_from_local_snapshot_tables(
    data_source: TargetProteinClassificationSnapshotDataSource,
) -> None:
    rows = [
        row
        async for row in data_source.fetch("target_protein_classification", limit=10)
    ]

    assert len(rows) == 2
    assert {
        key: rows[0][key]
        for key in (
            "target_id",
            "classification_status",
            "component_id",
            "leaf_id",
            "path_ids",
            "path_names",
            "path_labels",
            "depth",
            "root_id",
            "is_leaf",
            "l1_id",
            "l2_id",
            "l3_id",
            "canonical_l1",
            "l1_counts_for_target_type",
            "l1_mapping_version",
            "target_type_rule_version",
            "l1_normalization_status",
        )
    } == {
        "target_id": "CHEMBL_T1",
        "classification_status": "resolved",
        "component_id": 10,
        "leaf_id": 3,
        "path_ids": "[1,2,3]",
        "path_names": '["Enzyme","Kinase","Serine/threonine kinase"]',
        "path_labels": '["1:Enzyme","2:Kinase","3:Serine/threonine kinase"]',
        "depth": 2,
        "root_id": 1,
        "is_leaf": True,
        "l1_id": 1,
        "l2_id": 2,
        "l3_id": 3,
        "canonical_l1": "enzyme",
        "l1_counts_for_target_type": True,
        "l1_mapping_version": "protein_class_l1_map_v1",
        "target_type_rule_version": "target_type_rule_v2",
        "l1_normalization_status": "ok",
    }
    assert {
        key: rows[1][key]
        for key in (
            "target_id",
            "classification_status",
            "component_id",
            "leaf_id",
            "path_ids",
            "depth",
            "root_id",
            "is_leaf",
        )
    } == {
        "target_id": "CHEMBL_T2",
        "classification_status": "missing_classification",
        "component_id": None,
        "leaf_id": None,
        "path_ids": None,
        "depth": None,
        "root_id": None,
        "is_leaf": None,
    }
    for row in rows:
        assert row["dataset_version"] == "target-protein-classification-path-v2.1.0"
        assert row["source_url"].endswith("/protein_classification")
        assert row["chembl_release"] == "unknown"
        assert row["chembl_api_version"] == "unknown"
        assert row["source_manifest_status"] == "release_metadata_unavailable"
        assert len(row["source_snapshot_fingerprint"]) == 64
        assert row["target_snapshot_row_count"] == 2
        assert row["target_component_snapshot_row_count"] == 1
        assert row["protein_class_snapshot_row_count"] == 3


@pytest.mark.asyncio
async def test_relation_data_source_binds_release_from_status_receipt(
    tmp_path: Path,
) -> None:
    receipt = tmp_path / "chembl-status.json"
    receipt.write_text(
        '{"status": "UP", "chembl_db_version": "ChEMBL_37"}',
        encoding="utf-8",
    )
    data_source = TargetProteinClassificationSnapshotDataSource(
        delta_reader=_FakeDeltaReader(),
        logger=MagicMock(),
        target_type_mapping_data=ProteinClassTargetTypeMappingData(
            mapping_version="protein_class_l1_map_v1",
            entries=(
                ProteinClassTopLevelMappingEntry("Enzyme", "enzyme", True),
                ProteinClassTopLevelMappingEntry(
                    "Unclassified protein",
                    "unclassified_protein",
                    False,
                ),
            ),
        ),
        status_receipt_path=receipt,
    )

    rows = [
        row
        async for row in data_source.fetch("target_protein_classification", limit=10)
    ]

    assert rows
    assert {row["chembl_release"] for row in rows} == {"ChEMBL_37"}
    assert {row["chembl_api_version"] for row in rows} == {"unknown"}


@pytest.mark.asyncio
async def test_relation_data_source_supports_target_filtering(
    data_source: TargetProteinClassificationSnapshotDataSource,
) -> None:
    rows = [
        row
        async for row in data_source.fetch_filtered(
            "target_protein_classification",
            filter_ids=["CHEMBL_T1"],
            filter_field="target_id",
            limit=10,
        )
    ]

    assert len(rows) == 1
    assert rows[0]["target_id"] == "CHEMBL_T1"
    assert rows[0]["classification_status"] == "resolved"


@pytest.mark.asyncio
async def test_relation_data_source_supports_component_filtering(
    data_source: TargetProteinClassificationSnapshotDataSource,
) -> None:
    rows = [
        row
        async for row in data_source.fetch_filtered(
            "target_protein_classification",
            filter_ids=["10"],
            filter_field="component_id",
            limit=10,
        )
    ]

    assert len(rows) == 1
    assert rows[0]["target_id"] == "CHEMBL_T1"
    assert rows[0]["component_id"] == 10


@pytest.mark.asyncio
async def test_relation_data_source_health_check_requires_snapshot_tables(
    data_source: TargetProteinClassificationSnapshotDataSource,
) -> None:
    assert await data_source.health_check() == HealthStatus.HEALTHY


@pytest.mark.asyncio
async def test_relation_data_source_offset_and_limit_count_relation_rows(
    data_source: TargetProteinClassificationSnapshotDataSource,
) -> None:
    """offset and limit both count emitted relation rows, not target ids."""
    async with data_source as loaded:
        assert loaded is data_source

    assert data_source._delta_reader.closed is True

    rows = [
        row
        async for row in data_source.fetch(
            "target_protein_classification",
            limit=1,
            offset=1,
        )
    ]

    assert len(rows) == 1
    assert rows[0]["target_id"] == "CHEMBL_T2"


@pytest.mark.asyncio
async def test_relation_data_source_health_check_reports_missing_tables(
    data_source: TargetProteinClassificationSnapshotDataSource,
) -> None:
    data_source._delta_reader.tables.pop("chembl.protein_class")

    assert await data_source.health_check() == HealthStatus.DEGRADED
    data_source._logger.warning.assert_called_once()


@pytest.mark.asyncio
async def test_relation_data_source_rejects_invalid_entity_and_filter(
    data_source: TargetProteinClassificationSnapshotDataSource,
) -> None:
    with pytest.raises(ValueError, match="only serves target_protein_classification"):
        data_source.fetch("target", limit=1)

    with pytest.raises(ValueError, match="Unsupported target protein classification"):
        [
            row
            async for row in data_source.fetch(
                "target_protein_classification",
                filter_ids=["CHEMBL_T1"],
                filter_field="unsupported_field",
                limit=1,
            )
        ]

    with pytest.raises(ValueError, match="only serves target_protein_classification"):
        [
            row
            async for row in data_source.fetch_multi_filtered(
                "target",
                {"target_id": ["CHEMBL_T1"]},
                limit=1,
            )
        ]


@pytest.mark.asyncio
async def test_relation_data_source_multi_filter_intersection_and_empty_filters(
    data_source: TargetProteinClassificationSnapshotDataSource,
) -> None:
    rows = [
        row
        async for row in data_source.fetch_multi_filtered(
            "target_protein_classification",
            {
                "target_id": ["CHEMBL_T1", "CHEMBL_T2"],
                "component_id": ["10", "bad"],
            },
            limit=1,
        )
    ]

    assert len(rows) == 1
    assert rows[0]["target_id"] == "CHEMBL_T1"

    assert [
        row
        async for row in data_source.fetch_multi_filtered(
            "target_protein_classification",
            {},
            limit=10,
        )
    ] == []


def test_relation_rows_for_target_requires_loaded_snapshot(
    data_source: TargetProteinClassificationSnapshotDataSource,
) -> None:
    with pytest.raises(RuntimeError, match="was not initialized"):
        data_source._relation_rows_for_target("CHEMBL_T1")


def test_source_manifest_binds_release_from_status_receipt() -> None:
    manifest = source_manifest(
        target_rows=({"target_id": "T1"},),
        target_component_rows=({"component_id": 10},),
        protein_class_rows=({"protein_class_id": 3},),
        status_receipt={
            "status": "UP",
            "chembl_db_version": "ChEMBL_37",
        },
    )

    assert manifest["chembl_release"] == "ChEMBL_37"
    assert manifest["chembl_api_version"] == "unknown"
    assert manifest["source_manifest_status"] == "release_metadata_unavailable"


def test_source_manifest_rejects_release_disagreement_with_status_receipt() -> None:
    with pytest.raises(ValueError, match="disagrees with the ChEMBL status receipt"):
        source_manifest(
            target_rows=({"target_id": "T1"},),
            target_component_rows=({"component_id": 10},),
            protein_class_rows=(
                {"protein_class_id": 3, "chembl_release": "ChEMBL_36"},
            ),
            status_receipt={
                "status": "UP",
                "chembl_db_version": "ChEMBL_37",
            },
        )


def test_resolve_status_receipt_path_uses_data_dir_receipt(tmp_path: Path) -> None:
    gold_path = tmp_path / "output" / "gold"
    gold_path.mkdir(parents=True)
    assert resolve_status_receipt_path(gold_path) is None

    receipt = tmp_path / "receipts" / "chembl-status.json"
    receipt.parent.mkdir()
    receipt.write_text(
        '{"status": "UP", "chembl_db_version": "ChEMBL_37"}',
        encoding="utf-8",
    )

    assert resolve_status_receipt_path(gold_path) == receipt


def test_load_status_receipt_requires_up_release(tmp_path: Path) -> None:
    receipt = tmp_path / "chembl-status.json"
    receipt.write_text(
        '{"status": "UP", "chembl_db_version": "ChEMBL_37"}',
        encoding="utf-8",
    )

    assert load_status_receipt(receipt)["chembl_db_version"] == "ChEMBL_37"


def test_source_manifest_prefers_release_metadata_and_stable_fingerprint() -> None:
    first = source_manifest(
        target_rows=({"target_id": "T2"}, {"target_id": "T1"}),
        target_component_rows=({"component_id": 10},),
        protein_class_rows=(
            {
                "protein_class_id": 3,
                "chembl_release": "35",
                "chembl_api_version": "v1",
            },
        ),
    )
    second = source_manifest(
        target_rows=({"target_id": "T1"}, {"target_id": "T2"}),
        target_component_rows=({"component_id": 10},),
        protein_class_rows=(
            {
                "protein_class_id": 3,
                "chembl_release": "35",
                "chembl_api_version": "v1",
            },
        ),
    )

    assert first["chembl_release"] == "35"
    assert first["chembl_api_version"] == "v1"
    assert first["source_manifest_status"] == "release_metadata_available"
    assert first["source_snapshot_fingerprint"] == second["source_snapshot_fingerprint"]


def test_with_source_manifest_overlays_relation_row_metadata() -> None:
    assert with_source_manifest(
        {"target_id": "CHEMBL_T1", "dataset_version": "row"},
        {"dataset_version": "manifest", "source_url": "https://example.test"},
    ) == {
        "target_id": "CHEMBL_T1",
        "dataset_version": "manifest",
        "source_url": "https://example.test",
    }


@pytest.mark.asyncio
async def test_missing_snapshot_is_explicit_blocked_dependency(data_source):
    from bioetl.domain.exceptions.internal_state import InvalidStateError

    del data_source._delta_reader.tables["chembl.target_component"]
    with pytest.raises(
        InvalidStateError, match=r"blocked_dependency.*chembl\.target_component"
    ) as exc:
        await data_source.__aenter__()
    assert exc.value.current_state == "blocked_dependency"
    assert not data_source._loaded


@pytest.mark.asyncio
async def test_schema_valid_empty_snapshots_are_not_missing(data_source):
    reader = data_source._delta_reader
    reader.tables = {name: table.slice(0, 0) for name, table in reader.tables.items()}
    assert await data_source.health_check() == HealthStatus.HEALTHY
    assert [
        row async for row in data_source.fetch("target_protein_classification")
    ] == []
    assert data_source._loaded


def test_snapshot_source_satisfies_filterable_runtime_protocol(data_source):
    from bioetl.domain.ports import FilterableDataSourcePort

    assert isinstance(data_source, FilterableDataSourcePort)


@pytest.mark.asyncio
async def test_snapshot_source_works_through_composite_filter_wrapper(data_source):
    from bioetl.application.core.data_sources.filtered import FilteredDataSource
    from bioetl.domain.filtering import InputFilterConfig

    wrapper = FilteredDataSource(
        data_source=data_source,
        filter_reader=None,
        filter_config=InputFilterConfig(
            enabled=True,
            filter_field="target_id",
            direct_filter_ids=("CHEMBL_T1",),
        ),
    )
    async with wrapper:
        rows = [
            row
            async for row in wrapper.fetch("target_protein_classification", limit=1000)
        ]
    assert [row["target_id"] for row in rows] == ["CHEMBL_T1"]


@pytest.mark.asyncio
async def test_snapshot_fallback_does_not_widen_canonical_id_filter(data_source):
    rows = [
        row
        async for row in data_source.fetch_filtered_with_fallback(
            "target_protein_classification",
            filter_ids=["CHEMBL_T1"],
            filter_field="target_id",
            fallback_mapping={"CHEMBL_T1": "CHEMBL_T2"},
            limit=1,
        )
    ]
    assert len(rows) == 1
    assert rows[0]["target_id"] == "CHEMBL_T1"

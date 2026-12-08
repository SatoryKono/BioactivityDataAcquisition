"""Physical readback of nullable Gold fields on first write and SCD2 replay."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pytest
from pandera.pandas import Column, DataFrameSchema

from bioetl.application.core.base_transformer.structural_policy import (
    build_structural_policy,
)
from bioetl.application.pipelines.chembl.assay_transformer import AssayTransformer
from bioetl.composition.factories.transformer_dependencies import (
    build_transformer_dependencies,
)
from bioetl.domain.context import PipelineContext
from bioetl.domain.contracts.gold._chembl_activity_assay_schemas import (
    ChEMBLAssayGoldSchema,
)
from bioetl.domain.exceptions.gold_write import GoldWriteFailure
from bioetl.domain.schemas.chembl.assay import AssaySchema
from bioetl.domain.types import RunType, ScdConfig
from bioetl.domain.types.gold_contracts import GoldWriteCategory
from bioetl.infrastructure.config.domain_config_resolver import (
    resolve_domain_pipeline_config,
)
from bioetl.infrastructure.config.pipeline_config_api import (
    load_pipeline_config_from_root,
)
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage.delta.schema_ops import delta_schema_to_pyarrow
from bioetl.infrastructure.storage.delta.table_ops import (
    load_delta_table,
    read_delta_records,
)
from bioetl.infrastructure.storage.gold.writer_schema_helpers import (
    _project_records_for_gold_schema,
)
from bioetl.infrastructure.storage.gold_writer import GoldWriter
from tests.helpers.deterministic_ids import deterministic_run_uuid_from_callsite

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.mark.parametrize("merged", [False, True], ids=["ordinary", "merged"])
async def test_first_batch_writes_declared_nullable_type(
    tmp_path: Path, merged: bool
) -> None:
    schema = DataFrameSchema(
        {
            "entity_id": Column(str),
            "confidence_score": Column(float, nullable=True, coerce=True),
        },
        strict=True,
    )
    writer = GoldWriter(base_path=tmp_path, logger=NoOpLogger())
    write = writer.write_gold_merged if merged else writer.write_gold
    result = await write(
        "test.assay",
        [{"entity_id": "a", "confidence_score": None}],
        schema=schema,
    )
    assert result.category == GoldWriteCategory.COMPLETE
    table = load_delta_table(str(tmp_path / "test" / "assay"))
    assert (
        delta_schema_to_pyarrow(table.schema()).field("confidence_score").type
        == pa.float64()
    )
    assert read_delta_records(table)[0]["confidence_score"] is None


@pytest.mark.parametrize("merged", [False, True], ids=["ordinary", "merged"])
async def test_integer_batch_preserves_gold_float_contract(
    tmp_path: Path, merged: bool
) -> None:
    schema = DataFrameSchema(
        {"entity_id": Column(str), "score": Column(float, coerce=True)},
        strict=True,
    )
    writer = GoldWriter(base_path=tmp_path, logger=NoOpLogger())
    path = str(tmp_path / "test" / "assay")
    for index, score in enumerate((7, 7.5, 2**53 + 2, -(2**53 + 2))):
        records = [{"entity_id": str(index), "score": score}]
        if merged:
            receipt = await writer.write_gold_merged(
                "test.assay", records, schema=schema
            )
        else:
            receipt = await writer.write_gold(
                "test.assay", records, schema=schema, mode="append"
            )
        assert receipt.category == GoldWriteCategory.COMPLETE
        table = load_delta_table(path)
        assert table.version() == index
        assert (
            delta_schema_to_pyarrow(table.schema()).field("score").type == pa.float64()
        )
        assert any(row["score"] == score for row in read_delta_records(table))

    write = writer.write_gold_merged if merged else writer.write_gold
    error = pa.ArrowInvalid if merged else GoldWriteFailure
    scores_before = {
        row["entity_id"]: row["score"] for row in read_delta_records(table)
    }
    with pytest.raises(error) as failure:
        await write(
            "test.assay", [{"entity_id": "lossy", "score": 2**53 + 1}], schema=schema
        )
    if not merged:
        assert isinstance(failure.value.__cause__, pa.ArrowInvalid)
    after = load_delta_table(path)
    assert after.version() == table.version()
    assert {row["entity_id"]: row["score"] for row in read_delta_records(after)} == (
        scores_before
    )


async def test_assay_score_stays_numeric_across_scd2_versions(tmp_path: Path) -> None:
    config = resolve_domain_pipeline_config(
        load_pipeline_config_from_root("chembl_assay", configs_root=Path("configs"))
    )
    dependencies = build_transformer_dependencies(
        structural_policy=build_structural_policy(
            domain_config=config, pandera_silver_schema=AssaySchema
        )
    )
    transformer = AssayTransformer(
        silver_filters=config.silver_filters,
        gold_filters=config.gold_filters,
        dependencies=dependencies,
    )
    logger = NoOpLogger()
    context = PipelineContext(
        run_id=deterministic_run_uuid_from_callsite("gold-nullable-score"),
        run_type=RunType.INCREMENTAL,
        logger=logger,
    )
    writer = GoldWriter(base_path=tmp_path, logger=logger)
    schema = ChEMBLAssayGoldSchema.to_schema()
    raw = {
        "assay_chembl_id": "CHEMBL1234567",
        "description": "Synthetic assay",
        "target_chembl_id": "CHEMBL1862",
        "document_chembl_id": "CHEMBL456",
        "assay_type": "B",
        "assay_type_description": "Binding",
        "assay_test_type": "In vitro",
        "bao_format": "BAO_0000019",
        "relationship_type": "D",
        "src_id": 1,
        "confidence_score": 8,
    }
    for idx, score in enumerate((None, 7.5)):
        silver = await transformer.transform(context, {**raw, "score": score}, idx)
        assert silver is not None and transformer.should_write_gold(context, silver)
        gold = transformer.transform_for_gold(context, silver)
        result = await writer.write_gold(
            "chembl.assay",
            _project_records_for_gold_schema([gold], schema=schema),
            schema=schema,
            primary_keys=["assay_id"],
            mode="scd2",
            scd_config=ScdConfig(
                business_key="assay_id",
                valid_from_col="_valid_from",
                valid_to_col="_valid_to",
                current_flag_col="_is_current",
                version_col="_version",
            ),
            ingestion_ts=datetime(2026, 1, idx + 1, tzinfo=UTC),
        )
        assert result.category == GoldWriteCategory.COMPLETE
        table = load_delta_table(str(tmp_path / "chembl" / "assay"))
        assert (
            delta_schema_to_pyarrow(table.schema()).field("score").type == pa.float64()
        )

    assert table.version() == 1
    old, current = sorted(read_delta_records(table), key=lambda row: row["_version"])
    assert old["_is_current"] is False and old["score"] is None
    assert current["_is_current"] is True and current["score"] == 7.5
    physical = table.to_pyarrow_dataset().to_table(columns=["score"], use_threads=False)
    assert pc.sum(physical["score"]).as_py() == 7.5


@pytest.mark.parametrize(
    ("legacy_dtype", "initial_score", "stored_type"),
    [(str, None, "string"), (int, 7, "int64")],
    ids=["string", "int64"],
)
async def test_scd2_rejects_legacy_non_float_target_before_commit(
    tmp_path: Path,
    legacy_dtype: type[str] | type[int],
    initial_score: int | None,
    stored_type: str,
) -> None:
    writer = GoldWriter(base_path=tmp_path, logger=NoOpLogger())
    legacy = DataFrameSchema(
        {
            "entity_id": Column(str),
            "score": Column(legacy_dtype, nullable=True, coerce=True),
        },
        strict=True,
    )
    numeric = DataFrameSchema(
        {"entity_id": Column(str), "score": Column(float, nullable=True, coerce=True)},
        strict=True,
    )
    scd = ScdConfig(business_key="entity_id")
    await writer.write_gold(
        "test.assay",
        [{"entity_id": "a", "score": initial_score}],
        schema=legacy,
        mode="scd2",
        scd_config=scd,
        ingestion_ts=datetime(2026, 1, 1, tzinfo=UTC),
    )
    table_path = str(tmp_path / "test" / "assay")
    before = load_delta_table(table_path)
    original = read_delta_records(before)
    with pytest.raises(GoldWriteFailure) as failure:
        await writer.write_gold(
            "test.assay",
            [{"entity_id": "a", "score": 7.5}],
            schema=numeric,
            mode="scd2",
            scd_config=scd,
            ingestion_ts=datetime(2026, 1, 2, tzinfo=UTC),
        )
    assert failure.value.receipt.category == GoldWriteCategory.NOT_COMMITTED
    assert f"'score' is stored as {stored_type}" in str(failure.value.__cause__)
    after = load_delta_table(table_path)
    assert after.version() == before.version()
    assert read_delta_records(after) == original

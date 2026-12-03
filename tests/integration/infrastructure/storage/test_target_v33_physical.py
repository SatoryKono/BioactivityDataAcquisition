"""Physical Delta round-trip for the opt-in ChEMBL target V33 schemas."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pyarrow as pa
import pytest
from deltalake import DeltaTable

from bioetl.domain.contracts.gold.chembl_target_classification import (
    ChEMBLTargetGoldSchemaV33,
)
from bioetl.domain.exceptions.gold_write import GoldWriteValidationFailure
from bioetl.domain.types import GoldContractValidationError
from bioetl.domain.types.gold_contracts import GoldWriteCategory
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.schemas.silver_chembl_target_classification import (
    CHEMBL_TARGET_SCHEMA_V33,
)
from bioetl.infrastructure.storage.delta.schema_ops import delta_schema_to_pyarrow
from bioetl.infrastructure.storage.delta.table_ops import read_delta_records
from bioetl.infrastructure.storage.gold_writer import GoldWriter
from bioetl.infrastructure.storage.silver.runtime_helpers import (
    SilverWriterRuntimeServicesRequest,
)
from bioetl.infrastructure.storage.silver_writer import SilverWriter
from tests.helpers.clock import fixed_test_clock


@pytest.mark.integration
@pytest.mark.asyncio
async def test_target_v33_silver_gold_delta_roundtrip(tmp_path: Path) -> None:
    fields = {
        "iuphar_family_name": "Family",
        "iuphar_family_id": "local:0320",
        "iuphar_type_name": "Type",
        "iuphar_type_index": "1-02",
    }
    silver = SilverWriter(
        runtime_request=SilverWriterRuntimeServicesRequest(clock=fixed_test_clock()),
        base_path=str(tmp_path / "silver"),
        logger=NoOpLogger(),
    )
    await silver.write_silver(
        table_name="chembl.target",
        records=[
            {
                "entity_id": "chembl:CHEMBL1",
                "target_id": "CHEMBL1",
                "pref_name": "Example",
                "organism": "Homo sapiens",
                **fields,
            },
            {
                "entity_id": "chembl:CHEMBL2",
                "target_id": "CHEMBL2",
                "pref_name": "Other",
                "organism": "Homo sapiens",
            },
        ],
        primary_keys=["entity_id"],
        schema=CHEMBL_TARGET_SCHEMA_V33,
        mode="merge",
        on_schema_mismatch="evolve",
    )
    silver_table = DeltaTable(str(tmp_path / "silver" / "chembl" / "target"))
    silver_rows = {row["target_id"]: row for row in read_delta_records(silver_table)}
    assert set(silver_rows) == {"CHEMBL1", "CHEMBL2"}
    for name, value in fields.items():
        assert silver_rows["CHEMBL1"][name] == value
        assert silver_rows["CHEMBL2"][name] is None
        assert (
            delta_schema_to_pyarrow(silver_table.schema()).field(name).type
            == pa.string()
        )

    gold_schema = ChEMBLTargetGoldSchemaV33.to_schema()
    records = []
    for index, target_id in enumerate(("CHEMBL1", "CHEMBL2")):
        row = dict.fromkeys(gold_schema.columns)
        row.update(
            entity_id=f"chembl:{target_id}",
            target_id=target_id,
            content_hash="a" * 64,
            species_group_flag=False,
            _dq_warn=False,
            _dq_error=False,
            _index=index,
        )
        row.update({name: silver_rows[target_id][name] for name in fields})
        records.append(row)
    gold = GoldWriter(base_path=tmp_path / "gold", logger=NoOpLogger())
    await gold.write_gold(
        table_name="chembl.target",
        records=records,
        schema=gold_schema,
        primary_keys=["entity_id"],
        mode="overwrite",
        ingestion_ts=datetime(2026, 11, 30, tzinfo=UTC),
    )
    gold_table = DeltaTable(str(tmp_path / "gold" / "chembl" / "target"))
    gold_rows = {row["target_id"]: row for row in read_delta_records(gold_table)}
    assert set(gold_rows) == {"CHEMBL1", "CHEMBL2"}
    for name, value in fields.items():
        assert gold_rows["CHEMBL1"][name] == value
        assert gold_rows["CHEMBL2"][name] is None
        assert (
            delta_schema_to_pyarrow(gold_table.schema()).field(name).type == pa.string()
        )


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_field", ["iuphar_family_name", "iuphar_type_name"])
@pytest.mark.parametrize("existing_table", [False, True], ids=["new", "existing"])
async def test_target_v33_invalid_gold_batch_fails_without_writing(
    tmp_path: Path, invalid_field: str, existing_table: bool
) -> None:
    schema = ChEMBLTargetGoldSchemaV33.to_schema()
    valid = dict.fromkeys(schema.columns)
    valid.update(
        entity_id="chembl:CHEMBL1",
        target_id="CHEMBL1",
        content_hash="a" * 64,
        species_group_flag=False,
        _dq_warn=False,
        _dq_error=False,
        _index=0,
    )
    invalid = valid | {
        "entity_id": "chembl:CHEMBL2",
        "target_id": "CHEMBL2",
        "_index": 1,
        invalid_field: "unpaired",
    }
    gold = GoldWriter(base_path=tmp_path / "gold", logger=NoOpLogger())
    table_path = tmp_path / "gold" / "chembl" / "target"
    if existing_table:
        await gold.write_gold(
            table_name="chembl.target",
            records=[valid],
            schema=schema,
            primary_keys=["entity_id"],
            mode="overwrite",
            ingestion_ts=datetime(2026, 11, 30, tzinfo=UTC),
        )
        before = DeltaTable(str(table_path))
        before_version = before.version()
        before_rows = read_delta_records(before)
    with pytest.raises(GoldWriteValidationFailure) as exc_info:
        await gold.write_gold(
            table_name="chembl.target",
            records=[valid, invalid],
            schema=schema,
            primary_keys=["entity_id"],
            mode="overwrite",
            ingestion_ts=datetime(2026, 11, 30, tzinfo=UTC),
        )
    assert exc_info.value.receipt.category == GoldWriteCategory.NOT_COMMITTED
    cause = exc_info.value.__cause__
    assert isinstance(cause, GoldContractValidationError)
    assert cause.reject_reason.reason_code == "gold_contract_schema_failure"
    assert "scalar_pairs" in str(exc_info.value)
    if existing_table:
        after = DeltaTable(str(table_path))
        assert after.version() == before_version
        assert read_delta_records(after) == before_rows
    else:
        assert not table_path.exists()

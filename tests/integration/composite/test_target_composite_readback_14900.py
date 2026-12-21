"""Isolated Target/Composite readback for the #14900 classification cohort."""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

import polars as pl
import pytest
from deltalake import DeltaTable, write_deltalake

from bioetl.application.composite.helpers.target_classification_features import (
    project_gold_classification_frame,
)
from bioetl.domain.types.gold_contracts_rejects import GoldContractValidationError
from bioetl.infrastructure.config._composite_gold_schema_registry import (
    resolve_composite_target_gold_schema,
)
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage.gold_writer import GoldWriter

pytestmark = [pytest.mark.integration, pytest.mark.no_api]
ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = ROOT / "reports/evidence"
PACKAGE = EVIDENCE / "14900"
PARTIAL = {"_source_providers": '["chembl"]', "_enrichment_status": "partial"}


def _slice() -> list[dict[str, object]]:
    rows = []
    with (PACKAGE / "target-slice.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            rows.append(json.loads(line))
    assert len(rows) == 83
    return rows


def _gold18(ids: set[str]) -> list[dict[str, object]]:
    rows = []
    with (EVIDENCE / "14818/gold-slice.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            if row["target_id"] in ids:
                rows.append(row)
    return rows


def _digest(rows: list[dict[str, object]], fields: tuple[str, ...]) -> str:
    payload = "".join(
        json.dumps(
            {name: row[name] for name in fields},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        + "\n"
        for row in sorted(rows, key=lambda item: str(item["target_id"]))
    )
    return sha256(payload.encode()).hexdigest()


@pytest.mark.asyncio
async def test_isolated_classification_slice_roundtrip(tmp_path: Path) -> None:
    passport = json.loads((PACKAGE / "classification.json").read_bytes())
    source = _slice()
    table_path = tmp_path / "target-slice"
    write_deltalake(table_path, pl.DataFrame(source).to_arrow())
    actual = DeltaTable(table_path).to_pyarrow_dataset().to_table().to_pylist()
    fields = (
        "target_id",
        "entity_id",
        "taxonomy_id",
        "component_id",
        "accession",
        "effective_class",
        "gold_tier",
        "effective_subclasses",
        "target_class_profile_sha256",
    )
    assert len(actual) == len({row["target_id"] for row in actual}) == 83
    assert _digest(actual, fields) == _digest(source, fields)
    assert sorted(row["target_id"] for row in actual) == passport["cohort"]
    tampered = [dict(row) for row in actual]
    tampered[0]["effective_subclasses"] = '["SLC"]'
    assert _digest(tampered, fields) != _digest(source, fields)
    missing = actual[1:]
    assert len(missing) != 83
    duplicated = [*actual, actual[0]]
    assert len(duplicated) != len({row["target_id"] for row in duplicated})


@pytest.mark.asyncio
async def test_composite_gold_contract_readback_for_pinned_slice(
    tmp_path: Path,
) -> None:
    passport = json.loads((PACKAGE / "classification.json").read_bytes())
    ids = set(passport["composite"]["contract_readback_ids"])
    source = _gold18(ids)
    assert {row["target_id"] for row in source} == ids
    schema = resolve_composite_target_gold_schema("1.7.0").to_schema()
    records = []
    for row in source:
        accessions = json.loads(str(row["component_accessions"]))
        records.append(
            {
                **{key: value for key, value in row.items() if key in schema.columns},
                **PARTIAL,
                "uniprot_accession": accessions[0] if len(accessions) == 1 else None,
            }
        )
    frame = pl.DataFrame(records, infer_schema_length=None)
    projected = project_gold_classification_frame(frame, schema).to_dicts()
    writer = GoldWriter(base_path=tmp_path, logger=NoOpLogger())
    await writer.write_gold_merged("composite/target", projected, schema=schema)
    table = DeltaTable(tmp_path / "composite/target")
    actual = table.to_pyarrow_dataset().to_table().to_pylist()
    assert len(actual) == len({row["target_id"] for row in actual}) == 8
    assert all(
        all(row[key] == value for key, value in PARTIAL.items()) for row in actual
    )
    fields = ("target_id", "effective_class", "effective_subclasses", "taxonomy_id")
    expected = [
        {
            "target_id": row["target_id"],
            "effective_class": row["effective_class"],
            "effective_subclasses": row["effective_subclasses"],
            "taxonomy_id": row["taxonomy_id"],
        }
        for row in source
    ]
    observed = [{name: row[name] for name in fields} for row in actual]
    assert _digest(observed, fields) == _digest(expected, fields)
    broken = [dict(projected[0], effective_subclasses='["Hydrolase"]')]
    with pytest.raises(GoldContractValidationError):
        await writer.write_gold_merged("composite/target-broken", broken, schema=schema)

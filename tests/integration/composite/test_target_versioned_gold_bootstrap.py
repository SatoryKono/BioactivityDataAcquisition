"""Exercise the configured target version through bootstrap and a real Gold write."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import polars as pl
import pytest
from deltalake import DeltaTable

from bioetl.application.composite.runtime_wiring_api import (
    JOIN_KEY_NORMALIZATION_POLICIES,
)
from bioetl.composition.bootstrap.runtime.composite_merge_service_builder import (
    build_composite_merge_service,
)
from bioetl.domain.composite import CompositeConfig
from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_V12_FIELDS,
)
from bioetl.infrastructure.config.composite_config_api import (
    load_composite_config,
    resolve_composite_gold_schema,
)
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage.gold_writer import GoldWriter
from bioetl.infrastructure.time import SystemClock


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize("version", [None, "1.1.0", "1.2.0"])
async def test_target_version_survives_replay_and_selects_gold_write(
    version: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = replace(load_composite_config("target"), gold_contract_version=version)
    config = CompositeConfig.from_dict(config.to_dict())
    assert config.gold_contract_version == version
    monkeypatch.setattr(
        "bioetl.composition.bootstrap.runtime.composite_merge_service_builder.build_composite_target_classification_stage",
        lambda *args, **kwargs: None,
    )

    def default_resolver(name: str) -> type | None:
        return resolve_composite_gold_schema(name)

    writer = GoldWriter(base_path=tmp_path, logger=NoOpLogger())
    merger = build_composite_merge_service(
        config=config,
        storage=writer,
        resolve_gold_schema=(
            default_resolver if version is None else resolve_composite_gold_schema
        ),
        delta_reader=MagicMock(),
        field_group_registry=None,
        cross_validator=None,
        logger=NoOpLogger(),
        system_columns_to_drop=frozenset(),
        normalization_policies=JOIN_KEY_NORMALIZATION_POLICIES,
        clock=SystemClock(),
    )
    row = {
        "entity_id": "chembl:CHEMBL1",
        "chembl.target.target_id": "CHEMBL1",
        "_source_providers": '["chembl"]',
        "_enrichment_status": "complete",
    }
    if version == "1.2.0":
        row.update(dict.fromkeys(COMPOSITE_CLASSIFICATION_V12_FIELDS))
        row.update(
            {
                "iuphar_match_status": "matched",
                "iuphar_target_id": "synthetic-target",
                "iuphar_family_name": "Synthetic family",
                "iuphar_family_id": "0104",
                "iuphar_type_name": "Synthetic type",
                "iuphar_type_index": "03-02",
            }
        )
    await merger._write_merged_gold(pl.DataFrame([row]))
    table = DeltaTable(str(tmp_path / "composite/target")).to_pyarrow_table()
    assert table.to_pylist()[0]["target_id"] == "CHEMBL1"
    if version == "1.2.0":
        assert set(COMPOSITE_CLASSIFICATION_V12_FIELDS) <= set(table.column_names)
        stored = table.to_pylist()[0]
        for field in (
            "iuphar_target_id",
            "iuphar_family_name",
            "iuphar_family_id",
            "iuphar_type_name",
            "iuphar_type_index",
        ):
            assert stored[field] == row[field]


@pytest.mark.integration
@pytest.mark.parametrize("version", ["9.0.0", ""])
def test_unrecognized_target_version_rejected_before_merge_write(version: str) -> None:
    config = replace(load_composite_config("target"), gold_contract_version=version)
    storage = MagicMock()
    with pytest.raises(ValueError, match="unknown composite target Gold version"):
        build_composite_merge_service(
            config=config,
            storage=storage,
            resolve_gold_schema=resolve_composite_gold_schema,
            delta_reader=MagicMock(),
            field_group_registry=None,
            cross_validator=None,
            logger=NoOpLogger(),
            system_columns_to_drop=frozenset(),
            normalization_policies=JOIN_KEY_NORMALIZATION_POLICIES,
        )
    storage.write_gold_merged.assert_not_called()

"""Exercise the configured target version through bootstrap and a real Gold write."""

from __future__ import annotations

import json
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
from bioetl.domain.types import GoldContractValidationError
from bioetl.infrastructure.config.composite_config_api import (
    load_composite_config,
    resolve_composite_gold_schema,
)
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage.gold_writer import GoldWriter
from bioetl.infrastructure.time import SystemClock
from bioetl.infrastructure.adapters.iuphar.supplemental_csv import (
    parse_supplemental_csv,
)
from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.models import RawTargetRow, RunProvenance
from iuphar_target_class.pipeline import IndexedSnapshot, classify_batch
from iuphar_target_class.reference_annotations import (
    AcceptedReference,
    FamilyDefinition,
    validate_reference_projection,
)
from iuphar_target_class.reference_catalog import (
    Limits,
    Membership,
    Provenance,
    ReferenceCatalog,
    TypeAssertion,
)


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


def _membership_fixture_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _load_membership_fixture() -> dict[str, object]:
    path = (
        _membership_fixture_root()
        / "tests/fixtures/golden/gold/iuphar_self_reviewed_membership_v1.json"
    )
    return json.loads(path.read_bytes())


def _source_bound_membership_projection(
    fixture: dict[str, object],
) -> tuple[object, object, object]:
    """Return classified row, projection and fixture target record digests."""
    root = _membership_fixture_root()
    source_root = root / "configs/reference/iuphar/2026.3.1/sources/reviewed"
    targets = parse_supplemental_csv(
        (source_root / "_IUPHAR_target.csv").read_bytes(), "_IUPHAR_target.csv"
    )
    families = parse_supplemental_csv(
        (source_root / "_IUPHAR_family.csv").read_bytes(), "_IUPHAR_family.csv"
    )
    assert targets.sha256 == fixture["target_source_sha256"]
    assert families.sha256 == fixture["family_source_sha256"]
    target = targets.records[int(fixture["target_record"]) - 1]
    family = families.records[int(fixture["family_record"]) - 1]
    assert target.sha256 == fixture["target_record_sha256"]
    assert family.sha256 == fixture["family_record_sha256"]
    assert target.fields["target_id"] == fixture["target_id"]
    assert fixture["target_id"] in family.tokens["target_id"]
    for record in (target, family):
        assert record.fields["family_id"] == fixture["family_id"]
        assert record.fields["family_name"] == fixture["family_name"]
        assert record.fields["Type_name"] == fixture["type_name"]
        assert record.fields["type_index"] == fixture["type_index"]

    target_provenance = Provenance(
        "_IUPHAR_target.csv",
        str(target.record_number),
        target.sha256,
        str(fixture["decision"]),
    )
    family_provenance = Provenance(
        "_IUPHAR_family.csv",
        str(family.record_number),
        family.sha256,
        str(fixture["decision"]),
    )
    reference = AcceptedReference(
        "self-reviewed-v1",
        ReferenceCatalog(
            (),
            (
                Membership(
                    str(fixture["target_id"]),
                    str(fixture["family_id"]),
                    None,
                    "target",
                    None,
                    target_provenance,
                ),
            ),
            (),
            (
                TypeAssertion(
                    str(fixture["target_id"]),
                    str(fixture["type_name"]),
                    str(fixture["type_index"]),
                    None,
                    "target",
                    None,
                    target_provenance,
                ),
            ),
            (),
            (),
            Limits(100, 10),
        ),
        (
            FamilyDefinition(
                str(fixture["family_id"]),
                str(fixture["family_name"]),
                family_provenance,
            ),
        ),
    )
    snapshot = IndexedSnapshot.build(
        snapshot_id="self-reviewed-fixture",
        mapping_version="self-reviewed-fixture",
        complete=True,
        catalog=(
            CatalogTarget(
                str(fixture["target_id"]),
                (target.fields["swissprot"],),
                None,
                None,
                None,
                (),
                (),
            ),
        ),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    snapshot = replace(snapshot, accepted_reference=reference)
    batch = classify_batch(
        (
            RawTargetRow("source", {"uniprot": target.fields["swissprot"]}, "protein"),
            RawTargetRow("control", {"uniprot": "Q99999"}, "protein"),
        ),
        snapshot=snapshot,
        provenance=RunProvenance(
            snapshot.snapshot_id,
            "fixture-input",
            "fixture-rules",
            "fixture-schema",
            "t",
            "t",
        ),
        run_id="self-reviewed-fixture",
    )
    by_id = {result.result.input_row_id: result for result in batch.rows}
    assert set(by_id) == {"source", "control"}
    classified, unknown = by_id["source"], by_id["control"]
    assert (classified.result.match_status, classified.result.matched_target_id) == (
        "matched",
        fixture["target_id"],
    )
    assert unknown.result.match_status == "not_found"
    assert unknown.result.matched_target_id is None
    assert unknown.reference_projection is not None
    assert unknown.reference_projection.iuphar_family_id is None
    assert unknown.reference_projection.iuphar_type_name is None
    projection = classified.reference_projection
    assert projection is not None
    assert (
        projection.iuphar_family_id,
        projection.iuphar_family_name,
        projection.iuphar_type_name,
        projection.iuphar_type_index,
    ) == (
        fixture["family_id"],
        fixture["family_name"],
        fixture["type_name"],
        fixture["type_index"],
    )
    validate_reference_projection(projection, reference)
    with pytest.raises(ValueError, match="accepted reference"):
        validate_reference_projection(
            replace(projection, iuphar_family_id="0002"), reference
        )
    return classified, projection, reference


@pytest.mark.integration
def test_target_v120_source_backed_classifier_projection() -> None:
    """Classifier resolves the reviewed membership fixture before any Gold write."""
    fixture = _load_membership_fixture()
    classified, projection, _reference = _source_bound_membership_projection(fixture)
    assert classified.result.matched_target_id == fixture["target_id"]
    assert projection.iuphar_family_id == fixture["family_id"]


@pytest.mark.integration
@pytest.mark.asyncio
async def test_target_v120_persists_source_backed_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Persist a reviewed projection to Gold 1.2; not production admission."""
    fixture = _load_membership_fixture()
    classified, projection, _reference = _source_bound_membership_projection(fixture)
    config = replace(load_composite_config("target"), gold_contract_version="1.2.0")
    monkeypatch.setattr(
        "bioetl.composition.bootstrap.runtime.composite_merge_service_builder.build_composite_target_classification_stage",
        lambda *args, **kwargs: None,
    )
    merger = build_composite_merge_service(
        config=config,
        storage=GoldWriter(base_path=tmp_path, logger=NoOpLogger()),
        resolve_gold_schema=resolve_composite_gold_schema,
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
        **dict.fromkeys(COMPOSITE_CLASSIFICATION_V12_FIELDS),
        "iuphar_match_status": classified.result.match_status,
        "iuphar_target_id": classified.result.matched_target_id,
        "iuphar_family_name": projection.iuphar_family_name,
        "iuphar_family_id": projection.iuphar_family_id,
        "iuphar_type_name": projection.iuphar_type_name,
        "iuphar_type_index": projection.iuphar_type_index,
    }
    for missing in (
        "iuphar_family_name",
        "iuphar_family_id",
        "iuphar_type_name",
        "iuphar_type_index",
    ):
        with pytest.raises(GoldContractValidationError):
            await merger._write_merged_gold(pl.DataFrame([{**row, missing: None}]))
        assert not (tmp_path / "composite/target/_delta_log").exists()

    await merger._write_merged_gold(pl.DataFrame([row]))
    stored = (
        DeltaTable(str(tmp_path / "composite/target"))
        .to_pyarrow_table(engine="datafusion")
        .to_pylist()
    )
    assert len(stored) == 1
    for field in (
        "iuphar_target_id",
        "iuphar_family_name",
        "iuphar_family_id",
        "iuphar_type_name",
        "iuphar_type_index",
    ):
        assert stored[0][field] == row[field]

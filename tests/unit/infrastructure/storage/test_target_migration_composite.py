"""Real Delta snapshot controls for Composite V31/V32 migration validation."""

from __future__ import annotations

import asyncio
import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import polars as pl
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from deltalake import DeltaTable, write_deltalake

from bioetl.application.composite.helpers.target_classification_features import (
    SOURCE_HASH_FIELD,
    TARGET_ID_COLUMNS,
)
from bioetl.application.composite.helpers.target_classification_stage import (
    CompositeTargetClassification,
    _row_hash,
)
from bioetl.application.services.target_runtime.classification import (
    TargetClassificationRunState,
)
from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_OWNER,
    COMPOSITE_CLASSIFICATION_V12_FIELDS,
)
from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_FIELDS,
    target_classification_fields_for_version,
)
from bioetl.domain.contracts.gold.composite_bioassay import CompositeTargetGoldSchema
from bioetl.domain.contracts.gold.composite_target_v120 import (
    CompositeTargetGoldSchemaV120,
)
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage import target_migration_composite
from bioetl.infrastructure.storage.delta.table_ops import read_delta_records
from bioetl.infrastructure.storage.gold_writer import GoldWriter
from bioetl.composition.bootstrap.assembly.target_classification_identity import (
    build_composite_runtime_policy,
)
from bioetl.infrastructure.storage.target_migration_composite import (
    CompositeRuntimePolicy,
    validate_composite_target_candidate,
)

OLD_PIN = "1" * 64
NEW_PIN = "2" * 64
FIELDS = target_classification_fields_for_version("3.3.0")
RUNTIME_POLICY = build_composite_runtime_policy()
SOURCE_ANCHORS = {f"entity:{i}": str(i) * 64 for i in (1, 2, 3)}
Rows = list[dict[str, object]]
Mutation = Callable[[Rows, Rows], None]


@dataclass
class Scenario:
    paths: dict[str, Path]
    oracle: dict[str, dict[str, str | None]]
    source: str

    def validate(self) -> dict[str, object]:
        return validate_composite_target_candidate(
            self.paths,
            source_profile=self.source,
            source_profile_sha256=OLD_PIN,
            candidate_profile_sha256=NEW_PIN,
            classification_oracle=self.oracle,
            source_anchor_oracle=SOURCE_ANCHORS,
            runtime_policy=RUNTIME_POLICY,
        )


def _projection(number: int, pin: str) -> dict[str, str | None]:
    values = dict.fromkeys(FIELDS)
    values.update(
        iuphar_target_id=str(number),
        iuphar_class="Enzyme",
        iuphar_match_status="matched",
        iuphar_annotation_status="available",
        local_class="kinase",
        effective_class="kinase",
        effective_source="local_rule",
        decision_status="resolved",
        target_class_profile_sha256=pin,
        iuphar_family_name=f"Family {number}",
        iuphar_family_id=f"00{number}",
        iuphar_type_name="Kinase",
        iuphar_type_index="01-02",
    )
    return values


def _arrow(rows: Rows) -> pa.Table:
    table = pa.Table.from_pylist(rows)
    fields = [
        field.with_type(pa.string()) if pa.types.is_null(field.type) else field
        for field in table.schema
    ]
    return table.cast(pa.schema(fields))


def _rehash(rows: Rows) -> None:
    session = cast("TargetClassificationRunState", SimpleNamespace(mode="enrich"))
    stage = CompositeTargetClassification(session, table_contract="3.3.0")
    hashes = stage.refresh_content_hash(pl.DataFrame(rows))["content_hash"].to_list()
    for row, digest in zip(rows, hashes, strict=True):
        row["content_hash"] = digest


def _gold_write(path: Path, rows: Rows, *, candidate: bool) -> None:
    schema = (
        CompositeTargetGoldSchemaV120 if candidate else CompositeTargetGoldSchema
    ).to_schema()
    writer = GoldWriter(base_path=path.parent, logger=NoOpLogger())
    asyncio.run(writer.write_gold_merged(path.name, rows, schema=schema))


def _scenario(
    root: Path,
    source: str = "V31",
    mutation: Mutation | None = None,
    *,
    bad_hash: bool = False,
    gold_subset: bool = False,
    source_fault: str | None = None,
    checkpoint: bool = False,
) -> Scenario:
    paths = {
        name: root / name
        for name in (
            "composite_silver",
            "composite_gold",
            "candidate_composite_silver",
            "candidate_composite_gold",
        )
    }
    oracle = {f"entity:{i}": _projection(i, NEW_PIN) for i in (1, 2, 3)}
    old_fields = target_classification_fields_for_version(
        "3.1.0" if source == "V31" else "3.2.0"
    )
    old_silver: Rows = []
    gold_input: Rows = []
    for i in (1, 2, 3):
        old_projection = _projection(i, OLD_PIN)
        old_silver.append(
            {
                "entity_id": f"entity:{i}",
                "chembl.target.target_id": f"CHEMBL{i}",
                "description": f"preserved description {i}",
                "target_classification_owner": COMPOSITE_CLASSIFICATION_OWNER,
                "target_classification_completeness": "limited",
                "target_classification_absent_features": "[]",
                "_target_classification_source_hash": str(i) * 64,
                "content_hash": None,
                **{field: old_projection[field] for field in old_fields},
            }
        )
        gold_input.append(
            {
                "entity_id": f"entity:{i}",
                "target_id": f"CHEMBL{i}",
                "description": f"preserved description {i}",
                "_source_providers": '["chembl"]',
                "_enrichment_status": "complete",
                **{
                    field: old_projection[field]
                    for field in TARGET_CLASSIFICATION_FIELDS
                },
            }
        )
    if gold_subset:
        gold_input.pop()
    if source_fault == "anchor":
        old_silver[1]["_target_classification_source_hash"] = None
    if source_fault == "reanchor":
        old_silver[1]["_target_classification_source_hash"] = "a" * 64
    if source_fault == "gold_profile":
        gold_input[1]["target_class_profile_sha256"] = "3" * 64
    if source_fault == "gold_projection":
        gold_input[1]["effective_class"] = "forged"
    _rehash(old_silver)
    if source_fault == "hash":
        old_silver[1]["content_hash"] = "f" * 64
    write_deltalake(paths["composite_silver"], _arrow(old_silver))
    write_deltalake(paths["composite_silver"], _arrow(old_silver), mode="overwrite")
    _gold_write(paths["composite_gold"], gold_input, candidate=False)
    _gold_write(paths["composite_gold"], gold_input, candidate=False)
    if checkpoint:
        for layer in ("silver", "gold"):
            DeltaTable(paths[f"composite_{layer}"]).create_checkpoint()

    for layer in ("silver", "gold"):
        shutil.copytree(
            paths[f"composite_{layer}"], paths[f"candidate_composite_{layer}"]
        )
    old_gold = read_delta_records(DeltaTable(paths["composite_gold"]))
    silver = [{**row, **oracle[str(row["entity_id"])]} for row in old_silver]
    gold = [
        {
            **row,
            **{
                field: oracle[str(row["entity_id"])][field]
                for field in COMPOSITE_CLASSIFICATION_V12_FIELDS
            },
        }
        for row in old_gold
    ]
    if mutation:
        mutation(silver, gold)
    _rehash(silver)
    if bad_hash:
        silver[1]["content_hash"] = "f" * 64
    write_deltalake(
        paths["candidate_composite_silver"],
        _arrow(silver),
        mode="overwrite",
        schema_mode="overwrite",
    )
    _gold_write(paths["candidate_composite_gold"], gold, candidate=True)
    return Scenario(paths, oracle, source)


@pytest.mark.parametrize("source", ["V31", "V32"])
@pytest.mark.parametrize("gold_subset", [False, True])
def test_valid_real_delta_snapshots(
    source: str, gold_subset: bool, tmp_path: Path
) -> None:
    scenario = _scenario(tmp_path, source, gold_subset=gold_subset)
    gold = DeltaTable(scenario.paths["composite_gold"])
    candidate = DeltaTable(scenario.paths["candidate_composite_gold"])
    assert gold.metadata().id == candidate.metadata().id
    assert candidate.version() == gold.version() + 1 == 2
    assert not {
        "content_hash",
        "_target_classification_source_hash",
        "_is_current",
    } & set(gold.schema().to_arrow().names)
    result = scenario.validate()
    assert result["silver"] == {"rows": 3, "hashes_verified": True}
    assert result["gold"] == {"rows": 2 if gold_subset else 3, "hashes_verified": False}


@pytest.mark.parametrize("source", ["V31", "V32"])
def test_valid_snapshots_with_real_delta_checkpoints(
    tmp_path: Path, source: str
) -> None:
    scenario = _scenario(tmp_path, source, checkpoint=True)
    assert scenario.validate()["silver"] == {"rows": 3, "hashes_verified": True}


def test_rejects_missing_historical_file_even_if_both_snapshots_lack_it(
    tmp_path: Path,
) -> None:
    scenario = _scenario(tmp_path, checkpoint=True)
    source = scenario.paths["composite_silver"]
    candidate = scenario.paths["candidate_composite_silver"]
    active = {Path(uri).name for uri in DeltaTable(source).file_uris()}
    historical = next(
        path for path in source.glob("*.parquet") if path.name not in active
    )
    historical.unlink()
    (candidate / historical.name).unlink()

    with pytest.raises(ValueError, match="historical.*missing"):
        scenario.validate()


@pytest.mark.parametrize("invalid", [False, True])
def test_checkpoint_readers_close_on_success_and_validation_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, invalid: bool
) -> None:
    scenario = _scenario(tmp_path, checkpoint=True)
    if invalid:
        root = scenario.paths["candidate_composite_silver"]
        checkpoint = next((root / "_delta_log").glob("*.checkpoint.parquet"))
        original = pq.read_table(checkpoint)
        rows = original.to_pylist()
        action = next(row["add"] for row in rows if row["add"] is not None)
        action["path"] = "../outside.parquet"
        pq.write_table(pa.Table.from_pylist(rows, schema=original.schema), checkpoint)
    opened: list[pq.ParquetFile] = []

    def track_reader(path: Path) -> pq.ParquetFile:
        reader = pq.ParquetFile(path)
        opened.append(reader)
        return reader

    from bioetl.infrastructure.storage import target_migration_composite_checks

    monkeypatch.setattr(
        target_migration_composite_checks,
        "pq",
        SimpleNamespace(ParquetFile=track_reader, read_schema=pq.read_schema),
    )
    if invalid:
        with pytest.raises(ValueError, match="data-file reference is external"):
            scenario.validate()
    else:
        scenario.validate()
    assert opened and all(reader.closed for reader in opened)


@pytest.mark.parametrize(
    ("source", "status", "gold_subset"),
    [("V31", "not_found", False), ("V32", "source_unavailable", True)],
)
def test_valid_unmatched_classification(
    tmp_path: Path, source: str, status: str, gold_subset: bool
) -> None:
    changes: dict[str, str | None] = {
        "iuphar_match_status": status,
        "iuphar_target_id": None,
        "iuphar_class": None,
        "iuphar_annotation_status": None,
        "iuphar_family_name": None,
        "iuphar_family_id": None,
        "iuphar_type_name": None,
        "iuphar_type_index": None,
    }
    index = 2 if gold_subset else 1

    def mutate(silver: Rows, gold: Rows) -> None:
        silver[index].update(changes)
        if not gold_subset:
            gold[index].update(changes)

    scenario = _scenario(tmp_path, source, mutation=mutate, gold_subset=gold_subset)
    scenario.oracle[f"entity:{index + 1}"].update(changes)
    assert scenario.validate()["silver"] == {"rows": 3, "hashes_verified": True}


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (lambda s, g: s[1].update(entity_id="entity:changed"), "cohort keys"),
        (lambda s, g: s[1].update(entity_id=s[0]["entity_id"]), "unique nonblank"),
        (lambda s, g: s[1].update(description="forged"), "changed original field"),
        (lambda s, g: g[1].update(description="forged"), "changed original field"),
        (lambda s, g: s[1].update(iuphar_family_id="999"), "differs from oracle"),
        (lambda s, g: g[1].update(iuphar_family_id="999"), "differs from oracle"),
        (lambda s, g: s[1].update(effective_class="invented"), "differs from oracle"),
        (lambda s, g: s[0].update(extra_field="unexpected"), "physical projection"),
        (lambda s, g: s.pop(), "cohort keys"),
        (lambda s, g: g.pop(), "cohort keys"),
    ],
    ids=[
        "key",
        "duplicate",
        "silver-value",
        "gold-value",
        "silver-pair",
        "gold-pair",
        "classification",
        "schema",
        "silver-subset",
        "gold-subset",
    ],
)
def test_rejects_candidate_drift(
    tmp_path: Path, mutation: Mutation, message: str
) -> None:
    scenario = _scenario(tmp_path, mutation=mutation)
    with pytest.raises(ValueError, match=message):
        scenario.validate()


def test_rejects_stale_silver_hash(tmp_path: Path) -> None:
    scenario = _scenario(tmp_path, bad_hash=True)
    with pytest.raises(ValueError, match="content hash verification"):
        scenario.validate()


@pytest.mark.parametrize(
    ("fault", "message"),
    [
        ("hash", "content hash verification"),
        ("anchor", "source-hash anchor is unavailable"),
        ("reanchor", "source-hash anchor differs from evidence"),
        ("gold_profile", "source profile binding"),
    ],
)
def test_rejects_unverifiable_source_binding(
    tmp_path: Path, fault: str, message: str
) -> None:
    scenario = _scenario(tmp_path, source_fault=fault)
    with pytest.raises(ValueError, match=message):
        scenario.validate()


@pytest.mark.parametrize("source", ["V31", "V32"])
def test_rejects_source_pair_classification_drift(tmp_path: Path, source: str) -> None:
    scenario = _scenario(tmp_path, source=source, source_fault="gold_projection")
    with pytest.raises(ValueError, match="Silver/Gold classification mismatch"):
        scenario.validate()


@pytest.mark.parametrize(
    ("field", "value"), [("iuphar_family_id", "999"), ("effective_class", "invented")]
)
def test_matching_wrong_candidate_projections_do_not_replace_oracle(
    tmp_path: Path, field: str, value: str
) -> None:
    def mutate(silver: Rows, gold: Rows) -> None:
        silver[1][field] = gold[1][field] = value

    scenario = _scenario(tmp_path, mutation=mutate)
    with pytest.raises(ValueError, match="differs from oracle"):
        scenario.validate()


def test_rejects_wrong_silver_profile_without_inventing_gold_v32_fields(
    tmp_path: Path,
) -> None:
    scenario = _scenario(tmp_path, source="V31")
    scenario.source = "V32"
    with pytest.raises(
        ValueError, match="Silver source classification profile mismatch"
    ):
        scenario.validate()


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ("description", "original physical column"),
        ("iuphar_type_index", "field is not text"),
    ],
)
def test_rejects_physical_type_changes(
    tmp_path: Path, field: str, message: str
) -> None:
    def mutate(silver: Rows, gold: Rows) -> None:
        for row in silver:
            row[field] = 42

    scenario = _scenario(tmp_path, mutation=mutate)
    with pytest.raises(ValueError, match=message):
        scenario.validate()


@pytest.mark.parametrize(
    ("layer", "field"), [("silver", "iuphar_type_raw"), ("gold", "description")]
)
@pytest.mark.parametrize("fault", ["missing", "type"])
def test_rejects_active_parquet_physical_column_drift(
    tmp_path: Path, fault: str, layer: str, field: str
) -> None:
    scenario = _scenario(tmp_path, source="V32")
    root = scenario.paths[f"candidate_composite_{layer}"]
    table = DeltaTable(root)
    active = Path(table.file_uris()[0].removeprefix("file://"))
    parquet = pq.read_table(active)
    if fault == "missing":
        parquet = parquet.drop_columns([field])
    else:
        index = parquet.schema.get_field_index(field)
        parquet = parquet.set_column(
            index, field, pa.nulls(parquet.num_rows, pa.int64())
        )
    pq.write_table(parquet, active)
    log = root / "_delta_log/00000000000000000002.json"
    actions = [json.loads(line) for line in log.read_text().splitlines()]
    add = next(action["add"] for action in actions if "add" in action)
    add["size"] = active.stat().st_size
    log.write_text("".join(json.dumps(action) + "\n" for action in actions))
    with pytest.raises(ValueError, match="original physical column"):
        scenario.validate()


@pytest.mark.parametrize("layer", ["silver", "gold"])
def test_rejects_changed_original_column_metadata(tmp_path: Path, layer: str) -> None:
    scenario = _scenario(tmp_path)
    log = (
        scenario.paths[f"candidate_composite_{layer}"]
        / "_delta_log/00000000000000000002.json"
    )
    actions = [json.loads(line) for line in log.read_text().splitlines()]
    metadata = next(action["metaData"] for action in actions if "metaData" in action)
    schema = json.loads(metadata["schemaString"])
    field = next(field for field in schema["fields"] if field["name"] == "description")
    field["metadata"]["test.marker"] = "forged"
    metadata["schemaString"] = json.dumps(schema)
    log.write_text("".join(json.dumps(action) + "\n" for action in actions))
    with pytest.raises(ValueError, match="original physical column"):
        scenario.validate()


@pytest.mark.parametrize("layer", ["silver", "gold"])
@pytest.mark.parametrize("kind", ["log", "parquet", "version", "table_id", "metadata"])
def test_rejects_changed_original_history(
    tmp_path: Path, layer: str, kind: str
) -> None:
    scenario = _scenario(tmp_path)
    candidate = scenario.paths[f"candidate_composite_{layer}"]
    if kind == "log":
        path = candidate / "_delta_log/00000000000000000000.json"
        path.write_bytes(path.read_bytes().replace(b"\n", b" \n", 1))
    elif kind == "parquet":
        source = scenario.paths[f"composite_{layer}"]
        path = next(source.glob("*.parquet"))
        (candidate / path.name).unlink()
    elif kind == "version":
        current = DeltaTable(candidate)
        write_deltalake(
            candidate, _arrow(read_delta_records(current)), mode="overwrite"
        )
    else:
        log = candidate / "_delta_log/00000000000000000002.json"
        actions = [json.loads(line) for line in log.read_text().splitlines()]
        metadata = next(
            action["metaData"] for action in actions if "metaData" in action
        )
        if kind == "table_id":
            metadata["id"] = "00000000-0000-4000-8000-000000000000"
        else:
            metadata["name"] = "changed-table"
        log.write_text("".join(json.dumps(action) + "\n" for action in actions))
    with pytest.raises(
        ValueError,
        match="original Delta file|historical.*missing|same Delta table|metadata or protocol",
    ):
        scenario.validate()


@pytest.mark.parametrize(
    "name",
    [
        "composite_silver",
        "composite_gold",
        "candidate_composite_silver",
        "candidate_composite_gold",
    ],
)
def test_rejects_symlinked_data_files_in_every_table(tmp_path: Path, name: str) -> None:
    scenario = _scenario(tmp_path)
    table = scenario.paths[name]
    active = Path(DeltaTable(table).file_uris()[0].removeprefix("file://"))
    original = active.with_name("original-physical.parquet")
    active.rename(original)
    active.symlink_to(original.name)
    with pytest.raises(ValueError, match="symlink|linked"):
        scenario.validate()


@pytest.mark.parametrize(
    "name",
    [
        "composite_silver",
        "composite_gold",
        "candidate_composite_silver",
        "candidate_composite_gold",
    ],
)
@pytest.mark.parametrize("version", [0, 1])
def test_rejects_external_historical_data_references(
    tmp_path: Path, name: str, version: int
) -> None:
    scenario = _scenario(tmp_path)
    table = scenario.paths[name]
    log = table / "_delta_log" / f"{version:020d}.json"
    actions = [json.loads(line) for line in log.read_text().splitlines()]
    action = next(item for item in actions if "add" in item)
    action["add"]["path"] = "../outside.parquet"
    log.write_text("".join(json.dumps(item) + "\n" for item in actions))
    with pytest.raises(ValueError, match="data-file reference is external"):
        scenario.validate()


@pytest.mark.parametrize("layer", ["silver", "gold"])
def test_rejects_external_checkpoint_reference(tmp_path: Path, layer: str) -> None:
    scenario = _scenario(tmp_path, checkpoint=True)
    root = scenario.paths[f"candidate_composite_{layer}"]
    checkpoint = next((root / "_delta_log").glob("*.checkpoint.parquet"))
    original = pq.read_table(checkpoint)
    rows = original.to_pylist()
    action = next(row["add"] for row in rows if row["add"] is not None)
    action["path"] = "../outside.parquet"
    pq.write_table(pa.Table.from_pylist(rows, schema=original.schema), checkpoint)
    with pytest.raises(ValueError, match="data-file reference is external"):
        scenario.validate()


def test_checkpoint_does_not_hide_missing_historical_commits(tmp_path: Path) -> None:
    scenario = _scenario(tmp_path, checkpoint=True)
    for name in ("composite_silver", "candidate_composite_silver"):
        (scenario.paths[name] / "_delta_log/00000000000000000000.json").unlink()
    with pytest.raises(ValueError, match="history is incomplete"):
        scenario.validate()


def test_rejects_deletion_vector_without_unsupported_assumptions(
    tmp_path: Path,
) -> None:
    scenario = _scenario(tmp_path)
    log = (
        scenario.paths["candidate_composite_silver"]
        / "_delta_log/00000000000000000002.json"
    )
    actions = [json.loads(line) for line in log.read_text().splitlines()]
    action = next(item for item in actions if "add" in item)
    action["add"]["deletionVector"] = {"storageType": "i", "pathOrInlineDv": ""}
    log.write_text("".join(json.dumps(item) + "\n" for item in actions))
    with pytest.raises(ValueError, match="deletion vectors are unsupported"):
        scenario.validate()


def test_rejects_external_cdc_file_reference(tmp_path: Path) -> None:
    scenario = _scenario(tmp_path)
    log = (
        scenario.paths["candidate_composite_silver"]
        / "_delta_log/00000000000000000002.json"
    )
    separator = "" if log.read_bytes().endswith(b"\n") else "\n"
    with log.open("a", encoding="utf-8") as stream:
        stream.write(
            separator + json.dumps({"cdc": {"path": "../outside.parquet"}}) + "\n"
        )
    with pytest.raises(ValueError, match="data-file reference is external"):
        scenario.validate()


def test_oracle_must_cover_all_entities_and_values(tmp_path: Path) -> None:
    scenario = _scenario(tmp_path, gold_subset=True)
    scenario.oracle.pop("entity:3")
    with pytest.raises(ValueError, match="exact Silver cohort"):
        scenario.validate()


def test_oracle_cannot_validate_an_invalid_pair_even_outside_gold(
    tmp_path: Path,
) -> None:
    def mutate(silver: Rows, gold: Rows) -> None:
        silver[2]["iuphar_family_id"] = None

    scenario = _scenario(tmp_path, gold_subset=True, mutation=mutate)
    scenario.oracle["entity:3"]["iuphar_family_id"] = None
    with pytest.raises(ValueError, match="reference pair or status invalid"):
        scenario.validate()


def test_oracle_cannot_claim_another_profile(tmp_path: Path) -> None:
    scenario = _scenario(tmp_path)
    scenario.oracle["entity:2"]["target_class_profile_sha256"] = "3" * 64
    with pytest.raises(ValueError, match="oracle profile binding mismatch"):
        scenario.validate()


def test_source_pin_must_match_all_persisted_bindings(tmp_path: Path) -> None:
    scenario = _scenario(tmp_path)
    with pytest.raises(ValueError, match="source profile binding"):
        validate_composite_target_candidate(
            scenario.paths,
            source_profile=scenario.source,
            source_profile_sha256="3" * 64,
            candidate_profile_sha256=NEW_PIN,
            classification_oracle=scenario.oracle,
            source_anchor_oracle=SOURCE_ANCHORS,
            runtime_policy=RUNTIME_POLICY,
        )


def test_rejects_missing_or_incorrect_injected_hash_policy(tmp_path: Path) -> None:
    scenario = _scenario(tmp_path)
    for policy, message in (
        (RUNTIME_POLICY._replace(source_hash_field=""), "policy is incomplete"),
        (RUNTIME_POLICY._replace(target_id_columns=()), "policy is incomplete"),
        (RUNTIME_POLICY._replace(row_hash=lambda row: "f" * 64), "content hash"),
    ):
        with pytest.raises(ValueError, match=message):
            validate_composite_target_candidate(
                scenario.paths,
                source_profile=scenario.source,
                source_profile_sha256=OLD_PIN,
                candidate_profile_sha256=NEW_PIN,
                classification_oracle=scenario.oracle,
                source_anchor_oracle=SOURCE_ANCHORS,
                runtime_policy=policy,
            )


def test_source_anchor_evidence_must_cover_all_silver(tmp_path: Path) -> None:
    scenario = _scenario(tmp_path)
    with pytest.raises(ValueError, match="source anchors must cover"):
        validate_composite_target_candidate(
            scenario.paths,
            source_profile=scenario.source,
            source_profile_sha256=OLD_PIN,
            candidate_profile_sha256=NEW_PIN,
            classification_oracle=scenario.oracle,
            source_anchor_oracle={"entity:1": SOURCE_ANCHORS["entity:1"]},
            runtime_policy=RUNTIME_POLICY,
        )

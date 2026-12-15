"""Bounded checks for isolated composite target snapshots."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from datetime import UTC, datetime

import polars as pl
import pyarrow as pa
import pytest
from deltalake import DeltaTable, write_deltalake

from bioetl.application.composite.helpers.target_classification_bundle import (
    feature_bundle,
)
from bioetl.application.composite.helpers.target_classification_features import (
    METADATA_FIELDS,
    SOURCE_HASH_FIELD,
    empty_output,
)
from bioetl.application.composite.helpers.target_classification_stage import (
    CompositeTargetClassification,
)
from bioetl.application.services.target_runtime.classification import (
    TargetClassificationRunState,
)
from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_OWNER,
    COMPOSITE_CLASSIFICATION_V12_FIELDS,
    target_classification_fields_for_version,
)
from bioetl.domain.contracts.gold.composite import CompositeTargetGoldSchema
from bioetl.domain.contracts.gold.composite_target_v120 import (
    CompositeTargetGoldSchemaV120,
)
from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    LocalTargetClassificationEvidenceStore,
)
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage import (
    target_migration_composite_validation as composite,
)
from bioetl.infrastructure.storage import target_migration_validation as validation
from bioetl.infrastructure.storage.delta.schema_ops import coerce_null_types_for_delta
from bioetl.infrastructure.storage.gold_writer import GoldWriter
from bioetl.infrastructure.storage.target_migration_composite_validation import (
    validate_composite_target_comparison,
    validate_composite_target_v33_bindings,
    validate_composite_target_v33_classifier_replay,
    validate_composite_target_v33_silver_hashes,
)
from tests.unit.infrastructure.storage.test_target_migration_admission import (
    _synthetic_profile,
)

pytestmark = pytest.mark.unit


def row(entity_id: str = "chembl:CHEMBL1") -> dict[str, object]:
    return {
        "entity_id": entity_id,
        "target_id": "CHEMBL1",
        "content_hash": "old",
        "pref_name": "target",
    }


def test_classification_and_hash_may_change_but_rows_may_reorder() -> None:
    first, second = row(), {**row("chembl:CHEMBL2"), "target_id": "CHEMBL2"}
    candidate = {**first, "content_hash": "new", "iuphar_class": "GPCR"}
    validate_composite_target_comparison([first, second], [second, candidate])
    crossed = {**second, "target_id": first["target_id"]}
    with pytest.raises(ValueError, match="value changed") as error:
        validate_composite_target_comparison([first, second], [crossed, candidate])
    assert "CHEMBL2" in str(error.value) and "target_id" in str(error.value)


@pytest.mark.parametrize(
    ("source", "candidate", "message"),
    [
        ([], [], "empty"),
        ([row()], [], "empty"),
        ([row(), row()], [row()], "duplicate"),
        ([row()], [row("other")], "cohort"),
        ([row()], [{**row(), "target_id": "other"}], "value changed"),
        ([row()], [{**row(), "pref_name": None}], "value changed"),
        ([row()], [{**row(), "entity_id": ""}], "entity_id"),
        ([row()], [{**row(), "extra": 1}], "columns added"),
        (
            [row()],
            [{k: v for k, v in row().items() if k != "pref_name"}],
            "columns removed",
        ),
    ],
)
def test_rejects_unsafe_comparisons(source, candidate, message) -> None:
    with pytest.raises(ValueError, match=message):
        validate_composite_target_comparison(source, candidate)


def test_versioned_rows_preserve_history_identity_and_metadata() -> None:
    old = [
        {**row(), "_version": 1, "_is_current": False},
        {**row(), "_version": 2, "_is_current": True},
    ]
    validate_composite_target_comparison(old, list(reversed(old)))
    changed = [old[0], {**old[1], "_is_current": False}]
    with pytest.raises(ValueError, match="_is_current"):
        validate_composite_target_comparison(old, changed)


def test_missing_version_is_rejected() -> None:
    source = [{**row(), "_version": 1, "_is_current": True}, row("another")]
    with pytest.raises(ValueError, match="version"):
        validate_composite_target_comparison(source, source)


@pytest.mark.parametrize("current", [None, 0, 1, "false"])
def test_versioned_history_requires_boolean_current_flag(current: object) -> None:
    source = [{**row(), "_version": 1, "_is_current": current}]
    with pytest.raises(ValueError, match="_is_current"):
        validate_composite_target_comparison(source, source)


def test_versioned_history_rejects_multiple_current_rows() -> None:
    source = [
        {**row(), "_version": 1, "_is_current": True},
        {**row(), "_version": 2, "_is_current": True},
    ]
    with pytest.raises(ValueError, match="duplicate current"):
        validate_composite_target_comparison(source, source)


@pytest.mark.parametrize("target", [None, ""])
def test_nullable_target_id_is_not_an_identity_requirement(target: object) -> None:
    first = {**row(), "target_id": target}
    second = {**row("chembl:CHEMBL2"), "target_id": target}
    validate_composite_target_comparison([first, second], [second, first])
    with pytest.raises(ValueError, match="duplicate composite target identity"):
        validate_composite_target_comparison([first, second], [first, first])


def test_target_id_can_be_absent_but_not_added_or_changed() -> None:
    source = [{k: v for k, v in row().items() if k != "target_id"}]
    validate_composite_target_comparison(source, source)
    with pytest.raises(ValueError, match="columns added"):
        validate_composite_target_comparison(source, [row()])


@pytest.mark.parametrize("field", ["content_hash", "iuphar_class", "pref_name"])
def test_closed_row_rejects_changed_original_values(field: str) -> None:
    source = [{**row(), "_version": 1, "_is_current": False, "iuphar_class": "old"}]
    with pytest.raises(ValueError, match="value changed"):
        validate_composite_target_comparison(source, [{**source[0], field: "new"}])


def test_closed_row_accepts_only_null_new_classification_fields() -> None:
    source = [{**row(), "_version": 1, "_is_current": False}]
    validate_composite_target_comparison(
        source, [{**source[0], "iuphar_family_name": None}]
    )
    with pytest.raises(ValueError, match="non-null"):
        validate_composite_target_comparison(
            source, [{**source[0], "iuphar_family_name": "new"}]
        )


def test_current_row_can_change_classification_and_hash() -> None:
    source = [{**row(), "_version": 2, "_is_current": True, "iuphar_class": "old"}]
    candidate = [
        {
            **source[0],
            "iuphar_class": "new",
            "content_hash": "new",
            "iuphar_family_name": "family",
        }
    ]
    validate_composite_target_comparison(source, candidate)
    changed_name = [{**candidate[0], "pref_name": "unexpected change"}]
    with pytest.raises(ValueError, match="value changed") as error:
        validate_composite_target_comparison(source, changed_name)
    assert "pref_name" in str(error.value) and "CHEMBL1" in str(error.value)


def test_qualified_seed_fields_can_change_only_on_current_rows() -> None:
    source = [
        {**row(), "_version": 1, "_is_current": False},
        {**row(), "_version": 2, "_is_current": True},
    ]
    candidate = [
        {**source[0], "chembl.target.iuphar_class": None},
        {**source[1], "chembl.target.iuphar_class": "GPCR"},
    ]
    validate_composite_target_comparison(source, candidate)
    candidate[0]["chembl.target.iuphar_class"] = "GPCR"
    with pytest.raises(ValueError, match="closed.*non-null"):
        validate_composite_target_comparison(source, candidate)


@pytest.fixture
def isolated_standalone_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate composite integration; standalone has its own admission tests."""
    monkeypatch.setattr(
        validation,
        "_load_candidate_profile",
        lambda *a, **k: SimpleNamespace(profile_sha256="digest"),
    )
    monkeypatch.setattr(validation, "_candidate_table_contract", lambda *a: "3.1.0")
    monkeypatch.setattr(
        validation, "_candidate_source_policy", lambda *a: (False, False)
    )
    monkeypatch.setattr(
        validation, "_frozen_v31_hash_fields", lambda *a: ("target_id",)
    )
    monkeypatch.setattr(
        validation, "_restoration_additions", lambda *a, **k: {"silver": {}, "gold": {}}
    )
    monkeypatch.setattr(
        validation, "_validate_candidate_layer", lambda *a, **k: ({"rows": 1}, [])
    )
    monkeypatch.setattr(
        validation, "_verify_source_classifications", lambda *a, **k: None
    )
    monkeypatch.setattr(validation, "_assert_candidate_cohort_closure", lambda *a: None)


def test_composite_snapshot_comparison_preserves_history(tmp_path: Path) -> None:
    paths = {name: tmp_path / name for name in ("source", "candidate")}
    original = [
        {**row(), "_version": 1, "_is_current": True},
        {**row("prior"), "_version": 1, "_is_current": False},
    ]
    for path in paths.values():
        write_deltalake(path, pa.Table.from_pylist(original))

    def compare() -> None:
        validate_composite_target_comparison(
            DeltaTable(paths["source"]).to_pyarrow_table().to_pylist(),
            DeltaTable(paths["candidate"]).to_pyarrow_table().to_pylist(),
        )

    compare()
    schema = DeltaTable(paths["source"]).to_pyarrow_table().schema
    for index, field in ((0, "pref_name"), (1, "content_hash")):
        candidate = [dict(item) for item in original]
        candidate[index][field] = "corrupted"
        write_deltalake(
            paths["candidate"],
            pa.Table.from_pylist(candidate, schema=schema),
            mode="overwrite",
        )
        with pytest.raises(ValueError, match=field):
            compare()


def test_composite_validation_requires_all_four_paths(tmp_path: Path) -> None:
    from bioetl.composition.bootstrap.assembly.target_classification_identity import (
        build_composite_runtime_policy,
    )
    from bioetl.infrastructure.storage.target_migration_composite import (
        validate_composite_target_candidate,
    )

    with pytest.raises(ValueError, match="all four composite paths"):
        validate_composite_target_candidate(
            {"composite_silver": tmp_path},
            source_profile="V31",
            source_profile_sha256="a" * 64,
            candidate_profile_sha256="b" * 64,
            classification_oracle={},
            source_anchor_oracle={},
            runtime_policy=build_composite_runtime_policy(),
        )


def test_public_validation_standalone_report_unchanged(
    isolated_standalone_validation: None,
) -> None:
    report = validation.validate_target_candidate({}, ("target_id",))
    assert report == {
        "silver": {"rows": 1},
        "gold": {"rows": 1},
        "fk_closure": "PASS",
        "profile_sha256": "digest",
    }


_PROFILE = "1" * 64
_SOURCE_HASH = "a" * 64
_V33 = target_classification_fields_for_version("3.3.0")


def _writer_hash(record: dict[str, object]) -> dict[str, object]:
    """Use the real writer-stage hash, not a duplicated test formula."""
    stage = CompositeTargetClassification(SimpleNamespace(mode="enrich"))
    return stage.refresh_content_hash(pl.DataFrame([record])).to_dicts()[0]


def _sealed(silver: dict[str, object]) -> dict[str, object]:
    """Synthetic capture of the finalized frame before the hash refresh."""
    return {**silver, "content_hash": _SOURCE_HASH}


@pytest.fixture
def v33_rows() -> tuple[dict[str, object], ...]:
    source = {**row(), "content_hash": _SOURCE_HASH}
    target = {
        **row(),
        **dict.fromkeys(_V33),
        "target_class_profile_sha256": _PROFILE,
        "effective_class": "Receptor",
    }
    silver = {
        **source,
        **dict.fromkeys(_V33),
        SOURCE_HASH_FIELD: _SOURCE_HASH,
        "target_classification_owner": COMPOSITE_CLASSIFICATION_OWNER,
        "target_classification_completeness": "limited",
        "target_classification_absent_features": '["ec"]',
        "target_class_profile_sha256": _PROFILE,
        "chembl.target.effective_class": "Receptor",
        # The post-join classifier can legitimately differ from the seed.
        "effective_class": "Enzyme",
        "iuphar_family_name": "family",
        "iuphar_family_id": "001",
        "_source_providers": '["chembl"]',
        "_enrichment_status": "complete",
        "_index": 0,
    }
    silver = _writer_hash(silver)
    gold = {
        "entity_id": silver["entity_id"],
        "target_id": silver["target_id"],
        **{field: silver[field] for field in COMPOSITE_CLASSIFICATION_V12_FIELDS},
    }
    return source, silver, gold, target


def test_v33_checks_writer_constants_and_bounded_bindings(v33_rows) -> None:
    source, silver, gold, target = v33_rows
    assert composite._SOURCE_HASH_FIELD == SOURCE_HASH_FIELD
    assert composite._METADATA_FIELDS == METADATA_FIELDS
    assert silver["effective_class"] != target["effective_class"]
    assert (
        validate_composite_target_v33_bindings(
            [silver], [gold], [target], profile_sha256=_PROFILE
        )
        is None
    )
    assert (
        validate_composite_target_v33_silver_hashes(
            [source], [_sealed(silver)], [silver]
        )
        is None
    )


@pytest.mark.parametrize("field", COMPOSITE_CLASSIFICATION_V12_FIELDS)
def test_v33_rejects_any_gold_projection_drift(v33_rows, field: str) -> None:
    _, silver, gold, target = v33_rows
    gold[field] = "changed"
    with pytest.raises(ValueError, match=field):
        validate_composite_target_v33_bindings(
            [silver], [gold], [target], profile_sha256=_PROFILE
        )


@pytest.mark.parametrize("field", _V33)
def test_v33_rejects_inconsistent_retained_seed_fields(v33_rows, field: str) -> None:
    _, silver, gold, target = v33_rows
    silver[f"chembl.target.{field}"] = "incorrect"
    with pytest.raises(ValueError, match=f"seed classification differs: {field}"):
        validate_composite_target_v33_bindings(
            [silver], [gold], [target], profile_sha256=_PROFILE
        )


@pytest.mark.parametrize("field", _V33)
def test_v33_requires_complete_silver_classification(v33_rows, field: str) -> None:
    _, silver, gold, target = v33_rows
    del silver[field]
    with pytest.raises(ValueError, match="profile binding|incomplete"):
        validate_composite_target_v33_bindings(
            [silver], [gold], [target], profile_sha256=_PROFILE
        )


def test_v33_rejects_missing_gold_fields_even_when_silver_is_null(v33_rows) -> None:
    _, silver, gold, target = v33_rows
    assert silver["iuphar_type_name"] is None
    del gold["iuphar_type_name"]
    with pytest.raises(ValueError, match="iuphar_type_name"):
        validate_composite_target_v33_bindings(
            [silver], [gold], [target], profile_sha256=_PROFILE
        )


@pytest.mark.parametrize("digest", ["", "A" * 64, "0" * 63, None])
def test_v33_rejects_invalid_profile_digest(v33_rows, digest) -> None:
    _, silver, gold, target = v33_rows
    with pytest.raises(ValueError, match="profile_sha256"):
        validate_composite_target_v33_bindings(
            [silver], [gold], [target], profile_sha256=digest
        )


def test_v33_rejects_bad_target_and_profile_bindings(v33_rows) -> None:
    _, silver, gold, target = v33_rows
    with pytest.raises(ValueError, match="no matching candidate target"):
        validate_composite_target_v33_bindings(
            [silver],
            [gold],
            [{**target, "entity_id": "other"}],
            profile_sha256=_PROFILE,
        )
    with pytest.raises(ValueError, match="candidate target profile"):
        validate_composite_target_v33_bindings(
            [silver],
            [gold],
            [{**target, "target_class_profile_sha256": "2" * 64}],
            profile_sha256=_PROFILE,
        )
    with pytest.raises(ValueError, match="composite target profile"):
        validate_composite_target_v33_bindings(
            [{**silver, "target_class_profile_sha256": "2" * 64}],
            [gold],
            [target],
            profile_sha256=_PROFILE,
        )
    with pytest.raises(ValueError, match="owner"):
        validate_composite_target_v33_bindings(
            [{**silver, "target_classification_owner": "other"}],
            [gold],
            [target],
            profile_sha256=_PROFILE,
        )


def test_v33_rejects_ambiguous_ids_and_missing_current_rows(v33_rows) -> None:
    _, silver, gold, target = v33_rows
    with pytest.raises(ValueError, match="conflicting composite target identifiers"):
        validate_composite_target_v33_bindings(
            [{**silver, "chembl.target.target_id": "CHEMBL2"}],
            [gold],
            [target],
            profile_sha256=_PROFILE,
        )
    with pytest.raises(ValueError, match="duplicate candidate target identifier"):
        validate_composite_target_v33_bindings(
            [silver],
            [gold],
            [target, {**target, "entity_id": "other"}],
            profile_sha256=_PROFILE,
        )
    with pytest.raises(ValueError, match="cohorts differ"):
        validate_composite_target_v33_bindings(
            [silver],
            [{**gold, "_version": 1, "_is_current": False}],
            [target],
            profile_sha256=_PROFILE,
        )
    with pytest.raises(ValueError, match="Gold target identifier"):
        validate_composite_target_v33_bindings(
            [silver],
            [{**gold, "target_id": "CHEMBL2"}],
            [target],
            profile_sha256=_PROFILE,
        )


def test_v33_ignores_closed_gold_for_current_projection_only(v33_rows) -> None:
    _, silver, gold, target = v33_rows
    closed = {**gold, "_version": 1, "_is_current": False, "effective_class": "old"}
    current = {**gold, "_version": 2, "_is_current": True}
    validate_composite_target_v33_bindings(
        [silver], [current, closed], [target], profile_sha256=_PROFILE
    )
    with pytest.raises(
        ValueError, match="Silver/Gold classification differs: effective_class"
    ):
        validate_composite_target_v33_bindings(
            [silver],
            [current | {"effective_class": closed["effective_class"]}, closed],
            [target],
            profile_sha256=_PROFILE,
        )


def test_v33_bindings_reorder_rows_and_reject_duplicate_subjects(v33_rows) -> None:
    _, silver, gold, target = v33_rows
    silver2 = {**silver, "entity_id": "chembl:CHEMBL2", "target_id": "CHEMBL2"}
    gold2 = {**gold, "entity_id": "chembl:CHEMBL2", "target_id": "CHEMBL2"}
    target2 = {**target, "entity_id": "chembl:CHEMBL2", "target_id": "CHEMBL2"}
    validate_composite_target_v33_bindings(
        [silver, silver2], [gold2, gold], [target2, target], profile_sha256=_PROFILE
    )
    with pytest.raises(ValueError, match="duplicate composite target identifier"):
        validate_composite_target_v33_bindings(
            [silver, {**silver2, "target_id": "CHEMBL1"}],
            [gold, {**gold2, "target_id": "CHEMBL1"}],
            [target],
            profile_sha256=_PROFILE,
        )
    del target["effective_class"]
    with pytest.raises(ValueError, match="seed classification differs"):
        validate_composite_target_v33_bindings(
            [silver], [gold], [target], profile_sha256=_PROFILE
        )


@pytest.fixture
def replay_rows(tmp_path, monkeypatch, request):
    """Capture a real stage/adapter input using a synthetic software profile."""
    profile = _synthetic_profile(tmp_path)
    adapter = IupharTargetClassificationAdapter(profile, table_contract="3.3.0")
    real_classify = adapter.classify_record
    captured = []

    def classify(business_data, *, input_row_id, run_id, run_started_at):
        captured.append(TargetClassificationInput(input_row_id, business_data))
        return real_classify(
            business_data,
            input_row_id=input_row_id,
            run_id=run_id,
            run_started_at=run_started_at,
        )

    monkeypatch.setattr(adapter, "classify_record", classify)
    evidence = LocalTargetClassificationEvidenceStore(
        tmp_path / "evidence",
        mode="enrich",
        snapshot_manifest_sha256=adapter.snapshot_manifest_sha256,
        profile_sha256=adapter.profile_sha256,
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
    )
    session = TargetClassificationRunState(
        classifier=adapter,
        evidence=evidence,
        mode="enrich",
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
        occurrence_id_factory=lambda: "test-attempt",
    )
    stage = CompositeTargetClassification(session, table_contract="3.3.0")
    started = datetime(2026, 11, 16, tzinfo=UTC)
    joined = pl.DataFrame(
        [
            {
                "entity_id": "chembl:CHEMBL1",
                "target_id": "CHEMBL1",
                "chembl.target.target_type": "SINGLE PROTEIN",
                "chembl.target.pref_name": "Fixture",
                "chembl.target.taxonomy_id": "9606",
                "uniprot.idmapping.uniprot_accession": "P12345",
            }
        ]
    )
    if getattr(request, "param", None) == "full":
        joined = joined.with_columns(
            pl.lit("Enzyme").alias(
                "chembl.target_protein_classification.target_protein_class_name_L1"
            ),
            pl.lit('["3.4.21.5"]').alias("uniprot.protein.protein_ec_numbers"),
            pl.lit('[{"id":"KW-0645"}]').alias("uniprot.protein.keywords"),
        )
    silver = stage.apply(joined, run_id="fixture", started_at=started).to_dicts()
    return silver, captured, profile, started.isoformat()


def test_v33_replays_actual_classifier_input_without_publishing_evidence(replay_rows):
    silver, inputs, profile, started = replay_rows
    assert silver[0]["target_classification_completeness"] == "limited"
    validate_composite_target_v33_classifier_replay(
        silver, inputs, profile=profile, run_id="fixture", run_started_at=started
    )


@pytest.mark.parametrize("replay_rows", ["full"], indirect=True)
def test_v33_replays_full_completeness_metadata_from_the_real_stage(replay_rows):
    silver, inputs, profile, started = replay_rows
    assert silver[0]["target_classification_completeness"] == "full"
    assert silver[0]["target_classification_absent_features"] == "[]"
    validate_composite_target_v33_classifier_replay(
        silver, inputs, profile=profile, run_id="fixture", run_started_at=started
    )


def test_v33_replay_checks_populated_extended_reference(tmp_path):
    from dataclasses import replace

    from tests.unit.infrastructure.adapters.iuphar.test_target_classification import (
        _business,
        _exact_scope_reference,
        _profile,
    )

    profile = replace(
        _profile(tmp_path),
        extended_reference=_exact_scope_reference("synthetic-snapshot"),
    )
    bundle = feature_bundle(_business(), {})
    business = bundle["business"]
    input_row = TargetClassificationInput("composite.target:CHEMBL1", business)
    started = "2026-11-16T00:00:00+00:00"
    result = IupharTargetClassificationAdapter(
        profile, table_contract="3.3.0"
    ).classify_record(
        business,
        input_row_id=input_row.input_row_id,
        run_id="fixture.composite-target-classification",
        run_started_at=started,
    )
    silver = {
        "entity_id": "chembl:CHEMBL1",
        "target_id": "CHEMBL1",
        **empty_output(bundle["completeness"], bundle["absent"]),
        **result.projection,
    }
    assert silver["iuphar_family_id"] == "471"
    assert silver["iuphar_family_name"] == "Kinases"
    assert silver["iuphar_type_name"] == "Enzyme"
    assert silver["iuphar_type_index"] == "1-01"
    kwargs = {"profile": profile, "run_id": "fixture", "run_started_at": started}
    validate_composite_target_v33_classifier_replay([silver], [input_row], **kwargs)
    for field in (
        "iuphar_family_id",
        "iuphar_family_name",
        "iuphar_type_name",
        "iuphar_type_index",
    ):
        with pytest.raises(ValueError, match=f"classifier replay differs: {field}"):
            validate_composite_target_v33_classifier_replay(
                [{**silver, field: "wrong"}], [input_row], **kwargs
            )


@pytest.mark.parametrize("field", _V33)
def test_v33_replay_rejects_each_tampered_projection(replay_rows, field):
    silver, inputs, profile, started = replay_rows
    silver[0][field] = "tampered"
    with pytest.raises(ValueError, match="classifier replay differs|profile binding"):
        validate_composite_target_v33_classifier_replay(
            silver, inputs, profile=profile, run_id="fixture", run_started_at=started
        )


def test_v33_replay_rejects_missing_saved_effective_class(replay_rows):
    silver, inputs, profile, started = replay_rows
    del silver[0]["effective_class"]
    with pytest.raises(
        ValueError,
        match="^composite classifier projection is incomplete: effective_class$",
    ):
        validate_composite_target_v33_classifier_replay(
            silver, inputs, profile=profile, run_id="fixture", run_started_at=started
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("target_classification_completeness", "full"),
        ("target_classification_completeness", None),
        ("target_classification_absent_features", "[]"),
        ("target_classification_absent_features", None),
    ],
)
def test_v33_replay_rejects_invalid_feature_completeness(replay_rows, field, value):
    silver, inputs, profile, started = replay_rows
    silver[0][field] = value
    with pytest.raises(ValueError, match="completeness metadata"):
        validate_composite_target_v33_classifier_replay(
            silver, inputs, profile=profile, run_id="fixture", run_started_at=started
        )


@pytest.mark.parametrize(
    "bad_origins", [None, [], [{"feature_id": "ec", "present": 1}]]
)
def test_v33_replay_rejects_missing_or_invalid_feature_origins(
    replay_rows, bad_origins
):
    silver, inputs, profile, started = replay_rows
    input_row = inputs[0]
    bad_input = TargetClassificationInput(
        input_row.input_row_id,
        {**input_row.business_data, "feature_origins": bad_origins},
    )
    with pytest.raises(ValueError, match="feature origins are incomplete"):
        validate_composite_target_v33_classifier_replay(
            silver,
            [bad_input],
            profile=profile,
            run_id="fixture",
            run_started_at=started,
        )


def test_v33_replay_rejects_ambiguous_or_unbound_inputs(replay_rows):
    silver, inputs, profile, started = replay_rows
    kwargs = {"profile": profile, "run_id": "fixture", "run_started_at": started}
    with pytest.raises(ValueError, match="input cohort"):
        validate_composite_target_v33_classifier_replay(silver, [], **kwargs)
    with pytest.raises(ValueError, match="duplicate composite classifier"):
        validate_composite_target_v33_classifier_replay(silver, inputs * 2, **kwargs)
    wrong = TargetClassificationInput(inputs[0].input_row_id, {"target_id": "CHEMBL2"})
    with pytest.raises(ValueError, match="input target differs"):
        validate_composite_target_v33_classifier_replay(silver, [wrong], **kwargs)
    with pytest.raises(ValueError, match="timestamp"):
        validate_composite_target_v33_classifier_replay(
            silver, inputs, profile=profile, run_id="fixture", run_started_at=""
        )
    with pytest.raises(ValueError, match="timestamp"):
        validate_composite_target_v33_classifier_replay(
            silver, inputs, profile=profile, run_id="fixture", run_started_at="badTtime"
        )


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("content_hash", "f" * 64, "content hash"),
        ("content_hash", "INVALID", "content_hash"),
        ("pref_name", "tampered", "hash inputs differ"),
        ("effective_class", "tampered", "hash inputs differ"),
        (SOURCE_HASH_FIELD, "b" * 64, "source hash binding"),
        ("target_classification_owner", "other", "owner"),
    ],
)
def test_v33_rejects_tampered_hash_inputs(v33_rows, field, value, message) -> None:
    source, silver, _, _ = v33_rows
    with pytest.raises(ValueError, match=message):
        validate_composite_target_v33_silver_hashes(
            [source], [_sealed(silver)], [{**silver, field: value}]
        )


def test_v33_requires_nullable_columns_to_be_sealed_before_hashing(v33_rows) -> None:
    source, silver, _, _ = v33_rows
    padding = {
        name: None
        for name, column in CompositeTargetGoldSchema.to_schema().columns.items()
        if column.nullable and not name.startswith("_") and name not in silver
    }
    assert {"description", "taxonomy_id"} <= padding.keys()
    padded = {**silver, **padding}
    for unsealed in (padded, _writer_hash(padded), {**silver, "description": None}):
        with pytest.raises(ValueError, match="hash inputs differ"):
            validate_composite_target_v33_silver_hashes(
                [source], [_sealed(silver)], [unsealed]
            )

    materialized = {**padded, "taxonomy_id": 9606.0}
    sealed = _sealed(materialized)
    persisted = _writer_hash(materialized)
    validate_composite_target_v33_silver_hashes([source], [sealed], [persisted])
    for invalid in (
        {**persisted, "taxonomy_id": 9606},
        {**persisted, "unknown_alias": None},
        {**persisted, "description": ""},
        {key: value for key, value in persisted.items() if key != "description"},
    ):
        with pytest.raises(ValueError, match="hash inputs differ"):
            validate_composite_target_v33_silver_hashes([source], [sealed], [invalid])
    with pytest.raises(ValueError, match="content hash"):
        validate_composite_target_v33_silver_hashes([source], [sealed], [materialized])


def test_v33_rejects_forged_but_rehashed_source_anchor(v33_rows) -> None:
    source, silver, _, _ = v33_rows
    forged = _writer_hash({**silver, SOURCE_HASH_FIELD: "b" * 64})
    with pytest.raises(ValueError, match="source hash binding"):
        validate_composite_target_v33_silver_hashes(
            [source], [_sealed(forged)], [forged]
        )


def test_v33_checks_replayed_anchor_not_previous_classified_hash(v33_rows) -> None:
    _, silver, _, _ = v33_rows
    source = {**silver, "content_hash": "b" * 64}
    validate_composite_target_v33_silver_hashes([source], [_sealed(silver)], [silver])
    del source[SOURCE_HASH_FIELD]
    with pytest.raises(ValueError, match="lacks source hash provenance"):
        validate_composite_target_v33_silver_hashes(
            [source], [_sealed(silver)], [silver]
        )


def test_v33_rejects_missing_hash_inputs_and_unbound_source(v33_rows) -> None:
    source, silver, _, _ = v33_rows
    sealed = _sealed(silver)
    del silver["iuphar_type_index"]
    with pytest.raises(ValueError, match="incomplete"):
        validate_composite_target_v33_silver_hashes([source], [sealed], [silver])
    source["content_hash"] = None
    with pytest.raises(ValueError, match="source hash anchor"):
        validate_composite_target_v33_silver_hashes([source], [sealed], [silver])


def test_v33_rejects_rehashed_omitted_business_input(v33_rows) -> None:
    source, silver, _, _ = v33_rows
    sealed = _sealed(silver)
    del silver["pref_name"]
    forged = _writer_hash(silver)
    with pytest.raises(ValueError, match="hash inputs differ"):
        validate_composite_target_v33_silver_hashes([source], [sealed], [forged])


@pytest.mark.asyncio
async def test_v33_real_delta_silver_and_gold_writer_projection(
    v33_rows, tmp_path
) -> None:
    source, silver, _, target = v33_rows
    silver_path = tmp_path / "silver"
    write_deltalake(
        silver_path, coerce_null_types_for_delta(pa.Table.from_pylist([silver]))
    )
    saved_silver = DeltaTable(silver_path).to_pyarrow_table().to_pylist()
    writer = GoldWriter(base_path=tmp_path / "gold", logger=NoOpLogger())
    await writer.write_gold_merged(
        "composite/target", [silver], schema=CompositeTargetGoldSchemaV120
    )
    saved_gold = (
        DeltaTable(tmp_path / "gold/composite/target").to_pyarrow_table().to_pylist()
    )
    assert "content_hash" not in saved_gold[0]
    assert SOURCE_HASH_FIELD not in saved_gold[0]
    validate_composite_target_v33_silver_hashes(
        [source], [_sealed(silver)], saved_silver
    )
    validate_composite_target_v33_bindings(
        saved_silver, saved_gold, [target], profile_sha256=_PROFILE
    )

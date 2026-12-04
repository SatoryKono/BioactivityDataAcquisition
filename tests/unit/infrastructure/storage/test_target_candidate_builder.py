"""Frozen candidate construction preserves each layer and refuses input drift."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pytest
import yaml
from deltalake import DeltaTable, write_deltalake
from pandera.pandas import DataFrameModel
from pandera.typing import Series

from bioetl.infrastructure.storage import target_candidates as builder
from bioetl.infrastructure.storage import target_migration_validation as validation
from bioetl.infrastructure.storage.target_candidate_qualification import (
    verify_qualification_frozen_binding,
)
from bioetl.infrastructure.storage.delta.schema_ops import coerce_null_types_for_delta
from bioetl.infrastructure.storage.target_migration_row_ops import scoped_target_hash
from bioetl.infrastructure.storage.target_classification_migration import (
    TargetMigrationPaths,
)
from bioetl.infrastructure.storage.target_migration_classification_checks import (
    classification_fields,
    classification_input,
)
from bioetl.infrastructure.storage.target_migration_physical import (
    validate_physical_projection,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
)
from bioetl.infrastructure.schemas.silver_chembl_core import CHEMBL_TARGET_SCHEMA
from iuphar_target_class.stage0.io import sha256_file
from iuphar_target_class.stage0.io import canonical_json_bytes
from tests.unit.infrastructure.storage.test_target_migration_admission import (
    _old_row,
    _gold,
    _synthetic_profile,
)

pytestmark = pytest.mark.unit


@pytest.fixture(params=[False, True], ids=["plain-gold", "scd-gold"])
def source_bundle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request):
    root = Path(__file__).resolve().parents[4]
    config = yaml.safe_load((root / "configs/entities/chembl/target.yaml").read_bytes())
    fields = tuple(config["hash_policy"]["hash_policy"]["include_fields"])
    canonical = tmp_path / "config.yaml"
    canonical.write_text(yaml.safe_dump(config), encoding="utf-8")
    deployment = tmp_path / "deployment.yaml"
    config["pipeline"]["target_classification"] = {
        "mode": "enrich",
        "snapshot_manifest": "profile.json",
        "snapshot_manifest_sha256": "a" * 64,
    }
    deployment.write_text(yaml.safe_dump(config), encoding="utf-8")
    paths = TargetMigrationPaths(
        tmp_path,
        tmp_path / "silver",
        tmp_path / "gold",
        tmp_path / "assay",
        canonical,
        tmp_path / "new-silver",
        tmp_path / "new-gold",
        deployment,
        tmp_path / "backup",
    )
    rows = [_old_row("CHEMBL1", fields), _old_row("CHEMBL2", fields)]
    write_deltalake(
        str(paths.silver), pa.Table.from_pylist(rows, schema=CHEMBL_TARGET_SCHEMA)
    )
    gold_row = _gold(rows[0])
    if request.param:
        gold_row.update(
            _valid_from=datetime(2026, 11, 16, tzinfo=UTC),
            _valid_to=None,
            _is_current=True,
            _version=1,
        )
    write_deltalake(
        str(paths.gold),
        coerce_null_types_for_delta(pa.Table.from_pylist([gold_row])),
    )
    write_deltalake(str(paths.assay), pa.table({"target_id": ["CHEMBL1", None]}))
    profile = _synthetic_profile(tmp_path)
    monkeypatch.setattr(
        builder, "_load_candidate_profile", lambda *_args, **_kwargs: profile
    )
    monkeypatch.setattr(
        validation, "_load_candidate_profile", lambda *_args, **_kwargs: profile
    )
    binding = TargetDeploymentBinding(
        str(canonical.resolve()),
        sha256_file(canonical),
        sha256_file(deployment),
        str(paths.silver.resolve()),
        str(paths.gold.resolve()),
        profile.profile_sha256,
        "d" * 64,
    )
    freeze = tmp_path / "frozen-inputs.json"
    builder.freeze_target_inputs(paths, legacy_include_fields=fields, output=freeze)
    request = builder.TargetCandidateBuildRequest(
        paths,
        freeze,
        sha256_file(freeze),
        tmp_path / "build",
        fields,
        "synthetic-builder",
        "2026-11-16T00:00:00Z",
        binding,
    )
    return request


def test_qualification_binds_real_migration_freeze(source_bundle):
    request = source_bundle
    pin = SimpleNamespace(
        frozen_inputs=request.input_manifest,
        frozen_inputs_sha256=request.input_manifest_sha256,
    )
    verify_qualification_frozen_binding(
        request.paths.workspace, request.paths.silver, pin
    )
    document = json.loads(request.input_manifest.read_bytes())
    document["inputs"]["silver"]["version"] += 1
    request.input_manifest.write_bytes(canonical_json_bytes(document))
    pin.frozen_inputs_sha256 = sha256_file(request.input_manifest)
    with pytest.raises(ValueError, match="differs from frozen migration inputs"):
        verify_qualification_frozen_binding(
            request.paths.workspace, request.paths.silver, pin
        )


def test_frozen_rows_build_real_candidates_and_pass_validator(source_bundle):
    request = source_bundle
    original = {
        name: builder._tree_hashes(getattr(request.paths, name))
        for name in ("silver", "gold", "assay", "config")
    }
    report = builder.build_target_candidates(request)
    assert report["status"] == "complete"
    assert len(validation._read_delta(request.paths.candidate_silver)) == 2
    assert len(validation._read_delta(request.paths.candidate_gold)) == 1
    for name, digest in original.items():
        assert builder._tree_hashes(getattr(request.paths, name)) == digest
    assert (request.output_dir / "build-manifest.json").is_file()
    assert (
        validation.validate_target_candidate(
            request.paths.checked(), request.legacy_include_fields
        )["fk_closure"]
        == "PASS"
    )


def test_v33_candidate_uses_v33_schema_and_hash(source_bundle):
    request = source_bundle
    config = yaml.safe_load(request.paths.candidate_config.read_text(encoding="utf-8"))
    config["pipeline"]["target_classification"]["table_contract"] = "3.3.0"
    request.paths.candidate_config.write_text(yaml.safe_dump(config), encoding="utf-8")
    request = replace(
        request,
        deployment=replace(
            request.deployment,
            deployment_config_sha256=sha256_file(request.paths.candidate_config),
        ),
    )

    report = builder.build_target_candidates(request)

    assert report["validation"]["fk_closure"] == "PASS"
    fields = (
        *request.legacy_include_fields,
        *validation.classification_fields("3.3.0"),
    )
    for layer in ("candidate_silver", "candidate_gold"):
        for row in validation._read_delta(getattr(request.paths, layer)):
            assert row["content_hash"] == scoped_target_hash(
                row, fields, validation.target_v33_normalization_profile()
            )


def test_v33_candidate_rejects_unvalidated_annotation_before_hash_or_write(
    source_bundle, monkeypatch: pytest.MonkeyPatch
):
    from bioetl.infrastructure.adapters.iuphar import adapter as adapter_module
    from bioetl.infrastructure.storage import target_migration_classification_checks

    request = source_bundle
    config = yaml.safe_load(request.paths.candidate_config.read_text(encoding="utf-8"))
    config["pipeline"]["target_classification"]["table_contract"] = "3.3.0"
    request.paths.candidate_config.write_text(yaml.safe_dump(config), encoding="utf-8")
    request = replace(
        request,
        deployment=replace(
            request.deployment,
            deployment_config_sha256=sha256_file(request.paths.candidate_config),
        ),
    )
    classify = adapter_module.classify_batch

    def inject_unvalidated_annotation(*args, **kwargs):
        batch = classify(*args, **kwargs)
        row = batch.rows[0]
        row = replace(row, result=replace(row.result, iuphar_family_id="471"))
        return replace(batch, rows=(row, *batch.rows[1:]))

    def fail_if_hashed(*args, **kwargs):
        pytest.fail("candidate hashed before semantic validation")

    monkeypatch.setattr(adapter_module, "classify_batch", inject_unvalidated_annotation)
    monkeypatch.setattr(
        target_migration_classification_checks, "scoped_target_hash", fail_if_hashed
    )
    with pytest.raises(ValueError, match="reference validation unavailable"):
        builder.build_target_candidates(request)

    assert not request.paths.candidate_silver.exists()
    assert not request.paths.candidate_gold.exists()


@pytest.mark.parametrize("forge", [False, True], ids=["member", "non-member"])
def test_v33_candidate_validates_reference_membership_before_hash_or_write(
    source_bundle, monkeypatch: pytest.MonkeyPatch, forge: bool
):
    from bioetl.infrastructure.adapters.iuphar import adapter as adapter_module
    from bioetl.infrastructure.storage import target_migration_classification_checks
    from tests.unit.infrastructure.adapters.iuphar.test_target_classification import (
        _exact_scope_reference,
    )

    request = source_bundle
    config = yaml.safe_load(request.paths.candidate_config.read_text(encoding="utf-8"))
    config["pipeline"]["target_classification"]["table_contract"] = "3.3.0"
    request.paths.candidate_config.write_text(yaml.safe_dump(config), encoding="utf-8")
    request = replace(
        request,
        deployment=replace(
            request.deployment,
            deployment_config_sha256=sha256_file(request.paths.candidate_config),
        ),
    )
    profile = builder._load_candidate_profile()
    profile = replace(
        profile,
        extended_reference=_exact_scope_reference(
            profile.snapshot.snapshot.snapshot_id
        ),
    )
    monkeypatch.setattr(builder, "_load_candidate_profile", lambda *_a, **_kw: profile)
    monkeypatch.setattr(
        validation, "_load_candidate_profile", lambda *_a, **_kw: profile
    )

    if forge:
        classify = adapter_module.classify_batch

        def inject_non_member(*args, **kwargs):
            batch = classify(*args, **kwargs)
            row = batch.rows[0]
            row = replace(row, result=replace(row.result, iuphar_family_id="999"))
            return replace(batch, rows=(row, *batch.rows[1:]))

        def fail_if_hashed(*args, **kwargs):
            pytest.fail("candidate hashed before reference membership validation")

        monkeypatch.setattr(adapter_module, "classify_batch", inject_non_member)
        monkeypatch.setattr(
            target_migration_classification_checks, "scoped_target_hash", fail_if_hashed
        )
        with pytest.raises(ValueError, match="reference projection is not accepted"):
            builder.build_target_candidates(request)
        assert not request.paths.candidate_silver.exists()
        assert not request.paths.candidate_gold.exists()
    else:
        assert builder.build_target_candidates(request)["status"] == "complete"
        rows = validation._read_delta(request.paths.candidate_silver)
        assert any(row["iuphar_family_id"] == "471" for row in rows)


def test_v31_refresh_preserves_history_and_ignores_old_classification(
    source_bundle, monkeypatch: pytest.MonkeyPatch
):
    initial = source_bundle
    builder.build_target_candidates(initial)
    root = initial.paths.workspace
    paths = replace(
        initial.paths,
        silver=root / "refresh-source-silver",
        gold=root / "refresh-source-gold",
        candidate_silver=root / "refresh-candidate-silver",
        candidate_gold=root / "refresh-candidate-gold",
    )
    columns = validation.classification_fields("3.1.0")
    fields = (*initial.legacy_include_fields, *columns)
    hash_profile = validation.target_v31_normalization_profile()

    def stale(row):
        updated = {**row, "iuphar_target_id": "stale-provider-id"}
        updated["content_hash"] = scoped_target_hash(updated, fields, hash_profile)
        return updated

    silver = [
        stale(row) for row in validation._read_delta(initial.paths.candidate_silver)
    ]
    gold = [stale(row) for row in validation._read_delta(initial.paths.candidate_gold)]
    if "_is_current" in gold[0]:
        closed = {**gold[0], "_is_current": False, "_valid_to": "2026-11-17T00:00:00Z"}
        gold = [closed, {**gold[0], "_version": 2}]
    builder._write_layer(
        paths.silver, initial.paths.candidate_silver, silver, refresh_v31=True
    )
    builder._write_layer(
        paths.gold, initial.paths.candidate_gold, gold, refresh_v31=True
    )
    for source in (paths.silver, paths.gold):
        table = DeltaTable(str(source))
        table.alter.set_table_properties({"delta.checkpointInterval": "1"})
        DeltaTable(str(source)).create_checkpoint()
    new_profile = replace(
        builder._load_candidate_profile(paths.checked()), profile_sha256="b" * 64
    )
    monkeypatch.setattr(
        builder, "_load_candidate_profile", lambda *_a, **_k: new_profile
    )
    monkeypatch.setattr(
        validation, "_load_candidate_profile", lambda *_a, **_k: new_profile
    )
    frozen = root / "refresh-frozen.json"
    builder.freeze_target_inputs(
        paths,
        legacy_include_fields=initial.legacy_include_fields,
        output=frozen,
        source_profile="V31",
    )
    binding = replace(
        initial.deployment,
        silver_path=str(paths.silver),
        gold_path=str(paths.gold),
        profile_sha256=new_profile.profile_sha256,
    )
    request = replace(
        initial,
        paths=paths,
        input_manifest=frozen,
        input_manifest_sha256=sha256_file(frozen),
        output_dir=root / "refresh-build",
        deployment=binding,
        source_profile="V31",
    )
    report = builder.build_target_candidates(request)
    assert report["validation"]["fk_closure"] == "PASS"
    for original, candidate in (
        (paths.silver, paths.candidate_silver),
        (paths.gold, paths.candidate_gold),
    ):
        old = DeltaTable(str(original))
        new = DeltaTable(str(candidate))
        assert new.metadata().id == old.metadata().id
        assert new.version() == old.version() + 1
        before = validation._by_id(validation._read_delta(original))
        after = validation._by_id(validation._read_delta(candidate))
        historical = DeltaTable(str(candidate), version=old.version())
        assert validation._by_id(historical.to_pyarrow_table().to_pylist()) == before
        assert before.keys() == after.keys()
        for key, row in after.items():
            if row.get("_is_current") is False:
                assert row == before[key]
            else:
                assert row["target_class_profile_sha256"] == new_profile.profile_sha256
                assert row["iuphar_target_id"] != "stale-provider-id"


def test_v32_candidate_persists_details_and_revalidates_them(source_bundle):
    request = source_bundle
    config_path = request.paths.candidate_config
    config = yaml.safe_load(config_path.read_bytes())
    config["pipeline"]["target_classification"]["table_contract"] = "3.2.0"
    config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
    frozen = request.input_manifest.with_name("frozen-v32.json")
    builder.freeze_target_inputs(
        request.paths,
        legacy_include_fields=request.legacy_include_fields,
        output=frozen,
    )
    request = replace(
        request,
        input_manifest=frozen,
        input_manifest_sha256=sha256_file(frozen),
        deployment=replace(
            request.deployment, deployment_config_sha256=sha256_file(config_path)
        ),
    )

    report = builder.build_target_candidates(request)
    assert report["status"] == "complete"
    silver = validation._read_delta(request.paths.candidate_silver)
    gold = validation._read_delta(request.paths.candidate_gold)
    assert silver[0]["local_rule_ids"] is not None
    assert (
        gold[0]["classification_evidence_refs"]
        == silver[0]["classification_evidence_refs"]
    )
    gold[0]["local_rule_ids"] = None
    with pytest.raises(
        ValueError, match="candidate classification differs.*local_rule_ids"
    ):
        validation._verify_source_classifications(
            {"silver": silver, "gold": gold},
            builder._load_candidate_profile({}),
            "3.2.0",
        )


def test_restored_v32_rows_accept_only_the_selected_classification_fields():
    fields = validation.classification_fields("3.2.0")
    restored = {"target_id": "CHEMBL1", "content_hash": "original"}
    current = {**restored, **dict.fromkeys(fields), "content_hash": "candidate"}
    validation._assert_restored_values("CHEMBL1", restored, current, contract="3.2.0")
    with pytest.raises(ValueError, match="gained unexpected fields"):
        validation._assert_restored_values(
            "CHEMBL1", restored, current, contract="3.1.0"
        )
    with pytest.raises(ValueError, match="gained unexpected fields"):
        validation._assert_restored_values(
            "CHEMBL1", restored, {**current, "foreign": None}, contract="3.2.0"
        )
    with pytest.raises(ValueError, match="restored target changed"):
        validation._assert_restored_values(
            "CHEMBL1", restored, {**current, "target_id": "CHEMBL2"}, contract="3.2.0"
        )


def test_restored_v33_rows_accept_extended_fields_but_not_unknown_contracts():
    restored = {"target_id": "CHEMBL1", "content_hash": "original"}
    current = {
        **restored,
        **dict.fromkeys(validation.classification_fields("3.2.0")),
        "iuphar_family_name": "Family",
        "iuphar_family_id": "001",
        "iuphar_type_name": "Type",
        "iuphar_type_index": "3-02",
    }
    validation._assert_restored_values("CHEMBL1", restored, current, contract="3.3.0")
    with pytest.raises(ValueError, match="gained unexpected fields"):
        validation._assert_restored_values(
            "CHEMBL1", restored, current, contract="3.2.0"
        )
    with pytest.raises(ValueError, match="unknown target table contract"):
        validation.classification_fields("3.4.0")


def test_fresh_classification_excludes_all_prior_derived_versions() -> None:
    fields = classification_fields("3.3.0")
    assert len(fields) == 24
    row = {"target_id": "CHEMBL1", **dict.fromkeys(fields, "prior")}
    assert classification_input(row, classification_fields("3.1.0")) == {
        "target_id": "CHEMBL1"
    }
    with pytest.raises(ValueError, match="unknown target table contract"):
        classification_fields("9.9.9")


def test_restored_v33_rows_accept_all_classification_fields():
    fields = validation.classification_fields("3.3.0")
    assert len(fields) == 24
    restored = {"target_id": "CHEMBL1", "content_hash": "original"}
    current = {**restored, **dict.fromkeys(fields), "content_hash": "candidate"}
    validation._assert_restored_values("CHEMBL1", restored, current, contract="3.3.0")
    with pytest.raises(ValueError, match="gained unexpected fields"):
        validation._assert_restored_values(
            "CHEMBL1", restored, current, contract="3.2.0"
        )


def test_source_drift_refuses_before_any_candidate_write(source_bundle):
    request = source_bundle
    (request.paths.silver / "unexpected-writer.txt").write_text("new bytes")
    with pytest.raises(ValueError, match="sources differ"):
        builder.build_target_candidates(request)
    assert not request.paths.candidate_silver.exists()
    assert not request.output_dir.exists()


def test_freeze_rejects_linked_delta_data_file(source_bundle):
    request = source_bundle
    data = next(request.paths.silver.glob("*.parquet"))
    real = data.with_name("original.parquet")
    data.rename(real)
    data.symlink_to(real.name)
    with pytest.raises(ValueError, match="linked Delta data-file paths"):
        builder.freeze_target_inputs(
            request.paths,
            legacy_include_fields=request.legacy_include_fields,
            output=request.paths.workspace / "linked-inputs.json",
        )


def test_changed_input_manifest_cannot_be_rebound_silently(source_bundle):
    request = replace(source_bundle, input_manifest_sha256="f" * 64)
    with pytest.raises(ValueError, match="manifest digest"):
        builder.build_target_candidates(request)
    assert not request.paths.candidate_gold.exists()


def test_failed_build_occurrence_is_not_overwritten(source_bundle):
    request = source_bundle
    request.output_dir.mkdir()
    (request.output_dir / "preserved.txt").write_text("keep")
    with pytest.raises(ValueError, match="occurrence already exists"):
        builder.build_target_candidates(request)
    assert (request.output_dir / "preserved.txt").read_text() == "keep"


@pytest.mark.parametrize("name", ["candidate_silver", "candidate_gold"])
@pytest.mark.parametrize("nested", [False, True])
def test_build_evidence_cannot_overlap_candidate_tables(source_bundle, name, nested):
    path = getattr(source_bundle.paths, name)
    request = replace(source_bundle, output_dir=path / "evidence" if nested else path)
    with pytest.raises(ValueError, match="overlaps a preserved resource"):
        builder.build_target_candidates(request)
    assert not path.exists()


class _PhysicalShapeSchema(DataFrameModel):
    target_id: Series[str]


@pytest.mark.parametrize("source", ["3.1.0", "3.2.0"])
def test_v33_physical_projection_requires_complete_source_and_destination(source):
    old = {"target_id": "CHEMBL1", **dict.fromkeys(classification_fields(source))}
    new = {**old, **dict.fromkeys(classification_fields("3.3.0"))}
    result = validate_physical_projection(
        "silver", _PhysicalShapeSchema, [old], [new], "3.3.0", source_contract=source
    )
    assert result["policy_id"] == f"target_v3{source[2]}_to_v33_physical_v1"

    incomplete = dict(old)
    del incomplete[classification_fields(source)[0]]
    with pytest.raises(ValueError, match="source physical columns"):
        validate_physical_projection(
            "silver",
            _PhysicalShapeSchema,
            [incomplete],
            [new],
            "3.3.0",
            source_contract=source,
        )
    partial = dict(new)
    del partial[classification_fields("3.3.0")[-1]]
    with pytest.raises(ValueError, match="candidate physical columns"):
        validate_physical_projection(
            "silver",
            _PhysicalShapeSchema,
            [old],
            [partial],
            "3.3.0",
            source_contract=source,
        )

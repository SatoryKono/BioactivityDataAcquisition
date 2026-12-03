"""Public comparison checks for isolated composite target snapshots."""

from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pytest
from deltalake import write_deltalake

from bioetl.infrastructure.storage import target_migration_validation as validation
from bioetl.infrastructure.storage.target_migration_composite_validation import (
    validate_composite_target_comparison,
)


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
    source = [{**row(), "target_id": target}]
    validate_composite_target_comparison(source, source)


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


@pytest.fixture
def isolated_standalone_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate composite integration; standalone has its own admission tests."""
    monkeypatch.setattr(
        validation,
        "_load_candidate_profile",
        lambda *a, **k: SimpleNamespace(profile_sha256="digest"),
    )
    monkeypatch.setattr(validation, "_candidate_table_contract", lambda *a: "3.3.0")
    monkeypatch.setattr(
        validation, "_candidate_source_policy", lambda *a: (True, False)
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


def test_public_validation_compares_real_delta_snapshots_and_rejects_history(
    tmp_path: Path, isolated_standalone_validation: None
) -> None:
    paths = {
        name: tmp_path / name
        for name in (
            "composite_silver",
            "candidate_composite_silver",
            "composite_gold",
            "candidate_composite_gold",
        )
    }
    silver = [row()]
    gold = [{**row(), "_version": 1, "_is_current": False}]
    for name, path in paths.items():
        write_deltalake(
            str(path), pa.Table.from_pylist(gold if "gold" in name else silver)
        )

    report = validation.validate_target_candidate(paths, ("target_id",))
    assert (
        "semantics and hashes not verified"
        in report["composite_partial_comparison"]["scope"]
    )
    write_deltalake(
        str(paths["candidate_composite_silver"]),
        pa.Table.from_pylist([{**silver[0], "pref_name": "corrupted"}]),
        mode="overwrite",
    )
    with pytest.raises(ValueError, match="pref_name"):
        validation.validate_target_candidate(paths, ("target_id",))
    write_deltalake(
        str(paths["candidate_composite_silver"]),
        pa.Table.from_pylist(silver),
        mode="overwrite",
    )
    write_deltalake(
        str(paths["candidate_composite_gold"]),
        pa.Table.from_pylist([{**gold[0], "content_hash": "corrupted"}]),
        mode="overwrite",
    )
    with pytest.raises(ValueError, match="content_hash"):
        validation.validate_target_candidate(paths, ("target_id",))


def test_public_validation_requires_all_composite_paths(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="all four composite paths"):
        validation.validate_target_candidate({"composite_silver": tmp_path}, ())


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

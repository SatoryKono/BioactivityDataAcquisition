"""Frozen historical hash checks, independent of transition admission."""

import pytest

from bioetl.infrastructure.storage import target_migration_validation as validation
from bioetl.infrastructure.storage.target_classification_migration_state import (
    resolve_target_migration_transition,
)
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v31_normalization_profile,
    target_v32_normalization_profile,
    target_v33_normalization_profile,
)
from bioetl.infrastructure.storage.target_migration_row_ops import scoped_target_hash
from bioetl.infrastructure.storage.target_migration_validation import (
    _verify_v33_closed_gold_history,
    classification_fields,
)


@pytest.mark.parametrize(
    ("version", "contract", "factory"),
    [
        ("V31", "3.1.0", target_v31_normalization_profile),
        ("V32", "3.2.0", target_v32_normalization_profile),
    ],
)
def test_closed_history_preserves_old_policy(version, contract, factory):
    fields = ("target_id", *classification_fields(contract))
    old = dict.fromkeys(classification_fields(contract))
    old.update(
        target_id="CHEMBL1",
        entity_id="x",
        _version=1,
        _is_current=False,
        _valid_from="2020-01-01T00:00:00Z",
        _valid_to="2021-01-01T00:00:00Z",
    )
    old["content_hash"] = scoped_target_hash(old, fields, factory())
    new = {
        **old,
        **dict.fromkeys(
            set(classification_fields("3.3.0")) - set(classification_fields(contract))
        ),
    }
    _verify_v33_closed_gold_history([old], [new], ("target_id",), version)
    bad = {**new, "content_hash": "bad"}
    with pytest.raises(ValueError):
        _verify_v33_closed_gold_history([old], [bad], ("target_id",), version)
    bad_old = {**old, "content_hash": "bad"}
    with pytest.raises(ValueError, match="source hash"):
        _verify_v33_closed_gold_history(
            [bad_old], [{**new, "content_hash": "bad"}], ("target_id",), version
        )
    added = set(classification_fields("3.3.0")) - set(classification_fields(contract))
    with pytest.raises(ValueError, match="provenance"):
        _verify_v33_closed_gold_history(
            [old], [{**new, next(iter(added)): "invented"}], ("target_id",), version
        )


@pytest.mark.parametrize(
    "version,contract,factory",
    [
        ("V31", "3.1.0", target_v31_normalization_profile),
        ("V32", "3.2.0", target_v32_normalization_profile),
    ],
)
def test_layer_validates_source_and_destination_hashes(
    monkeypatch, version, contract, factory
):
    source_fields = ("target_id", *classification_fields(contract))
    destination_fields = ("target_id", *classification_fields("3.3.0"))
    base = dict.fromkeys(classification_fields(contract))
    base.update(target_id="CHEMBL1", entity_id="x", _valid_from="2020-01-01T00:00:00Z")
    closed = {
        **base,
        "_version": 1,
        "_is_current": False,
        "_valid_to": "2021-01-01T00:00:00Z",
        "target_class_profile_sha256": "old",
    }
    current = {
        **base,
        "_version": 2,
        "_is_current": True,
        "_valid_to": None,
        "target_class_profile_sha256": "old",
    }
    for row in (closed, current):
        row["content_hash"] = scoped_target_hash(row, source_fields, factory())
    extra = dict.fromkeys(
        set(classification_fields("3.3.0")) - set(classification_fields(contract))
    )
    new_closed = {**closed, **extra}
    new_current = {**current, **extra, "target_class_profile_sha256": "new"}
    new_current["content_hash"] = scoped_target_hash(
        new_current, destination_fields, target_v33_normalization_profile()
    )
    rows = {"old": [closed, current], "new": [new_closed, new_current]}
    monkeypatch.setattr(validation, "_read_delta", lambda path: rows[path])

    def check_physical(*args, **kwargs):
        assert kwargs["source_contract"] == contract
        return {}

    def check_history(*_paths, widen_gold_taxonomy=False):
        assert widen_gold_taxonomy is False

    monkeypatch.setattr(validation, "validate_physical_projection", check_physical)
    monkeypatch.setattr(validation, "_validate_v33_delta_history", check_history)

    def run():
        result, candidate = validation._validate_candidate_layer(
            "gold",
            None,
            {"gold": "old", "candidate_gold": "new"},
            "new",
            ("target_id",),
            "3.3.0",
            {},
            source_profile=version,
        )
        validation._verify_candidate_hashes(
            [row for row in candidate if row.get("_is_current") is not False],
            destination_fields,
            target_v33_normalization_profile(),
        )
        return result, candidate

    run()
    new_current["content_hash"] = "invalid"
    with pytest.raises(ValueError, match="candidate V31 content hash"):
        run()
    new_current["content_hash"] = scoped_target_hash(
        new_current, destination_fields, target_v33_normalization_profile()
    )
    new_closed["target_class_profile_sha256"] = "new"
    with pytest.raises(ValueError, match="changed"):
        run()
    new_closed["target_class_profile_sha256"] = "old"
    new_current["target_class_profile_sha256"] = "wrong"
    with pytest.raises(ValueError, match="another IUPHAR profile"):
        run()
    new_current["target_class_profile_sha256"] = "new"
    rows["new"] = [new_current]
    with pytest.raises(ValueError, match="cohort"):
        run()


@pytest.mark.parametrize("version", ["V31", "V32"])
def test_v33_transition_remains_blocked(version):
    with pytest.raises(ValueError, match="unsupported target migration transition"):
        resolve_target_migration_transition(version, "V33")


@pytest.mark.unit
def test_closed_gold_history_requires_a_frozen_legacy_policy() -> None:
    with pytest.raises(ValueError, match="requires a frozen V31 or V32 policy"):
        _verify_v33_closed_gold_history([], [], ("target_id",), "V33")

"""Guard row identity, physical schema and byte equality at migration boundaries."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest

from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_MARKER,
)
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_classification_migration_ops import (
    _verify_prepared_bytes,
)
from bioetl.infrastructure.storage.target_classification_migration_state import (
    TargetMigrationJournal,
)
from bioetl.infrastructure.storage.target_contract_transition import (
    assert_existing_composite_target_schema,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    validate_deployment_binding,
    validate_rehearsal_paths,
)
from bioetl.infrastructure.storage.target_migration_row_ops import by_id, same_values
from bioetl.infrastructure.storage.target_migration_validation import (
    _candidate_table_contract,
    compare_target_rows,
)

pytestmark = pytest.mark.unit


def test_nested_nan_values_are_equal_but_numeric_types_remain_distinct() -> None:
    previous = {"scores": [1.0, float("nan")]}
    assert same_values(previous, {"scores": [1.0, float("nan")]})
    assert not same_values(previous, {"scores": [1, float("nan")]})
    assert not same_values(previous, {"scores": [1.0, 0.0]})
    assert not same_values(previous, {"scores": [1.0]})


@pytest.mark.parametrize(
    ("rows", "reason"),
    [
        ([], "empty target cohort"),
        ([{"target_id": ""}], "nonempty target IDs"),
        ([{"target_id": "one"}, {"target_id": "one"}], "unique target ID/version"),
    ],
)
def test_invalid_cohort_cannot_replace_a_table(
    rows: list[dict[str, str]], reason: str
) -> None:
    with pytest.raises(ValueError, match=reason):
        by_id(rows)


def test_identical_rows_still_require_the_legacy_hash_policy() -> None:
    rows = [{"target_id": "CHEMBL227"}]
    with pytest.raises(ValueError, match="frozen legacy hash include-policy"):
        compare_target_rows(rows, rows, ())


@pytest.mark.parametrize(
    ("classification", "reason"),
    [
        ("[]", "classification must be a mapping"),
        ("{table_contract: 3.7}", "table_contract must be a string"),
    ],
)
def test_malformed_config_cannot_fall_back_to_the_legacy_contract(
    tmp_path: Path, classification: str, reason: str
) -> None:
    config = tmp_path / "candidate.yaml"
    config.write_text(
        f"pipeline:\n  target_classification: {classification}\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match=reason):
        _candidate_table_contract({"candidate_config": config})


@pytest.mark.parametrize(
    ("contract", "reason"),
    [
        ("2.0.0", "requires existing V40 destinations"),
        ("1.6.0", "requires Gold contract 1.7.0"),
    ],
)
def test_projection_marker_alone_cannot_authorize_a_different_gold_version(
    contract: str, reason: str
) -> None:
    with pytest.raises(ValueError, match=reason):
        assert_existing_composite_target_schema(
            frozenset({EFFECTIVE_SUBCLASS_MARKER}), contract
        )


def test_missing_deployment_and_relative_rehearsal_roots_are_refused(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError, match="resolved deployment binding"):
        validate_deployment_binding({}, None)
    with pytest.raises(ValueError, match="explicit absolute workspace"):
        validate_rehearsal_paths(
            {}, workspace=tmp_path, rehearsal_root=Path("reports/local/run")
        )


@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        ("silver", "canonical bytes changed"),
        ("candidate_config", "candidate bytes changed"),
    ],
)
def test_prepared_bundle_stops_on_changed_bytes(
    tmp_path: Path, changed: str, reason: str
) -> None:
    names = ("silver", "gold", "config")
    paths = {
        prefix + name: tmp_path / (prefix + name)
        for name in names
        for prefix in ("", "candidate_")
    }
    for label, path in paths.items():
        path.write_text(label, encoding="utf-8")
    # The byte verifier reads only the two hash maps in a prepared journal.
    journal = cast(
        TargetMigrationJournal,
        {
            "original_hashes": {name: _tree_hashes(paths[name]) for name in names},
            "candidate_hashes": {
                name: _tree_hashes(paths["candidate_" + name]) for name in names
            },
        },
    )
    _verify_prepared_bytes(paths, journal)
    paths[changed].write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match=reason):
        _verify_prepared_bytes(paths, journal)

"""Fail-closed checks for independently pinned V33 projections."""

from dataclasses import replace
from pathlib import Path

import pytest

from bioetl.infrastructure.storage.target_migration_classification_checks import (
    verify_v33_reference_projections,
)
from tests.unit.infrastructure.adapters.iuphar.test_target_classification import (
    _exact_scope_reference,
)
from tests.unit.infrastructure.storage.test_target_migration_admission import (
    _synthetic_profile,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def reference_profile(tmp_path: Path):
    profile = _synthetic_profile(tmp_path)
    return replace(
        profile,
        extended_reference=_exact_scope_reference(
            profile.snapshot.snapshot.snapshot_id
        ),
    )


@pytest.fixture
def matched_row() -> dict[str, object]:
    return {
        "target_id": "CHEMBL1",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9606,
        "organism": "Homo sapiens",
        "iuphar_match_status": "matched",
        "iuphar_target_id": "1",
        "iuphar_family_name": "Kinases",
        "iuphar_family_id": "471",
        "iuphar_type_name": "Enzyme",
        "iuphar_type_index": "1-01",
    }


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"iuphar_target_id": None}, "requires a target ID"),
        ({"iuphar_match_status": "unmatched"}, "has an unmatched ID"),
        ({"taxonomy_id": 10090, "organism": "Mus musculus"}, "scope is unverified"),
        ({"iuphar_family_id": "forged"}, "does not match the pinned reference"),
    ],
)
def test_silver_rejects_invalid_reference_projections(
    reference_profile, matched_row, changes, message
):
    row = {**matched_row, **changes}
    with pytest.raises(ValueError, match=message):
        verify_v33_reference_projections(
            {"silver": [row], "gold": [matched_row]}, reference_profile
        )


def test_snapshot_mismatch_and_missing_reference_fail_closed(
    reference_profile, matched_row
):
    layers = {"silver": [matched_row], "gold": [matched_row]}
    different_reference = replace(
        reference_profile.extended_reference, snapshot_id="wrong"
    )
    with pytest.raises(ValueError, match="snapshot mismatch"):
        verify_v33_reference_projections(
            layers, replace(reference_profile, extended_reference=different_reference)
        )
    without_reference = replace(reference_profile, extended_reference=None)
    with pytest.raises(ValueError, match="projection is unavailable"):
        verify_v33_reference_projections(layers, without_reference)
    blank = {
        **matched_row,
        "iuphar_family_name": None,
        "iuphar_family_id": None,
        "iuphar_type_name": None,
        "iuphar_type_index": None,
    }
    verify_v33_reference_projections(
        {"silver": [blank], "gold": [blank]}, without_reference
    )


def test_closed_gold_is_skipped_only_when_explicitly_preserved(
    reference_profile, matched_row
):
    closed = {
        **matched_row,
        "iuphar_family_id": "historic",
        "_version": 1,
        "_is_current": False,
        "_valid_from": "2020-01-01T00:00:00Z",
        "_valid_to": "2021-01-01T00:00:00Z",
    }
    current = {
        **matched_row,
        "_version": 2,
        "_is_current": True,
        "_valid_from": "2021-01-01T00:00:00Z",
        "_valid_to": None,
    }
    layers = {"silver": [matched_row], "gold": [closed, current]}
    verify_v33_reference_projections(
        layers, reference_profile, preserve_closed_gold=True
    )
    with pytest.raises(ValueError, match="differs in Gold"):
        verify_v33_reference_projections(layers, reference_profile)


@pytest.mark.parametrize(
    "missing_field",
    ("iuphar_family_name", "iuphar_family_id", "iuphar_type_name", "iuphar_type_index"),
)
def test_independent_verifier_rejects_each_missing_family_or_type_field(
    reference_profile, matched_row, missing_field: str
) -> None:
    incomplete = dict(matched_row)
    del incomplete[missing_field]
    with pytest.raises(
        ValueError, match="independent reference projection fields are missing"
    ):
        verify_v33_reference_projections(
            {"silver": [incomplete], "gold": [matched_row]}, reference_profile
        )

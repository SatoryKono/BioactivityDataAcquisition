"""Domain contract checks for stereochemistry counts and unavailable outcomes."""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
from typing import cast

import pytest

from bioetl.domain.normalization.chemical_standardization_contract import (
    EnantiomerCountResult,
    StereochemistryStatus,
)
from bioetl.domain.ports import StereochemistryPort
from bioetl.domain.ports.noop import NoOpStereochemistry

pytestmark = pytest.mark.unit

_UNAVAILABLE = (
    StereochemistryStatus.LIMIT_EXCEEDED,
    StereochemistryStatus.INVALID_SMILES,
    StereochemistryStatus.MISSING_STRUCTURE,
    StereochemistryStatus.TOOLKIT_UNAVAILABLE,
)


def test_single_selected_r_2_butanol_counts_only_members_of_the_set() -> None:
    result = EnantiomerCountResult(
        status=StereochemistryStatus.COMPUTED,
        policy_version="1.0.0",
        enantiomer_pairs=0,
        chiral_isomers=1,
        achiral_isomers=0,
    )
    assert result.to_payload() == {
        "status": "computed",
        "policy_version": "1.0.0",
        "enantiomer_pairs": 0,
        "chiral_isomers": 1,
        "achiral_isomers": 0,
        "warnings": [],
    }


@pytest.mark.parametrize(
    ("status", "pairs", "chiral", "achiral"),
    [
        (StereochemistryStatus.COMPUTED, 1, 2, 1),
        (StereochemistryStatus.COMPUTED, 1, 3, 1),
        (StereochemistryStatus.ACHIRAL, 0, 0, 2),
    ],
)
def test_complete_counts_allow_meso_and_asymmetric_sets(
    status: StereochemistryStatus, pairs: int, chiral: int, achiral: int
) -> None:
    result = EnantiomerCountResult(
        status=status,
        policy_version="1.0.0",
        enantiomer_pairs=pairs,
        chiral_isomers=chiral,
        achiral_isomers=achiral,
    )
    assert (result.enantiomer_pairs, result.chiral_isomers, result.achiral_isomers) == (
        pairs,
        chiral,
        achiral,
    )


@pytest.mark.parametrize("status", _UNAVAILABLE)
def test_unavailable_status_serializes_null_counts_and_reason(
    status: StereochemistryStatus,
) -> None:
    result = EnantiomerCountResult(
        status=status, policy_version="1.0.0", warnings=("structure_not_counted",)
    )
    assert json.loads(json.dumps(result.to_payload())) == {
        "status": status.value,
        "policy_version": "1.0.0",
        "enantiomer_pairs": None,
        "chiral_isomers": None,
        "achiral_isomers": None,
        "warnings": ["structure_not_counted"],
    }


@pytest.mark.parametrize("status", _UNAVAILABLE)
def test_unavailable_status_rejects_partial_or_zero_counts(
    status: StereochemistryStatus,
) -> None:
    with pytest.raises(ValueError, match="null counts"):
        EnantiomerCountResult(status=status, policy_version="1.0.0", enantiomer_pairs=0)


@pytest.mark.parametrize(
    ("status", "pairs", "chiral", "achiral", "error"),
    [
        (StereochemistryStatus.COMPUTED, None, 1, 0, "all three counts"),
        (StereochemistryStatus.COMPUTED, 0, 1, -1, "non-negative integers"),
        (StereochemistryStatus.COMPUTED, 0, True, 0, "non-negative integers"),
        (StereochemistryStatus.COMPUTED, 1, 1, 0, "mirror pair"),
        (StereochemistryStatus.COMPUTED, 0, 0, 1, "at least one chiral"),
        (StereochemistryStatus.ACHIRAL, 0, 1, 0, "zero chiral members"),
        (StereochemistryStatus.ACHIRAL, 0, 0, 0, "an achiral member"),
    ],
)
def test_complete_result_rejects_inconsistent_counts(
    status: StereochemistryStatus,
    pairs: int | None,
    chiral: int,
    achiral: int,
    error: str,
) -> None:
    with pytest.raises(ValueError, match=error):
        EnantiomerCountResult(
            status=status,
            policy_version="1.0.0",
            enantiomer_pairs=pairs,
            chiral_isomers=chiral,
            achiral_isomers=achiral,
        )


def test_result_cannot_mutate_and_payload_has_independent_warnings() -> None:
    result = EnantiomerCountResult(
        status=StereochemistryStatus.INVALID_SMILES,
        policy_version="1.0.0",
        warnings=("invalid_input",),
    )
    with pytest.raises(FrozenInstanceError):
        result.policy_version = "2.0.0"  # type: ignore[misc]
    payload = result.to_payload()
    warnings = payload["warnings"]
    assert isinstance(warnings, list)
    warnings.append("added_to_payload")
    assert result.warnings == ("invalid_input",)


def test_result_requires_a_typed_status_and_nonempty_policy_version() -> None:
    with pytest.raises(TypeError, match="StereochemistryStatus"):
        EnantiomerCountResult(
            status=cast("StereochemistryStatus", "unknown"), policy_version="1.0.0"
        )
    with pytest.raises(ValueError, match="policy_version"):
        EnantiomerCountResult(
            status=StereochemistryStatus.MISSING_STRUCTURE, policy_version=" "
        )


def test_stereochemistry_noop_implements_the_public_protocol() -> None:
    calculator: StereochemistryPort = NoOpStereochemistry()
    assert isinstance(calculator, StereochemistryPort)


def test_result_rejects_mutable_warnings() -> None:
    with pytest.raises(TypeError, match="tuple of strings"):
        EnantiomerCountResult(
            status=StereochemistryStatus.INVALID_SMILES,
            policy_version="1.0.0",
            warnings=cast("tuple[str, ...]", ["invalid_input"]),
        )

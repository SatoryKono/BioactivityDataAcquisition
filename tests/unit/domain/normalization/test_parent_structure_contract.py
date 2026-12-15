"""Domain contract checks for parent-structure extraction.

The contract is pure: no RDKit, no I/O, no pipeline state.
"""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
from typing import cast

import pytest

from bioetl.domain.config.runtime import ParentStructurePolicy
from bioetl.domain.normalization.parent_structure_contract import (
    PARENT_PUBLISHING_STATUSES,
    STATUS_PRIORITY,
    ParentStructureResult,
    ParentStructureStatus,
    RemovedFragment,
    primary_status,
)
from bioetl.domain.ports import ParentStructurePort
from bioetl.domain.ports.noop import NoOpParentStructurePort

pytestmark = pytest.mark.unit

_POLICY = ParentStructurePolicy()


def test_status_vocabulary_is_complete_and_ordered() -> None:
    assert {status.value for status in ParentStructureStatus} == {
        "unchanged",
        "cleaned",
        "mixture_preserved",
        "non_pharmaceutical_counterion",
        "invalid_smiles",
        "missing_structure",
        "toolkit_unavailable",
        "invalid_identifier",
    }
    assert set(STATUS_PRIORITY) == set(ParentStructureStatus)
    assert STATUS_PRIORITY.index(
        ParentStructureStatus.MIXTURE_PRESERVED
    ) < STATUS_PRIORITY.index(ParentStructureStatus.NON_PHARMACEUTICAL_COUNTERION)


def test_primary_status_keeps_the_documented_priority() -> None:
    assert (
        primary_status(
            ParentStructureStatus.NON_PHARMACEUTICAL_COUNTERION,
            ParentStructureStatus.MIXTURE_PRESERVED,
        )
        is ParentStructureStatus.MIXTURE_PRESERVED
    )
    assert (
        primary_status(
            ParentStructureStatus.CLEANED,
            ParentStructureStatus.NON_PHARMACEUTICAL_COUNTERION,
        )
        is ParentStructureStatus.NON_PHARMACEUTICAL_COUNTERION
    )
    assert (
        primary_status(
            ParentStructureStatus.INVALID_SMILES,
            ParentStructureStatus.MIXTURE_PRESERVED,
        )
        is ParentStructureStatus.INVALID_SMILES
    )


def test_primary_status_requires_a_known_signal() -> None:
    with pytest.raises(ValueError, match="at least one status signal"):
        primary_status()


def test_publishing_statuses_are_the_documented_ones() -> None:
    assert PARENT_PUBLISHING_STATUSES == frozenset(
        {
            ParentStructureStatus.UNCHANGED,
            ParentStructureStatus.CLEANED,
            ParentStructureStatus.NON_PHARMACEUTICAL_COUNTERION,
        }
    )


def test_result_requires_a_known_status_and_policy_version() -> None:
    with pytest.raises(TypeError, match="status must be a ParentStructureStatus"):
        ParentStructureResult(status="cleaned", policy_version="1.0.0")
    with pytest.raises(ValueError, match="policy_version is required"):
        ParentStructureResult(
            status=ParentStructureStatus.UNCHANGED, policy_version="  "
        )


def test_ambiguous_status_must_not_publish_a_parent() -> None:
    with pytest.raises(ValueError, match="must not publish a parent"):
        ParentStructureResult(
            status=ParentStructureStatus.MIXTURE_PRESERVED,
            policy_version="1.0.0",
            parent_isomeric_smiles="CCO",
        )


def test_preserved_mixture_removes_nothing() -> None:
    with pytest.raises(ValueError, match="preserved mixture removes nothing"):
        ParentStructureResult(
            status=ParentStructureStatus.MIXTURE_PRESERVED,
            policy_version="1.0.0",
            removed_water_count=1,
        )


def test_unavailable_toolkit_cannot_publish_a_parent() -> None:
    with pytest.raises(ValueError, match="must not publish a parent"):
        ParentStructureResult(
            status=ParentStructureStatus.TOOLKIT_UNAVAILABLE,
            policy_version="1.0.0",
            toolkit_available=False,
            parent_canonical_smiles="CCO",
        )
    with pytest.raises(ValueError, match="unavailable toolkit"):
        ParentStructureResult(
            status=ParentStructureStatus.UNCHANGED,
            policy_version="1.0.0",
            toolkit_available=False,
        )


def test_null_and_zero_counts_stay_distinguishable() -> None:
    undetermined = ParentStructureResult(
        status=ParentStructureStatus.UNCHANGED,
        policy_version="1.0.0",
        removed_water_count=None,
        was_neutralized=None,
    )
    determined = ParentStructureResult(
        status=ParentStructureStatus.UNCHANGED,
        policy_version="1.0.0",
        removed_water_count=0,
        was_neutralized=False,
    )
    assert undetermined.removed_water_count is None
    assert undetermined.was_neutralized is None
    assert determined.removed_water_count == 0
    assert determined.was_neutralized is False
    assert undetermined.to_payload()["removed_water_count"] is None
    assert determined.to_payload()["removed_water_count"] == 0


def test_removed_fragment_keeps_its_multiplicity() -> None:
    fragment = RemovedFragment(name="chloride", multiplicity=2)
    assert fragment.to_payload() == {"name": "chloride", "multiplicity": 2}
    with pytest.raises(ValueError, match="positive integer"):
        RemovedFragment(name="chloride", multiplicity=0)
    with pytest.raises(ValueError, match="requires a name"):
        RemovedFragment(name="  ", multiplicity=1)


def test_result_records_removals_audit_and_dictionary() -> None:
    result = ParentStructureResult(
        status=ParentStructureStatus.CLEANED,
        policy_version="1.0.0",
        parent_isomeric_smiles="C[NH2+]C",
        parent_canonical_smiles="C[NH2+]C",
        removed_counterions=(RemovedFragment(name="chloride", multiplicity=2),),
        removed_solvents=(RemovedFragment(name="water"),),
        removed_water_count=1,
        was_neutralized=True,
        dictionary_version="1.0.0",
        audit_source="fragment-catalog",
        warnings=("counterion_removed",),
    )
    payload = result.to_payload()
    assert payload["removed_counterions"] == [{"name": "chloride", "multiplicity": 2}]
    assert payload["removed_solvents"] == [{"name": "water", "multiplicity": 1}]
    assert payload["dictionary_version"] == "1.0.0"
    assert payload["audit_source"] == "fragment-catalog"
    assert payload["warnings"] == ["counterion_removed"]
    assert json.loads(json.dumps(payload))["status"] == "cleaned"


def test_structure_result_is_immutable() -> None:
    result = ParentStructureResult(
        status=ParentStructureStatus.UNCHANGED, policy_version="1.0.0"
    )
    with pytest.raises(FrozenInstanceError):
        result.status = ParentStructureStatus.CLEANED


def test_structure_noop_implements_the_public_protocol() -> None:
    port: ParentStructurePort = NoOpParentStructurePort()
    assert isinstance(port, ParentStructurePort)


def test_noop_reports_toolkit_absence_without_inventing_a_parent() -> None:
    result = NoOpParentStructurePort().extract_parent("CCO", policy=_POLICY)
    assert result.status is ParentStructureStatus.TOOLKIT_UNAVAILABLE
    assert result.toolkit_available is False
    assert result.parent_isomeric_smiles is None
    assert result.parent_canonical_smiles is None
    assert result.parent_inchi is None
    assert result.parent_inchi_key is None
    assert result.policy_version == _POLICY.policy_version
    assert result.warnings == ("toolkit_unavailable",)


def test_structure_unavailable_status_requires_an_unavailable_toolkit() -> None:
    """A toolkit_unavailable status must not claim that the toolkit is available."""
    with pytest.raises(ValueError, match="toolkit_available=False"):
        ParentStructureResult(
            status=ParentStructureStatus.TOOLKIT_UNAVAILABLE,
            policy_version="1.0.0",
            toolkit_available=True,
        )


def test_primary_parent_status_rejects_an_unknown_signal() -> None:
    with pytest.raises(ValueError, match="Unknown parent-structure status signal"):
        primary_status(cast(ParentStructureStatus, "not-a-parent-status"))


@pytest.mark.parametrize(
    ("field", "value", "error", "message"),
    (
        ("warnings", [], TypeError, "warnings"),
        ("warnings", (1,), TypeError, "warnings"),
        ("removed_counterions", [], TypeError, "removed_counterions"),
        ("removed_solvents", ("water",), TypeError, "removed_solvents"),
        ("removed_water_count", -1, ValueError, "removed_water_count"),
        ("was_neutralized", "yes", TypeError, "was_neutralized"),
        ("toolkit_available", 1, TypeError, "toolkit_available"),
        ("dictionary_version", " ", ValueError, "dictionary_version"),
        ("parent_inchi", 123, TypeError, "Parent identifiers"),
    ),
)
def test_parent_structure_rejects_malformed_metadata_and_identifiers(
    field: str, value: object, error: type[Exception], message: str
) -> None:
    changes = {field: value}
    with pytest.raises(error, match=message):
        ParentStructureResult(
            status=ParentStructureStatus.UNCHANGED,
            policy_version="1.0.0",
            **changes,  # type: ignore[arg-type]
        )

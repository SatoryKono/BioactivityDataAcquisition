"""Contract checks for the parent-structure normalization stage.

The contract is pure: no RDKit, no I/O, no pipeline state.
"""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError

import pytest

from bioetl.domain.normalization.parent_normalization_contract import (
    PARENT_NORMALIZATION_POLICY_VERSION,
    ParentNormalizationResult,
    ParentNormalizationStatus,
)

pytestmark = pytest.mark.unit


def _result(**overrides: object) -> ParentNormalizationResult:
    """Build a valid result and apply the requested overrides."""
    payload: dict[str, object] = {
        "status": ParentNormalizationStatus.NORMALIZED,
        "policy_version": PARENT_NORMALIZATION_POLICY_VERSION,
        "source_smiles": "CCO",
        "normalized_smiles": "CCO",
        "component_count": 1,
    }
    payload.update(overrides)
    return ParentNormalizationResult(**payload)  # type: ignore[arg-type]


def test_status_vocabulary_is_complete() -> None:
    """Every documented outcome has a stable machine-readable value."""
    assert {status.value for status in ParentNormalizationStatus} == {
        "normalized",
        "unchanged",
        "invalid_smiles",
        "missing_structure",
        "toolkit_unavailable",
    }


def test_payload_has_stable_keys_and_keeps_the_source_verbatim() -> None:
    """The payload separates the source from the normalized structure."""
    payload = _result(source_smiles=" CCO ").to_payload()
    assert payload["source_smiles"] == " CCO "
    assert payload["normalized_smiles"] == "CCO"
    assert payload["component_count"] == 1
    assert payload["metal_bonds_split"] is False
    assert payload["status"] == "normalized"
    assert payload["toolkit_available"] is True
    assert json.loads(json.dumps(payload))["warnings"] == []


def test_unknown_status_is_rejected() -> None:
    """A status outside the vocabulary is a programming error."""
    with pytest.raises(TypeError, match="ParentNormalizationStatus"):
        _result(status="normalized")


def test_blank_policy_version_is_rejected() -> None:
    """The policy version is required for an auditable decision."""
    with pytest.raises(ValueError, match="policy_version"):
        _result(policy_version="  ")


def test_non_tuple_warnings_are_rejected() -> None:
    """Warnings must be a tuple of strings."""
    with pytest.raises(TypeError, match="tuple of strings"):
        _result(warnings=["one"])


def test_zero_component_count_is_rejected() -> None:
    """A zero count is never interchangeable with an undetermined count."""
    with pytest.raises(ValueError, match="component_count"):
        _result(component_count=0)


def test_toolkit_unavailable_status_requires_an_unavailable_toolkit() -> None:
    """A toolkit_unavailable status must not claim that the toolkit is present."""
    with pytest.raises(ValueError, match="toolkit_available=False"):
        _result(status=ParentNormalizationStatus.TOOLKIT_UNAVAILABLE)


def test_unavailable_toolkit_result_is_accepted() -> None:
    """The no-op outcome stays valid for an unavailable toolkit."""
    result = _result(
        status=ParentNormalizationStatus.TOOLKIT_UNAVAILABLE,
        normalized_smiles=None,
        component_count=None,
        toolkit_available=False,
        warnings=("toolkit_unavailable",),
    )
    assert result.to_payload()["normalized_smiles"] is None
    assert result.to_payload()["toolkit_available"] is False


def test_parent_normalization_result_is_immutable() -> None:
    """The recorded decision cannot be edited after the fact."""
    result = _result()
    with pytest.raises(FrozenInstanceError):
        result.status = ParentNormalizationStatus.UNCHANGED


@pytest.mark.parametrize(
    ("field", "value", "message"),
    (
        ("source_smiles", None, "source_smiles must be a string"),
        ("warnings", (1,), "warnings must be a tuple of strings"),
    ),
)
def test_normalization_rejects_malformed_source_or_warning(
    field: str, value: object, message: str
) -> None:
    with pytest.raises(TypeError, match=message):
        _result(**{field: value})

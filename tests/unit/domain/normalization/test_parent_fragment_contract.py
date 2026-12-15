"""Pure contract checks for parent-fragment resolution.

The contract is toolkit-free and free of I/O: it records how the fragments of
one source structure were resolved, never how they were perceived.
"""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError

import pytest

from bioetl.domain.config.runtime import ParentStructurePolicy
from bioetl.domain.normalization.parent_fragment_contract import (
    PARENT_PUBLISHING_STATUSES,
    REMOVED_DISPOSITIONS,
    FragmentDisposition,
    FragmentEvidence,
    ParentFragment,
    ParentFragmentStatus,
)
from bioetl.domain.normalization.parent_fragment_result import (
    ParentFragmentResult,
)
from bioetl.domain.ports import ParentFragmentPort
from bioetl.domain.ports.noop import NoOpParentFragmentPort

pytestmark = pytest.mark.unit

_POLICY = ParentStructurePolicy()


def _fragment(**overrides: object) -> ParentFragment:
    """Build a valid fragment and apply the requested overrides."""
    payload: dict[str, object] = {
        "smiles": "CCN",
        "formal_charge": 0,
        "disposition": FragmentDisposition.RETAINED_API,
    }
    payload.update(overrides)
    return ParentFragment(**payload)  # type: ignore[arg-type]


def _result(**overrides: object) -> ParentFragmentResult:
    """Build a valid single-component result and apply overrides."""
    payload: dict[str, object] = {
        "status": ParentFragmentStatus.UNCHANGED,
        "policy_version": "1.0.0",
        "source_smiles": "CCN",
        "input_component_count": 1,
        "fragments": (_fragment(),),
    }
    payload.update(overrides)
    return ParentFragmentResult(**payload)  # type: ignore[arg-type]


def test_status_vocabulary_is_complete_and_stable() -> None:
    """Every documented resolution outcome has a stable machine-readable value."""
    assert {status.value for status in ParentFragmentStatus} == {
        "resolved",
        "unchanged",
        "mixture_preserved",
        "ambiguous_retained",
        "invalid_smiles",
        "missing_structure",
        "toolkit_unavailable",
    }


def test_removed_dispositions_cover_water_solvents_and_counterions() -> None:
    """Removed dispositions separate water, solvents and counterions exactly."""
    assert REMOVED_DISPOSITIONS == frozenset(
        {
            FragmentDisposition.REMOVED_WATER,
            FragmentDisposition.REMOVED_SOLVENT,
            FragmentDisposition.REMOVED_COUNTERION,
        }
    )
    assert _fragment(disposition=FragmentDisposition.REMOVED_WATER).is_removed
    assert _fragment(disposition=FragmentDisposition.REMOVED_SOLVENT).is_removed
    assert _fragment(disposition=FragmentDisposition.REMOVED_COUNTERION).is_removed
    assert not _fragment(disposition=FragmentDisposition.RETAINED_API).is_removed
    assert not _fragment(disposition=FragmentDisposition.RETAINED_SPECTATOR).is_removed


def test_only_an_unambiguous_decision_publishes_a_parent() -> None:
    """Ambiguous outcomes keep the parent null; only resolved decisions publish."""
    assert PARENT_PUBLISHING_STATUSES == frozenset(
        {ParentFragmentStatus.RESOLVED, ParentFragmentStatus.UNCHANGED}
    )


def test_publishing_statuses_may_carry_a_parent() -> None:
    """Resolved and unchanged decisions may publish the single parent SMILES."""
    result = _result(status=ParentFragmentStatus.RESOLVED, parent_smiles="CCN")
    assert result.parent_smiles == "CCN"


@pytest.mark.parametrize(
    "status",
    [
        ParentFragmentStatus.MIXTURE_PRESERVED,
        ParentFragmentStatus.AMBIGUOUS_RETAINED,
        ParentFragmentStatus.INVALID_SMILES,
        ParentFragmentStatus.MISSING_STRUCTURE,
        ParentFragmentStatus.TOOLKIT_UNAVAILABLE,
    ],
)
def test_ambiguous_decision_must_not_publish_a_parent(
    status: ParentFragmentStatus,
) -> None:
    """A preserved mixture never replaces the input with a simplified structure."""
    with pytest.raises(ValueError, match="must not publish a parent"):
        _result(status=status, parent_smiles="CCN")


def test_fragment_balance_must_match_the_input_count() -> None:
    """Removed plus retained multiplicities equal the number of input components."""
    removed = _fragment(disposition=FragmentDisposition.REMOVED_WATER)
    with pytest.raises(ValueError, match="Fragment balance"):
        _result(input_component_count=2, fragments=(_fragment(), removed, _fragment()))


def test_multiplicity_keeps_the_exact_balance() -> None:
    """Two identical waters count twice and keep the balance exact."""
    waters = _fragment(disposition=FragmentDisposition.REMOVED_WATER, multiplicity=2)
    result = _result(
        status=ParentFragmentStatus.RESOLVED,
        input_component_count=3,
        fragments=(_fragment(), waters),
    )
    assert result.removed_count == 2
    assert result.retained_count == 1
    assert result.removed_water == (waters,)


def test_removed_views_separate_water_solvents_and_counterions() -> None:
    """Water, solvents and counterions are reported separately with multiplicity."""
    water = _fragment(
        smiles="O", disposition=FragmentDisposition.REMOVED_WATER, multiplicity=2
    )
    solvent = _fragment(smiles="CCO", disposition=FragmentDisposition.REMOVED_SOLVENT)
    counterion = _fragment(
        smiles="[Cl-]",
        formal_charge=-1,
        disposition=FragmentDisposition.REMOVED_COUNTERION,
    )
    result = _result(
        status=ParentFragmentStatus.RESOLVED,
        input_component_count=5,
        fragments=(_fragment(), water, solvent, counterion),
    )
    assert result.removed_water == (water,)
    assert result.removed_solvents == (solvent,)
    assert result.removed_counterions == (counterion,)
    assert result.removed_fragments == (water, solvent, counterion)
    assert result.retained_fragments == (_fragment(),)


def test_fragment_requires_a_nonempty_smiles_and_a_disposition() -> None:
    """A fragment report without identity or fate is a programming error."""
    with pytest.raises(ValueError, match="nonempty SMILES"):
        _fragment(smiles="  ")
    with pytest.raises(TypeError, match="disposition must be a FragmentDisposition"):
        _fragment(disposition="removed_water")


def test_fragment_multiplicity_must_stay_positive() -> None:
    """A zero multiplicity would hide a removed or retained component."""
    with pytest.raises(ValueError, match="positive integer"):
        _fragment(multiplicity=0)


@pytest.mark.parametrize(
    ("field", "value", "error"),
    (
        ("formal_charge", True, TypeError),
        ("effective_charge", 0.5, TypeError),
        ("carbon_atoms", -1, ValueError),
        ("dictionary_warnings", [], TypeError),
    ),
)
def test_fragment_evidence_rejects_invalid_metadata(
    field: str, value: object, error: type[Exception]
) -> None:
    fields: dict[str, object] = {"smiles": "CCN", "formal_charge": 0}
    fields[field] = value
    with pytest.raises(error, match=field):
        FragmentEvidence(**fields)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("field", "value"),
    (("formal_charge", True), ("warnings", ["retention_uncertain"])),
)
def test_resolved_fragment_requires_typed_metadata(field: str, value: object) -> None:
    with pytest.raises(TypeError, match=field):
        _fragment(**{field: value})


@pytest.mark.parametrize(
    ("field", "value", "error", "match"),
    (
        ("status", "resolved", TypeError, "status"),
        ("policy_version", " ", ValueError, "policy_version"),
        ("source_smiles", None, TypeError, "source_smiles"),
        ("input_component_count", -1, ValueError, "input_component_count"),
        ("warnings", [], TypeError, "warnings"),
        ("fragments", [], TypeError, "fragments"),
        ("fragments", ("CCN",), TypeError, "fragments"),
        ("toolkit_available", False, ValueError, "toolkit_available=False"),
    ),
)
def test_fragment_resolution_rejects_inconsistent_decision_fields(
    field: str, value: object, error: type[Exception], match: str
) -> None:
    with pytest.raises(error, match=match):
        _result(**{field: value})


def test_evidence_requires_a_nonempty_smiles() -> None:
    """Chemical evidence without a component identity cannot drive a decision."""
    with pytest.raises(ValueError, match="nonempty SMILES"):
        FragmentEvidence(smiles=" ", formal_charge=0)


def test_fragment_payload_preserves_keys_and_verbatim_source() -> None:
    """The payload separates the source from the decision with stable keys."""
    payload = _result(source_smiles="CCN.Cl ").to_payload()
    assert payload["source_smiles"] == "CCN.Cl "
    assert payload["status"] == "unchanged"
    assert payload["input_component_count"] == 1
    assert payload["removed_count"] == 0
    assert payload["parent_smiles"] is None
    assert json.loads(json.dumps(payload))["fragments"][0]["smiles"] == "CCN"


def test_fragment_result_is_immutable() -> None:
    """The recorded decision cannot be edited after the fact."""
    result = _result()
    with pytest.raises(FrozenInstanceError):
        result.status = ParentFragmentStatus.RESOLVED


def test_fragment_noop_implements_the_public_protocol() -> None:
    """The no-op port satisfies the runtime-checkable protocol."""
    port: ParentFragmentPort = NoOpParentFragmentPort()
    assert isinstance(port, ParentFragmentPort)


def test_noop_reports_toolkit_absence_without_a_fragment_decision() -> None:
    """The no-op port reports no components and invents no parent."""
    result = NoOpParentFragmentPort().resolve_fragments("CCN", policy=_POLICY)
    assert result.status is ParentFragmentStatus.TOOLKIT_UNAVAILABLE
    assert result.toolkit_available is False
    assert result.parent_smiles is None
    assert result.fragments == ()
    assert result.input_component_count == 0
    assert result.policy_version == _POLICY.policy_version
    assert result.warnings == ("toolkit_unavailable",)

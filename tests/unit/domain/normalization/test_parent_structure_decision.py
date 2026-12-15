"""Pure assembly checks for parent-structure results (PARENT-05).

The assembler maps fragment decisions to publishable parents without any
toolkit. Fragment evidence is built with the real PARENT-04 decision so the
mapping is proven on realistic resolutions.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from bioetl.domain.config.runtime import ParentStructurePolicy
from bioetl.domain.normalization.parent_fragment_contract import (
    FragmentEvidence,
    ParentFragmentStatus,
)
from bioetl.domain.normalization.parent_fragment_result import ParentFragmentResult
from bioetl.domain.types.parent_fragments import (
    FragmentCategory,
    FragmentRole,
    RemovalPolicy,
)
from bioetl.domain.normalization.parent_fragment_decision import (
    resolve_fragment_evidence,
)
from bioetl.domain.normalization.parent_structure_contract import (
    ParentStructureStatus,
)
from bioetl.domain.normalization.parent_structure_decision import (
    NeutralizedParent,
    assemble_parent_structure,
)

pytestmark = pytest.mark.unit


def _api(smiles: str, **overrides: object) -> FragmentEvidence:
    """Build evidence for an unknown component that may carry the activity."""
    payload: dict[str, object] = {"carbon_atoms": 6}
    payload.update(overrides)
    return FragmentEvidence(smiles=smiles, formal_charge=0, **payload)  # type: ignore[arg-type]


def _water() -> FragmentEvidence:
    """Build evidence for a whitelisted water component."""
    return FragmentEvidence(
        smiles="O",
        formal_charge=0,
        category=FragmentCategory.WATER,
        role=FragmentRole.WATER,
        removal_policy=RemovalPolicy.REQUIRES_ROLE_PROOF,
        entry_id="water",
        entry_name="Water",
    )


def _chloride() -> FragmentEvidence:
    """Build evidence for a whitelisted chloride component."""
    return FragmentEvidence(
        smiles="[Cl-]",
        formal_charge=-1,
        category=FragmentCategory.PHARMACEUTICAL_SALTS,
        role=FragmentRole.COUNTERION,
        removal_policy=RemovalPolicy.REQUIRES_ROLE_PROOF,
        effective_charge=-1,
        entry_id="chloride",
        entry_name="Chloride",
    )


def _protected() -> FragmentEvidence:
    """Build evidence for a policy-protected non-pharmaceutical component."""
    return FragmentEvidence(
        smiles="F[B-](F)(F)F",
        formal_charge=-1,
        carbon_atoms=0,
        category=FragmentCategory.RETAINED_COUNTERIONS,
        role=FragmentRole.PROTECTED,
        removal_policy=RemovalPolicy.RETAIN,
        entry_id="tetrafluoroboranuide",
        entry_name="Tetrafluoroborate",
    )


def _resolve(*items: FragmentEvidence) -> ParentFragmentResult:
    """Resolve test evidence with the pinned test policy version."""
    return resolve_fragment_evidence(
        tuple(items),
        source_smiles="test-source",
        policy_version="1.0.0",
        dictionary_version="1.0.0",
    )


def _neutralized(smiles: str, **overrides: object) -> NeutralizedParent:
    """Build neutralization evidence with separate isomeric identifiers."""
    payload: dict[str, object] = {
        "isomeric_smiles": smiles,
        "canonical_smiles": smiles,
    }
    payload.update(overrides)
    return NeutralizedParent(**payload)  # type: ignore[arg-type]


def test_resolved_salt_publishes_a_cleaned_parent() -> None:
    """A confirmed removal publishes the neutralized parent with an audit."""
    fragment = _resolve(_api("CCN", cation_sites=1), _chloride())
    result = assemble_parent_structure(
        fragment,
        neutralized=_neutralized("CCN", was_neutralized=False),
        policy_version="1.0.0",
    )
    assert result.status is ParentStructureStatus.CLEANED
    assert result.parent_isomeric_smiles == "CCN"
    assert result.parent_canonical_smiles == "CCN"
    assert result.removed_counterions[0].name == "Chloride"
    assert result.removed_counterions[0].multiplicity == 1
    assert result.removed_water_count == 0
    assert result.was_neutralized is False
    assert result.dictionary_version == "1.0.0"
    assert result.audit_source == "fragment-catalog+uncharger"


def test_neutralized_parent_keeps_isomeric_and_canonical_separate() -> None:
    """No stereochemistry-free SMILES is substituted where stereo belongs."""
    fragment = _resolve(_api("CCN", cation_sites=1), _chloride())
    result = assemble_parent_structure(
        fragment,
        neutralized=_neutralized(
            "F/C=C/F",
            canonical_smiles="FC=CF",
            inchi="InChI=1S/C2H2F2/c3-1-2-4/h1-2H/b2-1+",
            inchi_key="XQIPYXRMTVSPFJ-BTJKTKAUSA-N",
            was_neutralized=True,
        ),
        policy_version="1.0.0",
    )
    assert result.parent_isomeric_smiles == "F/C=C/F"
    assert result.parent_canonical_smiles == "FC=CF"
    assert result.parent_inchi == "InChI=1S/C2H2F2/c3-1-2-4/h1-2H/b2-1+"
    assert result.parent_inchi_key == "XQIPYXRMTVSPFJ-BTJKTKAUSA-N"
    assert result.was_neutralized is True


def test_missing_inchi_keeps_a_usable_parent_without_a_false_key() -> None:
    """An InChI error never turns a usable structure into a false key."""
    fragment = _resolve(_api("CCN", cation_sites=1), _chloride())
    result = assemble_parent_structure(
        fragment,
        neutralized=_neutralized("CCN", warnings=("inchi_generation_failed",)),
        policy_version="1.0.0",
    )
    assert result.status is ParentStructureStatus.CLEANED
    assert result.parent_isomeric_smiles == "CCN"
    assert result.parent_inchi is None
    assert result.parent_inchi_key is None
    assert "inchi_generation_failed" in result.warnings


def test_single_component_publishes_unchanged_when_not_neutralized() -> None:
    """A single component keeps its structure with null removal counts."""
    fragment = _resolve(_api("CCO"))
    result = assemble_parent_structure(
        fragment,
        neutralized=_neutralized("CCO", was_neutralized=False),
        policy_version="1.0.0",
    )
    assert result.status is ParentStructureStatus.UNCHANGED
    assert result.parent_isomeric_smiles == "CCO"
    assert result.removed_water_count == 0
    assert result.was_neutralized is False


def test_mixture_publishes_no_identifier_for_dedup() -> None:
    """An ambiguous mixture keeps every parent identifier null."""
    fragment = _resolve(_api("c1ccccc1O"), _api("CC(=O)O", carbon_atoms=2))
    result = assemble_parent_structure(
        fragment, neutralized=None, policy_version="1.0.0"
    )
    assert result.status is ParentStructureStatus.MIXTURE_PRESERVED
    assert result.parent_isomeric_smiles is None
    assert result.parent_canonical_smiles is None
    assert result.parent_inchi is None
    assert result.parent_inchi_key is None
    assert result.removed_water_count is None
    assert result.was_neutralized is None


def test_protected_company_publishes_a_non_pharmaceutical_counterion() -> None:
    """One API with protected company publishes identifiers without removals."""
    fragment = _resolve(_api("CCN", cation_sites=1), _protected())
    result = assemble_parent_structure(
        fragment,
        neutralized=_neutralized("CCN", was_neutralized=False),
        policy_version="1.0.0",
    )
    assert result.status is ParentStructureStatus.NON_PHARMACEUTICAL_COUNTERION
    assert result.parent_isomeric_smiles == "CCN"
    assert result.removed_counterions == ()
    assert result.removed_water_count == 0


def test_protected_company_keeps_the_confirmed_removal_audit() -> None:
    """A protected-company parent reports the removals confirmed earlier."""
    fragment = _resolve(_api("CCN", cation_sites=1), _water(), _protected())
    result = assemble_parent_structure(
        fragment,
        neutralized=_neutralized("CCN", was_neutralized=False),
        policy_version="1.0.0",
    )
    assert result.status is ParentStructureStatus.NON_PHARMACEUTICAL_COUNTERION
    assert result.removed_water_count == 1
    assert result.removed_counterions == ()
    assert result.removed_solvents == ()


def test_extra_warnings_reach_the_published_result() -> None:
    """The normalization reason survives the published parent."""
    fragment = _resolve(_api("CCO"))
    result = assemble_parent_structure(
        fragment,
        neutralized=_neutralized("CCO", was_neutralized=False),
        policy_version="1.0.0",
        extra_warnings=("coordination_complex_protected",),
    )
    assert result.status is ParentStructureStatus.UNCHANGED
    assert "coordination_complex_protected" in result.warnings


def test_ambiguous_without_protected_company_stays_a_mixture() -> None:
    """Ambiguity without a single protected-company candidate stays null."""
    fragment = _resolve(_water(), _chloride())
    result = assemble_parent_structure(
        fragment, neutralized=None, policy_version="1.0.0"
    )
    assert result.status is ParentStructureStatus.MIXTURE_PRESERVED
    assert result.parent_isomeric_smiles is None
    assert "unproven_fragments_retained" in result.warnings


def test_toolkit_absence_passes_through_without_a_parent() -> None:
    """An unavailable toolkit publishes nothing and keeps the toolkit flag."""
    fragment = ParentFragmentResult(
        status=ParentFragmentStatus.TOOLKIT_UNAVAILABLE,
        policy_version="1.0.0",
        source_smiles="CCN",
        input_component_count=0,
        warnings=("toolkit_unavailable",),
        toolkit_available=False,
    )
    result = assemble_parent_structure(
        fragment, neutralized=None, policy_version="1.0.0"
    )
    assert result.status is ParentStructureStatus.TOOLKIT_UNAVAILABLE
    assert result.toolkit_available is False
    assert result.parent_isomeric_smiles is None


def test_invalid_and_missing_inputs_pass_through() -> None:
    """Refused inputs keep their status without identifiers."""
    for fragment_status, status in (
        (ParentFragmentStatus.INVALID_SMILES, ParentStructureStatus.INVALID_SMILES),
        (
            ParentFragmentStatus.MISSING_STRUCTURE,
            ParentStructureStatus.MISSING_STRUCTURE,
        ),
    ):
        fragment = ParentFragmentResult(
            status=fragment_status,
            policy_version="1.0.0",
            source_smiles="",
            input_component_count=0,
            warnings=("reason",),
        )
        result = assemble_parent_structure(
            fragment, neutralized=None, policy_version="1.0.0"
        )
        assert result.status is status
        assert result.parent_isomeric_smiles is None


def test_publishing_without_neutralization_is_rejected() -> None:
    """A publishing decision without neutralization evidence is a bug."""
    fragment = _resolve(_api("CCN", cation_sites=1), _chloride())
    with pytest.raises(ValueError, match="requires neutralization"):
        assemble_parent_structure(fragment, neutralized=None, policy_version="1.0.0")


def test_publishing_without_parent_smiles_is_rejected() -> None:
    fragment = replace(_resolve(_api("CCO")), parent_smiles=None)
    with pytest.raises(
        ValueError, match="^A publishing fragment decision requires a parent SMILES$"
    ):
        assemble_parent_structure(
            fragment, neutralized=_neutralized("CCO"), policy_version="1.0.0"
        )


def test_removed_name_falls_back_to_smiles() -> None:
    """A removed fragment without a dictionary name keeps its identity."""
    fragment = _resolve(_api("CCN", cation_sites=1), _water())
    assert fragment.removed_water[0].name == "Water"
    result = assemble_parent_structure(
        fragment,
        neutralized=_neutralized("CCN", was_neutralized=False),
        policy_version="1.0.0",
    )
    assert result.removed_solvents == ()


def test_neutralization_profile_gate_rejects_unsigned_profiles() -> None:
    """Tautomerization and isotope resets stay gated behind a signed profile."""
    with pytest.raises(ValueError, match="neutralization profile"):
        ParentStructurePolicy(neutralization_profile="tautomerize")
    assert ParentStructurePolicy().neutralization_profile == "standard"

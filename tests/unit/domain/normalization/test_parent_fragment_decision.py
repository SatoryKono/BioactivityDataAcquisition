"""Pure decision checks for parent-fragment resolution (PARENT-04).

The decision works on chemical evidence, never on toolkit objects. Every case
below mirrors an acceptance bullet of issue #13959: confirmed removals carry a
chemical reason, unproven roles stay retained, and mixtures are never replaced
by a simplified parent.
"""

from __future__ import annotations

import pytest

from bioetl.domain.normalization.parent_fragment_contract import (
    FragmentDisposition,
    FragmentEvidence,
    ParentFragmentStatus,
)
from bioetl.domain.normalization.parent_fragment_rules import (
    charge_confirmed_index,
    confirmed_counterion_indices,
    retained_reason,
)
from bioetl.domain.normalization.parent_fragment_result import (
    ParentFragmentResult,
)
from bioetl.domain.normalization.parent_fragment_decision import (
    resolve_fragment_evidence,
)
from bioetl.domain.types.parent_fragments import (
    FragmentCategory,
    FragmentRole,
    RemovalPolicy,
)

pytestmark = pytest.mark.unit


def _evidence(
    smiles: str,
    *,
    charge: int = 0,
    category: FragmentCategory | None = None,
    role: FragmentRole | None = None,
    policy: RemovalPolicy | None = None,
    effective: int | None = None,
    cation_sites: int = 0,
    anion_sites: int = 0,
    carbons: int = 6,
    verified: bool = True,
    warnings: tuple[str, ...] = (),
    name: str | None = None,
    entry_id: str | None = None,
) -> FragmentEvidence:
    """Build chemical evidence for one component of a test structure."""
    return FragmentEvidence(
        smiles=smiles,
        formal_charge=charge,
        entry_id=entry_id,
        entry_name=name,
        role=role,
        category=category,
        removal_policy=policy,
        effective_charge=charge if effective is None else effective,
        cation_sites=cation_sites,
        anion_sites=anion_sites,
        carbon_atoms=carbons,
        form_verified=verified,
        dictionary_warnings=warnings,
    )


def _api(smiles: str, **overrides: object) -> FragmentEvidence:
    """Build evidence for an unknown component that may carry the activity."""
    payload: dict[str, object] = {"carbons": 6}
    payload.update(overrides)
    return _evidence(smiles, **payload)  # type: ignore[arg-type]


def _water(count: int = 1) -> list[FragmentEvidence]:
    """Build evidence for water components matched by the whitelist."""
    return [
        _evidence(
            "O",
            carbons=0,
            category=FragmentCategory.WATER,
            role=FragmentRole.WATER,
            policy=RemovalPolicy.REQUIRES_ROLE_PROOF,
            name="Water",
            entry_id="water",
        )
        for _ in range(count)
    ]


def _solvent(smiles: str = "CCO") -> FragmentEvidence:
    """Build evidence for a solvent component matched by the whitelist."""
    return _evidence(
        smiles,
        carbons=2,
        category=FragmentCategory.SOLVENTS,
        role=FragmentRole.SOLVENT,
        policy=RemovalPolicy.REQUIRES_ROLE_PROOF,
        name="Ethanol",
        entry_id="ethanol",
    )


def _counterion(
    smiles: str, *, effective: int, name: str = "Chloride", **overrides: object
) -> FragmentEvidence:
    """Build evidence for a pharmaceutical counterion matched by the whitelist."""
    payload: dict[str, object] = {
        "charge": -1 if smiles.startswith("[") else 0,
        "carbons": 0,
        "category": FragmentCategory.PHARMACEUTICAL_SALTS,
        "role": FragmentRole.COUNTERION,
        "policy": RemovalPolicy.REQUIRES_ROLE_PROOF,
        "effective": effective,
        "name": name,
        "entry_id": name.lower(),
    }
    payload.update(overrides)
    return _evidence(smiles, **payload)  # type: ignore[arg-type]


def _unreviewed(smiles: str, **overrides: object) -> FragmentEvidence:
    """Build evidence for an unreviewed dictionary component."""
    payload: dict[str, object] = {
        "category": FragmentCategory.UNREVIEWED_SALTS,
        "role": FragmentRole.UNREVIEWED,
        "policy": RemovalPolicy.RETAIN,
        "entry_id": "seed",
        "name": "Unreviewed seed",
    }
    payload.update(overrides)
    return _evidence(smiles, **payload)  # type: ignore[arg-type]


def _protected(smiles: str, **overrides: object) -> FragmentEvidence:
    """Build evidence for a retained non-pharmaceutical component."""
    payload: dict[str, object] = {
        "category": FragmentCategory.RETAINED_COUNTERIONS,
        "role": FragmentRole.PROTECTED,
        "policy": RemovalPolicy.RETAIN,
        "entry_id": "tetrafluoroboranuide",
        "name": "Tetrafluoroborate",
    }
    payload.update(overrides)
    return _evidence(smiles, **payload)  # type: ignore[arg-type]


def _resolve(*items: FragmentEvidence) -> ParentFragmentResult:
    """Resolve test evidence with the pinned test policy version."""
    return resolve_fragment_evidence(
        tuple(items),
        source_smiles="test-source",
        policy_version="1.0.0",
        dictionary_version="1.0.0",
    )


def test_single_component_structure_is_never_split() -> None:
    """A single component stays whole, including an internal zwitterion."""
    result = _resolve(_api("C1=CC=C[N+](=C1)[O-]", charge=0))
    assert result.status is ParentFragmentStatus.UNCHANGED
    assert result.parent_smiles == "C1=CC=C[N+](=C1)[O-]"
    assert result.removed_count == 0
    assert result.retained_count == 1
    assert result.fragments[0].disposition is FragmentDisposition.RETAINED_API
    assert result.fragments[0].reason == "single_component_structure_not_split"


def test_ethylamine_hydrochloride_is_resolved_by_charge() -> None:
    """CCN.Cl: the amine balances the chloride, so the salt is confirmed."""
    result = _resolve(_api("CCN", cation_sites=1), _counterion("Cl", effective=-1))
    assert result.status is ParentFragmentStatus.RESOLVED
    assert result.parent_smiles == "CCN"
    assert result.removed_count == 1
    assert result.retained_count == 1
    (removed,) = result.removed_counterions
    assert removed.reason == "counterion_removed_after_charge_confirmation"
    assert result.to_payload()["removed_count"] == 1


def test_sodium_benzoate_is_resolved_with_an_unreviewed_api() -> None:
    """An unreviewed benzoate stays the API; the confirmed sodium leaves."""
    result = _resolve(
        _unreviewed("c1ccccc1C(=O)[O-]", charge=-1, carbons=7),
        _counterion("[Na+]", charge=1, effective=1, name="Sodium"),
    )
    assert result.status is ParentFragmentStatus.RESOLVED
    assert result.parent_smiles == "c1ccccc1C(=O)[O-]"
    assert result.removed_count == 1
    assert result.input_component_count == 2
    assert result.removed_count + result.retained_count == 2


def test_citric_acid_monohydrate_keeps_the_acid() -> None:
    """Citric acid with water resolves to the acid with exact water count."""
    result = _resolve(_api("OC(=O)CC(O)(CC(=O)O)C(=O)O", anion_sites=1), *_water())
    assert result.status is ParentFragmentStatus.RESOLVED
    assert result.removed_water[0].multiplicity == 1
    assert result.removed_water[0].reason == "water_removed_as_hydrate"
    assert result.removed_count == 1
    assert result.retained_count == 1


def test_dihydrate_reports_the_exact_water_multiplicity() -> None:
    """Two identical waters leave as one report with multiplicity two."""
    result = _resolve(_api("CCN", cation_sites=1), *_water(2))
    assert result.status is ParentFragmentStatus.RESOLVED
    assert result.removed_water[0].multiplicity == 2
    assert result.removed_count == 2
    assert result.retained_count == 1
    assert result.removed_count + result.retained_count == 3


def test_dihydrochloride_monohydrate_ethanolate_balances_exactly() -> None:
    """A doubly protonated base balances two chlorides, water and ethanol."""
    result = _resolve(
        _api("NCC[NH3+]", charge=1, cation_sites=1, carbons=2),
        _counterion("[Cl-]", effective=-1),
        _counterion("[Cl-]", effective=-1),
        *_water(),
        _solvent(),
    )
    assert result.status is ParentFragmentStatus.RESOLVED
    assert result.parent_smiles == "NCC[NH3+]"
    assert result.removed_count == 4
    assert result.retained_count == 1
    assert len(result.removed_counterions) == 1
    assert result.removed_counterions[0].multiplicity == 2
    assert result.removed_water[0].multiplicity == 1
    assert result.removed_solvents[0].multiplicity == 1


def test_second_chloride_without_charge_capacity_is_retained() -> None:
    """A monobasic amine cannot balance two chlorides; the extra one stays."""
    result = _resolve(
        _api("CCN", cation_sites=1),
        _counterion("[Cl-]", effective=-1),
        _counterion("[Cl-]", effective=-1),
    )
    assert result.status is ParentFragmentStatus.AMBIGUOUS_RETAINED
    assert result.parent_smiles is None
    assert result.removed_count == 1
    assert result.retained_count == 2
    assert "unproven_fragments_retained" in result.warnings


def test_two_distinct_apis_are_preserved_as_a_mixture() -> None:
    """Two different potential APIs are never reduced to one by size."""
    result = _resolve(_api("c1ccccc1O"), _api("CC(=O)O", anion_sites=1, carbons=2))
    assert result.status is ParentFragmentStatus.MIXTURE_PRESERVED
    assert result.parent_smiles is None
    assert result.removed_count == 0
    assert result.retained_count == 2
    assert "multiple_api_candidates_preserved" in result.warnings


def test_cocrystal_acid_next_to_non_ionizable_api_is_preserved() -> None:
    """Neutral benzoic acid next to a non-ionizable API is not a salt."""
    result = _resolve(
        _unreviewed("c1ccccc1C(=O)O", carbons=7),
        _api("CC(=O)Nc1ccccc1", carbons=8),
    )
    assert result.status is ParentFragmentStatus.MIXTURE_PRESERVED
    assert result.parent_smiles is None
    assert result.removed_count == 0


def test_neutral_acetic_acid_is_retained_as_a_possible_solvate() -> None:
    """Neutral AcOH keeps its unproven role even next to a basic API."""
    result = _resolve(
        _api("CCN", cation_sites=1),
        _unreviewed("CC(=O)O", anion_sites=1, carbons=2),
    )
    assert result.status is ParentFragmentStatus.MIXTURE_PRESERVED
    assert result.parent_smiles is None
    assert result.removed_count == 0


def test_acetate_anion_stays_retained_without_a_signed_role() -> None:
    """Acetate is unreviewed in v1 dictionaries, so it is never removed."""
    result = _resolve(
        _api("CC[NH3+]", charge=1, cation_sites=1),
        _unreviewed("CC(=O)[O-]", charge=-1, anion_sites=0, carbons=2),
    )
    assert result.status is ParentFragmentStatus.MIXTURE_PRESERVED
    assert result.parent_smiles is None
    assert result.removed_count == 0


def test_tetrafluoroborate_is_retained_by_policy() -> None:
    """BF4- stays with the API; a non-pharmaceutical counterion is not removed."""
    result = _resolve(
        _api("CCN", cation_sites=1), _protected("F[B-](F)(F)F", charge=-1, carbons=0)
    )
    assert result.status is ParentFragmentStatus.AMBIGUOUS_RETAINED
    assert result.parent_smiles is None
    assert result.removed_count == 0
    assert result.retained_count == 2
    reasons = {fragment.reason for fragment in result.fragments}
    assert "protected_fragment_retained_by_policy" in reasons


def test_tfa_is_retained_with_its_pending_decision_warning() -> None:
    """TFA is retained with TFA_RETAIN_PENDING_SIGNED_DECISION until approval."""
    result = _resolve(
        _api("CCN", cation_sites=1),
        _protected(
            "FC(F)(F)C(=O)O",
            carbons=2,
            anion_sites=1,
            warnings=("TFA_RETAIN_PENDING_SIGNED_DECISION",),
            entry_id="tfa",
            name="Trifluoroacetic acid",
        ),
    )
    assert result.status is ParentFragmentStatus.AMBIGUOUS_RETAINED
    assert result.parent_smiles is None
    assert "TFA_RETAIN_PENDING_SIGNED_DECISION" in result.warnings


def test_all_matched_components_without_an_api_are_never_emptied() -> None:
    """Water plus sodium with no API candidate is ambiguity, not success."""
    result = _resolve(*_water(), _counterion("[Na+]", charge=1, effective=1))
    assert result.status is ParentFragmentStatus.AMBIGUOUS_RETAINED
    assert result.parent_smiles is None
    assert result.removed_count == 0
    assert "no_api_candidate_confirmed" in result.warnings


def test_charge_mismatch_is_retained_despite_a_structural_match() -> None:
    """A counterion whose charge is not confirmed keeps its fragment."""
    result = _resolve(
        _api("CCN", cation_sites=1),
        _counterion("[Cl-]", effective=-1, verified=False),
    )
    assert result.status is ParentFragmentStatus.AMBIGUOUS_RETAINED
    assert result.parent_smiles is None
    assert result.removed_count == 0
    reasons = {fragment.reason for fragment in result.fragments}
    assert "dictionary_form_charge_mismatch_retained" in reasons


def test_no_fragment_components_preserves_the_missing_structure_status() -> None:
    result = _resolve()

    assert result.status is ParentFragmentStatus.MISSING_STRUCTURE
    assert result.input_component_count == result.removed_count == 0
    assert result.parent_smiles is None


def test_charge_confirmed_but_unclassified_component_stays_a_candidate() -> None:
    organic = _evidence(
        "[O-]C(=O)C(=O)[O-]",
        charge=-2,
        carbons=2,
        category=FragmentCategory.RETAINED_COUNTERIONS,
        role=FragmentRole.PROTECTED,
    )
    sodium = _counterion("[Na+]", charge=1, effective=1)
    result = _resolve(organic, sodium, sodium)

    assert result.status is ParentFragmentStatus.AMBIGUOUS_RETAINED
    assert result.parent_smiles is None
    assert result.removed_count == 0
    retained = [item for item in result.fragments if item.smiles == organic.smiles]
    assert len(retained) == 1
    assert retained[0].disposition is FragmentDisposition.RETAINED_CANDIDATE


def test_counterion_balance_requires_a_suitable_organic_candidate() -> None:
    chloride = _counterion("[Cl-]", effective=-1)
    sodium = _evidence("[Na+]", charge=1, carbons=0)
    assert charge_confirmed_index((sodium, chloride)) is None
    assert charge_confirmed_index((chloride, _api("CC[NH3+]", charge=1))) == 1
    neutral = _api("CC")
    assert not confirmed_counterion_indices((neutral, chloride), api_index=0)
    assert retained_reason(neutral) == "unknown_fragment_retained"
    assert retained_reason(_solvent()) == "solvent_retained_without_api_candidate"

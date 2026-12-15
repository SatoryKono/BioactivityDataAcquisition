"""End-to-end fragment checks with the pinned v1 whitelist (PARENT-04).

These tests need RDKit and are skipped without it. They load the real
versioned bundle from ``configs/reference/parent_fragments/1.0.0`` with its
pinned manifest digest, so they prove the exact whitelist behavior, not a
test double.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from bioetl.domain.config.runtime import ParentStructurePolicy
from bioetl.domain.normalization.parent_fragment_contract import (
    FragmentDisposition,
    ParentFragmentStatus,
)
from bioetl.domain.normalization.parent_fragments import ParentFragmentCatalog
from bioetl.domain.ports import ParentFragmentPort
from bioetl.infrastructure.adapters.parent_fragment_resolution import (
    RdkitParentFragmentResolution,
)
from bioetl.infrastructure.config.parent_fragment_loader import (
    load_parent_fragment_catalog,
)

pytestmark = pytest.mark.unit

_POLICY = ParentStructurePolicy(enabled=True)

_BUNDLE = (
    Path(__file__).resolve().parents[4]
    / "configs"
    / "reference"
    / "parent_fragments"
    / "1.0.0"
)


@pytest.fixture(scope="module")
def catalog() -> ParentFragmentCatalog:
    """Load the pinned v1 bundle once; skip the module without RDKit."""
    pytest.importorskip("rdkit")
    digest = (_BUNDLE / "manifest.sha256").read_text(encoding="utf-8").split()[0]
    return load_parent_fragment_catalog(_BUNDLE, expected_sha256=digest)


@pytest.fixture(scope="module")
def resolver(
    catalog: ParentFragmentCatalog,
) -> RdkitParentFragmentResolution:
    """Build the resolution adapter on the pinned whitelist."""
    return RdkitParentFragmentResolution(catalog)


def test_adapter_implements_the_public_protocol(
    resolver: RdkitParentFragmentResolution,
) -> None:
    """The RDKit adapter satisfies the runtime-checkable port protocol."""
    port: ParentFragmentPort = resolver
    assert isinstance(port, ParentFragmentPort)


def test_bundle_reports_version_1_0_0(
    resolver: RdkitParentFragmentResolution, catalog: ParentFragmentCatalog
) -> None:
    """The adapter applies the pinned v1 dictionary version."""
    assert catalog.version == "1.0.0"
    result = resolver.resolve_fragments("CCN", policy=_POLICY)
    assert result.dictionary_version == "1.0.0"


def test_single_component_is_never_split(
    resolver: RdkitParentFragmentResolution,
) -> None:
    """A single component stays whole with itself as the parent."""
    result = resolver.resolve_fragments("CCN", policy=_POLICY)
    assert result.status is ParentFragmentStatus.UNCHANGED
    assert result.parent_smiles == "CCN"
    assert result.input_component_count == 1
    assert result.removed_count == 0


def test_ethylamine_hydrochloride_confirms_the_chloride(
    resolver: RdkitParentFragmentResolution,
) -> None:
    """CCN.Cl resolves: the amine balances the whitelisted chloride (incl. CCN.Cl)."""
    result = resolver.resolve_fragments("CCN.Cl", policy=_POLICY)
    assert result.status is ParentFragmentStatus.RESOLVED
    assert result.parent_smiles == "CCN"
    assert result.input_component_count == 2
    assert result.removed_count == 1
    assert result.retained_count == 1
    (removed,) = result.removed_counterions
    assert removed.name == "Chloride"
    assert removed.reason == "counterion_removed_after_charge_confirmation"


def test_sodium_benzoate_removes_only_the_confirmed_sodium(
    resolver: RdkitParentFragmentResolution,
) -> None:
    """Sodium benzoate resolves to benzoate with the sodium reported separately."""
    result = resolver.resolve_fragments("c1ccccc1C(=O)[O-].[Na+]", policy=_POLICY)
    assert result.status is ParentFragmentStatus.RESOLVED
    assert result.removed_count == 1
    assert result.retained_count == 1
    (removed,) = result.removed_counterions
    assert removed.name == "Sodium"
    assert result.parent_smiles is not None
    assert "[Na+]" not in result.parent_smiles


def test_citric_acid_monohydrate_reports_water_with_multiplicity(
    resolver: RdkitParentFragmentResolution,
) -> None:
    """Citric acid with water resolves; the water keeps its exact multiplicity."""
    result = resolver.resolve_fragments("OC(=O)CC(O)(CC(=O)O)C(=O)O.O", policy=_POLICY)
    assert result.status is ParentFragmentStatus.RESOLVED
    assert result.removed_water[0].multiplicity == 1
    assert result.removed_water[0].reason == "water_removed_as_hydrate"
    assert result.removed_count + result.retained_count == 2


def test_lysine_hydrochloride_keeps_the_amino_acid(
    resolver: RdkitParentFragmentResolution,
) -> None:
    """Lysine.HCl resolves to lysine; the chloride role is charge-confirmed."""
    result = resolver.resolve_fragments("C(CCN)C[C@@H](C(=O)O)N.Cl", policy=_POLICY)
    assert result.status is ParentFragmentStatus.RESOLVED
    assert result.removed_count == 1
    assert result.retained_count == 1
    (removed,) = result.removed_counterions
    assert removed.name == "Chloride"


def test_two_different_apis_are_preserved_as_a_mixture(
    resolver: RdkitParentFragmentResolution,
) -> None:
    """Two distinct potential APIs are never reduced to one by size."""
    result = resolver.resolve_fragments("c1ccccc1O.CC(=O)O", policy=_POLICY)
    assert result.status is ParentFragmentStatus.MIXTURE_PRESERVED
    assert result.parent_smiles is None
    assert result.removed_count == 0
    assert result.retained_count == 2


def test_fragment_resolver_retains_tetrafluoroborate_by_policy(
    resolver: RdkitParentFragmentResolution,
) -> None:
    """BF4- next to an amine is retained; a non-pharmaceutical ion is not removed."""
    result = resolver.resolve_fragments("CCN.F[B-](F)(F)F", policy=_POLICY)
    assert result.status is ParentFragmentStatus.AMBIGUOUS_RETAINED
    assert result.parent_smiles is None
    assert result.removed_count == 0
    assert result.retained_count == 2
    reasons = {fragment.reason for fragment in result.fragments}
    assert "protected_fragment_retained_by_policy" in reasons


def test_fragment_resolver_retains_tfa_with_pending_decision_warning(
    resolver: RdkitParentFragmentResolution,
) -> None:
    """TFA stays retained with TFA_RETAIN_PENDING_SIGNED_DECISION."""
    result = resolver.resolve_fragments("CCN.FC(F)(F)C(=O)O", policy=_POLICY)
    assert result.status is ParentFragmentStatus.AMBIGUOUS_RETAINED
    assert result.parent_smiles is None
    assert "TFA_RETAIN_PENDING_SIGNED_DECISION" in result.warnings


def test_neutral_sodium_chloride_written_salt_is_confirmed(
    resolver: RdkitParentFragmentResolution,
) -> None:
    """A neutral-written sodium salt resolves through the effective charge."""
    result = resolver.resolve_fragments("CC(=O)O.[Na]", policy=_POLICY)
    assert result.status is ParentFragmentStatus.RESOLVED
    assert result.removed_count == 1
    assert result.retained_count == 1


def test_enhanced_stereo_groups_survive_perception(
    resolver: RdkitParentFragmentResolution,
) -> None:
    """An AND group is preserved through perception, never split or dropped."""
    result = resolver.resolve_fragments("C[C@H](N)C(=O)O |&1:1|", policy=_POLICY)
    assert result.status is ParentFragmentStatus.UNCHANGED
    assert result.parent_smiles is not None
    assert "|" in result.parent_smiles
    assert "&1:1" in result.parent_smiles


def test_fragment_resolver_refuses_invalid_smiles_with_a_reason(
    resolver: RdkitParentFragmentResolution,
) -> None:
    """A malformed structure is refused, never guessed."""
    result = resolver.resolve_fragments("not-a-smiles", policy=_POLICY)
    assert result.status is ParentFragmentStatus.INVALID_SMILES
    assert result.parent_smiles is None
    assert "smiles_parse_failed" in result.warnings


def test_fragment_resolver_refuses_missing_structure(
    resolver: RdkitParentFragmentResolution,
) -> None:
    """A blank structure is refused without a fragment decision."""
    result = resolver.resolve_fragments("   ", policy=_POLICY)
    assert result.status is ParentFragmentStatus.MISSING_STRUCTURE
    assert result.parent_smiles is None


def test_every_case_reports_fragments_reasons_and_audit(
    resolver: RdkitParentFragmentResolution,
) -> None:
    """Each decision carries the final fragments, a reason and the audit trail."""
    cases = [
        "CCN.Cl",
        "c1ccccc1C(=O)[O-].[Na+]",
        "OC(=O)CC(O)(CC(=O)O)C(=O)O.O",
        "C(CCN)C[C@@H](C(=O)O)N.Cl",
        "c1ccccc1O.CC(=O)O",
        "CCN.F[B-](F)(F)F",
        "CCN.FC(F)(F)C(=O)O",
        "CC(=O)O.[Na]",
    ]
    for smiles in cases:
        result = resolver.resolve_fragments(smiles, policy=_POLICY)
        assert result.input_component_count >= 1
        assert result.removed_count + result.retained_count == (
            result.input_component_count
        )
        for fragment in result.fragments:
            assert fragment.reason
            assert fragment.disposition in FragmentDisposition
            assert fragment.multiplicity >= 1
        assert result.dictionary_version == "1.0.0"

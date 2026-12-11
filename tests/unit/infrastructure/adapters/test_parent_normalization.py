"""Exact RDKit controls for the optional parent normalization adapter."""

from __future__ import annotations

import pytest

from bioetl.domain.config.runtime import ParentStructurePolicy
from bioetl.domain.normalization.parent_normalization_contract import (
    ParentNormalizationStatus,
)
from bioetl.domain.ports import ParentNormalizationPort
from bioetl.domain.ports.noop import NoOpParentNormalization
from bioetl.infrastructure.adapters import parent_normalization as adapter
from bioetl.infrastructure.adapters._parent_normalization_support import (
    METAL_ELEMENTS,
    PROTECTED_METAL_ELEMENTS,
)

pytestmark = pytest.mark.unit

_POLICY = ParentStructurePolicy(enabled=True)


@pytest.fixture
def normalizer() -> adapter.RdkitParentNormalization:
    """Skip the whole module when RDKit is not installed."""
    pytest.importorskip("rdkit")
    return adapter.RdkitParentNormalization()


def test_noop_implements_the_public_protocol() -> None:
    """The no-op port satisfies the runtime-checkable protocol."""
    port: ParentNormalizationPort = NoOpParentNormalization()
    assert isinstance(port, ParentNormalizationPort)


def test_noop_reports_toolkit_absence_without_inventing_a_structure() -> None:
    """The no-op port never publishes a normalized structure."""
    result = NoOpParentNormalization().normalize("CCO", policy=_POLICY)
    assert result.status is ParentNormalizationStatus.TOOLKIT_UNAVAILABLE
    assert result.toolkit_available is False
    assert result.normalized_smiles is None
    assert result.source_smiles == "CCO"
    assert result.warnings == ("toolkit_unavailable",)


def test_sodium_acetate_separates_at_the_ionic_stage(
    normalizer: adapter.RdkitParentNormalization,
) -> None:
    """A confirmed salt splits into its counterion and its organic anion."""
    result = normalizer.normalize("CC(=O)O.[Na]", policy=_POLICY)
    assert result.status is ParentNormalizationStatus.NORMALIZED
    assert result.normalized_smiles == "CC(=O)[O-].[Na+]"
    assert result.component_count == 2
    assert result.warnings == ()


def test_bonded_sodium_acetate_reports_the_broken_metal_bond(
    normalizer: adapter.RdkitParentNormalization,
) -> None:
    """A metal-ligand bond broken by the stage is reported as split."""
    result = normalizer.normalize("CC(=O)O[Na]", policy=_POLICY)
    assert result.normalized_smiles == "CC(=O)[O-].[Na+]"
    assert result.component_count == 2
    assert result.metal_bonds_split is True


def test_already_ionized_salt_reports_no_broken_bond(
    normalizer: adapter.RdkitParentNormalization,
) -> None:
    """A salt that already arrives separated is confirmed, not split."""
    result = normalizer.normalize("CC(=O)[O-].[Na+]", policy=_POLICY)
    assert result.status is ParentNormalizationStatus.UNCHANGED
    assert result.component_count == 2
    assert result.metal_bonds_split is False


def test_protected_metal_keeps_its_ligand_next_to_a_salt(
    normalizer: adapter.RdkitParentNormalization,
) -> None:
    """A protected metal is found by the scan and never disconnected."""
    result = normalizer.normalize("CO[Au].[Na+]", policy=_POLICY)
    assert result.component_count == 2
    assert result.metal_bonds_split is False
    assert "coordination_complex_protected" in result.warnings
    assert "[Au]" in str(result.normalized_smiles)


def test_every_protected_metal_is_scanned() -> None:
    """A metal that is never scanned could not be protected."""
    assert PROTECTED_METAL_ELEMENTS <= METAL_ELEMENTS


def test_cisplatin_keeps_its_coordination_bonds(
    normalizer: adapter.RdkitParentNormalization,
) -> None:
    """A coordination complex is never split by the metal disconnector."""
    result = normalizer.normalize("N.N.Cl[Pt]Cl.N", policy=_POLICY)
    assert result.status is ParentNormalizationStatus.UNCHANGED
    assert result.component_count == 4
    assert result.metal_bonds_split is False
    assert result.warnings == ("coordination_complex_protected",)
    assert "[Pt]" in str(result.normalized_smiles)


def test_bonded_platinum_stays_whole(
    normalizer: adapter.RdkitParentNormalization,
) -> None:
    """The bonded platinum form of cisplatin stays a single component."""
    result = normalizer.normalize("Cl[Pt](Cl)(N)N", policy=_POLICY)
    assert result.component_count == 1
    assert result.metal_bonds_split is False
    assert result.warnings == ("coordination_complex_protected",)


def test_organometallic_bond_is_protected(
    normalizer: adapter.RdkitParentNormalization,
) -> None:
    """A metal bonded to carbon is an organometallic bond, not a salt."""
    result = normalizer.normalize("CC[Na]", policy=_POLICY)
    assert result.metal_bonds_split is False
    assert result.warnings == ("organometallic_bond_protected",)


def test_invalid_smiles_is_refused_with_a_reason(
    normalizer: adapter.RdkitParentNormalization,
) -> None:
    """A malformed structure is refused, never guessed."""
    result = normalizer.normalize("not-a-smiles", policy=_POLICY)
    assert result.status is ParentNormalizationStatus.INVALID_SMILES
    assert result.normalized_smiles is None
    assert result.component_count is None
    assert result.warnings == ("smiles_parse_failed",)
    assert result.source_smiles == "not-a-smiles"


def test_missing_structure_is_refused(
    normalizer: adapter.RdkitParentNormalization,
) -> None:
    """An empty input is a missing structure, not an invalid one."""
    result = normalizer.normalize("   ", policy=_POLICY)
    assert result.status is ParentNormalizationStatus.MISSING_STRUCTURE
    assert result.warnings == ("missing_structure",)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("C[N+](=O)[O-]", "C[N+](=O)[O-]"),
        ("CN=[N+]=[N-]", "CN=[N+]=[N-]"),
        ("C[N+]([O-])C", "C[N+](C)[O-]"),
        ("CS(=O)C", "C[S+](C)[O-]"),
    ],
)
def test_functional_groups_are_normalized(
    normalizer: adapter.RdkitParentNormalization,
    source: str,
    expected: str,
) -> None:
    """Nitro, azide, N-oxide and sulfoxide groups reach one canonical form."""
    result = normalizer.normalize(source, policy=_POLICY)
    assert result.normalized_smiles == expected
    assert result.component_count == 1


def test_stereochemistry_is_preserved(
    normalizer: adapter.RdkitParentNormalization,
) -> None:
    """Normalization never drops an explicitly specified stereocenter."""
    result = normalizer.normalize("C[C@H](N)C(=O)O", policy=_POLICY)
    assert result.normalized_smiles == "C[C@H](N)C(=O)O"
    assert result.status is ParentNormalizationStatus.UNCHANGED
    assert "|" not in str(result.normalized_smiles)


def test_enhanced_stereochemistry_survives_serialization(
    normalizer: adapter.RdkitParentNormalization,
) -> None:
    """Enhanced stereo groups are serialized instead of being dropped."""
    result = normalizer.normalize("C[C@H](F)C[C@H](O)Cl |a:4,&1:1|", policy=_POLICY)
    assert result.normalized_smiles is not None
    assert "|a:4,&1:1|" in result.normalized_smiles
    assert result.component_count == 1


def test_normalization_is_deterministic(
    normalizer: adapter.RdkitParentNormalization,
) -> None:
    """A fixed toolkit and policy produce the same decision every time."""
    first = normalizer.normalize("CC(=O)O.[Na]", policy=_POLICY)
    second = normalizer.normalize("CC(=O)O.[Na]", policy=_POLICY)
    assert first == second


def test_second_pass_does_not_change_the_graph(
    normalizer: adapter.RdkitParentNormalization,
) -> None:
    """The stage is idempotent after an allowed normalization."""
    first = normalizer.normalize("CC(=O)O.[Na]", policy=_POLICY)
    second = normalizer.normalize(str(first.normalized_smiles), policy=_POLICY)
    assert second.normalized_smiles == first.normalized_smiles
    assert second.component_count == first.component_count


def test_unknown_component_is_not_removed(
    normalizer: adapter.RdkitParentNormalization,
) -> None:
    """The stage never drops a component it cannot classify."""
    result = normalizer.normalize("CCO.CCO", policy=_POLICY)
    assert result.component_count == 2
    assert result.normalized_smiles is not None
    assert "CCO" in str(result.normalized_smiles)

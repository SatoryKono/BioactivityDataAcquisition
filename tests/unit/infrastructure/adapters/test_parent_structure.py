"""Exact RDKit controls for parent-structure extraction (PARENT-05).

These tests need RDKit and are skipped without it. They prove neutralization
keeps permanent charges, stereochemistry and isotopes, serializes isomeric
and canonical identifiers separately, and never derives a key for a mixture.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from bioetl.domain.config.runtime import ParentStructurePolicy
from bioetl.domain.normalization.parent_structure_contract import (
    ParentStructureStatus,
)
from bioetl.domain.ports import ParentStructurePort
from bioetl.infrastructure.adapters._parent_structure_support import (
    _parse,
    _unneutralized,
    load_structure_kit,
)
from bioetl.infrastructure.adapters.parent_structure import RdkitParentStructure
from bioetl.infrastructure.config.parent_fragment_loader import (
    load_parent_fragment_catalog,
)

pytestmark = pytest.mark.unit

_POLICY = ParentStructurePolicy(enabled=True)
_DISABLED = ParentStructurePolicy()

_BUNDLE = (
    Path(__file__).resolve().parents[4]
    / "configs"
    / "reference"
    / "parent_fragments"
    / "1.0.0"
)

_INCHIKEY = re.compile(r"^[A-Z]{14}-[A-Z]{10}-[A-Z]$")


@pytest.fixture(scope="module")
def extractor() -> RdkitParentStructure:
    """Build the extractor on the pinned v1 bundle; skip without RDKit."""
    pytest.importorskip("rdkit")
    digest = (_BUNDLE / "manifest.sha256").read_text(encoding="utf-8").split()[0]
    catalog = load_parent_fragment_catalog(_BUNDLE, expected_sha256=digest)
    return RdkitParentStructure(catalog)


def test_extractor_implements_the_public_protocol(
    extractor: RdkitParentStructure,
) -> None:
    """The RDKit extractor satisfies the runtime-checkable port protocol."""
    port: ParentStructurePort = extractor
    assert isinstance(port, ParentStructurePort)


def test_disabled_policy_keeps_the_base_values(
    extractor: RdkitParentStructure,
) -> None:
    """An opt-out run publishes no identifier and changes no key."""
    result = extractor.extract_parent("CC(=O)O.[Na]", policy=_DISABLED)
    assert result.status is ParentStructureStatus.UNCHANGED
    assert result.parent_isomeric_smiles is None
    assert result.parent_canonical_smiles is None
    assert result.parent_inchi is None
    assert result.parent_inchi_key is None
    assert result.was_neutralized is None
    assert "parent_extraction_disabled" in result.warnings


def test_sodium_acetate_neutralizes_to_acetic_acid(
    extractor: RdkitParentStructure,
) -> None:
    """Acetate is neutralized to acetic acid with a full identifier set."""
    result = extractor.extract_parent("CC(=O)O.[Na]", policy=_POLICY)
    assert result.status is ParentStructureStatus.CLEANED
    assert result.parent_isomeric_smiles == "CC(=O)O"
    assert result.parent_canonical_smiles == "CC(=O)O"
    assert result.parent_inchi == "InChI=1S/C2H4O2/c1-2(3)4/h1H3,(H,3,4)"
    assert result.parent_inchi_key == "QTBSBXVTEAMEQO-UHFFFAOYSA-N"
    assert result.was_neutralized is True
    assert result.removed_counterions[0].name == "Sodium"
    assert result.dictionary_version == "1.0.0"
    assert result.audit_source == "fragment-catalog+uncharger"


def test_sodium_benzoate_neutralizes_to_benzoic_acid(
    extractor: RdkitParentStructure,
) -> None:
    """Benzoate is neutralized to benzoic acid; the reference case keeps charge."""
    result = extractor.extract_parent("c1ccccc1C(=O)[O-].[Na+]", policy=_POLICY)
    assert result.status is ParentStructureStatus.CLEANED
    assert result.parent_isomeric_smiles == result.parent_canonical_smiles
    assert "c1ccccc1" in (result.parent_isomeric_smiles or "")
    assert result.was_neutralized is True
    assert result.parent_inchi == "InChI=1S/C7H6O2/c8-7(9)6-4-2-1-3-5-6/h1-5H,(H,8,9)"
    assert result.parent_inchi_key == "WPYMKLBDIGXBTP-UHFFFAOYSA-N"


def test_quaternary_ammonium_keeps_its_permanent_charge(
    extractor: RdkitParentStructure,
) -> None:
    """A quaternary ammonium is never decharged by the Uncharger."""
    result = extractor.extract_parent("C[N+](C)(C)C.[Cl-]", policy=_POLICY)
    assert result.status is ParentStructureStatus.CLEANED
    assert result.parent_isomeric_smiles is not None
    assert "[N+]" in result.parent_isomeric_smiles
    assert result.was_neutralized is False
    assert result.parent_inchi is not None


def test_alkene_geometry_is_preserved_in_the_isomeric_parent(
    extractor: RdkitParentStructure,
) -> None:
    """E/Z geometry survives; canonical and isomeric SMILES stay separate."""
    result = extractor.extract_parent("F/C=C/F", policy=_POLICY)
    assert result.status is ParentStructureStatus.UNCHANGED
    assert result.parent_isomeric_smiles == "F/C=C/F"
    assert result.parent_canonical_smiles == "FC=CF"
    assert result.was_neutralized is False


def test_assigned_tetrahedron_is_preserved(
    extractor: RdkitParentStructure,
) -> None:
    """An assigned tetrahedral center survives extraction."""
    result = extractor.extract_parent("C[C@H](N)C(=O)O", policy=_POLICY)
    assert result.status is ParentStructureStatus.UNCHANGED
    assert result.parent_isomeric_smiles is not None
    assert "@" in result.parent_isomeric_smiles


def test_isotope_is_preserved_without_reset(
    extractor: RdkitParentStructure,
) -> None:
    """Isotopes are never reset by neutralization or serialization."""
    result = extractor.extract_parent("[13C]CC(=O)O", policy=_POLICY)
    assert result.status is ParentStructureStatus.UNCHANGED
    assert result.parent_isomeric_smiles is not None
    assert "13C" in result.parent_isomeric_smiles
    assert result.parent_canonical_smiles is not None
    assert result.parent_canonical_smiles != result.parent_isomeric_smiles
    assert result.parent_inchi is not None
    assert "/i1+1" in result.parent_inchi


def test_internal_zwitterion_is_never_split(
    extractor: RdkitParentStructure,
) -> None:
    """A single-component zwitterion stays whole."""
    result = extractor.extract_parent("C1=CC=C[N+](=C1)[O-]", policy=_POLICY)
    assert result.status is ParentStructureStatus.UNCHANGED
    assert result.parent_isomeric_smiles is not None
    assert result.removed_counterions == ()


def test_anionic_nitrogen_is_neutralized_instead_of_protected(
    extractor: RdkitParentStructure,
) -> None:
    """A neutralizable anionic nitrogen is protonated, never protected."""
    result = extractor.extract_parent("C[C@H](F)c1nnn[n-]1", policy=_POLICY)
    assert "permanent_charge_protected" not in result.warnings
    assert result.parent_isomeric_smiles == "C[C@H](F)c1nnn[nH]1"
    assert result.parent_canonical_smiles == "CC(F)c1nnn[nH]1"
    assert "@" in (result.parent_isomeric_smiles or "")
    assert "@" not in (result.parent_canonical_smiles or "")


def test_normalization_warning_reaches_the_published_parent(
    extractor: RdkitParentStructure,
) -> None:
    """A protected coordination complex keeps its normalization reason."""
    result = extractor.extract_parent("[Pt](N)(N)(Cl)Cl", policy=_POLICY)
    assert "coordination_complex_protected" in result.warnings
    assert result.parent_isomeric_smiles is not None


def test_fallback_serializes_the_canonical_identifier_without_stereo() -> None:
    """The fallback keeps the stereochemistry in the isomeric identifier only."""
    pytest.importorskip("rdkit")
    kit = load_structure_kit()
    molecule = _parse(kit, "C[C@H](O)CC")
    result = _unneutralized(kit, molecule, "stereo_lost_during_neutralization")
    assert "@" in result.isomeric_smiles
    assert "@" not in result.canonical_smiles
    assert result.was_neutralized is False
    assert result.warnings == ("stereo_lost_during_neutralization",)


def test_two_apis_publish_no_dedup_key(
    extractor: RdkitParentStructure,
) -> None:
    """A mixture publishes no InChI key for deduplication."""
    result = extractor.extract_parent("c1ccccc1O.CC(=O)O", policy=_POLICY)
    assert result.status is ParentStructureStatus.MIXTURE_PRESERVED
    assert result.parent_isomeric_smiles is None
    assert result.parent_canonical_smiles is None
    assert result.parent_inchi is None
    assert result.parent_inchi_key is None


def test_tetrafluoroborate_reports_a_non_pharmaceutical_counterion(
    extractor: RdkitParentStructure,
) -> None:
    """One API with BF4 company publishes identifiers without removals."""
    result = extractor.extract_parent("CCN.F[B-](F)(F)F", policy=_POLICY)
    assert result.status is ParentStructureStatus.NON_PHARMACEUTICAL_COUNTERION
    assert result.parent_isomeric_smiles == "CCN"
    assert result.removed_counterions == ()
    assert result.parent_inchi is not None


def test_tfa_keeps_its_pending_decision_warning(
    extractor: RdkitParentStructure,
) -> None:
    """TFA company is retained with its pending-decision warning."""
    result = extractor.extract_parent("CCN.FC(F)(F)C(=O)O", policy=_POLICY)
    assert result.status is ParentStructureStatus.NON_PHARMACEUTICAL_COUNTERION
    assert "TFA_RETAIN_PENDING_SIGNED_DECISION" in result.warnings
    assert result.parent_isomeric_smiles == "CCN"


def test_extraction_is_idempotent_on_the_output_graph(
    extractor: RdkitParentStructure,
) -> None:
    """Re-extracting the published parent returns the same identifiers."""
    first = extractor.extract_parent("CC(=O)O.[Na]", policy=_POLICY)
    assert first.parent_isomeric_smiles is not None
    second = extractor.extract_parent(first.parent_isomeric_smiles, policy=_POLICY)
    assert second.status is ParentStructureStatus.UNCHANGED
    assert second.parent_isomeric_smiles == first.parent_isomeric_smiles
    assert second.parent_canonical_smiles == first.parent_canonical_smiles
    assert second.parent_inchi_key == first.parent_inchi_key


def test_extraction_is_invariant_to_fragment_order(
    extractor: RdkitParentStructure,
) -> None:
    """Fragment and atom order never change the published parent."""
    first = extractor.extract_parent("CCN.Cl", policy=_POLICY)
    second = extractor.extract_parent("Cl.CCN", policy=_POLICY)
    assert first.status is ParentStructureStatus.CLEANED
    assert first.parent_isomeric_smiles == second.parent_isomeric_smiles
    assert first.parent_canonical_smiles == second.parent_canonical_smiles
    assert first.parent_inchi_key == second.parent_inchi_key


def test_enhanced_stereo_groups_are_never_dropped_silently(
    extractor: RdkitParentStructure,
) -> None:
    """An AND/OR group survives in CXSMILES; it is never simplified away."""
    result = extractor.extract_parent("C[C@H](N)C(=O)O |&1:1|", policy=_POLICY)
    assert result.parent_isomeric_smiles is not None
    assert "|" in result.parent_isomeric_smiles


def test_invalid_smiles_is_refused(extractor: RdkitParentStructure) -> None:
    """A malformed structure is refused without identifiers."""
    result = extractor.extract_parent("not-a-smiles", policy=_POLICY)
    assert result.status is ParentStructureStatus.INVALID_SMILES
    assert result.parent_isomeric_smiles is None


def test_structure_extractor_refuses_missing_structure(
    extractor: RdkitParentStructure,
) -> None:
    """A blank structure is refused without identifiers."""
    result = extractor.extract_parent("   ", policy=_POLICY)
    assert result.status is ParentStructureStatus.MISSING_STRUCTURE
    assert result.parent_isomeric_smiles is None


def test_neutralization_audit_belongs_to_this_run(
    extractor: RdkitParentStructure,
) -> None:
    """Every published parent records its dictionary and audit source."""
    result = extractor.extract_parent("CC(=O)O.[Na]", policy=_POLICY)
    assert result.dictionary_version == "1.0.0"
    assert result.audit_source == "fragment-catalog+uncharger"
    payload = result.to_payload()
    assert payload["was_neutralized"] is True
    assert payload["removed_counterions"] == [{"name": "Sodium", "multiplicity": 1}]


def test_only_spectators_do_not_produce_a_parent(
    extractor: RdkitParentStructure,
) -> None:
    """An ambiguous input without an organic candidate stays a mixture."""
    result = extractor.extract_parent("O.O", policy=_POLICY)
    assert result.status is ParentStructureStatus.MIXTURE_PRESERVED
    assert "no_api_candidate_confirmed" in result.warnings
    assert result.parent_isomeric_smiles is None
    assert result.parent_inchi_key is None

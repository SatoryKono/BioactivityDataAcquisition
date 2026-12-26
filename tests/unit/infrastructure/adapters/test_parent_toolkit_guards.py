"""Conservative outcomes when an optional toolkit capability is missing."""

from __future__ import annotations

from dataclasses import replace
from types import ModuleType
from unittest.mock import Mock

import pytest

from bioetl.domain.config.runtime import ParentStructurePolicy
from bioetl.domain.normalization.parent_fragments import ParentFragmentCatalog
from bioetl.domain.normalization.parent_structure_contract import ParentStructureStatus
from bioetl.infrastructure.adapters import (
    _parent_fragment_dictionary as dictionary,
    _parent_fragment_support as fragments,
    _parent_normalization_support as salts,
    _parent_structure_identifiers as identifiers,
    _parent_structure_support as structures,
    parent_fragment_resolution as resolution,
    parent_normalization as normalization,
    parent_structure as extraction,
)

pytestmark = pytest.mark.unit
_POLICY = ParentStructurePolicy(enabled=True)


def test_missing_toolkit_propagates_through_extraction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog = Mock(spec=ParentFragmentCatalog, version="1", entries=())
    extractor = extraction.RdkitParentStructure(catalog)
    unavailable = Mock(side_effect=ImportError("missing toolkit"))
    monkeypatch.setattr(normalization, "_load_rdkit", unavailable)
    result = extractor.extract_parent("CCO", policy=_POLICY)
    assert result.status is ParentStructureStatus.TOOLKIT_UNAVAILABLE
    assert not result.toolkit_available
    monkeypatch.setattr(resolution, "load_fragment_toolkit", unavailable)
    decision = resolution.RdkitParentFragmentResolution(catalog).resolve_fragments(
        "CCO", policy=_POLICY
    )
    assert decision.warnings == ("toolkit_unavailable",)
    assert decision.parent_smiles is None
    monkeypatch.setattr(extraction, "load_structure_kit", unavailable)
    assert extractor.extract_parent("CCO", policy=_POLICY) == result


def test_calculation_failures_do_not_publish_identifiers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog = Mock(spec=ParentFragmentCatalog, version="1", entries=())
    extractor = extraction.RdkitParentStructure(catalog)
    resolver = resolution.RdkitParentFragmentResolution(catalog)
    failed = Mock(side_effect=RuntimeError("engine failure"))
    monkeypatch.setattr(resolver, "_collect_evidence", failed)
    decision = resolver.resolve_fragments("CCO", policy=_POLICY)
    assert decision.warnings == ("toolkit_calculation_error",)
    assert decision.parent_smiles is None
    monkeypatch.setattr(normalization, "_parse", failed)
    assert extractor.extract_parent("CCO", policy=_POLICY).warnings == (
        "toolkit_calculation_error",
    )
    monkeypatch.setattr(extractor, "_extract", failed)
    result = extractor.extract_parent("CCO", policy=_POLICY)
    assert result.status is ParentStructureStatus.INVALID_SMILES
    assert result.warnings == ("toolkit_calculation_error:RuntimeError",)


def test_clean_dictionary_does_not_warn_and_malformed_parent_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog = Mock(spec=ParentFragmentCatalog, version="1", entries=())
    extractor = extraction.RdkitParentStructure(catalog)
    result = extractor.extract_parent("CCO", policy=_POLICY)
    assert result.parent_isomeric_smiles == "CCO"
    assert "dictionary_forms_not_parsable" not in result.warnings
    monkeypatch.setattr(
        extraction,
        "neutralize_candidate",
        Mock(side_effect=structures.RejectedParentStructure("parent_parse_failed")),
    )
    rejected = extractor.extract_parent("CCO", policy=_POLICY)
    assert rejected.status is ParentStructureStatus.INVALID_IDENTIFIER
    assert rejected.warnings == ("parent_parse_failed",)
    assert rejected.parent_inchi_key is None
    assert rejected.dictionary_version == catalog.version


def test_conflicting_dictionary_entries_are_not_verified() -> None:
    first = Mock(entry_id="first")
    other = Mock(entry_id="other")
    assert dictionary._merge_entry(first, other) is None


def test_toolkit_capability_checks_do_not_populate_caches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    missing = Mock(return_value=ModuleType("empty"))
    monkeypatch.setattr(fragments, "import_module", missing)
    with pytest.raises(ImportError, match="chemistry module"):
        fragments.load_fragment_toolkit.__wrapped__()
    for module, loader, reason in (
        (normalization, normalization._load_rdkit, "standardization guards"),
        (structures, structures.load_structure_kit, "uncharger"),
    ):
        monkeypatch.setattr(module, "import_module", missing)
        with pytest.raises(ImportError, match="version"):
            loader.__wrapped__()
        partial = Mock(rdkitVersion="1", Normalizer=None, Uncharger=None)
        monkeypatch.setattr(module, "import_module", Mock(return_value=partial))
        with pytest.raises(ImportError, match=reason):
            loader.__wrapped__()


def test_optional_inchi_and_stereo_group_api_can_be_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kit = structures.load_structure_kit()
    modules = Mock(
        side_effect=[
            Mock(rdkitVersion=kit.version),
            kit.chem,
            kit.standardize,
            ImportError(),
        ]
    )
    monkeypatch.setattr(structures, "import_module", modules)
    without_inchi = structures.load_structure_kit.__wrapped__()
    mol = kit.chem.MolFromSmiles("CC")
    assert identifiers.inchi_identifiers(without_inchi, mol) == (
        None,
        None,
        ("inchi_unavailable",),
    )
    legacy = Mock(spec=[])
    writer = Mock(MolToSmiles=Mock(return_value="CC"))
    assert identifiers.stereo_group_count(legacy) == 0
    assert (
        fragments.canonical_smiles(fragments.FragmentToolkit(writer, "1"), legacy)
        == "CC"
    )
    writer.MolToSmiles.assert_called_once_with(
        legacy, canonical=True, isomericSmiles=True
    )


@pytest.mark.parametrize("failure", [None, RuntimeError("unavailable")])
def test_inchi_failure_preserves_only_completed_steps(
    failure: RuntimeError | None,
) -> None:
    kit = structures.load_structure_kit()
    mol = kit.chem.MolFromSmiles("CC")
    failed = Mock(side_effect=failure, return_value="")
    api = Mock(MolToInchi=failed)
    attempt = replace(kit, inchi=api)
    assert identifiers.inchi_identifiers(attempt, mol) == (
        None,
        None,
        ("inchi_generation_failed",),
    )
    api.InchiToInchiKey.assert_not_called()
    api.MolToInchi = Mock(return_value="InChI=1S/C2H6/c1-2/h1-2H3")
    api.InchiToInchiKey = failed
    assert identifiers.inchi_identifiers(attempt, mol) == (
        api.MolToInchi.return_value,
        None,
        ("inchikey_generation_failed",),
    )


@pytest.mark.parametrize(
    ("smiles", "basic", "acidic"),
    [
        ("CN", True, False),
        ("c1cc[nH]c1", False, False),
        ("CC#N", False, False),
        ("CC(=O)N", False, False),
        ("CS(=O)(=O)N", False, False),
        ("CS(=O)(=O)O", False, True),
        ("OO", False, False),
    ],
)
def test_site_guards(smiles: str, basic: bool, acidic: bool) -> None:
    molecule = fragments.load_fragment_toolkit().chem.MolFromSmiles(smiles)
    assert fragments.cation_capable(molecule) is basic
    assert fragments.anion_capable(molecule) is acidic


def test_four_coordinate_nitrogen_is_not_an_additional_basic_site() -> None:
    atom = Mock()
    atom.GetAtomicNum.return_value = 7
    atom.GetFormalCharge.return_value = 0
    atom.GetDegree.return_value = 4
    assert not fragments.cation_capable(Mock(GetAtoms=Mock(return_value=[atom])))


def test_reject_loss_of_enhanced_or_specified_stereo() -> None:
    kit = normalization._load_rdkit()
    chiral = kit.chem.MolFromSmiles("F[C@H](Cl)Br")
    unspecified = kit.chem.MolFromSmiles("FC(Cl)Br")
    with pytest.raises(
        normalization.RejectedNormalization, match="stereo_lost_during_normalization"
    ):
        normalization._require_stereo_preserved(kit, chiral, unspecified)
    with pytest.raises(
        normalization.RejectedNormalization,
        match="enhanced_stereochemistry_unsupported",
    ):
        normalization._canonical_with_stereo_groups(
            replace(kit, chem=ModuleType("legacy")), chiral
        )


def test_preserve_salts_without_organic_component_and_coordinated_metals() -> None:
    kit = normalization._load_rdkit()
    inorganic = kit.chem.MolFromSmiles("[Na+].[Cl-]")
    assert normalization._disconnect_confirmed_salt(kit, inorganic) == (
        inorganic,
        ("no_organic_counterion",),
        False,
    )
    assert not salts.metal_separated(kit, kit.chem.MolFromSmiles("C[Na]"))
    metal = kit.chem.MolFromSmiles("O[Mg]O").GetAtomWithIdx(1)
    assert salts.protection_reasons(metal) == ("coordination_complex_protected",)


def test_normalization_rejects_silent_component_loss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kit = normalization._load_rdkit()
    monkeypatch.setattr(
        normalization,
        "_disconnect_confirmed_salt",
        Mock(return_value=(kit.chem.MolFromSmiles("CC"), (), False)),
    )
    result = normalization.RdkitParentNormalization().normalize("CC.O", policy=_POLICY)
    assert result.warnings == ("component_removed",)
    assert result.normalized_smiles is None


@pytest.mark.parametrize(
    ("original", "changed", "warning"),
    [
        ("F[C@H](Cl)Br", "FC(Cl)Br", "stereo_lost_during_neutralization"),
        ("C[N+](C)(C)C", "CN(C)C", "permanent_charge_protected"),
    ],
)
def test_unsafe_neutralization_retains_original(
    original: str, changed: str, warning: str
) -> None:
    kit = structures.load_structure_kit()
    engine = Mock()
    engine.Uncharger.return_value.uncharge.return_value = kit.chem.MolFromSmiles(
        changed
    )
    result = structures.neutralize_candidate(replace(kit, standardize=engine), original)
    assert result.warnings == (warning,)
    assert not result.was_neutralized
    assert result.isomeric_smiles == kit.chem.MolToSmiles(
        kit.chem.MolFromSmiles(original)
    )


def test_round_trip_failure_rejects_new_identifier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kit = structures.load_structure_kit()
    assert not structures._round_trip_preserved(kit, "", specified=0, groups=0)
    assert not structures._round_trip_preserved(kit, "CC", specified=0, groups=1)
    monkeypatch.setattr(structures, "_round_trip_preserved", Mock(return_value=False))
    result = structures.neutralize_candidate(kit, "CC")
    assert result.warnings == ("stereo_lost_during_neutralization",)
    assert not result.was_neutralized

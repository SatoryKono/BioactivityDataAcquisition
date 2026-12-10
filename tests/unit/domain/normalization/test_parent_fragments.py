"""Pure exact-form lookup and fail-closed domain invariants."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, replace

import pytest

from bioetl.domain.normalization.parent_fragments import (
    FragmentCategory,
    FragmentEntry,
    FragmentForm,
    FragmentRole,
    FragmentSource,
    ParentFragmentCatalog,
    RemovalPolicy,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def entry() -> FragmentEntry:
    return FragmentEntry(
        entry_id="water",
        name="Water",
        version="1.0.0",
        category=FragmentCategory.WATER,
        role=FragmentRole.WATER,
        forms=(
            FragmentForm("O", 0, "Explicit test form"),
            FragmentForm("[OH2]", 0, "Explicit test alias"),
        ),
        provenance=(FragmentSource("https://example.org/reference", "v1", "water"),),
        removal_policy=RemovalPolicy.REQUIRES_ROLE_PROOF,
        removal_conditions=("Proven spectator role and separate authorization",),
        rationale="Classification alone does not prove a spectator role",
        warnings=(),
    )


def test_explicit_aliases_share_identity_without_rewriting(
    entry: FragmentEntry,
) -> None:
    catalog = ParentFragmentCatalog("1.0.0", "a" * 64, (entry,))
    for smiles in ("O", "[OH2]"):
        result = catalog.classify(smiles)
        assert result.entry is entry
        assert result.input_smiles == smiles
        assert result.dictionary_sha256 == "a" * 64
        assert result.dictionary_version == "1.0.0"
        assert result.action == "retain" and result.warnings == ()


@pytest.mark.parametrize("smiles", ["OO", "[OH-]", "[18OH2]", "O.O", " O"])
def test_no_implicit_form_expansion(entry: FragmentEntry, smiles: str) -> None:
    result = ParentFragmentCatalog("1.0.0", "a" * 64, (entry,)).classify(smiles)
    assert result.entry is None and result.input_smiles == smiles
    assert result.action == "retain"


@pytest.mark.parametrize("conflict", ["id", "category", "form", "version"])
def test_ambiguous_catalog_rejected(entry: FragmentEntry, conflict: str) -> None:
    if conflict == "id":
        second = replace(entry, forms=(FragmentForm("CO", 0, "test"),))
    elif conflict == "category":
        second = replace(entry, entry_id="solvent", category=FragmentCategory.SOLVENTS)
    elif conflict == "form":
        second = replace(entry, entry_id="other")
    else:
        second = replace(entry, entry_id="new", version="2.0.0")
    with pytest.raises(ValueError, match="Conflicting"):
        ParentFragmentCatalog("1.0.0", "a" * 64, (entry, second))


def test_duplicate_forms_within_entry_rejected(entry: FragmentEntry) -> None:
    with pytest.raises(ValueError, match="duplicate allowed form"):
        ParentFragmentCatalog(
            "1.0.0", "a" * 64, (replace(entry, forms=entry.forms * 2),)
        )


def test_domain_values_are_immutable(entry: FragmentEntry) -> None:
    catalog = ParentFragmentCatalog("1.0.0", "a" * 64, (entry,))
    with pytest.raises(FrozenInstanceError):
        entry.rationale = "changed"
    with pytest.raises(FrozenInstanceError):
        catalog.classify("O").input_smiles = "changed"

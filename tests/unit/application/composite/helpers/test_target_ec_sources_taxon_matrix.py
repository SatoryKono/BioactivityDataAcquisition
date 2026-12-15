"""14014: compact decision matrix for component and taxon rules.

Covers SINGLE PROTEIN, primary component, ID/accession binding,
and taxon equivalence (9606 vs 9606.0, missing, conflict).
"""

from __future__ import annotations

import pytest

from bioetl.application.composite.helpers.target_ec_sources import (
    _matching_taxon,
    _normalize_taxon,
    bound_ec_sources,
    retain_target_ec_scope,
)
from bioetl.domain.normalization.target_effective_subclass_scope import (
    transporter_subgroup,
)


pytestmark = [pytest.mark.unit, pytest.mark.no_api]


@pytest.mark.parametrize(
    ("target", "protein", "expected"),
    [
        (9606, 9606, True),
        (9606, 9606.0, True),
        (9606.0, 9606, True),
        ("9606", "9606.0", True),
        ("9606.0", "9606", True),
        (" 9606 ", 9606.0, True),
        (9606, None, True),  # unknown protein taxon passes
        (None, 9606, False),  # missing target with known protein taxon fails
        (None, None, True),
        (9606, 9607, False),  # truly different taxon
        ("9606", "9607.0", False),
        (9606, float("nan"), True),  # NaN protein taxon treated as unknown
        (float("nan"), 9606, False),  # NaN target is missing
        ("nan", 9606, False),
        (9606, "nan", True),
        ("", 9606, False),
        (9606, "", True),
    ],
)
def test_normalize_and_match_taxon(
    target: object, protein: object, expected: bool
) -> None:
    """14014: equivalent integral taxons match, true mismatch and NaN are handled."""
    assert _matching_taxon(target, protein) is expected


def test_normalize_taxon_canonical() -> None:
    assert _normalize_taxon(9606) == "9606"
    assert _normalize_taxon(9606.0) == "9606"
    assert _normalize_taxon("9606.0") == "9606"
    assert _normalize_taxon("0009606.0") == "9606"
    assert _normalize_taxon(" 9606 ") == "9606"
    assert _normalize_taxon(None) is None
    assert _normalize_taxon(float("nan")) is None
    assert _normalize_taxon("nan") is None
    assert _normalize_taxon("") is None


def _row(
    target_type: str = "SINGLE PROTEIN",
    taxonomy_id: object = 9606,
    protein_taxon: object = 9606,
    accession: str = "P12345",
    linked: str = "P12345",
    target_id: str = "CHEMBL1",
) -> dict[str, object]:
    return {
        "target_type": target_type,
        "taxonomy_id": taxonomy_id,
        "chembl.target.target_type": target_type,
        "chembl.target.taxonomy_id": taxonomy_id,
        "uniprot.protein.taxonomy_id": protein_taxon,
        "uniprot.protein.accession": accession,
        "uniprot.idmapping.uniprot_accession": linked,
        "chembl.target.target_ec_numbers": "1.1.1.1",
        "target_ec_numbers": "1.1.1.1",
        "uniprot.protein.protein_ec_numbers": "1.1.1.1",
        "chembl.target.primary_component_id": 1,
        "primary_component_id": 1,
    }


def test_bound_ec_sources_single_protein_matching_taxon() -> None:
    row = _row(
        target_type="SINGLE PROTEIN",
        taxonomy_id=9606,
        protein_taxon=9606.0,
        accession="P12345",
        linked="P12345",
    )
    sources = bound_ec_sources(row, {}, "CHEMBL1", "P12345")
    assert sources["chembl"]["bound"] is True
    assert sources["uniprot"]["bound"] is True


def test_bound_ec_sources_taxon_mismatch_unbinds_uniprot() -> None:
    row = _row(
        taxonomy_id=9606, protein_taxon=9607, accession="P12345", linked="P12345"
    )
    sources = bound_ec_sources(row, {}, "CHEMBL1", "P12345")
    assert sources["uniprot"]["bound"] is False  # taxon mismatch
    assert sources["chembl"]["bound"] is True


def test_bound_ec_sources_9606_string_float_equivalence() -> None:
    row = _row(taxonomy_id="9606", protein_taxon=9606.0)
    sources = bound_ec_sources(row, {}, "CHEMBL1", "P12345")
    assert sources["uniprot"]["bound"] is True
    row2 = _row(taxonomy_id=9606.0, protein_taxon="9606")
    sources2 = bound_ec_sources(row2, {}, "CHEMBL1", "P12345")
    assert sources2["uniprot"]["bound"] is True


def test_bound_ec_sources_missing_target_taxon_rejects_known_protein_taxon() -> None:
    row = _row(taxonomy_id=None, protein_taxon=9606)
    sources = bound_ec_sources(row, {}, "CHEMBL1", "P12345")
    assert sources["uniprot"]["bound"] is False


def test_bound_ec_sources_unknown_protein_taxon_passes() -> None:
    row = _row(taxonomy_id=9606, protein_taxon=None)
    sources = bound_ec_sources(row, {}, "CHEMBL1", "P12345")
    assert sources["uniprot"]["bound"] is True
    row2 = _row(taxonomy_id=9606, protein_taxon=float("nan"))
    sources2 = bound_ec_sources(row2, {}, "CHEMBL1", "P12345")
    assert sources2["uniprot"]["bound"] is True


def test_bound_ec_sources_id_accession_mismatch_unbinds() -> None:
    row = _row(accession="P12345", linked="P99999")
    sources = bound_ec_sources(row, {}, "CHEMBL1", "P12345")
    assert sources["uniprot"]["bound"] is False
    row2 = _row(accession="P12345", linked="P12345", target_id="CHEMBL1")
    # linked == accession == target accession, should bind
    sources2 = bound_ec_sources(row2, {}, "CHEMBL1", "P12345")
    assert sources2["uniprot"]["bound"] is True


def test_bound_ec_sources_non_single_protein_unbinds_both() -> None:
    row = _row(target_type="PROTEIN FAMILY")
    sources = bound_ec_sources(row, {}, "CHEMBL1", "P12345")
    assert sources["chembl"]["bound"] is False
    assert sources["uniprot"]["bound"] is False


def test_bound_ec_sources_preserves_explicit_primary_component_id() -> None:
    row = _row(target_type="SINGLE PROTEIN", taxonomy_id=9606, protein_taxon=9606)
    row["chembl.target.primary_component_id"] = 123
    row["primary_component_id"] = 123
    sources = bound_ec_sources(row, {}, "CHEMBL1", "P12345")
    assert sources["uniprot"]["bound"] is True
    assert sources["uniprot"]["primary_component_id"] == 123


def test_ec_token_passes_with_valid_taxon_binding() -> None:
    # EC tokens are independent of taxon, but bound flag gates downstream EC reconciliation
    row = _row(taxonomy_id=9606, protein_taxon=9606.0)
    sources = bound_ec_sources(row, {}, "CHEMBL1", "P12345")
    assert sources["uniprot"]["raw"] == "1.1.1.1"
    assert sources["uniprot"]["bound"] is True


def test_review_scope_preserves_only_the_agreed_provider_revision() -> None:
    row = {
        "chembl.target.chembl_release": "CHEMBL_35",
        "chembl_release": "CHEMBL_36",
        "uniprot.protein.entry_version": 7,
        "uniprot.protein.uniprot_entry_version": "7",
    }
    business = {}
    retain_target_ec_scope(row, business, ("enzyme_subclass_projection_version",), None)
    assert business == {
        "chembl_release": "conflicting_revisions",
        "uniprot_entry_version": "7",
    }


def test_transporter_subgroup_nan_and_empty_are_none() -> None:
    # 14014 F-04: NaN from pipeline must not crash and must be treated as missing
    assert transporter_subgroup(float("nan"), "SLC") is None
    assert transporter_subgroup("nan", "SLC") is None
    assert transporter_subgroup(None, "SLC") is None
    assert transporter_subgroup("", "SLC") is None
    assert transporter_subgroup("[]", "SLC") is None
    # valid case still works
    assert transporter_subgroup('[{"family_id": "181"}]', "SLC") == "SLC9"
    assert transporter_subgroup('[{"family_id": "152"}]', "ABC") == "ABCB"


def test_transporter_subgroup_rejects_non_list_json() -> None:
    assert transporter_subgroup('"nan"', "SLC") is None
    assert transporter_subgroup("123", "SLC") is None
    assert transporter_subgroup('{"family_id": "181"}', "SLC") is None

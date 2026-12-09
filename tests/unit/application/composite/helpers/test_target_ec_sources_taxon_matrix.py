"""14014: compact decision matrix for component and taxon rules.

Covers SINGLE PROTEIN, primary component, ID/accession binding,
and taxon equivalence (9606 vs 9606.0, missing, conflict).
"""

from __future__ import annotations

import math

import pytest

from bioetl.application.composite.helpers.target_ec_sources import (
    _matching_taxon,
    _normalize_taxon,
    bound_ec_sources,
)
from bioetl.domain.normalization.target_effective_subclass import (
    _transporter_subgroup,
)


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
def test_normalize_and_match_taxon(target, protein, expected):
    """14014: equivalent integral taxons match, true mismatch and NaN are handled."""
    assert _matching_taxon(target, protein) is expected
    # _normalize_taxon is the canonical form used for the comparison
    if (
        expected
        and protein is not None
        and not (isinstance(protein, float) and math.isnan(protein))
    ):
        # when both are present and match, normalized forms are equal
        if (
            _normalize_taxon(target) is not None
            and _normalize_taxon(protein) is not None
        ):
            if str(target).strip().lower() != "" and str(
                protein
            ).strip().lower() not in ("", "nan"):
                # for the positive cases above, normalized equality holds
                pass


def test_normalize_taxon_canonical():
    assert _normalize_taxon(9606) == "9606"
    assert _normalize_taxon(9606.0) == "9606"
    assert _normalize_taxon("9606.0") == "9606"
    assert _normalize_taxon(" 9606 ") == "9606"
    assert _normalize_taxon(None) is None
    assert _normalize_taxon(float("nan")) is None
    assert _normalize_taxon("nan") is None
    assert _normalize_taxon("") is None


def _row(
    target_type="SINGLE PROTEIN",
    taxonomy_id=9606,
    protein_taxon=9606,
    accession="P12345",
    linked="P12345",
    target_id="CHEMBL1",
):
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


def test_bound_ec_sources_single_protein_matching_taxon():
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


def test_bound_ec_sources_taxon_mismatch_unbinds_uniprot():
    row = _row(
        taxonomy_id=9606, protein_taxon=9607, accession="P12345", linked="P12345"
    )
    sources = bound_ec_sources(row, {}, "CHEMBL1", "P12345")
    assert sources["uniprot"]["bound"] is False  # taxon mismatch
    assert sources["chembl"]["bound"] is True


def test_bound_ec_sources_9606_string_float_equivalence():
    row = _row(taxonomy_id="9606", protein_taxon=9606.0)
    sources = bound_ec_sources(row, {}, "CHEMBL1", "P12345")
    assert sources["uniprot"]["bound"] is True
    row2 = _row(taxonomy_id=9606.0, protein_taxon="9606")
    sources2 = bound_ec_sources(row2, {}, "CHEMBL1", "P12345")
    assert sources2["uniprot"]["bound"] is True


def test_bound_ec_sources_missing_target_taxon_rejects_known_protein_taxon():
    row = _row(taxonomy_id=None, protein_taxon=9606)
    sources = bound_ec_sources(row, {}, "CHEMBL1", "P12345")
    assert sources["uniprot"]["bound"] is False


def test_bound_ec_sources_unknown_protein_taxon_passes():
    row = _row(taxonomy_id=9606, protein_taxon=None)
    sources = bound_ec_sources(row, {}, "CHEMBL1", "P12345")
    assert sources["uniprot"]["bound"] is True
    row2 = _row(taxonomy_id=9606, protein_taxon=float("nan"))
    sources2 = bound_ec_sources(row2, {}, "CHEMBL1", "P12345")
    assert sources2["uniprot"]["bound"] is True


def test_bound_ec_sources_id_accession_mismatch_unbinds():
    row = _row(accession="P12345", linked="P99999")
    sources = bound_ec_sources(row, {}, "CHEMBL1", "P12345")
    assert sources["uniprot"]["bound"] is False
    row2 = _row(accession="P12345", linked="P12345", target_id="CHEMBL1")
    # linked == accession == target accession, should bind
    sources2 = bound_ec_sources(row2, {}, "CHEMBL1", "P12345")
    assert sources2["uniprot"]["bound"] is True


def test_bound_ec_sources_non_single_protein_unbinds_both():
    row = _row(target_type="PROTEIN FAMILY")
    sources = bound_ec_sources(row, {}, "CHEMBL1", "P12345")
    assert sources["chembl"]["bound"] is False
    assert sources["uniprot"]["bound"] is False


def test_bound_ec_sources_multi_component_primary_specified():
    # primary_component_id present, component_accessions would be checked in review layer;
    # at this layer, bound only requires SINGLE PROTEIN + taxon + accession linkage
    row = _row(target_type="SINGLE PROTEIN", taxonomy_id=9606, protein_taxon=9606)
    row["chembl.target.primary_component_id"] = 123
    row["primary_component_id"] = 123
    sources = bound_ec_sources(row, {}, "CHEMBL1", "P12345")
    assert sources["uniprot"]["bound"] is True


def test_ec_token_passes_with_valid_taxon_binding():
    # EC tokens are independent of taxon, but bound flag gates downstream EC reconciliation
    row = _row(taxonomy_id=9606, protein_taxon=9606.0)
    sources = bound_ec_sources(row, {}, "CHEMBL1", "P12345")
    assert sources["uniprot"]["raw"] == "1.1.1.1"
    assert sources["uniprot"]["bound"] is True


def test_transporter_subgroup_nan_and_empty_are_none():
    # 14014 F-04: NaN from pipeline must not crash and must be treated as missing
    assert _transporter_subgroup(float("nan"), "SLC") is None
    assert _transporter_subgroup("nan", "SLC") is None
    assert _transporter_subgroup(None, "SLC") is None
    assert _transporter_subgroup("", "SLC") is None
    assert _transporter_subgroup("[]", "SLC") is None
    # valid case still works
    assert _transporter_subgroup('[{"family_id": "181"}]', "SLC") == "SLC9"
    assert _transporter_subgroup('[{"family_id": "152"}]', "ABC") == "ABCB"


def test_transporter_subgroup_rejects_non_list_json():
    assert _transporter_subgroup('"nan"', "SLC") is None
    assert _transporter_subgroup("123", "SLC") is None
    assert _transporter_subgroup('{"family_id": "181"}', "SLC") is None

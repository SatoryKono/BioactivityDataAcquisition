"""RF-108. Minimal source fields from the nine ambiguous Silver components."""

from __future__ import annotations

import json
from dataclasses import replace
from hashlib import sha256

import pytest

from bioetl.domain.normalization.json import serialize_json_canonical as canonical
from bioetl.infrastructure.adapters.iuphar.ec_projection import (
    ec_projection,
    enzyme_subclass_projection,
    prepare_ec_input,
)
from bioetl.infrastructure.adapters.iuphar.ec_source_replay import (
    ChemblECReference,
    _matches_source_projection,
    matches_historical_005,
    valid_bound_chembl_ec,
)

pytestmark = pytest.mark.unit
_CASES = (
    (
        "CHEMBL1641338",
        573,
        5263,
        "Q48435",
        "Beta-lactamase",
        "3.5.2.6",
        ("bla", "LAT-2"),
    ),
    (
        "CHEMBL2065",
        562,
        405,
        "P62593",
        "Beta-lactamase TEM",
        "3.5.2.6",
        ("bla", "blaT-3", "blaT-4", "blaT-5", "blaT-6"),
    ),
    (
        "CHEMBL3879864",
        9606,
        17172,
        "Q9Y6F8",
        "Testis-specific chromodomain protein Y 1",
        "2.3.1.48",
        ("CDY1", "CDY1B"),
    ),
    (
        "CHEMBL3885665",
        562,
        8759,
        "Q53TY8",
        "Beta-lactamase",
        "3.5.2.6",
        ("bla", "CMY-2"),
    ),
    (
        "CHEMBL4008",
        10335,
        2327,
        "Q6QCL9",
        "Deoxypyrimidine kinase",
        "2.7.1.21",
        ("36", "ORF"),
    ),
    (
        "CHEMBL4295568",
        158879,
        17989,
        "P0A0H2",
        "rRNA adenine N-6-methyltransferase",
        "2.1.1.184",
        ("ermA1", "ermA2", "ermA3", "ermA4", "ermA5"),
    ),
    (
        "CHEMBL4523281",
        9606,
        18784,
        "Q0WX57",
        "Ubiquitin carboxyl-terminal hydrolase 17-like protein 24",
        "3.4.19.12",
        (
            "USP17L24",
            "USP17L25",
            "USP17L26",
            "USP17L27",
            "USP17L28",
            "USP17L29",
            "USP17L30",
        ),
    ),
    ("CHEMBL5012", 571, 3324, "Q8RT60", "Beta-lactamase", "3.5.2.6", ("bla", "OXY")),
    (
        "CHEMBL6066961",
        9606,
        23826,
        "P12532",
        "Creatine kinase U-type, mitochondrial",
        "2.7.3.2",
        ("CKMT1A", "CKMT1B"),
    ),
)


def _component(case, *, codes=None):
    target, taxon, number, accession, form, code, genes = case
    entries = [{"syn_type": "GENE_SYMBOL", "component_synonym": gene} for gene in genes]
    entries.extend(
        {"syn_type": "EC_NUMBER", "component_synonym": token}
        for token in ([code] if codes is None else codes)
    )
    return {
        "component_type": "PROTEIN",
        "relationship": "SINGLE PROTEIN",
        "component_id": number,
        "accession": accession,
        "component_description": form,
        "target_component_synonyms": entries,
    }


def _fixture(case, *, codes=None, historical=False):
    target, taxon, number, accession, form, code, _genes = case
    component = _component(case, codes=codes)
    base = {
        "target_type": "SINGLE PROTEIN",
        "pref_name": form,
        "species_group_flag": False,
        "target_components": [component],
    }
    document = canonical({**base, "target_chembl_id": target, "tax_id": taxon}).encode()
    ref = ChemblECReference("37", target, sha256(document).hexdigest())
    data = {
        **base,
        "target_id": target,
        "taxonomy_id": taxon,
        "component_accessions": [accession],
        "primary_component_id": number,
        "component_descriptions": [form],
        "target_ec_numbers": code if codes is None else "|".join(codes),
        "content_hash": None if historical else ref.document_sha256,
    }
    raw = prepare_ec_input(data, joined=False, component_identity_only=True)
    projection = ec_projection(
        raw, allow_preliminary=True, component_identity_only=True
    )
    return data, projection, document, ref


def _base(data):
    return canonical(
        {
            "target_id": data["target_id"],
            "taxon": str(data["taxonomy_id"]),
            "entity": data["target_type"],
            "component_id": None,
            "accession": None,
        }
    )


@pytest.mark.parametrize("case", _CASES, ids=[case[0] for case in _CASES])
def test_recover_only_independent_component_identity(case):
    data, projection, document, ref = _fixture(case)
    assert valid_bound_chembl_ec(
        {**data, **projection}, document=document, reference=ref
    )
    annotated = prepare_ec_input(data, joined=False)
    assert annotated["ec_component_reason"] == "ambiguous_component_gene_symbol"
    fields = {**projection, "target_subclass_evidence": _base(data)}
    before = enzyme_subclass_projection(data, "Enzyme", fields)
    after = enzyme_subclass_projection(data, "Enzyme", fields, verify_ec_identity=True)
    assert before["target_working_subclass"] == after["target_working_subclass"]
    original = json.loads(before["target_subclass_evidence"])
    assert original["component_id"] is original["accession"] is None
    assert json.loads(after["target_subclass_evidence"]) == {
        **original,
        "component_id": str(case[2]),
        "accession": case[3],
    }
    assert json.loads(projection["ec_evidence"])["component_form"] == case[4]


@pytest.mark.parametrize(
    "field", ["target_id", "taxon", "entity", "component_id", "accession"]
)
def test_reject_wrong_catalytic_owner(field):
    data, projection, _, _ = _fixture(_CASES[0])
    ec = json.loads(projection["ec_evidence"])
    ec[field] = "wrong"
    fields = {
        **projection,
        "target_subclass_evidence": _base(data),
        "ec_evidence": canonical(ec),
    }
    with pytest.raises(ValueError, match="scope mismatch"):
        enzyme_subclass_projection(data, "Enzyme", fields, verify_ec_identity=True)


def test_no_new_assignment_from_ambiguous_gene():
    data, projection, _, _ = _fixture(_CASES[0], codes=[])
    assert projection["ec_assignment_status"] == "unassigned"
    fields = {**projection, "target_subclass_evidence": _base(data)}
    assert (
        enzyme_subclass_projection(data, "Enzyme", fields, verify_ec_identity=True)
        == {}
    )


@pytest.mark.parametrize("historical", [True, False])
def test_contract_mode_is_external_to_observation(historical):
    data, projection, doc, ref = _fixture(_CASES[0], historical=historical)
    row = {**data, **projection}
    assert matches_historical_005(row, document=doc, reference=ref) is historical
    assert valid_bound_chembl_ec(row, document=doc, reference=ref) is not historical
    assert not _matches_source_projection({}, projection)
    assert not _matches_source_projection(row, {})
    assert not valid_bound_chembl_ec(data, document=doc, reference=ref)
    assert not valid_bound_chembl_ec(row, document=doc + b" ", reference=ref)
    assert not valid_bound_chembl_ec(row, document=b"", reference=ref)
    for mutation in (
        {"release": "38"},
        {"target_id": "CHEMBL204"},
        {"document_sha256": "a" * 64},
    ):
        assert not valid_bound_chembl_ec(
            row, document=doc, reference=replace(ref, **mutation)
        )


@pytest.mark.parametrize(
    "field",
    [
        "target_id",
        "taxonomy_id",
        "component_accessions",
        "primary_component_id",
        "component_descriptions",
        "target_type",
        "uniprot_accession",
    ],
)
def test_reject_alias_conflicts(field):
    data, projection, document, ref = _fixture(_CASES[0])
    row = {**data, **projection}
    for prefix in ("", "chembl.target.") if field != "uniprot_accession" else ("",):
        assert not valid_bound_chembl_ec(
            {**row, prefix + field: "wrong"},
            document=document,
            reference=ref,
        )

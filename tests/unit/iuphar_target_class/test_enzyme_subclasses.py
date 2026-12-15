"""Working enzyme subclasses preserve the evidence and scope of one protein form."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bioetl.domain.mapping.protein_class_target_type import (
    derive_protein_class_target_type,
)
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
from bioetl.domain.normalization.target_effective_enzyme_subclass import (
    valid_effective_enzyme_subclasses,
)
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    load_profile,
)
from bioetl.infrastructure.config.protein_class_target_type_loader import (
    ProteinClassTargetTypeMappingLoader,
)

pytestmark = pytest.mark.unit

_PROFILE = Path("configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json")
_PROFILE_SHA256 = "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716"
_UMPS_NAME = "Uridine 5'-monophosphate synthase"
_UMPS_CODES = ("2.4.2.10", "4.1.1.23")


@pytest.fixture(scope="module")
def classify():
    profile = load_profile(_PROFILE, _PROFILE_SHA256, require_acceptance=True)
    standalone = IupharTargetClassificationAdapter(profile, table_contract="3.5.0")
    joined = IupharTargetClassificationAdapter(
        profile, table_contract="3.5.0", joined_ec_sources=True
    )

    def project(row):
        adapter = joined if "target_ec_sources_v1" in row else standalone
        return adapter.classify_record(
            {
                **row,
                "target_components": json.dumps(row["target_components"]),
                "component_accessions": json.dumps(row["component_accessions"]),
            },
            input_row_id=row["target_id"],
            run_id="3b7ed7fc-6377-47c3-b266-8e5e13de3f75",
            run_started_at="2026-12-07T00:00:00+00:00",
        ).projection

    return project


def _protein(target_id, accession, component_id, name, codes):
    component = {
        "component_id": component_id,
        "accession": accession,
        "component_description": name,
        "component_type": "PROTEIN",
        "relationship": "SINGLE PROTEIN",
        "target_component_synonyms": [
            {"syn_type": "EC_NUMBER", "component_synonym": code} for code in codes
        ],
    }
    return {
        "target_id": target_id,
        "pref_name": name,
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9606,
        "organism": "Homo sapiens",
        "primary_component_id": component_id,
        "component_accessions": [accession],
        "target_components": [component],
        "target_ec_numbers": "|".join(codes),
    }


def _umps():
    return _protein("CHEMBL5216", "P11172", 3516, _UMPS_NAME, _UMPS_CODES)


def test_full_umps_form_and_chembl_l1_aggregation_have_separate_evidence(classify):
    result = classify(_umps())
    assert result["iuphar_class"] is None
    assert result["effective_class"] == "Enzyme"
    assert result["target_working_subclass"] == "Multifunctional"
    assert result["ec_top_level_categories"] == "[2,4]"
    subclass = json.loads(result["target_subclass_evidence"])
    assert subclass["reason"] == "same_protein_reviewed_form"
    reviewed = subclass["form_review"]
    assert (
        reviewed["chembl_target"],
        reviewed["component_id"],
        reviewed["accession"],
    ) == ("CHEMBL5216", "3516", "P11172")
    assert (reviewed["length"], reviewed["taxon"]) == (480, "9606")
    assert (
        reviewed["sequence_sha256"]
        == "c303d7e7724c7beedc8089712b3939a89de9ef2ec912b0e488240d9c7393bb88"
    )
    assert (
        reviewed["chembl_target_sha256"]
        == "bb81b902f572679456bd3b3ec5df8e17e594ccb31095d557b5e0c00a37fa4741"
    )
    assert (
        reviewed["chembl_component_sha256"]
        == "acb38202e380178c0f1f3213b3c6cf9e730a02648128b509105a2da82551ceda"
    )
    assert (
        reviewed["chembl_classification_sha256"]
        == "dba76e79e8d29d31b814c22445b0257c571a5fbfad1d6bf53750888f0355daca"
    )
    # ChEMBL_37 component 3516 references only class 1, a level-one "Enzyme".
    class_record = {"protein_class_id": 1, "class_level": 1, "pref_name": "Enzyme"}
    component = {
        "component_id": 3516,
        "protein_classifications": [{"protein_classification_id": 1}],
    }
    assert str(component["component_id"]) == reviewed["component_id"]
    assert component["protein_classifications"] == [
        {"protein_classification_id": reviewed["chembl_classification_id"]}
    ]
    assert reviewed["chembl_classification_id"] == class_record["protein_class_id"]
    mapping = ProteinClassTargetTypeMappingLoader(Path("configs")).load()
    summary = derive_protein_class_target_type(
        [{f"l{class_record['class_level']}": class_record["pref_name"]}], mapping
    )
    assert summary.target_protein_class_type == "enzyme"
    assert summary.counted_top_levels == ("enzyme",)
    assert summary.top_level_count == 1
    assert summary.reason_code == "single_informative_top_level"


@pytest.mark.parametrize(
    "form",
    [
        "Orotate phosphoribosyltransferase domain",
        "Orotidine 5'-phosphate decarboxylase domain",
    ],
)
def test_umps_domain_construct_with_full_length_annotations_abstains(classify, form):
    row = _umps()
    row["target_components"][0]["component_description"] = form
    result = classify(row)
    assert result["ec_top_level_categories"] == "[2,4]"
    assert result["target_working_subclass"] is None
    assert result["target_subclass_status"] == "unassigned"
    assert json.loads(result["ec_evidence"])["component_form"] == form
    assert "form_review" not in json.loads(result["target_subclass_evidence"])


@pytest.mark.parametrize(
    "sequence", ["MASREL", "A" * 480], ids=["fragment", "different_full_length"]
)
def test_explicit_umps_sequence_must_match_the_reviewed_form(classify, sequence):
    row = _umps()
    row["target_components"][0]["sequence"] = sequence
    result = classify(row)
    assert result["target_working_subclass"] != "Multifunctional"
    assert "form_review" not in json.loads(result["target_subclass_evidence"])


@pytest.mark.parametrize(
    ("accession", "component_id"),
    [("P11172-2", 3516), ("P11172", 93516)],
    ids=["unreviewed_isoform", "unreviewed_component"],
)
def test_ec_codes_on_another_umps_form_do_not_inherit_the_review(
    classify, accession, component_id
):
    row = _protein("CHEMBL5216", accession, component_id, _UMPS_NAME, _UMPS_CODES)
    result = classify(row)
    assert result["ec_assignment_status"] == "multiple_groups"
    assert result["ec_top_level_categories"] == "[2,4]"
    assert result["target_working_subclass"] != "Multifunctional"
    assert "form_review" not in json.loads(result["target_subclass_evidence"])


def test_umps_target_list_cannot_supply_a_missing_reaction_for_the_component(classify):
    row = _umps()
    row["target_components"][0]["target_component_synonyms"].pop()
    result = classify(row)
    assert result["ec_assignment_status"] == "single_group"
    assert result["ec_top_level_categories"] == "[2]"
    assert result["target_working_subclass"] != "Multifunctional"
    evidence = json.loads(result["ec_evidence"])
    assert evidence["component_codes"] == ["2.4.2.10"]
    assert evidence["target_ec_numbers_raw"] == "2.4.2.10|4.1.1.23"


def test_group_union_across_two_components_is_ineligible(classify):
    row = _umps()
    primary = row["target_components"][0]
    other_reaction = primary["target_component_synonyms"].pop()
    row["target_components"].append(
        {
            **primary,
            "component_id": 90001,
            "accession": "Q00006",
            "target_component_synonyms": [other_reaction],
        }
    )
    row["component_accessions"].append("Q00006")
    result = classify(row)
    assert result["ec_assignment_status"] == "insufficient_evidence"
    assert result["ec_top_level_categories"] == "[]"
    assert result["target_working_subclass"] != "Multifunctional"
    assert (
        json.loads(result["ec_evidence"])["reason"] == "missing_or_ambiguous_component"
    )


@pytest.mark.parametrize("uniprot_code", ["4.1.1.23", "3.4.21.5"])
def test_disagreeing_scoped_providers_do_not_prove_multifunctionality(
    classify, uniprot_code
):
    row = _umps()
    row["target_ec_sources_v1"] = {
        "uniprot": {
            "provider": "uniprot",
            "column": "protein_ec_numbers",
            "target_id": "CHEMBL5216",
            "taxonomy_id": "9606",
            "accession": "P11172",
            "primary_component_id": "3516",
            "raw": uniprot_code,
            "bound": True,
        }
    }
    result = classify(row)
    assert result["ec_assignment_status"] == "conflicting_sources"
    assert result["ec_top_level_categories"] == "[]"
    assert result["target_working_subclass"] is None
    sources = json.loads(result["ec_evidence"])["sources"]
    assert all(source["component_bound"] for source in sources)
    assert {source["provider"]: source["raw"] for source in sources} == {
        "chembl": list(_UMPS_CODES),
        "uniprot": uniprot_code,
    }


@pytest.mark.parametrize("joined", [False, True])
def test_mixed_bound_enzyme_uses_reconciled_groups_including_seven(classify, joined):
    row = _protein(
        "CHEMBL980016", "Q00006", 9016, "Synthetic enzyme", ("1.1.1.34", "7.1.1.1")
    )
    if joined:
        row["target_ec_sources_v1"] = {}
    result = classify(row)
    assert result["effective_class"] == "Enzyme"
    assert result["ec_assignment_status"] == "multiple_groups"
    assert result["ec_top_level_categories"] == "[1,7]"
    assert result["target_working_subclass"] == "Multifunctional"
    evidence = json.loads(result["target_subclass_evidence"])
    assert evidence["reason"] == "multiple_confirmed_ec_subclasses"
    assert evidence["rule_version"] == "enzyme-ec-subclasses-1.2.0"
    assert "form_review" not in evidence
    assert "form_review_reason" not in evidence


@pytest.mark.parametrize("joined", [False, True])
def test_umps_component_with_another_target_abstains_from_subclass(classify, joined):
    row = _umps()
    row["target_id"] = "CHEMBL980016"
    if joined:
        row["target_ec_sources_v1"] = {}
    result = classify(row)
    assert result["ec_top_level_categories"] == "[2,4]"
    assert result["target_working_subclass"] is None


@pytest.mark.parametrize("joined", [False, True])
def test_mixed_ec_with_invalid_token_does_not_prove_multifunctionality(
    classify, joined
):
    row = _protein(
        "CHEMBL980016",
        "Q00006",
        9016,
        "Synthetic enzyme",
        ("1.1.1.34", "7.1.1.1", "8.4.-.-"),
    )
    if joined:
        row["target_ec_sources_v1"] = {}
    result = classify(row)
    assert result["effective_class"] is None
    assert result["target_working_subclass"] is None


@pytest.mark.parametrize(
    ("codes", "label"),
    [
        (("2.-.1.-", "8.4.-.-"), None),
        (("7.1.1.1", "8.4.-.-"), "Enzyme.Translocase"),
    ],
)
def test_joined_ec_fallback_requires_recognized_categories(classify, codes, label):
    row = _protein("CHEMBL980016", "Q00006", 9016, "Synthetic enzyme", codes)
    row["target_ec_sources_v1"] = {}
    result = classify(row)
    assert result["effective_class"] == label
    assert result["target_working_subclass"] != "Multifunctional"


def test_effective_subclasses_reject_missing_parse_on_unbound_ec_source():
    profile = load_profile(_PROFILE, _PROFILE_SHA256, require_acceptance=True)
    adapter = IupharTargetClassificationAdapter(
        profile, table_contract="3.6.0", joined_ec_sources=True
    )
    row = _protein(
        "CHEMBL980016", "Q00006", 9016, "Synthetic enzyme", ("1.1.1.34", "7.1.1.1")
    )
    inputs = {
        **row,
        "target_components": json.dumps(row["target_components"]),
        "component_accessions": json.dumps(row["component_accessions"]),
        "target_ec_sources_v1": {
            "uniprot": {
                "column": "protein_ec_numbers",
                "raw": "1.1.1.34",
                "accession": "Q00001",
                "target_id": row["target_id"],
                "primary_component_id": row["primary_component_id"],
                "taxonomy_id": row["taxonomy_id"],
                "bound": True,
            }
        },
    }
    projection = adapter.classify_record(
        inputs,
        input_row_id=row["target_id"],
        run_id="3b7ed7fc-6377-47c3-b266-8e5e13de3f75",
        run_started_at="2026-12-07T00:00:00+00:00",
    ).projection
    baseline = {**inputs, **projection}
    assert valid_ec_decision(baseline)
    assert valid_effective_enzyme_subclasses(baseline)

    ec_evidence = json.loads(baseline["ec_evidence"])
    [uniprot] = [
        source for source in ec_evidence["sources"] if source["provider"] == "uniprot"
    ]
    assert uniprot["component_bound"] is False
    assert isinstance(uniprot["parsed"], list)
    uniprot["parsed"] = None
    subclass_evidence = json.loads(baseline["target_subclass_evidence"])
    subclass_evidence["ec_sources"] = ec_evidence["sources"]
    incomplete = {
        **baseline,
        "ec_evidence": serialize_json_canonical(ec_evidence),
        "target_subclass_evidence": serialize_json_canonical(subclass_evidence),
    }
    assert valid_ec_decision(incomplete)
    assert not valid_effective_enzyme_subclasses(incomplete)


def test_two_leaf_codes_in_one_group_have_one_working_subclass(classify):
    row = _protein(
        "CHEMBL205", "P00918", 94, "Carbonic anhydrase 2", ("4.2.1.1", "4.2.1.69")
    )
    result = classify(row)
    assert result["effective_class"] == "Enzyme"
    assert result["ec_assignment_status"] == "single_group"
    assert result["ec_top_level_categories"] == "[4]"
    assert result["target_working_subclass"] == "Lyase"
    assert (
        json.loads(result["target_subclass_evidence"])["reason"] == "confirmed_ec_group"
    )


def test_inactive_form_with_a_reported_ec_abstains_from_catalytic_subclass(classify):
    name = "Catalytically inactive cyclin-dependent kinase 2"
    row = _protein("CHEMBL301", "P24941", 36, name, ("2.7.11.22",))
    result = classify(row)
    assert result["effective_class"] == "Enzyme"
    assert result["ec_assignment_status"] == "conflicting_activity_name"
    assert result["ec_top_level_categories"] == "[]"
    assert result["target_working_subclass"] != "Transferase"
    evidence = json.loads(result["ec_evidence"])
    assert evidence["reported_groups"] == [2]
    assert evidence["sources"][0]["raw"] == ["2.7.11.22"]


def test_translocase_axis_does_not_replace_the_atp1a1_transporter(classify):
    row = _protein(
        "CHEMBL1807",
        "P05023",
        101,
        "Sodium/potassium ATPase subunit alpha-1",
        ("7.2.2.13",),
    )
    result = classify(row)
    assert result["effective_class"] == "Transporter"
    assert result["ec_top_level_categories"] == "[7]"
    assert result["target_subclass_status"] == "local"
    assert json.loads(result["iuphar_subclasses"]) == ["Transporters"]
    assert result["target_working_subclass"] == "P-type ATPases"

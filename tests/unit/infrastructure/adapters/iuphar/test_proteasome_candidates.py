"""Proteasome proposals never grant their own approval."""

import json
from dataclasses import asdict, replace

import pytest

from bioetl.infrastructure.adapters.iuphar.gold_family_approvals import (
    parse_approved_gold_families,
)
from iuphar_target_class.gold_family_policy import (
    GoldFamilyApproval,
    decide_gold_family,
    gold_family_input_sha256,
)
from iuphar_target_class.identifier_roles import GOLD_FAMILY_POLICY_VERSION
from iuphar_target_class.primary_component import GoTerm, project_primary_component
from iuphar_target_class.proteasome_candidates import proteasome_candidate
from tests.unit.infrastructure.adapters.iuphar.test_gold_family_policy import (
    component,
    row,
)
from tests.unit.infrastructure.adapters.iuphar.test_target_classification import (
    _channel_ec_adapter,
    _classify,
    _profile,
)

pytestmark = pytest.mark.unit

# Separate artificial component and target keys for exercising the approval path.
EXAMPLES = [
    (
        "PSMC2",
        "P35998",
        "26S proteasome regulatory subunit 7",
        "0008540",
        "0016887",
        "Enzyme",
    ),
    (
        "PSMD3",
        "O43242",
        "26S proteasome non-ATPase regulatory subunit 3",
        "0005838",
        "0030234",
        "Other Protein Target",
    ),
    (
        "PSMA2",
        "P25787",
        "Proteasome subunit alpha type-2",
        "0019773",
        "0005515",
        "Other Protein Target",
    ),
]


@pytest.fixture(params=EXAMPLES, ids=[item[0] for item in EXAMPLES])
def case(request):
    gene, accession, name, cc, mf, label = request.param
    comp = component()
    comp["accession"] = accession
    comp["target_component_synonyms"][1]["component_synonym"] = gene
    comp["target_component_xrefs"] = [
        {
            "xref_src_db": "GoFunction",
            "xref_id": "GO:" + mf,
            "xref_name": {
                "0016887": "ATP hydrolysis activity",
                "0030234": "enzyme regulator activity",
                "0005515": "protein binding",
            }[mf],
        },
        {
            "xref_src_db": "GoComponent",
            "xref_id": "GO:" + cc,
            "xref_name": "proteasome subcomplex",
        },
    ]
    r = dict(
        row(),
        pref_name=name,
        component_accessions=json.dumps([accession]),
        target_components=json.dumps(comp),
    )
    f = project_primary_component(r, taxon="9606").features
    rule = f"proteasome_{gene[:4].lower()}_v1"
    approval = GoldFamilyApproval(
        r["target_id"],
        "9606",
        accession,
        "12",
        rule,
        label,
        gold_family_input_sha256(r["target_id"], name, f, ec_numbers=None),
        "synthetic test fixture",
    )
    return r, f, approval


def test_only_exact_bound_approvals_are_effective(case):
    r, f, a = case
    name = r["pref_name"]

    def decide(*approvals, features=f):
        return decide_gold_family(
            r["target_id"],
            name,
            features,
            ec_numbers=None,
            approved=frozenset(approvals),
        )

    assert decide() is None
    for changed in (
        replace(a, input_sha256="a" * 64),
        replace(a, target_id="CHEMBL1"),
        replace(a, component_id="1"),
        replace(a, taxon="10090"),
        replace(a, accession="P12345"),
        replace(a, rule_id="GO:RNA"),
    ):
        assert decide(changed) is None
    accepted = decide(a)
    assert accepted.effective_class == a.proposed_class
    assert a.input_sha256 in accepted.evidence
    assert (
        decide(a, features=replace(f, go_terms=tuple(reversed(f.go_terms)))) == accepted
    )
    assert (
        decide(
            a,
            features=replace(
                f,
                go_terms=(
                    *f.go_terms,
                    GoTerm("GO:0000502", "CC", "proteasome complex"),
                ),
            ),
        )
        is None
    )
    conflict = decide(a, replace(a, rule_id="SLC", proposed_class="Transporter"))
    assert conflict.conflict and conflict.effective_class is None
    doc = {"schema_version": 1, "approved": [asdict(a)]}
    assert parse_approved_gold_families(doc) == frozenset([a])
    doc["approved"][0]["proposed_class"] = "Receptor"
    with pytest.raises(ValueError):
        parse_approved_gold_families(doc)


@pytest.mark.parametrize(
    "invalid",
    [
        "receptor-associated protein",
        "receptor-binding protein",
        "receptor-interacting protein",
        "receptor accessory protein",
        "kinase inhibitor",
        "kinase regulatory subunit",
        "kinase-associated protein",
        "kinase-like protein",
        "pseudokinase",
        "catalytically inactive enzyme",
        "transporter-associated protein",
        "channel auxiliary subunit",
        "channel regulator",
        "enzyme activator",
        "enzyme inhibitor",
        "substrate-binding protein",
        "transcriptional regulator",
        "scaffold protein",
    ],
)
def test_mentions_are_not_identities(case, invalid):
    r, f, _ = case
    assert (
        proteasome_candidate(r["pref_name"] + " " + invalid, f, ec_numbers=None) is None
    )


def test_boundary_and_competing_evidence(case):
    r, f, a = case
    name = r["pref_name"]
    hit = proteasome_candidate(name, f, ec_numbers=None)
    assert hit["rule_id"] == a.rule_id
    assert hit == proteasome_candidate("  " + name.upper() + " ", f, ec_numbers=None)
    for ec in ("3.4.19.12", "3.4.-.-", "7.1.1.1"):
        assert proteasome_candidate(name, f, ec_numbers=ec) is None
    for bad in (
        replace(f, accession=f.accession + "-2"),
        replace(f, gene_symbol=None),
        replace(f, taxon="10090"),
        replace(f, gene_symbol="PSMD14"),
        replace(f, go_terms=()),
        replace(f, go_terms=tuple(t for t in f.go_terms if t.aspect != "CC")),
        replace(
            f, go_terms=(*f.go_terms, GoTerm("GO:0008233", "MF", "peptidase activity"))
        ),
    ):
        assert proteasome_candidate(name, bad, ec_numbers=None) is None
    c = json.loads(r["target_components"])
    for bad_row in (
        dict(r, target_type="PROTEIN COMPLEX"),
        dict(r, target_components=[c, c]),
    ):
        assert project_primary_component(bad_row, taxon="9606").features is None


def test_atp_binding_does_not_prove_hydrolysis(case):
    r, f, a = case
    mf = GoTerm("GO:0005524", "MF", "ATP binding")
    only_binding = replace(
        f, go_terms=(*tuple(t for t in f.go_terms if t.aspect == "CC"), mf)
    )
    assert proteasome_candidate(r["pref_name"], only_binding, ec_numbers=None) is None


def test_native_adapter_protects_official_projection_and_evidence(tmp_path, case):
    r, _, a = case
    p = _profile(tmp_path)
    old = _classify(_channel_ec_adapter(p, GOLD_FAMILY_POLICY_VERSION), **r)
    assert old.projection["effective_class"] is None
    snap = replace(p.snapshot.snapshot, gold_family_approvals=frozenset([a]))
    profile = replace(p, snapshot=replace(p.snapshot, snapshot=snap))
    adapter = _channel_ec_adapter(profile, GOLD_FAMILY_POLICY_VERSION)
    result = _classify(adapter, **r)
    assert result.projection == _classify(adapter, **r).projection
    assert (
        result.projection["effective_class"]
        == result.projection["local_class"]
        == a.proposed_class
    )
    assert result.projection["effective_source"] == "local_rule"
    assert result.projection["decision_status"] == "resolved"
    for key, value in old.projection.items():
        if key.startswith("iuphar_"):
            assert result.projection[key] == value
    assert (
        _classify(adapter, **dict(r, target_ec_numbers="3.4.21.1")).projection[
            "effective_source"
        ]
        == "ec_rule"
    )

"""The new policy reads one pinned component and preserves historical decisions."""

import json
from dataclasses import replace
from unittest.mock import Mock

import pytest

from iuphar_target_class.gold_family_policy import (
    GoldFamilyApproval,
    decide_gold_family,
    gold_family_input_sha256,
)
from iuphar_target_class.primary_component import project_primary_component

from bioetl.domain.ports.target_classification import TargetClassificationEvidencePort
from iuphar_target_class.identifier_roles import (
    EXCHANGER_POLICY_VERSION,
    GOLD_FAMILY_POLICY_VERSION,
)
from tests.unit.infrastructure.adapters.iuphar.test_target_classification import (
    _channel_ec_adapter,
    _classify,
    _profile,
)

pytestmark = pytest.mark.unit


def component():
    return {
        "component_id": 12,
        "accession": "Q00001",
        "component_type": "PROTEIN",
        "relationship": "SINGLE PROTEIN",
        "target_component_synonyms": [
            {"syn_type": "GENE_SYMBOL_OTHER", "component_synonym": "NOT_THE_SYMBOL"},
            {"syn_type": "GENE_SYMBOL", "component_synonym": "SLC26A6"},
        ],
        "target_component_xrefs": [
            {
                "xref_src_db": "GoFunction",
                "xref_id": "GO:0005515",
                "xref_name": "protein binding",
            },
            {
                "xref_src_db": "GoComponent",
                "xref_id": "GO:0005634",
                "xref_name": "nucleus",
            },
        ],
    }


def row():
    return {
        "target_id": "CHEMBL999",
        "target_type": "SINGLE PROTEIN",
        "pref_name": "Solute carrier family 26 member 6",
        "taxonomy_id": 9606,
        "organism": "Homo sapiens",
        "primary_component_id": 12.0,
        "component_accessions": '["Q00001"]',
        "target_protein_synonyms": None,
        "target_components": json.dumps(component()),
    }


def get(r):
    return project_primary_component(r, taxon="9606")


def test_source_identity_rejects_ambiguous_components_and_aliases():
    r = row()
    comp = component()
    f = get(r).features
    assert f.gene_symbol == "SLC26A6" and f.taxon_source == "single_protein_target"
    assert [(t.go_id, t.aspect) for t in f.go_terms] == [
        ("GO:0005515", "MF"),
        ("GO:0005634", "CC"),
    ]
    assert get(dict(r, target_components=[comp])).features == f
    assert get(dict(r, target_components=[comp, comp])).features is None
    assert get(dict(r, primary_component_id=99)).features is None
    assert get(dict(r, component_accessions='["Q99999"]')).features is None
    assert get(dict(r, target_components=[dict(comp, tax_id=10090)])).features is None
    assert (
        get(
            dict(
                r,
                target_components=None,
                gene_symbols=["SLC26A6"],
                go_functions=[["GO:0005515", "fake"]],
            )
        ).features
        is None
    )
    assert (
        get(
            dict(
                r,
                target_components=[
                    dict(
                        comp,
                        target_component_synonyms=comp["target_component_synonyms"][:1],
                    )
                ],
            )
        ).features.gene_symbol
        is None
    )
    assert (
        get(
            dict(
                r,
                target_components=[
                    dict(
                        comp,
                        target_component_synonyms=[
                            *comp["target_component_synonyms"],
                            {"syn_type": "GENE_SYMBOL", "component_synonym": "SLC26A7"},
                        ],
                    )
                ],
            )
        ).reason
        == "ambiguous_component_gene_symbol"
    )
    assert (
        get(
            dict(
                r,
                target_components=[
                    dict(
                        comp,
                        target_component_xrefs=[
                            *comp["target_component_xrefs"],
                            {
                                "xref_src_db": "GoComponent",
                                "xref_id": "GO:0005515",
                                "xref_name": "protein binding",
                            },
                        ],
                    )
                ],
            )
        ).reason
        == "conflicting_component_go_term"
    )


def approval(name, f):
    return GoldFamilyApproval(
        "CHEMBL999",
        f.taxon,
        f.accession,
        f.component_id,
        "SLC",
        "Transporters.SLC superfamily of solute carriers",
        gold_family_input_sha256("CHEMBL999", name, f, ec_numbers=None),
        "independent-review/sample-1",
    )


def test_approval_is_bound_to_identity_and_evidence():
    r = row()
    f = get(r).features
    name = r["pref_name"]
    a = approval(name, f)
    assert (
        decide_gold_family(
            r["target_id"], name, f, ec_numbers=None, approved=frozenset()
        )
        is None
    )
    assert (
        decide_gold_family(
            "CHEMBL998", name, f, ec_numbers=None, approved=frozenset([a])
        )
        is None
    )
    assert (
        decide_gold_family(
            "CHEMBL999",
            name,
            replace(f, accession="P00001"),
            ec_numbers=None,
            approved=frozenset([a]),
        )
        is None
    )
    flipped = tuple(replace(t, term=t.term.upper()) for t in reversed(f.go_terms))
    assert (
        gold_family_input_sha256(
            "CHEMBL999", name, replace(f, go_terms=flipped), ec_numbers=None
        )
        == a.input_sha256
    )
    decision = decide_gold_family(
        "CHEMBL999", name, f, ec_numbers=None, approved=frozenset([a])
    )
    assert decision.rule_id == "gold_family:SLC"
    assert a.input_sha256 in decision.evidence


def test_conflicting_approved_classes_require_review():
    r = row()
    f = get(r).features
    name = r["pref_name"]
    a = approval(name, f)
    other = replace(a, proposed_class="Ion Channel")
    d = decide_gold_family(
        "CHEMBL999", name, f, ec_numbers=None, approved=frozenset([a, other])
    )
    assert d.conflict and d.effective_class is None


def test_normal_adapter_preserves_v2_and_emits_local_witness(tmp_path):
    p = _profile(tmp_path)
    r = row()
    f = get(r).features
    a = approval(r["pref_name"], f)
    snapshot = replace(p.snapshot.snapshot, gold_family_approvals=frozenset([a]))
    p = replace(p, snapshot=replace(p.snapshot, snapshot=snapshot))
    old = _classify(_channel_ec_adapter(p, EXCHANGER_POLICY_VERSION), **r)
    new = _classify(_channel_ec_adapter(p, GOLD_FAMILY_POLICY_VERSION), **r)
    assert old.projection["effective_class"] is None
    assert (
        new.projection["effective_class"]
        == new.projection["local_class"]
        == a.proposed_class
    )
    assert new.projection["effective_source"] == "local_rule"
    assert {k: v for k, v in new.projection.items() if k.startswith("iuphar_")} == {
        k: v for k, v in old.projection.items() if k.startswith("iuphar_")
    }
    witnesses = json.loads(
        next(art.payload for art in new.artifacts if art.name == "evidence.json")
    )
    assert any(
        w["source_id"] == "gold_family:SLC" and a.input_sha256 in w["content"]
        for w in witnesses
    )
    no_approval = _classify(
        _channel_ec_adapter(_profile(tmp_path), GOLD_FAMILY_POLICY_VERSION), **r
    )
    assert no_approval.projection["effective_class"] is None
    for version in (GOLD_FAMILY_POLICY_VERSION, EXCHANGER_POLICY_VERSION):
        exchanger = _classify(
            _channel_ec_adapter(p, version), **dict(r, pref_name="Na exchanger")
        )
        assert exchanger.projection["effective_source"] == "keyword_rule"


def test_qualified_local_evidence_resolves_an_unavailable_provider(tmp_path):
    source = dict(row(), taxonomy_id=9823, organism="Sus scrofa")
    features = project_primary_component(source, taxon="9823").features
    decision = approval(source["pref_name"], features)
    profile = _profile(tmp_path)
    snapshot = replace(
        profile.snapshot.snapshot, gold_family_approvals=frozenset([decision])
    )
    profile = replace(profile, snapshot=replace(profile.snapshot, snapshot=snapshot))
    old = _classify(_channel_ec_adapter(profile, EXCHANGER_POLICY_VERSION), **source)
    new = _classify(_channel_ec_adapter(profile, GOLD_FAMILY_POLICY_VERSION), **source)
    assert old.projection["effective_class"] is None
    assert (
        old.projection["iuphar_match_status"]
        == new.projection["iuphar_match_status"]
        == "source_unavailable"
    )
    assert new.projection["effective_class"] == decision.proposed_class
    assert new.projection["effective_source"] == "local_rule"


def test_composite_seed_matches_standalone_and_historical_payloads(tmp_path):
    from bioetl.application.composite.helpers.target_classification_features import (
        project_row,
    )
    from bioetl.application.services.target_runtime.classification import (
        TargetClassificationRunState,
    )

    p = _profile(tmp_path)
    r = row()
    a = approval(r["pref_name"], get(r).features)
    snapshot = replace(p.snapshot.snapshot, gold_family_approvals=frozenset([a]))
    p = replace(p, snapshot=replace(p.snapshot, snapshot=snapshot))
    joined = {f"chembl.target.{k}": v for k, v in r.items()}
    joined["uniprot.protein.target_components"] = json.dumps(
        dict(component(), accession="OTHER")
    )
    for policy in (EXCHANGER_POLICY_VERSION, GOLD_FAMILY_POLICY_VERSION):
        adapter = _channel_ec_adapter(p, policy)
        session = TargetClassificationRunState(
            adapter,
            Mock(spec=TargetClassificationEvidencePort),
            "shadow",
            p.normalization_version,
            p.rules_version,
            p.classification_schema_version,
            policy,
            occurrence_id_factory=lambda: "attempt",
        )
        captured = []
        standalone = _classify(adapter, **r)
        fields = tuple(standalone.projection)

        result = project_row(
            joined,
            source_hashes_index={},
            session=session,
            classification_fields=fields,
            occurrence="test",
            started_at="2026-11-16T00:01:00Z",
            seen=set(),
            capture_input=lambda _, data, out=captured: out.append(dict(data)),
        )

        assert {key: result[key] for key in fields} == standalone.projection
        if policy == EXCHANGER_POLICY_VERSION:
            assert "target_components" not in captured[0]
            assert "primary_component_id" not in captured[0]
        else:
            assert get(captured[0]) == get(r)
            assert result["effective_class"] == a.proposed_class


def test_native_v3_abstains_on_conflicting_symbol_with_trace(tmp_path):
    r = row()
    comp = component()
    comp["target_component_synonyms"].append(
        {"syn_type": "GENE_SYMBOL", "component_synonym": "SLC26A7"}
    )
    r["target_components"] = json.dumps(comp)
    result = _classify(
        _channel_ec_adapter(_profile(tmp_path), GOLD_FAMILY_POLICY_VERSION), **r
    )
    assert result.projection["decision_status"] == "requires_review"
    assert result.projection["effective_class"] is None
    assert result.projection["local_class"] is None
    evidence = json.loads(
        next(item.payload for item in result.artifacts if item.name == "evidence.json")
    )
    assert any(
        item["source_id"] == "gold_family:ambiguous_component_gene_symbol"
        for item in evidence
    )


def test_catalytic_component_requires_a_valid_accession():
    data = row()
    protein = {**component(), "accession": "G6PD_HUMAN"}
    data.update(
        component_accessions='["G6PD_HUMAN"]',
        target_components=json.dumps([protein]),
    )
    result = project_primary_component(data, taxon="9606", include_annotations=False)
    assert result.features is None
    assert result.reason == "invalid_primary_component_accession"


@pytest.mark.parametrize(("taxon", "group"), [("2", False), ("9606", True)])
def test_catalytic_component_rejects_taxonomy_without_an_organism(taxon, group):
    data = {**row(), "taxonomy_id": int(taxon), "species_group_flag": group}
    result = project_primary_component(data, taxon=taxon, include_annotations=False)
    assert result.features is None
    assert result.reason == "target_taxon_not_specific"

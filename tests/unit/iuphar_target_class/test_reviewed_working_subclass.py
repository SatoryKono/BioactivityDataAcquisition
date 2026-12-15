"""RF-005 exact protein decisions in a separate V37 replay profile."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from bioetl.domain.normalization.target_subclass_candidate import matches_candidate
from bioetl.infrastructure.adapters.iuphar import IupharTargetClassificationAdapter
from iuphar_target_class.effective_policy import (
    EFFECTIVE_CLASS_REVIEW_RULES_VERSION,
    WORKING_SUBCLASS_REVIEW_RULES_VERSION,
)
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile

pytestmark = pytest.mark.unit
_TIME = "2026-12-14T06:24:39+00:00"


def _input(target_id, name, accession, component, *, taxon=9913):
    return {
        "target_id": target_id,
        "pref_name": name,
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": taxon,
        "organism": {
            9913: "Bos taurus",
            9606: "Homo sapiens",
            7787: "Tetronarce californica",
        }[taxon],
        "primary_component_id": component,
        "component_accessions": json.dumps([accession]),
        "target_components": json.dumps(
            [
                {
                    "component_id": component,
                    "accession": accession,
                    "component_type": "PROTEIN",
                    "relationship": "SINGLE PROTEIN",
                    "component_description": name,
                }
            ]
        ),
    }


@pytest.fixture(scope="module")
def adapters():
    profile = replace(load_review_profile(), acceptance_sha256=None)
    return {
        rules: IupharTargetClassificationAdapter(
            replace(profile, rules_version=rules), table_contract="3.7.0"
        )
        for rules in (
            EFFECTIVE_CLASS_REVIEW_RULES_VERSION,
            WORKING_SUBCLASS_REVIEW_RULES_VERSION,
        )
    }


def _classify(adapter, row):
    return adapter.classify_record(
        row, input_row_id=row["target_id"], run_id="rf005", run_started_at=_TIME
    )


@pytest.mark.parametrize(
    ("row", "class_name", "subclass", "subgroup"),
    [
        (
            _input("CHEMBL3041", "Mu-type opioid receptor", "P79350", 1368),
            "Receptor",
            "G protein-coupled receptors",
            None,
        ),
        (
            _input(
                "CHEMBL4271", "Synaptic vesicular amine transporter", "Q27963", 2590
            ),
            "Transporter",
            "SLC",
            "SLC18",
        ),
    ],
)
def test_reviewed_working_subclass_preserves_parent_and_official_fields(
    adapters, row, class_name, subclass, subgroup
):
    prior, current = adapters.values()
    before = _classify(prior, row).projection
    result = _classify(current, row)
    after = result.projection

    assert before["target_working_subclass"] is None
    assert after["effective_class"] == before["effective_class"] == class_name
    assert after["target_working_subclass"] == subclass
    assert after["target_subgroup"] == subgroup
    assert after["target_subclass_status"] == "local"
    assert after["effective_subclasses"] == before["effective_subclasses"]
    assert {key: item for key, item in after.items() if key.startswith("iuphar_")} == {
        key: item for key, item in before.items() if key.startswith("iuphar_")
    }
    evidence = json.loads(after["target_subclass_evidence"])
    assert evidence["admission"] == "candidate"
    assert matches_candidate({**row, **after}, after)
    current.verify_candidate_decision(
        TargetClassificationInput(row["target_id"], row), result, "rf005", _TIME
    )


@pytest.mark.parametrize(
    "row",
    [
        _input(
            "CHEMBL3313",
            "Vesicular acetylcholine transporter",
            "P81721",
            1633,
            taxon=7787,
        ),
        _input(
            "CHEMBL4271",
            "Synaptic vesicular amine transporter",
            "Q27963",
            2590,
            taxon=9606,
        ),
        _input("CHEMBL4271", "Synaptic vesicular amine transporter", "Q27963", 2591),
        _input("CHEMBL4271", "Synaptic vesicular amine transporter", "Q05940", 2590),
        _input("CHEMBL8271", "Synaptic vesicular amine transporter", "Q27963", 2590),
    ],
)
def test_unverified_or_out_of_scope_transporters_keep_null_working_class(adapters, row):
    projection = _classify(
        adapters[WORKING_SUBCLASS_REVIEW_RULES_VERSION], row
    ).projection
    assert projection["target_working_subclass"] is None
    assert projection["target_subgroup"] is None


@pytest.mark.parametrize(
    ("change", "value"),
    [
        ("target_subgroup", "SLC9"),
        ("target_working_subclass", None),
        ("effective_class", "Receptor"),
        ("decision_status", "requires_review"),
    ],
)
def test_resealed_row_cannot_bypass_reviewed_assignment(adapters, change, value):
    row = _input("CHEMBL4271", "Synaptic vesicular amine transporter", "Q27963", 2590)
    adapter = adapters[WORKING_SUBCLASS_REVIEW_RULES_VERSION]
    result = _classify(adapter, row)
    bad = replace(result, projection={**result.projection, change: value})
    with pytest.raises(ValueError):
        adapter.verify_candidate_decision(
            TargetClassificationInput(row["target_id"], row), bad, "rf005", _TIME
        )


def test_subclass_review_profile_requires_unadmitted_v37():
    profile = replace(
        load_review_profile(), rules_version=WORKING_SUBCLASS_REVIEW_RULES_VERSION
    )
    with pytest.raises(ValueError, match="requires unadmitted V37"):
        IupharTargetClassificationAdapter(profile, table_contract="3.7.0")
    with pytest.raises(ValueError, match="requires unadmitted V37"):
        IupharTargetClassificationAdapter(
            replace(profile, acceptance_sha256=None), table_contract="4.0.0"
        )


def test_uncertain_component_form_does_not_inherit_reviewed_subclass(adapters):
    row = _input("CHEMBL4271", "Synaptic vesicular amine transporter", "Q27963", 2590)
    components = json.loads(row["target_components"])
    components[0]["component_description"] = "Unconfirmed fragment"
    row["target_components"] = json.dumps(components)
    result = _classify(adapters[WORKING_SUBCLASS_REVIEW_RULES_VERSION], row)
    assert result.projection["target_working_subclass"] is None
    assert result.projection["target_subgroup"] is None

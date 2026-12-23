"""RF-117: the new source is admitted only through the Composite V200 route."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest

from bioetl.domain.config.composite_classification_features import (
    composite_classification_row_id,
)
from bioetl.domain.contracts.gold.composite_target_v170 import (
    CompositeTargetGoldSchemaV170,
)
from bioetl.domain.contracts.gold.composite_target_v200 import (
    CompositeTargetGoldSchemaV200,
)
from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from bioetl.domain.normalization.json import serialize_json_canonical, stable_json_hash
from bioetl.domain.normalization.target_channel_priority import (
    CHANNEL_PRIORITY_PROOF,
    CHANNEL_PRIORITY_RULE,
    V200_EFFECTIVE_SOURCES,
    valid_channel_priority,
)
from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.infrastructure.adapters.iuphar import IupharTargetClassificationAdapter
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile

pytestmark = pytest.mark.unit
_FIXTURE = Path(
    "tests/fixtures/iuphar/target-classification-rf117/channel-priority-four.json"
)
_BASE_HASHES = {
    "CHEMBL1250412": "771ddcb3923b95382eeba3a6bf5ab4f1ef8396878289d7f50357acf134884797",  # pragma: allowlist secret
    "CHEMBL1628470": "828acbe51c135065bb551495770a8f6cf4d6f1a4c4fef561f7212490dddeb840",  # pragma: allowlist secret
    "CHEMBL3714706": "130ecceb66841bd1ab1addaa6cbeaae564b923b1c15e53466cd929d138ad596e",  # pragma: allowlist secret
    "CHEMBL3721309": "a47a146da45859027a2fd592b378baf6a9d5d239e328f3e7ad24a097c839dc9d",  # pragma: allowlist secret
}


@pytest.fixture(scope="module")
def observed():
    raw = _FIXTURE.read_bytes().replace(b"\r\n", b"\n")
    assert (
        hashlib.sha256(raw).hexdigest()
        == "c475085cbc4b617f9983682fad6879e9fe20f513be850af1ab18ec9a3378a280"
    )  # pragma: allowlist secret
    return json.loads(raw)


def test_only_v200_admits_the_literal_source():
    legacy = CompositeTargetGoldSchemaV170.to_schema()
    candidate = CompositeTargetGoldSchemaV200.to_schema()
    assert (
        legacy.columns["effective_source"]
        .checks[0](pd.Series(list(V200_EFFECTIVE_SOURCES[:-1])))
        .check_passed
    )
    assert (
        not legacy.columns["effective_source"]
        .checks[0](pd.Series(["channel_priority"]))
        .check_passed
    )
    assert (
        candidate.columns["effective_source"]
        .checks[0](pd.Series(list(V200_EFFECTIVE_SOURCES)))
        .check_passed
    )
    assert (
        not candidate.columns["effective_source"]
        .checks[0](pd.Series(["unknown"]))
        .check_passed
    )
    assert "channel_priority" not in {check.name for check in legacy.checks}
    assert "channel_priority" in {check.name for check in candidate.checks}
    assert legacy.metadata["contract_version"] == "1.7.0"
    assert candidate.metadata["contract_version"] == "2.0.0"


def test_exact_frozen_provider_evidence_matches_both_actual_routes(observed):
    legacy = {r["target_id"]: r for r in observed["v37_joined_silver"]["rows"]}
    candidate = {r["target_id"]: r for r in observed["v40_gold"]["rows"]}
    assert legacy.keys() == candidate.keys() == _BASE_HASHES.keys()
    for target, row in candidate.items():
        original = json.loads(row["target_subclass_evidence"])
        assert original.pop("candidate_step8") == {
            "decision": "preserve_nullable",
            "reason": "SUBCLASS_REVIEW_REQUIRED",
        }
        prior = json.loads(legacy[target]["target_subclass_evidence"])
        assert original == prior
        assert stable_json_hash(prior) == _BASE_HASHES[target]
        assert (
            row["effective_source"]
            == legacy[target]["effective_source"]
            == "channel_priority"
        )
        assert (
            row["decision_status"]
            == legacy[target]["decision_status"]
            == "requires_review"
        )
        # Old physical rows provide the source regression, without the V200 proof.
        assert not valid_channel_priority(row)
        assert not valid_channel_priority(legacy[target])


def _source_business(row, target):
    ec = json.loads(row["ec_evidence"])
    accession = ec["accession"]
    component_id = ec["component_id"]
    form = ec["component_form"]
    codes = ec["component_codes"]
    return {
        "target_id": target,
        "entity_id": f"chembl:{target}",
        "target_type": ec["entity"],
        "taxonomy_id": ec["taxon"],
        "organism": "Homo sapiens",
        "primary_component_id": component_id,
        "component_accessions": [accession],
        "component_descriptions": [form],
        "pref_name": form,
        "target_xref_uniprot_ids": accession,
        "target_ec_numbers": ec["target_ec_numbers_raw"],
        "target_components": {
            "component_id": component_id,
            "component_type": "PROTEIN",
            "relationship": "SINGLE PROTEIN",
            "accession": accession,
            "component_description": form,
            "target_component_synonyms": [
                {"syn_type": "EC_NUMBER", "component_synonym": code} for code in codes
            ],
        },
    }


@pytest.fixture(scope="module")
def projected(observed):
    profile = load_review_profile()
    adapter = IupharTargetClassificationAdapter(
        profile, table_contract="4.0.0", joined_ec_sources=True
    )
    # A synthetic, new ChEMBL identifier with exactly the same independently
    # observed input facts exercises the rule without an identifier allowlist.
    source = _source_business(
        observed["v37_joined_silver"]["rows"][0], "CHEMBL999999999"
    )
    metadata = {
        "input_row_id": composite_classification_row_id(source["target_id"]),
        "run_id": "rf117-test",
        "run_started_at": "2026-12-23T00:00:00Z",
    }
    result = adapter.classify_record(source, **metadata)
    item = TargetClassificationInput(metadata["input_row_id"], source)
    return adapter, item, metadata, result


def test_real_kernel_supports_new_priority_and_exact_replay(projected):
    adapter, item, metadata, result = projected
    row = {**item.business_data, **result.projection}
    assert row["effective_source"] == "channel_priority"
    assert row["effective_class"] == "Ion Channel"
    proof = json.loads(row["target_subclass_evidence"])[CHANNEL_PRIORITY_PROOF]
    assert proof["rule_id"] == CHANNEL_PRIORITY_RULE
    assert proof["scope"]["target_id"] == item.business_data["target_id"]
    refs = json.loads(row["classification_evidence_refs"])
    assert set(proof["policy_evidence_ids"]) <= set(refs["local_evidence_ids"])
    assert valid_channel_priority(row)
    adapter.verify_candidate_decision(
        item, result, metadata["run_id"], metadata["run_started_at"]
    )


def _with_proof(row, change):
    evidence = json.loads(row["target_subclass_evidence"])
    evidence[CHANNEL_PRIORITY_PROOF].update(change)
    return {**row, "target_subclass_evidence": serialize_json_canonical(evidence)}


@pytest.mark.parametrize(
    "change",
    [
        {"rule_id": "borrowed"},
        {"policy_evidence_ids": []},
        {
            "policy_evidence_ids": [
                "composite.target:CHEMBL1/local_rule/ion_channel_over_enzyme/0001"
            ]
        },
        {"class_candidates": ["Receptor", "Ion Channel", "Enzyme"]},
        {"class_candidates": []},
        {"scope": {}},
        {"decision": {}},
        {"provider_target_id": "borrowed"},
        {"unknown": True},
    ],
)
def test_source_marker_refuses_tampering(projected, change):
    _, item, _, result = projected
    row = {**item.business_data, **result.projection}
    assert not valid_channel_priority(_with_proof(row, change))


@pytest.mark.parametrize(
    "field,value",
    [
        ("target_id", "CHEMBL1"),
        ("entity_id", "chembl:CHEMBL1"),
        ("effective_class", "Enzyme"),
        ("decision_status", "resolved"),
        ("local_class", "Ion Channel"),
        ("iuphar_class", "Ion Channel"),
        ("target_class_profile_sha256", "0" * 64),
        ("iuphar_target_id", "borrowed"),
        ("target_subclass_evidence", None),
        ("target_subclass_evidence", "[]"),
        ("target_subclass_evidence", "{bad json"),
    ],
)
def test_compact_check_refuses_mutation_to_bound_fields(projected, field, value):
    _, item, _, result = projected
    row = {**item.business_data, **result.projection}
    assert valid_channel_priority(row)
    assert not valid_channel_priority({**row, field: value})


def test_compact_accepts_valid_other_terminal_disposition_but_replay_refuses_forgery(
    projected,
):
    adapter, item, metadata, result = projected
    row = {**item.business_data, **result.projection}
    evidence = json.loads(row["target_subclass_evidence"])
    proof = evidence[CHANNEL_PRIORITY_PROOF]
    proof["decision"]["decision_status"] = "resolved"
    altered = {
        **result.projection,
        "decision_status": "resolved",
        "target_subclass_evidence": serialize_json_canonical(evidence),
    }
    # The compact predicate does not impose this historical row's terminal status.
    assert valid_channel_priority({**item.business_data, **altered})
    # New source decisions require independently replayed witnesses.
    with pytest.raises(ValueError, match="invalid candidate target decision"):
        adapter.verify_candidate_decision(
            item,
            replace(result, projection=altered),
            metadata["run_id"],
            metadata["run_started_at"],
        )


@pytest.mark.parametrize("sources", [[], ["local_rule", None, "none"]])
def test_v200_dataframe_source_check_with_no_priority_rows(sources):
    check = next(
        c
        for c in CompositeTargetGoldSchemaV200.to_schema().checks
        if c.name == "channel_priority"
    )
    index = pd.Index([109 + offset * 3 for offset in range(len(sources))])
    frame = pd.DataFrame(
        {"effective_source": pd.array(sources, dtype="string")}, index=index
    )
    result = check(frame)
    assert result.check_passed
    pd.testing.assert_series_equal(
        result.check_output, pd.Series(True, index=index, dtype=bool)
    )


def test_v200_dataframe_source_check_and_standalone_boundary(projected):
    _, item, metadata, result = projected
    row = {**item.business_data, **result.projection}
    check = next(
        c
        for c in CompositeTargetGoldSchemaV200.to_schema().checks
        if c.name == "channel_priority"
    )
    ordinary = {**row, "effective_source": "local_rule"}
    forged = {**row, "decision_status": "resolved"}
    frame = pd.DataFrame([ordinary, row, forged], index=[109, 113, 117])
    result_check = check(frame)
    assert not result_check.check_passed
    pd.testing.assert_series_equal(
        result_check.check_output,
        pd.Series([True, True, False], index=frame.index, dtype=bool),
    )
    assert check(frame.iloc[:2]).check_passed
    assert not check(
        pd.DataFrame([{**row, "decision_status": "resolved"}])
    ).check_passed
    standalone = IupharTargetClassificationAdapter(
        load_review_profile(), table_contract="4.0.0"
    )
    original = standalone.classify_record(item.business_data, **metadata)
    assert CHANNEL_PRIORITY_PROOF not in json.loads(
        original.projection["target_subclass_evidence"]
    )
    assert (
        original.projection["effective_source"] == result.projection["effective_source"]
    )
    assert (
        original.projection["decision_status"] == result.projection["decision_status"]
    )
    assert valid_effective_subclasses(
        {**item.business_data, **original.projection}, projection_version="1.2.0"
    )


def test_other_sources_retain_existing_source_specific_behavior():
    for source in V200_EFFECTIVE_SOURCES[:-1]:
        assert valid_channel_priority({"effective_source": source})
    assert valid_channel_priority({"effective_source": None})

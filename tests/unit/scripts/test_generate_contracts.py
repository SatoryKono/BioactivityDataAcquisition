"""Regression tests for Gold contract generator check mode."""

from __future__ import annotations

import json

import pytest

from scripts.schema.generation import generate_contracts as generator

pytestmark = pytest.mark.unit


def test_check_mode_reports_current_without_writes(tmp_path, monkeypatch) -> None:
    artifact = tmp_path / "contract.json"
    artifact.write_text("expected\n", encoding="utf-8")
    monkeypatch.setattr(generator, "CONTRACTS_DIR", tmp_path)
    monkeypatch.setattr(
        generator, "_expected_artifacts", lambda: {artifact: "expected\n"}
    )
    before = artifact.stat().st_mtime_ns

    assert generator.generate_contracts(check=True) == 0
    assert artifact.read_text(encoding="utf-8") == "expected\n"
    assert artifact.stat().st_mtime_ns == before


def test_check_mode_reports_stale_without_writes(tmp_path, monkeypatch) -> None:
    artifact = tmp_path / "contract.json"
    artifact.write_text("stale\n", encoding="utf-8")
    monkeypatch.setattr(generator, "CONTRACTS_DIR", tmp_path)
    monkeypatch.setattr(
        generator, "_expected_artifacts", lambda: {artifact: "expected\n"}
    )

    assert generator.generate_contracts(check=True) == 1
    assert artifact.read_text(encoding="utf-8") == "stale\n"


def test_main_rejects_unknown_option() -> None:
    with pytest.raises(SystemExit) as exc_info:
        generator.main(["--unsupported"])

    assert exc_info.value.code == 2


def test_boolean_dtype_alias_maps_to_json_boolean() -> None:
    """Pandera's nullable Boolean dtype must not degrade to JSON object."""
    assert generator._map_dtype_to_json_type("boolean") == "boolean"


@pytest.mark.parametrize("dtype", ["str", "string[pyarrow]"])
def test_arrow_string_dtype_maps_to_json_string(dtype: str) -> None:
    assert generator._map_dtype_to_json_type(dtype) == "string"


def test_chembl_activity_contract_keeps_arrow_string_as_json_string() -> None:
    from bioetl.domain.contracts.gold import ChEMBLActivityGoldSchema

    contract = generator._build_contract(
        ChEMBLActivityGoldSchema, "chembl_activity", "1.0.0"
    )

    assert contract["properties"]["activity_id"]["type"] == "string"


def test_composite_nullable_integer_contract_overrides_remain_integer() -> None:
    """Physical float compatibility must not weaken semantic integer contracts."""
    artifacts = generator._expected_artifacts()
    contract_path = generator.CONTRACTS_DIR / "composite_activity_v1.0.json"
    contract = json.loads(artifacts[contract_path])

    assert contract["properties"]["taxonomy_id"]["type"] == ["integer", "null"]
    assert contract["properties"]["record_id"]["type"] == ["integer", "null"]
    assert contract["properties"]["src_id"]["type"] == ["integer", "null"]


def test_expected_artifacts_are_reproducible_without_historical_diff_state(
    tmp_path, monkeypatch
) -> None:
    """Expected output must depend only on schemas, never previous file contents."""
    monkeypatch.setattr(generator, "CONTRACTS_DIR", tmp_path)
    first = generator._expected_artifacts()
    assert generator.generate_contracts() == 0
    assert {path: path.read_text(encoding="utf-8") for path in first} == first
    assert generator._expected_artifacts() == first


def test_v4_transporter_labels_do_not_pollute_shared_or_v17_enums() -> None:
    """V4 may add Multifunctional locally without mutating EFFECTIVE_SUBCLASS_LABELS."""
    from bioetl.domain.normalization.target_effective_enzyme_subclass import (
        MULTIFUNCTIONAL_ENZYME_SUBCLASS,
    )
    from bioetl.domain.normalization.target_effective_subclass import (
        EFFECTIVE_SUBCLASS_LABELS,
    )

    before = {
        parent: frozenset(labels)
        for parent, labels in EFFECTIVE_SUBCLASS_LABELS.items()
    }
    artifacts = generator._expected_artifacts()
    after = {
        parent: frozenset(labels)
        for parent, labels in EFFECTIVE_SUBCLASS_LABELS.items()
    }
    assert after == before
    assert MULTIFUNCTIONAL_ENZYME_SUBCLASS not in before["Transporter"]

    v17 = json.loads(artifacts[generator.CONTRACTS_DIR / "composite_target_v1.7.json"])
    v20 = json.loads(artifacts[generator.CONTRACTS_DIR / "composite_target_v2.0.json"])

    def transporter_enums(contract: dict) -> list[str]:
        for block in contract.get("allOf", []):
            props = (block.get("if") or {}).get("properties") or {}
            if props.get("effective_class", {}).get("const") == "Transporter":
                return list(
                    ((block.get("then") or {}).get("properties") or {})
                    .get("effective_subclasses", {})
                    .get("enum", [])
                )
        raise AssertionError("missing Transporter effective_subclasses branch")

    multi = f'["{MULTIFUNCTIONAL_ENZYME_SUBCLASS}"]'
    assert multi not in transporter_enums(v17)
    assert multi in transporter_enums(v20)


def test_v200_channel_priority_contract_requires_source_specific_proof() -> None:
    from jsonschema import Draft7Validator

    from bioetl.domain.normalization.target_channel_priority import (
        CHANNEL_PRIORITY_PROOF,
        CHANNEL_PRIORITY_RULE,
        V200_EFFECTIVE_SOURCES,
    )

    legacy = generator._composite_target_contract(
        generator.CompositeTargetGoldSchemaV170, "1.7.0"
    )
    candidate = generator._composite_target_contract(
        generator.CompositeTargetGoldSchemaV200, "2.0.0"
    )
    assert "x-bioetl-rf117-channel-priority" not in legacy
    assert candidate["properties"]["effective_source"]["enum"] == [
        *V200_EFFECTIVE_SOURCES,
        None,
    ]
    proof = candidate["x-bioetl-rf117-channel-priority"]
    assert proof["proof_member"] == CHANNEL_PRIORITY_PROOF
    assert proof["rule_id"] == CHANNEL_PRIORITY_RULE
    rule = next(
        block
        for block in candidate["allOf"]
        if block.get("if", {})
        .get("properties", {})
        .get("effective_source", {})
        .get("const")
        == "channel_priority"
    )
    row = {
        "effective_class": "Ion Channel",
        "effective_source": "channel_priority",
        "target_id": "CHEMBL123456789",
        "decision_status": "resolved",
        "target_subclass_evidence": "{}",
    }
    # JSON publishes the class implication; runtime verifies the source witness.
    validator = Draft7Validator(rule)
    assert validator.is_valid(row)
    assert not validator.is_valid({**row, "effective_class": "Enzyme"})
    assert not validator.is_valid({**row, "target_subclass_evidence": None})


@pytest.mark.parametrize(
    "pair,valid",
    [
        ({"publication_id1": "CHEMBL1", "publication_id2": "CHEMBL2"}, True),
        ({"doc_1": 1, "doc_2": 2}, True),
        ({}, False),
        ({"doc_1": 1}, False),
        ({"publication_id1": "CHEMBL1", "doc_1": 1, "doc_2": 2}, False),
        ({"publication_id1": "CHEMBL0", "publication_id2": "CHEMBL2"}, False),
    ],
)
def test_similarity_export_requires_a_complete_pair(pair, valid):
    from jsonschema import Draft7Validator
    from bioetl.domain.contracts.gold import ChEMBLPublicationSimilarityGoldSchema

    contract = generator._build_contract(
        ChEMBLPublicationSimilarityGoldSchema, "chembl_publication_similarity", "2.0.0"
    )
    # Other required metadata has separate contract coverage.
    pair_contract = {"anyOf": contract["anyOf"]}
    assert Draft7Validator(pair_contract).is_valid(pair) is valid

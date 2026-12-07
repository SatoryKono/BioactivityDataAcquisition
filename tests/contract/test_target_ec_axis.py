"""Physical EC-axis contracts isolated from pharmacological target classification."""

import json
from dataclasses import asdict

import pandera.pandas as pa
import pytest

from bioetl.domain.config.target_classification import TARGET_CLASSIFICATION_V35_FIELDS
from bioetl.domain.contracts.gold.chembl_target_classification import (
    ChEMBLTargetGoldSchemaV35,
    TargetSchemaV35,
)
from bioetl.domain.contracts.gold.composite_target_v150 import (
    CompositeTargetGoldSchemaV150,
)
from bioetl.domain.normalization.json import serialize_json_canonical
from iuphar_target_class.normalization import parse_ec_numbers
from tests.contract.schemas._schema_row_helpers import minimal_schema_dataframe

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
EC_SCHEMAS = (TargetSchemaV35, ChEMBLTargetGoldSchemaV35, CompositeTargetGoldSchemaV150)


def _frame(schema):
    frame = minimal_schema_dataframe(schema)
    if "species_group_flag" in frame:
        frame["species_group_flag"] = False
    return frame


@pytest.mark.parametrize("schema", EC_SCHEMAS)
def test_ec_physical_contract_rejects_malformed_or_unbound_decisions(schema) -> None:
    frame = _frame(schema)
    for key, value in (
        ("target_id", "CHEMBL204"),
        ("target_type", "SINGLE PROTEIN"),
        ("taxonomy_id", 9606),
    ):
        if key in frame:
            frame[key] = value
    assert all(
        schema.to_schema().columns[name].nullable
        for name in TARGET_CLASSIFICATION_V35_FIELDS
    )
    for name in TARGET_CLASSIFICATION_V35_FIELDS:
        frame[name] = None
    empty = schema.validate(frame)
    assert empty["ec_top_level_categories"].isna().all()
    evidence = {
        "version": "1.0.0",
        "status": "unassigned",
        "target_id": "CHEMBL204",
        "taxon": "9606",
        "entity": "SINGLE PROTEIN",
        "accession": None,
        "component_id": None,
        "sources": [],
        "reported_groups": [],
    }
    computed = frame.assign(
        ec_top_level_categories="[]",
        ec_assignment_status="unassigned",
        ec_evidence=serialize_json_canonical(evidence),
    )
    assert schema.validate(computed).loc[0, "ec_top_level_categories"] == "[]"
    for rejected in (
        {"ec_top_level_categories": '["2"]'},
        {"ec_top_level_categories": "[0,8]"},
        {"ec_top_level_categories": "[2,1,2]"},
        {"ec_assignment_status": "single_group"},
        {"ec_evidence": json.dumps(evidence, indent=2)},
        {
            "ec_evidence": serialize_json_canonical(
                {**evidence, "target_id": "CHEMBL999"}
            )
        },
    ):
        with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
            schema.validate(computed.assign(**rejected))


def _synthetic_partial_ec_row(schema, group):
    frame = _frame(schema)
    for name, value in (
        ("taxonomy_id", 9606),
        ("target_type", "SINGLE PROTEIN"),
        ("primary_component_id", 23.0),
        ("component_accessions", '["P00742"]'),
        ("uniprot_accession", "P00742"),
    ):
        for qualified in (name, f"chembl.target.{name}"):
            if qualified in frame:
                frame[qualified] = value
    raw = f"{group}.1.-.-"
    source = {
        "provider": "uniprot",
        "column": "uniprot.target.ec_number",
        "source_hash": "a" * 64,
        "target_id": "CHEMBL204",
        "primary_component_id": "23",
        "accession": "P00742",
        "taxonomy_id": "9606",
        "component_bound": True,
        "raw": raw,
        "malformed_source_encoding": False,
        "parsed": [asdict(token) for token in parse_ec_numbers(raw)],
        "groups": [group],
    }
    evidence = {
        "version": "1.0.0",
        "status": "single_group",
        "target_id": "CHEMBL204",
        "taxon": "9606",
        "entity": "SINGLE PROTEIN",
        "accession": "P00742",
        "component_id": "23",
        "sources": [source],
        "reported_groups": [group],
    }
    row = frame.assign(
        effective_class="Receptor",
        ec_top_level_categories=serialize_json_canonical([group]),
        ec_assignment_status="single_group",
        ec_evidence=serialize_json_canonical(evidence),
    )
    return row, evidence


@pytest.mark.parametrize("schema", EC_SCHEMAS)
@pytest.mark.parametrize("group", range(1, 8))
def test_seven_catalytic_groups_preserve_partial_depth_and_pharmacological_class(
    schema, group
) -> None:
    row, _ = _synthetic_partial_ec_row(schema, group)
    validated = schema.validate(row).iloc[0]
    assert validated["effective_class"] == "Receptor"
    assert json.loads(validated["ec_top_level_categories"]) == [group]
    stored = json.loads(validated["ec_evidence"])["sources"][0]
    assert stored["raw"] == f"{group}.1.-.-"
    assert stored["parsed"][0]["depth"] == 2
    assert stored["parsed"][0]["confirmed_levels"] == [str(group), f"{group}.1"]


@pytest.mark.parametrize("schema", EC_SCHEMAS)
def test_positive_ec_requires_the_original_source_and_matching_accession(
    schema,
) -> None:
    row, evidence = _synthetic_partial_ec_row(schema, group=2)
    if "uniprot_accession" in row:
        mismatched = row.assign(uniprot_accession="Q9Y6K9")
    else:
        mismatched = row.assign(component_accessions='["Q9Y6K9"]')
    with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
        schema.validate(mismatched)

    source = evidence["sources"][0]
    parsed = source["parsed"][0]
    for altered in (
        {key: value for key, value in source.items() if key != "raw"},
        {**source, "raw": "3.1.-.-"},
        {
            **source,
            "parsed": [
                {
                    **parsed,
                    "depth": 4,
                    "confirmed_levels": ["2", "2.1", "2.1.-", "2.1.-.-"],
                }
            ],
        },
        {**source, "parsed": [{**parsed, "depth": 1, "confirmed_levels": ["2"]}]},
    ):
        encoded = serialize_json_canonical({**evidence, "sources": [altered]})
        with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
            schema.validate(row.assign(ec_evidence=encoded))

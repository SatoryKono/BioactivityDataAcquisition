"""Physical EC-axis contracts isolated from pharmacological target classification."""

import hashlib
import json
from dataclasses import asdict
from functools import cache
from pathlib import Path

import pandera.pandas as pa
import pytest
import yaml

from bioetl.domain.config.target_classification import TARGET_CLASSIFICATION_V35_FIELDS
from bioetl.domain.contracts.gold.chembl_target_classification import (
    ChEMBLTargetGoldSchemaV35,
    TargetSchemaV35,
)
from bioetl.domain.contracts.gold.composite_target_v150 import (
    CompositeTargetGoldSchemaV150,
)
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
from bioetl.infrastructure.adapters.iuphar.ec_projection import (
    ec_projection,
    prepare_ec_input,
)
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


@cache
def _captured_thrombin():
    """Read the selected component from a recorded ChEMBL target response."""
    cassette = (
        Path(__file__).resolve().parents[1]
        / "fixtures/vcr/chembl/test_chembl_target_cross_references.yaml"
    )
    for interaction in yaml.safe_load(cassette.read_bytes())["interactions"]:
        body = interaction["response"]["body"]["string"]
        if not body.lstrip().startswith("{"):
            continue
        for target in json.loads(body).get("targets", []):
            if target["target_chembl_id"] == "CHEMBL204":
                return target
    raise AssertionError("CHEMBL204 missing from the recorded ChEMBL targets")


def _chembl_fallback_projection(raw=None, *, allow_preliminary=False):
    """Pair the captured target with a deliberately mismatched UniProt record."""
    target = _captured_thrombin()
    (component,) = target["target_components"]
    if raw is not None:
        component = {
            **component,
            "target_component_synonyms": [
                {"syn_type": "EC_NUMBER", "component_synonym": raw}
            ],
        }
    scope = {
        "target_id": target["target_chembl_id"],
        "taxonomy_id": target["tax_id"],
        "primary_component_id": component["component_id"],
    }
    foreign = "P00533"
    source_bytes = serialize_json_canonical(
        {**target, "target_components": [component]}
    ).encode()
    inputs = {
        **scope,
        "target_type": target["target_type"],
        "content_hash": hashlib.sha256(source_bytes).hexdigest(),
        "component_accessions": serialize_json_canonical([component["accession"]]),
        "target_components": serialize_json_canonical(component),
        "target_ec_sources_v1": {
            "uniprot": {
                **scope,
                "bound": True,
                "accession": foreign,
                "raw": "2.7.10.1",
                "column": "uniprot.protein.protein_ec_numbers",
                "source_hash": "b" * 64,
            }
        },
    }
    prepared = prepare_ec_input(inputs, joined=True)
    return inputs, foreign, ec_projection(prepared, allow_preliminary=allow_preliminary)


def _projected_frame(schema, inputs, foreign, projection):
    frame = _frame(schema)
    for name, value in {**inputs, "uniprot_accession": foreign}.items():
        if name in frame:
            frame[name] = value
    return frame.assign(**projection)


@pytest.mark.parametrize("schema", EC_SCHEMAS)
def test_chembl_fallback_ignores_rejected_uniprot_accession_and_binds_its_source(
    schema,
) -> None:
    inputs, foreign, projection = _chembl_fallback_projection()
    row = _projected_frame(schema, inputs, foreign, projection)
    result = schema.validate(row).iloc[0]
    assert (result["ec_top_level_categories"], result["ec_assignment_status"]) == (
        "[3]",
        "single_group",
    )
    evidence = json.loads(result["ec_evidence"])
    chembl, uniprot = evidence["sources"]
    assert (
        chembl["provider"],
        chembl["accession"],
        chembl["groups"],
        chembl["raw"],
    ) == ("chembl", "P00734", [3], ["3.4.21.5"])
    assert (
        uniprot["provider"],
        uniprot["accession"],
        uniprot["component_bound"],
        uniprot["raw"],
    ) == ("uniprot", foreign, False, "2.7.10.1")
    assert uniprot["groups"] == []
    forged = {**evidence, "sources": [{**chembl, "accession": foreign}, uniprot]}
    with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
        schema.validate(row.assign(ec_evidence=serialize_json_canonical(forged)))


def test_composite_silver_chembl_fallback_is_bound_to_the_primary_component() -> None:
    inputs, foreign, projection = _chembl_fallback_projection()
    scope = {
        f"chembl.target.{key}": value
        for key, value in inputs.items()
        if key != "target_ec_sources_v1"
    }
    wide = {**scope, "uniprot.protein.accession": foreign, **projection}
    assert valid_ec_decision(wide)
    assert not valid_ec_decision(
        {
            **wide,
            "chembl.target.component_accessions": serialize_json_canonical([foreign]),
        }
    )


@pytest.mark.parametrize("schema", EC_SCHEMAS)
@pytest.mark.parametrize("raw", ["2.7.11.n1", "2.7.11.N12"])
def test_preliminary_ec_confirms_exactly_three_levels_when_allowed(schema, raw) -> None:
    inputs, foreign, projection = _chembl_fallback_projection(
        raw, allow_preliminary=True
    )
    row = _projected_frame(schema, inputs, foreign, projection)
    stored = json.loads(schema.validate(row).iloc[0]["ec_evidence"])["sources"][0]
    assert (
        projection["ec_top_level_categories"],
        projection["ec_assignment_status"],
    ) == ("[2]", "single_group")
    assert stored["preliminary_allowed"] is True
    assert (
        stored["raw"],
        stored["parsed"][0]["raw"],
        stored["parsed"][0]["depth"],
    ) == ([raw], raw, 3)
    assert stored["parsed"][0]["confirmed_levels"] == ["2", "2.7", "2.7.11"]


@pytest.mark.parametrize("schema", EC_SCHEMAS)
def test_strict_ec_preserves_unassigned_source_and_rejects_a_preliminary_claim(
    schema,
) -> None:
    raw = "2.7.11.n1"
    inputs, foreign, projection = _chembl_fallback_projection(raw)
    strict = _projected_frame(schema, inputs, foreign, projection)
    stored = json.loads(schema.validate(strict).iloc[0]["ec_evidence"])
    assert (
        projection["ec_assignment_status"],
        projection["ec_top_level_categories"],
    ) == ("unassigned", "[]")
    assert stored["sources"][0]["raw"] == [raw]
    assert stored["sources"][0]["parsed"][0]["valid"] is False

    _, _, permissive = _chembl_fallback_projection(raw, allow_preliminary=True)
    evidence = json.loads(permissive["ec_evidence"])
    positive, ignored = evidence["sources"]
    without_flag = {k: v for k, v in positive.items() if k != "preliminary_allowed"}
    for source in (without_flag, {**without_flag, "preliminary_allowed": False}):
        encoded = serialize_json_canonical({**evidence, "sources": [source, ignored]})
        with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
            schema.validate(strict.assign(**{**permissive, "ec_evidence": encoded}))


@pytest.mark.parametrize("schema", EC_SCHEMAS)
@pytest.mark.parametrize(
    ("raw", "depth"),
    [
        ("2.7.11.n0", 3),
        ("2.7.11.n01", 3),
        ("2.7.11.N12x", 3),
        ("2.7.11.-.-", 3),
        ("2.7.11.n1", 4),
    ],
)
def test_preliminary_policy_rejects_invalid_suffixes_and_fabricated_depth(
    schema, raw, depth
) -> None:
    inputs, foreign, projection = _chembl_fallback_projection(
        raw, allow_preliminary=True
    )
    row = _projected_frame(schema, inputs, foreign, projection)
    evidence = json.loads(projection["ec_evidence"])
    source, ignored = evidence["sources"]
    parts = raw.split(".")
    forged = {
        **source["parsed"][0],
        "valid": True,
        "depth": depth,
        "confirmed_levels": [".".join(parts[:index]) for index in range(1, depth + 1)],
    }
    persisted = {
        **evidence,
        "status": "single_group",
        "reported_groups": [2],
        "sources": [{**source, "groups": [2], "parsed": [forged]}, ignored],
    }
    with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
        schema.validate(
            row.assign(
                ec_top_level_categories="[2]",
                ec_assignment_status="single_group",
                ec_evidence=serialize_json_canonical(persisted),
            )
        )

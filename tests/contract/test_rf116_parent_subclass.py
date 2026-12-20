"""RF-116 parent and subclass compatibility on Target and Composite rows."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pandera.pandas as pa
import pytest

from bioetl.domain.contracts.gold.chembl_target_classification import (
    ChEMBLTargetGoldSchemaV37,
    TargetSchemaV37,
)
from bioetl.domain.contracts.gold.composite_target_v170 import (
    CompositeTargetGoldSchemaV170,
)
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_composite_gold_validation import (
    valid_projected_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass import (
    project_effective_subclass,
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_parent_subclass_guard import (
    GPCR_LABEL,
    gpcr_decision,
    normalize_registry_subclass,
    select_projected_parent,
    unprojected_labels_match,
)
from bioetl.domain.normalization.target_subclass_decision import (
    projects_effective_subclass,
)
from bioetl.domain.normalization.target_subclass_reviews import (
    NUCLEAR_RECEPTOR_MEMBERSHIP,
    SubclassReview,
)
from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from bioetl.infrastructure.adapters.iuphar import IupharTargetClassificationAdapter
from tests.contract.test_target_ec_axis import _synthetic_partial_ec_row
from tests.contract.test_target_effective_enzyme_subclass import _subclass_evidence
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
_SCHEMAS = (TargetSchemaV37, ChEMBLTargetGoldSchemaV37, CompositeTargetGoldSchemaV170)
_PARENTS = ("Receptor", "Ion Channel", "Other Protein Target")
_SCHEMA_ERROR = (pa.errors.SchemaError, pa.errors.SchemaErrors)


def _unprojected(schema, parent: str):
    frame, ec = _synthetic_partial_ec_row(schema, 2)
    row = frame.assign(
        effective_class=parent,
        iuphar_subclasses="[]",
        effective_subclasses="[]",
        target_subclass_status="unassigned",
        target_working_subclass=None,
        target_subclass_evidence=_subclass_evidence(ec, reason="source_unavailable"),
    )
    return row.assign(**project_effective_subclass(row.iloc[0].to_dict()))


def _official_gpcr(schema=TargetSchemaV37):
    frame, ec = _synthetic_partial_ec_row(schema, 2)
    row = frame.assign(
        effective_class="Receptor",
        effective_source="iuphar_normalized",
        iuphar_class="Receptor",
        iuphar_match_status="matched",
        iuphar_target_id="27",
        iuphar_subclasses='["Catalytic receptors","G protein-coupled receptors"]',
        effective_subclasses='["Catalytic receptors","G protein-coupled receptors"]',
        target_subclass_status="official",
        target_working_subclass="G protein-coupled receptors",
        target_subclass_evidence=_subclass_evidence(
            ec,
            reason="direct_provider_family_type",
            source="GtoPdb",
            release="2026.3.1",
            scope="target",
            provider_target_id="27",
        ),
    )
    return row.assign(**project_effective_subclass(row.iloc[0].to_dict()))


@pytest.mark.parametrize("schema", _SCHEMAS)
@pytest.mark.parametrize("parent", _PARENTS)
def test_hydrolase_substitution_is_rejected_on_each_schema(schema, parent) -> None:
    original = _unprojected(schema, parent)
    data = original.iloc[0].to_dict()
    assert not projects_effective_subclass(data)
    assert valid_effective_subclasses(data)
    assert valid_projected_effective_subclasses(data)
    schema.validate(original)
    mutated = {**data, "effective_subclasses": '["Hydrolase"]'}
    assert not valid_effective_subclasses(mutated)
    assert not valid_projected_effective_subclasses(mutated)
    with pytest.raises(_SCHEMA_ERROR):
        schema.validate(original.assign(effective_subclasses='["Hydrolase"]'))


def test_official_multivalue_list_survives_and_second_label_loss_fails() -> None:
    original = _official_gpcr()
    data = original.iloc[0].to_dict()
    assert valid_effective_subclasses(data)
    permuted = {
        **data,
        "effective_subclasses": '["G protein-coupled receptors","Catalytic receptors"]',
        "iuphar_subclasses": '["G protein-coupled receptors","Catalytic receptors"]',
    }
    assert valid_effective_subclasses(permuted)
    lost = {**data, "effective_subclasses": '["Catalytic receptors"]'}
    assert not valid_effective_subclasses(lost)
    mixed = {
        **data,
        "effective_subclasses": '["Catalytic receptors","G protein-coupled receptors","Hydrolase"]',
    }
    assert not valid_effective_subclasses(mixed)
    assert not valid_effective_subclasses(
        {**data, "effective_subclasses": '["Hydrolase"]'}
    )


def test_confirmed_nuclear_receptor_keeps_empty_subgroup() -> None:
    frame, ec = _synthetic_partial_ec_row(TargetSchemaV37, 2)
    row = frame.assign(
        **NUCLEAR_RECEPTOR_MEMBERSHIP,
        iuphar_target_id="27",
        effective_source="iuphar_normalized",
        iuphar_subclasses='["Nuclear hormone receptors"]',
        target_subgroup=None,
        target_subclass_evidence=_subclass_evidence(
            ec,
            reason="direct_provider_family_type",
            source="GtoPdb",
            release="2026.3.1",
            scope="target",
            provider_target_id="27",
        ),
    )
    projected = row.assign(**project_effective_subclass(row.iloc[0].to_dict()))
    data = projected.iloc[0].to_dict()
    assert data["effective_subclasses"] == '["Nuclear receptor"]'
    assert valid_effective_subclasses(data)
    assert not valid_effective_subclasses(
        {**data, "effective_subclasses": '["Hydrolase"]'}
    )
    bare = {"effective_class": "Receptor", "target_id": "CHEMBL204"}
    assert not projects_effective_subclass(bare)
    assert (
        project_effective_subclass(
            {
                **bare,
                "target_subclass_evidence": data["target_subclass_evidence"],
            }
        ).get("effective_subclasses")
        is None
    )


def test_reviewed_channel_replays_and_rejects_foreign_identity() -> None:
    row = {
        "target_id": "CHEMBL4169",
        "effective_class": "Ion Channel",
        "component_accessions": '["P07293"]',
        "primary_component_id": 5025,
        "target_subclass_status": "unassigned",
        "iuphar_subclasses": "[]",
        "target_subclass_evidence": _subclass_evidence(
            {
                "target_id": "CHEMBL4169",
                "taxon": "9986",
                "component_id": "5025",
                "accession": "P07293",
                "entity": "SINGLE PROTEIN",
                "status": "unassigned",
                "sources": [],
            },
            reason="source_unavailable",
        ),
    }
    projected = {**row, **project_effective_subclass(row)}
    assert projected["effective_subclasses"] == '["Voltage-gated ion channels"]'
    assert valid_effective_subclasses(projected)
    assert not valid_effective_subclasses(
        {**projected, "effective_subclasses": '["Hydrolase"]'}
    )
    foreign = {
        **row,
        "target_subclass_evidence": _subclass_evidence(
            {
                "target_id": "CHEMBL4169",
                "taxon": "9606",
                "component_id": "5025",
                "accession": "P07293",
                "entity": "SINGLE PROTEIN",
                "status": "unassigned",
                "sources": [],
            },
            reason="source_unavailable",
        ),
    }
    assert project_effective_subclass(foreign)["effective_subclasses"] == (
        '["Unresolved ion channel subclass"]'
    )


def test_gpcr_branch_requires_scoped_review_and_normalizes_alias(monkeypatch) -> None:
    assert normalize_registry_subclass("GPCR") == GPCR_LABEL
    review = SubclassReview("P24530", "76", "9606", "GPCR", ("PMID:1",))
    monkeypatch.setattr(
        "bioetl.domain.normalization.target_parent_subclass_guard.GPCR_REVIEWS",
        {"CHEMBL1785": review},
    )
    row = {
        "target_id": "CHEMBL1785",
        "effective_class": "Receptor",
        "component_accessions": '["P24530"]',
        "primary_component_id": 76,
        "target_subclass_status": "unassigned",
        "iuphar_subclasses": "[]",
        "target_subclass_evidence": _subclass_evidence(
            {
                "target_id": "CHEMBL1785",
                "taxon": "9606",
                "component_id": "76",
                "accession": "P24530",
                "entity": "SINGLE PROTEIN",
                "status": "unassigned",
                "sources": [],
            },
            reason="source_unavailable",
        ),
    }
    assert projects_effective_subclass(row)
    projected = {**row, **project_effective_subclass(row)}
    assert projected["effective_subclasses"] == f'["{GPCR_LABEL}"]'
    evidence = json.loads(projected["target_subclass_evidence"])["effective_subclass"]
    assert evidence["reason"] == "reviewed_component_family"
    assert evidence["references"] == ["PMID:1"]
    wrong = {
        **row,
        "component_accessions": '["P11172"]',
    }
    assert not projects_effective_subclass(wrong)
    foreign_parent = {**row, "effective_class": "Ion Channel"}
    assert gpcr_decision(
        foreign_parent, json.loads(row["target_subclass_evidence"])
    ) == ("", "unresolved", "source_unavailable", (), None, None)
    assert gpcr_decision(row, {}) == ("", "unresolved", "unassigned", (), None, None)
    with pytest.raises(ValueError, match="not projectable"):
        select_projected_parent(
            {"effective_class": "Other Protein Target"},
            {"reason": "source_unavailable"},
        )


def test_malformed_unprojected_labels_are_rejected() -> None:
    assert not unprojected_labels_match(
        {"effective_subclasses": "not-json", "iuphar_subclasses": "[]"}
    )
    assert not unprojected_labels_match(
        {
            "effective_subclasses": '[" Hydrolase"]',
            "iuphar_subclasses": '[" Hydrolase"]',
        }
    )
    assert not unprojected_labels_match(
        {"effective_subclasses": '[""]', "iuphar_subclasses": '[""]'}
    )
    assert not unprojected_labels_match(
        {
            "effective_subclasses": '["Nuclear receptor"]',
            "iuphar_subclasses": '["Nuclear receptor"]',
        }
    )
    assert unprojected_labels_match(
        {"effective_subclasses": None, "iuphar_subclasses": None}
    )


def test_accepted_reference_stays_frozen_when_the_copy_changes() -> None:
    adapter = IupharTargetClassificationAdapter(
        load_review_profile(), table_contract="3.7.0"
    )
    raw = next(
        json.loads(line)
        for line in Path(
            "tests/fixtures/iuphar/target-classification-rf002/business.jsonl"
        )
        .read_text(encoding="utf-8")
        .splitlines()
        if json.loads(line)["target_id"] == "CHEMBL1785"
    )
    item = TargetClassificationInput("chembl.target:CHEMBL1785", raw)
    result = adapter.classify_batch(
        (item,), run_id="rf116", run_started_at="2026-12-20T00:00:00+00:00"
    ).results[0]
    accepted = dict(result.projection)
    row = {**raw, **accepted}
    assert row["target_id"] == "CHEMBL1785"
    assert valid_effective_subclasses(row, accepted=accepted)
    adapter.verify_candidate_decision(
        item, result, "rf116", "2026-12-20T00:00:00+00:00"
    )
    mutated = {**row, "effective_subclasses": '["Hydrolase"]'}
    evidence = json.loads(str(mutated["target_subclass_evidence"]))
    evidence["reason"] = "forged"
    mutated["target_subclass_evidence"] = serialize_json_canonical(evidence)
    assert accepted["effective_subclasses"] == row["effective_subclasses"]
    assert not valid_effective_subclasses(mutated)
    assert not valid_effective_subclasses(mutated, accepted=accepted)
    bad = replace(
        result,
        projection={**result.projection, "effective_subclasses": '["Hydrolase"]'},
    )
    with pytest.raises(ValueError, match="invalid candidate target decision"):
        adapter.verify_candidate_decision(
            item, bad, "rf116", "2026-12-20T00:00:00+00:00"
        )


@pytest.mark.parametrize("schema", _SCHEMAS)
def test_deleted_effective_subclasses_column_is_rejected(schema) -> None:
    original = _unprojected(schema, "Receptor")
    schema.validate(original)
    with pytest.raises(_SCHEMA_ERROR):
        schema.validate(original.drop(columns=["effective_subclasses"]))

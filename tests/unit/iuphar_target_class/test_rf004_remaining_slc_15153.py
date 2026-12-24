"""RF-004 remaining SLC scalars after admitted RF-003 decisions."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.infrastructure.adapters.iuphar import IupharTargetClassificationAdapter
from bioetl.domain.normalization.target_owner_rf003 import qualify_owner_review
from bioetl.infrastructure.adapters.iuphar.candidate_cascade import (
    load_candidate_cascade,
)
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile

pytestmark = pytest.mark.unit
_TIME = "2026-12-24T00:00:00Z"
_SLC = {
    "CHEMBL2865": {
        "pref_name": "Sodium/hydrogen exchanger 1",
        "organism": "Oryctolagus cuniculus",
        "taxonomy_id": 9986,
        "accession": "P23791",
        "component_id": 1195,
        "subgroup": None,
    },
    "CHEMBL3770": {
        "pref_name": "Sodium/hydrogen exchanger 2",
        "organism": "Oryctolagus cuniculus",
        "taxonomy_id": 9986,
        "accession": "P50482",
        "component_id": 2087,
        "subgroup": None,
    },
    "CHEMBL3313": {
        "pref_name": "Vesicular acetylcholine transporter",
        "organism": "Tetronarce californica",
        "taxonomy_id": 7787,
        "accession": "P81721",
        "component_id": 1633,
        "subgroup": None,
    },
    "CHEMBL4271": {
        "pref_name": "Synaptic vesicular amine transporter",
        "organism": "Bos taurus",
        "taxonomy_id": 9913,
        "accession": "Q27963",
        "component_id": 2590,
        "subgroup": "SLC18",
    },
}


def _forms() -> dict[str, dict[str, object]]:
    rows = [
        json.loads(line)
        for line in Path("reports/evidence/15158/identity-forms.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line
    ]
    return {str(row["target_id"]): row for row in rows}


def _row(target_id: str) -> dict[str, object]:
    spec = _SLC[target_id]
    name = spec["pref_name"]
    accession = spec["accession"]
    component = spec["component_id"]
    row: dict[str, object] = {
        "target_type": "SINGLE PROTEIN",
        "target_id": target_id,
        "entity_id": f"chembl:{target_id}",
        "pref_name": name,
        "organism": spec["organism"],
        "taxonomy_id": spec["taxonomy_id"],
        "component_accessions": json.dumps([accession]),
        "primary_component_id": component,
        "target_ec_numbers": "unknown",
        "target_components": json.dumps(
            {
                "accession": accession,
                "component_description": name,
                "component_id": component,
                "component_type": "PROTEIN",
                "relationship": "SINGLE PROTEIN",
                "target_component_synonyms": [
                    {"component_synonym": name, "syn_type": "UNIPROT"}
                ],
            }
        ),
    }
    form = _forms().get(target_id)
    if form is not None:
        row["component_descriptions"] = form["component_descriptions"]
        row["pref_name"] = form["pref_name"]
    return row


@pytest.fixture(scope="module")
def adapters():
    profile = load_review_profile()
    candidate = load_candidate_cascade(Path("configs/reference/iuphar"), profile)
    return {
        "v37": IupharTargetClassificationAdapter(profile, table_contract="3.7.0"),
        "v4": IupharTargetClassificationAdapter(
            profile, table_contract="4.0.0", candidate_cascade=candidate
        ),
        "candidate": candidate,
    }


def _classify(adapter, target_id: str):
    return adapter.classify_record(
        _row(target_id),
        input_row_id=target_id,
        run_id="rf004-slc",
        run_started_at=_TIME,
    ).projection


@pytest.mark.parametrize(
    "target_id", ["CHEMBL2865", "CHEMBL3313", "CHEMBL3770", "CHEMBL4271"]
)
def test_v4_remaining_slc_fills_working_scalar_without_changing_iuphar(
    adapters, target_id
):
    spec = _SLC[target_id]
    original = _classify(adapters["v37"], target_id)
    result = adapters["v4"].classify_record(
        _row(target_id),
        input_row_id=target_id,
        run_id="rf004-slc",
        run_started_at=_TIME,
    )
    projection = result.projection
    assert original["effective_class"] == projection["effective_class"] == "Transporter"
    assert projection["target_working_subclass"] == "SLC"
    assert json.loads(projection["effective_subclasses"]) == ["SLC"]
    assert projection["target_subgroup"] == spec["subgroup"]
    assert all(
        projection[field] == original[field]
        for field in original
        if field.startswith("iuphar_") or field == "decision_status"
    )
    if target_id not in {"CHEMBL2865", "CHEMBL3770"}:
        row = {**_row(target_id), **projection}
        assert valid_effective_subclasses(row, projection_version="1.2.0")
    if target_id in {"CHEMBL2865", "CHEMBL3770"}:
        assert original["target_working_subclass"] is None
        review = adapters["candidate"].reviews[target_id]
        verdict, reason = qualify_owner_review(review)
        evidence = json.loads(projection["target_subclass_evidence"])
        assert verdict == "APPLY"
        assert reason == "OWNER_DECISION_ADMITTED"
        assert evidence["owner_review_disposition"]["formal_verdict"] == "APPLY"
        assert evidence["owner_review_disposition"]["disposition"] == "CONFLICT_HOLD"
        assert evidence["owner_review_hold"]["blocked_evidence"] == [
            review.request.evidence_hash
        ]
        assert projection["target_working_subclass"] == "SLC"


def test_15154_15158_overlap_is_enumerated_after_admitted_rf003(adapters):
    with Path("reports/evidence/15154/cohort-140.csv").open(encoding="utf8") as stream:
        keys = sorted(
            row["target_id"]
            for row in csv.DictReader(stream)
            if row["route"] == "owner_15158"
        )
    assert len(keys) == len(set(keys)) == 71
    digest = hashlib.sha256("".join(key + "\n" for key in keys).encode()).hexdigest()
    assert digest == "bc7eb2923e50378f5f70db5e42118d32a24f0ab6697937355cfe3022857c8821"
    reviews = adapters["candidate"].reviews
    held = [key for key in keys if key in reviews]
    assert len(held) == 71
    assert all(qualify_owner_review(reviews[key])[0] == "APPLY" for key in held)

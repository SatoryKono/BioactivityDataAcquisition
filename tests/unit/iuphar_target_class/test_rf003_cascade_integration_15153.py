"""Admit merged RF-003 verdicts before cascade and reconcile the 71-ID overlap."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from bioetl.domain.normalization.target_candidate_policy import CandidatePolicy
from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.normalization.target_owner_rf003 import qualify_owner_review
from bioetl.infrastructure.adapters.iuphar import IupharTargetClassificationAdapter
from bioetl.infrastructure.adapters.iuphar.candidate_cascade import (
    load_candidate_cascade,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_human_admission import (
    human_owner_qualification,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_refusal import (
    project_qualified_owner,
)
from iuphar_target_class.cascade_catalog import Catalog
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile

from tests.unit.iuphar_target_class.test_owner_rf003_qualification import (
    _RF112,
    _baseline_row,
    _forms,
    _reviews,
)

pytestmark = pytest.mark.unit
_TIME = "2026-12-24T00:00:00Z"
_OVERLAP_SHA256 = "bc7eb2923e50378f5f70db5e42118d32a24f0ab6697937355cfe3022857c8821"
_CANDIDATE = Path("configs/reference/iuphar")
_ROOT = _CANDIDATE / "candidate-v4"


def _overlap_ids() -> list[str]:
    with Path("reports/evidence/15154/cohort-140.csv").open(encoding="utf8") as stream:
        keys = sorted(
            row["target_id"]
            for row in csv.DictReader(stream)
            if row["route"] == "owner_15158"
        )
    digest = hashlib.sha256("".join(key + "\n" for key in keys).encode()).hexdigest()
    assert len(keys) == len(set(keys)) == 71
    assert digest == _OVERLAP_SHA256
    return keys


def _form_business(form: dict[str, object]) -> dict[str, object]:
    synonyms = form["synonyms"]
    assert isinstance(synonyms, list)
    genes = [
        str(item["component_synonym"])
        for item in synonyms
        if isinstance(item, dict) and item.get("syn_type") == "GENE_SYMBOL"
    ]
    proteins = [
        str(item["component_synonym"])
        for item in synonyms
        if isinstance(item, dict) and item.get("syn_type") == "UNIPROT"
    ]
    codes = form["ec_codes"]
    assert isinstance(codes, list)
    return {
        "target_type": "SINGLE PROTEIN",
        "target_id": form["target_id"],
        "entity_id": f"chembl:{form['target_id']}",
        "pref_name": form["pref_name"],
        "taxonomy_id": int(str(form["taxon"])),
        "organism": "fixture",
        "component_accessions": json.dumps([form["accession"]]),
        "component_descriptions": form["component_descriptions"],
        "primary_component_id": int(str(form["component_id"])),
        "target_ec_numbers": "|".join(str(code) for code in codes) if codes else None,
        "target_gene_synonyms": "|".join(genes) if genes else None,
        "target_protein_synonyms": "|".join(proteins) if proteins else None,
        "target_components": json.dumps(
            {
                "accession": form["accession"],
                "component_id": int(str(form["component_id"])),
                "component_type": form["component_type"],
                "relationship": form["relationship"],
                "target_component_synonyms": synonyms,
                "component_description": form["component_description"],
            }
        ),
    }


@pytest.fixture(scope="module")
def runtime():
    profile = load_review_profile()
    candidate = load_candidate_cascade(_CANDIDATE, profile)
    catalog = Catalog.load(
        (_ROOT / "cascade-v1.jsonl").read_bytes(),
        CandidatePolicy((_ROOT / "admission-v1.json").read_bytes()),
    )
    return {
        "candidate": candidate,
        "catalog": catalog,
        "v37": IupharTargetClassificationAdapter(profile, table_contract="3.7.0"),
        "v4": IupharTargetClassificationAdapter(
            profile, table_contract="4.0.0", candidate_cascade=candidate
        ),
    }


def test_signed_15158_overlap_applies_admitted_owner_before_cascade(runtime):
    policy, raw, reviews = _reviews()
    forms = _forms()
    keys = _overlap_ids()
    applied = Counter()
    with human_owner_qualification(raw, policy) as scope:
        for key in keys:
            review = reviews[key]
            assert qualify_owner_review(review) == ("APPLY", "OWNER_DECISION_ADMITTED")
            row = _baseline_row(review, forms[key], policy)
            owner = project_qualified_owner(runtime["candidate"], row, composite=False)
            assert owner is not None
            after = {**row, **owner}
            evidence = json.loads(str(after["target_subclass_evidence"]))
            assert "owner_admission" in evidence
            disposition = scope.dispositions["target_gold"][key]
            assert disposition["disposition"] == "APPLY"
            curated_row = after
            cascaded = runtime["candidate"].project(curated_row, composite=False)
            after = {**after, **cascaded}
            assert after["decision_status"] == review.request.previous_decision_status
            assert after["iuphar_class"] == review.request.iuphar_class
            if review.request.operation == "ANNOTATE_ACTIVITY":
                assert after["target_working_subclass"] == (
                    review.request.previous_working_subclass
                )
            else:
                assert after["target_working_subclass"] == review.approved_label
                labels = json.loads(str(after["effective_subclasses"]))
                assert (
                    runtime["catalog"].canonical_pair_disposition(
                        after["effective_class"],
                        after["target_working_subclass"],
                        labels,
                    )
                    == "COMPATIBLE_PAIR"
                )
            assert valid_effective_subclasses(
                after,
                projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
                owner_layer="target_gold",
            )
            applied[review.request.operation] += 1
    assert sum(applied.values()) == 71


def test_live_v4_overlap_keeps_nullable_when_before_state_is_stale(runtime):
    forms = _forms()
    keys = _overlap_ids()
    outcomes = Counter()
    for key in keys:
        business = _form_business(forms[key])
        original = (
            runtime["v37"]
            .classify_record(
                business, input_row_id=key, run_id="overlap-live", run_started_at=_TIME
            )
            .projection
        )
        projection = (
            runtime["v4"]
            .classify_record(
                business, input_row_id=key, run_id="overlap-live", run_started_at=_TIME
            )
            .projection
        )
        assert all(
            projection[field] == original[field]
            for field in original
            if field.startswith("iuphar_") or field == "decision_status"
        )
        evidence = json.loads(str(projection["target_subclass_evidence"]))
        disposition = evidence.get("owner_review_disposition", {})
        outcomes[str(disposition.get("disposition") or "UNQUALIFIED")] += 1
        assert "owner_admission" not in evidence
        assert projection["target_working_subclass"] is None
        assert evidence["owner_review_hold"]["blocked_evidence"]
        assert evidence["candidate_step8"]["decision"] == "preserve_nullable"
    assert outcomes == {"CONFLICT_HOLD": 71}


def test_qualified_stale_owner_hold_passes_candidate_verify(runtime):
    policy, raw, _reviews_by_id = _reviews()
    forms = _forms()
    key = _overlap_ids()[0]
    business = _form_business(forms[key])
    item = TargetClassificationInput(key, business)
    with human_owner_qualification(raw, policy) as scope:
        result = runtime["v4"].classify_record(
            business, input_row_id=key, run_id="overlap-verify", run_started_at=_TIME
        )
        evidence = json.loads(str(result.projection["target_subclass_evidence"]))
        assert evidence["owner_review_disposition"]["disposition"] == "CONFLICT_HOLD"
        assert result.projection["target_working_subclass"] is None
        assert key in scope.sealed["target_silver"]
        runtime["v4"].verify_candidate_decision(
            item, result, "overlap-verify", _TIME
        )
        physical = {**business, **result.projection}
        assert valid_effective_subclasses(
            physical,
            projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
            owner_layer="target_silver",
        )
    with pytest.raises(ValueError, match="invalid candidate target decision"):
        runtime["v4"].verify_candidate_decision(
            item, result, "overlap-verify", _TIME
        )


def test_qualified_composite_hold_accepts_prefixed_chembl_identity(runtime):
    policy, raw, _reviews_by_id = _reviews()
    forms = _forms()
    key = _overlap_ids()[0]
    business = _form_business(forms[key])
    adapter = IupharTargetClassificationAdapter(
        load_review_profile(),
        table_contract="4.0.0",
        joined_ec_sources=True,
        candidate_cascade=runtime["candidate"],
    )
    with human_owner_qualification(raw, policy):
        result = adapter.classify_record(
            business,
            input_row_id=f"chembl.target:{key}",
            run_id="composite-hold",
            run_started_at=_TIME,
        )
        physical = {**business, **result.projection}
        for name in (
            "target_type",
            "taxonomy_id",
            "primary_component_id",
            "target_components",
            "component_descriptions",
            "component_accessions",
        ):
            physical[f"chembl.target.{name}"] = physical.pop(name)
        for name, value in result.projection.items():
            physical[f"chembl.target.{name}"] = value
        physical.pop("chembl.target.target_components")
        assert valid_effective_subclasses(
            physical,
            accepted=result.projection,
            projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
            owner_layer="composite_silver_classification_projection",
        )
        stale = {**physical, "chembl.target.taxonomy_id": 10090}
        assert not valid_effective_subclasses(
            stale,
            accepted=result.projection,
            projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
            owner_layer="composite_silver_classification_projection",
        )


@pytest.mark.parametrize("key", sorted(_RF112))
def test_adapter_rf112_preserves_qualified_hold_or_reject(runtime, key):
    _, _, reviews = _reviews()
    forms = _forms()
    review = reviews[key]
    verdict, reason = qualify_owner_review(review)
    assert verdict in {"HOLD", "REJECT"}
    business = _form_business(forms[key])
    original = (
        runtime["v37"]
        .classify_record(
            business, input_row_id=key, run_id="rf112", run_started_at=_TIME
        )
        .projection
    )
    projection = (
        runtime["v4"]
        .classify_record(
            business, input_row_id=key, run_id="rf112", run_started_at=_TIME
        )
        .projection
    )
    assert all(
        projection[field] == original[field]
        for field in original
        if field.startswith("iuphar_") or field == "decision_status"
    )
    evidence = json.loads(str(projection["target_subclass_evidence"]))
    hold = evidence["owner_review_hold"]
    assert hold["reason"] == reason
    assert hold["review_status"] in {verdict, "IDENTITY_HOLD"}
    assert hold["blocked_evidence"] == [review.request.evidence_hash]
    if original["target_working_subclass"] is None:
        assert projection["target_working_subclass"] is None
        assert evidence["candidate_step8"]["decision"] == "preserve_nullable"
    else:
        assert (
            projection["target_working_subclass"] == original["target_working_subclass"]
        )

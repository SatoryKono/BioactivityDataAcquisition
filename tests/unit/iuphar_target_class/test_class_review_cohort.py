"""RF-001 screening cohort. A deferred label conveys no biological approval."""

from __future__ import annotations

import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from iuphar_target_class.effective_policy import CLASS_REVIEW_CANDIDATE_VERSION
from tests.unit.iuphar_target_class.class_review_helpers import (
    classify_rows,
    load_review_profile,
)

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).resolve().parents[3]
_COHORT = _ROOT / "tests/fixtures/iuphar/target-classification-rf001"
_REVIEW = _ROOT / "configs/reference/iuphar/2026.3.1/reviewed-inputs.json"
_MANIFEST_SHA256 = "aa7dc8c82707a13a29321f9ae20de49e5e7304603c9b79ba460a532bc2784750"


def _cohort() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    manifest = (_COHORT / "manifest.json").read_bytes()
    assert sha256(manifest).hexdigest() == _MANIFEST_SHA256
    meta = json.loads(manifest)
    data = (_COHORT / "cases.jsonl").read_bytes()
    assert sha256(data).hexdigest() == meta["cases_sha256"]
    return meta, [json.loads(line) for line in data.splitlines()]


def test_frozen_selection_and_pending_review() -> None:
    meta, cases = _cohort()
    assert meta["biological_accuracy_accepted"] is False
    assert meta["decision"] == "pending_independent_review"
    assert (
        len({c["target_id"] for c in cases}) == len(cases) == meta["case_count"] == 133
    )
    assert Counter(c["legacy_class"] for c in cases) == {
        "Receptor.Nuclear receptor": 87,
        "Enzyme.Isomerase": 23,
        "Ion Channel": 3,
        "Receptor": 20,
    }
    # Lexically sorted four-field keys, tab-separated with one LF per row.
    keys = [
        f"{c['target_id']}\t{c['taxon']}\t{c['accession']}\t{c['component_id']}\n"
        for c in cases
    ]
    assert sha256("".join(keys).encode()).hexdigest() == (
        "083844af3bb1f38a75fab66542ac7929109584ce75fd1a001d2bbadc1068312c"
    )
    reviewed = _REVIEW.read_bytes()
    assert sha256(reviewed).hexdigest() == meta["reviewed_inputs_sha256"]
    manual = {
        (r["target_chembl_id"], r["taxon"], r["primary_uniprot"]): r["effective_class"]
        for r in json.loads(reviewed)["local_classes"]
        if r["origin"] == "manual_review"
    }
    for case in cases:
        key = case["target_id"], case["taxon"], case["accession"]
        if case["legacy_class"] == "Receptor":
            assert key not in manual
            name = case["name"].casefold()
            assert (
                "ryanodine" in name
                or "receptor-bound" in name
                or set(case["go"]).intersection(meta["selection"]["keyword_go_screen"])
            ), key
        else:
            assert manual[key] == case["legacy_class"]
            terms = [meta["go_functions"][go] for go in case["go"]]
            if manual[key] == "Enzyme.Isomerase":
                assert not any("isomerase activity" in term for term in terms), key
            if manual[key] == "Ion Channel":
                assert not any("channel activity" in term for term in terms), key


def _business(case: dict[str, Any], meta: dict[str, Any]) -> dict[str, object]:
    """Reconstruct the identified single protein without passing any prior decision."""
    return {
        **meta["fixed_input"],
        "target_id": case["target_id"],
        "pref_name": case["name"],
        "taxonomy_id": case["taxon"],
        "primary_component_id": case["component_id"],
        "component_accessions": [case["accession"]],
        "target_gene_synonyms": case.get("target_gene_synonyms"),
        "target_protein_synonyms": case.get("target_protein_synonyms"),
        "target_components": [
            {
                "component_id": case["component_id"],
                "accession": case["accession"],
                "component_type": "PROTEIN",
                "relationship": "SINGLE PROTEIN",
                "component_description": case.get("component_form", case["name"]),
                "target_component_xrefs": [
                    {
                        "xref_src_db": "GoFunction",
                        "xref_id": go,
                        "xref_name": meta["go_functions"][go],
                    }
                    for go in case["go"]
                ],
            }
        ],
    }


def test_candidate_withholds_all_disputed_local_assignments() -> None:
    meta, cases = _cohort()
    profile = load_review_profile()
    assert profile.profile_sha256 == meta["profile_sha256"]
    assert profile.rules_version == meta["legacy_rules_version"]
    assert profile.matching_policy_version == meta["matching_policy_version"]
    assert CLASS_REVIEW_CANDIDATE_VERSION == meta["candidate_rules_version"]
    inputs = [_business(c, meta) for c in cases]
    baseline = classify_rows(profile, inputs, profile.rules_version)
    candidate = classify_rows(profile, inputs, CLASS_REVIEW_CANDIDATE_VERSION)
    for case, old, new in zip(cases, baseline, candidate, strict=True):
        target = case["target_id"]
        before, after = old.result, new.result
        assert before.input_row_id == after.input_row_id == target
        assert before.effective_class == case["legacy_class"], target
        source = "keyword_rule" if case["legacy_class"] == "Receptor" else "local_rule"
        assert before.effective_source == source, target
        assert before.match_status == after.match_status == case["match_status"], target
        assert after.candidate_target_ids == before.candidate_target_ids, target
        assert after.input_validation_status == "valid", target
        assert after.matched_target_id is None and after.iuphar_class is None, target
        assert after.decision_status == "requires_review", target
        assert case["hold"] in after.conflict_codes, target
        assert after.local_class is None and after.local_status != "supported", target
        assert after.effective_class is None and after.effective_source == "none", (
            target
        )

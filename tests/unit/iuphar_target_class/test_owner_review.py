"""Offline RF-003 checks against distinct committed inputs and the authority matrix."""

from __future__ import annotations

import csv
from hashlib import sha256
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest

from bioetl.domain.normalization import target_owner_review as owner
from bioetl.domain.normalization.target_candidate_policy import BASELINES
from bioetl.domain.normalization.target_classification_correction import (
    evaluate_correction,
    WorkingSubclassSync,
)
from bioetl.domain.normalization.target_classification_correction_policy import (
    check_supersession,
    check_precondition,
    matrix_row,
)
from tests.unit.iuphar_target_class import test_target_candidate_policy as fixtures

pytestmark = pytest.mark.unit
policy = fixtures.policy
review = fixtures.review
_SOURCE = Path("configs/reference/iuphar/candidate-v4/owner-decisions-v1.jsonl")
_RF112 = {
    "CHEMBL1641353",
    "CHEMBL1667666",
    "CHEMBL2364674",
    "CHEMBL2364679",
    "CHEMBL4295929",
    "CHEMBL4739666",
    "CHEMBL4888438",
    "CHEMBL5280",
    "CHEMBL5635",
    "CHEMBL6066827",
}


def _records(name):
    with (Path("reports/evidence") / name).open(
        encoding="utf-8-sig", newline=""
    ) as stream:
        return {r["target_id"]: r for r in csv.DictReader(stream)}


@pytest.mark.parametrize("layer", BASELINES)
def test_exact_registry_scope_and_matrix(policy, layer):
    records = owner.owner_reviews(_SOURCE.read_bytes(), policy, layer=layer)
    prior = _records("14804/decisions.csv")
    source = _records("14782/decisions-979.csv")
    assert len(records) == 979 and records.keys() == prior.keys() == source.keys()
    assert len({r.request.decision_id for r in records.values()}) == 979
    assert len({r.request.evidence_hash for r in records.values()}) == 979
    sync_ids = sorted(
        k for k, v in records.items() if isinstance(v.request, WorkingSubclassSync)
    )
    assert (
        sha256("".join(k + "\n" for k in sync_ids).encode()).hexdigest()
        == (
            "54a6e34657331522298a12da4c3269bdefa2821dd9b29db0f471de478d640a97"  # pragma: allowlist secret
        )
    )
    counts = Counter()
    for key, entry in records.items():
        req = entry.request
        assert req.snapshot_version == BASELINES[layer] + ":0"
        assert req.previous_class == req.proposed_class == source[key]["parent"]
        assert entry.approved_label == source[key]["approved_label"]
        for field in (
            "target_id",
            "entity_id",
            "taxon",
            "accession",
            "component_id",
            "form_sha256",
        ):
            assert getattr(req, field) == source[key][field]
        assert req.supersedes == prior[key]["decision_id"]
        assert entry.historical_reason == prior[key]["reason"]
        assert prior[key]["l2d_admission"] == "DENIED"
        assert check_supersession(req) is None
        assert req.review_status == "HOLD" and entry.reason
        assert req.approvals == {"owner"} and req.independent_conclusion is None
        refused = evaluate_correction(req, candidate=policy, row={}, layer=layer)
        assert not refused.allowed and refused.reason == "REVIEW_NOT_ADMITTED"
        counts[req.operation] += 1
        if isinstance(req, WorkingSubclassSync):
            assert req.previous_working_subclass is None
            assert (
                req.previous_subclasses
                == req.proposed_subclasses
                == {entry.approved_label}
            )
            assert req.proposed_working_subclass == entry.approved_label
        else:
            _, _, _, check, reason = matrix_row("L3A", req.operation)
            assert check_precondition(req, check, reason) is None
    assert counts == {
        "SYNC_WORKING_SUBCLASS": 646,
        "CORRECT_SUBCLASS": 157,
        "ANNOTATE_ACTIVITY": 168,
        "REFINE_FAMILY": 8,
    }


def test_multiple_group_activity_annotations_and_official_labels(policy):
    rows = owner.owner_reviews(_SOURCE.read_bytes(), policy, layer="target_gold")
    multi = [
        e
        for e in rows.values()
        if e.request.previous_working_subclass == "Multifunctional"
    ]
    assert all(
        e.request.operation == "ANNOTATE_ACTIVITY"
        and e.request.previous_subclasses == e.request.proposed_subclasses
        for e in multi
    )
    assert Counter(e.activity for e in multi) == {
        None: 55,
        "Transferase": 41,
        "Oxidoreductase": 23,
        "Isomerase": 19,
        "Hydrolase": 16,
        "Lyase": 9,
        "Ligase": 5,
    }
    assert sum(e.request.previous_status == "official" for e in rows.values()) == 35
    assert (
        sum(
            e.request.previous_status == "conflicting"
            and isinstance(e.request, WorkingSubclassSync)
            for e in rows.values()
        )
        == 61
    )
    assert rows["CHEMBL3255"].approved_label == "Basic leucine zipper domain TFs"


def test_prevent_identity_bypass_even_under_a_different_step(policy):
    rows = owner.owner_reviews(_SOURCE.read_bytes(), policy, layer="target_gold")
    held = {k: r for k, r in rows.items() if r.identity_status != "MATCHED_RF112"}
    assert set(held) == _RF112
    assert Counter(e.reason for e in held.values()) == {
        "UNIPROT_IDENTITY_HOLD": 6,
        "UNIPROT_IDMAPPING_ABSENT": 4,
    }
    assert {k for k, r in held.items() if r.activity} == {"CHEMBL1641353", "CHEMBL5635"}
    for entry in held.values():
        again = entry.request.evidence_hash
        independent = frozenset({again, "a" * 64})
        assert not entry.allows_evidence(again, independent=independent)
        assert not entry.allows_evidence("b" * 64, independent=independent)
        assert entry.allows_evidence("a" * 64, independent=independent)
        with pytest.raises(ValueError, match="Missing owner admission"):
            owner._selected(
                replace(entry, request=replace(entry.request, review_status="APPLY"))
            )


@pytest.mark.parametrize("status", ["APPLY", "REJECT", "HOLD"])
def test_no_edit_can_self_certify(policy, status):
    payload = _SOURCE.read_bytes().replace(b"HOLD", status.encode(), 1) + b" "
    with pytest.raises(ValueError, match="Unrecognized owner release"):
        owner.owner_reviews(payload, policy, layer="target_gold")


@pytest.mark.parametrize("status", ["APPLY", "REJECT", "HOLD"])
def test_only_bound_fixture_can_change_scalar(review, policy, monkeypatch, status):
    req, row = review
    req = replace(req, review_status=status)
    item = owner.OwnerReview(
        req, req.approved_label, "MATCHED_RF112", "fixture", "fixture", None
    )
    monkeypatch.setattr(
        owner, "owner_reviews", lambda *args, **kw: {req.target_id: item}
    )
    original = row.copy()
    rows = {req.target_id: row}
    with owner.admitted_owner_rows(
        b"", policy, layer="target_gold", originals=rows, candidates=rows
    ) as changes:
        if status == "APPLY":
            after = changes[req.target_id]
            assert after["target_working_subclass"] == req.approved_label
            assert after["target_subgroup"] is None and not item.blocked_evidence
            assert all(
                after[k] == v
                for k, v in row.items()
                if k.startswith("iuphar_") or k == "decision_status"
            )
        else:
            assert not changes and item.blocked_evidence == {req.evidence_hash}
    assert row == original
    for k in (
        "target_id",
        "entity_id",
        "primary_component_id",
        "component_descriptions",
        "taxonomy_id",
        "target_components",
        "effective_subclasses",
        "decision_status",
    ):
        with pytest.raises(ValueError):
            item.check_original({**row, k: "1"})

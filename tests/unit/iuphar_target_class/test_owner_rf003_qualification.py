"""Named RF-003 verdicts and baseline application for the 979 owner decisions."""

from __future__ import annotations

import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

import pytest

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_candidate_policy import CandidatePolicy
from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
    EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.normalization.target_family_subclass_catalog import (
    FAMILY_SUBCLASS_RELEASE,
    FAMILY_SUBCLASS_SNAPSHOT,
)
from bioetl.domain.normalization.target_owner_review import owner_reviews
from bioetl.domain.normalization.target_owner_rf003 import (
    qualification_ledger,
    qualification_sha256,
    qualify_owner_review,
)
from bioetl.infrastructure.adapters.iuphar.ec_projection import (
    ec_projection,
    prepare_ec_input,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_human_admission import (
    OWNER_QUALIFICATION_SHA256,
    human_owner_qualification,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_refusal import (
    project_qualified_owner,
)

pytestmark = pytest.mark.unit

_ROOT = Path("configs/reference/iuphar/candidate-v4")
_EVIDENCE = Path("reports/evidence/15158")
_FORMS = _EVIDENCE / "identity-forms.jsonl"
_LEDGER = _EVIDENCE / "qualification-ledger.jsonl"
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


class _Cascade:
    def __init__(self, reviews, policy) -> None:
        self.reviews = reviews
        self.composite_reviews = reviews
        self.resolver = type("Resolver", (), {"policy": policy})()

    def _review_for(self, row, *, composite: bool):
        return self.reviews.get(str(row.get("target_id")))

    def project_owner(self, row, *, composite: bool):
        from bioetl.domain.normalization.target_owner_projection import project_owner

        review = self._review_for(row, composite=composite)
        return project_owner(review, row, self.resolver.policy, composite=composite)


def _policy() -> CandidatePolicy:
    return CandidatePolicy((_ROOT / "admission-v1.json").read_bytes())


def _reviews():
    policy = _policy()
    raw = (_ROOT / "owner-decisions-v1.jsonl").read_bytes()
    return policy, raw, owner_reviews(raw, policy, layer="target_gold")


def _forms() -> dict[str, dict[str, object]]:
    rows = [
        json.loads(line)
        for line in _FORMS.read_text(encoding="utf-8").splitlines()
        if line
    ]
    return {str(row["target_id"]): row for row in rows}


def _baseline_row(review, form: dict[str, object], policy: CandidatePolicy) -> dict:
    req = review.request
    enzyme = (
        req.previous_working_subclass == "Multifunctional"
        or req.previous_class == "Enzyme"
    )
    evidence = {
        "target_id": req.target_id,
        "entity": req.entity,
        "component_id": req.component_id,
        "accession": req.accession,
        "taxon": req.taxon,
        "profile_sha256": policy.profile_sha256,
        "provider_target_id": None,
        "scope": "target",
        "release": FAMILY_SUBCLASS_RELEASE,
        "snapshot_id": FAMILY_SUBCLASS_SNAPSHOT,
        "source": None
        if req.previous_status == "unassigned"
        else ("BioETL reviewed EC" if enzyme else "BioETL"),
        "reason": (
            "source_unavailable" if req.previous_status == "unassigned" else "baseline"
        ),
        "rule_version": (
            "target-subclass-1.0.0"
            if req.previous_status == "unassigned"
            else (
                "enzyme-ec-subclasses-1.2.0"
                if enzyme
                else "target-local-subclass-1.0.0"
            )
        ),
    }
    labels = sorted(req.previous_subclasses)
    codes = form["ec_codes"]
    row = {
        "target_id": req.target_id,
        "entity_id": req.entity_id,
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": int(req.taxon),
        "primary_component_id": int(req.component_id),
        "component_accessions": json.dumps([req.accession]),
        "component_descriptions": form["component_descriptions"],
        "target_components": json.dumps(
            {
                "accession": req.accession,
                "component_id": int(req.component_id),
                "component_type": form["component_type"],
                "relationship": form["relationship"],
                "target_component_synonyms": form["synonyms"],
                "component_description": form["component_description"],
            }
        ),
        "pref_name": form["pref_name"],
        "target_ec_numbers": "|".join(codes) if codes else None,
        "target_class_profile_sha256": policy.profile_sha256,
        "iuphar_class": req.iuphar_class,
        "iuphar_subclasses": "[]",
        "iuphar_target_id": None,
        "iuphar_match_status": None,
        "target_subgroup": None,
        "decision_status": req.previous_decision_status,
        "effective_class": req.previous_class,
        "effective_source": "local_rule",
        "target_working_subclass": req.previous_working_subclass,
        "target_subclass_status": req.previous_status,
        "effective_subclasses": serialize_json_canonical(labels) if labels else "[]",
        "target_subclass_evidence": serialize_json_canonical(evidence),
        "effective_subclass_projection_version": EFFECTIVE_SUBCLASS_V4_VERSION,
        EFFECTIVE_SUBCLASS_V4_POLICY_FIELD: EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
    }
    if enzyme or codes:
        row = {**row, **prepare_ec_input(row, joined=False)}
        row.update(ec_projection(row))
    row["effective_class"] = req.previous_class
    row["effective_subclasses"] = serialize_json_canonical(labels) if labels else "[]"
    row["target_working_subclass"] = req.previous_working_subclass
    row["target_subclass_status"] = req.previous_status
    row["decision_status"] = req.previous_decision_status
    row["iuphar_class"] = req.iuphar_class
    return row


def test_named_verdicts_cover_all_owner_decisions() -> None:
    _, _, reviews = _reviews()
    verdicts = Counter(qualify_owner_review(review)[0] for review in reviews.values())
    assert len(reviews) == 979
    assert verdicts == {"APPLY": 848, "HOLD": 127, "REJECT": 4}
    assert qualification_sha256(reviews) == OWNER_QUALIFICATION_SHA256
    assert _LEDGER.read_bytes() == qualification_ledger(reviews)
    assert qualify_owner_review(reviews["CHEMBL3255"]) == (
        "APPLY",
        "OWNER_DECISION_ADMITTED",
    )
    assert reviews["CHEMBL3255"].approved_label == "Basic leucine zipper domain TFs"
    assert qualify_owner_review(reviews["CHEMBL5725068"]) == (
        "HOLD",
        "ADR_066_CONFLICTING_ACTIVITY_NAME",
    )
    multifunctional = [
        review
        for review in reviews.values()
        if review.request.previous_working_subclass == "Multifunctional"
        and review.activity is not None
    ]
    assert len(multifunctional) == 113
    assert all(
        review.request.operation == "ANNOTATE_ACTIVITY" for review in multifunctional
    )
    for key in _RF112:
        verdict, reason = qualify_owner_review(reviews[key])
        assert verdict in {"HOLD", "REJECT"}
        assert reason in {"UNIPROT_IDENTITY_HOLD", "UNIPROT_IDMAPPING_ABSENT"}
    first = json.loads(_LEDGER.read_text(encoding="utf-8").splitlines()[0])
    assert {
        "previous_class",
        "previous_subclasses",
        "decision_id",
        "supersedes",
        "roles",
        "verdict",
    } <= first.keys()


def test_baseline_application_syncs_chemb3255_and_blocks_rf112() -> None:
    policy, raw, reviews = _reviews()
    forms = _forms()
    assert set(forms) == set(reviews)
    applied = Counter()
    cascade = _Cascade(reviews, policy)
    with human_owner_qualification(raw, policy) as scope:
        for key, review in reviews.items():
            form = forms[key]
            assert (
                sha256(str(form["component_descriptions"]).encode()).hexdigest()
                == review.request.form_sha256
            )
            row = _baseline_row(review, form, policy)
            sealed = project_qualified_owner(cascade, row, composite=False) or {}
            after = {**row, **sealed}
            disposition = scope.dispositions["target_gold"][key]
            verdict = qualify_owner_review(review)[0]
            applied[(verdict, disposition["disposition"])] += 1
            assert after["decision_status"] == review.request.previous_decision_status
            assert after["iuphar_class"] == review.request.iuphar_class
            assert after["iuphar_subclasses"] == "[]"
            if review.request.previous_working_subclass == "Multifunctional":
                assert after["target_working_subclass"] == "Multifunctional"
            if verdict == "APPLY":
                assert disposition["disposition"] == "APPLY"
                assert disposition["supersedes"] == review.request.decision_id
                assert disposition["formal_verdict"] == "APPLY"
                assert valid_effective_subclasses(
                    after,
                    projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
                    owner_layer="target_gold",
                )
            else:
                evidence = json.loads(str(after["target_subclass_evidence"]))
                assert evidence["owner_review_hold"]["blocked_evidence"] == [
                    review.request.evidence_hash
                ]
                assert disposition["formal_verdict"] == verdict
                assert disposition["blocked_evidence"] == [review.request.evidence_hash]
        control = reviews["CHEMBL3255"]
        row = _baseline_row(control, forms["CHEMBL3255"], policy)
        row["target_subgroup"] = "stale"
        sealed = project_qualified_owner(cascade, row, composite=False)
        assert sealed is not None
        assert sealed["target_working_subclass"] == "Basic leucine zipper domain TFs"
        assert sealed["target_subgroup"] is None
    assert applied[("APPLY", "APPLY")] == 848
    assert applied[("HOLD", "HOLD")] == 55
    assert applied[("HOLD", "CONFLICT_HOLD")] == 66
    assert applied[("HOLD", "IDENTITY_HOLD")] == 6
    assert applied[("REJECT", "IDENTITY_HOLD")] == 4


def test_stale_before_state_does_not_restore_owner_label() -> None:
    policy, raw, reviews = _reviews()
    forms = _forms()
    review = reviews["CHEMBL3255"]
    row = _baseline_row(review, forms["CHEMBL3255"], policy)
    row["effective_subclasses"] = "[]"
    cascade = _Cascade(reviews, policy)
    with human_owner_qualification(raw, policy) as scope:
        sealed = project_qualified_owner(cascade, row, composite=False) or {}
        after = {**row, **sealed}
        disposition = scope.dispositions["target_gold"]["CHEMBL3255"]
    assert disposition["disposition"] == "CONFLICT_HOLD"
    assert after["target_working_subclass"] is None
    evidence = json.loads(str(after["target_subclass_evidence"]))
    assert evidence["owner_review_hold"]["blocked_evidence"] == [
        review.request.evidence_hash
    ]


def test_historical_owner_evidence_bytes_are_unchanged() -> None:
    expected = {
        "reports/evidence/14804/decisions.csv": (
            "255167c7d473d4e3948a8149ef7f43f81c72d016f6ce2e395ebb941428d91094"
        ),
        "reports/evidence/14808/README.md": (
            "5df290c218bd7da18682a5b895d20e259fd5e0d58b0df3c17f421c0e1c39cb42"
        ),
        "configs/reference/iuphar/candidate-v4/owner-decisions-v1.jsonl": (
            "f2ac082aecc470344e11dec4d7bc8966b8b998ef2fbadf73ad02a362f7aeb76e"
        ),
    }
    for name, digest in expected.items():
        raw = Path(name).read_bytes().replace(b"\r\n", b"\n")
        assert sha256(raw).hexdigest() == digest

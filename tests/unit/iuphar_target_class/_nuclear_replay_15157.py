"""Reproduce RF-001 from the frozen Target Delta tables and the two offline adapters."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
from deltalake import DeltaTable

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from bioetl.domain.normalization.target_candidate_policy import (
    BASELINES,
    CANDIDATE_SHA256,
    CandidatePolicy,
)
from bioetl.domain.normalization.target_classification_correction import (
    evaluate_correction,
)
from bioetl.domain.normalization.target_classification_correction_contract import (
    CANDIDATE_RULES_VERSION,
    CandidateCorrection,
)
from bioetl.infrastructure.adapters.iuphar.adapter import (
    IupharTargetClassificationAdapter,
)
from iuphar_target_class.identity_channels import candidate_business_fields
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile

EVIDENCE = Path("reports/evidence")
CANDIDATE = Path("configs/reference/iuphar/candidate-v4")


def _load(name):
    with (EVIDENCE / name).open(encoding="utf-8-sig", newline="") as stream:
        records = list(csv.DictReader(stream))
    by_id = {r["target_id"]: r for r in records}
    assert len(records) == len(by_id)
    return by_id


def _source(output, layer, keys):
    table = DeltaTable(str(output / layer / "chembl/target"), version=0)
    pin = json.loads((EVIDENCE / "15101/passport.json").read_bytes())["tables"][
        "target_" + layer
    ]
    assert table.metadata().id == pin["delta_id"] == BASELINES["target_" + layer]
    arrow = table.to_pyarrow_table()
    assert (
        arrow.num_rows == pin["rows"] == pc.count_distinct(arrow["target_id"]).as_py()
    )
    selected = arrow.filter(
        pc.is_in(arrow["target_id"], value_set=pa.array(sorted(keys)))
    )
    assert selected.num_rows == len(keys)
    return {row["target_id"]: row for row in selected.to_pylist()}


def _classify(silver, version):
    adapter = IupharTargetClassificationAdapter(
        load_review_profile(), table_contract=version
    )
    batch = adapter.classify_batch(
        tuple(
            TargetClassificationInput(key, candidate_business_fields(row))
            for key, row in silver.items()
        ),
        run_id="rf001-15157",
        run_started_at="2026-12-22T00:00:00+00:00",
    )
    return {result.input_row_id: dict(result.projection) for result in batch.results}


def _review(policy, old, fresh, assignment):
    """Reject reuse of the historical inference. No authority to alter the source."""
    key = old["target_id"]
    proof = json.loads(old["target_subclass_evidence"])
    component = json.loads(old["target_components"])
    assert proof["target_id"] == key
    assert proof["accession"] == component["accession"]
    assert proof["component_id"] == str(component["component_id"])
    assert assignment["uniprot"] in ("", proof["accession"])
    assert proof["owner_cascade_15101"]["basis"] == assignment["basis"]
    evidence_hash = hashlib.sha256(
        json.dumps(assignment, sort_keys=True).encode()
    ).hexdigest()
    same_parent = old["effective_class"] == fresh["effective_class"]
    request = CandidateCorrection(
        decision_id=f"RF001:{key}",
        profile="L3A",
        operation="CORRECT_SUBCLASS" if same_parent else "CORRECT_PARENT",
        target_id=key,
        entity_id=old["entity_id"],
        component_id=proof["component_id"],
        taxon=proof["taxon"],
        accession=proof["accession"],
        entity=old["target_type"],
        form_sha256=hashlib.sha256(old["component_descriptions"].encode()).hexdigest(),
        baseline_sha256=policy.baseline_sha256,
        candidate_sha256=CANDIDATE_SHA256,
        snapshot_version=BASELINES["target_gold"] + ":0",
        previous_class=old["effective_class"],
        previous_subclasses=frozenset(json.loads(old["effective_subclasses"])),
        previous_working_subclass=old["target_working_subclass"],
        previous_status=old["target_subclass_status"],
        previous_decision_status=old["decision_status"],
        proposed_class=fresh["effective_class"],
        proposed_subclasses=frozenset(json.loads(fresh["effective_subclasses"])),
        supersedes=None,
        rules_version=CANDIDATE_RULES_VERSION,
        evidence_hash=evidence_hash,
        independent_conclusion=None,
        approvals=frozenset(),
        iuphar_class=old["iuphar_class"],
        review_status="HOLD",
    )
    verdict = evaluate_correction(
        request, candidate=policy, row={**old, **fresh}, layer="target_gold"
    )
    assert not verdict.allowed and verdict.reason == "REVIEW_NOT_ADMITTED"
    return {
        "target_id": key,
        "component_id": proof["component_id"],
        "taxon": proof["taxon"],
        "accession": proof["accession"],
        "step": assignment["step"],
        "basis": assignment["basis"],
        "evidence_sha256": evidence_hash,
        "previous_class": old["effective_class"],
        "previous_subclasses": old["effective_subclasses"],
        "operation": request.operation,
        "baseline_write": request.review_status,
        "candidate_class": fresh["effective_class"],
        "candidate_subclasses": fresh["effective_subclasses"],
        "working": fresh["target_working_subclass"],
        "status": fresh["target_subclass_status"],
        "reason": "official_other"
        if fresh["iuphar_class"]
        else ("no_direct_membership" if same_parent else "unconfirmed_local_class"),
    }


def audit(output: Path):
    policy = CandidatePolicy((CANDIDATE / "admission-v1.json").read_bytes())
    ledger = _load("15101/regression.csv")
    selected = {
        k for k, r in ledger.items() if r["subclass_after"] == "Nuclear receptor"
    }
    assert len(selected) == 138
    locals_ = {
        r["target_chembl_id"]
        for r in json.loads((CANDIDATE / "nuclear-local-v1.json").read_bytes())[
            "local_classes"
        ]
    }
    assert len(locals_) == 87
    keys = locals_ | selected
    silver = _source(output, "silver", keys)
    gold = _source(output, "gold", keys)
    historical = _classify(silver, "3.7.0")
    candidate = _classify(silver, "4.0.0")
    owners = _load("14782/decisions-979.csv")
    assignments = _load("15051/assignments.csv")
    reviews = []
    for key in sorted(keys):
        old = gold[key]
        previous = historical[key]
        fresh = candidate[key]
        assert all(
            fresh[field] == value
            for field, value in previous.items()
            if field.startswith("iuphar_") or field == "decision_status"
        )
        if key in locals_:
            assert previous["local_class"] == "Receptor.Nuclear receptor"
            assert fresh["local_class"] == "Receptor.Nuclear hormone receptor"
        if key not in selected:
            continue
        assert old["effective_subclasses"] == '["Nuclear receptor"]'
        if key not in assignments:
            assert fresh["effective_class"] == "Receptor"
            assert fresh["effective_subclasses"] == '["Nuclear hormone receptor"]'
            assert fresh["target_working_subclass"] == "Nuclear hormone receptors"
            continue
        assert fresh["effective_subclasses"] in ("[]", '["Other protein targets"]')
        review = _review(policy, old, fresh, assignments[key])
        reviews.append(
            {**review, "owner_label": owners.get(key, {}).get("approved_label")}
        )
    assert len(reviews) == 42
    return reviews


if __name__ == "__main__":
    import sys

    records = audit(Path(sys.argv[1]))
    with Path(sys.argv[2]).open("x", newline="", encoding="utf8") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=list(records[0]), lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(records)

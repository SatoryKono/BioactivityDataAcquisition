"""RF-004/RF-006 independent checks for #15153 on the current main registry."""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_cascade_contract import (
    CASCADE_CATALOG_SHA256,
    CASCADE_TERMINAL_STEP,
    COMPOSITE_CASCADE_STEPS,
    STANDALONE_CASCADE_STEPS,
)
from bioetl.infrastructure.adapters.iuphar import IupharTargetClassificationAdapter
from bioetl.infrastructure.adapters.iuphar.candidate_cascade import (
    INTEGRATION_REMAINDER_15158,
    load_candidate_cascade,
)
from iuphar_target_class.cascade_fallback import (
    Protein,
    cascade_steps,
    evidence_digest,
)
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile

pytestmark = pytest.mark.unit
_RF112 = (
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
)
_ROOT = Path("configs/reference/iuphar")
_TIME = "2026-12-24T00:00:00Z"


@pytest.fixture(scope="module")
def candidate():
    return load_candidate_cascade(_ROOT, load_review_profile())


def _row(target_id, component_id, taxon, accession, parent):
    return {
        "target_id": target_id,
        "primary_component_id": component_id,
        "taxonomy_id": taxon,
        "target_type": "SINGLE PROTEIN",
        "component_accessions": [accession],
        "effective_class": parent,
        "target_subclass_status": "unassigned",
        "target_working_subclass": None,
        "target_subclass_evidence": json.dumps({"reason": "source_unavailable"}),
        "decision_status": "resolved",
        "iuphar_class": None,
    }


def test_cascade_steps_split_standalone_and_composite() -> None:
    assert STANDALONE_CASCADE_STEPS == frozenset({1, 2, 3, 5})
    assert COMPOSITE_CASCADE_STEPS == frozenset({1, 2, 3, 4, 5, 6})
    assert cascade_steps(composite=False) == STANDALONE_CASCADE_STEPS | {
        CASCADE_TERMINAL_STEP
    }
    assert cascade_steps(composite=True) == COMPOSITE_CASCADE_STEPS | {
        CASCADE_TERMINAL_STEP
    }
    assert 4 not in cascade_steps(composite=False)
    assert 6 not in cascade_steps(composite=False)


def test_frozen_catalog_pin_and_batch_replay(candidate) -> None:
    raw = (_ROOT / "candidate-v4/cascade-v1.jsonl").read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(raw).hexdigest() == CASCADE_CATALOG_SHA256
    with Path("reports/evidence/15051/assignments.csv").open(encoding="utf8") as stream:
        frozen = [row for row in csv.DictReader(stream) if row["step"] == "7"]
    rows = [
        _row(item["target_id"], 1, 9606, item["uniprot"] or "fixture", item["parent"])
        for item in frozen
    ]
    expected = {item["target_id"]: item["subclass"] for item in frozen}
    assert len(expected) == 1694
    resolver = candidate.resolver
    for batch_size in (1, 100, 1000, len(rows)):
        for ordered in (rows, list(reversed(rows))):
            actual = {}
            for offset in range(0, len(ordered), batch_size):
                actual.update(
                    {
                        row["target_id"]: resolver.resolve(row, composite=False).label
                        for row in ordered[offset : offset + batch_size]
                    }
                )
            assert actual == expected


def test_standalone_ignores_uniprot_family_and_interpro(candidate) -> None:
    row = _row("CHEMBL99991", 1, 9606, "Q12345", "Enzyme")
    protein = Protein.from_entry(
        {
            "primaryAccession": "Q12345",
            "proteinDescription": {
                "recommendedName": {"ecNumbers": [{"value": "3.1.1.1"}]}
            },
        }
    )
    composite = candidate.resolver.resolve(row, composite=True, protein=protein)
    standalone = candidate.resolver.resolve(row, composite=False, protein=protein)
    assert composite is not None and composite.step == 2
    assert standalone is not None and standalone.step == 7


@pytest.mark.parametrize("key", _RF112)
def test_rf112_hold_keeps_reason_and_rejects_same_basis(candidate, key) -> None:
    review = candidate.reviews[key]
    assert review.request.review_status in {"HOLD", "REJECT"}
    assert review.blocked_evidence
    with Path("reports/evidence/14782/decisions-979.csv").open(encoding="utf8") as stream:
        source = next(row for row in csv.DictReader(stream) if row["target_id"] == key)
    row = _row(
        key,
        source["component_id"],
        source["taxon"],
        source["accession"],
        source["parent"],
    )
    unblocked = candidate.resolver.resolve(row, composite=False)
    assert unblocked is not None
    digest = evidence_digest(row, unblocked)
    blocked = review.blocked_evidence
    assert not review.allows_evidence(next(iter(blocked)), independent=blocked)
    assert not review.allows_evidence(digest, independent=frozenset({"b" * 64}))
    for composite in (False, True):
        projection = candidate.project(row, composite=composite)
        evidence = json.loads(projection["target_subclass_evidence"])
        assert "target_working_subclass" not in projection
        assert evidence["owner_review_hold"]["reason"] == review.reason
        assert evidence["owner_review_hold"]["blocked_evidence"] == sorted(blocked)
        assert evidence["candidate_step8"]["reason"] == "OWNER_REVIEW_HOLD"
        assert (
            candidate.resolver.resolve(
                row, composite=composite, blocked=blocked, independent=blocked
            )
            is None
        )


def test_independent_evidence_can_admit_a_new_cascade_hit(candidate) -> None:
    key = "CHEMBL1667666"
    review = candidate.reviews[key]
    with Path("reports/evidence/14782/decisions-979.csv").open(encoding="utf8") as stream:
        source = next(row for row in csv.DictReader(stream) if row["target_id"] == key)
    row = {
        **_row(
            key,
            source["component_id"],
            source["taxon"],
            source["accession"],
            source["parent"],
        ),
        "target_ec_numbers": "3.1.1.1",
    }
    hit = candidate.resolver.resolve(row, composite=False)
    assert hit is not None and hit.step == 2
    digest = evidence_digest(row, hit)
    assert review.allows_evidence(digest, independent=frozenset({digest}))
    admitted = replace(candidate, independent_evidence={key: frozenset({digest})})
    projection = admitted.project(row, composite=False)
    assert projection["target_working_subclass"] == hit.label
    evidence = json.loads(projection["target_subclass_evidence"])
    assert evidence["owner_review_hold"]["reason"] == review.reason
    replay = replace(
        candidate, independent_evidence={key: frozenset({review.request.evidence_hash})}
    )
    held = replay.project(row, composite=False)
    assert "target_working_subclass" not in held


def _slc_input(target_id, name, accession, component, taxon, organism):
    return {
        "target_id": target_id,
        "pref_name": name,
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": taxon,
        "organism": organism,
        "primary_component_id": component,
        "component_accessions": json.dumps([accession]),
        "target_components": json.dumps(
            [
                {
                    "component_id": component,
                    "accession": accession,
                    "component_type": "PROTEIN",
                    "relationship": "SINGLE PROTEIN",
                    "component_description": name,
                }
            ]
        ),
    }


@pytest.mark.parametrize(
    ("row", "subgroup"),
    [
        (
            _slc_input(
                "CHEMBL2865",
                "Sodium/hydrogen exchanger 1",
                "P23791",
                1195,
                9986,
                "Oryctolagus cuniculus",
            ),
            None,
        ),
        (
            _slc_input(
                "CHEMBL3313",
                "Vesicular acetylcholine transporter",
                "P81721",
                1633,
                7787,
                "Tetronarce californica",
            ),
            None,
        ),
        (
            _slc_input(
                "CHEMBL3770",
                "Sodium/hydrogen exchanger 2",
                "P50482",
                2087,
                9986,
                "Oryctolagus cuniculus",
            ),
            None,
        ),
        (
            _slc_input(
                "CHEMBL4271",
                "Synaptic vesicular amine transporter",
                "Q27963",
                2590,
                9913,
                "Bos taurus",
            ),
            "SLC18",
        ),
    ],
)
def test_remaining_slc_and_chembl4271_regression(candidate, row, subgroup) -> None:
    adapter = IupharTargetClassificationAdapter(
        load_review_profile(),
        table_contract="4.0.0",
        candidate_cascade=candidate,
    )
    projection = adapter.classify_record(
        row, input_row_id=row["target_id"], run_id="rf004-slc", run_started_at=_TIME
    ).projection
    assert projection["effective_class"] == "Transporter"
    assert projection["target_working_subclass"] == "SLC"
    assert json.loads(projection["effective_subclasses"]) == ["SLC"]
    assert valid_effective_subclasses(
        {**row, **projection}, projection_version="1.2.0"
    )
    if row["target_id"] in {"CHEMBL2865", "CHEMBL3770"}:
        hold = json.loads(projection["target_subclass_evidence"])["owner_review_hold"]
        assert hold["reason"] == "MISSING_L3A_ADMISSION"
    if subgroup is not None:
        assert projection["target_subgroup"] == subgroup
    legacy = IupharTargetClassificationAdapter(
        load_review_profile(), table_contract="3.7.0"
    ).classify_record(
        row, input_row_id=row["target_id"], run_id="rf004-slc", run_started_at=_TIME
    ).projection
    assert projection["decision_status"] == legacy["decision_status"]
    assert {
        key: projection[key] for key in projection if key.startswith("iuphar_")
    } == {key: legacy[key] for key in legacy if key.startswith("iuphar_")}


def test_named_309_and_approved_registers_are_recomputed(candidate) -> None:
    with Path("reports/evidence/15153/rf004-baseline-audit.csv").open(
        encoding="utf8"
    ) as stream:
        gold = [
            row
            for row in csv.DictReader(stream)
            if row["layer"] == "gold" and row["route"] == "RF004_RESIDUAL"
        ]
    assert len(gold) == 309
    assert {row["target_subclass_status"] for row in gold} <= {"official", "local"}
    assert sum(row["target_subclass_status"] == "official" for row in gold) == 305
    assert sum(row["target_subclass_status"] == "local" for row in gold) == 4
    assert any(row["target_id"] == "CHEMBL1075094" for row in gold)
    for row in gold:
        assert (
            candidate.resolver.catalog.nonliteral_relationship(
                row["effective_class"],
                row["target_working_subclass"],
                json.loads(row["effective_subclasses"]),
                ec_status=row["ec_assignment_status"],
            )
            == row["relationship"]
        )
    root = Path("reports/evidence/15153/control-criterion-v1")
    control = {
        row["target_id"]
        for row in csv.DictReader(
            (root / "control-incompatible-or-unadmitted-27.csv").open(encoding="utf8")
        )
    }
    full = {
        row["target_id"]
        for row in csv.DictReader(
            (root / "full-incompatible-or-unadmitted-383.csv").open(encoding="utf8")
        )
    }
    assert len(control) == 27 and control <= full and len(full) == 383


def test_integration_remainder_after_15158_is_explicit() -> None:
    assert INTEGRATION_REMAINDER_15158 == (
        "admitted_owner_decisions",
        "independent_evidence_packets",
        "adapter_order_after_15158",
        "overlap_71_reconciliation",
    )

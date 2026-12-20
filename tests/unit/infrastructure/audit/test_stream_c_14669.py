"""TC-RF-221 coverage arithmetic, residual ledger and method accounting."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from bioetl.infrastructure.audit import stream_c_class_audit as audit

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[4]
EVIDENCE = ROOT / "reports/evidence/target-gold-v13"
REGISTRY = EVIDENCE / "rf006d-coverage-residual.json"


def _rows(name: str) -> list[dict[str, str]]:
    with (EVIDENCE / name).open(encoding="utf-8-sig", newline="") as stream:
        return [dict(row) for row in csv.DictReader(stream)]


def _registry() -> dict[str, object]:
    return dict(json.loads(REGISTRY.read_text(encoding="utf-8")))


def test_measured_coverage_is_reproduced() -> None:
    coverage = _registry()["coverage"]
    assert coverage["denominator"] == 9142
    assert coverage["concrete"] == 5525
    assert coverage["non_concrete"] == 3617
    assert coverage["minimum"] == 8228
    assert coverage["shortfall"] == 2703
    assert coverage["met"] is False
    assert coverage["numerator"] < coverage["required_numerator"]


def test_role_only_labels_are_not_counted_as_concrete() -> None:
    sensitivity = _registry()["role_sensitivity"]
    assert sensitivity["status"] == "MEASURED"
    assert sensitivity["role_only"] == 9
    assert sensitivity["concrete_excluding_role_only"] == 5516
    assert len(sensitivity["role_only_ids"]) == 9


def test_residual_ledger_assigns_one_primary_cause_per_target() -> None:
    payload = _registry()
    rows = _rows("rf006d-coverage-residual.csv")
    assert len(rows) == payload["residual_total"] == 3617
    assert len({row["target_id"] for row in rows}) == 3617
    causes: dict[str, int] = {}
    for row in rows:
        assert row["primary_cause"]
        causes[row["primary_cause"]] = causes.get(row["primary_cause"], 0) + 1
    assert causes == payload["residual_by_primary_cause"]
    assert sum(causes.values()) == 3617


def test_residual_ledger_matches_the_tracked_ledger() -> None:
    tracked = _rows("rf005c-remaining.csv")
    rows = _rows("rf006d-coverage-residual.csv")
    assert {row["target_id"] for row in tracked} == {row["target_id"] for row in rows}
    for tracked_row, row in zip(tracked, rows, strict=False):
        assert tracked_row["target_id"] == row["target_id"]


def test_every_method_contributes_each_target_once() -> None:
    payload = _registry()
    rows = _rows("rf006d-coverage-residual.csv")
    union: set[str] = set()
    for row in rows:
        members = [m for m in row["method_membership"].split("|") if m]
        assert len(members) == len(set(members))
        if members:
            union.add(row["target_id"])
    assert len(union) == payload["method_union"]
    proposals = {
        row["target_id"]
        for row in rows
        if row["method_membership"] == "residual_proposals"
    }
    approvals = {
        row["target_id"]
        for row in rows
        if "approval_registry" in row["method_membership"]
    }
    assert proposals <= approvals


def test_ceiling_stays_below_the_threshold() -> None:
    payload = _registry()
    ceiling = payload["ceiling_if_every_method_lands"]
    assert ceiling == 5525 + payload["method_union"]
    assert ceiling == 7165
    assert 10 * ceiling < 9 * 9142
    assert payload["shortfall_to_threshold"] == 1063
    assert payload["ceiling_coverage"] == pytest.approx(0.783745, rel=1e-6)


def test_threshold_boundary_is_exact() -> None:
    below = audit.concrete_coverage(
        {f"CHEMBL{index}": ["Hydrolase"] for index in range(8227)},
        allowed={"Hydrolase"},
    )
    assert below["met"] is False
    assert below["shortfall"] == 1
    exact = audit.concrete_coverage(
        {f"CHEMBL{index}": ["Hydrolase"] for index in range(8228)},
        allowed={"Hydrolase"},
    )
    assert exact["met"] is True
    assert exact["non_concrete"] == 914


def test_role_label_is_never_a_concrete_subclass() -> None:
    labels = {
        "CHEMBL1": ["Regulatory enzyme subunit"],
        "CHEMBL2": ["Hydrolase", "Regulatory enzyme subunit"],
    }
    report = audit.concrete_coverage(labels, allowed={"Hydrolase"})
    assert report["concrete"] == 1


def test_generic_and_unresolved_labels_are_not_concrete() -> None:
    labels = {
        "CHEMBL1": ["Other protein targets"],
        "CHEMBL2": ["Unresolved enzyme subclass"],
        "CHEMBL3": [],
    }
    report = audit.concrete_coverage(labels, allowed={"Other protein targets"})
    assert report["concrete"] == 1

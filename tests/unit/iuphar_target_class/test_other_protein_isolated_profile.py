"""Isolated profile controls for the 536 Other Protein Target HOLD cohort."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_subclass_reviews import OTHER_PROTEIN_REVIEWS
from iuphar_target_class.other_protein_isolated_profile import (
    SCOPE_FIELDS,
    isolated_local_assignment,
)

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[3]
_LEDGER = json.loads(
    (_ROOT / "reports/evidence/14875/integration.json").read_bytes()
)
_CONTROLS = _LEDGER["regression"]["synthetic_controls"]
_HISTORICAL = {
    "CHEMBL1250349": "Basic helix-loop-helix (BHLH) TFs",
    "CHEMBL2311237": "High Mobility Group (HMG) proteins",
    "CHEMBL4630804": "Ataxin proteins",
    "CHEMBL4680035": "TEAD (transcriptional enhanced associate domain) transcription factors",
    "CHEMBL5045": "STAT transcription factors",
}


def test_two_passport_controls_assign_local_term_and_keep_official_label() -> None:
    assert [item["input"]["target_id"] for item in _CONTROLS] == ["TEST-1", "TEST-2"]
    assert _CONTROLS[0]["input"]["taxon"] == 9913
    assert _CONTROLS[1]["input"]["official"] == "GENERAL_OFFICIAL"
    for control in _CONTROLS:
        result = isolated_local_assignment(
            control["input"], control["test_permission"]
        )
        assert result == {
            **control["output"],
            "accepted_gain": 0,
        }
        assert result["official"] == control["input"]["official"]


@pytest.mark.parametrize("field", SCOPE_FIELDS)
@pytest.mark.parametrize("index", [0, 1])
def test_scope_substitution_refuses_the_control(field: str, index: int) -> None:
    control = _CONTROLS[index]
    permission = deepcopy(control["test_permission"])
    permission[field] = "substituted"
    assert isolated_local_assignment(control["input"], permission) is None
    row = deepcopy(control["input"])
    row[field] = "substituted"
    assert isolated_local_assignment(row, control["test_permission"]) is None


@pytest.mark.parametrize("index", [0, 1])
def test_missing_role_or_domain_alone_refuses_the_control(index: int) -> None:
    control = _CONTROLS[index]
    without_role = deepcopy(control["test_permission"])
    without_role.pop("role_evidence")
    assert isolated_local_assignment(control["input"], without_role) is None
    domain_only = deepcopy(control["test_permission"])
    domain_only["role_evidence"] = False
    domain_only["domain"] = "IPR000000"
    assert isolated_local_assignment(control["input"], domain_only) is None


def test_unconfirmed_parent_refuses_assignment() -> None:
    control = _CONTROLS[0]
    row = deepcopy(control["input"])
    permission = deepcopy(control["test_permission"])
    row["parent"] = "unconfirmed"
    permission["parent"] = "unconfirmed"
    assert isolated_local_assignment(row, permission) is None


def test_synthetic_controls_are_absent_from_the_536_increment() -> None:
    rows = _LEDGER["rows"]
    ids = [row["target_id"] for row in rows]
    assert len(ids) == len(set(ids)) == 536
    assert "TEST-1" not in ids and "TEST-2" not in ids
    assert all(row["decision"] == "HOLD" for row in rows)
    assert all(row["increment"] == 0 and row["write"] is False for row in rows)
    assert _LEDGER["regression"]["historical"] == _HISTORICAL
    assert set(_HISTORICAL) == set(OTHER_PROTEIN_REVIEWS)
    assert set(_HISTORICAL).isdisjoint(ids)

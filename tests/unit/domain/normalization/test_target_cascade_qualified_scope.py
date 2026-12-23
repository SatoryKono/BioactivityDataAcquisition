"""Regression of the exact candidate V4 cascade scope at Composite finalization."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_cascade_validation import (
    valid_cascade_projection,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
    EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
)

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module", params=[0, 1])
def candidate(request):
    fixture = Path(
        "tests/fixtures/iuphar/target-classification-rf117/cascade-qualified-two.json"
    )
    source = json.loads(fixture.read_bytes())["rows"][request.param]
    evidence = json.loads(source["target_subclass_evidence"])
    row = {
        **source,
        EFFECTIVE_SUBCLASS_V4_POLICY_FIELD: EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
        "iuphar_target_id": evidence["provider_target_id"],
    }
    assert evidence["candidate_cascade"]["step"] in (3, 7)
    assert row["chembl.target.target_id"] == evidence["target_id"]
    return row, evidence


def test_exact_native_qualified_scope_matches_the_cascade(candidate):
    row, evidence = candidate
    assert "target_id" not in row
    assert valid_cascade_projection(row, evidence)
    assert valid_cascade_projection(
        {**row, "target_id": evidence["target_id"]}, evidence
    )


def test_candidate_scope_refuses_disagreement_or_missing_identity(candidate):
    row, evidence = candidate
    assert not valid_cascade_projection({**row, "target_id": "CHEMBL1"}, evidence)
    assert not valid_cascade_projection(
        {**row, "chembl.target.target_id": "CHEMBL1"}, evidence
    )
    standalone = {
        key: value for key, value in row.items() if not key.startswith("chembl.target.")
    }
    assert not valid_cascade_projection(standalone, evidence)
    assert not valid_cascade_projection({**standalone, "target_id": None}, evidence)
    assert valid_cascade_projection(
        {**standalone, "target_id": evidence["target_id"]}, evidence
    )
    assert not valid_cascade_projection(
        {**standalone, "target_id": " CHEMBL1"}, evidence
    )

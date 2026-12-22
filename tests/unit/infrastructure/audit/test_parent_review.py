"""Checks for the historical RF-102 review matrix."""

from pathlib import Path
import pytest
from bioetl.infrastructure.audit.parent_review import (
    _flags,
    _history,
    _index,
    verify_parent_matrix,
)

pytestmark = pytest.mark.unit


def test_parent_685() -> None:
    result = verify_parent_matrix()
    assert result["status"] == "BLOCKED" and result["added"] == 685
    assert result["verdicts"] == {"SUPPORTED": 223, "HOLD": 461, "CONFLICT": 1}
    assert result["historical_parents"]["CHEMBL3708161"]["verdict"] == "CONFLICT"
    assert result["new_assignments"] == 0


def test_reject_unverified_bytes(tmp_path: Path) -> None:
    path = tmp_path / "approval.csv"
    path.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="SHA"):
        verify_parent_matrix(path, path)


def test_overlap_keeps_all_reasons() -> None:
    owner = {
        "target_id": "A",
        "component_id": "1",
        "uniprot_accession": "P12345",
        "taxon": "9606",
        "parent": "Enzyme",
        "decision_status_gold_v13": "requires_review",
        "review_conflict": "1",
        "review_decision": "FORM_HOLD",
    }
    parent = {
        "component_id": "1",
        "accession": "P12345",
        "taxonomy_id": "9606",
        "gold_parent": "Enzyme",
        "verdict": "HOLD",
        "gold_decision": "requires_review",
    }
    assert _history(owner, parent) == {
        "old_parent_hold",
        "requires_review76",
        "prior_reviews34",
        "history_FORM_HOLD",
    }
    with pytest.raises(ValueError, match="drift"):
        _history(owner, {**parent, "taxonomy_id": "10090"})


def test_no_silent_overwrite() -> None:
    row = {"target_id": "A", "flag": "unknown"}
    with pytest.raises(ValueError, match="duplicate"):
        _index([row, row], 2)
    with pytest.raises(ValueError, match="duplicate"):
        _flags([row, row], {"A": row})
    with pytest.raises(ValueError, match="fingerprint"):
        _flags([row], {"A": row})

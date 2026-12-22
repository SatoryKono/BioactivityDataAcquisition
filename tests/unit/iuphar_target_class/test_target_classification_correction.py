"""TC-RF-203 authority matrix and acceptance scenarios for class corrections."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_classification_correction import (
    AUTHORITY_MATRIX,
    OFFICIAL_PARENT_MISMATCH,
    OFFICIAL_PARENT_MISMATCH_COUNT,
    OPERATIONS,
    PARENT_CHANGE_COHORT_SIZE,
    PARENT_CHANGE_IDS_SHA256,
    RULES_VERSION,
    CorrectionRequest,
    evaluate_correction,
    matrix_rows_for,
    normalize_subclasses,
    official_fields_unchanged,
)

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
CATEGORY = (
    ROOT
    / "configs"
    / "reference"
    / "iuphar"
    / "l3a-correction"
    / "official-parent-mismatch-category.json"
)

_L3A_PARENT_ROLES = frozenset(
    {"owner", "scientific_reviewer", "independent_reviewer", "write_admission"}
)


def _request(**overrides: object) -> CorrectionRequest:
    base: dict[str, object] = {
        "decision_id": "dec-001",
        "profile": "L3A",
        "operation": "CORRECT_PARENT",
        "target_id": "CHEMBL1000",
        "component_id": "42",
        "taxon": "9606",
        "accession": "P12345",
        "entity": "SINGLE PROTEIN",
        "snapshot_version": "gold-v13",
        "previous_class": "Other Protein Target",
        "previous_subclasses": frozenset({"Other protein targets"}),
        "proposed_class": "Enzyme",
        "proposed_subclasses": frozenset({"Hydrolase"}),
        "supersedes": None,
        "rules_version": RULES_VERSION,
        "evidence_hash": "a" * 64,
        "independent_conclusion": "independent-ok",
        "approvals": _L3A_PARENT_ROLES,
        "iuphar_class": "Other Protein Target",
        "category": None,
        "review_status": None,
        "known_decision_ids": frozenset(),
        "supersession_edges": None,
        "mutate_official_fields": False,
    }
    base.update(overrides)
    return CorrectionRequest(**base)  # type: ignore[arg-type]


def test_authority_matrix_covers_declared_operations() -> None:
    covered = {operation for _, operation, *_ in AUTHORITY_MATRIX}
    assert "FILL_MISSING" in covered
    assert covered <= OPERATIONS
    assert matrix_rows_for("L2D") == (
        (
            "FILL_MISSING",
            frozenset({"write_admission"}),
            "previous_assignment_empty",
            "REFUSE_NONEMPTY_ASSIGNMENT",
        ),
    )


def test_normalize_subclasses_is_order_independent() -> None:
    assert normalize_subclasses(["B", "A", "B"]) == frozenset({"A", "B"})
    assert normalize_subclasses(None) == frozenset()


def test_l2d_fill_missing_positive() -> None:
    verdict = evaluate_correction(
        _request(
            profile="L2D",
            operation="FILL_MISSING",
            previous_class=None,
            previous_subclasses=frozenset(),
            proposed_class="Enzyme",
            proposed_subclasses=frozenset({"Hydrolase"}),
            independent_conclusion=None,
            approvals=frozenset({"write_admission"}),
        )
    )
    assert verdict.allowed and verdict.effect == "APPLY"


def test_l3a_signed_parent_correction_positive() -> None:
    verdict = evaluate_correction(_request())
    assert verdict.allowed
    assert verdict.reason == "APPLY"
    assert verdict.effect == "APPLY"


def test_l3a_subclass_correction_positive() -> None:
    verdict = evaluate_correction(
        _request(
            operation="CORRECT_SUBCLASS",
            proposed_class="Other Protein Target",
            proposed_subclasses=frozenset({"Basic helix-loop-helix (BHLH) TFs"}),
            approvals=frozenset(
                {"scientific_reviewer", "independent_reviewer", "write_admission"}
            ),
        )
    )
    assert verdict.allowed


def test_l3a_annotate_role_positive() -> None:
    verdict = evaluate_correction(
        _request(
            operation="ANNOTATE_ROLE",
            proposed_class="Other Protein Target",
            proposed_subclasses=frozenset({"Other protein targets"}),
            independent_conclusion=None,
            approvals=frozenset({"scientific_reviewer"}),
        )
    )
    assert verdict.allowed


@pytest.mark.parametrize(
    ("operation",),
    [
        ("CORRECT_PARENT",),
        ("CORRECT_SUBCLASS",),
        ("REFINE_FAMILY",),
        ("ANNOTATE_ROLE",),
        ("ANNOTATE_ACTIVITY",),
    ],
)
def test_l2d_refuses_non_fill_operations(operation: str) -> None:
    verdict = evaluate_correction(
        _request(
            profile="L2D",
            operation=operation,
            approvals=frozenset({"write_admission"}),
            independent_conclusion="x" if operation.startswith("CORRECT") else None,
        )
    )
    assert not verdict.allowed
    assert verdict.reason == "REFUSE_L2D_NON_FILL"


def test_l2d_refuses_fill_when_assignment_present() -> None:
    verdict = evaluate_correction(
        _request(
            profile="L2D",
            operation="FILL_MISSING",
            independent_conclusion=None,
            approvals=frozenset({"write_admission"}),
        )
    )
    assert not verdict.allowed
    assert verdict.reason == "REFUSE_NONEMPTY_ASSIGNMENT"


def test_refuses_stale_replay_without_supersession() -> None:
    verdict = evaluate_correction(
        _request(known_decision_ids=frozenset({"dec-001"}), supersedes=None)
    )
    assert not verdict.allowed
    assert verdict.reason == "STALE_REPLAY_WITHOUT_SUPERSESSION"


def test_refuses_supersession_cycle() -> None:
    verdict = evaluate_correction(
        _request(
            decision_id="dec-002",
            supersedes="dec-001",
            known_decision_ids=frozenset({"dec-001"}),
            supersession_edges={"dec-001": "dec-002"},
        )
    )
    assert not verdict.allowed
    assert verdict.reason == "SUPERSEDES_CYCLE"


def test_refuses_missing_owner_approval() -> None:
    verdict = evaluate_correction(
        _request(
            approvals=frozenset(
                {"scientific_reviewer", "independent_reviewer", "write_admission"}
            )
        )
    )
    assert not verdict.allowed
    assert verdict.reason == "MISSING_REQUIRED_APPROVAL"


def test_refuses_official_field_mutation() -> None:
    before = {
        "iuphar_class": "Other Protein Target",
        "iuphar_subclasses": '["Other protein targets"]',
        "iuphar_target_id": "1",
        "iuphar_match_status": "matched",
    }
    after = dict(before)
    after["iuphar_class"] = "Enzyme"
    assert not official_fields_unchanged(before, after)
    verdict = evaluate_correction(_request(mutate_official_fields=True))
    assert not verdict.allowed
    assert verdict.reason == "REFUSE_OFFICIAL_MUTATION"


def test_parent_change_with_review_hold_refused() -> None:
    for status in ("HOLD", "REJECT"):
        verdict = evaluate_correction(_request(review_status=status))
        assert not verdict.allowed
        assert verdict.reason == f"REVIEW_{status}"


def test_unknown_operation_refused() -> None:
    verdict = evaluate_correction(_request(operation="RENAME_CLASS"))
    assert not verdict.allowed
    assert verdict.reason == "UNKNOWN_OPERATION"


@pytest.mark.parametrize(
    ("overrides", "expected_reason"),
    [
        pytest.param({"profile": "UNKNOWN"}, "UNKNOWN_PROFILE", id="unknown-profile"),
        pytest.param({"target_id": ""}, "INCOMPLETE_IDENTITY_KEY", id="missing-target"),
        pytest.param(
            {"decision_id": ""}, "MISSING_DECISION_BINDING", id="missing-decision"
        ),
        pytest.param(
            {"snapshot_version": ""}, "MISSING_DECISION_BINDING", id="missing-snapshot"
        ),
        pytest.param(
            {"rules_version": ""}, "MISSING_RULES_OR_EVIDENCE", id="missing-rules"
        ),
        pytest.param(
            {"evidence_hash": ""}, "MISSING_RULES_OR_EVIDENCE", id="missing-evidence"
        ),
        pytest.param(
            {"rules_version": "obsolete"}, "STALE_RULES_VERSION", id="stale-rules"
        ),
        pytest.param(
            {"independent_conclusion": None},
            "MISSING_INDEPENDENT_CONCLUSION",
            id="missing-independent-conclusion",
        ),
    ],
)
def test_l3a_refuses_unbound_admission_evidence(
    overrides: dict[str, object], expected_reason: str
) -> None:
    """A signed parent correction still requires complete current evidence binding."""
    verdict = evaluate_correction(_request(**overrides))
    assert not verdict.allowed
    assert verdict.reason == expected_reason
    assert verdict.effect == "REFUSE"


def test_two_subclass_form_change_requires_atomic_parent_op() -> None:
    """Changing parent while altering two subclasses stays one CORRECT_PARENT."""
    verdict = evaluate_correction(
        _request(
            previous_subclasses=frozenset({"A", "B"}),
            proposed_subclasses=frozenset({"Hydrolase", "Lyase"}),
        )
    )
    assert verdict.allowed


def test_conflicting_duplicate_without_supersession_refused() -> None:
    verdict = evaluate_correction(
        _request(
            decision_id="dec-dup",
            known_decision_ids=frozenset({"dec-dup"}),
            supersedes=None,
        )
    )
    assert verdict.reason == "STALE_REPLAY_WITHOUT_SUPERSESSION"


def test_official_parent_mismatch_category_contract() -> None:
    payload = json.loads(CATEGORY.read_text(encoding="utf-8"))
    assert payload["category"] == OFFICIAL_PARENT_MISMATCH
    assert payload["parent_change_cohort_size"] == PARENT_CHANGE_COHORT_SIZE
    assert payload["official_mismatch_count"] == OFFICIAL_PARENT_MISMATCH_COUNT
    assert payload["parent_change_ids_sha256"] == PARENT_CHANGE_IDS_SHA256
    assert payload["policy"]["local_inference_mutates_official_fields"] is False
    assert payload["policy"]["candidate_match_authorizes_parent_correction"] is False
    assert payload["policy"]["l2d_corrections"] == 0
    assert payload["ids"] == []
    # Category rows remain reviewable under L3A without touching official fields.
    verdict = evaluate_correction(
        _request(category=OFFICIAL_PARENT_MISMATCH, mutate_official_fields=False)
    )
    assert verdict.allowed
    refused = evaluate_correction(
        _request(category=OFFICIAL_PARENT_MISMATCH, mutate_official_fields=True)
    )
    assert refused.reason == "REFUSE_OFFICIAL_MUTATION"


def test_signed_correction_supersession_applies() -> None:
    verdict = evaluate_correction(
        _request(
            decision_id="dec-002",
            supersedes="dec-001",
            known_decision_ids=frozenset({"dec-001"}),
            supersession_edges={"dec-001": None},
        )
    )
    assert verdict.allowed

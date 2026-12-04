"""Admission policy validation is fail-closed and does not grant acceptance."""

from __future__ import annotations

import copy

import pytest

from bioetl.infrastructure.adapters.iuphar.admission_policy import (
    validate_admission_policy,
)
from iuphar_target_class.reference_catalog import Limits

pytestmark = pytest.mark.unit


@pytest.fixture
def policy():
    return {
        "schema": "bioetl_iuphar_admission_policy",
        "schema_version": 1,
        "reviewer": "review-123",
        "methods": [
            {
                "name": "method-a",
                "scopes": ["human"],
                "max_error": 0.1,
                "confidence": 0.95,
                "min_support": 10,
                "statistical_method": "wilson",
            }
        ],
        "limits": {"max_records": 100, "max_candidates": 5},
    }


def test_valid_policy_returns_immutable_typed_values(policy):
    result = validate_admission_policy(policy)
    assert result.status == "UNSPECIFIED"
    assert result.reviewer == "review-123"
    assert result.methods[0].scopes == ("human",)
    assert result.limits == Limits(100, 5)
    assert result.limits.fingerprint == Limits(100, 5).fingerprint


def test_draft_is_explicit_and_needs_no_fictitious_reviewer(policy):
    policy["status"] = "DRAFT"
    policy["reviewer"] = None
    result = validate_admission_policy(policy)
    assert result.status == "DRAFT"
    assert result.reviewer is None


def test_approved_policy_requires_and_preserves_reviewer(policy):
    policy["status"] = "APPROVED"
    result = validate_admission_policy(policy)
    assert result.status == "APPROVED"
    assert result.reviewer == "review-123"


@pytest.mark.parametrize("reviewer", [None, "", " \t\n", 42])
def test_approved_policy_rejects_missing_or_blank_reviewer(policy, reviewer):
    policy.update(status="APPROVED", reviewer=reviewer)
    with pytest.raises(ValueError, match="reviewer must be a nonblank string"):
        validate_admission_policy(policy)


@pytest.mark.parametrize("status", [None, "approved", "REJECTED", 1, []])
def test_unknown_policy_status_rejected(policy, status):
    policy["status"] = status
    with pytest.raises(ValueError, match="unsupported admission policy status"):
        validate_admission_policy(policy)


@pytest.mark.parametrize(
    "field", ["schema", "schema_version", "reviewer", "methods", "limits"]
)
def test_missing_root_field_rejected(policy, field):
    del policy[field]
    with pytest.raises(ValueError):
        validate_admission_policy(policy)


@pytest.mark.parametrize(
    "field",
    ["name", "scopes", "max_error", "confidence", "min_support", "statistical_method"],
)
def test_missing_method_field_rejected(policy, field):
    del policy["methods"][0][field]
    with pytest.raises(ValueError):
        validate_admission_policy(policy)


@pytest.mark.parametrize(
    "field,value",
    [
        ("max_error", 0),
        ("max_error", 1),
        ("max_error", float("nan")),
        ("confidence", True),
        ("confidence", float("inf")),
        ("min_support", 0),
        ("min_support", True),
        ("scopes", []),
        ("scopes", [" "]),
        ("statistical_method", " "),
    ],
)
def test_invalid_method_parameters_rejected(policy, field, value):
    policy["methods"][0][field] = value
    with pytest.raises(ValueError):
        validate_admission_policy(policy)


@pytest.mark.parametrize("value", [0, -1, True, 1.5, None])
@pytest.mark.parametrize("field", ["max_records", "max_candidates"])
def test_invalid_limits_rejected(policy, field, value):
    policy["limits"][field] = value
    with pytest.raises(ValueError):
        validate_admission_policy(policy)


def test_duplicate_method_and_unknown_fields_rejected(policy):
    policy["methods"].append(copy.deepcopy(policy["methods"][0]))
    with pytest.raises(ValueError):
        validate_admission_policy(policy)
    policy["methods"].pop()
    policy["extra"] = True
    with pytest.raises(ValueError):
        validate_admission_policy(policy)

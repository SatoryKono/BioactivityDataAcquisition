"""Validate a reviewed, prequalification-only IUPHAR admission policy.

Validation establishes completeness, not biological acceptance or evidence
that the policy was fixed before qualification.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from iuphar_target_class.reference_catalog import Limits


@dataclass(frozen=True, slots=True)
class AdmissionMethod:
    name: str
    scopes: tuple[str, ...]
    max_error: float
    confidence: float
    min_support: int
    statistical_method: str


@dataclass(frozen=True, slots=True)
class AdmissionPolicy:
    reviewer: str | None
    methods: tuple[AdmissionMethod, ...]
    limits: Limits
    status: str


def _fields(value: object, expected: set[str], label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or set(value) != expected:
        raise ValueError(f"{label} must contain exactly {sorted(expected)}")
    return value


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a nonblank string")
    return value


def _probability(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    try:
        probability = float(value)
    except OverflowError as exc:
        raise ValueError(f"{label} must be a finite number") from exc
    if not (probability > 0.0 and probability < 1.0):
        raise ValueError(f"{label} must be between 0 and 1, exclusive")
    return probability


def validate_admission_policy(document: Mapping[str, object]) -> AdmissionPolicy:
    """Parse schema v1; reject incomplete or ambiguous policy documents."""
    fields = {"schema", "schema_version", "reviewer", "methods", "limits"}
    if "status" in document:
        fields.add("status")
    root = _fields(
        document,
        fields,
        "policy",
    )
    if (
        root["schema"] != "bioetl_iuphar_admission_policy"
        or type(root["schema_version"]) is not int
        or root["schema_version"] != 1
    ):
        raise ValueError("unsupported admission policy schema")
    status = root.get("status", "UNSPECIFIED")
    if not isinstance(status, str) or status not in {
        "DRAFT",
        "UNSPECIFIED",
        "APPROVED",
    }:
        raise ValueError("unsupported admission policy status")
    reviewer = (
        None
        if status == "DRAFT" and root["reviewer"] is None
        else _text(root["reviewer"], "reviewer")
    )
    raw_limits = _fields(root["limits"], {"max_records", "max_candidates"}, "limits")
    max_records = raw_limits["max_records"]
    max_candidates = raw_limits["max_candidates"]
    if type(max_records) is not int or type(max_candidates) is not int:
        raise ValueError("limits must be integers")
    limits = Limits(max_records, max_candidates)
    methods = _methods(root["methods"])
    return AdmissionPolicy(reviewer, methods, limits, status)


def _methods(raw_methods: object) -> tuple[AdmissionMethod, ...]:
    if not isinstance(raw_methods, list) or not raw_methods:
        raise ValueError("methods must be a nonempty list")
    methods = []
    names = set()
    for raw in raw_methods:
        item = _fields(
            raw,
            {
                "name",
                "scopes",
                "max_error",
                "confidence",
                "min_support",
                "statistical_method",
            },
            "method",
        )
        name = _text(item["name"], "method name")
        if name in names:
            raise ValueError("duplicate method name")
        names.add(name)
        scopes = item["scopes"]
        if not isinstance(scopes, list) or not scopes:
            raise ValueError("scopes must be a nonempty list")
        checked_scopes = tuple(_text(scope, "scope") for scope in scopes)
        if len(set(checked_scopes)) != len(checked_scopes):
            raise ValueError("duplicate scope")
        support = item["min_support"]
        if type(support) is not int or support < 1:
            raise ValueError("min_support must be a positive integer")
        methods.append(
            AdmissionMethod(
                name,
                checked_scopes,
                _probability(item["max_error"], "max_error"),
                _probability(item["confidence"], "confidence"),
                support,
                _text(item["statistical_method"], "statistical_method"),
            )
        )
    return tuple(methods)

"""Typed result shapes for read-only Stream C audits."""

from __future__ import annotations

from typing import TypedDict


class ParentSwitchCohort(TypedDict):
    """Already assigned parents that changed between operational and v13."""

    total: int
    groups: dict[str, int]
    ids: list[str]
    ids_sha256: str
    rows: list[dict[str, str]]


class ConflictCohort(TypedDict):
    """Gold conflict membership split into filled and residual parts."""

    total: int
    filled: int
    residual: int
    filled_ids: list[str]
    filled_ids_sha256: str
    residual_ids: list[str]
    residual_ids_sha256: str
    filled_parents: dict[str, int]
    codes: dict[str, list[str]]


class OtherProteinCohort(TypedDict):
    """Other Protein Target rows whose only basis is one evidence kind."""

    total: int
    groups: dict[str, list[str]]
    groups_sha256: dict[str, str]
    ids: list[str]
    ids_sha256: str
    extension_685: list[str]
    owner_parent_conflict: list[str]
    proposed_only: list[str]


class OrthologyCohort(TypedDict):
    """Donor, pair and recipient membership for cross-species transfer."""

    pairs: int
    donors: int
    recipients: int
    donor_sources: dict[str, int]
    donor_subclass: dict[str, int]
    recipient_outcomes: dict[str, int]
    donor_ids: list[str]
    recipient_ids: list[str]
    duplicate_pairs: list[str]
    transfer_allowed: int


class RouteCohort(TypedDict):
    """Appendix A route membership used by the L3A hand-offs."""

    total: int
    routes: dict[str, int]
    ids: list[str]
    ids_sha256: str
    parent_change_ids: list[str]
    parent_change_ids_sha256: str


class CoverageReport(TypedDict):
    """Concrete-subclass coverage against the 90 % threshold."""

    denominator: int
    concrete: int
    non_concrete: int
    minimum: int
    max_non_concrete: int
    met: bool
    numerator: int
    required_numerator: int
    shortfall: int

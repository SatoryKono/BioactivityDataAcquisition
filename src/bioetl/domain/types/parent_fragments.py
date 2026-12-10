"""Shared immutable values for the parent-fragment reference contract."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class FragmentCategory(StrEnum):
    """Disjoint dictionary categories, including explicitly unreviewed seeds."""

    WATER = "water"
    SOLVENTS = "solvents"
    PHARMACEUTICAL_SALTS = "pharmaceutical_salts"
    RETAINED_COUNTERIONS = "retained_counterions"
    UNREVIEWED_SALTS = "unreviewed_salts"


class FragmentRole(StrEnum):
    """Candidate roles, not evidence of the role in an individual record."""

    WATER = "water_candidate"
    SOLVENT = "solvent_candidate"
    COUNTERION = "counterion_candidate"
    PROTECTED = "protected_fragment"
    UNREVIEWED = "unreviewed_fragment"


class RemovalPolicy(StrEnum):
    """Document future eligibility without granting removal authority."""

    RETAIN = "retain"
    REQUIRES_ROLE_PROOF = "requires_role_proof"


@dataclass(frozen=True, slots=True)
class FragmentSource:
    """Identifiable versioned source and exact evidence locator."""

    url: str
    revision: str
    locator: str


@dataclass(frozen=True, slots=True)
class FragmentForm:
    """An explicitly allowed literal representation and its formal charge."""

    smiles: str
    formal_charge: int
    basis: str


@dataclass(frozen=True, slots=True)
class FragmentEntry:
    """Versioned candidate with an auditable, non-executable removal basis."""

    entry_id: str
    name: str
    version: str
    category: FragmentCategory
    role: FragmentRole
    forms: tuple[FragmentForm, ...]
    provenance: tuple[FragmentSource, ...]
    removal_policy: RemovalPolicy
    removal_conditions: tuple[str, ...]
    rationale: str
    warnings: tuple[str, ...]

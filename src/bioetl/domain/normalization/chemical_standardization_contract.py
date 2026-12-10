"""Pure contracts for chemical standardization and stereochemistry."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from bioetl.domain.pubchem_standardization_catalog import (
    PUBCHEM_CHEMICAL_STANDARDIZATION_POLICY_VERSION,
    PUBCHEM_CHEMICAL_STANDARDIZATION_STATUSES,
)
from bioetl.domain.types import JsonDict

ChemicalStandardizationStatus = Literal[
    "standardized",
    "partial",
    "invalid",
    "missing_structure",
]

CHEMICAL_STANDARDIZATION_POLICY_VERSION = (
    PUBCHEM_CHEMICAL_STANDARDIZATION_POLICY_VERSION
)
CHEMICAL_STANDARDIZATION_STATUSES: tuple[ChemicalStandardizationStatus, ...] = tuple(
    PUBCHEM_CHEMICAL_STANDARDIZATION_STATUSES
)


class StereochemistryStatus(StrEnum):
    """Outcome of an enabled stereochemistry request."""

    COMPUTED = "computed"
    ACHIRAL = "achiral"
    LIMIT_EXCEEDED = "limit_exceeded"
    INVALID_SMILES = "invalid_smiles"
    MISSING_STRUCTURE = "missing_structure"
    TOOLKIT_UNAVAILABLE = "toolkit_unavailable"


@dataclass(frozen=True, slots=True, kw_only=True)
class EnantiomerCountResult:
    """Counts within the admissible, fully enumerated set.

    P counts complete mirror pairs within the set, C counts chiral members,
    and A counts achiral members, including meso forms. A member's mirror
    outside the set does not form a counted pair. C equals 2P for a set
    closed under reflection. Selected (R)-2-butanol alone has P=0, C=1, A=0.
    """

    status: StereochemistryStatus
    policy_version: str
    enantiomer_pairs: int | None = None
    chiral_isomers: int | None = None
    achiral_isomers: int | None = None
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.status, StereochemistryStatus):
            raise TypeError("status must be a StereochemistryStatus")
        if not isinstance(self.policy_version, str) or not self.policy_version.strip():
            raise ValueError("policy_version is required")
        if not isinstance(self.warnings, tuple) or any(
            not isinstance(warning, str) for warning in self.warnings
        ):
            raise TypeError("warnings must be a tuple of strings")
        if self.status in (
            StereochemistryStatus.COMPUTED,
            StereochemistryStatus.ACHIRAL,
        ):
            self._validate_counts()
        elif any(
            count is not None
            for count in (
                self.enantiomer_pairs,
                self.chiral_isomers,
                self.achiral_isomers,
            )
        ):
            raise ValueError("An unavailable calculation requires null counts")

    def _validate_counts(self) -> None:
        pairs = self.enantiomer_pairs
        chiral = self.chiral_isomers
        achiral = self.achiral_isomers
        if pairs is None or chiral is None or achiral is None:
            raise ValueError("A completed calculation requires all three counts")
        if any(
            type(value) is not int or value < 0 for value in (pairs, chiral, achiral)
        ):
            raise ValueError("Counts must be non-negative integers")
        if 2 * pairs > chiral:
            raise ValueError("Each mirror pair requires two enumerated chiral members")
        if self.status is StereochemistryStatus.ACHIRAL:
            if chiral != 0 or achiral == 0:
                raise ValueError(
                    "An achiral result requires an achiral member and zero chiral members"
                )
        elif chiral == 0:
            raise ValueError("A computed result requires at least one chiral member")

    def to_payload(self) -> JsonDict:
        """Serialize the result with stable JSON status, warnings, and nulls."""
        return {
            "enantiomer_pairs": self.enantiomer_pairs,
            "chiral_isomers": self.chiral_isomers,
            "achiral_isomers": self.achiral_isomers,
            "status": self.status.value,
            "warnings": list(self.warnings),
            "policy_version": self.policy_version,
        }


__all__ = [
    "CHEMICAL_STANDARDIZATION_POLICY_VERSION",
    "CHEMICAL_STANDARDIZATION_STATUSES",
    "ChemicalStandardizationStatus",
    "EnantiomerCountResult",
    "StereochemistryStatus",
]

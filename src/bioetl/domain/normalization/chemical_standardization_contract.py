"""Pure contracts for chemical standardization and stereochemistry."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, cast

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


STEREOCHEMISTRY_COUNT_COLUMNS = (
    "enantiomer_pairs",
    "chiral_isomers",
    "achiral_isomers",
)
STEREOCHEMISTRY_METADATA_COLUMNS = (
    "stereochemistry_status",
    "stereochemistry_policy_version",
    "stereochemistry_input_source",
)
STEREOCHEMISTRY_COLUMNS = (
    *STEREOCHEMISTRY_COUNT_COLUMNS,
    *STEREOCHEMISTRY_METADATA_COLUMNS,
)


class StereochemistryStatus(StrEnum):
    """Outcome of an enabled stereochemistry request."""

    COMPUTED = "computed"
    ACHIRAL = "achiral"
    LIMIT_EXCEEDED = "limit_exceeded"
    INVALID_SMILES = "invalid_smiles"
    MISSING_STRUCTURE = "missing_structure"
    TOOLKIT_UNAVAILABLE = "toolkit_unavailable"


def _validate_warnings(warnings: tuple[str, ...]) -> None:
    if not isinstance(warnings, tuple) or any(
        not isinstance(warning, str) for warning in warnings
    ):
        raise TypeError("warnings must be a tuple of strings")


def _validate_metadata(
    status: StereochemistryStatus, policy_version: str, warnings: tuple[str, ...]
) -> None:
    if not isinstance(status, StereochemistryStatus):
        raise TypeError("status must be a StereochemistryStatus")
    if not isinstance(policy_version, str) or not policy_version.strip():
        raise ValueError("policy_version is required")
    _validate_warnings(warnings)


def _validated_counts(
    counts: tuple[int | None, int | None, int | None],
) -> tuple[int, int, int]:
    if None in counts:
        raise ValueError("A completed calculation requires all three counts")
    values = cast("tuple[int, int, int]", counts)
    if any(type(value) is not int or value < 0 for value in values):
        raise ValueError("Counts must be non-negative integers")
    return values


def _validate_count_status(
    status: StereochemistryStatus, counts: tuple[int, int, int]
) -> None:
    pairs, chiral, achiral = counts
    if 2 * pairs > chiral:
        raise ValueError("Each mirror pair requires two enumerated chiral members")
    if (status is StereochemistryStatus.ACHIRAL) != (chiral == 0):
        raise ValueError(
            "An achiral result requires zero chiral members. "
            "A computed result requires at least one chiral member."
        )
    if chiral + achiral == 0:
        raise ValueError("An achiral result requires an achiral member")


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
        _validate_metadata(self.status, self.policy_version, self.warnings)
        counts = (self.enantiomer_pairs, self.chiral_isomers, self.achiral_isomers)
        if self.status in (
            StereochemistryStatus.COMPUTED,
            StereochemistryStatus.ACHIRAL,
        ):
            _validate_count_status(self.status, _validated_counts(counts))
        elif counts != (None, None, None):
            raise ValueError("An unavailable calculation requires null counts")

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
    "STEREOCHEMISTRY_COLUMNS",
    "STEREOCHEMISTRY_COUNT_COLUMNS",
    "STEREOCHEMISTRY_METADATA_COLUMNS",
    "ChemicalStandardizationStatus",
    "EnantiomerCountResult",
    "StereochemistryStatus",
]

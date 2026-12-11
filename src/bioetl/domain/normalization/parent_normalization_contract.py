"""Pure contract for the parent-structure normalization stage.

The stage parses a source structure with an explicit result, keeps the
original SMILES, applies a versioned functional-group normalization and
disconnects a metal only from a confirmed salt representation. It never
splits an ambiguous structure, never removes an unknown component and never
publishes a structure it could not verify.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from bioetl.domain.types import JsonDict

PARENT_NORMALIZATION_POLICY_VERSION = "1.0.0"


class ParentNormalizationStatus(StrEnum):
    """Outcome of one normalization request."""

    NORMALIZED = "normalized"
    UNCHANGED = "unchanged"
    INVALID_SMILES = "invalid_smiles"
    MISSING_STRUCTURE = "missing_structure"
    TOOLKIT_UNAVAILABLE = "toolkit_unavailable"


@dataclass(frozen=True, slots=True, kw_only=True)
class ParentNormalizationResult:
    """The decision of the normalization stage.

    The source SMILES is kept verbatim. The normalized SMILES is null only
    when the stage refused the structure; a null component count means "not
    determined" and is never interchangeable with zero.

    ``metal_bonds_split`` is true only when the stage itself broke a
    metal-ligand bond. A structure that already arrives as a separated ion
    pair is confirmed by the stage, not split by it.
    """

    status: ParentNormalizationStatus
    policy_version: str
    source_smiles: str
    normalized_smiles: str | None = None
    component_count: int | None = None
    metal_bonds_split: bool = False
    warnings: tuple[str, ...] = ()
    toolkit_available: bool = True

    def __post_init__(self) -> None:
        """Reject a decision whose fields contradict each other."""
        self._validate_core_fields()
        self._validate_component_count()
        self._validate_warnings()
        self._validate_toolkit_status()

    def _validate_core_fields(self) -> None:
        """Validate the status, the policy version, and the source SMILES."""
        if not isinstance(self.status, ParentNormalizationStatus):
            raise TypeError("status must be a ParentNormalizationStatus")
        if not isinstance(self.policy_version, str) or not self.policy_version.strip():
            raise ValueError("policy_version is required")
        if not isinstance(self.source_smiles, str):
            raise TypeError("source_smiles must be a string")

    def _validate_component_count(self) -> None:
        """Validate the component count when it is reported."""
        count = self.component_count
        if count is None:
            return
        if type(count) is not int or count < 1:
            raise ValueError("component_count must be null or a positive count")

    def _validate_warnings(self) -> None:
        """Validate that warnings are a tuple of strings."""
        if not isinstance(self.warnings, tuple):
            raise TypeError("warnings must be a tuple of strings")
        for warning in self.warnings:
            if not isinstance(warning, str):
                raise TypeError("warnings must be a tuple of strings")

    def _validate_toolkit_status(self) -> None:
        """Reject a decision that contradicts the toolkit availability."""
        absent = self.status is ParentNormalizationStatus.TOOLKIT_UNAVAILABLE
        if absent is not (not self.toolkit_available):
            raise ValueError(
                "The toolkit_unavailable status requires toolkit_available=False"
            )

    def to_payload(self) -> JsonDict:
        """Serialize the decision with stable keys, warnings, and nulls."""
        return {
            "component_count": self.component_count,
            "metal_bonds_split": self.metal_bonds_split,
            "normalized_smiles": self.normalized_smiles,
            "policy_version": self.policy_version,
            "source_smiles": self.source_smiles,
            "status": self.status.value,
            "toolkit_available": self.toolkit_available,
            "warnings": list(self.warnings),
        }


__all__ = [
    "PARENT_NORMALIZATION_POLICY_VERSION",
    "ParentNormalizationResult",
    "ParentNormalizationStatus",
]

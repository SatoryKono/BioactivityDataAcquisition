"""Port protocol for the parent-structure normalization stage."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from bioetl.domain.normalization.parent_normalization_contract import (
    ParentNormalizationResult,
)

if TYPE_CHECKING:
    from bioetl.domain.config.runtime import ParentStructurePolicy

__all__ = ["ParentNormalizationPort"]


@runtime_checkable
class ParentNormalizationPort(Protocol):
    """Normalize a source structure without losing an unverified fragment."""

    def normalize(
        self, smiles: str, /, *, policy: ParentStructurePolicy
    ) -> ParentNormalizationResult:
        """Normalize one source structure.

        Args:
            smiles: Source structure to normalize.
            policy: Resolved parent-extraction policy.
        Returns:
            The normalized structure with the original SMILES preserved, or a
            refusal with its documented reason.
        """
        ...

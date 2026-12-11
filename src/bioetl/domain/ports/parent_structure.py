"""Port protocol for parent-structure extraction."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from bioetl.domain.normalization.parent_structure_contract import (
    ParentStructureResult,
)

if TYPE_CHECKING:
    from bioetl.domain.config.runtime import ParentStructurePolicy

__all__ = ["ParentStructurePort"]


@runtime_checkable
class ParentStructurePort(Protocol):
    """Extract a confirmed parent without losing unverified fragments."""

    def extract_parent(
        self, smiles: str, /, *, policy: ParentStructurePolicy
    ) -> ParentStructureResult:
        """Extract the parent structure for one source structure.

        Args:
            smiles: Source structure to analyse.
            policy: Resolved parent-extraction policy.
        Returns:
            The parent decision, with null identifiers when the input stays
            ambiguous and a documented reason for every refusal.
        """
        ...

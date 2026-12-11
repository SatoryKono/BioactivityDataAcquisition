"""Port protocol for parent-fragment resolution."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from bioetl.domain.normalization.parent_fragment_result import (
    ParentFragmentResult,
)

if TYPE_CHECKING:
    from bioetl.domain.config.runtime import ParentStructurePolicy

__all__ = ["ParentFragmentPort"]


@runtime_checkable
class ParentFragmentPort(Protocol):
    """Resolve the fragments of a structure without losing unverified ones."""

    def resolve_fragments(
        self, smiles: str, /, *, policy: ParentStructurePolicy
    ) -> ParentFragmentResult:
        """Resolve the fragments of one source structure.

        Args:
            smiles: Source structure to analyse.
            policy: Resolved parent-extraction policy.
        Returns:
            The fragment decision with the exact removal balance and a
            documented reason for every removed and every retained fragment.
            A null parent means the structure stayed ambiguous.
        """
        ...

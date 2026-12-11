"""Public sub-facade for operational no-op port implementations."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bioetl.domain.normalization.chemical_standardization_contract import (
    EnantiomerCountResult,
    StereochemistryStatus,
)
from bioetl.domain.normalization.parent_fragment_contract import (
    ParentFragmentStatus,
)
from bioetl.domain.normalization.parent_fragment_result import (
    ParentFragmentResult,
)
from bioetl.domain.normalization.parent_normalization_contract import (
    ParentNormalizationResult,
    ParentNormalizationStatus,
)
from bioetl.domain.normalization.parent_structure_contract import (
    ParentStructureResult,
    ParentStructureStatus,
)
from bioetl.domain.ports.noop._audit_pii import NoOpAudit, NoOpPiiHasher
from bioetl.domain.ports.noop._debug import NoOpDebug
from bioetl.domain.ports.noop._memory_metadata import (
    NoOpMemoryMonitor,
    NoOpMetadataWriter,
)
from bioetl.domain.ports.noop._metrics import NoOpMetrics
from bioetl.domain.ports.noop._tracing import NoOpTracing, _NoOpOtelTracer, _NoOpSpan

if TYPE_CHECKING:
    from bioetl.domain.config.runtime import ParentStructurePolicy, StereoPolicy

__all__ = [
    "NoOpAudit",
    "NoOpDebug",
    "NoOpMemoryMonitor",
    "NoOpMetadataWriter",
    "NoOpMetrics",
    "NoOpParentFragmentPort",
    "NoOpParentNormalization",
    "NoOpParentStructurePort",
    "NoOpPiiHasher",
    "NoOpStereochemistry",
    "NoOpTracing",
    "_NoOpOtelTracer",
    "_NoOpSpan",
]


class NoOpStereochemistry:
    """Represent an unavailable toolkit without inventing counts."""

    def count_enantiomers(
        self, _smiles: str, /, *, policy: StereoPolicy
    ) -> EnantiomerCountResult:
        """Return an unavailable outcome for a valid orchestration request."""
        return EnantiomerCountResult(
            status=StereochemistryStatus.TOOLKIT_UNAVAILABLE,
            policy_version=policy.policy_version,
        )


class NoOpParentFragmentPort:
    """Represent an unavailable toolkit without inventing a fragment decision."""

    def resolve_fragments(
        self, smiles: str, /, *, policy: ParentStructurePolicy
    ) -> ParentFragmentResult:
        """Return an unavailable outcome for a valid orchestration request.

        Args:
            smiles: Source structure that is not analysed.
            policy: Resolved parent-extraction policy.
        Returns:
            An outcome without fragments and with the toolkit reported as
            unavailable.
        """
        return ParentFragmentResult(
            status=ParentFragmentStatus.TOOLKIT_UNAVAILABLE,
            policy_version=policy.policy_version,
            source_smiles=smiles,
            input_component_count=0,
            warnings=("toolkit_unavailable",),
            toolkit_available=False,
        )


class NoOpParentNormalization:
    """Represent an unavailable toolkit without inventing a normalized structure."""

    def normalize(
        self, smiles: str, /, *, policy: ParentStructurePolicy
    ) -> ParentNormalizationResult:
        """Return an unavailable outcome for a valid orchestration request.

        Args:
            smiles: Source structure that is not analyzed.
            policy: Resolved parent-extraction policy.
        Returns:
            An outcome without a normalized structure and with the toolkit
            reported as unavailable.
        """
        return ParentNormalizationResult(
            status=ParentNormalizationStatus.TOOLKIT_UNAVAILABLE,
            policy_version=policy.policy_version,
            source_smiles=smiles,
            warnings=("toolkit_unavailable",),
            toolkit_available=False,
        )


class NoOpParentStructurePort:
    """Represent an unavailable toolkit without inventing a parent."""

    def extract_parent(
        self, _smiles: str, /, *, policy: ParentStructurePolicy
    ) -> ParentStructureResult:
        """Return an unavailable outcome for a valid orchestration request.

        Args:
            _smiles: Source structure that is not analysed.
            policy: Resolved parent-extraction policy.
        Returns:
            An outcome without parent identifiers and with the toolkit
            reported as unavailable.
        """
        return ParentStructureResult(
            status=ParentStructureStatus.TOOLKIT_UNAVAILABLE,
            policy_version=policy.policy_version,
            warnings=("toolkit_unavailable",),
            toolkit_available=False,
        )

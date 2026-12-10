"""Public sub-facade for operational no-op port implementations."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bioetl.domain.normalization.chemical_standardization_contract import (
    EnantiomerCountResult,
    StereochemistryStatus,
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
    from bioetl.domain.config.runtime import StereoPolicy

__all__ = [
    "NoOpAudit",
    "NoOpDebug",
    "NoOpMemoryMonitor",
    "NoOpMetadataWriter",
    "NoOpMetrics",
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

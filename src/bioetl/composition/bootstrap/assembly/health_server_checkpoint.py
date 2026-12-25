"""Selected-run checkpoint port bound to the evidence data root."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from bioetl.application.services.evidence_location.resolver import (
    EvidenceLocationResolver,
)
from bioetl.composition.bootstrap.assembly.checkpoint import (
    bootstrap_checkpoint_adapter,
)
from bioetl.domain.control_plane.run_evidence_location import (
    EvidenceLocationLookupCode,
)
from bioetl.domain.ports import CheckpointPort


def checkpoint_port_for_selected_run(
    resolver: EvidenceLocationResolver,
) -> Callable[[str, str, str | None], CheckpointPort | None]:
    """Open the checkpoint store that belongs to the selected run evidence root."""
    cache: dict[Path, CheckpointPort] = {}

    def _resolve(
        pipeline: str,
        run_id: str,
        runtime_source_id: str | None,
    ) -> CheckpointPort | None:
        result = resolver.resolve(
            kind="pipeline",
            owner=pipeline,
            run_id=run_id,
            expected_runtime_source_id=runtime_source_id,
        )
        if result.code in {
            EvidenceLocationLookupCode.LOCATION_INVALID,
            EvidenceLocationLookupCode.IDENTITY_CONFLICT,
        }:
            raise ValueError("Selected checkpoint evidence location is unavailable")
        if not result.is_open or result.data_root is None:
            return None
        cached = cache.get(result.data_root)
        if cached is None:
            cached = bootstrap_checkpoint_adapter("", data_root=result.data_root)
            cache[result.data_root] = cached
        return cached

    return _resolve

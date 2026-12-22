"""Assemble qualification-only target cascade inputs at the existing runtime boundary."""

from __future__ import annotations

from bioetl.composition.runtime_builders.config_access import resolve_configs_root
from bioetl.infrastructure.adapters.iuphar import candidate_cascade
from bioetl.infrastructure.adapters.iuphar.snapshot_models import LoadedIupharProfile


def load_candidate(
    table_contract: str, profile: LoadedIupharProfile
) -> candidate_cascade.CandidateCascade | None:
    """Load pinned V4 references through the active runtime configuration root."""
    if table_contract != "4.0.0":
        return None
    return candidate_cascade.load_candidate_cascade(
        resolve_configs_root() / "reference/iuphar", profile
    )

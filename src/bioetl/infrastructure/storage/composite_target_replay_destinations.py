"""Bind validated target replay destinations for an isolated replay."""

from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path

from bioetl.domain.config.target_classification import TARGET_BY_COMPOSITE
from bioetl.domain.types import JsonDict
from bioetl.infrastructure.storage.target_classification_guard import (
    isolated_target_v36_replay_destinations,
)
from bioetl.infrastructure.storage.target_v40_qualification import (
    isolated_target_qualification_replay_destinations,
)
from iuphar_target_class.reviewed_enzyme_evidence import REVIEWED_ENZYME_SOURCE_FILES


def bind_target_replay_destinations(
    scope: ExitStack,
    root: Path,
    destination: Path,
    version: str | None,
    targets: tuple[Path, Path],
    objects: JsonDict,
) -> None:
    """Register the known local candidate pair for a target replay."""
    if version not in {"1.6.0", "1.7.0", "2.0.0"}:
        return
    silver, gold = targets
    if version in {"1.7.0", "2.0.0"}:
        scope.enter_context(
            isolated_target_qualification_replay_destinations(
                silver,
                gold,
                destination=destination,
                table_contract=TARGET_BY_COMPOSITE[version],
            )
        )
        return
    sources = root / "reviewed-enzyme-sources"
    for name in REVIEWED_ENZYME_SOURCE_FILES:
        if (sources / name).is_file() != (f"reviewed-enzyme-sources/{name}" in objects):
            raise ValueError("reviewed enzyme replay source is missing or unbound")
    scope.enter_context(
        isolated_target_v36_replay_destinations(
            silver,
            gold,
            destination=destination,
            reviewed_source_root=sources,
        )
    )

"""Bind validated target replay destinations for an isolated replay."""

from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path

from bioetl.application.composite.helpers.replay_context import output_table_name
from bioetl.domain.composite import CompositeConfig
from bioetl.domain.types import JsonDict
from iuphar_target_class.reviewed_enzyme_evidence import REVIEWED_ENZYME_SOURCE_FILES
from bioetl.infrastructure.storage.target_classification_guard import (
    isolated_target_v36_replay_destinations,
)
from bioetl.infrastructure.storage.target_v40_qualification import (
    isolated_target_v40_replay_destinations,
)


def bind_target_replay_destinations(
    scope: ExitStack,
    root: Path,
    destination: Path,
    config: CompositeConfig,
    objects: JsonDict,
) -> None:
    version = config.gold_contract_version
    if version not in {"1.6.0", "2.0.0"}:
        return
    output = destination / "output"
    silver = (
        output / "silver" / output_table_name(config.merge.output_silver_path, "silver")
    )
    gold = output / "gold" / output_table_name(config.merge.output_gold_path, "gold")
    if version == "2.0.0":
        scope.enter_context(
            isolated_target_v40_replay_destinations(
                silver, gold, destination=destination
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

"""Assemble the production merge service for offline assay replay."""

from __future__ import annotations

from collections.abc import Callable
from typing import cast

from bioetl.application.composite.helpers.replay_context import restore_field_groups
from bioetl.application.composite.helpers.target_classification_replay import (
    CompositeTargetReplayRecorder,
)
from bioetl.application.composite.runtime_wiring_api import (
    JOIN_KEY_NORMALIZATION_POLICIES,
    EnrichmentCrossValidator,
)
from bioetl.application.ports.storage import CompositeMergeStorageProtocol
from bioetl.composition.bootstrap.runtime.composite_merge_service_builder import (
    SYSTEM_COLUMNS_TO_DROP,
    CompositeTargetClassificationContext,
    build_composite_merge_service,
)
from bioetl.composition.factories.storage import StorageBundle
from bioetl.domain.composite import CompositeConfig
from bioetl.domain.ports import LoggerPort
from bioetl.domain.types import JsonDict
from bioetl.infrastructure.config.composite_config_api import (
    resolve_composite_gold_schema,
)
from bioetl.infrastructure.config.settings_api import Settings
from bioetl.infrastructure.storage.composite_replay_inputs import (
    CompositeReplayInputReader,
)
from bioetl.infrastructure.time import SystemClock

_FIELD_GROUPS = "field-groups.json"


def build_replay_merger(
    *,
    config: CompositeConfig,
    storage: StorageBundle,
    reader: CompositeReplayInputReader,
    settings: Settings,
    objects: dict[str, str],
    verified_json: Callable[[str], JsonDict],
    logger: LoggerPort,
    classification_capture: CompositeTargetReplayRecorder | None,
):
    """Assemble the production merge service for an offline assay replay."""
    return build_composite_merge_service(
        config=config,
        storage=cast(CompositeMergeStorageProtocol, storage),
        resolve_gold_schema=resolve_composite_gold_schema,
        delta_reader=reader,
        classification=CompositeTargetClassificationContext(
            settings=settings, capture=classification_capture
        ),
        field_group_registry=(
            restore_field_groups(verified_json(_FIELD_GROUPS))
            if _FIELD_GROUPS in objects
            else None
        ),
        cross_validator=(
            EnrichmentCrossValidator(config=config.cross_validation, logger=logger)
            if config.cross_validation.enabled
            else None
        ),
        logger=logger,
        system_columns_to_drop=SYSTEM_COLUMNS_TO_DROP,
        normalization_policies=JOIN_KEY_NORMALIZATION_POLICIES,
        clock=SystemClock(),
    )

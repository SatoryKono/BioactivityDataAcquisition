"""StorageBundle - Unified storage bundle for Bronze/Silver/Gold layers.

Implements the narrow storage protocols from ``bioetl.domain.ports``.

This module owns composition-level storage bundling. Concrete I/O adapters stay
in ``bioetl.infrastructure`` and are injected by the Composition Root.

Note:
    Lock validation is performed at Application layer (BatchWriter).
    Infrastructure writers are pure I/O adapters.
"""

from __future__ import annotations

from typing import ClassVar

from bioetl.composition.factories.storage.clear_mixin import (
    StorageBundleClearMixin,
)
from bioetl.composition.factories.storage.health_mixin import (
    StorageBundleHealthMixin,
)
from bioetl.composition.factories.storage.maintenance_mixin import (
    StorageBundleMaintenanceMixin,
)
from bioetl.composition.factories.storage.merged_mixin import (
    StorageBundleMergedMixin,
)
from bioetl.composition.factories.storage.write_mixin import (
    StorageBundleWriteMixin,
)
from bioetl.domain.contracts.gold.composite import (
    CompositeActivityGoldSchema,
    CompositeAssayGoldSchema,
    CompositeMoleculeGoldSchema,
    CompositePublicationGoldSchema,
    CompositeTargetGoldSchema,
)
from bioetl.infrastructure.config.composite_config_api import (
    resolve_composite_gold_schema,
)
from bioetl.infrastructure.storage.bronze_writer import BronzeWriter
from bioetl.infrastructure.storage.gold_writer import GoldWriter
from bioetl.infrastructure.storage.silver_writer import SilverWriter

__all__ = ["StorageBundle"]


class StorageBundle(
    StorageBundleWriteMixin,
    StorageBundleMergedMixin,
    StorageBundleClearMixin,
    StorageBundleMaintenanceMixin,
    StorageBundleHealthMixin,
):
    """Unified storage bundle for Bronze/Silver/Gold.

    Implements the narrow storage protocols from ``bioetl.domain.ports``.
    Delegates to specialized writers for each layer.
    """

    # Pandera DataFrameModel classes are accepted by writers as schema providers.
    _COMPOSITE_GOLD_SCHEMAS: ClassVar[dict[str, object]] = {
        "composite/activity": CompositeActivityGoldSchema,
        "composite_activity": CompositeActivityGoldSchema,
        "composite/assay": CompositeAssayGoldSchema,
        "composite_assay": CompositeAssayGoldSchema,
        "composite/target": CompositeTargetGoldSchema,
        "composite_target": CompositeTargetGoldSchema,
        "composite/publication": CompositePublicationGoldSchema,
        "composite_publication": CompositePublicationGoldSchema,
        "composite/molecule": CompositeMoleculeGoldSchema,
        "composite_molecule": CompositeMoleculeGoldSchema,
    }

    # Protocol compliance marker
    REQUIRES_SILVER_SCHEMA: bool = True

    @staticmethod
    def composite_target_gold_schema(version: str = "1.1.0") -> type:
        """Select an explicit target schema to pass to a Gold write."""
        schema = resolve_composite_gold_schema("target", version=version)
        if schema is None:
            raise ValueError(f"No composite target Gold schema for {version}")
        return schema

    def __init__(
        self,
        bronze_writer: BronzeWriter,
        silver_writer: SilverWriter,
        gold_writer: GoldWriter,
    ):
        """Initialize StorageBundle with injected layer writers.

        Args:
            bronze_writer: Writer for raw data ingestion into Bronze layer
                (zst-compressed JSONL files with optional JSON and metadata).
            silver_writer: Writer for transformed data into Silver layer
                (Delta Lake tables with schema enforcement and optional CSV export).
            gold_writer: Writer for aggregated/validated data into Gold layer
                (Delta Lake tables with Pandera validation and optional CSV export).
        """
        self.bronze = bronze_writer
        self.silver = silver_writer
        self.gold = gold_writer

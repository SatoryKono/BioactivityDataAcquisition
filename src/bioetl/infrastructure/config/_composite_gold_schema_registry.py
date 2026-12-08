# pyright: reportInvalidCast=false
# Host/cast bridge residual; prefer Protocol self when rewriting module.
"""Lazy registry for composite Gold contract schemas."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import cast

__all__ = [
    "DEFAULT_COMPOSITE_GOLD_SCHEMA_REGISTRY",
    "resolve_composite_target_gold_schema",
]


def resolve_composite_target_gold_schema(version: str = "1.1.0") -> type:
    """Resolve an exact target contract version; never guess on unknown versions."""
    from bioetl.domain.contracts.gold import (
        CompositeTargetGoldSchema,
        CompositeTargetGoldSchemaV120,
    )
    from bioetl.domain.contracts.gold.composite_target_v130 import (
        CompositeTargetGoldSchemaV130,
    )
    from bioetl.domain.contracts.gold.composite_target_v140 import (
        CompositeTargetGoldSchemaV140,
    )
    from bioetl.domain.contracts.gold.composite_target_v150 import (
        CompositeTargetGoldSchemaV150,
    )
    from bioetl.domain.contracts.gold.composite_target_v160 import (
        CompositeTargetGoldSchemaV160,
    )
    from bioetl.domain.contracts.gold.composite_target_v170 import (
        CompositeTargetGoldSchemaV170,
    )

    schemas = {
        "1.1.0": CompositeTargetGoldSchema,
        "1.2.0": CompositeTargetGoldSchemaV120,
        "1.3.0": CompositeTargetGoldSchemaV130,
        "1.4.0": CompositeTargetGoldSchemaV140,
        "1.5.0": CompositeTargetGoldSchemaV150,
        "1.6.0": CompositeTargetGoldSchemaV160,
        "1.7.0": CompositeTargetGoldSchemaV170,
    }
    try:
        return cast(type, schemas[version])
    except KeyError as error:
        raise ValueError(f"unknown composite target Gold version: {version}") from error


def _build_default_gold_schema_registry() -> dict[str, type]:
    from bioetl.domain.contracts.gold import (
        CompositeActivityGoldSchema,
        CompositeAssayGoldSchema,
        CompositeMoleculeGoldSchema,
        CompositePublicationGoldSchema,
        CompositeTargetGoldSchema,
    )

    return {
        "activity": cast(type, CompositeActivityGoldSchema),
        "assay": cast(type, CompositeAssayGoldSchema),
        "molecule": cast(type, CompositeMoleculeGoldSchema),
        "publication": cast(type, CompositePublicationGoldSchema),
        "target": cast(type, CompositeTargetGoldSchema),
    }


class _LazyCompositeGoldSchemaRegistry(Mapping[str, type]):
    def __init__(self) -> None:
        self._registry: dict[str, type] | None = None

    def _materialize(self) -> dict[str, type]:
        if self._registry is None:
            self._registry = _build_default_gold_schema_registry()
        return self._registry

    def __getitem__(self, key: str) -> type:
        return self._materialize()[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._materialize())

    def __len__(self) -> int:
        return len(self._materialize())


DEFAULT_COMPOSITE_GOLD_SCHEMA_REGISTRY: Mapping[str, type] = (
    _LazyCompositeGoldSchemaRegistry()
)

"""Read target Delta schemas and validate versioned projection markers."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from bioetl.domain.config.target_classification import TARGET_CLASSIFICATION_V36_FIELDS
from bioetl.domain.normalization.target_effective_enzyme_subclass import (
    ENZYME_SUBCLASS_PROJECTION_VERSION,
)
from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_MARKER,
    EFFECTIVE_SUBCLASS_VERSION,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
    EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
    EFFECTIVE_SUBCLASS_V4_VERSION,
)

_V36_MARKER = TARGET_CLASSIFICATION_V36_FIELDS[0]


@dataclass(frozen=True, slots=True)
class _OpenedTargetTable:
    fields: frozenset[str]
    validate_projection_version: Callable[[], None]
    validate_effective_projection_version: Callable[[], None]
    validate_v40_projection: Callable[[], None]

    def validate_composite_projection_version(self, contract: str) -> None:
        if contract == "2.0.0":
            self.validate_v40_projection()
        elif contract == "1.7.0":
            self.validate_effective_projection_version()
        elif contract == "1.6.0":
            self.validate_projection_version()


def open_target_table(
    path: Path, *, version: int | None = None
) -> _OpenedTargetTable | None:
    """Read the schema and defer the projection-value check until needed."""
    if not path.exists() or (path.is_dir() and not any(path.iterdir())):
        return None
    if not (path / "_delta_log").is_dir():
        raise ValueError("unrecognised target directory; refusing pre-backfill clear")

    from deltalake import DeltaTable
    from deltalake.exceptions import DeltaError

    try:
        table = (
            DeltaTable(str(path), version=version)
            if version is not None
            else DeltaTable(str(path))
        )
    except DeltaError as error:
        raise ValueError(f"unreadable Delta target directory: {error}") from error

    def validate_marker(column: str, version: str, profile: str) -> None:
        from pyarrow import types
        from pyarrow.dataset import field

        dataset = table.to_pyarrow_dataset()
        dtype = dataset.schema.field(column).type
        if not (types.is_string(dtype) or types.is_large_string(dtype)):
            raise ValueError(
                f"{profile} projection version column must contain strings"
            )
        marker = field(column)
        invalid = marker.is_null() | (marker != version)
        if dataset.count_rows(filter=invalid):
            raise ValueError(
                f"{profile} target table contains an unknown projection version"
            )

    def validate_v40() -> None:
        validate_marker(EFFECTIVE_SUBCLASS_MARKER, EFFECTIVE_SUBCLASS_V4_VERSION, "V40")
        validate_marker(
            EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
            EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
            "V40",
        )

    fields = frozenset(field.name for field in table.schema().fields)
    return _OpenedTargetTable(
        fields,
        lambda: validate_marker(_V36_MARKER, ENZYME_SUBCLASS_PROJECTION_VERSION, "V36"),
        lambda: validate_marker(
            EFFECTIVE_SUBCLASS_MARKER, EFFECTIVE_SUBCLASS_VERSION, "V37"
        ),
        validate_v40,
    )

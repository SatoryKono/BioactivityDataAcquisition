"""Physical V33 projection accepts only complete earlier profiles."""

import pytest
from pandera.pandas import DataFrameModel

from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.infrastructure.storage.target_migration_physical import (
    validate_physical_projection,
)

pytestmark = pytest.mark.unit


class EmptyModel(DataFrameModel):
    """Permissive model isolates the physical column checks."""


def row(version: str) -> dict[str, object]:
    return dict.fromkeys(target_classification_fields_for_version(version))


@pytest.mark.parametrize("source", ["3.1.0", "3.2.0"])
def test_v33_accepts_exact_version_delta_and_preserves_inputs(source: str) -> None:
    old = {**row(source), "existing": "preserved"}
    new = {**old, **row("3.3.0")}
    before = old.copy(), new.copy()
    result = validate_physical_projection("silver", EmptyModel, [old], [new], "3.3.0")
    assert result["physical_columns_preserved"] is True
    assert result["policy_id"] == "target_v33_runtime_shape"
    assert (old, new) == before


@pytest.mark.parametrize("source", ["3.1.0", "3.2.0", "3.3.0"])
def test_v33_rejects_partial_mixed_source(source: str) -> None:
    old = row(source)
    if source == "3.1.0":
        old[next(iter(set(row("3.2.0")) - set(old)))] = None
    if source == "3.2.0":
        old[next(iter(set(row("3.3.0")) - set(old)))] = None
    with pytest.raises(ValueError, match="complete V31 or V32"):
        validate_physical_projection(
            "silver", EmptyModel, [old], [row("3.3.0")], "3.3.0"
        )


@pytest.mark.parametrize("mutation", ["missing", "extra", "refresh"])
def test_v33_rejects_invalid_destination(mutation: str) -> None:
    old, new = row("3.2.0"), row("3.3.0")
    if mutation == "missing":
        new.pop(next(iter(set(new) - set(old))))
    if mutation == "extra":
        new["unexpected"] = None
    with pytest.raises(ValueError):
        validate_physical_projection(
            "silver",
            EmptyModel,
            [old],
            [new],
            "3.3.0",
            refresh_v31=mutation == "refresh",
        )


def test_previous_modes_remain_supported() -> None:
    v30, v31, v32 = row("3.0.0"), row("3.1.0"), row("3.2.0")
    assert validate_physical_projection("silver", EmptyModel, [v30], [v31])[
        "physical_columns_preserved"
    ]
    assert validate_physical_projection("silver", EmptyModel, [v30], [v32], "3.2.0")[
        "physical_columns_preserved"
    ]
    assert (
        validate_physical_projection(
            "silver", EmptyModel, [v31], [v31], refresh_v31=True
        )["policy_id"]
        == "existing_physical_target_v31_to_v31_v1"
    )

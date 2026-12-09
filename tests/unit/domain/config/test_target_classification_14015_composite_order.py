"""14015: pure domain layer map regressions for Composite Target 1.7."""

from __future__ import annotations

import pytest

from bioetl.domain.config.target_classification import (
    FIELD_LAYER_BY_NAME,
    target_classification_fields_for_version,
)

pytestmark = pytest.mark.unit


def test_effective_subclass_projection_version_in_layer_map() -> None:
    """14015: marker must be present in FIELD_LAYER_BY_NAME (V37)."""
    assert "effective_subclass_projection_version" in FIELD_LAYER_BY_NAME
    assert FIELD_LAYER_BY_NAME["effective_subclass_projection_version"] == "effective"
    v37_fields = set(target_classification_fields_for_version("3.7.0"))
    missing = v37_fields - set(FIELD_LAYER_BY_NAME)
    assert missing == set(), f"FIELD_LAYER_BY_NAME missing V37 fields: {missing}"
    assert "enzyme_subclass_projection_version" in FIELD_LAYER_BY_NAME

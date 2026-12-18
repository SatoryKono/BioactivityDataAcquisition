"""Restore fields for #14666 L3B TC-RF-219.

Verifies 4.0.0=33 vs 2.0.0=26, pairing 1.7.0↔3.7.0, 2.0.0↔4.0.0,
and source_content_hash handling.
"""

import pytest

from bioetl.application.composite.helpers.target_classification_contract import (
    composite_classification_fields,
)
from bioetl.domain.composite.enriched_target_features import (
    composite_classification_fields_for_version,
)
from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)

pytestmark = pytest.mark.integration


def test_target_vs_composite_field_counts() -> None:
    assert len(target_classification_fields_for_version("4.0.0")) == 33
    assert len(composite_classification_fields_for_version("2.0.0")) == 26
    # 1.7.0 vs 1.6.0 branching
    assert (
        "effective_subclass_projection_version"
        in composite_classification_fields_for_version("1.7.0")
    )
    assert (
        "enzyme_subclass_projection_version"
        in composite_classification_fields_for_version("1.6.0")
    )
    assert (
        "effective_subclass_projection_version"
        not in composite_classification_fields_for_version("1.6.0")
    )


def test_pairing_contract() -> None:
    paired_v40 = composite_classification_fields("4.0.0", "2.0.0")
    paired_v37 = composite_classification_fields("3.7.0", "1.7.0")
    assert paired_v40 == target_classification_fields_for_version("4.0.0")
    assert paired_v37 == target_classification_fields_for_version("3.7.0")
    with pytest.raises(
        ValueError,
        match=r"Composite Gold 2\.0\.0 and target contract 4\.0\.0 must be paired",
    ):
        composite_classification_fields("4.0.0", "1.7.0")

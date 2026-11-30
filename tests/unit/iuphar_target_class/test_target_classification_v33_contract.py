"""Proposed V33 field inventory without production activation."""

import pytest

from bioetl.domain.config.target_classification import (
    FIELD_LAYER_BY_NAME,
    TARGET_CLASSIFICATION_DETAIL_FIELDS,
    TARGET_CLASSIFICATION_FIELDS,
    TARGET_CLASSIFICATION_V33_FIELDS,
    resolve_physical_table_contract,
    target_classification_fields_for_version,
)


@pytest.mark.parametrize(
    ("version", "fields"),
    [
        ("3.0.0", ()),
        ("3.1.0", TARGET_CLASSIFICATION_FIELDS),
        (
            "3.2.0",
            (*TARGET_CLASSIFICATION_FIELDS, *TARGET_CLASSIFICATION_DETAIL_FIELDS),
        ),
        (
            "3.3.0",
            (
                *TARGET_CLASSIFICATION_FIELDS,
                *TARGET_CLASSIFICATION_DETAIL_FIELDS,
                *TARGET_CLASSIFICATION_V33_FIELDS,
            ),
        ),
    ],
)
def test_versioned_fields(version: str, fields: tuple[str, ...]) -> None:
    assert target_classification_fields_for_version(version) == fields
    assert len(fields) == len(set(fields))


def test_proposed_fields_and_ownership() -> None:
    assert TARGET_CLASSIFICATION_V33_FIELDS == (
        "iuphar_family_name",
        "iuphar_family_id",
        "iuphar_type_name",
        "iuphar_type_index",
    )
    standalone = target_classification_fields_for_version("3.3.0")
    composite_proposal = (
        *TARGET_CLASSIFICATION_FIELDS,
        *TARGET_CLASSIFICATION_V33_FIELDS,
    )
    assert len(standalone) == 24
    assert len(set(composite_proposal)) == 13
    assert all(field in FIELD_LAYER_BY_NAME for field in standalone)
    assert all(
        FIELD_LAYER_BY_NAME[field] == "iuphar_reference"
        for field in TARGET_CLASSIFICATION_V33_FIELDS
    )


@pytest.mark.parametrize("version", ["", "3.3", "3.4.0", "1.2.0"])
def test_unknown_standalone_version_fails_closed(version: str) -> None:
    with pytest.raises(ValueError, match="unknown target table contract"):
        target_classification_fields_for_version(version)


def test_defaults_and_activation_unchanged() -> None:
    assert resolve_physical_table_contract("off", None) == "3.0.0"
    assert resolve_physical_table_contract("shadow", None) == "3.0.0"
    assert resolve_physical_table_contract("enrich", None) == "3.1.0"
    assert resolve_physical_table_contract("enrich", "3.3.0") == "3.3.0"
    with pytest.raises(ValueError):
        resolve_physical_table_contract("shadow", "3.3.0")

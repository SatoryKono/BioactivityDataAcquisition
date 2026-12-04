"""Structural V33 checks without claiming classifier admission readiness."""

from __future__ import annotations

from dataclasses import fields

import pandas as pd
import pandera.errors
import pytest

from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.contracts.gold.chembl_target_classification import (
    ChEMBLTargetGoldSchemaV33,
    TargetSchemaV33,
    TargetV33,
)
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v33_normalization_profile,
)
from bioetl.infrastructure.config.target_classification_profile import _target_schemas
from bioetl.infrastructure.schemas.silver_chembl_target_classification import (
    CHEMBL_TARGET_SCHEMA_V33,
)

pytestmark = pytest.mark.unit


def test_v33_all_24_fields_share_schema_and_hash_owners() -> None:
    names = set(target_classification_fields_for_version("3.3.0"))
    assert len(names) == 24
    assert names <= {field.name for field in fields(TargetV33)}
    assert names <= set(CHEMBL_TARGET_SCHEMA_V33.names)
    assert names <= set(TargetSchemaV33.to_schema().columns)
    assert names <= set(ChEMBLTargetGoldSchemaV33.to_schema().columns)
    assert all(
        target_v33_normalization_profile().field_rules[name].include_in_hash
        for name in names
    )
    assert _target_schemas("3.3.0") == (
        TargetV33,
        CHEMBL_TARGET_SCHEMA_V33,
        TargetSchemaV33,
        ChEMBLTargetGoldSchemaV33,
    )


def test_v33_gold_rejects_incomplete_pair() -> None:
    row = dict.fromkeys(ChEMBLTargetGoldSchemaV33.to_schema().columns)
    row.update(
        entity_id="entity",
        target_id="CHEMBL1",
        content_hash="a" * 64,
        _index=0,
        _dq_warn=False,
        _dq_error=False,
        species_group_flag=False,
    )
    row.update(iuphar_family_name="family", iuphar_family_id="F:1")
    ChEMBLTargetGoldSchemaV33.validate(pd.DataFrame([row]))
    row["iuphar_family_id"] = None
    with pytest.raises(pandera.errors.SchemaError):
        ChEMBLTargetGoldSchemaV33.validate(pd.DataFrame([row]))

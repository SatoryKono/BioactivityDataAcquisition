# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# pyright: reportUndefinedVariable=false
# pyright: reportPossiblyUnboundVariable=false
# pyright: reportTypedDictNotRequiredAccess=false
# pyright: reportOptionalSubscript=false
# pyright: reportOptionalOperand=false
# pyright: reportOptionalCall=false
# pyright: reportOptionalIterable=false
# pyright: reportIncompatibleMethodOverride=false
# pyright: reportIncompatibleVariableOverride=false
# pyright: reportUninitializedInstanceVariable=false
# pyright: reportReturnType=false
# pyright: reportInvalidCast=false
# pyright: reportAssignmentType=false
# pyright: reportImplicitAbstractClass=false
# pyright: reportFunctionMemberAccess=false
# pyright: reportConstantRedefinition=false
# pyright: reportInvalidTypeForm=false
# PD6 residual test mock/fixture surface — product NewTypes/Ports stay strict (#7048).
"""Registry-driven Gold schema snapshot drift checks."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from bioetl.domain.transformations import canonical_json_dumps
from tests.contract._gold_schema_snapshot_registry import (
    VERSIONED_GOLD_SCHEMAS,
    assert_gold_schema_entity_matches_snapshot,
    assert_gold_schema_snapshot_registry_shape,
    gold_schema_entities,
    load_gold_schema_snapshot_registry,
    versioned_gold_schema,
)

UPDATE_SNAPSHOTS = os.environ.get("UPDATE_SNAPSHOTS", "0") == "1"
ROOT = Path(__file__).resolve().parents[2]

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]


def test_versioned_gold_schema_registry_contains_retained_versions() -> None:
    assert {
        ("chembl_target", "3.1.0"),
        ("chembl_target", "3.2.0"),
    } <= VERSIONED_GOLD_SCHEMAS.keys()


@pytest.mark.parametrize("entity,version", sorted(VERSIONED_GOLD_SCHEMAS))
def test_versioned_gold_schema_matches_published_contract(
    entity: str, version: str
) -> None:
    schema, path = versioned_gold_schema(entity, version)
    contract = json.loads((ROOT / path).read_text(encoding="utf-8"))
    digest = hashlib.sha256(
        canonical_json_dumps(schema.to_json_schema()).encode("utf-8")
    ).hexdigest()
    assert contract["$version"] == version
    assert contract["x-bioetl-schema-sha256"] == digest


@pytest.mark.parametrize(
    "entity,version",
    [("unknown_entity", "3.1.0"), ("chembl_target", "0.0.0")],
)
def test_versioned_gold_schema_rejects_unregistered_pair(
    entity: str, version: str
) -> None:
    with pytest.raises(KeyError, match="Missing Gold schema registration"):
        versioned_gold_schema(entity, version)


def test_gold_schema_snapshot_registry_shape() -> None:
    snapshot = load_gold_schema_snapshot_registry()
    assert_gold_schema_snapshot_registry_shape(snapshot)
    assert set(snapshot["entities"]) == set(gold_schema_entities())


@pytest.mark.parametrize("entity", sorted(gold_schema_entities()))
def test_gold_schema_entity_matches_snapshot(entity: str) -> None:
    assert_gold_schema_entity_matches_snapshot(
        entity,
        update_snapshots=UPDATE_SNAPSHOTS,
    )


@pytest.mark.parametrize("entity", sorted(gold_schema_entities()))
def test_gold_schema_registry_published_contract_path_exists(entity: str) -> None:
    snapshot = load_gold_schema_snapshot_registry()
    contract_path = ROOT / snapshot["entities"][entity]["published_contract_path"]
    assert contract_path.exists(), f"Missing published Gold contract: {contract_path}"

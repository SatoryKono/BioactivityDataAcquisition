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
from scripts.schema.generation.generate_contracts import (
    SEMANTIC_INTEGER_TYPE_OVERRIDES,
    _normalize_export_field_name,
)
from tests.contract._gold_schema_snapshot_registry import (
    EXTENDED_SNAPSHOT_PATH,
    VERSIONED_GOLD_SCHEMAS,
    assert_gold_schema_entity_matches_snapshot,
    assert_gold_schema_snapshot_registry_shape,
    build_iuphar_extended_snapshot,
    gold_schema_entities,
    load_gold_schema_snapshot_registry,
    versioned_gold_schema,
)

UPDATE_SNAPSHOTS = os.environ.get("UPDATE_SNAPSHOTS", "0") == "1"
ROOT = Path(__file__).resolve().parents[2]
# Published hashes at the EX-012 issue's pre-change baseline, 854c924a1a7e.
RETAINED_TARGET_HASHES = {
    "3.1.0": "1f61df01d647acb3f12913d81e8a8d529cfa3747a0731274bb2780331f1239c3",
    "3.2.0": "8339d5b219317f3dbfd56531e02a3415e1785eae2e5fb484f04bbab432c2ad06",
}

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]


def test_versioned_gold_schema_registry_contains_retained_versions() -> None:
    assert {
        ("chembl_target", "3.1.0"),
        ("chembl_target", "3.2.0"),
        ("chembl_target", "3.3.0"),
        ("composite_target", "1.2.0"),
    } <= VERSIONED_GOLD_SCHEMAS.keys()


def _assert_published_schema(entity: str, entry: dict) -> None:
    contract = json.loads(
        (ROOT / entry["published_contract_path"]).read_text(encoding="utf-8")
    )
    assert contract["$version"] == entry["contract_version"], (
        f"{entity}: published version"
    )
    fields = {
        _normalize_export_field_name(name): field
        for name, field in entry["fields"].items()
    }
    assert contract["properties"].keys() == fields.keys()
    assert set(contract["required"]) == {
        name for name, field in fields.items() if not field["nullable"]
    }
    for name, field in fields.items():
        published = contract["properties"][name]
        expected_type = {
            "str": "string",
            "bool": "boolean",
            "int64": "integer",
            "float64": "number",
        }[field["dtype"]]
        if (entity, name) in SEMANTIC_INTEGER_TYPE_OVERRIDES:
            expected_type = "integer"
        published_types = published["type"]
        if isinstance(published_types, str):
            published_types = [published_types]
        assert set(published_types) == (
            {expected_type, "null"} if field["nullable"] else {expected_type}
        )
        assert published["nullable"] == field["nullable"]


def _assert_iuphar_extended_snapshot(stored: dict) -> None:
    assert set(stored["contracts"]) == {
        "chembl_target@3.3.0",
        "composite_target@1.2.0",
    }
    assert stored == build_iuphar_extended_snapshot()
    for key, entry in stored["contracts"].items():
        entity = key.split("@", 1)[0]
        assert entry["strict"] is True
        _assert_published_schema(entity, entry)


def test_iuphar_extended_snapshot_matches_versioned_models() -> None:
    stored = json.loads(EXTENDED_SNAPSHOT_PATH.read_text(encoding="utf-8"))
    _assert_iuphar_extended_snapshot(stored)


@pytest.mark.parametrize("key", ["chembl_target@3.3.0", "composite_target@1.2.0"])
def test_extended_snapshot_rejects_missing_fixture_entry(key: str) -> None:
    stored = json.loads(EXTENDED_SNAPSHOT_PATH.read_text(encoding="utf-8"))
    del stored["contracts"][key]
    with pytest.raises(AssertionError):
        _assert_iuphar_extended_snapshot(stored)


@pytest.mark.parametrize(
    "entity,version", [("chembl_target", "3.3.0"), ("composite_target", "1.2.0")]
)
def test_extended_snapshot_rejects_removed_registry_entry(
    monkeypatch: pytest.MonkeyPatch, entity: str, version: str
) -> None:
    monkeypatch.delitem(VERSIONED_GOLD_SCHEMAS, (entity, version))
    with pytest.raises(KeyError, match="Missing Gold schema registration"):
        build_iuphar_extended_snapshot()


@pytest.mark.parametrize(
    "entity,version",
    [
        ("chembl_target", "3.1.0"),
        ("chembl_target", "3.2.0"),
        ("chembl_target", "3.3.0"),
        ("composite_target", "1.2.0"),
    ],
)
def test_versioned_gold_schema_matches_published_contract(
    entity: str, version: str
) -> None:
    _assert_versioned_gold_schema(entity, version)


def test_composite_family_paths_schema_matches_published_contract() -> None:
    _assert_versioned_gold_schema("composite_target", "1.3.0")


def _assert_versioned_gold_schema(entity: str, version: str) -> None:
    schema, path = versioned_gold_schema(entity, version)
    contract = json.loads((ROOT / path).read_text(encoding="utf-8"))
    digest = hashlib.sha256(
        canonical_json_dumps(schema.to_json_schema()).encode("utf-8")
    ).hexdigest()
    assert contract["$version"] == version
    assert contract["x-bioetl-schema-sha256"] == digest
    if entity == "chembl_target" and version in RETAINED_TARGET_HASHES:
        assert digest == RETAINED_TARGET_HASHES[version]


@pytest.mark.parametrize(
    "entity,version",
    [
        ("unknown_entity", "3.1.0"),
        ("chembl_target", "0.0.0"),
        ("chembl_target", "1.2.0"),
        ("composite_target", "3.3.0"),
    ],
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
    """Check the registered publication and its agreement with the snapshot."""
    entry = load_gold_schema_snapshot_registry()["entities"][entity]
    _assert_published_schema(entity, entry)


@pytest.mark.parametrize(
    "entity", ["chembl_assay_parameters", "chembl_publication_similarity"]
)
def test_active_snapshot_rejects_retained_v1_contract(entity: str) -> None:
    entry = load_gold_schema_snapshot_registry()["entities"][entity]
    legacy = f"docs/04-reference/contracts/gold/{entity}_v1.0.json"
    assert (
        json.loads((ROOT / legacy).read_text(encoding="utf-8"))["$version"] == "1.0.0"
    )
    with pytest.raises(AssertionError, match="published version"):
        _assert_published_schema(entity, {**entry, "published_contract_path": legacy})

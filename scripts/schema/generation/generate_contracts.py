#!/usr/bin/env python3
"""Generate Gold JSON contracts from Pandera DataFrameModel schemas.

Usage:
    python -m scripts.schema generate-contracts
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlunsplit

from bioetl.domain.contracts import gold as gold_contracts
from bioetl.domain.contracts.gold.chembl_target_classification import (
    ChEMBLTargetGoldSchemaV31,
    ChEMBLTargetGoldSchemaV32,
    ChEMBLTargetGoldSchemaV33,
    ChEMBLTargetGoldSchemaV34,
    ChEMBLTargetGoldSchemaV35,
    ChEMBLTargetGoldSchemaV36,
    ChEMBLTargetGoldSchemaV37,
    ChEMBLTargetGoldSchemaV40,
    target_v31_schema_hash,
    target_v32_schema_hash,
    target_v33_schema_hash,
    target_v34_schema_hash,
    target_v35_schema_hash,
    target_v36_schema_hash,
    target_v37_schema_hash,
    target_v40_schema_hash,
)
from bioetl.domain.contracts.gold.composite_bioassay import (
    COMPOSITE_TARGET_GOLD_VERSION,
)
from bioetl.domain.contracts.gold.composite_target_v120 import (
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
from bioetl.domain.normalization.target_effective_enzyme_subclass import (
    ENZYME_SUBCLASS_PROJECTION_VERSION,
)
from bioetl.domain.contracts.gold.composite_target_v160 import (
    CompositeTargetGoldSchemaV160,
)
from bioetl.domain.contracts.gold.composite_target_v170 import (
    CompositeTargetGoldSchemaV170,
)
from bioetl.domain.contracts.gold.composite_target_v200 import (
    CompositeTargetGoldSchemaV200,
)
from bioetl.domain.normalization.target_channel_priority import (
    CHANNEL_PRIORITY_PROOF,
    CHANNEL_PRIORITY_RULE,
    CHANNEL_PRIORITY_SOURCE,
    V200_EFFECTIVE_SOURCES,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
    EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_LABELS,
    EFFECTIVE_SUBCLASS_MARKER,
    EFFECTIVE_SUBCLASS_VERSION,
)
from bioetl.domain.normalization.target_subclass_decision import (
    LEGACY_EFFECTIVE_CLASS_PATTERN,
    NUCLEAR_RECEPTOR_MEMBERSHIP,
    NUCLEAR_RECEPTOR_SUBCLASS,
)
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_effective_enzyme_subclass import (
    EC_ENZYME_SUBCLASS_LABELS,
    MULTIFUNCTIONAL_ENZYME_SUBCLASS,
)
from bioetl.domain.transformations import canonical_json_dumps
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v31_normalization_profile,
    target_v32_normalization_profile,
    target_v33_normalization_profile,
    target_v34_normalization_profile,
    target_v35_normalization_profile,
    target_v36_normalization_profile,
    target_v37_normalization_profile,
    target_v40_normalization_profile,
)
from bioetl.domain.normalization.profiles import (
    resolve_normalization_profile_identity,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONTRACT_VERSION = "1.0.0"
_TARGET_PROFILE_SHA256_PATTERN = "^[0-9a-f]{64}$"
ENTITY_CONTRACT_VERSIONS: dict[str, str] = {
    "chembl_assay_parameters": "2.0.0",
    "chembl_publication_similarity": "2.0.0",
    "chembl_target": "3.0.0",
    "chembl_target_protein_classification": "2.2.0",
    "composite_target": COMPOSITE_TARGET_GOLD_VERSION,
}


def _detail_logical_contract() -> dict[str, dict[str, str]]:
    """Logical array and struct annotations copied onto the 3.2.0 contract."""
    string_set = {
        "x-bioetl-logical-type": "set<string>",
        "x-bioetl-serialization": "canonical-json-string",
        "x-bioetl-order": "lexicographic",
        "x-bioetl-null": "not-computed",
        "x-bioetl-empty": "[]",
        "x-bioetl-content-hash": "include",
    }
    scalar = {
        "x-bioetl-null": "not-computed",
        "x-bioetl-content-hash": "include",
    }
    contract = {
        "iuphar_type_raw": {"x-bioetl-logical-type": "string", **scalar},
        "iuphar_source_completeness": {
            "x-bioetl-logical-type": "enum",
            "x-bioetl-enum": "family_only|source_unavailable|typed|unannotated",
            **scalar,
        },
        "iuphar_family_paths": {
            "x-bioetl-logical-type": (
                "set<struct<family_id:string,root_to_leaf:list<string>>>"
            ),
            "x-bioetl-serialization": "canonical-json-string",
            "x-bioetl-order": "family_id,root_to_leaf",
            "x-bioetl-path-order": "root-to-leaf",
            "x-bioetl-null": "not-computed",
            "x-bioetl-empty": "[]",
            "x-bioetl-content-hash": "include",
        },
        "local_status": {
            "x-bioetl-logical-type": "enum",
            "x-bioetl-enum": "candidate_only|conflicting|not_supported|supported",
            **scalar,
        },
        "classification_evidence_refs": {
            "x-bioetl-logical-type": (
                "struct<local_evidence_ids:set<string>,match_evidence_ids:set<string>>"
            ),
            "x-bioetl-serialization": "canonical-json-string",
            "x-bioetl-order": "lexicographic-members",
            "x-bioetl-null": "not-computed",
            "x-bioetl-empty": '{"local_evidence_ids":[],"match_evidence_ids":[]}',
            "x-bioetl-content-hash": "include",
        },
    }
    for name in (
        "iuphar_family_ids",
        "iuphar_subclasses",
        "local_subclasses",
        "local_rule_ids",
        "effective_subclasses",
        "conflict_codes",
    ):
        contract[name] = dict(string_set)
    return contract


JSON_SCHEMA_DRAFT7_URI = urlunsplit(
    ("http", "json-schema.org", "/draft-07/schema", "", "")
)
CONTRACTS_DIR = PROJECT_ROOT / "docs" / "04-reference" / "contracts" / "gold"

SEMANTIC_INTEGER_TYPE_OVERRIDES: frozenset[tuple[str, str]] = frozenset(
    {
        ("composite_activity", "record_id"),
        ("composite_activity", "src_id"),
        ("composite_activity", "taxonomy_id"),
        ("composite_assay", "src_id"),
        ("composite_publication", "src_id"),
        ("composite_target", "taxonomy_id"),
    }
)
ENTITY_NAME_OVERRIDES: dict[str, str] = {
    "chembl_document": "chembl_publication",
    "chembl_document_similarity": "chembl_publication_similarity",
    "chembl_document_term": "chembl_publication_term",
}
RETAINED_LEGACY_CONTRACT_FILENAMES: frozenset[str] = frozenset(
    {
        "chembl_assay_parameters_v1.0.json",
        "chembl_publication_similarity_v1.0.json",
        "composite_target_v1.0.json",
    }
)


def _camel_to_snake(name: str) -> str:
    first_pass = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", first_pass).lower()


def _class_to_entity(schema_name: str) -> str:
    base = schema_name.removesuffix("GoldSchema")
    normalized = (
        base.replace("ChEMBL", "Chembl")
        .replace("PubChem", "Pubchem")
        .replace("PubMed", "Pubmed")
        .replace("UniProt", "Uniprot")
        .replace("IDMapping", "Idmapping")
        .replace("OpenAlex", "Openalex")
        .replace("CrossRef", "Crossref")
        .replace("SemanticScholar", "Semanticscholar")
    )
    entity = _camel_to_snake(normalized)
    return ENTITY_NAME_OVERRIDES.get(entity, entity)


def _filename_from_version(entity: str, version: str) -> str:
    major_minor = ".".join(version.split(".")[:2])
    return f"{entity}_v{major_minor}.json"


def _contract_version_for_entity(entity: str) -> str:
    return ENTITY_CONTRACT_VERSIONS.get(entity, DEFAULT_CONTRACT_VERSION)


def _normalize_export_field_name(column_name: str) -> str:
    if column_name.endswith("_chembl_id"):
        return column_name.replace("_chembl_id", "_id")
    return column_name


def _map_dtype_to_json_type(dtype_value: Any) -> str:
    dtype_str = str(dtype_value).lower()
    if dtype_str in {"str", "string[pyarrow]"}:
        return "string"
    if dtype_str == "float64":
        return "number"
    if dtype_str == "int64":
        return "integer"
    if dtype_str in {"bool", "boolean"}:
        return "boolean"
    return "object"


def _describe_working_subclasses(properties: dict[str, dict[str, Any]]) -> None:
    for field in (
        "target_working_subclass",
        "target_subgroup",
        "target_subclass_status",
    ):
        properties[field]["x-bioetl-logical-type"] = "string"
    properties["target_subclass_evidence"].update(
        {
            "x-bioetl-logical-type": "struct",
            "x-bioetl-serialization": "canonical-json-string",
            "x-bioetl-null": "not-computed",
            "x-bioetl-content-hash": "include",
        }
    )


def _describe_ec_axis(properties: dict[str, dict[str, Any]]) -> None:
    from bioetl.domain.normalization.target_ec_decision import EC_STATUSES

    encoded = {
        "x-bioetl-serialization": "canonical-json-string",
        "x-bioetl-null": "not-computed",
        "x-bioetl-content-hash": "include",
    }
    properties["ec_top_level_categories"].update(
        {
            **encoded,
            "x-bioetl-logical-type": "set<integer>",
            "x-bioetl-order": "ascending-numeric",
            "x-bioetl-empty": "[]",
            "x-bioetl-items": {"type": "integer", "minimum": 1, "maximum": 7},
        }
    )
    properties["ec_evidence"].update({**encoded, "x-bioetl-logical-type": "struct"})
    properties["ec_assignment_status"].update(
        {
            "x-bioetl-logical-type": "enum",
            "x-bioetl-enum": "|".join(sorted(EC_STATUSES)),
            "x-bioetl-null": "not-computed",
            "x-bioetl-content-hash": "include",
        }
    )


def _describe_target_axes(properties: dict[str, dict[str, Any]]) -> None:
    if "target_working_subclass" in properties:
        _describe_working_subclasses(properties)
    if "ec_top_level_categories" in properties:
        _describe_ec_axis(properties)


def _build_property_schema(
    column: Any,
    json_schema_property: dict[str, Any],
    *,
    semantic_integer: bool = False,
) -> dict[str, Any]:
    base_type = "integer" if semantic_integer else _map_dtype_to_json_type(column.dtype)
    json_type: str | list[str]
    if column.nullable:
        json_type = [base_type, "null"]
    else:
        json_type = base_type

    return {
        "type": json_type,
        "nullable": bool(column.nullable),
        "description": column.description
        or json_schema_property.get("description")
        or "",
    }


def _build_contract(
    schema_cls: type[Any],
    entity: str,
    version: str,
) -> dict[str, Any]:
    schema = schema_cls.to_schema()
    json_schema = schema_cls.to_json_schema()

    properties: dict[str, dict[str, Any]] = {}
    required: list[str] = []

    for column_name, column in schema.columns.items():
        property_from_json_schema = json_schema.get("properties", {}).get(
            column_name, {}
        )
        export_name = _normalize_export_field_name(column_name)
        properties[export_name] = _build_property_schema(
            column,
            property_from_json_schema,
            semantic_integer=(entity, export_name) in SEMANTIC_INTEGER_TYPE_OVERRIDES,
        )
        if not column.nullable:
            required.append(export_name)

    provider, entity_type = entity.split("_", maxsplit=1)
    profile_identity = resolve_normalization_profile_identity(provider, entity_type)
    contract_payload: dict[str, Any] = {
        "$schema": f"{JSON_SCHEMA_DRAFT7_URI}#",
        "$version": version,
        "title": f"{schema_cls.__name__} Contract",
        "description": (
            f"Gold layer data contract for {entity}. "
            f"Auto-generated from Pandera schema {schema_cls.__name__}."
        ),
        "type": "object",
        "properties": properties,
        "required": sorted(required),
    }
    if profile_identity is not None:
        contract_payload["normalization_profile"] = {
            "ref": profile_identity.profile_name,
            "version": profile_identity.profile_version,
            "hash": profile_identity.profile_hash,
        }
    if entity == "chembl_publication_similarity":
        public_pair = {
            "required": ["publication_id1", "publication_id2"],
            "properties": {
                name: {"type": "string", "pattern": "^CHEMBL[1-9][0-9]*$"}
                for name in ("publication_id1", "publication_id2")
            },
        }
        # Draft 7 can express completeness, but not inequality between fields.
        # Silver/Gold dataframe validation also rejects self-pairs.
        contract_payload["anyOf"] = [
            public_pair,
            {
                "required": ["doc_1", "doc_2"],
                "properties": {
                    "doc_1": {"type": "integer", "minimum": 1},
                    "doc_2": {"type": "integer", "minimum": 1},
                    "publication_id1": {"type": "null"},
                    "publication_id2": {"type": "null"},
                },
            },
        ]
    return contract_payload


def _remove_stale_contracts(active_filenames: set[str]) -> None:
    retained_filenames = active_filenames | RETAINED_LEGACY_CONTRACT_FILENAMES
    for contract_path in sorted(CONTRACTS_DIR.glob("*.json")):
        if contract_path.name in retained_filenames:
            continue
        contract_path.unlink()
        print(f"Removed stale contract {contract_path}")


def _active_contract_filenames(schema_classes: list[type[Any]]) -> set[str]:
    filenames: set[str] = set()
    for schema_cls in schema_classes:
        entity = _class_to_entity(schema_cls.__name__)
        filenames.add(
            _filename_from_version(entity, _contract_version_for_entity(entity))
        )
    return filenames


def _schema_classes() -> list[type[Any]]:
    schema_classes: list[type[Any]] = []
    for export_name in gold_contracts.__all__:
        export_obj = getattr(gold_contracts, export_name)
        if inspect.isclass(export_obj) and export_name.endswith("GoldSchema"):
            schema_classes.append(export_obj)
    schema_classes.sort(key=lambda cls: cls.__name__)
    return schema_classes


def _describe_effective_enzyme_subclasses(contract: dict[str, Any]) -> None:
    properties = contract["properties"]
    properties["enzyme_subclass_projection_version"]["const"] = (
        ENZYME_SUBCLASS_PROJECTION_VERSION
    )
    properties["effective_subclasses"].update(
        _detail_logical_contract()["effective_subclasses"]
    )
    properties["effective_subclasses"]["x-bioetl-enzyme-evidence"] = (
        "Source-scoped EC decision. A deliberate abstention is encoded as []."
    )
    labels = (*EC_ENZYME_SUBCLASS_LABELS, MULTIFUNCTIONAL_ENZYME_SUBCLASS)
    contract["required"].append("enzyme_subclass_projection_version")
    contract["allOf"] = [
        {
            "if": {
                "properties": {"effective_class": {"const": "Enzyme"}},
                "required": ["effective_class"],
            },
            "then": {
                "properties": {
                    "effective_subclasses": {
                        "enum": [
                            "[]",
                            *(serialize_json_canonical([label]) for label in labels),
                        ]
                    }
                },
                "required": ["effective_subclasses"],
            },
        }
    ]


def _describe_effective_target_subclasses(
    contract: dict[str, Any],
    *,
    v4: bool = False,
) -> None:
    properties = contract["properties"]
    properties[EFFECTIVE_SUBCLASS_MARKER]["const"] = (
        EFFECTIVE_SUBCLASS_V4_VERSION if v4 else EFFECTIVE_SUBCLASS_VERSION
    )
    # Independent set copies — never mutate shared EFFECTIVE_SUBCLASS_LABELS
    # values (frozenset today; mutable sets would be polluted by ``|=``).
    labels_by_class = {
        parent: set(labels) for parent, labels in EFFECTIVE_SUBCLASS_LABELS.items()
    }
    if v4:
        properties[EFFECTIVE_SUBCLASS_V4_POLICY_FIELD]["const"] = (
            EFFECTIVE_SUBCLASS_V4_POLICY_SHA256
        )
        labels_by_class["Transporter"] |= {MULTIFUNCTIONAL_ENZYME_SUBCLASS}
    properties["effective_class"]["not"] = {
        "type": "string",
        "pattern": LEGACY_EFFECTIVE_CLASS_PATTERN,
    }
    properties["effective_subclasses"].update(
        _detail_logical_contract()["effective_subclasses"]
    )
    contract["required"].append(EFFECTIVE_SUBCLASS_MARKER)
    contract["allOf"] = [
        {
            "if": {
                "properties": {"effective_class": {"const": parent}},
                "required": ["effective_class"],
            },
            "then": {
                "properties": {
                    "effective_subclasses": {
                        "enum": [
                            serialize_json_canonical([label])
                            for label in sorted(labels)
                        ]
                    },
                    "target_subclass_evidence": {"type": "string"},
                },
                "required": ["effective_subclasses", "target_subclass_evidence"],
            },
        }
        for parent, labels in labels_by_class.items()
    ]
    nuclear_scope = {"effective_class": "Receptor", **NUCLEAR_RECEPTOR_MEMBERSHIP}
    nuclear_subclass = {"const": serialize_json_canonical([NUCLEAR_RECEPTOR_SUBCLASS])}
    # Match the label as a full element of the serialized JSON array.
    nuclear_element = rf'(?:\[|,)\s*"{NUCLEAR_RECEPTOR_SUBCLASS}"\s*(?:,|\])'
    contract["allOf"].append(
        {
            "if": {
                "properties": {
                    key: {"const": value} for key, value in nuclear_scope.items()
                },
                "required": sorted(nuclear_scope),
            },
            "then": {
                "properties": {
                    "effective_subclasses": nuclear_subclass,
                    "target_subclass_evidence": {"type": "string"},
                },
                "required": ["effective_subclasses", "target_subclass_evidence"],
            },
            "else": {
                "properties": {
                    "effective_subclasses": {
                        "not": {"type": "string", "pattern": nuclear_element}
                    }
                }
            },
        }
    )


def _describe_channel_priority(contract: dict[str, Any]) -> None:
    """Describe V200's channel-priority source and required compact provenance."""
    source = contract["properties"]["effective_source"]
    source["enum"] = [*V200_EFFECTIVE_SOURCES, None]
    condition = {
        "effective_class": {"const": "Ion Channel"},
        "target_subclass_evidence": {"type": "string"},
    }
    contract.setdefault("allOf", []).append(
        {
            "if": {
                "properties": {"effective_source": {"const": CHANNEL_PRIORITY_SOURCE}},
                "required": ["effective_source"],
            },
            "then": {"properties": condition, "required": sorted(condition)},
        }
    )
    contract["x-bioetl-rf117-channel-priority"] = {
        "proof_member": CHANNEL_PRIORITY_PROOF,
        "rule_id": CHANNEL_PRIORITY_RULE,
        "validation": "Canonical source replay binds the target identity, provider, profile, class conflict, original decision and actual policy witnesses before compaction; ordinary subclass and EC checks remain applicable.",
    }


def _composite_target_contract(schema: type[Any], version: str) -> dict[str, Any]:
    contract = _build_contract(schema, "composite_target", version)
    contract["properties"]["target_class_profile_sha256"]["pattern"] = (
        _TARGET_PROFILE_SHA256_PATTERN
    )
    if version in {"1.3.0", "1.4.0", "1.5.0", "1.6.0", "1.7.0", "2.0.0"}:
        contract["properties"]["iuphar_family_paths"].update(
            _detail_logical_contract()["iuphar_family_paths"]
        )
    if version in {"1.4.0", "1.5.0", "1.6.0", "1.7.0", "2.0.0"}:
        for field in ("iuphar_family_ids", "iuphar_subclasses"):
            contract["properties"][field].update(_detail_logical_contract()[field])
    _describe_target_axes(contract["properties"])
    if version == "1.6.0":
        _describe_effective_enzyme_subclasses(contract)
    if version in {"1.7.0", "2.0.0"}:
        _describe_effective_target_subclasses(contract, v4=version == "2.0.0")
    if version == "2.0.0":
        _describe_channel_priority(contract)
    contract["x-bioetl-schema-sha256"] = hashlib.sha256(
        canonical_json_dumps(schema.to_json_schema()).encode("utf-8")
    ).hexdigest()
    return contract


def _expected_artifacts() -> dict[Path, str]:
    schema_classes = _schema_classes()
    artifacts: dict[Path, str] = {}

    for schema_cls in schema_classes:
        entity = _class_to_entity(schema_cls.__name__)
        contract_version = _contract_version_for_entity(entity)
        filename = _filename_from_version(entity, contract_version)
        output_path = CONTRACTS_DIR / filename

        current_contract = _build_contract(schema_cls, entity, contract_version)
        if entity == "composite_target":
            profile_hash = current_contract["properties"]["target_class_profile_sha256"]
            profile_hash["pattern"] = _TARGET_PROFILE_SHA256_PATTERN
        artifacts[output_path] = (
            json.dumps(current_contract, indent=2, ensure_ascii=False) + "\n"
        )

    # The active V30 export remains byte-for-byte stable while V31 is opt-in.
    target_v31 = _build_contract(ChEMBLTargetGoldSchemaV31, "chembl_target", "3.1.0")
    profile_hash = target_v31["properties"]["target_class_profile_sha256"]
    profile_hash["pattern"] = _TARGET_PROFILE_SHA256_PATTERN
    # Preserve the original V31 publication metadata alongside its erratum.
    target_v31["normalization_profile"] = {
        "ref": "chembl.target",
        "version": "1.0.0",
        "hash": "7375d30c12f21a666d18023ef52d071e0971ae60b9cc66efc0197fa40ba273f6",
    }
    target_v31["x-bioetl-schema-sha256"] = target_v31_schema_hash()
    v31_path = CONTRACTS_DIR / "chembl_target_v3.1.json"
    artifacts[v31_path] = json.dumps(target_v31, indent=2, ensure_ascii=False) + "\n"
    v31_erratum = {
        "contract_ref": "chembl.target",
        "contract_version": "3.1.0",
        "published_artifact": f"../{v31_path.name}",
        "published_artifact_sha256": hashlib.sha256(
            artifacts[v31_path].encode("utf-8")
        ).hexdigest(),
        "json_pointer": "/normalization_profile/hash",
        "published_value": target_v31["normalization_profile"]["hash"],
        "corrected_value": target_v31_normalization_profile().identity.profile_hash,
    }
    artifacts[CONTRACTS_DIR / "errata" / v31_path.name] = (
        json.dumps(v31_erratum, indent=2) + "\n"
    )
    # V32 is selected only by an explicit table contract. V30 and V31 stay stable.
    target_v32 = _build_contract(ChEMBLTargetGoldSchemaV32, "chembl_target", "3.2.0")
    profile_hash_v32 = target_v32["properties"]["target_class_profile_sha256"]
    profile_hash_v32["pattern"] = _TARGET_PROFILE_SHA256_PATTERN
    for name, annotation in _detail_logical_contract().items():
        target_v32["properties"][name].update(annotation)
    detail_profile = target_v32_normalization_profile().identity
    target_v32["normalization_profile"] = {
        "ref": detail_profile.profile_name,
        "version": detail_profile.profile_version,
        "hash": detail_profile.profile_hash,
    }
    target_v32["x-bioetl-schema-sha256"] = target_v32_schema_hash()
    target_v32["x-bioetl-physical-contract"] = "3.2.0"
    target_v32["x-bioetl-computational-contract"] = "independent"
    artifacts[CONTRACTS_DIR / "chembl_target_v3.2.json"] = (
        json.dumps(target_v32, indent=2, ensure_ascii=False) + "\n"
    )

    for schema, version, profile, schema_hash in (
        (
            ChEMBLTargetGoldSchemaV33,
            "3.3.0",
            target_v33_normalization_profile,
            target_v33_schema_hash,
        ),
        (
            ChEMBLTargetGoldSchemaV34,
            "3.4.0",
            target_v34_normalization_profile,
            target_v34_schema_hash,
        ),
        (
            ChEMBLTargetGoldSchemaV35,
            "3.5.0",
            target_v35_normalization_profile,
            target_v35_schema_hash,
        ),
        (
            ChEMBLTargetGoldSchemaV36,
            "3.6.0",
            target_v36_normalization_profile,
            target_v36_schema_hash,
        ),
        (
            ChEMBLTargetGoldSchemaV37,
            "3.7.0",
            target_v37_normalization_profile,
            target_v37_schema_hash,
        ),
        (
            ChEMBLTargetGoldSchemaV40,
            "4.0.0",
            target_v40_normalization_profile,
            target_v40_schema_hash,
        ),
    ):
        contract = _build_contract(schema, "chembl_target", version)
        contract["properties"]["target_class_profile_sha256"]["pattern"] = (
            _TARGET_PROFILE_SHA256_PATTERN
        )
        for name, annotation in _detail_logical_contract().items():
            contract["properties"][name].update(annotation)
        _describe_target_axes(contract["properties"])
        if version == "3.6.0":
            _describe_effective_enzyme_subclasses(contract)
        if version in {"3.7.0", "4.0.0"}:
            _describe_effective_target_subclasses(contract, v4=version == "4.0.0")
        identity = profile().identity
        contract["normalization_profile"] = {
            "ref": identity.profile_name,
            "version": identity.profile_version,
            "hash": identity.profile_hash,
        }
        contract["x-bioetl-schema-sha256"] = schema_hash()
        contract["x-bioetl-physical-contract"] = version
        contract["x-bioetl-computational-contract"] = "independent"
        artifacts[
            CONTRACTS_DIR / f"chembl_target_v{version.removesuffix('.0')}.json"
        ] = json.dumps(contract, indent=2, ensure_ascii=False) + "\n"

    for schema, version in (
        (CompositeTargetGoldSchemaV120, "1.2.0"),
        (CompositeTargetGoldSchemaV130, "1.3.0"),
        (CompositeTargetGoldSchemaV140, "1.4.0"),
        (CompositeTargetGoldSchemaV150, "1.5.0"),
        (CompositeTargetGoldSchemaV160, "1.6.0"),
        (CompositeTargetGoldSchemaV170, "1.7.0"),
        (CompositeTargetGoldSchemaV200, "2.0.0"),
    ):
        contract = _composite_target_contract(schema, version)
        minor = version.removesuffix(".0")
        artifacts[CONTRACTS_DIR / f"composite_target_v{minor}.json"] = (
            json.dumps(contract, indent=2, ensure_ascii=False) + "\n"
        )

    return artifacts


def _stale_artifacts(expected: dict[Path, str]) -> list[Path]:
    stale = [
        path
        for path, content in expected.items()
        if not path.exists() or path.read_text(encoding="utf-8") != content
    ]
    active_contracts = {path.name for path in expected if path.parent == CONTRACTS_DIR}
    stale.extend(
        path
        for path in sorted(CONTRACTS_DIR.glob("*.json"))
        if path.name not in active_contracts
        and path.name not in RETAINED_LEGACY_CONTRACT_FILENAMES
    )
    return sorted(set(stale))


def generate_contracts(*, check: bool = False) -> int:
    expected = _expected_artifacts()
    stale = _stale_artifacts(expected)
    if check:
        if stale:
            for path in stale:
                print(f"Stale generated artifact: {path}")
            return 1
        print("Gold contract artifacts are current")
        return 0

    CONTRACTS_DIR.mkdir(parents=True, exist_ok=True)
    _remove_stale_contracts(
        {path.name for path in expected if path.parent == CONTRACTS_DIR}
    )
    for output_path, content in expected.items():
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(content, encoding="utf-8", newline="\n")
        print(f"Generated {output_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for schema router compatibility."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Fail when generated contracts are stale without writing files.",
    )
    args = parser.parse_args(argv)
    return generate_contracts(check=args.check)


if __name__ == "__main__":
    raise SystemExit(main())

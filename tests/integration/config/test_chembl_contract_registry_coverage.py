# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""Integration tests for shipped ChEMBL Gold contract registry coverage."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from bioetl.infrastructure.config.dq_contract_config_loader import (
    DQContractConfigLoader,
)
from bioetl.infrastructure.control_plane import FileContractRegistryStore
from bioetl.domain.normalization.profiles.registry import (
    resolve_normalization_profile_identity,
)
from bioetl.composition.factories.pipeline._registry_manifest_chembl import (
    CHEMBL_PIPELINE_CONFIGS,
)

_REGISTRY_PATH = Path("configs/base/contract_registry.yaml")
_CONFIGS_ROOT = Path("configs")
_FIXTURE_GAPS_PATH = _CONFIGS_ROOT / "base" / "bronze_fixture_gaps.yaml"
_FIXTURE_MANIFEST_PATH = _CONFIGS_ROOT / "base" / "bronze_fixture_manifest.yaml"

_EXPECTED_CHEMBL_CONTRACT_SURFACE: dict[str, dict[str, str]] = {
    "chembl.activity": {
        "source_path": "../../src/bioetl/domain/contracts/gold/_chembl_activity_assay_schemas.py",
        "artifact": "../../docs/04-reference/contracts/gold/chembl_activity_v1.0.json",
        "contract_version": "1.0.0",
    },
    "chembl.assay": {
        "source_path": "../../src/bioetl/domain/contracts/gold/_chembl_activity_assay_schemas.py",
        "artifact": "../../docs/04-reference/contracts/gold/chembl_assay_v1.0.json",
        "contract_version": "1.0.0",
    },
    "chembl.assay_parameters": {
        "source_path": "../../src/bioetl/domain/contracts/gold/_chembl_activity_assay_schemas.py",
        "artifact": "../../docs/04-reference/contracts/gold/chembl_assay_parameters_v2.0.json",
        "contract_version": "2.0.0",
        "normalization_profile_hash": "87a2e294b54c372de8809ade9934fedf365db07853c13a2d25dcc45a767ff729",
    },
    "chembl.cell_line": {
        "source_path": "../../src/bioetl/domain/contracts/gold/_chembl_reference_publication_schemas.py",
        "artifact": "../../docs/04-reference/contracts/gold/chembl_cell_line_v1.0.json",
        "contract_version": "1.0.0",
        "normalization_profile_hash": "67afc659888120d566f89e83b0d7df21eac5b68d7c53e475c8edaf611f8a9c79",
    },
    "chembl.compound_record": {
        "source_path": "../../src/bioetl/domain/contracts/gold/_chembl_reference_publication_schemas.py",
        "artifact": "../../docs/04-reference/contracts/gold/chembl_compound_record_v1.0.json",
        "contract_version": "1.0.0",
        "normalization_profile_hash": "66d1e0248a0dfea6ee45f88c9e14d551bc072a2e6d95e123456d787a975b4684",
    },
    "chembl.molecule": {
        "source_path": "../../src/bioetl/domain/contracts/gold/_chembl_molecule_protein_schemas.py",
        "artifact": "../../docs/04-reference/contracts/gold/chembl_molecule_v1.0.json",
        "contract_version": "1.0.0",
        "normalization_profile_hash": "6e164cc96d7ae16bfd2df7e712f5d4f2534cd6e9f7334bd38aec36fa396b1f2b",
    },
    "chembl.protein_class": {
        "source_path": "../../src/bioetl/domain/contracts/gold/_chembl_molecule_protein_schemas.py",
        "artifact": "../../docs/04-reference/contracts/gold/chembl_protein_class_v1.0.json",
        "contract_version": "1.0.0",
        "normalization_profile_hash": "bbe60d25376d451e1adaea0d48eafbee3f5420e33e7a163b502d7e1930be0b90",
    },
    "chembl.publication": {
        "source_path": "../../src/bioetl/domain/contracts/gold/_chembl_reference_publication_schemas.py",
        "artifact": "../../docs/04-reference/contracts/gold/chembl_publication_v1.0.json",
        "contract_version": "1.0.0",
        "normalization_profile_hash": "cd01070bbbfeb8c2d8602f095c4ec3905f2687ac539ad5d006f0c4f498d873cf",
    },
    "chembl.publication_similarity": {
        "source_path": "../../src/bioetl/domain/contracts/gold/_chembl_reference_publication_schemas.py",
        "artifact": "../../docs/04-reference/contracts/gold/chembl_publication_similarity_v2.0.json",
        "contract_version": "2.0.0",
        "normalization_profile_hash": "b34fa496209cb02f01f196eaaaa75893034897b7a8a94ddb0a9299343d985c61",
    },
    "chembl.publication_term": {
        "source_path": "../../src/bioetl/domain/contracts/gold/_chembl_reference_publication_schemas.py",
        "artifact": "../../docs/04-reference/contracts/gold/chembl_publication_term_v1.0.json",
        "contract_version": "1.0.0",
        "normalization_profile_hash": "ecab0661137d9bda7e23aa97c5ab4240d44235381c999fa7d49a5466d251da0d",
    },
    "chembl.subcellular_fraction": {
        "source_path": "../../src/bioetl/domain/contracts/gold/_chembl_target_lookup_schemas.py",
        "artifact": "../../docs/04-reference/contracts/gold/chembl_subcellular_fraction_v1.0.json",
        "contract_version": "1.0.0",
        "normalization_profile_hash": "5c5489251189638b12ff5f1102ae8440f31e24b67ff78d7674f7e63b95cbb21a",
    },
    "chembl.target": {
        "source_path": "../../src/bioetl/domain/contracts/gold/_chembl_target_lookup_schemas.py",
        "artifact": "../../docs/04-reference/contracts/gold/chembl_target_v3.0.json",
        "enrich_artifact": "../../docs/04-reference/contracts/gold/chembl_target_v3.1.json",
        "detail_artifact": "../../docs/04-reference/contracts/gold/chembl_target_v3.2.json",
        "contract_version": "3.0.0",
        # V31 published hash 7375d30c... must match runtime resolver (ADR-036).
        # Dead literal a503ff9f (V30) removed — asserts now come from resolver.
        "normalization_profile_hash": "7375d30c12f21a666d18023ef52d071e0971ae60b9cc66efc0197fa40ba273f6",
    },
    "chembl.target_component": {
        "source_path": "../../src/bioetl/domain/contracts/gold/_chembl_target_lookup_schemas.py",
        "artifact": "../../docs/04-reference/contracts/gold/chembl_target_component_v1.0.json",
        "contract_version": "1.0.0",
        "normalization_profile_hash": "653ad5fcf9dbad98383a9dabd50f8f29f9c529e1326803a883573cf38074096e",
    },
    "chembl.target_protein_classification": {
        "source_path": "../../src/bioetl/domain/contracts/gold/_chembl_target_lookup_schemas.py",
        "artifact": "../../docs/04-reference/contracts/gold/chembl_target_protein_classification_v2.2.json",
        "contract_version": "2.2.0",
    },
    "chembl.tissue": {
        "source_path": "../../src/bioetl/domain/contracts/gold/_chembl_target_lookup_schemas.py",
        "artifact": "../../docs/04-reference/contracts/gold/chembl_tissue_v1.0.json",
        "contract_version": "1.0.0",
        "normalization_profile_hash": "b3a72ff94b9aa6a85ad470ddf865d3213c505beae1d1e2cdaf4971a5a8fdc952",
    },
}

_EXPECTED_CHEMBL_SEMANTIC_DQ_RULES: dict[str, frozenset[str]] = {
    "chembl_activity": frozenset(
        {
            "standard_units_allowed",
            "standard_relation_allowed",
            "standard_flag_boolean",
            "potential_duplicate_flag",
            "manual_curation_flag",
            "taxonomy_id_positive",
            "action_type_allowed_or_unknown",
            "value_requires_units",
        }
    ),
    "chembl_molecule": frozenset(
        {
            "molecule_type_allowed",
            "max_phase_range",
            "structure_type_allowed",
            "therapeutic_flag_boolean",
            "black_box_warning_boolean",
            "withdrawn_flag_boolean",
            "oral_boolean",
            "parenteral_boolean",
            "topical_boolean",
            "first_in_class_boolean",
            "prodrug_boolean",
            "natural_product_boolean",
        }
    ),
    "chembl_target_protein_classification": frozenset(
        {
            "TT-001",
            "TT-002",
            "TT-003",
            "TT-004",
            "TT-005",
            "TT-006",
            "TT-007",
            "TT-008",
            "TT-009",
            "TT-010",
        }
    ),
}


@pytest.mark.integration
def test_chembl_contract_registry_covers_all_shipped_gold_surfaces() -> None:
    """Registry must cover the full shipped ChEMBL Gold contract surface."""
    store = FileContractRegistryStore(_REGISTRY_PATH)
    registry = store.load()

    chembl_entries = {
        contract_ref: entry
        for contract_ref, entry in registry.entries.items()
        if contract_ref.startswith("chembl.")
    }

    assert set(chembl_entries) == set(_EXPECTED_CHEMBL_CONTRACT_SURFACE)
    for contract_ref, expected in _EXPECTED_CHEMBL_CONTRACT_SURFACE.items():
        entry = chembl_entries[contract_ref]
        assert entry.source_path == expected["source_path"]
        artifacts = [expected["artifact"]]
        if "enrich_artifact" in expected:
            artifacts.append(expected["enrich_artifact"])
        if "detail_artifact" in expected:
            artifacts.append(expected["detail_artifact"])
        assert entry.published_artifacts == artifacts
        assert entry.identity.contract_version == expected["contract_version"]
        assert entry.identity.dq_policy_ref == "chembl.dq.v1"
        assert entry.identity.rule_bundle_version == "dq-rules.v1.0"
        profile_identity = resolve_normalization_profile_identity(
            "chembl", contract_ref.split(".", maxsplit=1)[1]
        )
        assert profile_identity is not None
        assert entry.identity.normalization_profile_ref == profile_identity.profile_name
        assert (
            entry.identity.normalization_profile_version
            == profile_identity.profile_version
        )
        assert (
            entry.identity.normalization_profile_hash == profile_identity.profile_hash
        )
        assert entry.dq_policy_ref == "chembl.dq.v1"
        assert entry.rule_bundle_version == "dq-rules.v1.0"
        assert entry.normalization_profile_ref == profile_identity.profile_name
        assert entry.normalization_profile_version == profile_identity.profile_version
        assert entry.normalization_profile_hash == profile_identity.profile_hash


@pytest.mark.integration
def test_chembl_contract_registry_paths_are_filesystem_consistent() -> None:
    """All registered ChEMBL contract sources and artifacts must exist."""
    store = FileContractRegistryStore(_REGISTRY_PATH)
    registry = store.load()

    result = store.validate_filesystem_consistency(registry)

    chembl_issues = [
        issue for issue in result.issues if issue.contract_ref.startswith("chembl.")
    ]
    assert chembl_issues == []


@pytest.mark.integration
def test_chembl_activity_contract_is_registry_published_and_active_when_gold_enabled() -> (
    None
):
    """chembl.activity must stay registry-published and active while the Gold runtime is enabled."""
    activity_config = _CONFIGS_ROOT / "entities" / "chembl" / "activity.yaml"
    config = yaml.safe_load(activity_config.read_text(encoding="utf-8"))
    store = FileContractRegistryStore(_REGISTRY_PATH)
    registry = store.load()

    assert config["pipeline"]["sink"]["gold"]["enabled"] is True
    assert registry.entries["chembl.activity"].status.value == "active"


@pytest.mark.integration
def test_deprecated_chembl_contract_registry_surfaces_have_migration_guides() -> None:
    """Deprecated ChEMBL contract refs must document their replacement or shutdown path."""
    store = FileContractRegistryStore(_REGISTRY_PATH)
    registry = store.load()

    missing_guides = [
        contract_ref
        for contract_ref, entry in sorted(registry.entries.items())
        if contract_ref.startswith("chembl.")
        and entry.status.value == "deprecated"
        and not entry.migration_guides
    ]

    assert missing_guides == []


@pytest.mark.integration
def test_specialized_chembl_fixture_surfaces_are_manifest_backed_and_active() -> None:
    """Specialized ChEMBL fixture surfaces must resolve through tracked manifest evidence."""
    manifest_payload = (
        yaml.safe_load(_FIXTURE_MANIFEST_PATH.read_text(encoding="utf-8")) or {}
    )
    fixtures = manifest_payload.get("fixtures", {})
    store = FileContractRegistryStore(_REGISTRY_PATH)
    registry = store.load()

    expected = {
        "chembl/assay_parameters": "chembl.assay_parameters",
        "chembl/publication_similarity": "chembl.publication_similarity",
        "chembl/publication_term": "chembl.publication_term",
        "chembl/subcellular_fraction": "chembl.subcellular_fraction",
    }
    assert isinstance(fixtures, dict)

    for fixture_name, _contract_ref in expected.items():
        entry = fixtures.get(fixture_name)
        assert isinstance(entry, dict), (
            f"missing fixture manifest entry: {fixture_name}"
        )
        assert entry.get("fixture_kind") == "tracked_ci_sample"
        assert entry.get("records") == 20
        assert isinstance(entry.get("source_entity"), str)
        assert isinstance(entry.get("extraction_contract"), str)

    assert all(
        registry.entries[contract_ref].status.value == "active"
        for contract_ref in expected.values()
    )


@pytest.mark.integration
@pytest.mark.parametrize("contract_ref", sorted(_EXPECTED_CHEMBL_CONTRACT_SURFACE))
def test_chembl_contract_loader_resolves_each_registered_surface(
    contract_ref: str,
) -> None:
    """Each registered ChEMBL Gold surface must have a matching DQ contract file."""
    loader = DQContractConfigLoader(_CONFIGS_ROOT)
    pipeline_name = contract_ref.replace(".", "_")

    dq_config = loader.load_dq_config_for_pipeline(pipeline_name)

    assert dq_config.contract_ref == contract_ref
    expected_version = _EXPECTED_CHEMBL_CONTRACT_SURFACE[contract_ref][
        "contract_version"
    ]
    assert dq_config.contract_version == expected_version
    assert dq_config.rule_bundle_version == "dq-rules.v1.0"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("pipeline_name", "expected_rule_ids"),
    sorted(_EXPECTED_CHEMBL_SEMANTIC_DQ_RULES.items()),
)
def test_chembl_semantic_rules_are_governed_by_dq_contracts(
    pipeline_name: str,
    expected_rule_ids: frozenset[str],
) -> None:
    """High-risk ChEMBL semantic checks must be contract-governed."""
    dq_config = DQContractConfigLoader(_CONFIGS_ROOT).load_dq_config_for_pipeline(
        pipeline_name
    )

    configured_rule_ids = {
        rule_id for rule_id, _disposition in dq_config.disposition_overrides
    }

    assert expected_rule_ids <= configured_rule_ids
    assert dq_config.soft_fail_threshold < dq_config.hard_fail_threshold


@pytest.mark.integration
def test_chembl_registry_fixture_and_contract_surfaces_stay_in_dynamic_parity() -> None:
    """Every shipped ChEMBL pipeline must stay aligned across registry, fixture, and contract surfaces."""
    manifest_payload = (
        yaml.safe_load(_FIXTURE_MANIFEST_PATH.read_text(encoding="utf-8")) or {}
    )
    fixtures = manifest_payload.get("fixtures", {})
    assert isinstance(fixtures, dict)

    store = FileContractRegistryStore(_REGISTRY_PATH)
    registry = store.load()

    for config in CHEMBL_PIPELINE_CONFIGS:
        fixture_key = f"{config.provider}/{config.entity_type}"
        contract_ref = f"{config.provider}.{config.entity_type}"
        pipeline_name = config.pipeline_name

        fixture_entry = fixtures.get(fixture_key)
        assert isinstance(fixture_entry, dict), (
            f"{pipeline_name}: missing Bronze fixture manifest entry {fixture_key}"
        )
        assert fixture_entry.get("fixture_kind") == "tracked_ci_sample"
        assert fixture_entry.get("validation_status") == "valid"
        fixture_path = fixture_entry.get("fixture_path")
        assert isinstance(fixture_path, str)
        assert (_CONFIGS_ROOT.parent / fixture_path).exists(), (
            f"{pipeline_name}: missing tracked fixture file {fixture_path}"
        )
        assert fixture_entry.get("records") == 20

        registry_entry = registry.entries.get(contract_ref)
        assert registry_entry is not None, (
            f"{pipeline_name}: missing contract registry entry {contract_ref}"
        )
        assert registry_entry.status.value == "active"

        dq_config = DQContractConfigLoader(_CONFIGS_ROOT).load_dq_config_for_pipeline(
            pipeline_name
        )
        assert dq_config.contract_ref == contract_ref

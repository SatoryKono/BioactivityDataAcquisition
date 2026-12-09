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
"""Registry and DQ coverage for active standard pipeline contract surfaces."""

from __future__ import annotations

from dataclasses import replace
import hashlib
import json
from pathlib import Path

import pytest
import yaml

from bioetl.composition.bootstrap.assembly.target_classification_identity import (
    apply_target_contract_identity,
    target_classification_normalization_identity,
)
from bioetl.composition.runtime_builders.config_access import load_pipeline_config
from bioetl.domain.composite import CompositeConfig
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v31_normalization_profile,
)
from bioetl.domain.transformations import canonical_json_dumps
from bioetl.infrastructure.config.composite_config_api import (
    load_composite_config,
    resolve_composite_gold_schema,
)
from bioetl.infrastructure.config.contract_identity_resolution import (
    resolve_contract_identity,
)
from bioetl.infrastructure.config.contract_registry_loader import (
    load_contract_registry_entry,
    select_contract_registry_identity,
)
from bioetl.infrastructure.config.dq_contract_config_loader import (
    DQContractConfigLoader,
)
from bioetl.infrastructure.control_plane import FileContractRegistryStore
from bioetl.infrastructure.control_plane.file_contract_registry_store import (
    resolve_path,
)
from scripts.engineering.qa.generate_semantic_pipeline_audit import (
    resolve_latest_gold_contract_path,
)

_CONFIGS_ROOT = Path("configs")
_ENTITY_CONFIGS_ROOT = _CONFIGS_ROOT / "entities"
_REGISTRY_PATH = _CONFIGS_ROOT / "base" / "contract_registry.yaml"
_FIXTURE_GAPS_PATH = _CONFIGS_ROOT / "base" / "bronze_fixture_gaps.yaml"
_FIXTURE_MANIFEST_PATH = _CONFIGS_ROOT / "base" / "bronze_fixture_manifest.yaml"
_GOLD_CONTRACTS_ROOT = Path("docs/04-reference/contracts/gold")
_STANDARD_CONTRACT_PROVIDERS = {
    "chembl",
    "crossref",
    "openalex",
    "pubchem",
    "pubmed",
    "semanticscholar",
    "uniprot",
}
_SPECIALIZED_CHEMBL_FIXTURE_CONTRACT_REFS = {
    "chembl.assay_parameters",
    "chembl.publication_similarity",
    "chembl.publication_term",
    "chembl.subcellular_fraction",
}
_ALLOWED_ACTIVE_REGISTRY_REFS_WITHOUT_ENTITY_CONFIG: frozenset[str] = frozenset(
    {
        # Derived Gold relation produced from chembl_target, chembl_target_component,
        # and chembl_protein_class rather than a standalone provider endpoint.
        "chembl.target_protein_classification",
    }
)


def _active_standard_contract_refs() -> dict[str, str]:
    """Return pipeline_name -> contract_ref for active non-composite surfaces."""
    refs: dict[str, str] = {}
    for config_path in sorted(_ENTITY_CONFIGS_ROOT.glob("*/*.yaml")):
        provider = config_path.parent.name
        if provider not in _STANDARD_CONTRACT_PROVIDERS:
            continue
        if not _gold_runtime_enabled(config_path):
            continue
        entity = config_path.stem
        pipeline_name = f"{provider}_{entity}"
        refs[pipeline_name] = f"{provider}.{entity}"
    return refs


def _gold_runtime_enabled(config_path: Path) -> bool:
    """Return True when an entity config publishes a live Gold runtime surface."""
    config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    pipeline = config.get("pipeline")
    if not isinstance(pipeline, dict):
        return True
    sink = pipeline.get("sink")
    if not isinstance(sink, dict):
        return True
    gold = sink.get("gold")
    if not isinstance(gold, dict):
        return True
    enabled = gold.get("enabled")
    return True if enabled is None else bool(enabled)


def _fixture_gap_payload() -> dict[str, object]:
    payload = yaml.safe_load(_FIXTURE_GAPS_PATH.read_text(encoding="utf-8")) or {}
    assert isinstance(payload, dict)
    return payload


def _fixture_manifest_payload() -> dict[str, object]:
    payload = yaml.safe_load(_FIXTURE_MANIFEST_PATH.read_text(encoding="utf-8")) or {}
    assert isinstance(payload, dict)
    return payload


@pytest.mark.integration
def test_contract_registry_covers_active_standard_provider_surfaces() -> None:
    """Every active standard provider/entity config must be registry-governed."""
    registry = FileContractRegistryStore(_REGISTRY_PATH).load()
    expected_refs = set(_active_standard_contract_refs().values())

    assert expected_refs <= set(registry.entries), (
        "Contract registry missing active provider surfaces: "
        f"{sorted(expected_refs - set(registry.entries))}"
    )


@pytest.mark.integration
def test_contract_registry_dq_identity_metadata_is_entry_aligned() -> None:
    """Registry DQ identity anchors must match entry-level metadata."""
    registry = FileContractRegistryStore(_REGISTRY_PATH).load()

    mismatches = [
        contract_ref
        for contract_ref, entry in sorted(registry.entries.items())
        if entry.identity.dq_policy_ref != entry.dq_policy_ref
        or entry.identity.rule_bundle_version != entry.rule_bundle_version
    ]

    assert mismatches == []


@pytest.mark.integration
@pytest.mark.parametrize(
    ("ref", "pipeline", "active_version", "inactive_version"),
    [
        ("chembl.target", "chembl_target", "3.0.0", "3.3.0"),
        ("composite.target", "composite_target", "1.1.0", "1.2.0"),
    ],
)
def test_prepared_extended_contract_does_not_activate_registry_or_dq(
    ref: str, pipeline: str, active_version: str, inactive_version: str
) -> None:
    """Retain the fixed EX-012 cases for the earliest extended descriptors."""
    _assert_prepared_contract_keeps_default(
        ref, pipeline, active_version, inactive_version
    )


@pytest.mark.integration
@pytest.mark.parametrize(
    ("ref", "pipeline", "active_version", "inactive_version"),
    [
        *(
            ("chembl.target", "chembl_target", "3.0.0", f"3.{minor}.0")
            for minor in range(4, 8)
        ),
        *(
            ("composite.target", "composite_target", "1.1.0", f"1.{minor}.0")
            for minor in range(3, 8)
        ),
    ],
)
def test_later_target_descriptors_keep_the_registry_default(
    ref: str, pipeline: str, active_version: str, inactive_version: str
) -> None:
    _assert_prepared_contract_keeps_default(
        ref, pipeline, active_version, inactive_version
    )


def _assert_prepared_contract_keeps_default(
    ref: str, pipeline: str, active_version: str, inactive_version: str
) -> None:
    registry = FileContractRegistryStore(_REGISTRY_PATH).load()
    entry = registry.entries[ref]
    candidate = registry.get_entry_by_version(ref, inactive_version)
    dq = DQContractConfigLoader(_CONFIGS_ROOT).load_dq_config_for_pipeline(pipeline)
    suffix = ".".join(inactive_version.split(".")[:2])
    prepared = _GOLD_CONTRACTS_ROOT / f"{pipeline}_v{suffix}.json"

    assert prepared.exists()
    assert candidate is not None
    assert candidate.status.value == "experimental"
    published = json.loads(prepared.read_text(encoding="utf-8"))
    assert published["$version"] == candidate.identity.contract_version
    assert published["x-bioetl-schema-sha256"] == candidate.identity.schema_hash
    assert prepared.resolve() in {
        resolve_path(path, _REGISTRY_PATH.parent).resolve()
        for path in candidate.published_artifacts
    }
    assert candidate.identity.dq_policy_ref == entry.identity.dq_policy_ref
    assert candidate.identity.rule_bundle_version == dq.rule_bundle_version
    assert entry.identity.contract_version == active_version
    assert dq.contract_ref == ref
    assert dq.contract_version == active_version
    assert dq.rule_bundle_version == entry.identity.rule_bundle_version
    assert prepared.resolve() not in {
        resolve_path(path, _REGISTRY_PATH.parent).resolve()
        for path in entry.published_artifacts
    }
    assert resolve_latest_gold_contract_path(pipeline).resolve() != prepared.resolve()


@pytest.mark.integration
@pytest.mark.parametrize("version", [f"1.{minor}.0" for minor in range(1, 8)])
def test_composite_target_effective_config_binds_contract_tuple(version: str) -> None:
    """An explicit config selects the same model, registry, artifact and DQ version."""
    default_config = load_composite_config("target")
    assert default_config.gold_contract_version == "1.7.0"
    configured = replace(default_config, gold_contract_version=version)
    effective = CompositeConfig.from_dict(configured.to_dict())
    schema = resolve_composite_gold_schema(
        "target", version=effective.gold_contract_version
    )
    assert schema is not None
    digest = hashlib.sha256(
        canonical_json_dumps(schema.to_json_schema()).encode("utf-8")
    ).hexdigest()
    identity = select_contract_registry_identity(
        load_contract_registry_entry("composite.target"), version
    )
    published = json.loads(
        (_GOLD_CONTRACTS_ROOT / f"composite_target_v{version[:3]}.json").read_text(
            encoding="utf-8"
        )
    )
    dq = DQContractConfigLoader(_CONFIGS_ROOT).load_dq_config_for_pipeline(
        "composite_target", contract_version=version
    )
    assert effective.gold_contract_version == identity["contract_version"] == version
    assert digest == identity["schema_hash"]
    if version != "1.1.0":
        assert digest == published["x-bioetl-schema-sha256"]
    assert published["$version"] == dq.contract_version == version
    assert dq.contract_ref == "composite.target"
    assert dq.rule_bundle_version == identity["rule_bundle_version"]


@pytest.mark.integration
@pytest.mark.parametrize("version", [f"1.{minor}.0" for minor in range(2, 8)])
def test_composite_candidate_runtime_registry_and_export_agree(version: str) -> None:
    """The opt-in runtime and golden contract describe exactly the same version."""
    registry = FileContractRegistryStore(_REGISTRY_PATH).load()
    candidate = registry.get_entry_by_version("composite.target", version)
    assert candidate is not None
    schema = resolve_composite_gold_schema("target", version=version)
    assert schema is not None
    suffix = version.removesuffix(".0")
    path = _GOLD_CONTRACTS_ROOT / f"composite_target_v{suffix}.json"
    entry = load_contract_registry_entry("composite.target")
    assert entry["prepared_versions"][version]["status"] == "inactive"
    prepared = select_contract_registry_identity(entry, version)
    published = json.loads(Path(path).read_text(encoding="utf-8"))
    assert candidate.identity.schema_hash == prepared["schema_hash"]
    assert prepared["schema_hash"] == published["x-bioetl-schema-sha256"]
    assert (
        prepared["schema_hash"]
        == hashlib.sha256(
            canonical_json_dumps(schema.to_json_schema()).encode("utf-8")
        ).hexdigest()
    )
    for field in (
        "dq_policy_ref",
        "rule_bundle_version",
        "normalization_profile_ref",
        "normalization_profile_version",
        "normalization_profile_hash",
    ):
        assert getattr(candidate.identity, field) == prepared[field]
    dq = DQContractConfigLoader(_CONFIGS_ROOT).load_dq_config_for_pipeline(
        "composite_target", contract_version=version
    )
    assert dq.contract_version == version
    assert dq.rule_bundle_version == prepared["rule_bundle_version"]


@pytest.mark.integration
@pytest.mark.parametrize("version", [f"3.{minor}.0" for minor in range(1, 8)])
def test_explicit_standalone_version_binds_published_schema_and_profile(
    version: str,
) -> None:
    """An explicit enrich selection binds its schema without changing DQ policy."""
    config = load_pipeline_config("chembl_target")
    config = config.model_copy(
        update={
            "target_classification": config.target_classification.model_copy(
                update={"mode": "enrich", "table_contract": version}
            )
        }
    )
    base_identity = resolve_contract_identity(
        provider="chembl", entity="target", strict=True
    )
    identity = apply_target_contract_identity(config, base_identity)
    profile = target_classification_normalization_identity(config)
    suffix = ".".join(version.split(".")[:2])
    published = json.loads(
        (_GOLD_CONTRACTS_ROOT / f"chembl_target_v{suffix}.json").read_text(
            encoding="utf-8"
        )
    )
    dq = DQContractConfigLoader(_CONFIGS_ROOT).load_dq_config_for_pipeline(
        "chembl_target"
    )

    assert identity.contract_version == published["$version"] == version
    assert identity.contract_schema_hash == published["x-bioetl-schema-sha256"]
    assert profile == (
        identity.normalization_profile_ref,
        identity.normalization_profile_version,
        identity.normalization_profile_hash,
    )
    entry = load_contract_registry_entry("chembl.target")
    if version in entry["prepared_versions"]:
        assert entry["prepared_versions"][version]["status"] == "inactive"
        prepared = select_contract_registry_identity(entry, version)
        assert prepared["schema_hash"] == identity.contract_schema_hash
        assert (
            prepared["normalization_profile_hash"]
            == identity.normalization_profile_hash
        )
    if version not in {"3.1.0", "3.2.0"}:
        candidate = (
            FileContractRegistryStore(_REGISTRY_PATH)
            .load()
            .get_entry_by_version("chembl.target", version)
        )
        assert candidate is not None
        assert candidate.identity.schema_hash == identity.contract_schema_hash
        assert profile == (
            candidate.identity.normalization_profile_ref,
            candidate.identity.normalization_profile_version,
            candidate.identity.normalization_profile_hash,
        )
    assert identity.contract_ref == dq.contract_ref
    assert identity.dq_policy_ref == base_identity.dq_policy_ref
    if version == "3.6.0":
        assert identity.rule_bundle_version == "enzyme-ec-subclasses-2.0.0"
        assert dq.rule_bundle_version == base_identity.rule_bundle_version
    else:
        assert identity.rule_bundle_version == dq.rule_bundle_version
    # The base DQ contract pin identifies the default selection.
    assert dq.contract_version == base_identity.contract_version == "3.0.0"


@pytest.mark.integration
def test_v31_normalization_erratum_binds_published_bytes_and_runtime_profile() -> None:
    published_path = _GOLD_CONTRACTS_ROOT / "chembl_target_v3.1.json"
    published_bytes = published_path.read_bytes()
    published = json.loads(published_bytes)
    erratum_path = _GOLD_CONTRACTS_ROOT / "errata" / published_path.name
    erratum = json.loads(erratum_path.read_bytes())
    runtime = target_v31_normalization_profile().identity

    assert erratum["contract_ref"] == "chembl.target"
    assert erratum["contract_version"] == published["$version"] == "3.1.0"
    assert (
        erratum_path.parent / erratum["published_artifact"]
    ).resolve() == published_path.resolve()
    assert (
        erratum["published_artifact_sha256"]
        == hashlib.sha256(published_bytes).hexdigest()
    )
    assert erratum["json_pointer"] == "/normalization_profile/hash"
    assert erratum["published_value"] == published["normalization_profile"]["hash"]
    assert erratum["corrected_value"] == runtime.profile_hash
    assert erratum["published_value"] != erratum["corrected_value"]


@pytest.mark.integration
def test_active_contract_registry_surfaces_resolve_latest_published_gold_artifact() -> (
    None
):
    """Semantic governance must resolve the latest published Gold contract artifact."""
    registry = FileContractRegistryStore(_REGISTRY_PATH).load()
    registry_base = _REGISTRY_PATH.parent

    mismatches: list[str] = []
    for contract_ref, entry in sorted(registry.entries.items()):
        if entry.status.value != "active":
            continue
        if not entry.published_artifacts:
            continue
        pipeline_name = contract_ref.replace(".", "_")
        latest = max(
            entry.published_artifacts,
            key=lambda artifact: tuple(
                int(part) for part in Path(artifact).stem.rsplit("_v", 1)[1].split(".")
            ),
        )
        expected = resolve_path(latest, registry_base).resolve()
        resolved = resolve_latest_gold_contract_path(pipeline_name).resolve()
        if resolved != expected:
            mismatches.append(
                f"{pipeline_name}: expected {expected.relative_to(Path.cwd())}, "
                f"got {resolved.relative_to(Path.cwd())}"
            )

    assert mismatches == []


@pytest.mark.integration
def test_active_contract_registry_surfaces_have_active_entity_config_or_alias_governance() -> (
    None
):
    """Every active standard registry ref must map back to config or alias governance."""
    registry = FileContractRegistryStore(_REGISTRY_PATH).load()
    expected_refs = set(_active_standard_contract_refs().values())
    active_registry_refs = {
        ref
        for ref, entry in registry.entries.items()
        if ref.split(".", maxsplit=1)[0] in _STANDARD_CONTRACT_PROVIDERS
        and entry.status.value == "active"
    }
    uncovered = active_registry_refs - expected_refs
    allowed = _ALLOWED_ACTIVE_REGISTRY_REFS_WITHOUT_ENTITY_CONFIG

    assert uncovered <= allowed, (
        "Active registry refs must have an active entity config or explicit alias "
        "governance: "
        f"{sorted(uncovered - allowed)}"
    )


@pytest.mark.integration
@pytest.mark.parametrize(
    ("pipeline_name", "contract_ref"),
    sorted(_active_standard_contract_refs().items()),
)
def test_active_standard_provider_surface_has_dq_config_and_published_artifact(
    pipeline_name: str,
    contract_ref: str,
) -> None:
    """Active provider surfaces must resolve DQ config and published Gold artifact."""
    registry = FileContractRegistryStore(_REGISTRY_PATH).load()
    entry = registry.entries[contract_ref]
    contract_version = entry.identity.contract_version
    version_suffix = ".".join(contract_version.split(".")[:2])
    expected_artifact = (
        f"../../docs/04-reference/contracts/gold/{pipeline_name}_v{version_suffix}.json"
    )

    dq_config = DQContractConfigLoader(_CONFIGS_ROOT).load_dq_config_for_pipeline(
        pipeline_name
    )

    assert dq_config.contract_ref == contract_ref
    assert dq_config.contract_version == entry.identity.contract_version
    assert dq_config.rule_bundle_version == entry.identity.rule_bundle_version
    assert expected_artifact in entry.published_artifacts
    assert (_GOLD_CONTRACTS_ROOT / f"{pipeline_name}_v{version_suffix}.json").exists()


@pytest.mark.integration
def test_gold_enabled_standard_surface_must_stay_registry_active() -> None:
    """Gold-enabled standard surfaces must remain active in the contract registry."""
    activity_config = _ENTITY_CONFIGS_ROOT / "chembl" / "activity.yaml"
    registry = FileContractRegistryStore(_REGISTRY_PATH).load()

    assert _gold_runtime_enabled(activity_config) is True
    assert registry.entries["chembl.activity"].status.value == "active"


@pytest.mark.integration
def test_specialized_chembl_fixture_surfaces_are_active_contracts_when_gold_runs() -> (
    None
):
    """Specialized ChEMBL Gold surfaces must stay active while entity configs publish Gold."""
    registry = FileContractRegistryStore(_REGISTRY_PATH).load()

    statuses = {
        contract_ref: registry.entries[contract_ref].status.value
        for contract_ref in sorted(_SPECIALIZED_CHEMBL_FIXTURE_CONTRACT_REFS)
    }

    assert statuses == {
        "chembl.assay_parameters": "active",
        "chembl.publication_similarity": "active",
        "chembl.publication_term": "active",
        "chembl.subcellular_fraction": "active",
    }


@pytest.mark.integration
def test_crossref_publication_is_the_only_crossref_runtime_contract_surface() -> None:
    """Crossref runtime governance should expose only the canonical publication ref."""
    registry = FileContractRegistryStore(_REGISTRY_PATH).load()

    assert registry.entries["crossref.publication"].status.value == "active"
    assert "crossref.works" not in registry.entries


@pytest.mark.integration
def test_specialized_chembl_fixture_surfaces_have_tracked_manifest_evidence() -> None:
    """Specialized ChEMBL surfaces must resolve to tracked manifest evidence."""
    payload = _fixture_manifest_payload()
    fixtures = payload.get("fixtures", {})
    assert isinstance(fixtures, dict)

    expected = {
        "chembl/assay_parameters": "deterministic_adapter_projection",
        "chembl/publication_similarity": "provider_contract_alignment",
        "chembl/publication_term": "recorded_provider_or_deterministic_derived_source",
        "chembl/subcellular_fraction": "controlled_extraction_run",
    }

    for fixture_name, resolution_kind in expected.items():
        entry = fixtures.get(fixture_name)
        assert isinstance(entry, dict), (
            f"missing fixture manifest entry: {fixture_name}"
        )
        assert entry.get("fixture_kind") == "tracked_ci_sample"
        assert entry.get("validation_status") == "valid"
        assert entry.get("resolution_kind") == resolution_kind


@pytest.mark.integration
def test_bronze_fixture_gap_registry_is_empty_after_fixture_closeout() -> None:
    """Tracked fixture manifest should eliminate the residual Bronze gap registry."""
    payload = _fixture_gap_payload()
    gaps = payload.get("gaps", {})
    assert isinstance(gaps, dict)
    assert gaps == {}

"""Synthetic contract fixtures; these tests do not accept biological accuracy."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

import pytest

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationArtifact,
    TargetClassificationInput,
)
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    LocalTargetClassificationEvidenceStore,
    load_profile,
    load_snapshot_manifest,
    parse_target_payloads,
    validate_acceptance_receipt,
)
from bioetl.infrastructure.adapters.iuphar.adapter import validate_adapter_compatibility
from iuphar_target_class.bioetl_input import project_target_fields
from iuphar_target_class.identifier_roles import (
    ANCHOR_PRIORITY_POLICY_VERSION,
    CHANNEL_EC_POLICY_VERSION,
    EXTENDED_POLICY_VERSION,
    RANKED_CLASS_POLICY_VERSION,
    REVIEWED_CLASS_POLICY_VERSION,
    TRANSCRIPTION_FACTOR_POLICY_VERSION,
)
from iuphar_target_class.policy import (
    LOCAL_CATALOG_VERSION,
    LOCAL_RULE_CATALOG_VERSION,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_loader import (
    OUTPUT_NAMES,
    REQUIRED_ACCEPTANCE_CHECKS,
)
from tests.helpers.iuphar_snapshot import (
    synthetic_export_row,
    synthetic_snapshot_bundle,
    synthetic_reference_receipt,
)

pytestmark = pytest.mark.unit


def _write(root: Path, name: str, value: object) -> dict[str, str]:
    content = json.dumps(value, sort_keys=True).encode()
    (root / name).write_bytes(content)
    return {"path": name, "sha256": hashlib.sha256(content).hexdigest()}


def _receipt(snapshot_hash: str) -> dict[str, object]:
    return {
        "artifact": "bioetl_iuphar_acceptance",
        "schema_version": 1,
        "fixture_kind": "synthetic_contract_fixture",
        "scope": "offline_target_integration",
        "status": "PASS",
        "snapshot_manifest_sha256": snapshot_hash,
        "stage0_manifest_sha256": "a" * 64,
        "expected_labels_sha256": "b" * 64,
        "output_sha256": dict.fromkeys(OUTPUT_NAMES, "c" * 64),
        "checks": dict.fromkeys(REQUIRED_ACCEPTANCE_CHECKS, "PASS"),
        "reference_cases_accepted": True,
        "biological_accuracy_accepted": False,
        "run_id": "contract-run",
        "reviewer_reference": "synthetic-unit-test-expectations",
        "normalization_version": "bioetl-iuphar-input-v1",
        "rules_version": "local-rules-2026.11.23",
        "classification_schema_version": "3.1.0",
        "matching_policy_version": "rf002-uniprot-roles-2026-11-23",
    }


def _profile(
    tmp_path: Path,
    *,
    accepted: bool = False,
    target_changes: dict[str, object] | None = None,
    rules_version: str = LOCAL_CATALOG_VERSION,
    schema_version: str = "3.1.0",
    **snapshot_changes: object,
):
    if accepted:
        root, bundle = synthetic_snapshot_bundle(
            tmp_path / "verified",
            rows=[synthetic_export_row(family_id="471", family_type="enzyme")],
        )
        acceptance = _write(
            root,
            "acceptance.json",
            synthetic_reference_receipt(
                bundle.snapshot_sha256, root=root / "reference-fixture"
            ),
        )
        document = json.loads((root / "profile.json").read_bytes())
        document["acceptance"] = acceptance
        reference = _write(root, "enrich-profile.json", document)
        return load_profile(root / reference["path"], reference["sha256"])
    targets = _write(
        tmp_path,
        "targets.json",
        [
            {
                "targetId": 1,
                "type": "enzyme",
                "familyIds": [],
                "taxonId": "9606",
                "uniprotIds": ["P12345"],
                "name": "known enzyme",
                "synonyms": ["enzyme alias"],
                **(target_changes or {}),
            },
        ],
    )
    snapshot = {
        "artifact": "bioetl_iuphar_snapshot",
        "schema_version": 1,
        "format": "gtopdb_target_payload_v1",
        "snapshot_id": "synthetic-snapshot",
        "provider_release": "2026.3.1",
        "retrieved_at": "2026-11-16T00:00:00Z",
        "targets": targets,
        "species_taxon_ids": ["9606"],
        "required_target_types": ["enzyme"],
        "expected_target_count": 1,
        "provider_versions": "совпали",
        "coverage_approval_reference": "synthetic-fixture-scope",
        "pagination_complete": True,
        **snapshot_changes,
    }
    snapshot_ref = _write(tmp_path, "snapshot.json", snapshot)
    acceptance = (
        _write(tmp_path, "acceptance.json", _receipt(snapshot_ref["sha256"]))
        if accepted
        else None
    )
    profile = {
        "artifact": "bioetl_iuphar_profile",
        "schema_version": 1,
        "snapshot": snapshot_ref,
        "acceptance": acceptance,
        "normalization_version": "bioetl-iuphar-input-v1",
        "rules_version": rules_version,
        "classification_schema_version": schema_version,
        "matching_policy_version": "rf002-uniprot-roles-2026-11-23",
    }
    ref = _write(tmp_path, "profile.json", profile)
    return load_profile(
        tmp_path / ref["path"], ref["sha256"], require_acceptance=accepted
    )


def _business(**overrides: object) -> dict[str, object]:
    return {
        "target_id": "CHEMBL1",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9606,
        "organism": "Homo sapiens",
        "component_accessions": '["P12345"]',
        "target_xref_uniprot_ids": "unknown",
        "target_protein_synonyms": "enzyme alias|unknown",
        "target_gene_synonyms": "unknown",
        "target_ec_numbers": "unknown",
        "pref_name": "known enzyme",
        **overrides,
    }


def _classify(adapter, **overrides):
    return adapter.classify_record(
        _business(**overrides),
        input_row_id="target:1",
        run_id="run-a",
        run_started_at="2026-11-16T00:01:00Z",
    )


def _profile_path(profile) -> Path:
    return Path(url2pathname(urlsplit(profile.profile_uri).path))


@pytest.mark.parametrize(
    "name",
    [
        "Inactive kinase",
        "Catalytically inactive protease",
        "Kinase inhibitor",
        "Receptor pseudokinase",
        "Cyclin H",
        "Kinase-binding protein",
        "Cyclin E1",
        "Protein kinase",
        "Protein kinase receptor",
        "Receptor protein kinase",
    ],
)
def test_activity_candidate_preserves_names_as_unconfirmed_hints(tmp_path, name):
    adapter = _channel_ec_adapter(_profile(tmp_path), RANKED_CLASS_POLICY_VERSION)
    fields = {
        "pref_name": name,
        "component_accessions": None,
        "target_protein_synonyms": None,
    }
    result = _classify(
        adapter,
        **fields,
        target_ec_policy="validated_activity_v1",
        target_ec_sources_v1={},
    )
    expected = "Receptor" if name == "Receptor pseudokinase" else None
    assert result.projection["effective_class"] == expected
    if name == "Protein kinase":
        assert (
            _classify(adapter, **fields).projection["effective_class"]
            == "Enzyme.Transferase"
        )


def _catalytic_evidence(result):
    artifact = next(
        part for part in result.artifacts if part.name == "classification.json"
    )
    raw = json.loads(artifact.payload)[0]["raw_fields"]["source_business_data"]
    return json.loads(raw)["target_ec_reconciliation_v1"]


@pytest.mark.parametrize(
    ("inactive_name", "qualifier"),
    [
        ("Catalytically inactive kinase", "catalytically inactive"),
        ("Protein kinase (inactive)", "inactive"),
    ],
)
def test_activity_candidate_preserves_valid_ec_and_records_name_conflict(
    tmp_path, inactive_name, qualifier
):
    adapter = _channel_ec_adapter(_profile(tmp_path), RANKED_CLASS_POLICY_VERSION)
    fields = {
        "target_protein_synonyms": None,
        "target_ec_policy": "validated_activity_v1",
        "target_ec_sources_v1": {"chembl": {"raw": "2.7.11.1", "bound": True}},
    }
    active = _classify(
        adapter, **fields, pref_name="Protein kinase", component_accessions=["Q99999"]
    )
    assert active.projection["effective_class"] == "Enzyme.Transferase"
    conflict = _classify(adapter, **fields, pref_name=inactive_name)
    assert conflict.projection["iuphar_class"] == "Enzyme"
    assert conflict.projection["effective_class"] == "Enzyme"
    assert conflict.projection["decision_status"] == "requires_review"
    assert active.projection["decision_status"] == "resolved"
    conflict_row = json.loads(
        next(
            part for part in conflict.artifacts if part.name == "classification.json"
        ).payload
    )[0]
    assert "conflicting_activity_name" in conflict_row["conflict_codes"]
    assert conflict_row["decision_status"] == "requires_review"
    evidence = _catalytic_evidence(conflict)
    assert evidence["status"] == "conflicting_activity_name"
    assert evidence["name_qualification"] == qualifier
    assert evidence["reason"] == "declared_inactivity"
    assert evidence["ec_status"] == "single_group"
    assert evidence["sources"][0]["raw"] == "2.7.11.1"


@pytest.mark.parametrize("name", ["Protein kinase", "Protein kinase (not inactive)"])
def test_bound_ec_is_eligible_for_an_unlisted_species(tmp_path, name):
    adapter = _channel_ec_adapter(_profile(tmp_path), RANKED_CLASS_POLICY_VERSION)
    result = _classify(
        adapter,
        taxonomy_id=9823,
        organism="Sus scrofa",
        pref_name=name,
        component_accessions=["Q99999"],
        target_protein_synonyms=None,
        target_ec_numbers=None,
        target_ec_policy="validated_activity_v1",
        target_ec_sources_v1={"chembl": {"raw": "2.7.11.1", "bound": True}},
    )
    assert result.projection["effective_class"] == "Enzyme.Transferase"
    assert _catalytic_evidence(result)["status"] == "single_group"


def test_bound_activity_conflict_survives_an_unlisted_species(tmp_path):
    adapter = _channel_ec_adapter(_profile(tmp_path), RANKED_CLASS_POLICY_VERSION)
    result = _classify(
        adapter,
        taxonomy_id=9823,
        organism="Sus scrofa",
        pref_name="Protein kinase (inactive)",
        component_accessions=["Q99999"],
        target_protein_synonyms=None,
        target_ec_numbers=None,
        target_ec_policy="validated_activity_v1",
        target_ec_sources_v1={"chembl": {"raw": "2.7.11.1", "bound": True}},
    )
    assert result.projection["effective_class"] is None
    assert _catalytic_evidence(result)["reason"] == "declared_inactivity"


def test_catalytic_group_name_disagrees_with_an_independent_ec(tmp_path):
    adapter = _channel_ec_adapter(_profile(tmp_path), RANKED_CLASS_POLICY_VERSION)
    result = _classify(
        adapter,
        pref_name="Protein kinase",
        target_ec_policy="validated_activity_v1",
        target_ec_sources_v1={"chembl": {"raw": "3.4.21.5", "bound": True}},
    )
    record = _catalytic_evidence(result)
    assert record["reason"] == "catalytic_name_disagrees_with_ec"
    assert record["qualified_name"] == "Protein kinase"
    assert record["sources"][0]["raw"] == "3.4.21.5"
    assert result.projection["iuphar_class"] == "Enzyme"
    assert result.projection["decision_status"] == "requires_review"


@pytest.mark.parametrize("table_contract", ["3.0.0", "3.1.0", "3.2.0", "3.3.0"])
def test_adapter_preflight_preserves_historical_contracts(tmp_path, table_contract):
    profile = _profile(tmp_path)
    validate_adapter_compatibility(profile, table_contract=table_contract)
    IupharTargetClassificationAdapter(profile, table_contract=table_contract)


@pytest.mark.parametrize("acceptance", [None, "a" * 64])
def test_adapter_preflight_rejects_unimplemented_candidate(tmp_path, acceptance):
    profile = replace(
        _profile(tmp_path),
        acceptance_sha256=acceptance,
        matching_policy_version="hgnc-uniprot-extended-target-class-v1",
        classification_schema_version="3.3.0",
    )
    with pytest.raises(ValueError, match="computational profile tuple"):
        validate_adapter_compatibility(profile, table_contract="3.1.0")
    with pytest.raises(ValueError, match="computational profile tuple"):
        IupharTargetClassificationAdapter(profile, table_contract="3.1.0")
    # Physical 3.3.0 is admitted for null projection; extended tuples still fail.
    with pytest.raises(ValueError, match="computational profile tuple"):
        validate_adapter_compatibility(profile, table_contract="3.3.0")
    with pytest.raises(ValueError, match="target table contract"):
        validate_adapter_compatibility(profile, table_contract="9.9.9")


@pytest.mark.parametrize("contract", ["3.0.0", "3.1.0", "3.2.0", "3.3.0"])
@pytest.mark.parametrize("extended_field", ["policy", "schema"])
def test_extended_projection_fails_closed_without_reference_validation(
    tmp_path, contract, extended_field
):
    profile = _profile(tmp_path)
    if extended_field == "policy":
        profile = replace(profile, matching_policy_version=EXTENDED_POLICY_VERSION)
    elif extended_field == "schema":
        profile = replace(profile, classification_schema_version="3.3.0")
    with pytest.raises(ValueError, match="computational profile tuple"):
        IupharTargetClassificationAdapter(profile, table_contract=contract)


@pytest.mark.parametrize("changes", [{}, {"target_type": "PROTEIN COMPLEX"}])
def test_v33_projection_has_exact_fields_and_explicit_nulls(tmp_path, changes):
    from bioetl.domain.config.target_classification import (
        TARGET_CLASSIFICATION_V33_FIELDS,
        target_classification_fields_for_version,
    )

    profile = _profile(tmp_path)
    result = _classify(
        IupharTargetClassificationAdapter(profile, table_contract="3.3.0"), **changes
    )
    assert set(result.projection) == set(
        target_classification_fields_for_version("3.3.0")
    )
    assert all(
        result.projection[field] is None for field in TARGET_CLASSIFICATION_V33_FIELDS
    )
    assert result.projection["target_class_profile_sha256"] == profile.profile_sha256
    if changes:
        assert result.diagnostic_codes == ("unsupported_target_type",)


def test_v33_rejects_missing_projection_field(tmp_path, monkeypatch):
    from bioetl.infrastructure.adapters.iuphar import detail_projection as module

    original = module.detail_projection

    def incomplete(*args, **kwargs):
        result = original(*args, **kwargs)
        result.pop("iuphar_family_ids")
        return result

    monkeypatch.setattr(module, "detail_projection", incomplete)
    with pytest.raises(ValueError, match="projection fields"):
        _classify(
            IupharTargetClassificationAdapter(
                _profile(tmp_path), table_contract="3.3.0"
            )
        )


@pytest.mark.parametrize("contract", ["3.1.0", "3.3.0"])
def test_unvalidated_extended_reference_never_published(
    tmp_path, monkeypatch, contract
):
    from bioetl.infrastructure.adapters.iuphar import adapter as module

    original = module.classify_batch

    def with_reference(*args, **kwargs):
        batch = original(*args, **kwargs)
        row = batch.rows[0]
        row = replace(row, result=replace(row.result, iuphar_family_id="471"))
        return replace(batch, rows=(row,))

    monkeypatch.setattr(module, "classify_batch", with_reference)
    with pytest.raises(ValueError, match="reference validation unavailable"):
        _classify(
            IupharTargetClassificationAdapter(
                _profile(tmp_path), table_contract=contract
            )
        )


def _exact_scope_reference(snapshot_id: str, *, family_id: str = "471"):
    from iuphar_target_class.reference_annotations import (
        ExactScopeReference,
        FamilyName,
    )
    from iuphar_target_class.reference_catalog import (
        Limits,
        Membership,
        Provenance,
        ReferenceCatalog,
        TypeAssertion,
    )

    provenance = Provenance("fixture", "row", "a" * 64, "decision")
    return ExactScopeReference(
        snapshot_id,
        "test-dictionary-v1",
        ReferenceCatalog(
            (),
            (Membership("1", family_id, "9606", "protein", None, provenance),),
            (),
            (
                TypeAssertion(
                    "1", "Enzyme", "1-01", "9606", "protein", None, provenance
                ),
            ),
            (),
            (),
            Limits(20, 20),
        ),
        (FamilyName(family_id, "Kinases", provenance),),
    )


def _exact_scope_document(snapshot_id: str) -> dict[str, object]:
    provenance = {
        "origin_group": "fixture",
        "source_row": "row",
        "source_hash": "a" * 64,
        "decision_ref": "decision",
    }
    return {
        "artifact": "bioetl_iuphar_exact_scope_reference",
        "schema_version": 1,
        "snapshot_id": snapshot_id,
        "dictionary_version": "test-dictionary-v1",
        "memberships": [
            {
                "target_id": "1",
                "family_id": "471",
                "taxon": "9606",
                "entity": "protein",
                "component": None,
                "provenance": provenance,
            }
        ],
        "type_assertions": [
            {
                "target_id": "1",
                "type_name": "Enzyme",
                "type_index": "1-01",
                "taxon": "9606",
                "entity": "protein",
                "component": None,
                "provenance": provenance,
            }
        ],
        "family_names": [
            {"family_id": "471", "name": "Kinases", "provenance": provenance}
        ],
        "limits": {"max_records": 20, "max_candidates": 20},
    }


def test_adapter_projects_validated_exact_scope_reference(tmp_path):
    from bioetl.domain.config.target_classification import (
        TARGET_CLASSIFICATION_V33_FIELDS,
    )

    profile = replace(
        _profile(tmp_path),
        extended_reference=_exact_scope_reference("synthetic-snapshot"),
    )
    result = _classify(
        IupharTargetClassificationAdapter(profile, table_contract="3.3.0")
    )
    assert result.projection["iuphar_family_id"] == "471"
    assert result.projection["iuphar_family_name"] == "Kinases"
    assert result.projection["iuphar_type_name"] == "Enzyme"
    assert result.projection["iuphar_type_index"] == "1-01"
    assert all(field in result.projection for field in TARGET_CLASSIFICATION_V33_FIELDS)
    payload = json.loads(
        next(a.payload for a in result.artifacts if a.name == "classification.json")
    )[0]
    assert payload["iuphar_family_id"] == "471"
    assert payload["family_scope"] == "9606:protein"
    assert payload["accepted_annotation_ids"]


def test_exact_scope_reference_requires_v33_contract(tmp_path):
    profile = replace(
        _profile(tmp_path),
        extended_reference=_exact_scope_reference("synthetic-snapshot"),
    )
    with pytest.raises(ValueError, match="requires the V33"):
        IupharTargetClassificationAdapter(profile, table_contract="3.2.0")


def test_load_profile_binds_verified_exact_scope_reference(tmp_path):
    profile = _profile(tmp_path)
    root = _profile_path(profile).parent
    reference = _write(
        root, "exact-scope.json", _exact_scope_document("synthetic-snapshot")
    )
    document = json.loads(_profile_path(profile).read_bytes())
    document["extended_reference"] = reference
    pin = _write(root, "profile-with-reference.json", document)
    loaded = load_profile(root / pin["path"], pin["sha256"], require_acceptance=False)
    assert loaded.extended_reference is not None
    assert loaded.extended_reference.dictionary_version == "test-dictionary-v1"
    result = _classify(
        IupharTargetClassificationAdapter(loaded, table_contract="3.3.0")
    )
    assert result.projection["iuphar_family_id"] == "471"


def test_load_profile_rejects_exact_scope_overlay_for_production_enrich(tmp_path):
    profile = _profile(tmp_path, accepted=True)
    root = _profile_path(profile).parent
    reference = _write(
        root,
        "exact-scope.json",
        _exact_scope_document(profile.snapshot.snapshot.snapshot_id),
    )
    document = json.loads(_profile_path(profile).read_bytes())
    document["extended_reference"] = reference
    pin = _write(root, "profile-with-reference.json", document)
    with pytest.raises(ValueError, match="no production acceptance contract"):
        load_profile(root / pin["path"], pin["sha256"], require_acceptance=True)
    loaded = load_profile(root / pin["path"], pin["sha256"], require_acceptance=False)
    assert loaded.extended_reference is not None


def test_load_profile_rejects_mismatched_exact_scope_snapshot(tmp_path):
    profile = _profile(tmp_path)
    root = _profile_path(profile).parent
    reference = _write(
        root, "exact-scope.json", _exact_scope_document("other-snapshot")
    )
    document = json.loads(_profile_path(profile).read_bytes())
    document["extended_reference"] = reference
    pin = _write(root, "profile-with-bad-reference.json", document)
    with pytest.raises(ValueError, match="different IUPHAR snapshot"):
        load_profile(root / pin["path"], pin["sha256"], require_acceptance=False)


def test_partial_consensus_projects_null_family_without_invented_annotation(tmp_path):
    from iuphar_target_class.reference_annotations import FamilyName
    from iuphar_target_class.reference_catalog import Membership, Provenance

    provenance = Provenance("fixture", "row", "a" * 64, "decision")
    reference = _exact_scope_reference("synthetic-snapshot")
    reference = replace(
        reference,
        catalog=replace(
            reference.catalog,
            memberships=(
                Membership("1", "471", "9606", "protein", None, provenance),
                Membership("1", "0853", "9606", "protein", None, provenance),
            ),
        ),
        family_names=(
            FamilyName("471", "Kinases", provenance),
            FamilyName("0853", "Other", provenance),
        ),
    )
    profile = replace(_profile(tmp_path), extended_reference=reference)
    result = _classify(
        IupharTargetClassificationAdapter(profile, table_contract="3.3.0")
    )
    assert result.projection["iuphar_family_id"] is None
    assert result.projection["iuphar_family_name"] is None
    assert result.projection["iuphar_type_name"] == "Enzyme"
    assert result.projection["iuphar_type_index"] == "1-01"


def test_validated_reference_reaches_v33_hash_and_entity(tmp_path):
    from types import SimpleNamespace

    from bioetl.application.pipelines.chembl.target_classified_transformer import (
        TargetClassifiedTransformer,
        TargetClassifiedV33Transformer,
    )
    from bioetl.domain.config.target_classification import (
        TARGET_CLASSIFICATION_V33_FIELDS,
        target_classification_fields_for_version,
    )
    from bioetl.domain.entities.chembl_target_classification import TargetV33
    from bioetl.infrastructure.config.pipeline_config_api import (
        load_pipeline_config_from_root,
    )
    from bioetl.infrastructure.config.target_classification_profile import (
        resolve_target_classification_profile,
    )
    from bioetl.infrastructure.schemas.target_classification_config import (
        TargetClassificationYamlConfig,
    )

    profile = replace(
        _profile(tmp_path),
        extended_reference=_exact_scope_reference("synthetic-snapshot"),
    )
    classification = _classify(
        IupharTargetClassificationAdapter(profile, table_contract="3.3.0")
    )
    business = {**_business(), **classification.projection}
    assert set(TARGET_CLASSIFICATION_V33_FIELDS) <= set(business)
    assert all(
        business[field] is not None for field in TARGET_CLASSIFICATION_V33_FIELDS
    )

    root = Path(__file__).resolve().parents[5]
    yaml_config = load_pipeline_config_from_root(
        "chembl_target", configs_root=root / "configs"
    ).model_copy(
        update={
            "target_classification": TargetClassificationYamlConfig.model_validate(
                {
                    "mode": "enrich",
                    "table_contract": "3.3.0",
                    "snapshot_manifest": "snapshot.json",
                    "snapshot_manifest_sha256": "a" * 64,
                }
            )
        }
    )
    schema_profile = resolve_target_classification_profile(yaml_config)
    assert set(target_classification_fields_for_version("3.3.0")) <= set(
        schema_profile.content_hash_include_fields
    )
    assert (
        TargetClassifiedTransformer.for_physical_contract("3.3.0")
        is TargetClassifiedV33Transformer
    )
    assert TargetClassifiedV33Transformer.entity_class is TargetV33
    transformer = object.__new__(TargetClassifiedV33Transformer)
    transformer.provider = "chembl"
    transformer.entity_type = "target"
    transformer._contract_policy = SimpleNamespace(
        active_version="3.3.0",
        hash_include=schema_profile.content_hash_include_fields,
        hash_exclude=schema_profile.content_hash_exclude_fields,
    )
    normalizer = transformer._build_record_normalizer()
    digest = normalizer.compute_content_hash(business)
    assert digest == normalizer.compute_content_hash(business)
    assert digest != normalizer.compute_content_hash(
        {**business, "iuphar_family_id": None}
    )


def test_not_applicable_keeps_null_v33_fields_with_profile_hash(tmp_path):
    profile = replace(
        _profile(tmp_path),
        extended_reference=_exact_scope_reference("synthetic-snapshot"),
    )
    result = _classify(
        IupharTargetClassificationAdapter(profile, table_contract="3.3.0"),
        target_type="PROTEIN COMPLEX",
    )
    assert result.projection["iuphar_family_id"] is None
    assert result.projection["iuphar_family_name"] is None
    assert result.projection["iuphar_type_name"] is None
    assert result.projection["iuphar_type_index"] is None
    assert result.projection["target_class_profile_sha256"] == profile.profile_sha256
    assert result.diagnostic_codes == ("unsupported_target_type",)


def test_malformed_exact_scope_reference_document_is_rejected(tmp_path):
    from bioetl.infrastructure.adapters.iuphar.exact_scope_reference import (
        parse_exact_scope_reference,
    )

    document = _exact_scope_document("synthetic-snapshot")
    document.pop("family_names")
    with pytest.raises(ValueError, match="family_names"):
        parse_exact_scope_reference(document)
    document = _exact_scope_document("synthetic-snapshot")
    document["artifact"] = "bioetl_iuphar_profile"
    with pytest.raises(ValueError, match="unsupported IUPHAR artifact"):
        parse_exact_scope_reference(document)


def test_adapter_output_satisfies_v33_gold_nullable_contract(tmp_path):
    import pandas as pd

    from bioetl.domain.contracts.gold.chembl_target_classification import (
        ChEMBLTargetGoldSchemaV33,
    )

    profile = replace(
        _profile(tmp_path),
        extended_reference=_exact_scope_reference("synthetic-snapshot"),
    )
    result = _classify(
        IupharTargetClassificationAdapter(profile, table_contract="3.3.0")
    )
    schema = ChEMBLTargetGoldSchemaV33.to_schema()
    row = dict.fromkeys(schema.columns)
    row.update(
        {
            "entity_id": "chembl:CHEMBL1",
            "target_id": "CHEMBL1",
            "content_hash": "a" * 64,
            "species_group_flag": False,
            "_dq_warn": False,
            "_dq_error": False,
            "_index": 0,
            **result.projection,
        }
    )
    validated = schema.validate(pd.DataFrame([row]), lazy=True)
    assert validated.loc[0, "iuphar_family_id"] == "471"
    assert validated.loc[0, "iuphar_type_index"] == "1-01"


def test_direct_class_uses_payload_and_preserves_input(tmp_path):
    profile = _profile(tmp_path)
    adapter = IupharTargetClassificationAdapter(profile)
    data = _business()
    before = json.dumps(data, sort_keys=True)
    result = adapter.classify_record(
        data, input_row_id="target:1", run_id="run-a", run_started_at="fixed"
    )
    assert json.dumps(data, sort_keys=True) == before
    assert result.projection["iuphar_class"] == "Enzyme"
    assert result.projection["iuphar_target_id"] == "1"
    assert result.projection["iuphar_match_status"] == "matched"
    assert result.projection["target_class_profile_sha256"] == profile.profile_sha256
    output = json.loads(
        next(a.payload for a in result.artifacts if a.name == "classification.json")
    )[0]
    assert output["raw_fields"]["source_organism"] == "Homo sapiens"
    assert output["normalized_fields"]["organism"] == "9606"
    assert output["raw_fields"]["ec"] is None


def test_enrich_requires_accepted_references_and_publishable_snapshot(tmp_path):
    profile = _profile(tmp_path)
    path = _profile_path(profile)
    with pytest.raises(ValueError, match="source-verified snapshot schema 2"):
        load_profile(path, profile.profile_sha256)


def test_valid_reference_receipt_admits_enrich_contract_fixture(tmp_path):
    profile = _profile(tmp_path, accepted=True)
    assert profile.acceptance_sha256 is not None
    assert profile.snapshot.completeness.publishable


def test_unaccepted_source_verified_candidate_is_shadow_only(tmp_path):
    root, bundle = synthetic_snapshot_bundle(tmp_path / "candidate")
    profile = load_profile(
        root / "profile.json", bundle.profile_sha256, require_acceptance=False
    )
    assert profile.acceptance_sha256 is None
    with pytest.raises(
        ValueError, match="requires executed IUPHAR reference acceptance"
    ):
        load_profile(root / "profile.json", bundle.profile_sha256)


def test_future_snapshot_schema_does_not_fall_back_to_legacy_loader(tmp_path):
    root, bundle = synthetic_snapshot_bundle(tmp_path / "candidate")
    document = json.loads((root / "snapshot.json").read_bytes())
    document["schema_version"] = 3
    reference = _write(root, "future-snapshot.json", document)
    with pytest.raises(ValueError, match="unsupported IUPHAR artifact schema"):
        load_snapshot_manifest(root / reference["path"], reference["sha256"])


@pytest.mark.parametrize(
    "field",
    [
        "normalization_version",
        "rules_version",
        "classification_schema_version",
        "matching_policy_version",
    ],
)
def test_receipt_from_another_execution_version_cannot_admit_enrich(field):
    receipt = _receipt("a" * 64)
    receipt[field] = "unreviewed-version"
    with pytest.raises(ValueError, match="acceptance versions"):
        validate_acceptance_receipt(receipt, snapshot_manifest_sha256="a" * 64)


def test_extended_receipt_requires_policy_specific_checks_and_capabilities(tmp_path):
    from bioetl.infrastructure.adapters.iuphar.snapshot_models import (
        EXTENDED_PROFILE_VERSIONS,
        acceptance_contract,
    )

    receipt = synthetic_reference_receipt("a" * 64, root=tmp_path / "receipt")
    for key, value in zip(
        (
            "normalization_version",
            "rules_version",
            "classification_schema_version",
            "matching_policy_version",
        ),
        EXTENDED_PROFILE_VERSIONS,
        strict=True,
    ):
        receipt[key] = value
    contract = acceptance_contract(2, EXTENDED_PROFILE_VERSIONS)
    receipt["capabilities"] = sorted(contract.capabilities)
    receipt["reference_bundle_sha256"] = "b" * 64
    pins = {"reference_bundle": "b" * 64}
    with pytest.raises(ValueError, match="missing executed"):
        validate_acceptance_receipt(
            receipt, snapshot_manifest_sha256="a" * 64, reference_pins=pins
        )
    receipt["checks"] = dict.fromkeys(contract.required_checks, "PASS")
    validate_acceptance_receipt(
        receipt, snapshot_manifest_sha256="a" * 64, reference_pins=pins
    )
    receipt["capabilities"] = []
    with pytest.raises(ValueError, match="capabilities"):
        validate_acceptance_receipt(
            receipt, snapshot_manifest_sha256="a" * 64, reference_pins=pins
        )


def test_receipt_cannot_admit_a_different_profile_version(tmp_path):
    profile = _profile(tmp_path, accepted=True)
    path = _profile_path(profile)
    document = json.loads(path.read_bytes())
    document["rules_version"] = LOCAL_RULE_CATALOG_VERSION
    document["classification_schema_version"] = "3.2.0"
    rewritten = _write(path.parent, "shifted-profile.json", document)
    with pytest.raises(ValueError, match="selected IUPHAR profile"):
        load_profile(path.parent / rewritten["path"], rewritten["sha256"])


def test_candidate_reclassification_uses_the_stored_row_identity(tmp_path):
    from bioetl.infrastructure.storage.target_migration_classification_checks import (
        verify_source_classifications,
    )

    profile = _profile(
        tmp_path,
        target_changes={"type": "gpcr"},
        required_target_types=["gpcr"],
        rules_version=LOCAL_RULE_CATALOG_VERSION,
        schema_version="3.2.0",
    )
    business = _business(target_ec_numbers="3.4.21.1")
    result = IupharTargetClassificationAdapter(profile).classify_record(
        business,
        input_row_id="candidate:CHEMBL1",
        run_id="run-a",
        run_started_at="2026-11-16T00:01:00Z",
    )
    row = {**business, **result.projection, "target_id": "CHEMBL1"}
    verify_source_classifications({"silver": [row], "gold": [row]}, profile)


def test_candidate_reclassification_rejects_v32_detail_drift(tmp_path):
    from bioetl.domain.config.target_classification import (
        TARGET_CLASSIFICATION_DETAIL_FIELDS,
    )
    from bioetl.infrastructure.storage.target_migration_classification_checks import (
        verify_source_classifications,
    )

    profile = _profile(
        tmp_path,
        target_changes={"type": "gpcr"},
        required_target_types=["gpcr"],
        rules_version=LOCAL_RULE_CATALOG_VERSION,
        schema_version="3.2.0",
    )
    business = _business(target_ec_numbers="3.4.21.1")
    result = IupharTargetClassificationAdapter(
        profile, table_contract="3.2.0"
    ).classify_record(
        business,
        input_row_id="candidate:CHEMBL1",
        run_id="run-a",
        run_started_at="2026-11-16T00:01:00Z",
    )
    row = {**business, **result.projection, "target_id": "CHEMBL1"}
    verify_source_classifications({"silver": [row], "gold": [row]}, profile, "3.2.0")
    field = TARGET_CLASSIFICATION_DETAIL_FIELDS[0]
    corrupt = {**row, field: "incorrect"}
    with pytest.raises(ValueError, match="candidate classification differs"):
        verify_source_classifications(
            {"silver": [corrupt], "gold": [row]}, profile, "3.2.0"
        )


def test_previous_plan_rules_version_cannot_admit_the_new_catalog():
    receipt = _receipt("a" * 64)
    receipt["rules_version"] = "plan-v1-r8"
    with pytest.raises(ValueError, match="acceptance versions"):
        validate_acceptance_receipt(receipt, snapshot_manifest_sha256="a" * 64)


def test_pre_rf002_receipt_format_is_rejected_for_new_matching():
    """Real prior receipt shape (schema 2, no matching_policy_version) cannot admit."""
    receipt = _receipt("a" * 64)
    assert "matching_policy_version" in receipt
    del receipt["matching_policy_version"]
    assert {
        "normalization_version",
        "rules_version",
        "classification_schema_version",
    }.issubset(receipt)
    with pytest.raises(ValueError, match="acceptance versions"):
        validate_acceptance_receipt(receipt, snapshot_manifest_sha256="a" * 64)


def test_pre_rf002_profile_format_is_rejected_for_new_matching(tmp_path):
    from bioetl.infrastructure.adapters.iuphar._manifest import sha256
    from iuphar_target_class.stage0.io import canonical_json_bytes

    profile = _profile(tmp_path)
    path = _profile_path(profile)
    document = json.loads(path.read_bytes())
    del document["matching_policy_version"]
    path.write_bytes(canonical_json_bytes(document))
    with pytest.raises(
        ValueError, match="matching_policy_version|IUPHAR profile versions"
    ):
        load_profile(path, sha256(path.read_bytes()), require_acceptance=False)


def test_complete_version_unverified_snapshot_is_not_publishable(tmp_path):
    profile = _profile(
        tmp_path,
        provider_versions="недоступны",
        version_limitation_reference="fixture-limitation",
    )
    assert profile.snapshot.completeness.complete
    assert not profile.snapshot.completeness.publishable
    path = _profile_path(profile)
    with pytest.raises(ValueError, match="source-verified snapshot schema 2"):
        load_profile(path, profile.profile_sha256)


def test_incomplete_snapshot_does_not_rewrite_known_match_semantics(tmp_path):
    profile = _profile(tmp_path, pagination_complete=False)
    assert not profile.snapshot.completeness.complete
    assert (
        _classify(IupharTargetClassificationAdapter(profile)).projection[
            "iuphar_match_status"
        ]
        == "matched"
    )


def test_partial_type_proof_keeps_the_direct_class(tmp_path):
    profile = _profile(tmp_path, target_changes={"familyIds": [99999999]})
    result = _classify(IupharTargetClassificationAdapter(profile))
    assert result.projection["iuphar_class"] == "Enzyme"
    assert result.projection["iuphar_annotation_status"] == "partial"


def test_an_ec_input_does_not_replace_direct_iuphar(tmp_path):
    profile = _profile(
        tmp_path, target_changes={"type": "gpcr"}, required_target_types=["gpcr"]
    )
    result = _classify(
        IupharTargetClassificationAdapter(profile), target_ec_numbers="3.4.21.1"
    )
    assert result.projection["iuphar_class"] == "Receptor"
    # EC 3 is a local Enzyme witness. It stays in local_class and does not
    # replace the official IUPHAR class.
    assert result.projection["local_class"] == "Enzyme"
    assert result.projection["effective_class"] == "Receptor"
    assert result.projection["effective_source"] == "iuphar_normalized"
    assert result.projection["decision_status"] == "requires_review"
    output = json.loads(
        next(a.payload for a in result.artifacts if a.name == "classification.json")
    )[0]
    assert output["iuphar_subclass"] == "G protein-coupled receptors"
    assert output["iuphar_subclasses"] == ["G protein-coupled receptors"]


def _channel_ec_adapter(profile, policy=CHANNEL_EC_POLICY_VERSION):
    snapshot = profile.snapshot.snapshot
    snapshot = replace(
        snapshot,
        species_annotations={
            (key, annotation.taxon): annotation
            for key, annotation in snapshot.annotations.items()
        },
    )
    return IupharTargetClassificationAdapter(
        replace(
            profile,
            matching_policy_version=policy,
            snapshot=replace(profile.snapshot, snapshot=snapshot),
        )
    )


@pytest.mark.parametrize(
    ("ec", "expected", "source"),
    [
        ("3.4.21.1", "Receptor", "iuphar_normalized"),
        (
            "2.3.1.-|2.3.2.13|3.4.-.-|3.5.1.44",
            "Enzyme.Multitarget",
            "ec_rule",
        ),
    ],
)
def test_channel_ec_policy_layers_ec_over_existing_nonchannel_class(
    tmp_path, ec, expected, source
):
    adapter = _channel_ec_adapter(
        _profile(
            tmp_path, target_changes={"type": "gpcr"}, required_target_types=["gpcr"]
        )
    )
    result = _classify(adapter, target_ec_numbers=ec)
    assert result.projection["iuphar_target_id"] == "1"
    assert result.projection["iuphar_class"] == "Receptor"
    assert result.projection["effective_class"] == expected
    assert result.projection["effective_source"] == source


def test_channel_wins_against_both_enzyme_and_multiple_ec_categories(tmp_path):
    adapter = _channel_ec_adapter(
        _profile(tmp_path, target_changes={"type": "vgic", "familyIds": [78, 471]})
    )
    result = _classify(adapter, target_ec_numbers="2.7.11.1|3.4.21.1")
    assert result.projection["iuphar_target_id"] == "1"
    assert result.projection["iuphar_annotation_status"] == "conflicting"
    assert result.projection["iuphar_class"] is None
    assert result.projection["effective_class"] == "Ion Channel"
    assert result.projection["effective_source"] == "channel_priority"
    assert "ion_channel_over_enzyme" in result.diagnostic_codes


def test_unconfirmed_channel_candidate_blocks_ec_override(tmp_path):
    adapter = _channel_ec_adapter(_profile(tmp_path, target_changes={"type": "vgic"}))
    result = _classify(
        adapter, component_accessions=None, target_ec_numbers="2.7.11.1|3.4.21.1"
    )
    assert result.projection["iuphar_target_id"] is None
    assert result.projection["effective_class"] is None
    output = {a.name: json.loads(a.payload) for a in result.artifacts}
    assert output["candidates.json"]


@pytest.mark.parametrize(
    ("ec", "expected"),
    [
        ("2.3.1.-|2.3.2.13|invalid", "Enzyme.Transferase"),
        ("7.1.-.-", "Enzyme.Translocase"),
        ("2.3.1.-|3.4.-.-", "Enzyme.Multitarget"),
        ("2.-.1.-|8.4.-.-", None),
    ],
)
def test_channel_ec_policy_classifies_proteins_outside_provider_species(
    tmp_path, ec, expected
):
    adapter = _channel_ec_adapter(_profile(tmp_path))
    result = _classify(
        adapter,
        taxonomy_id=9823,
        organism="Sus scrofa",
        target_ec_numbers=ec,
        target_protein_synonyms="[tau protein] kinase",
    )
    assert result.projection["iuphar_target_id"] is None
    assert result.projection["effective_class"] == expected
    assert "unsupported_taxon" in result.diagnostic_codes
    if expected:
        assert result.projection["iuphar_match_status"] == "source_unavailable"
        assert result.projection["effective_source"] == "ec_rule"
        output = {a.name: json.loads(a.payload) for a in result.artifacts}
        assert any(
            item["source_id"] == "ec_effective_class"
            for item in output["evidence.json"]
        )


@pytest.mark.parametrize(
    ("ec", "label"),
    [
        ("2.3.1.199", "Enzyme.Transferase"),
        ("3.1.26.n2", "Enzyme.Hydrolase"),
        ("3.1.26.N2|2.3.1.-", "Enzyme.Multitarget"),
    ],
)
def test_ranked_policy_uses_ec_before_synonyms(tmp_path, ec, label):
    adapter = _channel_ec_adapter(
        _profile(tmp_path, target_changes={"type": "vgic", "synonyms": ["SSC1"]}),
        RANKED_CLASS_POLICY_VERSION,
    )
    result = _classify(
        adapter,
        pref_name="Another protein",
        component_accessions="Q9BW60",
        target_gene_synonyms="SSC1",
        target_ec_numbers=ec,
    )
    assert result.projection["iuphar_target_id"] is None
    assert result.projection["effective_class"] == label
    assert result.projection["effective_source"] == "ec_rule"
    assert "invalid_ec" not in result.diagnostic_codes
    artifacts = {a.name: json.loads(a.payload) for a in result.artifacts}
    assert artifacts["candidates.json"] == []
    assert any(
        ec.split("|")[0] in item["content"] for item in artifacts["evidence.json"]
    )


@pytest.mark.parametrize(
    ("fields", "method"),
    [
        ({"target_ec_numbers": "3.1.26.n2"}, "exact_name"),
        (
            {"pref_name": "alternate label", "target_gene_synonyms": "TARGET1"},
            "exact_synonym",
        ),
    ],
)
def test_ranked_policy_accepts_exact_name_or_safe_synonym(tmp_path, fields, method):
    adapter = _channel_ec_adapter(
        _profile(tmp_path, target_changes={"type": "gpcr", "geneSymbol": "TARGET1"}),
        RANKED_CLASS_POLICY_VERSION,
    )
    result = _classify(adapter, component_accessions=None, **fields)
    assert result.projection["iuphar_target_id"] == "1"
    assert result.projection["iuphar_class"] == "Receptor"
    assert result.projection["effective_class"] == "Receptor"
    outputs = {a.name: json.loads(a.payload) for a in result.artifacts}
    assert method in {row["match_method"] for row in outputs["candidates.json"]}


def test_ranked_synonym_needs_corroboration_when_provider_lacks_anchors(tmp_path):
    adapter = _channel_ec_adapter(
        _profile(
            tmp_path,
            target_changes={
                "uniprotIds": [],
                "geneSymbol": "RIPK2",
                "synonyms": ["CCK"],
            },
        ),
        RANKED_CLASS_POLICY_VERSION,
    )
    result = _classify(adapter, pref_name="Cholecystokinin", target_gene_synonyms="CCK")
    assert result.projection["iuphar_target_id"] is None
    assert result.projection["effective_class"] is None
    rows = json.loads(
        next(a.payload for a in result.artifacts if a.name == "candidates.json")
    )
    assert [row["match_method"] for row in rows] == ["exact_synonym"]


@pytest.mark.parametrize("name", ["known enzyme", "alternate label"])
def test_ranked_text_match_does_not_override_incompatible_uniprot(tmp_path, name):
    target = _profile(tmp_path)
    adapter = _channel_ec_adapter(target, RANKED_CLASS_POLICY_VERSION)
    result = _classify(adapter, pref_name=name, component_accessions="Q9BW60")
    assert result.projection["iuphar_target_id"] is None
    assert result.projection["effective_class"] is None


@pytest.mark.parametrize(
    ("name", "taxonomy_id", "organism", "ec", "label"),
    [
        (
            "Sodium channel protein type 7",
            9606,
            "Homo sapiens",
            "unknown",
            "Ion Channel",
        ),
        (
            "Acetylcholine receptor alpha chain",
            9823,
            "Sus scrofa",
            "unknown",
            "Receptor",
        ),
        (
            "Long chain fatty acid elongase",
            9606,
            "Homo sapiens",
            "3.n2.26.9",
            "Enzyme.Transferase",
        ),
        (
            "Alcohol dehydrogenase",
            9606,
            "Homo sapiens",
            "unknown",
            "Enzyme.Oxidoreductase",
        ),
        (
            "Inhibitor-resistant protein kinase",
            9606,
            "Homo sapiens",
            "unknown",
            "Enzyme.Transferase",
        ),
        ("Cyclin-dependent kinase inhibitor", 9606, "Homo sapiens", "unknown", None),
        ("Protein kinase C inhibitor protein 1", 9606, "Homo sapiens", "unknown", None),
        ("Inhibitor of protein kinase", 9606, "Homo sapiens", "unknown", None),
        (
            "ATP-binding cassette transporter",
            9606,
            "Homo sapiens",
            "unknown",
            "Transporter",
        ),
        (
            "ATP-binding cassette transporter",
            9823,
            "Sus scrofa",
            "unknown",
            "Transporter",
        ),
        (
            "Calcium-binding protein kinase",
            9606,
            "Homo sapiens",
            "unknown",
            "Enzyme.Transferase",
        ),
        (
            "ATP-binding cassette transporter inhibitor",
            9606,
            "Homo sapiens",
            "unknown",
            None,
        ),
        ("Sodium channel beta blocker", 9606, "Homo sapiens", "unknown", None),
        (
            "Transmembrane sodium channel and receptor",
            9606,
            "Homo sapiens",
            "unknown",
            None,
        ),
    ],
)
def test_ranked_policy_uses_unambiguous_name_keywords_as_last_fallback(
    tmp_path, name, taxonomy_id, organism, ec, label
):
    adapter = _channel_ec_adapter(_profile(tmp_path), RANKED_CLASS_POLICY_VERSION)
    result = _classify(
        adapter,
        pref_name=name,
        taxonomy_id=taxonomy_id,
        organism=organism,
        target_ec_numbers=ec,
        component_accessions=None,
        target_protein_synonyms=None,
    )
    assert result.projection["iuphar_target_id"] is None
    assert result.projection["effective_class"] == label
    if label:
        assert result.projection["effective_source"] == "keyword_rule"
        assert result.projection["local_class"] == label


@pytest.mark.parametrize(
    ("kwargs", "expected_class", "expected_id"),
    [
        ({"pref_name": "Transcription factor MafG"}, "Receptor.Nuclear receptor", None),
        (
            {
                "pref_name": "Transcription-factor Jun",
                "taxonomy_id": 9913,
                "organism": "Bos taurus",
            },
            "Receptor.Nuclear receptor",
            None,
        ),
        ({"pref_name": "General transcription factor IIF subunit 2"}, None, None),
        ({"pref_name": "Inhibitor of transcription factor Jun"}, None, None),
        (
            {"pref_name": "Inhibitor of DNA-binding transcription factor Jun"},
            None,
            None,
        ),
        (
            {"pref_name": "Protein bound to the DNA-binding transcription factor Jun"},
            None,
            None,
        ),
        (
            {"pref_name": "Protein associated with activated transcription factor Jun"},
            None,
            None,
        ),
        (
            {"pref_name": "Coactivator of DNA-binding transcription factor Jun"},
            None,
            None,
        ),
        (
            {"pref_name": "DNA-binding transcription factor Jun"},
            "Receptor.Nuclear receptor",
            None,
        ),
        ({"pref_name": "Protein binding to transcription factor Jun"}, None, None),
        ({"pref_name": "Protein bound to the transcription factor Jun"}, None, None),
        (
            {"pref_name": "Protein interacting with transcription factor Jun"},
            None,
            None,
        ),
        ({"pref_name": "Protein associated with transcription factor Jun"}, None, None),
        ({"pref_name": "Transcription factor Jun coactivator"}, None, None),
        (
            {"pref_name": "Membrane-bound transcription factor site-1 protease"},
            "Enzyme.Hydrolase",
            None,
        ),
        (
            {
                "pref_name": "Transcription factor MafG",
                "component_accessions": "P12345",
            },
            "Enzyme",
            "1",
        ),
        (
            {
                "pref_name": "Transcription factor MafG",
                "target_ec_numbers": "3.1.26.n2",
            },
            "Enzyme.Hydrolase",
            None,
        ),
    ],
)
def test_global_transcription_factor_fallback(
    tmp_path, kwargs, expected_class, expected_id
):
    adapter = _channel_ec_adapter(
        _profile(tmp_path), TRANSCRIPTION_FACTOR_POLICY_VERSION
    )
    result = _classify(
        adapter,
        **({"component_accessions": None, "target_protein_synonyms": None} | kwargs),
    )
    assert result.projection["effective_class"] == expected_class
    assert result.projection["iuphar_target_id"] == expected_id
    if expected_class == "Receptor.Nuclear receptor":
        assert result.projection["local_class"] == expected_class
        assert result.projection["effective_source"] == "keyword_rule"


def test_older_ranked_policy_keeps_transcription_factor_outcome(tmp_path):
    adapter = _channel_ec_adapter(_profile(tmp_path), RANKED_CLASS_POLICY_VERSION)
    result = _classify(
        adapter,
        pref_name="Transcription factor MafG",
        component_accessions=None,
        target_protein_synonyms=None,
    )
    assert result.projection["effective_class"] is None


@pytest.mark.parametrize(
    ("changes", "expected_id", "expected_class"),
    [
        ({"pref_name": "Example kinase"}, "1", "Enzyme.Transferase"),
        (
            {"pref_name": "Example", "target_ec_numbers": "3.1.26.n2"},
            "1",
            "Enzyme.Hydrolase",
        ),
        (
            {
                "pref_name": "Example",
                "organism": None,
                "taxonomy_id": None,
                "target_ec_numbers": "3.1.26.n2",
            },
            None,
            "Enzyme.Hydrolase",
        ),
        (
            {
                "pref_name": "Example",
                "organism": "Bos taurus",
                "taxonomy_id": 9913,
                "target_ec_numbers": "2.3.1.-|3.5.1.44",
            },
            None,
            "Enzyme.Multitarget",
        ),
    ],
)
def test_reviewed_policy_fallbacks_keep_direct_identity_scoped(
    tmp_path, changes, expected_id, expected_class
):
    profile = _profile(
        tmp_path,
        target_changes={"type": "unmapped"},
        required_target_types=["unmapped"],
    )
    result = _classify(
        _channel_ec_adapter(profile, REVIEWED_CLASS_POLICY_VERSION),
        **changes,
    )
    assert result.projection["iuphar_target_id"] == expected_id
    assert result.projection["effective_class"] == expected_class


def test_current_rule_catalog_records_the_enzyme_subclass(tmp_path):
    profile = _profile(
        tmp_path,
        target_changes={"type": "gpcr"},
        required_target_types=["gpcr"],
        rules_version=LOCAL_RULE_CATALOG_VERSION,
        schema_version="3.2.0",
    )
    adapter = IupharTargetClassificationAdapter(profile, table_contract="3.2.0")
    result = _classify(adapter, target_ec_numbers="3.4.21.1")
    assert profile.classification_schema_version == "3.2.0"
    assert result.projection["iuphar_class"] == "Receptor"
    assert result.projection["effective_class"] == "Receptor"
    assert result.projection["local_class"] == "Enzyme"
    assert result.projection["iuphar_subclasses"] == '["G protein-coupled receptors"]'
    assert (
        result.projection["effective_subclasses"] == '["G protein-coupled receptors"]'
    )
    # Local subclasses stay empty: local inference does not propagate EC
    # subclasses into local_subclasses yet (open subclass-propagation gap).
    assert result.projection["local_subclasses"] == "[]"


@pytest.mark.parametrize(
    "changes,reason",
    [
        ({"target_type": "PROTEIN COMPLEX"}, "unsupported_target_type"),
        ({"taxonomy_id": 10116, "organism": "Rattus norvegicus"}, "unsupported_taxon"),
        ({"taxonomy_id": True}, "invalid_taxonomy_id"),
        ({"organism": "Mus musculus"}, "taxonomy_name_conflict"),
        (
            {"taxonomy_id": None, "organism": "Mus musculus"},
            "missing_taxonomy_for_known_organism",
        ),
    ],
)
def test_unsupported_inputs_keep_identity_without_assigning_class(
    tmp_path, changes, reason
):
    result = _classify(IupharTargetClassificationAdapter(_profile(tmp_path)), **changes)
    assert result.input_row_id == "target:1"
    assert result.projection["iuphar_class"] is None
    assert result.diagnostic_codes == (reason,)


def test_chembl_id_does_not_become_explicit_iuphar_id(tmp_path):
    result = _classify(
        IupharTargetClassificationAdapter(_profile(tmp_path)),
        target_id="1",
        component_accessions="unknown",
        pref_name="unknown",
        target_protein_synonyms="unknown",
    )
    assert result.projection["iuphar_target_id"] is None
    assert result.projection["iuphar_class"] is None


def test_batch_results_follow_keys_and_duplicate_identity_is_rejected(tmp_path):
    adapter = IupharTargetClassificationAdapter(_profile(tmp_path))
    rows = (
        TargetClassificationInput("z", _business()),
        TargetClassificationInput("a", _business()),
    )
    batch = adapter.classify_batch(rows, run_id="run", run_started_at="fixed")
    assert tuple(result.input_row_id for result in batch.results) == ("z", "a")
    individual = adapter.classify_record(
        _business(), input_row_id="a", run_id="run", run_started_at="fixed"
    )
    assert batch.results[1].artifacts == individual.artifacts
    with pytest.raises(ValueError, match="duplicate"):
        adapter.classify_batch((rows[0], rows[0]), run_id="run", run_started_at="fixed")


def test_payload_tampering_and_duplicate_json_keys_are_rejected(tmp_path):
    profile = _profile(tmp_path)
    (tmp_path / "targets.json").write_bytes(b"[]")
    with pytest.raises(ValueError, match="digest"):
        load_snapshot_manifest(
            tmp_path / "snapshot.json", profile.snapshot.snapshot_manifest_sha256
        )
    with pytest.raises(ValueError, match="duplicate JSON key"):
        parse_target_payloads(b'[{"targetId":1,"targetId":2}]')


@pytest.mark.parametrize(
    "key,value",
    [
        ("status", "NOT_RUN"),
        ("reference_cases_accepted", False),
        ("snapshot_manifest_sha256", "d" * 64),
    ],
)
def test_receipt_cannot_admit_unexecuted_or_other_snapshot_cases(key, value):
    receipt = {**_receipt("a" * 64), key: value}
    with pytest.raises(ValueError):
        validate_acceptance_receipt(receipt, snapshot_manifest_sha256="a" * 64)


def test_evidence_retries_and_completion_check_expected_rows(tmp_path):
    profile = _profile(tmp_path)
    result = _classify(IupharTargetClassificationAdapter(profile))
    store = LocalTargetClassificationEvidenceStore(
        tmp_path / "evidence",
        snapshot_manifest_sha256=profile.snapshot.snapshot_manifest_sha256,
        profile_sha256=profile.profile_sha256,
    )
    reference = store.publish_result(result, run_id="run-a", batch_id="batch-1")
    assert store.publish_result(result, run_id="run-a", batch_id="batch-1") == reference
    with pytest.raises(ValueError, match="expected rows"):
        store.finalize_run(
            run_id="run-a", expected_row_ids=(result.input_row_id, "missing")
        )
    final = store.finalize_run(run_id="run-a", expected_row_ids=(result.input_row_id,))
    assert (
        store.finalize_run(run_id="run-a", expected_row_ids=(result.input_row_id,))
        == final
    )
    document = json.loads((tmp_path / "evidence/run-a/manifest.json").read_bytes())
    assert document["status"] == "complete" and document["row_count"] == 1
    assert len(document["artifact_sha256"]) == 7
    other = replace(result, input_row_id="new-row")
    with pytest.raises(ValueError, match="already finalized"):
        store.publish_result(other, run_id="run-a", batch_id="batch-1")


def test_evidence_conflicting_retry_is_not_overwritten(tmp_path):
    profile = _profile(tmp_path)
    result = _classify(IupharTargetClassificationAdapter(profile))
    store = LocalTargetClassificationEvidenceStore(
        tmp_path / "evidence",
        snapshot_manifest_sha256=profile.snapshot.snapshot_manifest_sha256,
        profile_sha256=profile.profile_sha256,
    )
    store.publish_result(result, run_id="run-a", batch_id="batch-1")
    changed = replace(
        result,
        artifacts=tuple(
            TargetClassificationArtifact(item.name, b'{"rows":7}')
            if item.name == "metrics.json"
            else item
            for item in result.artifacts
        ),
    )
    with pytest.raises(ValueError, match="conflicting"):
        store.publish_result(changed, run_id="run-a", batch_id="batch-1")


def test_evidence_cannot_be_published_under_another_run(tmp_path):
    profile = _profile(tmp_path)
    result = _classify(IupharTargetClassificationAdapter(profile))
    store = LocalTargetClassificationEvidenceStore(
        tmp_path / "evidence",
        snapshot_manifest_sha256=profile.snapshot.snapshot_manifest_sha256,
        profile_sha256=profile.profile_sha256,
    )
    with pytest.raises(ValueError, match="another run"):
        store.publish_result(result, run_id="run-b", batch_id="batch-1")


def test_profile_cannot_claim_an_unexecuted_normalization_version(tmp_path):
    profile = _profile(tmp_path)
    document = json.loads((tmp_path / "profile.json").read_bytes())
    document["normalization_version"] = "unexecuted-rules"
    reference = _write(tmp_path, "profile.json", document)
    with pytest.raises(ValueError, match="executing adapter"):
        load_profile(
            tmp_path / "profile.json", reference["sha256"], require_acceptance=False
        )


@pytest.mark.parametrize(
    "policy",
    [
        CHANNEL_EC_POLICY_VERSION,
        RANKED_CLASS_POLICY_VERSION,
        TRANSCRIPTION_FACTOR_POLICY_VERSION,
    ],
)
def test_ambiguous_channel_anchor_blocks_every_ec_fallback(tmp_path, policy):
    from iuphar_target_class.pipeline import IndexedSnapshot

    profile = _profile(tmp_path, target_changes={"type": "vgic"})
    old = profile.snapshot.snapshot
    second = replace(old.catalog[0], target_id="2", uniprot_ids=("Q12345",))
    snapshot = IndexedSnapshot.from_approved_gtopdb(
        snapshot_id=old.snapshot_id,
        release=old.mapping_version,
        complete=True,
        catalog=(*old.catalog, second),
        annotations={
            **old.annotations,
            "2": replace(old.annotations["1"], target_id="2"),
        },
    )
    profile = replace(profile, snapshot=replace(profile.snapshot, snapshot=snapshot))
    result = _classify(
        _channel_ec_adapter(profile, policy),
        component_accessions="P12345|Q12345",
        target_ec_numbers="2.7.11.1|3.4.21.1",
    )
    assert result.projection["iuphar_target_id"] is None
    assert result.projection["effective_class"] is None


def test_extended_runtime_projection_is_policy_selected(tmp_path):
    from bioetl.infrastructure.adapters.iuphar.adapter_inputs import adapt_inputs
    from iuphar_target_class.bioetl_input import KERNEL_EXTENDED_V1

    profile = replace(
        _profile(tmp_path), matching_policy_version=EXTENDED_POLICY_VERSION
    )
    business = _business(hgnc_name="TP53", ensembl_gene_id="ENSG00000141510.1")
    inputs, rejected = adapt_inputs(
        (TargetClassificationInput("target:1", business),),
        profile,
        include_detail=False,
    )
    assert not rejected
    assert inputs[0].fields == project_target_fields(
        business, "9606", input_contract_version=KERNEL_EXTENDED_V1
    )
    assert inputs[0].fields["input_contract_version"] == KERNEL_EXTENDED_V1
    # Selection does not grant production admission to the unqualified policy.
    with pytest.raises(ValueError, match="computational profile tuple"):
        IupharTargetClassificationAdapter(profile)


def test_hgnc_anchor_runtime_and_canonical_fields_match(tmp_path):
    from bioetl.infrastructure.adapters.iuphar.adapter_inputs import adapt_inputs
    from iuphar_target_class.bioetl_input import project_target_fields
    from iuphar_target_class.models import RawTargetRow, RunProvenance
    from iuphar_target_class.pipeline import IndexedSnapshot, classify_batch

    profile = _profile(tmp_path)
    old = profile.snapshot.snapshot
    snapshot = IndexedSnapshot.from_approved_gtopdb(
        snapshot_id=old.snapshot_id,
        release=old.mapping_version,
        complete=True,
        catalog=(replace(old.catalog[0], hgnc_ids=("101",)),),
        annotations=old.annotations,
    )
    profile = replace(
        profile,
        matching_policy_version=ANCHOR_PRIORITY_POLICY_VERSION,
        snapshot=replace(profile.snapshot, snapshot=snapshot),
    )
    business = _business(
        component_accessions=None,
        target_xref_hgnc_ids="HGNC:101",
        pref_name="unseen protein",
        target_protein_synonyms=None,
    )
    inputs, rejected = adapt_inputs(
        (TargetClassificationInput("target:1", business),),
        profile,
        include_detail=False,
    )
    canonical = project_target_fields(business, "9606")
    assert not rejected
    assert inputs[0].fields == canonical
    assert "hgnc" not in canonical
    batch = classify_batch(
        (RawTargetRow("target:1", canonical, "protein"),),
        snapshot=snapshot,
        provenance=RunProvenance(
            snapshot.snapshot_id,
            profile.normalization_version,
            profile.rules_version,
            profile.classification_schema_version,
            "2026-11-16T00:00:00Z",
            "2026-11-16T00:01:00Z",
            ANCHOR_PRIORITY_POLICY_VERSION,
        ),
        run_id="run-a",
    )
    runtime = IupharTargetClassificationAdapter(profile).classify_record(
        business,
        input_row_id="target:1",
        run_id="run-a",
        run_started_at="2026-11-16T00:01:00Z",
    )
    assert batch.rows[0].result.matched_target_id == "1"
    assert runtime.projection["iuphar_target_id"] == "1"


@pytest.mark.parametrize("ec", [None, "3.1.26.n2"])
def test_ranked_ec_preempts_an_otherwise_corroborated_synonym(tmp_path, ec):
    profile = _profile(
        tmp_path,
        target_changes={"type": "vgic", "geneSymbol": "SSC1", "synonyms": ["SSC1"]},
    )
    result = _classify(
        _channel_ec_adapter(profile, RANKED_CLASS_POLICY_VERSION),
        pref_name="alternate label",
        component_accessions=None,
        target_gene_synonyms="SSC1",
        target_ec_numbers=ec,
    )
    artifacts = {a.name: json.loads(a.payload) for a in result.artifacts}
    if ec is None:
        assert result.projection["iuphar_target_id"] == "1"
        assert result.projection["effective_class"] == "Ion Channel"
        assert "exact_synonym" in {
            row["match_method"] for row in artifacts["candidates.json"]
        }
    else:
        assert result.projection["iuphar_target_id"] is None
        assert result.projection["effective_class"] == "Enzyme.Hydrolase"
        assert result.projection["effective_source"] == "ec_rule"
        assert artifacts["candidates.json"] == []


def test_shadow_hgnc_profile_requires_source_verified_snapshot_schema(tmp_path):
    profile_path = _profile_path(_profile(tmp_path))
    source = json.loads(profile_path.read_bytes())
    source["matching_policy_version"] = ANCHOR_PRIORITY_POLICY_VERSION
    reference = _write(profile_path.parent, "legacy-hgnc-profile.json", source)
    with pytest.raises(
        ValueError,
        match="HGNC anchor priority requires source-verified snapshot schema 2",
    ):
        load_profile(
            profile_path.parent / reference["path"],
            reference["sha256"],
            require_acceptance=False,
        )


@pytest.mark.parametrize(
    ("taxon", "organism", "hgnc", "accession", "method", "target_id"),
    [
        (9606, "Homo sapiens", "HGNC:101", None, "hgnc", "1"),
        (9606, "Homo sapiens", "HGNC:101", "Q88888", "hgnc", None),
        (9606, "Homo sapiens", "unknown", "P12345", "uniprot_xref", "1"),
        (10090, "Mus musculus", "HGNC:101", "Q88888", None, None),
    ],
)
def test_verified_hgnc_profile_uses_canonical_input_fields(
    tmp_path, taxon, organism, hgnc, accession, method, target_id
):
    provider = synthetic_export_row()
    provider["HGNC id"] = "101"
    root, _ = synthetic_snapshot_bundle(
        tmp_path, rows=[provider], species=("9606", "10090")
    )
    profile = json.loads((root / "profile.json").read_bytes())
    profile["matching_policy_version"] = ANCHOR_PRIORITY_POLICY_VERSION
    reference = _write(root, "hgnc-profile.json", profile)
    adapter = IupharTargetClassificationAdapter(
        load_profile(
            root / reference["path"], reference["sha256"], require_acceptance=False
        )
    )
    business = _business(
        pref_name="Other name",
        target_protein_synonyms="unknown",
        taxonomy_id=taxon,
        organism=organism,
        component_accessions=accession,
        target_xref_hgnc_ids=hgnc,
    )
    result = _classify(adapter, **business)
    assert result.projection["iuphar_target_id"] == target_id
    assert result.projection["iuphar_class"] == ("Receptor" if target_id else None)
    classification = json.loads(
        next(a.payload for a in result.artifacts if a.name == "classification.json")
    )[0]
    expected = project_target_fields(business, str(taxon))
    assert "hgnc" not in classification["raw_fields"]
    assert (
        classification["raw_fields"]["source_business_data"]
        == expected["source_business_data"]
    )
    assert classification["match_method"] == ([method] if method else [])


@pytest.mark.parametrize(
    "policy", [RANKED_CLASS_POLICY_VERSION, TRANSCRIPTION_FACTOR_POLICY_VERSION]
)
def test_ranked_channel_candidate_blocks_ec_when_identity_is_unresolved(
    tmp_path, policy
):
    adapter = _channel_ec_adapter(
        _profile(tmp_path, target_changes={"type": "vgic"}), policy
    )
    result = _classify(
        adapter, component_accessions="Q9BW60", target_ec_numbers="3.1.1.1"
    )
    assert result.projection["iuphar_target_id"] is None
    assert result.projection["effective_class"] is None


@pytest.mark.parametrize(
    "policy",
    [
        CHANNEL_EC_POLICY_VERSION,
        RANKED_CLASS_POLICY_VERSION,
        TRANSCRIPTION_FACTOR_POLICY_VERSION,
    ],
)
@pytest.mark.parametrize("ec", ["unknown", "3.1.1.1"])
def test_channel_priority_does_not_resolve_a_third_class(tmp_path, policy, ec):
    adapter = _channel_ec_adapter(
        _profile(
            tmp_path,
            target_changes={"type": "vgic", "familyIds": [1, 78, 471]},
        ),
        policy,
    )
    result = _classify(adapter, target_ec_numbers=ec)
    assert result.projection["iuphar_target_id"] == "1"
    assert result.projection["iuphar_annotation_status"] == "conflicting"
    assert result.projection["iuphar_class"] is None
    assert result.projection["effective_class"] is None
    assert result.projection["effective_source"] != "channel_priority"


@pytest.mark.parametrize(
    "policy", [RANKED_CLASS_POLICY_VERSION, TRANSCRIPTION_FACTOR_POLICY_VERSION]
)
@pytest.mark.parametrize(
    "name",
    [
        "Inhibitor of protein kinase",
        "Protein binding to receptor",
        "Protein interacting with sodium channel",
        "Protein associated with the membrane transporter",
        "Activator of alcohol dehydrogenase",
        "Ligand for receptor",
    ],
)
def test_keyword_fallback_does_not_classify_a_functional_partner(
    tmp_path, policy, name
):
    adapter = _channel_ec_adapter(_profile(tmp_path), policy)
    result = _classify(
        adapter,
        pref_name=name,
        component_accessions=None,
        target_protein_synonyms=None,
    )
    assert result.projection["iuphar_target_id"] is None
    assert result.projection["effective_class"] is None
    assert result.projection["effective_source"] != "keyword_rule"


def test_v33_adapter_passes_same_reference_to_kernel_and_projection(
    tmp_path, monkeypatch
):
    from bioetl.infrastructure.adapters.iuphar import adapter as adapter_module
    from tests.unit.iuphar_target_class.test_exact_scope_reference_resolution import (
        reference,
    )

    profile = _profile(tmp_path)
    ref = replace(reference(), snapshot_id=profile.snapshot.snapshot.snapshot_id)
    profile = replace(
        profile, classification_schema_version="3.3.0", extended_reference=ref
    )
    with pytest.raises(
        ValueError, match="unsupported IUPHAR computational profile tuple"
    ):
        IupharTargetClassificationAdapter(profile, table_contract="3.3.0")

    # Exercise the wiring only; this does not grant the synthetic tuple admission.
    monkeypatch.setattr(
        adapter_module, "validate_adapter_compatibility", lambda *a, **k: None
    )
    real_batch = adapter_module.classify_batch
    real_project = adapter_module._row_result
    observed = []

    def classify(*args, **kwargs):
        observed.append(("kernel", kwargs["extended_reference"]))
        assert kwargs["require_extended_reference"] is True
        return real_batch(*args, **kwargs)

    def project(*args, **kwargs):
        observed.append(("projection", kwargs["extended_reference"]))
        return real_project(*args, **kwargs)

    monkeypatch.setattr(adapter_module, "classify_batch", classify)
    monkeypatch.setattr(adapter_module, "_row_result", project)
    _classify(IupharTargetClassificationAdapter(profile, table_contract="3.3.0"))
    assert observed == [("kernel", ref), ("projection", ref)]
    assert all(value is ref for _, value in observed)


@pytest.mark.parametrize("name", ["Inactive kinase", "Protein kinase"])
def test_activity_conflict_never_reopens_synonym_matching(tmp_path, name):
    profile = _profile(
        tmp_path,
        target_changes={"type": "vgic", "geneSymbol": "HER1", "synonyms": ["HER1"]},
    )
    adapter = _channel_ec_adapter(profile, RANKED_CLASS_POLICY_VERSION)
    result = _classify(
        adapter,
        pref_name=name,
        component_accessions=["Q99999"],
        target_gene_synonyms="HER1",
        target_protein_synonyms="HER1",
        target_ec_policy="validated_activity_v1",
        target_ec_sources_v1={"chembl": {"raw": "3.4.21.5", "bound": True}},
    )
    assert _catalytic_evidence(result)["status"] == "conflicting_activity_name"
    assert result.projection["iuphar_target_id"] is None
    artifacts = {a.name: json.loads(a.payload) for a in result.artifacts}
    assert artifacts["candidates.json"] == []


@pytest.mark.parametrize("policy", ["validated_sources_v1", "validated_activity_v1"])
def test_ranked_source_reconciliation_preserves_preliminary_ec(tmp_path, policy):
    adapter = _channel_ec_adapter(_profile(tmp_path), RANKED_CLASS_POLICY_VERSION)
    result = _classify(
        adapter,
        pref_name="Alternate label",
        component_accessions=["Q99999"],
        target_protein_synonyms=None,
        target_ec_policy=policy,
        target_ec_sources_v1={"chembl": {"raw": "3.1.26.n2", "bound": True}},
    )
    assert result.projection["effective_class"] == "Enzyme.Hydrolase"
    evidence = _catalytic_evidence(result)
    assert evidence["status"] == "single_group"
    assert evidence["sources"][0]["parsed"][0]["confirmed_levels"] == [
        "3",
        "3.1",
        "3.1.26",
    ]

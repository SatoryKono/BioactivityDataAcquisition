"""Public runtime identity boundaries; synthetic profiles confer no admission."""

from __future__ import annotations

from dataclasses import replace

import pytest

from bioetl.composition.runtime_builders.config_access import load_pipeline_config
from bioetl.composition.bootstrap.assembly.target_classification_identity import (
    apply_target_contract_identity,
    target_classification_contract_schema_identity,
    target_classification_normalization_identity,
    target_classification_source_refs,
)
from bioetl.composition.bootstrap.assembly import target_classification_session
from bioetl.composition.bootstrap.assembly.storage import (
    build_target_classification_session,
    hydrate_target_runtime_config,
    load_target_runtime_profile,
)
from bioetl.composition.bootstrap.assembly.target_classification_runtime import (
    validate_target_runtime_dependency,
)
from bioetl.domain.contracts.gold.chembl_target_classification import (
    target_v31_schema_hash,
    target_v32_schema_hash,
    target_v33_schema_hash,
)
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v31_normalization_profile,
    target_v33_normalization_profile,
)
from bioetl.infrastructure.config.contract_identity_resolution import (
    resolve_contract_identity,
)
from iuphar_target_class.bioetl_input import project_target_fields
from iuphar_target_class.identifier_roles import (
    LEGACY_MATCHING_POLICY_VERSION,
    MATCHING_POLICY_VERSION,
)
from iuphar_target_class.matching import CatalogTarget, MatchQuery, resolve_match
from tests.helpers.iuphar_snapshot import synthetic_snapshot_bundle

pytestmark = pytest.mark.unit


def _mode(config, mode):
    return config.model_copy(
        update={
            "target_classification": config.target_classification.model_copy(
                update={"mode": mode, "table_contract": None}
            )
        }
    )


@pytest.mark.parametrize("mode", ["off", "shadow", "enrich"])
def test_selected_contract_identity_preserves_dq_and_legacy_modes(mode):
    config = _mode(load_pipeline_config("chembl_target"), mode)
    original = resolve_contract_identity(
        provider="chembl", entity="target", strict=True
    )
    selected = apply_target_contract_identity(config, original)
    if mode != "enrich":
        assert selected is original
        assert target_classification_contract_schema_identity(config) is None
        assert target_classification_normalization_identity(config) is None
        return
    normalization = target_v31_normalization_profile().identity
    assert selected == replace(
        original,
        contract_version="3.1.0",
        contract_schema_hash=target_v31_schema_hash(),
        normalization_profile_ref=normalization.profile_name,
        normalization_profile_version=normalization.profile_version,
        normalization_profile_hash=normalization.profile_hash,
    )
    assert selected.dq_policy_ref == original.dq_policy_ref
    assert selected.rule_bundle_version == original.rule_bundle_version
    assert selected.contract_ref == original.contract_ref


def test_explicit_v32_contract_selects_the_v32_identity():
    config = load_pipeline_config("chembl_target")
    config = config.model_copy(
        update={
            "target_classification": config.target_classification.model_copy(
                update={"mode": "enrich", "table_contract": "3.2.0"}
            )
        }
    )
    assert target_classification_contract_schema_identity(config) == (
        "3.2.0",
        target_v32_schema_hash(),
    )


def test_explicit_v33_contract_selects_schema_and_normalization_identity():
    config = load_pipeline_config("chembl_target")
    config = config.model_copy(
        update={
            "target_classification": config.target_classification.model_copy(
                update={"mode": "enrich", "table_contract": "3.3.0"}
            )
        }
    )
    assert target_classification_contract_schema_identity(config) == (
        "3.3.0",
        target_v33_schema_hash(),
    )
    identity = target_v33_normalization_profile().identity
    assert target_classification_normalization_identity(config) == (
        identity.profile_name,
        identity.profile_version,
        identity.profile_hash,
    )


def test_storage_keeps_the_target_classification_public_entrypoints():
    assert (
        build_target_classification_session
        is target_classification_session.build_target_classification_session
    )
    assert (
        hydrate_target_runtime_config
        is target_classification_session.hydrate_target_runtime_config
    )
    assert (
        load_target_runtime_profile
        is target_classification_session.load_target_runtime_profile
    )


def test_disabled_or_unrelated_config_has_no_classification_dependency():
    config = _mode(load_pipeline_config("chembl_target"), "off")
    assert load_target_runtime_profile(config) is None
    assert build_target_classification_session(config, object()) is None
    assert target_classification_source_refs(config) == ()
    assert target_classification_source_refs(object()) == ()
    assert target_classification_contract_schema_identity(object()) is None
    assert target_classification_normalization_identity(object()) is None
    assert validate_target_runtime_dependency(object()) is None


def test_relative_profile_uses_actual_configs_parent_and_checks_frozen_bytes(
    tmp_path, monkeypatch
):
    root, bundle = synthetic_snapshot_bundle(tmp_path / "frozen")
    config = load_pipeline_config("chembl_target")
    config = config.model_copy(
        update={
            "target_classification": config.target_classification.model_copy(
                update={
                    "mode": "shadow",
                    "table_contract": None,
                    "snapshot_manifest": str(
                        (root / "profile.json").relative_to(tmp_path)
                    ),
                    "snapshot_manifest_sha256": bundle.profile_sha256,
                }
            )
        }
    )
    monkeypatch.setattr(
        "bioetl.infrastructure.config.config_root.resolve_configs_root",
        lambda: tmp_path / "configs",
    )
    profile = load_target_runtime_profile(config)
    assert profile.profile_uri == (root / "profile.json").as_uri()
    assert profile.profile_sha256 == bundle.profile_sha256
    (root / "profile.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="digest mismatch"):
        load_target_runtime_profile(config)


def test_preflight_rejects_unsupported_physical_tuple(tmp_path):
    root, bundle = synthetic_snapshot_bundle(tmp_path / "frozen")
    config = load_pipeline_config("chembl_target")
    classification = config.target_classification.model_copy(
        update={
            "mode": "shadow",
            "table_contract": "3.0.0",
            "snapshot_manifest": str(root / "profile.json"),
            "snapshot_manifest_sha256": bundle.profile_sha256,
        }
    )
    shadow = config.model_copy(update={"target_classification": classification})
    assert load_target_runtime_profile(shadow) is not None
    # Physical 3.3.0 null projection is admitted for historical profiles.
    v33 = config.model_copy(
        update={
            "target_classification": classification.model_copy(
                update={"mode": "enrich", "table_contract": "3.3.0"}
            )
        }
    )
    assert load_target_runtime_profile(v33, require_new_admission=False) is not None
    unknown = config.model_copy(
        update={
            "target_classification": classification.model_copy(
                update={"mode": "enrich", "table_contract": "9.9.9"}
            )
        }
    )
    with pytest.raises(ValueError, match="target table contract must be"):
        load_target_runtime_profile(unknown, require_new_admission=False)


def test_acceptance_receipt_uri_is_preserved_in_source_refs(tmp_path, monkeypatch):
    """P2: acceptance digest must keep a resolvable immutable_uri for replay."""
    import json

    from bioetl.infrastructure.adapters.iuphar import load_profile
    from tests.helpers.iuphar_snapshot import (
        synthetic_reference_receipt,
        write_fixture_json,
    )

    root, bundle = synthetic_snapshot_bundle(tmp_path / "frozen")
    profile_document = json.loads((root / "profile.json").read_bytes())
    receipt = synthetic_reference_receipt(
        bundle.snapshot_sha256, root=root / "acceptance-fixture"
    )
    receipt["normalization_version"] = profile_document["normalization_version"]
    receipt["rules_version"] = profile_document["rules_version"]
    receipt["classification_schema_version"] = profile_document[
        "classification_schema_version"
    ]
    receipt["matching_policy_version"] = profile_document["matching_policy_version"]
    receipt_path = root / "acceptance.json"
    receipt_hash = write_fixture_json(receipt_path, receipt)
    profile_document["acceptance"] = {
        "path": "acceptance.json",
        "sha256": receipt_hash,
    }
    profile_hash = write_fixture_json(root / "profile.json", profile_document)
    loaded = load_profile(root / "profile.json", profile_hash, require_acceptance=True)
    assert loaded.acceptance_sha256 == receipt_hash
    assert loaded.acceptance_uri == receipt_path.resolve().as_uri()

    config = load_pipeline_config("chembl_target").model_copy(
        update={
            "target_classification": load_pipeline_config(
                "chembl_target"
            ).target_classification.model_copy(
                update={
                    "mode": "enrich",
                    "table_contract": "3.1.0",
                    "snapshot_manifest": str(root / "profile.json"),
                    "snapshot_manifest_sha256": profile_hash,
                }
            )
        }
    )
    monkeypatch.setattr(
        "bioetl.composition.bootstrap.assembly.target_classification_identity.load_target_runtime_profile",
        lambda _config: loaded,
    )
    refs = target_classification_source_refs(config)
    acceptance = [
        item
        for item in refs[0].input_snapshots
        if item.content_hash == receipt_hash
        and item.snapshot_id.startswith("acceptance:")
    ]
    assert len(acceptance) == 1
    assert acceptance[0].immutable_uri == loaded.acceptance_uri


def test_reference_bundle_pin_survives_identity_and_backup_replay(tmp_path):
    """T69: optional reference pins enter identity closure without activating enrich."""
    import json
    import shutil

    from bioetl.infrastructure.adapters.iuphar import load_profile
    from tests.helpers.iuphar_snapshot import write_fixture_json

    root, bundle = synthetic_snapshot_bundle(tmp_path / "frozen")
    reference_digest = write_fixture_json(
        root / "reference-bundle.json",
        {
            "artifact": "bioetl_iuphar_reference_bundle",
            "schema_version": 1,
            "dictionary_version": "extended-v1",
            "fixture_kind": "synthetic-pin-only",
        },
    )
    profile_document = json.loads((root / "profile.json").read_bytes())
    profile_document["reference_bundle"] = {
        "path": "reference-bundle.json",
        "sha256": reference_digest,
    }
    profile_hash = write_fixture_json(root / "profile.json", profile_document)
    loaded = load_profile(root / "profile.json", profile_hash, require_acceptance=False)
    assert loaded.reference_pins == {"reference_bundle": reference_digest}
    assert loaded.reference_uris["reference_bundle"].endswith("reference-bundle.json")

    config = load_pipeline_config("chembl_target").model_copy(
        update={
            "target_classification": load_pipeline_config(
                "chembl_target"
            ).target_classification.model_copy(
                update={
                    "mode": "shadow",
                    "table_contract": "3.0.0",
                    "snapshot_manifest": str(root / "profile.json"),
                    "snapshot_manifest_sha256": profile_hash,
                }
            )
        }
    )
    refs = target_classification_source_refs(config)
    assert refs
    digests = {item.content_hash for item in refs[0].input_snapshots}
    assert profile_hash in digests
    assert reference_digest in digests

    backup = tmp_path / "backup"
    shutil.copytree(root, backup)
    restored = load_profile(
        backup / "profile.json", profile_hash, require_acceptance=False
    )
    assert restored.reference_pins == loaded.reference_pins
    validate_target_runtime_dependency(config, exact_replay=True)


def test_rf002_projection_keeps_primary_and_auxiliary_roles_distinct() -> None:
    """RF-002 (#13310): unknown xref must not merge into mandatory primary anchors."""
    fields = project_target_fields(
        {
            "target_id": "CHEMBL1",
            "component_accessions": '["P11111"]',
            "target_xref_uniprot_ids": "Q99999",
            "pref_name": "Example",
        },
        "9606",
    )
    assert fields["uniprot"] == "P11111"
    assert fields["uniprot_xref"] == "Q99999"
    catalog = (
        CatalogTarget(
            "1",
            ("P11111",),
            None,
            None,
            "human",
            (),
            (),
        ),
    )
    matched = resolve_match(
        MatchQuery(
            None,
            ("P11111",),
            None,
            None,
            "human",
            None,
            (),
            auxiliary_uniprot_ids=("Q99999",),
        ),
        catalog,
        snapshot_complete=True,
    )
    conflict = resolve_match(
        MatchQuery("1", ("P22222",), None, None, "human", None, ()),
        (
            CatalogTarget("1", ("P11111",), None, None, "human", (), ()),
            CatalogTarget("2", ("P22222",), None, None, "human", (), ()),
        ),
        snapshot_complete=True,
    )
    assert matched.match_status == "matched"
    assert conflict.match_status == "identity_conflict"
    assert MATCHING_POLICY_VERSION != LEGACY_MATCHING_POLICY_VERSION

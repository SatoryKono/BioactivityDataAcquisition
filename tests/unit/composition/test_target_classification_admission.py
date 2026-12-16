"""Admission of the shipped IUPHAR profile at the three target writer entry points."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from shutil import copytree

import pytest

from iuphar_target_class.effective_policy import (
    RF006_RELEASE_RULES_VERSION,
    WORKING_SUBCLASS_REVIEW_RULES_VERSION,
)

from bioetl.application.services.target_runtime.scope import (
    bind_target_classification_dependency,
    reset_target_classification_dependency,
)
from bioetl.application.services.workflow.control_plane.mutation_plan import (
    WorkflowMutationSpec,
)
from bioetl.composition.bootstrap.assembly import storage, target_classification_runtime
from bioetl.composition.bootstrap.assembly.target_classification_identity import (
    load_target_aware_pipeline_config,
)
from bioetl.composition.runtime_builders import config_access
from bioetl.composition.runtime_builders.config_access import load_pipeline_config
from bioetl.domain.workflow import WorkflowConfig, WorkflowStepConfig
from bioetl.infrastructure.config.config_root import resolve_repo_relative_path
from bioetl.infrastructure.config.settings_api import Settings
from bioetl.infrastructure.config.composite_config_api import load_composite_config
from bioetl.infrastructure.schemas.target_classification_config import (
    TargetClassificationYamlConfig,
)

from bioetl.infrastructure.storage.target_classification_guard import (
    assert_composite_target_table_compatibility,
    assert_target_table_compatibility,
)
from bioetl.infrastructure.storage.target_v40_qualification import (
    isolated_target_qualification_destinations,
)

pytestmark = pytest.mark.unit


def test_shipped_profile_loads_from_only_versioned_configuration(tmp_path):
    config = load_pipeline_config("chembl_target")
    classification = config.target_classification
    assert classification.mode == "enrich"
    assert classification.table_contract == "3.7.0"
    assert classification.snapshot_manifest_sha256 == (
        "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716"
    )
    reference = Path(classification.snapshot_manifest)
    assert reference.parts[0] == "configs"
    isolated = tmp_path / reference
    copytree(resolve_repo_relative_path(str(reference)).parent, isolated.parent)
    profile = storage.load_target_runtime_profile(config, dependency_root=tmp_path)
    assert profile.profile_uri == isolated.as_uri()
    assert profile.profile_sha256 == classification.snapshot_manifest_sha256
    assert profile.matching_policy_version == "hgnc-uniprot-reviewed-target-class-v3"
    assert profile.acceptance_sha256 == (
        "438cc2bf299ab81830193e1892bf37c67b603e12c21670ce01bd6fd0a4f26f29"
    )
    assert profile.reference_pins["gold_family_approvals"] == (
        "b172a2ed38ccdb32a5dbaca9c61d16d6694f3ca795fdfccf42f66cdc8b95eac8"
    )
    assert len(profile.snapshot.snapshot.gold_family_approvals) == 324


@pytest.mark.parametrize(
    ("rules_version", "enrich_error"),
    [
        (
            WORKING_SUBCLASS_REVIEW_RULES_VERSION,
            "candidate requires an unadmitted profile",
        ),
        (RF006_RELEASE_RULES_VERSION, "requires executed IUPHAR reference acceptance"),
    ],
)
def test_review_shadow_runs_v37_projection_without_publishing_it(
    tmp_path, rules_version, enrich_error
):
    current = load_pipeline_config("chembl_target")
    source = resolve_repo_relative_path(current.target_classification.snapshot_manifest)
    candidate = tmp_path / "candidate"
    copytree(source.parent, candidate)
    document = json.loads(source.read_bytes())
    document.update(rules_version=rules_version, acceptance=None)
    pinned = candidate / "profile-review-shadow.json"
    payload = json.dumps(document).encode()
    pinned.write_bytes(payload)
    classification = TargetClassificationYamlConfig(
        mode="shadow",
        snapshot_manifest=str(pinned),
        snapshot_manifest_sha256=hashlib.sha256(payload).hexdigest(),
    )
    config = current.model_copy(update={"target_classification": classification})
    config = target_classification_runtime.resolve_target_runtime_config(config)
    settings = Settings(test_mode=True, data_dir=tmp_path / "data", _env_file=None)

    assert config.target_classification.to_domain().contract_version == "3.0.0"
    target_classification_runtime.validate_target_runtime_dependency(config)
    state = target_classification_runtime.build_target_classification_session(
        config, settings
    )
    assert state is not None and state.mode == "shadow"
    classified = state.classifier.classify_record(
        {
            "target_id": "CHEMBL3041",
            "target_type": "SINGLE PROTEIN",
            "taxonomy_id": "9913",
            "target_components": '[{"accession":"P79350","component_id":123}]',
        },
        input_row_id="chembl.target:CHEMBL3041",
        run_id="rf005-profile-shadow",
        run_started_at="2026-12-15T00:00:00+00:00",
    )
    assert "target_working_subclass" in classified.projection
    enrich = classification.model_copy(
        update={"mode": "enrich", "table_contract": "3.7.0"}
    )
    with pytest.raises(ValueError, match=enrich_error):
        storage.load_target_runtime_profile(
            config.model_copy(update={"target_classification": enrich})
        )


def test_release_rejects_receipt_from_a_different_qualification_profile(tmp_path):
    config = load_pipeline_config("chembl_target")
    selected = config.target_classification
    source = resolve_repo_relative_path(selected.snapshot_manifest)
    isolated = tmp_path / "release"
    copytree(source.parent, isolated)
    document = json.loads(source.read_bytes())
    document["rules_version"] = RF006_RELEASE_RULES_VERSION
    profile = isolated / "profile-rf006.json"
    payload = json.dumps(document).encode()
    profile.write_bytes(payload)
    selected = selected.model_copy(
        update={
            "snapshot_manifest": str(profile),
            "snapshot_manifest_sha256": hashlib.sha256(payload).hexdigest(),
        }
    )

    with pytest.raises(ValueError, match="different Gold qualification profile"):
        storage.load_target_runtime_profile(
            config.model_copy(update={"target_classification": selected})
        )


@pytest.mark.parametrize(
    ("filename", "expected_sha", "version"),
    [
        (
            "profile.json",
            "b02152d8cce606caa43915f9039c2275b99a098861e52acf47643a128640dd15",
            "v1",
        ),
        (
            "profile-exchanger-v2.json",
            "27dea7c3e4f56edf2031ae0ce26ea8f432bc3f82cf87fb0ad8afe8071c6d393b",
            "v2",
        ),
    ],
)
def test_historical_admission_keeps_its_own_profile_and_registry(
    filename, expected_sha, version
):
    current = load_pipeline_config("chembl_target")
    historical = current.target_classification.model_copy(
        update={
            "snapshot_manifest": f"configs/reference/iuphar/2026.3.1/{filename}",
            "snapshot_manifest_sha256": expected_sha,
        }
    )
    previous = current.model_copy(update={"target_classification": historical})
    resolved = target_classification_runtime.resolve_target_runtime_config(
        previous, exact_replay=True
    )
    profile = storage.load_target_runtime_profile(resolved, require_new_admission=False)
    assert profile.profile_sha256 == expected_sha
    assert (
        profile.matching_policy_version
        == f"hgnc-uniprot-reviewed-target-class-{version}"
    )
    assert "gold_family_approvals" not in profile.reference_pins
    assert not profile.snapshot.snapshot.gold_family_approvals


@pytest.mark.parametrize("entry", ["direct", "workflow", "composite"])
@pytest.mark.parametrize(
    ("fault", "error", "message"),
    [
        ("off", ValueError, "off requires exact replay"),
        ("missing", FileNotFoundError, "profile.json"),
        ("digest", ValueError, "digest mismatch"),
    ],
)
def test_invalid_target_run_stops_before_outputs(
    tmp_path, monkeypatch, entry, fault, error, message
):
    config = load_pipeline_config("chembl_target")
    profile_path = tmp_path / "profile.json"
    if fault == "off":
        classification = TargetClassificationYamlConfig(mode="off")
    else:
        if fault == "digest":
            profile_path.write_bytes(b"{}")
        classification = config.target_classification.model_copy(
            update={"snapshot_manifest": str(profile_path)}
        )
    config = config.model_copy(update={"target_classification": classification})
    settings = Settings(test_mode=True, data_dir=tmp_path / "data", _env_file=None)

    def load_config(name):
        assert name == "chembl_target"
        return config

    monkeypatch.setattr(storage, "load_pipeline_config", load_config)
    monkeypatch.setattr(
        target_classification_runtime, "load_pipeline_config", load_config
    )
    with pytest.raises(error, match=message):
        if entry == "direct":
            resolved = load_target_aware_pipeline_config(
                "chembl_target", load_config, lambda _: None
            )
            target_classification_runtime.validate_target_runtime_dependency(resolved)
        elif entry == "workflow":
            workflow = WorkflowConfig(
                "target", steps=(WorkflowStepConfig("target", "chembl_target"),)
            )
            storage.preflight_workflow_target_dependencies(
                workflow, {}, settings=settings
            )
        else:
            target_classification_runtime.build_composite_target_classification_stage(
                load_composite_config("target"), settings=settings
            )
    for layer in ("silver", "gold"):
        assert not (tmp_path / "data" / "output" / layer).exists()


_ADMISSION = Path("reference/iuphar/operational-admission.json")
_EX013 = "17348b8e04cb2e6cb1561ed28fc1b7044210bda5c2cac1b11c632a02d631f662"


@pytest.fixture
def rollout(tmp_path, monkeypatch):
    config_root = tmp_path / "configs"
    path = config_root / _ADMISSION
    path.parent.mkdir(parents=True)
    path.write_bytes((config_access.resolve_configs_root() / _ADMISSION).read_bytes())
    monkeypatch.setattr(config_access, "resolve_configs_root", lambda: config_root)
    return path


@pytest.mark.parametrize("entry", ["direct", "workflow", "composite"])
def test_operational_v37_admits_pinned_incumbent(rollout, tmp_path, entry):
    config = load_pipeline_config("chembl_target")
    settings = Settings(test_mode=True, data_dir=tmp_path / "data", _env_file=None)
    if entry == "workflow":
        workflow = WorkflowConfig(
            "target", steps=(WorkflowStepConfig("target", "chembl_target"),)
        )
        assert storage.preflight_workflow_target_dependencies(
            workflow, {}, settings=settings
        )
    elif entry == "composite":
        assert (
            target_classification_runtime.build_composite_target_classification_stage(
                load_composite_config("target"), settings=settings
            )
        )
    else:
        target_classification_runtime.validate_target_runtime_dependency(config)
    assert not (tmp_path / "data" / "output").exists()


def test_v37_qualification_requires_exact_local_pairs_and_profile_receipt(
    rollout, tmp_path
):
    config = load_pipeline_config("chembl_target")
    profile = storage.load_target_runtime_profile(config)
    root = tmp_path / "reports/local/rf006"
    root.mkdir(parents=True)
    standalone = (root / "silver/chembl/target", root / "gold/chembl/target")
    composite = (root / "silver/composite/target", root / "gold/composite/target")
    rollout.unlink()

    with isolated_target_qualification_destinations(
        workspace=tmp_path,
        rehearsal_root=root,
        standalone=standalone,
        composite=composite,
        table_contract="3.7.0",
    ):
        config_access.validate_target_write_admission(config, profile)
        config_access.validate_target_write_admission(
            config,
            profile,
            composite=("composite/target", "composite/target"),
            composite_contract="1.7.0",
        )
        with pytest.raises(ValueError, match="verified IUPHAR profile receipt"):
            config_access.validate_target_write_admission(
                config, replace(profile, acceptance_sha256=None)
            )
        with pytest.raises(ValueError, match="Composite contract differs"):
            config_access.validate_target_write_admission(
                config,
                profile,
                composite=("composite/target", "composite/target"),
                composite_contract="2.0.0",
            )
        assert_target_table_compatibility(
            silver_path=standalone[0],
            gold_path=standalone[1],
            mode="enrich",
            table_contract="3.7.0",
        )
        assert_composite_target_table_compatibility(
            silver_path=composite[0],
            gold_path=composite[1],
            gold_contract_version="1.7.0",
        )
        with pytest.raises(ValueError, match="bound pair"):
            assert_target_table_compatibility(
                silver_path=standalone[0],
                gold_path=composite[1],
                mode="enrich",
                table_contract="3.7.0",
            )
        with pytest.raises(ValueError, match="bound pair"):
            assert_composite_target_table_compatibility(
                silver_path=composite[0],
                gold_path=tmp_path / "outside",
                gold_contract_version="1.7.0",
            )

    with pytest.raises(ValueError, match="cannot read IUPHAR operational admission"):
        config_access.validate_target_write_admission(config, profile)


@pytest.mark.parametrize(
    "field",
    [
        "profile_sha256",
        "acceptance_sha256",
        "snapshot_manifest_sha256",
        "table_contract",
        "authority",
        "destinations",
        "missing",
        "duplicate",
    ],
)
def test_invalid_rollout_stops_standalone_before_writes(rollout, field):
    if field == "missing":
        rollout.unlink()
    elif field == "duplicate":
        original = rollout.read_text(encoding="utf-8")
        rollout.write_text(original.replace("{", '{"authority": "retired",', 1))
    else:
        payload = json.loads(rollout.read_bytes())
        payload[field] = "retired"
        rollout.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="operational admission"):
        target_classification_runtime.validate_target_runtime_dependency(
            load_pipeline_config("chembl_target")
        )


def test_override_config_root_can_withdraw_live_admission(tmp_path, monkeypatch):
    config = load_pipeline_config("chembl_target")
    source_root = config_access.resolve_configs_root()
    custom_root = tmp_path / "configs"
    copytree(
        source_root / "reference/iuphar/2026.3.1",
        custom_root / "reference/iuphar/2026.3.1",
    )
    monkeypatch.setenv("BIOETL_CONFIGS_ROOT", str(custom_root))
    with pytest.raises(ValueError, match="cannot read IUPHAR operational admission"):
        target_classification_runtime.validate_target_runtime_dependency(config)
    (custom_root / _ADMISSION).write_bytes((source_root / _ADMISSION).read_bytes())
    target_classification_runtime.validate_target_runtime_dependency(config)


def test_composite_dry_run_checks_profile_without_write_admission(rollout, tmp_path):
    rollout.unlink()
    settings = Settings(test_mode=True, data_dir=tmp_path / "data", _env_file=None)
    assert target_classification_runtime.build_composite_target_classification_stage(
        load_composite_config("target"), settings=settings, dry_run=True
    )
    assert not (tmp_path / "data" / "output").exists()


def test_composite_scope_is_checked_before_session(rollout, tmp_path):
    config = load_composite_config("target")
    moved = replace(
        config,
        merge=replace(config.merge, output_gold_path="gold/other/target"),
    )
    settings = Settings(test_mode=True, data_dir=tmp_path / "data", _env_file=None)
    with pytest.raises(ValueError, match="operational admission.*writer"):
        target_classification_runtime.build_composite_target_classification_stage(
            moved, settings=settings
        )
    assert not (tmp_path / "data" / "output").exists()


def test_resume_checks_current_authority_only_for_pending_writes(rollout, tmp_path):
    workflow = WorkflowConfig(
        "target", steps=(WorkflowStepConfig("target", "chembl_target"),)
    )
    settings = Settings(test_mode=True, data_dir=tmp_path / "data", _env_file=None)
    launch = storage.preflight_workflow_target_dependencies(
        workflow, {}, settings=settings
    )
    record = json.loads(rollout.read_bytes())
    record.update(authority="EX-014/EX-015", valid_until=None, profile_sha256="f" * 64)
    rollout.write_text(json.dumps(record), encoding="utf-8")
    pending = WorkflowMutationSpec(frozenset({"target"}), resumed=True)
    complete = WorkflowMutationSpec(frozenset(), resumed=True)
    with pytest.raises(ValueError, match="operational admission"):
        storage.preflight_workflow_target_dependencies(
            workflow, launch, pending, settings=settings
        )
    with pytest.raises(ValueError, match="operational admission"):
        token = bind_target_classification_dependency(next(iter(launch.values())))
        try:
            target_classification_runtime.build_composite_target_classification_stage(
                load_composite_config("target"), settings=settings
            )
        finally:
            reset_target_classification_dependency(token)
    assert (
        storage.preflight_workflow_target_dependencies(
            workflow, launch, complete, settings=settings
        )
        == launch
    )
    assert not (tmp_path / "data" / "output").exists()


def test_deferred_ex013_is_qualified_and_not_live(rollout, monkeypatch, tmp_path):
    active = load_pipeline_config("chembl_target")
    config = active.model_copy(
        update={
            "target_classification": active.target_classification.model_copy(
                update={
                    "snapshot_manifest": "configs/reference/iuphar/extended-v1/profile.json",
                    "snapshot_manifest_sha256": _EX013,
                }
            ),
        }
    )
    monkeypatch.setattr(
        target_classification_runtime, "load_pipeline_config", lambda _: config
    )
    profile = storage.load_target_runtime_profile(config)
    assert profile.profile_sha256 == _EX013
    target_classification_runtime.validate_target_runtime_dependency(
        config, exact_replay=True
    )
    with pytest.raises(ValueError, match="operational admission"):
        target_classification_runtime.validate_target_runtime_dependency(config)
    settings = Settings(test_mode=True, data_dir=tmp_path / "data", _env_file=None)
    with pytest.raises(ValueError, match="operational admission"):
        target_classification_runtime.build_composite_target_classification_stage(
            load_composite_config("target"), settings=settings
        )
    token = bind_target_classification_dependency(
        {"replay_mode": "historical", "target_config": config.model_dump(mode="json")}
    )
    try:
        assert (
            target_classification_runtime.build_composite_target_classification_stage(
                load_composite_config("target"), settings=settings
            )
        )
    finally:
        reset_target_classification_dependency(token)
    assert not (tmp_path / "data" / "output").exists()

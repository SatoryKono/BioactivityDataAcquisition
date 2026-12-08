"""Admission of the shipped IUPHAR profile at the three target writer entry points."""

from __future__ import annotations

from pathlib import Path
from shutil import copytree

import pytest

from bioetl.composition.bootstrap.assembly import storage, target_classification_runtime
from bioetl.composition.bootstrap.assembly.target_classification_identity import (
    load_target_aware_pipeline_config,
)
from bioetl.composition.runtime_builders.config_access import load_pipeline_config
from bioetl.domain.workflow import WorkflowConfig, WorkflowStepConfig
from bioetl.infrastructure.config.config_root import resolve_repo_relative_path
from bioetl.infrastructure.config.settings_api import Settings
from bioetl.infrastructure.config.composite_config_api import load_composite_config
from bioetl.infrastructure.schemas.target_classification_config import (
    TargetClassificationYamlConfig,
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

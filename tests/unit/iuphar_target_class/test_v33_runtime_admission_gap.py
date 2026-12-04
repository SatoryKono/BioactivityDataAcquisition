"""Fail-closed V33 admission cycle: no fabricated pipeline occurrence."""

import pytest

from bioetl.composition.bootstrap.assembly.target_classification_runtime import (
    select_target_classification_versions,
)
from bioetl.composition.runtime_builders.config_access import load_pipeline_config
from bioetl.infrastructure.adapters.iuphar import load_profile
from bioetl.infrastructure.schemas.target_classification_config import (
    TargetClassificationYamlConfig,
)
from tests.helpers.iuphar_snapshot import write_fixture_json
from tests.unit.iuphar_target_class.test_v33_producer_loader import (
    _synthetic_shadow_profile,
)

pytestmark = pytest.mark.unit


def test_v33_cannot_run_real_pipeline_without_first_passing_admission(tmp_path):
    root, document = _synthetic_shadow_profile(tmp_path / "profile")
    path = root / "shadow.json"
    digest = write_fixture_json(path, document)
    profile = load_profile(path, digest, require_acceptance=False)
    pins = {"snapshot_manifest": str(path), "snapshot_manifest_sha256": digest}

    with pytest.raises(ValueError, match="off/shadow.*3.0.0"):
        TargetClassificationYamlConfig(mode="shadow", table_contract="3.3.0", **pins)

    shadow = TargetClassificationYamlConfig(mode="shadow", **pins)
    assert shadow.to_domain().contract_version == "3.0.0"
    config = load_pipeline_config("chembl_target").model_copy(
        update={"target_classification": shadow}
    )
    with pytest.raises(ValueError, match="extended reference requires.*V33"):
        select_target_classification_versions(config, profile)

    # Enrich supports the physical contract but cannot load the shadow profile
    # without an executed receipt. We do not manufacture one to break the cycle.
    enrich = TargetClassificationYamlConfig(
        mode="enrich", table_contract="3.3.0", **pins
    )
    assert enrich.to_domain().contract_version == "3.3.0"
    with pytest.raises(ValueError, match="requires executed.*acceptance"):
        load_profile(path, digest, require_acceptance=True)

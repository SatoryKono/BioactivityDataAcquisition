"""Structural checks do not constitute extended scientific acceptance."""

from __future__ import annotations

import json

import pytest

from bioetl.infrastructure.adapters.iuphar import load_profile
from bioetl.infrastructure.adapters.iuphar._manifest import sha256
from bioetl.infrastructure.adapters.iuphar.snapshot_candidate_loader import (
    inspect_extended_final,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_payload import (
    compile_extended_snapshot_bundle,
    publish_extended_snapshot_bundle,
)
from iuphar_target_class.stage0.io import canonical_json_bytes
from tests.unit.infrastructure.adapters.iuphar.test_extended_snapshot_candidate import (
    candidate_inputs as candidate_inputs,
)

pytestmark = pytest.mark.unit


def test_extended_final_structural_boundary_is_not_admission(
    candidate_inputs, tmp_path
):
    evidence, kwargs = candidate_inputs
    bundle = compile_extended_snapshot_bundle(evidence, **kwargs)
    publish_extended_snapshot_bundle(bundle, tmp_path / "candidate")
    receipt = canonical_json_bytes(
        {
            "artifact": "bioetl_iuphar_extended_qualification_boundary",
            "schema_version": 1,
            "candidate_sha256": bundle.profile_sha256,
            "snapshot_sha256": bundle.snapshot_sha256,
            "policy_sha256": sha256(bundle.files["admission-policy.json"]),
        }
    )
    (tmp_path / "receipt.json").write_bytes(receipt)
    final = {
        "artifact": "bioetl_iuphar_extended_final_boundary",
        "schema_version": 1,
        "candidate": {
            "path": "candidate/profile.json",
            "sha256": bundle.profile_sha256,
        },
        "receipt": {"path": "receipt.json", "sha256": sha256(receipt)},
    }
    final_bytes = canonical_json_bytes(final)
    path = tmp_path / "final.json"
    path.write_bytes(final_bytes)
    result = inspect_extended_final(path, sha256(final_bytes))
    assert result.snapshot_sha256 == bundle.snapshot_sha256
    with pytest.raises(ValueError):
        load_profile(path, sha256(final_bytes))

    changed = json.loads(receipt)
    changed["snapshot_sha256"] = "a" * 64
    changed_bytes = canonical_json_bytes(changed)
    (tmp_path / "receipt.json").write_bytes(changed_bytes)
    final["receipt"]["sha256"] = sha256(changed_bytes)
    final_bytes = canonical_json_bytes(final)
    path.write_bytes(final_bytes)
    with pytest.raises(ValueError, match="identity mismatch"):
        inspect_extended_final(path, sha256(final_bytes))

"""Contract tests for the portable V37 research profile and its local evidence."""

from __future__ import annotations

import json
import shutil
from hashlib import sha256
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar import load_profile
from bioetl.infrastructure.adapters.iuphar.adapter import (
    IupharTargetClassificationAdapter,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_payload import build_snapshot_bundle
from iuphar_target_class.identifier_roles import GOLD_FAMILY_POLICY_VERSION

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[5] / "configs/reference/iuphar"
_SOURCES = _ROOT / "2026.3.1/sources"
_CANDIDATE = _ROOT / "v37-offline"
_APPROVALS = "gold-family-approvals-v3.1.json"
_PROFILE = "2d8c773179eba5db2d44f7c88056a4c599bfa7ea92ca2e0ebbef550434b94e58"


def test_rebuild_offline_profile_from_tracked_sources(tmp_path: Path) -> None:
    sink = tmp_path / "bundle"
    bundle = build_snapshot_bundle(
        acquisition=_SOURCES / "acquisition/acquisition.json",
        acquisition_sha256="bae61522358800cd2e090524fc2d5517fadcf9784418373cb736b479003b1d02",
        coverage=_SOURCES / "coverage/coverage.json",
        coverage_sha256="b5b06e9679bf776dc3ae222ffa57df8661d11f31ab8baaf4c51e671f0a95fc6e",
        output_dir=sink,
        matching_policy_version=GOLD_FAMILY_POLICY_VERSION,
        reviewed_inputs=_CANDIDATE / "reviewed-inputs.json",
        reviewed_inputs_sha256="5bfb31189afaaa500927c179951f103fb2ac5492594135e0ec986376b661a756",
        supplemental_csv_dir=_SOURCES / "reviewed",
        gold_family_approvals=_CANDIDATE / _APPROVALS,
        gold_family_approvals_sha256="516f38b34f1817cc513a90ffa87f60cc2f2d15fbcac4e712cb638723bfa836ce",
    )
    path = sink / "profile-offline.json"
    shutil.copyfile(_CANDIDATE / "profile-offline.template.json", path)
    assert bundle.snapshot_sha256 == json.loads(path.read_bytes())["snapshot"]["sha256"]
    profile = load_profile(path, _PROFILE, require_acceptance=False)
    assert profile.acceptance_sha256 is None
    adapter = IupharTargetClassificationAdapter(profile, table_contract="3.7.0")
    assert adapter.profile_sha256 == _PROFILE
    with pytest.raises(
        ValueError, match="requires executed IUPHAR reference acceptance"
    ):
        load_profile(path, _PROFILE, require_acceptance=True)


def test_every_extension_reference_resolves_to_one_matching_decision() -> None:
    raw = (_CANDIDATE / "evidence.json").read_bytes()
    prefix = f"evidence.json@sha256:{sha256(raw).hexdigest()}#"
    decisions = json.loads(raw)
    evidence = {prefix + item["evidence_id"]: item for item in decisions}
    assert len(evidence) == len(decisions) == 644
    assert len({item["target_id"] for item in decisions}) == len(evidence)
    for item in decisions:
        assert item["verdict"] == "CONFIRMED"
        assert item["reviewer"] == "AI review"
        assert item["scope"] == "AI review / offline qualification only"
        assert item["source"] and item["reason"] and item["limitation"]

    registry = json.loads((_CANDIDATE / _APPROVALS).read_bytes())["approved"]
    original = json.loads((_ROOT / "2026.3.1" / _APPROVALS).read_bytes())["approved"]
    assert all(item in registry for item in original)
    for row in registry:
        if row in original:
            continue
        item = evidence.pop(row["reference"])
        for field in ("target_id", "accession", "component_id", "taxon"):
            assert row[field] == item[field]
        assert row["rule_id"] == item["rule"]
        assert row["input_sha256"] == item["prior_review"]["input_sha256"]
        assert row["proposed_class"] == item["approved_class"]
    assert len(evidence) == 628

    reviewed = json.loads((_CANDIDATE / "reviewed-inputs.json").read_bytes())
    for row in reviewed["local_classes"]:
        if not row["review_reference"].startswith("evidence.json@"):
            continue
        item = evidence.pop(row["review_reference"])
        assert row["target_chembl_id"] == item["target_id"]
        assert row["primary_uniprot"] == item["accession"]
        assert row["taxon"] == item["taxon"]
        assert row["effective_class"] == item["approved_class"]
    assert not evidence

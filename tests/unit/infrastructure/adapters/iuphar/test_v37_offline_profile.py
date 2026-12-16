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
    TargetClassificationInput,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_payload import build_snapshot_bundle
from iuphar_target_class.identifier_roles import GOLD_FAMILY_POLICY_VERSION

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[5] / "configs/reference/iuphar"
_SOURCES = _ROOT / "2026.3.1/sources"
_CANDIDATE = _ROOT / "v37-offline"
_APPROVALS = "gold-family-approvals-v3.1.json"
_PROFILE = "2d8c773179eba5db2d44f7c88056a4c599bfa7ea92ca2e0ebbef550434b94e58"

_EXTENSION = _ROOT / "v37-offline-005"
_EXTENSION_PROFILE = "4357fa9313cfe8cf43496d1f07babb53e8fe43021404833cd6ef58e46ecfb477"


@pytest.mark.parametrize(
    ("folder", "digest", "profile_digest"),
    [
        (
            _CANDIDATE,
            "5bfb31189afaaa500927c179951f103fb2ac5492594135e0ec986376b661a756",
            _PROFILE,
        ),
        (
            _EXTENSION,
            "991552b6d753127a50e5a8d9283b110d8b03a62b617a9af4a5353fd96e1b52b2",
            _EXTENSION_PROFILE,
        ),
    ],
)
def test_rebuild_offline_profile_from_tracked_sources(
    tmp_path: Path, folder: Path, digest: str, profile_digest: str
) -> None:
    sink = tmp_path / "bundle"
    bundle = build_snapshot_bundle(
        acquisition=_SOURCES / "acquisition/acquisition.json",
        acquisition_sha256="bae61522358800cd2e090524fc2d5517fadcf9784418373cb736b479003b1d02",
        coverage=_SOURCES / "coverage/coverage.json",
        coverage_sha256="b5b06e9679bf776dc3ae222ffa57df8661d11f31ab8baaf4c51e671f0a95fc6e",
        output_dir=sink,
        matching_policy_version=GOLD_FAMILY_POLICY_VERSION,
        reviewed_inputs=folder / "reviewed-inputs.json",
        reviewed_inputs_sha256=digest,
        supplemental_csv_dir=_SOURCES / "reviewed",
        gold_family_approvals=_CANDIDATE / _APPROVALS,
        gold_family_approvals_sha256="516f38b34f1817cc513a90ffa87f60cc2f2d15fbcac4e712cb638723bfa836ce",
    )
    path = sink / "profile-offline.json"
    shutil.copyfile(folder / "profile-offline.template.json", path)
    assert bundle.snapshot_sha256 == json.loads(path.read_bytes())["snapshot"]["sha256"]
    profile = load_profile(path, profile_digest, require_acceptance=False)
    assert profile.acceptance_sha256 is None
    adapter = IupharTargetClassificationAdapter(profile, table_contract="3.7.0")
    assert adapter.profile_sha256 == profile_digest
    if folder == _EXTENSION:
        _check_extension_identity(adapter)
    with pytest.raises(
        ValueError, match="requires executed IUPHAR reference acceptance"
    ):
        load_profile(path, profile_digest, require_acceptance=True)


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


def test_offline_extension_keeps_inherited_anchors_and_provider_fields() -> None:
    def registry(folder: Path) -> dict[str, dict[str, str]]:
        data = json.loads((folder / "reviewed-inputs.json").read_bytes())
        entries = data.pop("local_classes")
        baseline = json.loads((_CANDIDATE / "reviewed-inputs.json").read_bytes())
        baseline.pop("local_classes")
        assert data == baseline
        by_target = {x["target_chembl_id"]: x for x in entries}
        assert len(by_target) == len(entries)
        return by_target

    before = registry(_CANDIDATE)
    after = registry(_EXTENSION)
    raw = (_EXTENSION / "evidence-005.json").read_bytes()
    prefix = f"evidence-005.json@sha256:{sha256(raw).hexdigest()}#"
    decisions = json.loads(raw)
    additions = {v["target_id"] for v in decisions}
    assert len(additions) == len(decisions) == 41
    assert set(after) == set(before) | additions
    # Both prior nuclear receptor proposals were rejected by the V37 policy.
    assert additions.intersection(before) == {"CHEMBL3308996", "CHEMBL5069362"}
    for key, entry in before.items():
        if key in additions:
            assert entry["effective_class"] == "Receptor.Nuclear receptor"
            assert after[key]["effective_class"] == "Other Protein Target"
            assert entry["primary_uniprot"] == after[key]["primary_uniprot"]
            assert entry["taxon"] == after[key]["taxon"]
        else:
            assert after[key] == entry
    for item in decisions:
        key = item["target_id"]
        assert item["verdict"] == item["independent_review"] == "CONFIRMED"
        assert item["scope"] == "AI review / offline qualification only"
        assert item["reviewer"] == "AI review"
        assert item["reason"] and item["limitation"] and item["evidence"]
        assert item["source"] in item["sources"]
        assert item["approved_class"] in {"Enzyme", "Other Protein Target"}
        assert item["evidence_id"] == f"V37-005-{key}-v1"
        assert after[key] == {
            "target_chembl_id": key,
            "taxon": item["taxon"],
            "primary_uniprot": item["accession"],
            "effective_class": item["approved_class"],
            "origin": "ortholog" if key == "CHEMBL3600278" else "manual_review",
            "review_reference": prefix + item["evidence_id"],
        }
    assert after["CHEMBL3600278"]["primary_uniprot"] == "P56950"
    assert after["CHEMBL3600278"]["taxon"] == "9615"
    assert after["CHEMBL3600278"]["effective_class"] == "Enzyme"
    # The ovine COX2 ligand change precludes a family-wide COX2 assignment.
    assert additions.isdisjoint({"CHEMBL1250404", "CHEMBL6066916"})


def _check_extension_identity(adapter: IupharTargetClassificationAdapter) -> None:
    decisions = json.loads((_EXTENSION / "evidence-005.json").read_bytes())
    for item in decisions:
        key = item["target_id"]
        accession = item["accession"]
        record = {
            "target_id": key,
            "target_type": "SINGLE PROTEIN",
            "taxonomy_id": int(item["taxon"]),
            "organism": item["organism"],
            "pref_name": item["pref_name"],
            "component_accessions": json.dumps([accession]),
        }
        variants = [
            {},
            {"target_id": "CHEMBL9999999999"},
            {"taxonomy_id": 99999999},
            {"component_accessions": None},
            {"component_accessions": json.dumps([accession + "-42"])},
            {"component_accessions": json.dumps([accession, "Q99999"])},
        ]
        batch = tuple(
            TargetClassificationInput(f"target:{key}:{i}", {**record, **overrides})
            for i, overrides in enumerate(variants)
        )
        result = adapter.classify_batch(
            batch, run_id="reviewed-identity", run_started_at="2026-12-17T00:00:00Z"
        )
        exact, *controls = result.results
        assert len(controls) == len(variants) - 1
        assert exact.projection["effective_class"] == item["approved_class"]
        assert exact.projection["effective_source"] == "local_rule"
        assert exact.projection["iuphar_class"] is None
        marker = item["evidence_id"].encode()
        assert any(marker in entry.payload for entry in exact.artifacts)
        for control in controls:
            assert all(marker not in entry.payload for entry in control.artifacts)

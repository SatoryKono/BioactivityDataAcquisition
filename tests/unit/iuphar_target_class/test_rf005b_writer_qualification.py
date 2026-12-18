"""RF-005b writer qualification passport (#14537).

Locks the NO-GO self-check: RF-008 stays bounded, qualify attempts failed
without Bronze, and both writers reject the offline-005 candidate pins.
"""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar import load_profile
from bioetl.infrastructure.adapters.iuphar.snapshot_payload import build_snapshot_bundle
from iuphar_target_class.identifier_roles import GOLD_FAMILY_POLICY_VERSION

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = ROOT / "reports" / "evidence" / "target-gold-v13"
PASSPORT = EVIDENCE / "rf005b-qualification.json"
QUAL = EVIDENCE / "qualification.json"
CONTROL = EVIDENCE / "rf005a-control-set.json"
ADMISSION = ROOT / "configs" / "reference" / "iuphar" / "operational-admission.json"
EXT = ROOT / "configs" / "reference" / "iuphar" / "v37-offline-005"
BASE = ROOT / "configs" / "reference" / "iuphar" / "v37-offline"
SOURCES = ROOT / "configs" / "reference" / "iuphar" / "2026.3.1" / "sources"

CANDIDATE_PROFILE = (
    "4357fa9313cfe8cf43496d1f07babb53e8fe43021404833cd6ef58e46ecfb477"
)
CANDIDATE_SNAPSHOT = (
    "a476ffffe35a670c311471b3cb132bb241f3f946d9273031d38409ad6e3c43e5"
)
BASELINE_KEYS = (
    "e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf"
)


def _load(path: Path) -> dict[str, object]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


def test_passport_records_no_go_and_named_mandatory_failures() -> None:
    passport = _load(PASSPORT)
    assert passport["artifact"] == "rf005b_chembl_composite_writer_qualification"
    assert passport["issue"] == 14537
    assert passport["production_decision"] == "NO_GO"
    assert passport["production_writes"] == 0
    assert passport["live_cutover"] == "NOT_RUN"
    assert passport["baseline"]["sorted_target_id_lf_sha256"] == BASELINE_KEYS
    assert passport["baseline"]["denominator"] == 9142
    failures = passport["mandatory_step_failures"]
    assert isinstance(failures, list)
    assert failures == [
        "rf008_independent_reevaluation:FAIL_FOR_NEW_DECISIONS",
        "qualify_target_subclasses_workflow:FAIL",
        "qualify_target_subclasses_composite:FAIL",
        "full_isolated_chembl_target_runs:FAIL",
        "writer_admission_chembl_target:REJECT",
        "writer_admission_composite_target:REJECT",
    ]
    self_check = passport["self_check_passport_p312"]
    assert isinstance(self_check, dict)
    named = self_check["named_results"]
    assert isinstance(named, dict)
    assert named["production_decision"] == "NO_GO"
    assert named["chembl_writer_admission"] == "REJECT"
    assert named["composite_writer_admission"] == "REJECT"


def test_rf008_pass_does_not_extend_to_extension_or_new_decisions() -> None:
    passport = _load(PASSPORT)
    control = _load(CONTROL)
    qual = _load(QUAL)
    rf008 = passport["checks"]["rf008_independent_reevaluation"]
    assert isinstance(rf008, dict)
    assert rf008["result"] == "FAIL_FOR_NEW_DECISIONS"
    assert rf008["status"] == "BOUNDED_ONLY"
    assert rf008["extension_intersection_with_rf008"] == 0
    assert control["controls"]["extension_intersection_with_rf008"] == 0
    prior = qual["qualification"]["rf008"]
    assert isinstance(prior, dict)
    assert prior["status"] == "PASS"
    assert prior["biological_accuracy_accepted"] is False
    assert prior["independent_references"] == 22
    assert prior["separate_user_class_controls"] == 90


def test_qualify_attempts_failed_without_bronze_and_omit_limit_for_v37() -> None:
    passport = _load(PASSPORT)
    workflow = passport["checks"]["qualify_target_subclasses_workflow"]
    composite = passport["checks"]["qualify_target_subclasses_composite"]
    assert isinstance(workflow, dict)
    assert isinstance(composite, dict)
    assert workflow["status"] == "FAIL"
    assert composite["status"] == "FAIL"
    assert workflow["limit"] is None
    assert composite["limit"] is None
    assert workflow["exit_code"] == 82
    assert composite["exit_code"] == 82
    assert "persisted batch file" in str(workflow["error"])
    assert "persisted batch file" in str(composite["error"])
    assert workflow["rollback"] == "N/A_NO_WRITES"
    assert composite["rollback"] == "N/A_NO_WRITES"


def test_candidate_profile_rebuild_rejects_operational_admission(
    tmp_path: Path,
) -> None:
    admission = _load(ADMISSION)
    sink = tmp_path / "bundle"
    bundle = build_snapshot_bundle(
        acquisition=SOURCES / "acquisition/acquisition.json",
        acquisition_sha256=(
            "bae61522358800cd2e090524fc2d5517fadcf9784418373cb736b479003b1d02"
        ),
        coverage=SOURCES / "coverage/coverage.json",
        coverage_sha256=(
            "b5b06e9679bf776dc3ae222ffa57df8661d11f31ab8baaf4c51e671f0a95fc6e"
        ),
        output_dir=sink,
        matching_policy_version=GOLD_FAMILY_POLICY_VERSION,
        reviewed_inputs=EXT / "reviewed-inputs.json",
        reviewed_inputs_sha256=(
            "991552b6d753127a50e5a8d9283b110d8b03a62b617a9af4a5353fd96e1b52b2"
        ),
        supplemental_csv_dir=SOURCES / "reviewed",
        gold_family_approvals=BASE / "gold-family-approvals-v3.1.json",
        gold_family_approvals_sha256=(
            "516f38b34f1817cc513a90ffa87f60cc2f2d15fbcac4e712cb638723bfa836ce"
        ),
    )
    assert bundle.snapshot_sha256 == CANDIDATE_SNAPSHOT
    profile_path = sink / "profile-offline.json"
    profile_path.write_bytes(
        (EXT / "profile-offline.template.json").read_bytes()
    )
    assert sha256(profile_path.read_bytes()).hexdigest() == CANDIDATE_PROFILE
    profile = load_profile(
        profile_path, CANDIDATE_PROFILE, require_acceptance=False
    )
    assert profile.profile_sha256 == CANDIDATE_PROFILE
    assert profile.acceptance_sha256 is None
    assert profile.snapshot.snapshot_manifest_sha256 == CANDIDATE_SNAPSHOT
    assert profile.profile_sha256 != admission["profile_sha256"]
    assert profile.acceptance_sha256 != admission["acceptance_sha256"]
    assert (
        profile.snapshot.snapshot_manifest_sha256
        != admission["snapshot_manifest_sha256"]
    )
    with pytest.raises(
        ValueError, match="requires executed IUPHAR reference acceptance"
    ):
        load_profile(profile_path, CANDIDATE_PROFILE, require_acceptance=True)


def test_passport_input_hashes_match_tracked_bytes() -> None:
    passport = _load(PASSPORT)
    pinned = passport["inputs_sha256"]
    assert isinstance(pinned, dict)
    mapping = {
        "qualification.json": QUAL,
        "rf005a-control-set.json": CONTROL,
        "rf005a-independent.json": EVIDENCE / "rf005a-independent.json",
        "rf004c-regression.json": EVIDENCE / "rf004c-regression.json",
        "operational-admission.json": ADMISSION,
        "v37-offline-005/profile-offline.template.json": (
            EXT / "profile-offline.template.json"
        ),
    }
    for name, path in mapping.items():
        assert sha256(path.read_bytes()).hexdigest() == pinned[name]

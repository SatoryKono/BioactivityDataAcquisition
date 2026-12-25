"""RF-109 L2D research assembly, historical replay and named refusals."""

from __future__ import annotations

import csv
import json
import shutil
from hashlib import sha256
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_effective_subclass_scope import L2C_PROFILE
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    load_profile,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_payload import build_snapshot_bundle
from iuphar_target_class.identifier_roles import GOLD_FAMILY_POLICY_VERSION
from iuphar_target_class.l2d_candidate import (
    EVIDENCE,
    L2D_PROFILE,
    TEMPLATE,
    activation_for,
    assemble,
    confined_path,
    fixture_transition,
    read_pinned,
    recheck_14803_blobs,
    refuse_catalog_correction,
    refuse_hash_swap,
    refuse_l2d_operation,
)
from tests.unit.infrastructure.adapters.iuphar import test_v37_l2a, test_v37_l2b

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).resolve().parents[3]
_OUT = _ROOT / EVIDENCE
_WHEN = "2026-12-21T00:00:00Z"
_HYDROLASE = "CHEMBL4105913"
_HISTORIC = {
    "CHEMBL1250349": '["Basic helix-loop-helix (BHLH) TFs"]',
    "CHEMBL2311237": '["High Mobility Group (HMG) proteins"]',
    "CHEMBL4105913": '["Hydrolase"]',
    "CHEMBL4630804": '["Ataxin proteins"]',
    "CHEMBL4680035": (
        '["TEAD (transcriptional enhanced associate domain) transcription factors"]'
    ),
    "CHEMBL5045": '["STAT transcription factors"]',
}


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


@pytest.fixture(scope="module")
def bundle(tmp_path_factory: pytest.TempPathFactory) -> Path:
    config = _ROOT / "configs/reference/iuphar"
    sources = config / "2026.3.1/sources"
    base = config / "v37-offline-005"
    sink = tmp_path_factory.mktemp("l2d") / "bundle"
    build_snapshot_bundle(
        acquisition=sources / "acquisition/acquisition.json",
        acquisition_sha256="bae61522358800cd2e090524fc2d5517fadcf9784418373cb736b479003b1d02",
        coverage=sources / "coverage/coverage.json",
        coverage_sha256="b5b06e9679bf776dc3ae222ffa57df8661d11f31ab8baaf4c51e671f0a95fc6e",
        output_dir=sink,
        matching_policy_version=GOLD_FAMILY_POLICY_VERSION,
        reviewed_inputs=base / "reviewed-inputs.json",
        reviewed_inputs_sha256="991552b6d753127a50e5a8d9283b110d8b03a62b617a9af4a5353fd96e1b52b2",
        supplemental_csv_dir=sources / "reviewed",
        gold_family_approvals=config / "v37-offline/gold-family-approvals-v3.1.json",
        gold_family_approvals_sha256="516f38b34f1817cc513a90ffa87f60cc2f2d15fbcac4e712cb638723bfa836ce",
    )
    for src in (base / "evidence-005.json", config / "v37-offline/evidence.json"):
        shutil.copyfile(src, sink / src.name)
    shutil.copyfile(
        config / "v37-offline-l2c/profile-offline.template.json", sink / "l2c.json"
    )
    shutil.copyfile(_ROOT / TEMPLATE, sink / "l2d.json")
    return sink


def test_two_clean_builds_match_committed_evidence() -> None:
    first = assemble(_ROOT, reverse=False)
    second = assemble(_ROOT, reverse=True)
    assert first == second
    for name, payload in first.items():
        assert (_OUT / name).read_bytes() == payload
    summary = json.loads(first["summary.json"])
    rows = _rows(_OUT / "decisions.csv")
    assert len(rows) == len({row["target_id"] for row in rows}) == 979
    assert summary["accepted"] == 0
    assert summary["counts"]["denied"] == 979
    assert summary["hashes"]["research_profile"] == L2D_PROFILE
    assert summary["hashes"]["release_with_receipt"] is None
    assert summary["production_admitted"] == summary["writes"] == 0
    assert all(row["l2d_admission"] == "DENIED" for row in rows)
    assert all(row["activation"] == "EXCLUDED" for row in rows)
    named = {row["target_id"] for row in rows}
    assert named == {
        case["target_id"]
        for case in json.loads(
            (_ROOT / "reports/evidence/14803/input-manifest.json").read_bytes()
        )["cases"]
    }
    remainder = {item["case"] for item in summary["remainder"]}
    assert remainder == {
        "RELEASE_HASH",
        "CORRECT_RECEIPT_LOAD",
        "PHYSICAL_GOLD_V13_REREAD",
        "INDEPENDENT_STATUS_RECOUNT",
        "OPEN_14617",
        "OPEN_14618",
        "OPEN_14635",
    }
    recheck = {row["path"]: row for row in summary["input_recheck"]}
    assert len(recheck) == 21
    assert (
        recheck["docs/05-operations/runbooks/iuphar-target-classification.md"]["reason"]
        == "RECHECKED_RUNBOOK_APPEND"
    )
    assert (
        recheck["src/bioetl/infrastructure/adapters/iuphar/snapshot_models.py"][
            "reason"
        ]
        == "RECHECKED_L2D_CANDIDATE_REGISTRATION"
    )
    assert recheck["configs/composites/target.yaml"]["status"] == "REPINNED"
    assert (
        recheck["configs/composites/target.yaml"]["reason"]
        == "RECHECKED_PROTEIN_CLASS_HIERARCHY"
    )
    assert sum(row["status"] == "MATCH" for row in recheck.values()) == 18
    assert summary["versions"]["gold"]["version"] == 13
    assert summary["versions"]["chembl"] == 37


def test_historical_six_have_l2c_labels_and_new_l2d_decisions() -> None:
    rows = {row["target_id"]: row for row in _rows(_OUT / "decisions.csv")}
    for key, label in _HISTORIC.items():
        assert rows[key]["historical_l2c"] == label
        assert rows[key]["packet"] == "historic"
        assert rows[key]["l2d_admission"] == "DENIED"
    assert rows["CHEMBL4105913"]["reason"] == "RF102_PARENT_HOLD"
    assert rows["CHEMBL4680035"]["reason"] == "NO_L2D_REAUTHORIZATION"
    assert rows["CHEMBL6067237"]["reason"] == "RF107_FORM_MISMATCH"
    assert rows["CHEMBL6067237"]["activation"] == "EXCLUDED"


def test_l2c_replay_and_l2d_do_not_transfer_historical_labels(bundle: Path) -> None:
    l2c = IupharTargetClassificationAdapter(
        load_profile(bundle / "l2c.json", L2C_PROFILE, require_acceptance=False),
        table_contract="3.7.0",
    )
    l2d = IupharTargetClassificationAdapter(
        load_profile(bundle / "l2d.json", L2D_PROFILE, require_acceptance=False),
        table_contract="3.7.0",
    )
    observed = {}
    for key in _HISTORIC:
        item = (
            test_v37_l2a._input() if key == _HYDROLASE else test_v37_l2b._input(key)[0]
        )
        historical = l2c.classify_record(
            item, input_row_id=key, run_id="l2c", run_started_at=_WHEN
        )
        candidate = l2d.classify_record(
            item, input_row_id=key, run_id="l2d", run_started_at=_WHEN
        )
        observed[key] = historical.projection["effective_subclasses"]
        assert historical.projection["effective_subclasses"] == _HISTORIC[key]
        assert candidate.projection["effective_subclasses"] != _HISTORIC[key]
        assert candidate.projection["target_class_profile_sha256"] == L2D_PROFILE
    assert observed == _HISTORIC


def test_unadmitted_l2d_refuses_acceptance_and_v4(bundle: Path) -> None:
    path = bundle / "l2d.json"
    with pytest.raises(ValueError, match="unadmitted profile"):
        load_profile(path, L2D_PROFILE, require_acceptance=True)
    profile = load_profile(path, L2D_PROFILE, require_acceptance=False)
    assert profile.acceptance_sha256 is None
    with pytest.raises(ValueError, match="unadmitted V37"):
        IupharTargetClassificationAdapter(profile, table_contract="4.0.0")


@pytest.mark.parametrize("operation", ["CORRECT_PARENT", "CORRECT_SUBCLASS"])
def test_l2d_refuses_correction_operations(operation: str) -> None:
    assert refuse_l2d_operation(operation) is None


def test_changed_pinned_input_requires_a_new_check(tmp_path: Path) -> None:
    relative = "reports/evidence/14803/protocol.md"
    expected = sha256((_ROOT / relative).read_bytes()).hexdigest()
    target = tmp_path / relative
    target.parent.mkdir(parents=True)
    target.write_bytes((_ROOT / relative).read_bytes() + b"\n")
    with pytest.raises(ValueError, match="checksum mismatch"):
        read_pinned(tmp_path, relative, expected)


def test_historical_runbook_requires_the_archived_input(tmp_path: Path) -> None:
    logical = "docs/05-operations/runbooks/iuphar-target-classification.md"
    archived = "reports/evidence/14804/inputs/runbook-rf109-rechecked.txt"
    expected = json.loads((_OUT / "summary.json").read_bytes())["inputs"][logical]
    accepted = (_ROOT / archived).read_bytes()
    live = tmp_path / logical
    live.parent.mkdir(parents=True)
    live.write_bytes(b"Current guidance has changed.")
    snapshot = tmp_path / archived
    snapshot.parent.mkdir(parents=True)
    snapshot.write_bytes(accepted)

    assert read_pinned(tmp_path, logical, expected) == accepted
    refuse_hash_swap(tmp_path, logical, expected)

    modified = accepted + b"\n"
    snapshot.write_bytes(modified)
    with pytest.raises(ValueError, match="checksum mismatch"):
        read_pinned(tmp_path, logical, expected)
    with pytest.raises(ValueError, match="hash substitution"):
        refuse_hash_swap(tmp_path, logical, sha256(modified).hexdigest())

    snapshot.unlink()
    live.write_bytes(accepted)
    with pytest.raises(FileNotFoundError):
        read_pinned(tmp_path, logical, expected)


def test_14803_blob_recheck_names_both_accounted_repins() -> None:
    rows = {row["path"]: row for row in recheck_14803_blobs(_ROOT)}
    assert len(rows) == 21
    assert (
        rows["docs/05-operations/runbooks/iuphar-target-classification.md"]["status"]
        == "REPINNED"
    )
    assert (
        rows["src/bioetl/infrastructure/adapters/iuphar/snapshot_models.py"]["status"]
        == "REPINNED"
    )
    assert rows["configs/composites/target.yaml"]["status"] == "REPINNED"
    assert (
        rows["configs/composites/target.yaml"]["reason"]
        == "RECHECKED_PROTEIN_CLASS_HIERARCHY"
    )
    assert all(
        row["status"] == "MATCH"
        for path, row in rows.items()
        if path
        not in {
            "docs/05-operations/runbooks/iuphar-target-classification.md",
            "src/bioetl/infrastructure/adapters/iuphar/snapshot_models.py",
            "configs/composites/target.yaml",
        }
    )


def test_hash_swap_path_escape_and_catalog_correction_are_refused(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError, match="hash substitution"):
        refuse_hash_swap(_ROOT, str(TEMPLATE), "0" * 64)
    with pytest.raises(ValueError, match="escapes"):
        confined_path(_ROOT, "../outside.json", inside=Path("configs"))
    with pytest.raises(ValueError, match="catalog"):
        refuse_catalog_correction(_ROOT, "f" * 64)
    escaped = tmp_path / "profile.json"
    escaped.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="escapes"):
        confined_path(tmp_path, str(escaped), inside=Path("configs"))


def test_hold_fixture_changes_hash_and_keeps_history() -> None:
    held = fixture_transition("HOLD")
    released = fixture_transition("SUPPORTED")
    assert held["l2d_admission"] == released["l2d_admission"] == "DENIED"
    assert held["activation"] == released["activation"] == "EXCLUDED"
    assert held["sha256"] != released["sha256"]
    assert sha256((_ROOT / TEMPLATE).read_bytes()).hexdigest() == L2D_PROFILE
    assert (
        sha256(
            (
                _ROOT / "configs/reference/iuphar/v37-offline-l2c/"
                "profile-offline.template.json"
            ).read_bytes()
        ).hexdigest()
        == L2C_PROFILE
    )
    assert activation_for("RF102_PARENT_HOLD") == "EXCLUDED"
    assert activation_for("RF115_NOT_FROZEN", identity="MISMATCHED") == "EXCLUDED"
    assert activation_for("NONE") == "ELIGIBLE"


def test_profile_hash_change_keeps_history_immutable(tmp_path: Path) -> None:
    history = (
        _ROOT
        / "configs/reference/iuphar/v37-offline-l2c/profile-offline.template.json",
        _ROOT / "reports/evidence/14812/summary.json",
        _ROOT / "reports/evidence/14813/historical.json",
        _ROOT / TEMPLATE,
    )
    before = {path: sha256(path.read_bytes()).hexdigest() for path in history}
    mutated = (_ROOT / TEMPLATE).read_bytes().replace(b'"3.1.0"', b'"3.1.1"', 1)
    changed = tmp_path / "profile-offline.template.json"
    changed.write_bytes(mutated)
    assert sha256(changed.read_bytes()).hexdigest() != L2D_PROFILE
    assert {path: sha256(path.read_bytes()).hexdigest() for path in history} == before
    held = fixture_transition("HOLD")
    released = fixture_transition("SUPPORTED")
    assert held["sha256"] != released["sha256"]
    assert held["activation"] == released["activation"] == "EXCLUDED"


def test_foreign_substituted_and_attached_receipts_are_refused(bundle: Path) -> None:
    original = json.loads((bundle / "l2d.json").read_bytes())
    cases = {
        "foreign": {"path": "foreign-receipt.json", "sha256": "a" * 64},
        "expired": {"path": "expired-receipt.json", "sha256": "b" * 64},
        "substituted": {"path": "l2c.json", "sha256": L2C_PROFILE},
    }
    for name, reference in cases.items():
        document = {**original, "acceptance": reference}
        path = bundle / f"{name}.json"
        payload = json.dumps(document, indent=2).encode() + b"\n"
        path.write_bytes(payload)
        digest = sha256(payload).hexdigest()
        with pytest.raises(ValueError, match="unadmitted profile"):
            load_profile(path, digest, require_acceptance=False)
        with pytest.raises(ValueError, match="unadmitted profile"):
            load_profile(path, digest, require_acceptance=True)
    swapped = bundle / "swapped.json"
    shutil.copyfile(bundle / "l2c.json", swapped)
    with pytest.raises(ValueError, match="digest mismatch"):
        load_profile(swapped, L2D_PROFILE, require_acceptance=False)

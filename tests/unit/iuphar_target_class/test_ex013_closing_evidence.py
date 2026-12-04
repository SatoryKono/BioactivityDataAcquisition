"""EX-013 (#13526) closing evidence under owner self-qualification (п.312).

Publishes and verifies final ``profile.json`` / ``acceptance.json`` /
``seal-current.json`` from the executed bounded seed qualification, without
flipping DRAFT biological facts or inventing provider values.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

import pytest

from bioetl.infrastructure.adapters.iuphar import load_profile
from bioetl.infrastructure.adapters.iuphar.snapshot_reviewed_inputs import (
    optional_exact_scope_overlay,
)
from iuphar_target_class.stage0.io import sha256_bytes

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
EXTENDED_V1 = REPO_ROOT / "configs" / "reference" / "iuphar" / "extended-v1"
PROFILE = EXTENDED_V1 / "profile.json"
ACCEPTANCE = EXTENDED_V1 / "acceptance.json"
SEAL_CURRENT = EXTENDED_V1 / "seal-current.json"
CANDIDATE = EXTENDED_V1 / "candidate-profile.json"
ENGINEERING_ACCEPTANCE = EXTENDED_V1 / "engineering-evidence" / "acceptance.json"
SEAL_GEN = (
    EXTENDED_V1
    / "seal-generations"
    / "17348b8e04cb2e6cb1561ed28fc1b7044210bda5c2cac1b11c632a02d631f662"
)
PROFILE_SHA = "17348b8e04cb2e6cb1561ed28fc1b7044210bda5c2cac1b11c632a02d631f662"
ACCEPTANCE_SHA = "a2d3784d1c0645a2a244ec7a87e4dd6af7284476d4419a2f2a3ad7e0d2c7edcc"
LABELS_CANDIDATES_SHA = (
    "f539531505bcd29d075dc3d594ade709eb9251af4aceac6c6e78bffdfab6b997"
)
LABELS_COUNTS_SHA = "c50dc7b5e139811871c1cf497a5ee2124b746f7799ac8a6501e0cb47e9983589"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _file_uri_path(uri: str, *, relative_to: Path) -> Path:
    assert uri.startswith("file:")
    parsed = urlparse(uri)
    if parsed.netloc:
        raise AssertionError(f"unexpected netloc in receipt URI: {uri}")
    raw = unquote(parsed.path)
    path = Path(url2pathname(raw))
    if path.is_absolute():
        return path.resolve()
    return (relative_to / path).resolve()


def test_final_profile_and_acceptance_published() -> None:
    assert PROFILE.is_file()
    assert ACCEPTANCE.is_file()
    assert SEAL_CURRENT.is_file()
    assert _sha(PROFILE) == PROFILE_SHA
    assert _sha(ACCEPTANCE) == ACCEPTANCE_SHA
    profile = json.loads(PROFILE.read_text(encoding="utf-8"))
    assert profile["artifact"] == "bioetl_iuphar_profile"
    assert profile["acceptance"]["path"] == "acceptance.json"
    assert profile["acceptance"]["sha256"] == ACCEPTANCE_SHA
    acceptance = json.loads(ACCEPTANCE.read_text(encoding="utf-8"))
    assert acceptance["artifact"] == "bioetl_iuphar_acceptance"
    assert acceptance["status"] == "PASS"
    assert acceptance["final_profile_sealed"] is True
    assert acceptance["biological_accuracy_accepted"] is False


def test_seal_current_points_at_active_generation() -> None:
    seal = json.loads(SEAL_CURRENT.read_text(encoding="utf-8"))
    assert seal["artifact"] == "bioetl_iuphar_ex013_seal_current"
    assert seal["final_profile_sealed"] is True
    assert seal["biological_accuracy_accepted"] is False
    assert seal["profile"]["sha256"] == PROFILE_SHA
    assert seal["acceptance"]["sha256"] == ACCEPTANCE_SHA
    generation = SEAL_GEN
    assert generation.is_dir()
    assert _sha(generation / "profile.json") == PROFILE_SHA
    assert _sha(generation / "acceptance.json") == ACCEPTANCE_SHA
    assert seal["seal_generation"]["path"] == str(
        generation.relative_to(EXTENDED_V1)
    ).replace("\\", "/")
    assert seal["live_cutover"] == "deferred_to_EX-014_EX-015"


def test_final_profile_loads_from_executed_qualification() -> None:
    loaded = load_profile(PROFILE, PROFILE_SHA, require_acceptance=True)
    assert loaded.profile_sha256 == PROFILE_SHA
    assert loaded.acceptance_sha256 == ACCEPTANCE_SHA
    assert loaded.snapshot.completeness.publishable is True


def test_receipt_candidate_final_have_separate_hashes() -> None:
    candidate = json.loads(CANDIDATE.read_text(encoding="utf-8"))
    assert candidate.get("acceptance") in (None, {})
    assert candidate.get("curator_reviewed") is False
    engineering = json.loads(ENGINEERING_ACCEPTANCE.read_text(encoding="utf-8"))
    assert engineering["status"] == "ENGINEERING_ONLY"
    assert engineering["final_profile_sealed"] is False
    assert engineering["engineering_evidence_only"] is True
    final = json.loads(ACCEPTANCE.read_text(encoding="utf-8"))
    eng_sha = _sha(ENGINEERING_ACCEPTANCE)
    final_sha = _sha(ACCEPTANCE)
    cand_sha = _sha(CANDIDATE)
    assert len({eng_sha, final_sha, cand_sha}) == 3
    assert final["status"] == "PASS"
    assert final["final_profile_sealed"] is True
    # Final acceptance must not depend on its own profile SHA (acyclic).
    assert "profile_sha256" not in final
    assert (
        final.get("snapshot_manifest_sha256")
        == json.loads(PROFILE.read_text(encoding="utf-8"))["snapshot"]["sha256"]
    )


def test_final_acceptance_does_not_claim_biological_pass() -> None:
    acceptance = json.loads(ACCEPTANCE.read_text(encoding="utf-8"))
    assert acceptance["biological_accuracy_accepted"] is False
    assert acceptance["scientific_status"] == "bounded_reference_cases_only"
    note = acceptance.get("scope_note", "")
    assert "biological_accuracy_accepted=false" in note.lower() or ("п.312" in note)
    limitations = acceptance["scope_declaration"]["limitations"]
    joined = " ".join(limitations)
    assert "biological_accuracy_accepted remains false" in joined
    assert "43" in joined  # 43 660 DRAFT labels limitation


def test_admission_policy_thresholds_remain_predeclared() -> None:
    """EX-005 owner-approved policy bytes; thresholds stay predeclared.

    APPROVED status is not biological method admission across strata.
    """
    policy = json.loads((EXTENDED_V1 / "admission-policy.json").read_text())
    assert policy["status"] == "APPROVED"
    assert policy["reviewer"] == (
        "https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13518"
        "#issuecomment-7345174774"
    )
    methods = policy["methods"]
    assert isinstance(methods, list) and methods
    method = methods[0]
    # Owner-approved numeric thresholds stay recorded; seed does not invent %.
    assert float(method["max_error"]) == 0.01
    assert float(method["confidence"]) == 0.95
    assert int(method["min_support"]) == 300
    # Placeholder scope name still marks method strata as unmeasured.
    assert "DRAFT" in method["scopes"][0]


def test_acceptance_artifact_references_are_closed() -> None:
    acceptance = json.loads(ACCEPTANCE.read_text(encoding="utf-8"))
    refs = acceptance["artifact_references"]
    assert len(refs) >= 19
    for item in refs:
        path = _file_uri_path(str(item["immutable_uri"]), relative_to=EXTENDED_V1)
        assert path.is_file(), item["immutable_uri"]
        assert path.resolve().is_relative_to(EXTENDED_V1.resolve())
        assert _sha(path) == item["sha256"], item["immutable_uri"]


def test_live_cutover_remains_deferred() -> None:
    seal = json.loads(SEAL_CURRENT.read_text(encoding="utf-8"))
    assert seal["live_cutover"] == "deferred_to_EX-014_EX-015"
    # Production exact-scope overlay of DRAFT candidate still fails closed.
    with pytest.raises(ValueError, match="no production acceptance contract"):
        optional_exact_scope_overlay(
            {
                "extended_reference": {
                    "path": (
                        "configs/reference/iuphar/extended-v1/candidate-profile.json"
                    ),
                    "sha256": sha256_bytes(CANDIDATE.read_bytes()),
                }
            },
            root=REPO_ROOT,
            snapshot_id="ex013-closing",
            require_acceptance=True,
        )


def test_approved_passport_artifacts_are_present() -> None:
    candidates = EXTENDED_V1 / "ex013-labels-candidates.json"
    counts = EXTENDED_V1 / "ex013-labels-counts.json"
    assert _sha(candidates) == LABELS_CANDIDATES_SHA
    assert _sha(counts) == LABELS_COUNTS_SHA
    seal = json.loads(SEAL_CURRENT.read_text(encoding="utf-8"))
    assert "7345175295" in seal["approval_reference"]
    assert "7317278832" in seal["passport_reference"]
    assert seal["self_qualification"] == "owner_p312"


def _passport_pytest_nodeids() -> tuple[str, ...]:
    """Map FULL_MATRIX_PASSPORT refs to unique pytest nodeids (module::function)."""
    from tests.unit.iuphar_target_class.test_ex013_qualification_passport import (
        FULL_MATRIX_PASSPORT,
        _passport_callable_refs,
        _resolve_passport_callable,
    )

    nodeids: list[str] = []
    seen: set[str] = set()
    for _criterion, disposition, evidence in FULL_MATRIX_PASSPORT:
        assert disposition == "EXECUTED"
        for reference in _passport_callable_refs(evidence):
            target = _resolve_passport_callable(reference)
            module = inspect.getmodule(target)
            assert module is not None and module.__file__
            rel = Path(module.__file__).resolve().relative_to(REPO_ROOT)
            nodeid = f"{rel.as_posix()}::{target.__name__}"
            if nodeid not in seen:
                seen.add(nodeid)
                nodeids.append(nodeid)
    return tuple(nodeids)


def test_t01_t80_named_controls_execute() -> None:
    """Run every FULL_MATRIX_PASSPORT pytest node (fixtures/params included)."""
    from tests.unit.iuphar_target_class.test_ex013_qualification_passport import (
        FULL_MATRIX_PASSPORT,
        MATRIX_IDS,
    )

    ids = {item[0] for item in FULL_MATRIX_PASSPORT}
    assert ids == MATRIX_IDS
    assert len(FULL_MATRIX_PASSPORT) == 80
    nodeids = _passport_pytest_nodeids()
    # 80 criteria collapse onto unique nodes when contracts are shared (T39/T78, T63/T77).
    assert len(nodeids) >= 79
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "--no-cov",
            "-p",
            "no:cacheprovider",
            *nodeids,
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (
        f"T01-T80 node run failed ({len(nodeids)} nodeids)\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    # pytest -q prints a progress line; require a non-empty successful report.
    assert result.stdout.strip(), result.stderr

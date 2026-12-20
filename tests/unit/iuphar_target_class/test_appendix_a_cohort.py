"""Appendix A cohort reconstruction stays blocked without source bytes."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest

from bioetl.infrastructure.audit.registry_sync_audit import verify_registry

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
ARTIFACT = ROOT / "reports/evidence/target-gold-v13/appendix-a-cohort-v1.json"
EXPECTED_254 = "6a4df5ffd2b51a0d0bb6c9438038ff41063f369443fc76dce3f9037a070d1390"
EMPTY_SHA = hashlib.sha256(b"").hexdigest()


def _load() -> dict[str, object]:
    return json.loads(ARTIFACT.read_text(encoding="utf-8"))


def _file_sha(rel: str) -> str:
    return hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()


def _ids_sha(ids: list[str]) -> str:
    return hashlib.sha256(
        "".join(f"{item}\n" for item in sorted(set(ids))).encode()
    ).hexdigest()


def _csv_ids(rel: str, column: str = "target_id") -> list[str]:
    with (ROOT / rel).open(encoding="utf-8-sig", newline="") as handle:
        return [row[column] for row in csv.DictReader(handle)]


def test_artifact_is_blocked_and_does_not_invent_appendix_rows() -> None:
    payload = _load()
    assert payload["status"] == "BLOCKED"
    assert payload["handoff_allowed"] is False
    assert payload["closes_issues"] is False
    composition = payload["reconstructed_composition"]
    assert composition["appendix_a_ids"] == []
    assert composition["count"] == 0
    assert composition["sorted_target_id_lf_sha256"] == EMPTY_SHA
    assert composition["hash_match"] is False
    assert composition["owner_expected_sorted_target_id_lf_sha256"] == EXPECTED_254
    for issue in ("14635", "14654", "14655", "14656", "14657"):
        assert payload["derivation_by_issue"][issue]["status"] == "BLOCKED"


def test_input_hashes_and_derivation_hash_match_bytes() -> None:
    payload = _load()
    for rel, digest in payload["input_sha256"].items():
        assert _file_sha(rel) == digest
    stored = payload["derivation_sha256"]
    body = dict(payload)
    del body["derivation_sha256"]
    canonical = json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    assert hashlib.sha256(canonical.encode()).hexdigest() == stored


def test_comparison_sets_and_rejected_substitutes() -> None:
    payload = _load()
    independent = _csv_ids("reports/evidence/target-gold-v13/rf005a-independent.csv")
    proposals = _csv_ids("reports/evidence/target-gold-v13/rf005a-proposals-22.csv")
    remaining = _csv_ids("reports/evidence/target-gold-v13/rf005c-remaining.csv")
    assert payload["comparison_sets"]["registry_685"]["count"] == 685
    assert payload["comparison_sets"]["registry_685"][
        "sorted_target_id_lf_sha256"
    ] == _ids_sha(independent)
    assert [
        row["target_id"] for row in payload["comparison_sets"]["registry_685"]["rows"]
    ] == sorted(set(independent))
    assert payload["comparison_sets"]["rf008_22"][
        "sorted_target_id_lf_sha256"
    ] == _ids_sha(proposals)
    assert payload["comparison_sets"]["registry_979"]["status"] == "NOT_VERIFIABLE"
    assert payload["comparison_sets"]["registry_979"]["ids"] == []
    assert payload["comparison_sets"]["rf008_90"]["status"] == "NOT_VERIFIABLE"
    assert payload["comparison_sets"]["cards_14634"]["status"] == "NOT_VERIFIABLE"
    rejected = {item["name"]: item for item in payload["rejected_substitutes"]}
    assert rejected["rf005c-remaining-3617"]["sorted_target_id_lf_sha256"] == _ids_sha(
        remaining
    )
    assert rejected["rf005c-remaining-3617"]["count"] == 3617
    for item in payload["rejected_substitutes"]:
        assert item["matches_appendix_a_254"] is False
        assert item["sorted_target_id_lf_sha256"] != EXPECTED_254


def test_intersections_stay_not_verifiable() -> None:
    payload = _load()
    for name, item in payload["intersections"].items():
        assert item["status"] == "NOT_VERIFIABLE", name
        assert item["ids"] == []
    expected = payload["owner_protocol_expectations_not_verified"]["intersections"]
    assert expected == {
        "registry_979": 0,
        "registry_685": 32,
        "registry_685_hold": 31,
        "registry_685_supported": 1,
        "external_controls": 7,
        "cards_14634": 39,
        "rf008": 16,
    }
    assert (
        payload["owner_protocol_expectations_not_verified"]["verification"]
        == "NOT_VERIFIABLE"
    )


def test_named_controls_keep_source_keys_and_unknown_membership() -> None:
    payload = _load()
    by_id = {row["target_id"]: row for row in payload["independent_controls"]}
    assert by_id["CHEMBL4105969"]["accession"] == "Q9NSD9"
    assert by_id["CHEMBL4105969"]["component_id"] == "17821"
    assert by_id["CHEMBL3288"]["component_id"] == "5787"
    assert by_id["CHEMBL4020"]["accession"] == "Q8WN72"
    assert by_id["CHEMBL5139"]["accession"] == "B1AH88"
    assert by_id["CHEMBL5139"]["component_id"] == ""
    assert by_id["CHEMBL3875"]["accession"] == "A6IZR3"
    for row in payload["independent_controls"]:
        assert row["membership_in_appendix_a"] == "NOT_VERIFIABLE"
        assert row["form_status"] == "NOT_VERIFIABLE"


def test_missing_appendix_keeps_registry_verifier_blocked() -> None:
    report = verify_registry()
    assert report["status"] == "BLOCKED"
    assert report["A"] == "BLOCKED"
    assert report["handoff_allowed"] is False


@pytest.mark.parametrize(
    "relative",
    [
        "blind-review-v2.csv",
        "reviewer-v2.zip",
        "rf005c-user-approved-979.csv",
    ],
)
def test_required_external_inputs_are_absent(relative: str) -> None:
    tracked = {
        path
        for path in ROOT.rglob(relative)
        if ".git" not in path.parts and ".venv" not in path.parts
    }
    assert tracked == set()

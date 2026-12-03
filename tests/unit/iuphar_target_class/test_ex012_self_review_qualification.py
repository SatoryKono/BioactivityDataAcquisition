"""Verify claim-scoped EX-012 self-review covers every draft ledger row."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iuphar_target_class.stage0.io import canonical_json_bytes

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
CLAIMS = (
    ROOT / "configs/reference/iuphar/extended-v1/ex012-self-review/reviewed-claims.json"
)
ADMISSION = (
    ROOT / "configs/reference/iuphar/extended-v1/ex012-self-review/admission.json"
)
DRAFT = ROOT / "configs/reference/iuphar/extended-v1/reviewed-inputs.json"
ALLOWED = frozenset({"accepted_claim", "rejected_with_proof", "not_admitted"})


def test_self_review_claims_cover_all_158_draft_records() -> None:
    draft = json.loads(DRAFT.read_text(encoding="utf-8"))
    claims = json.loads(CLAIMS.read_text(encoding="utf-8"))
    assert draft["status"] == "DRAFT"
    assert {entry["decision"] for entry in draft["ledger"]} == {"unresolved"}
    assert len(draft["ledger"]) == claims["record_count"] == 158
    assert claims["artifact"] == "bioetl_iuphar_ex012_self_review_claims"
    assert claims["authority"] == "owner decision p.312 self-review"
    assert claims["source_sha256"] == draft["source_sha256"]
    by_sha = {entry["record_sha256"]: entry for entry in claims["records"]}
    assert len(by_sha) == 158
    for entry in draft["ledger"]:
        claim = by_sha[entry["record_sha256"]]
        assert claim["source"] == entry["source"]
        assert claim["source_row"] == entry["source_row"]
        assert claim["source_sha256"] == entry["source_sha256"]
        assert claim["rules"] == entry["rules"]
        assert claim["draft_decision"] == "unresolved"
        assert claim["decision"] in ALLOWED
        assert claim["claim_scope"].strip()
        assert claim["reason"].strip()
        assert claim["evidence_refs"]
    histogram = claims["decision_histogram"]
    assert sum(histogram.values()) == 158
    assert set(histogram) <= ALLOWED


def test_self_review_admission_keeps_production_closed() -> None:
    admission = json.loads(ADMISSION.read_text(encoding="utf-8"))
    assert admission["artifact"] == "bioetl_iuphar_ex012_self_review_admission"
    assert admission["status"] == "SELF_REVIEWED_REFERENCE_ONLY"
    assert admission["production_admission"] == "NOT_ADMITTED"
    assert admission["reference_package"]["claims_record_count"] == 158
    assert admission["reference_package"]["claim_scoped"] is True
    assert admission["reference_package"]["whole_row_biological_acceptance"] is False
    assert admission["policy_pin"]["min_support"] == 300
    assert "min_support=300" in " ".join(admission["reasons"])


def test_self_review_package_bytes_are_canonical() -> None:
    for path in (CLAIMS, ADMISSION):
        raw = path.read_bytes()
        doc = json.loads(raw.decode("utf-8"))
        assert raw == canonical_json_bytes(doc)


def test_removing_one_claim_is_detectable() -> None:
    claims = json.loads(CLAIMS.read_text(encoding="utf-8"))
    removed = claims["records"].pop()
    by_sha = {entry["record_sha256"] for entry in claims["records"]}
    draft = json.loads(DRAFT.read_text(encoding="utf-8"))
    assert removed["record_sha256"] not in by_sha
    assert len(by_sha) == 157
    assert len(draft["ledger"]) == 158

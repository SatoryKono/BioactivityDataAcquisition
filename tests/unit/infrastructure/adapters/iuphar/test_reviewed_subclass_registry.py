"""Tests for versioned 979 registry (RF-101)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar.reviewed_subclass_io import (
    read_input_rows,
    read_manifest,
)
from bioetl.infrastructure.adapters.iuphar.reviewed_subclass_registry import (
    bind_gold,
    normalize_owner_row,
    canonical_sha256,
    sorted_keys_sha256,
    EXPECTED_PACKETS,
    EXPECTED_RAW_SHA,
    EXPECTED_SORTED_KEYS_SHA,
    load_reviewed_subclass_registry,
)
from bioetl.infrastructure.adapters.iuphar.reviewed_subclass_types import ReviewDecision

pytestmark = pytest.mark.unit

REGISTRY = (
    Path(__file__).resolve().parents[5]
    / "configs/reference/iuphar/reviewed-subclasses/v1"
)


def test_manifest_pins_expected_hashes() -> None:
    manifest = json.loads((REGISTRY / "manifest.json").read_bytes().decode())
    assert manifest["input_sha256"] == EXPECTED_RAW_SHA
    assert manifest["sorted_keys_sha256"] == EXPECTED_SORTED_KEYS_SHA
    assert manifest["total"] == 979
    assert manifest["packets"] == EXPECTED_PACKETS
    assert manifest["l2c_overlap"] == 6
    assert manifest["status"] == "EXTERNAL_INPUT_REQUIRED"


def test_blocked_when_source_absent() -> None:
    reg = load_reviewed_subclass_registry(REGISTRY)
    assert reg.status == "BLOCKED"
    assert reg.decisions == ()
    assert reg.manifest.total == 979


def test_raw_bytes_sha_without_crlf_translation(tmp_path: Path) -> None:
    content = b"a,b\n1,2\r\n"
    p = tmp_path / "input.csv"
    p.write_bytes(content)
    raw_sha = hashlib.sha256(content).hexdigest()
    normalized = hashlib.sha256(content.replace(b"\r\n", b"\n")).hexdigest()
    assert raw_sha != normalized


def test_registry_reads_pinned_utf8_bom_and_preserves_quoted_values(
    tmp_path: Path,
) -> None:
    raw = (
        "target_id,approval_batch,proposed_only,ec_class,approved_subclass,"
        "uniprot_accession,user_approval,taxon,component_id\r\n"
        'CHEMBL1,RF005C_594,,"1.2.3.4, 5.6.7.8",Kinase,P12345,USER_APPROVED,9606,1\r\n'
    ).encode("utf-8-sig")
    path = tmp_path / "input.csv"
    path.write_bytes(raw)
    pinned = hashlib.sha256((REGISTRY / "manifest.json").read_bytes()).hexdigest()
    manifest = replace(
        read_manifest(REGISTRY, expected_manifest_sha256=pinned),
        input_sha256=hashlib.sha256(raw).hexdigest(),
    )
    (row,) = read_input_rows(path, manifest)
    assert row["target_id"] == "CHEMBL1"
    assert row["ec_class"] == "1.2.3.4, 5.6.7.8"
    assert row["proposed_only"] == ""
    path.write_bytes(raw.replace(b"\r\n", b"\n"))
    with pytest.raises(ValueError, match="input raw SHA mismatch"):
        read_input_rows(path, manifest)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (b"", "empty input csv"),
        (b"target_id,target_id\n", "duplicate CSV column"),
        (b"target_id,approval_batch\n", "missing column proposed_only"),
    ],
)
def test_pinned_input_rejects_invalid_headers(
    tmp_path: Path, payload: bytes, message: str
) -> None:
    path = tmp_path / "input.csv"
    path.write_bytes(payload)
    manifest = replace(
        read_manifest(REGISTRY, expected_manifest_sha256=None),
        input_sha256=hashlib.sha256(payload).hexdigest(),
    )
    with pytest.raises(ValueError, match=message):
        read_input_rows(path, manifest)


def test_sorted_keys_and_canonical_are_order_independent() -> None:
    ids_a = ["CHEMBL2", "CHEMBL1", "CHEMBL3"]
    ids_b = ["CHEMBL3", "CHEMBL1", "CHEMBL2"]
    assert sorted_keys_sha256(ids_a) == sorted_keys_sha256(ids_b)


def test_missing_manifest_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="missing manifest"):
        load_reviewed_subclass_registry(tmp_path)


def test_manifest_sha_mismatch_raises(tmp_path: Path) -> None:
    (tmp_path / "manifest.json").write_bytes((REGISTRY / "manifest.json").read_bytes())
    with pytest.raises(ValueError, match="manifest SHA mismatch"):
        load_reviewed_subclass_registry(tmp_path, expected_manifest_sha256="0" * 64)


def _input(key: str = "CHEMBL1") -> dict[str, str]:
    return {
        "target_id": key,
        "entity_id": "chembl:" + key,
        "parent": "Receptor",
        "proposed_only": "GPCR",
        "approval_batch": "GPCR_42",
        "approved_subclass": "G protein-coupled receptors",
        "approval_date": "2026-12-18",
        "user_approval": "USER_APPROVED",
        "production_admitted": "0",
        "uniprot_accession": "P12345",
        "component_id": "1",
        "taxon": "9606",
        "in_l2c": "0",
        "review_conflict": "0",
        "review_decision": "FORM_HOLD",
    }


def test_real_column_names_and_order() -> None:
    a, b = (normalize_owner_row(_input(key)) for key in ("CHEMBL1", "CHEMBL2"))
    assert a.source_field == "proposed_only" and a.proposed_label == "GPCR"
    assert (
        a.canonical_label == "G protein-coupled receptors" and not a.production_admitted
    )
    assert a.historical_review == "FORM_HOLD"
    assert canonical_sha256([a, b]) == canonical_sha256([b, a])


def test_history_not_ec_token_as_label() -> None:
    d = normalize_owner_row(
        dict(
            _input(),
            approval_batch="EC_343",
            parent="Enzyme",
            ec_candidate="2.3.1.-",
            ec_class="Transferase",
            prior_user_subclass="Lyase",
            approved_subclass="Transferase",
        )
    )
    assert (d.source_field, d.historical_label, d.canonical_label) == (
        "ec_class",
        "Lyase",
        "Transferase",
    )


@pytest.mark.parametrize(
    "field",
    [
        "production_admitted",
        "user_approval",
        "entity_id",
        "approval_batch",
        "approved_subclass",
        "uniprot_accession",
    ],
)
def test_mutation(field: str) -> None:
    row = _input()
    row[field] = ""
    with pytest.raises(ValueError):
        normalize_owner_row(row)


@pytest.mark.parametrize("payload", [b"bad\n", b"bad\r\n"])
def test_untrusted_source_rejected_before_csv(tmp_path: Path, payload: bytes) -> None:
    path = tmp_path / "owner.csv"
    path.write_bytes(payload)
    with pytest.raises(ValueError, match="input raw SHA"):
        load_reviewed_subclass_registry(REGISTRY, source=path)


def test_bind_gold_returns_review_decision() -> None:
    decision = normalize_owner_row(_input())
    bound = bind_gold(
        decision,
        {
            "target_id": decision.target_id,
            "entity_id": "chembl:" + decision.target_id,
            "target_type": decision.target_type,
            "taxonomy_id": int(decision.taxon),
            "primary_component_id": int(decision.component_id),
            "effective_class": decision.parent,
            "component_accessions": json.dumps([decision.accession]),
            "effective_subclasses": json.dumps(["Other protein targets"]),
            "target_components": [{"component_description": "GPCR family"}],
        },
    )
    assert isinstance(bound, ReviewDecision)
    assert bound.previous_class == decision.parent
    assert bound.previous_subclasses == ("Other protein targets",)
    assert bound.form == "GPCR family"
    assert bound.production_admitted is False

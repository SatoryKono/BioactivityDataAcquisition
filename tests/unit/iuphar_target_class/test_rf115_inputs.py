"""RF-115 preparation. CI must work without coordinator or reviewer files."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from iuphar_target_class import rf115_inputs as rf

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = ROOT / "reports/evidence/target-gold-v13"
MANIFEST = EVIDENCE / "rf115-inputs.json"
PROTOCOL = ROOT / "docs/plans/14634-protocol-A-verification-BLOCKED.md"


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def test_portable_manifest_names_only_the_pending_blind_inputs() -> None:
    payload = json.loads(MANIFEST.read_bytes())
    ids = payload["accepted_as_blank_input_only"]
    assert len(ids) == 1536
    assert ids == sorted(set(ids))
    expected = "0301b0962142fe369cc5a001f2dd553de1b03b138eca654362a07479f74add89"  # pragma: allowlist secret
    assert (
        payload["blind_ids_sha256"]
        == digest(("\n".join(ids) + "\n").encode())
        == expected
    )
    assert payload["counts"] == {
        "owner": 979,
        "parent": 685,
        "overlap": 228,
        "outside": 100,
    }
    assert not payload["rejected_inputs"]
    assert payload["review_outstanding"] == "ALL_ACCEPTED_INPUTS"
    assert payload["independent_review"] == "PENDING"
    assert payload["freeze"] == "BLOCKED"
    assert payload["handoff_to_14617"] is False
    assert payload["protocol_sha256"] == digest(PROTOCOL.read_bytes())
    for name in ("rf100-readiness.json", "rf005a-independent.csv"):
        assert digest((EVIDENCE / name).read_bytes()) == payload["input_sha256"][name]
    assert (
        payload["gold"]
        == json.loads((EVIDENCE / "rf100-readiness.json").read_bytes())["chembl"][
            "gold"
        ]
    )
    assert set(payload["reviewer_members_sha256"]) == {
        "blind-review-v2.csv",
        "review-protocol-v2.md",
    }


@pytest.fixture
def blank_cards() -> tuple[bytes, list[str], str]:
    payload = json.loads(MANIFEST.read_bytes())
    fields = payload["review_fields_required_blank"]
    header = ",".join((*rf._INPUTS, *fields))
    rows = [
        key + ",x" * 9 + "," * len(fields)
        for key in payload["accepted_as_blank_input_only"]
    ]
    return (
        ("\n".join([header, *rows]) + "\n").encode(),
        fields,
        payload["blind_ids_sha256"],
    )


def test_blind_columns_and_exact_keyset(
    blank_cards: tuple[bytes, list[str], str],
) -> None:
    raw, fields, sha = blank_cards
    assert len(rf._blind_cards(raw, fields, sha)) == 1536
    first, second = [line.split(b",")[0] for line in raw.splitlines()[1:3]]
    for changed, reason in [
        (raw.replace(first + b",", second + b",", 1), "duplicate"),
        (raw.replace(first + b",", b"CHEMBL999999999,", 1), "substitution"),
        (raw.replace(b",x,", b",,", 1), "missing blind input"),
        (raw.replace(b"signed_at", b"signed_at,expected_label", 1), "columns"),
        (raw.replace(b",,\n", b",,approved\n", 1), "nonblank"),
        (raw.replace(b",,\n", b",,,\n", 1), "malformed"),
    ]:
        with pytest.raises(ValueError, match=reason):
            rf._blind_cards(changed, fields, sha)


def test_reviewer_archive_rejects_additional_files_and_tampered_members() -> None:
    stream = io.BytesIO()
    contents = {
        "blind-review-v2.csv": b"sample",
        "review-protocol-v2.md": b"instructions",
    }
    hashes = {k: digest(v) for k, v in contents.items()}
    with ZipFile(stream, "w") as packet:
        for name, raw in contents.items():
            packet.writestr(name, raw)
    assert rf._review_csv(stream.getvalue(), hashes) == b"sample"
    for name in contents:
        with pytest.raises(ValueError, match="input changed"):
            rf._review_csv(stream.getvalue(), {**hashes, name: digest(b"bad")})
    with ZipFile(stream, "a") as packet:
        packet.writestr("extra/archive.zip", b"unapproved")
    with pytest.raises(ValueError, match="attachment"):
        rf._review_csv(stream.getvalue(), hashes)


@pytest.mark.parametrize("owner", [True, False])
def test_registry_identity_must_match_the_card(*, owner: bool) -> None:
    card = {
        "name": "name",
        "taxon": "taxon",
        "component_id": "C",
        "accession": "A",
        "entity_id": "E",
        "organism": "species",
    }
    registry = {"name": "name", "component_id": "C"}
    if owner:
        registry.update(
            taxon="taxon", uniprot_accession="A", entity_id="E", organism="species"
        )
    else:
        registry.update(taxonomy_id="taxon", accession="A")
    rf._match({"T": card}, {"T": registry}, owner=owner)
    for field in registry:
        with pytest.raises(ValueError, match="identity mismatch"):
            rf._match({"T": card}, {"T": {**registry, field: "other"}}, owner=owner)


def test_missing_delivery_cannot_reuse_existing_receipt(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="delivery-v2"):
        rf.main(["--audit-runs", str(tmp_path), "--check"])

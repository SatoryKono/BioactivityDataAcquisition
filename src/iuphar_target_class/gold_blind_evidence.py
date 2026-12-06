"""Offline identity and evidence checks for the frozen #13802 annotations."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import zipfile
from pathlib import Path
from typing import Any

from .gold_cohort_source import CANDIDATE_SHA, CANDIDATES, verify_ids

Row = dict[str, Any]
# Public content digests of the frozen evidence files.
BLIND_SHA256 = "2b0b67f42b206aedafad5dce75da1a11cf660668a9334c674eff0ffe15d333b0"  # pragma: allowlist secret
INPUT_SHA256 = "86016b185050aa3034d84cc0cf5f6df53930f91f5902f04d8394506c959fa20f"  # pragma: allowlist secret
ARCHIVE_SHA256 = "f104eb1d14c7c36ee66700bff8d7aaad748b48ec7ed9a4074f9ef982365d097a"  # pragma: allowlist secret
PROVIDERS = {
    "uniprot": ("results", "primaryAccession"),
    "chembl": ("targets", "target_chembl_id"),
}


def check(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def line_bytes(row: Row) -> bytes:
    return json.dumps(
        row, separators=(",", ":"), ensure_ascii=False, sort_keys=True
    ).encode("utf-8")


def bound_file(path: Path, expected: str) -> bytes:
    data = path.read_bytes()
    check(digest(data) == expected, f"{path.name}: SHA-256 mismatch")
    return data


def indexed(rows: list[Row], label: str) -> dict[str, Row]:
    result = {row["target_id"]: row for row in rows}
    check(len(result) == len(rows), f"{label}: duplicate target_id")
    return result


def _provider_records(
    archive: zipfile.ZipFile, provider: str
) -> dict[str, tuple[Row, str]]:
    key, identifier = PROVIDERS[provider]
    prefix = f"raw/{provider}/"
    manifest = json.loads(archive.read(prefix + "manifest.json"))
    check(manifest["input_sha256"] == INPUT_SHA256, f"{provider}: wrong input")
    result: dict[str, tuple[Row, str]] = {}
    for batch in manifest["files"]:
        name = prefix + batch["file"]
        raw = archive.read(name)
        check(digest(raw) == batch["sha256"], f"{name}: receipt mismatch")
        records = json.loads(raw)[key]
        ids = [row[identifier] for row in records]
        check(
            len(set(ids)) == len(ids) == batch["count"]
            and set(ids) == set(batch["ids"])
            and not result.keys() & set(ids),
            f"{name}: provider identifiers",
        )
        result.update({row[identifier]: (row, name) for row in records})
    check(len(result) == CANDIDATES, f"{provider}: incomplete")
    return result


def _fields(record: Row, field: str) -> list[Row]:
    if field == "GO":
        fields = []
        for ref in record["uniProtKBCrossReferences"]:
            if ref["database"] != "GO":
                continue
            props = {p["key"]: p["value"] for p in ref["properties"]}
            if props["GoTerm"].startswith("F:"):
                fields.append(
                    {
                        "id": ref["id"],
                        "value": props["GoTerm"][2:],
                        "evidence_type": props["GoEvidenceType"],
                        "evidences": ref.get("evidences", []),
                    }
                )
        return fields
    comments = [c for c in record.get("comments", []) if c["commentType"] == field]
    if field == "CATALYTIC ACTIVITY":
        return [c["reaction"] for c in comments]
    return [text for c in comments for text in c["texts"]]


def _primary(review: Row, target: Row, entry: Row) -> None:
    tid = review["target_id"]
    accession = review["accession"]
    parts = [(c["accession"], c["component_id"]) for c in target["target_components"]]
    check(
        target["target_type"] == "SINGLE PROTEIN"
        and parts == [(accession, review["chembl_component_id"])]
        and target["tax_id"] == review["taxonomy_id"] == entry["organism"]["taxonId"]
        and entry["primaryAccession"] == accession,
        f"{tid}: primary component identity",
    )
    check(
        review["entry_version"] == entry["entryAudit"]["entryVersion"]
        and review["annotation_date"] == entry["entryAudit"]["lastAnnotationUpdateDate"]
        and review["source_url"]
        == f"https://www.uniprot.org/uniprotkb/{accession}/entry"
        and review["chembl_identity_url"]
        == f"https://www.ebi.ac.uk/chembl/api/data/target/{tid}.json"
        and review["chembl_release"] == "ChEMBL_37"
        and review["uniprot_release"] == "2026_04",
        f"{tid}: source reference/version",
    )
    proof = review["source_field"]
    fields = _fields(entry, review["field"])
    check(
        bool(proof)
        and any(all(k in f and f[k] == v for k, v in proof.items()) for f in fields),
        f"{tid}: functional field absent from primary entry",
    )


def load_reviews(blind: Path) -> dict[str, Row]:
    raw = gzip.decompress(blind.read_bytes())
    check(
        digest(raw) == BLIND_SHA256, "independent annotations differ from frozen review"
    )
    reviews = json.loads(raw)
    inputs = gzip.decompress((blind.parent / "blind-input.json.gz").read_bytes())
    check(digest(inputs) == INPUT_SHA256, "blind input differs from freeze")
    verify_ids(reviews, CANDIDATES, CANDIDATE_SHA)
    source = indexed(json.loads(inputs), "blind input")
    archive = bound_file(blind.parent / "provider-snapshots.zip", ARCHIVE_SHA256)
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        uniprot = _provider_records(z, "uniprot")
        chembl = _provider_records(z, "chembl")
    for row in reviews:
        tid = row["target_id"]
        entry, uni_batch = uniprot[row["accession"]]
        target, ch_batch = chembl[tid]
        check(
            source[tid]
            == {
                key: row[key]
                for key in ("name", "accession", "target_id", "taxonomy_id")
            }
            and uni_batch == row["snapshot"]
            and ch_batch == row["chembl_snapshot"],
            f"{tid}: source selection mismatch",
        )
        _primary(row, target, entry)
    return indexed(reviews, "blind review")

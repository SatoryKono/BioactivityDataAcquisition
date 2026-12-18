"""Versioned loader for 979 owner-approved subclass decisions (RF-101)."""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

Operation = Literal["FILL_MISSING"]

EXPECTED_RAW_SHA = "9090ae652c0ee8950650998779eeff53917bcafa35f12f26b73318c44952b76f"
EXPECTED_SORTED_KEYS_SHA = (
    "8fe3d0204b0f295fcd13435465ad58807658b8b0c1a55d0317bf303d066a801b"
)
EXPECTED_PACKETS = {"RF005C_594": 594, "GPCR_42": 42, "EC_343": 343}
EXPECTED_TOTAL = 979
EXPECTED_L2C_OVERLAP = 6


@dataclass(frozen=True)
class ReviewDecision:
    decision_id: str
    target_id: str
    version: str
    previous_class: str | None
    previous_subclasses: tuple[str, ...]
    operation: Operation
    proposed_label: str
    canonical_label: str
    parent: str
    target_type: str
    taxon: str
    component_id: str
    accession: str
    form: str | None
    source_snapshot_id: str
    supersedes: str | None
    evidence_refs: tuple[str, ...]
    evidence_sha256: tuple[str, ...]
    packet: str
    source_field: str
    author: str | None
    decided_at: str | None


@dataclass(frozen=True)
class RegistryManifest:
    version: str
    input_sha256: str
    sorted_keys_sha256: str
    canonical_sha256: str
    total: int
    packets: dict[str, int]
    l2c_overlap: int


@dataclass(frozen=True)
class ReviewedSubclassRegistry:
    manifest: RegistryManifest
    decisions: tuple[ReviewDecision, ...]
    status: str


def _raw_bytes_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sorted_keys_sha256(ids: list[str]) -> str:
    payload = "".join(f"{k}\n" for k in sorted(ids)).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _canonical_sha256(decisions: list[ReviewDecision]) -> str:
    payload = json.dumps(
        [
            {
                "decision_id": d.decision_id,
                "target_id": d.target_id,
                "version": d.version,
                "previous_class": d.previous_class,
                "previous_subclasses": list(d.previous_subclasses),
                "operation": d.operation,
                "proposed_label": d.proposed_label,
                "canonical_label": d.canonical_label,
                "parent": d.parent,
                "target_type": d.target_type,
                "taxon": d.taxon,
                "component_id": d.component_id,
                "accession": d.accession,
                "form": d.form,
                "source_snapshot_id": d.source_snapshot_id,
                "supersedes": d.supersedes,
                "evidence_refs": list(d.evidence_refs),
                "evidence_sha256": list(d.evidence_sha256),
                "packet": d.packet,
                "source_field": d.source_field,
                "author": d.author,
                "decided_at": d.decided_at,
            }
            for d in sorted(decisions, key=lambda x: x.target_id)
        ],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _validate_decision(row: dict[str, str]) -> ReviewDecision:
    required = [
        "decision_id",
        "target_id",
        "version",
        "operation",
        "proposed_label",
        "canonical_label",
        "parent",
        "target_type",
        "taxon",
        "component_id",
        "accession",
        "source_snapshot_id",
        "packet",
        "source_field",
    ]
    for f in required:
        if not row.get(f):
            raise ValueError(f"missing required field {f} for {row.get('target_id')}")
    if row["operation"] != "FILL_MISSING":
        raise ValueError(f"only FILL_MISSING allowed, got {row['operation']}")
    if not row["taxon"].strip() or not row["component_id"].strip():
        raise ValueError(f"identity fields empty for {row['target_id']}")
    if not row["accession"].strip():
        raise ValueError(f"accession empty for {row['target_id']}")
    if row["parent"] not in {
        "Other Protein Target",
        "Enzyme",
        "Receptor",
        "Transporter",
        "Ion Channel",
    }:
        raise ValueError(f"unknown parent {row['parent']} for {row['target_id']}")
    prev_sub = (
        tuple(
            s.strip()
            for s in row.get("previous_subclasses", "").split("|")
            if s.strip()
        )
        if row.get("previous_subclasses")
        else ()
    )
    refs = (
        tuple(s.strip() for s in row.get("evidence_refs", "").split("|") if s.strip())
        if row.get("evidence_refs")
        else ()
    )
    rhash = (
        tuple(s.strip() for s in row.get("evidence_sha256", "").split("|") if s.strip())
        if row.get("evidence_sha256")
        else ()
    )
    return ReviewDecision(
        decision_id=row["decision_id"],
        target_id=row["target_id"],
        version=row["version"],
        previous_class=row.get("previous_class") or None,
        previous_subclasses=prev_sub,
        operation="FILL_MISSING",  # type: ignore[arg-type]
        proposed_label=row["proposed_label"],
        canonical_label=row["canonical_label"],
        parent=row["parent"],
        target_type=row["target_type"],
        taxon=row["taxon"],
        component_id=row["component_id"],
        accession=row["accession"],
        form=row.get("form") or None,
        source_snapshot_id=row["source_snapshot_id"],
        supersedes=row.get("supersedes") or None,
        evidence_refs=refs,
        evidence_sha256=rhash,
        packet=row["packet"],
        source_field=row["source_field"],
        author=row.get("author") or None,
        decided_at=row.get("decided_at") or None,
    )


def load_reviewed_subclass_registry(
    directory: Path, *, expected_manifest_sha256: str | None = None
) -> ReviewedSubclassRegistry:
    manifest_path = directory / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"missing manifest: {manifest_path}")
    raw_manifest = manifest_path.read_bytes()
    if expected_manifest_sha256 is not None:
        if hashlib.sha256(raw_manifest).hexdigest() != expected_manifest_sha256:
            raise ValueError("manifest SHA mismatch")
    manifest_data = json.loads(raw_manifest.decode("utf-8"))
    manifest = RegistryManifest(
        version=manifest_data["version"],
        input_sha256=manifest_data["input_sha256"],
        sorted_keys_sha256=manifest_data["sorted_keys_sha256"],
        canonical_sha256=manifest_data["canonical_sha256"],
        total=int(manifest_data["total"]),
        packets=dict(manifest_data["packets"]),
        l2c_overlap=int(manifest_data["l2c_overlap"]),
    )
    input_path = directory / "input.csv"
    if not input_path.exists():
        return ReviewedSubclassRegistry(
            manifest=manifest, decisions=(), status="BLOCKED"
        )
    raw_sha = _raw_bytes_sha256(input_path)
    if raw_sha != manifest.input_sha256:
        raise ValueError(
            f"input raw SHA mismatch: {raw_sha} != {manifest.input_sha256}"
        )
    with input_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        if reader.fieldnames is None:
            raise ValueError("empty input csv")
        for col in ["target_id", "packet", "source_field"]:
            if col not in reader.fieldnames:
                raise ValueError(f"missing column {col}")
    if len(rows) != manifest.total:
        raise ValueError(f"row count {len(rows)} != manifest total {manifest.total}")
    if manifest.packets != EXPECTED_PACKETS:
        raise ValueError(f"packet distribution mismatch: {manifest.packets}")
    ids = [r["target_id"] for r in rows]
    if len(ids) != len(set(ids)):
        dup = [k for k in set(ids) if ids.count(k) > 1]
        raise ValueError(f"conflicting duplicate target_id: {dup[:5]}")
    if _sorted_keys_sha256(ids) != manifest.sorted_keys_sha256:
        raise ValueError("sorted keys SHA mismatch")
    decisions = [_validate_decision(r) for r in rows]
    from collections import Counter

    cnt = Counter(d.packet for d in decisions)
    if dict(cnt) != manifest.packets:
        raise ValueError(f"packet counts {dict(cnt)} != manifest {manifest.packets}")
    for d in decisions:
        expected_field = (
            "proposed_only" if d.packet in ("RF005C_594", "GPCR_42") else "ec_class"
        )
        if d.packet == "EC_343":
            if d.source_field not in ("ec_class", "ec_candidate"):
                raise ValueError(f"source_field mismatch for {d.target_id}")
        elif d.source_field != expected_field:
            raise ValueError(
                f"source_field {d.source_field} != {expected_field} for {d.target_id}"
            )
    supersedes_map = {d.target_id: d.supersedes for d in decisions if d.supersedes}
    for tid, sup in supersedes_map.items():
        if sup == tid:
            raise ValueError(f"self supersedes for {tid}")
    if _canonical_sha256(decisions) != manifest.canonical_sha256:
        raise ValueError("canonical registry SHA mismatch")
    return ReviewedSubclassRegistry(
        manifest=manifest,
        decisions=tuple(sorted(decisions, key=lambda x: x.target_id)),
        status="ADMITTED",
    )

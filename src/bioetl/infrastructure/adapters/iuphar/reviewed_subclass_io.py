"""Local file reads for the versioned subclass approval registry."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections.abc import Sequence
from pathlib import Path

from .reviewed_subclass_hashes import raw_bytes_sha256
from .reviewed_subclass_types import RegistryManifest


def read_manifest(
    directory: Path, *, expected_manifest_sha256: str | None
) -> RegistryManifest:
    manifest_path = directory / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"missing manifest: {manifest_path}")
    raw_manifest = manifest_path.read_bytes()
    _require_optional_sha(raw_manifest, expected_manifest_sha256)
    manifest_data = json.loads(raw_manifest.decode("utf-8"))
    return RegistryManifest(
        version=manifest_data["version"],
        input_sha256=manifest_data["input_sha256"],
        sorted_keys_sha256=manifest_data["sorted_keys_sha256"],
        canonical_sha256=manifest_data["canonical_sha256"],
        total=int(manifest_data["total"]),
        packets=dict(manifest_data["packets"]),
        l2c_overlap=int(manifest_data["l2c_overlap"]),
    )


def _require_optional_sha(payload: bytes, expected: str | None) -> None:
    if expected is None:
        return
    if hashlib.sha256(payload).hexdigest() != expected:
        raise ValueError("manifest SHA mismatch")


def read_input_rows(
    input_path: Path, manifest: RegistryManifest
) -> list[dict[str, str]]:
    raw = input_path.read_bytes()
    raw_sha = raw_bytes_sha256(raw)
    if raw_sha != manifest.input_sha256:
        raise ValueError(
            f"input raw SHA mismatch: {raw_sha} != {manifest.input_sha256}"
        )
    return _parse_csv_rows(raw)


def _parse_csv_rows(raw: bytes) -> list[dict[str, str]]:
    text = raw.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    rows = list(reader)
    _require_csv_columns(reader.fieldnames)
    return rows


def _require_csv_columns(fieldnames: Sequence[str] | None) -> None:
    if fieldnames is None:
        raise ValueError("empty input csv")
    if len(fieldnames) != len(set(fieldnames)):
        raise ValueError("duplicate CSV column")
    for column in (
        "target_id",
        "approval_batch",
        "proposed_only",
        "ec_class",
        "approved_subclass",
        "uniprot_accession",
        "user_approval",
        "taxon",
        "component_id",
    ):
        if column not in fieldnames:
            raise ValueError(f"missing column {column}")

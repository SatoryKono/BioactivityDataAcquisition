"""Source manifest helpers for ChEMBL target protein-classification snapshots."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from pathlib import Path

from bioetl.domain.types import JsonDict
from bioetl.infrastructure.adapters.chembl.release_pin import (
    chembl_release_metadata,
)

_DATASET_VERSION = "target-protein-classification-path-v2.1.0"
_SOURCE_URL = "https://www.ebi.ac.uk/chembl/api/data/protein_classification"
_UNKNOWN_METADATA = "unknown"
_STATUS_RECEIPT_NAME = "chembl-status.json"


def source_manifest(
    *,
    target_rows: Iterable[Mapping[str, object]],
    target_component_rows: Iterable[Mapping[str, object]],
    protein_class_rows: Iterable[Mapping[str, object]],
    status_receipt: Mapping[str, object] | None = None,
) -> JsonDict:
    """Build deterministic source metadata from local snapshot inputs."""
    target_rows_tuple = tuple(target_rows)
    target_component_rows_tuple = tuple(target_component_rows)
    protein_class_rows_tuple = tuple(protein_class_rows)
    receipt_release, receipt_api_version = _receipt_metadata(status_receipt)
    row_release = _first_text(
        protein_class_rows_tuple,
        "chembl_release",
        "chembl_db_version",
        "db_version",
    )
    row_api_version = _first_text(
        protein_class_rows_tuple,
        "chembl_api_version",
        "api_version",
    )
    chembl_release = _bound_metadata(row_release, receipt_release, "chembl_release")
    chembl_api_version = _bound_metadata(
        row_api_version,
        receipt_api_version,
        "chembl_api_version",
    )
    release_pin = chembl_release_metadata(chembl_release)
    return {
        "expected_chembl_release": release_pin["expected_chembl_release"],
        "chembl_release_doi": release_pin["chembl_release_doi"],
        "chembl_release_mismatch": release_pin["chembl_release_mismatch"],
        "dataset_version": _DATASET_VERSION,
        "source_url": _SOURCE_URL,
        "chembl_release": chembl_release,
        "chembl_api_version": chembl_api_version,
        "source_manifest_status": _manifest_status(chembl_release, chembl_api_version),
        "source_snapshot_fingerprint": _source_snapshot_fingerprint(
            target_rows=target_rows_tuple,
            target_component_rows=target_component_rows_tuple,
            protein_class_rows=protein_class_rows_tuple,
        ),
        "target_snapshot_row_count": len(target_rows_tuple),
        "target_component_snapshot_row_count": len(target_component_rows_tuple),
        "protein_class_snapshot_row_count": len(protein_class_rows_tuple),
    }


def resolve_status_receipt_path(gold_path: Path) -> Path | None:
    """Return the pinned local ChEMBL status receipt beside the data root."""
    candidate = gold_path.parent.parent / "receipts" / _STATUS_RECEIPT_NAME
    if candidate.is_file():
        return candidate
    return None


def load_status_receipt(path: Path) -> JsonDict:
    """Load and validate one local ChEMBL /status receipt."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"ChEMBL status receipt is unreadable: {path}") from exc
    if not isinstance(payload, dict):
        raise ValueError("ChEMBL status receipt must be a JSON object")
    if payload.get("status") != "UP":
        raise ValueError("ChEMBL status receipt is not UP")
    release = payload.get("chembl_db_version")
    if not isinstance(release, str) or not release.strip():
        raise ValueError("ChEMBL status receipt lacks chembl_db_version")
    return payload


def with_source_manifest(
    row: JsonDict, source_manifest: Mapping[str, object]
) -> JsonDict:
    """Attach source manifest fields to one relation row."""
    enriched = dict(row)
    enriched.update(source_manifest)
    return enriched


def _first_text(
    rows: Iterable[Mapping[str, object]],
    *field_names: str,
) -> str:
    """Return the first non-empty metadata value from snapshot rows."""
    for row in rows:
        for field_name in field_names:
            value = row.get(field_name)
            if value is None:
                continue
            stripped = str(value).strip()
            if stripped:
                return stripped
    return _UNKNOWN_METADATA


def _manifest_status(release: str, api_version: str) -> str:
    """Return whether release metadata was available in the local snapshot."""
    if release == _UNKNOWN_METADATA or api_version == _UNKNOWN_METADATA:
        return "release_metadata_unavailable"
    return "release_metadata_available"


def _receipt_metadata(
    status_receipt: Mapping[str, object] | None,
) -> tuple[str, str]:
    """Return release and API version observed on a validated status receipt."""
    if status_receipt is None:
        return _UNKNOWN_METADATA, _UNKNOWN_METADATA
    if status_receipt.get("status") != "UP":
        raise ValueError("ChEMBL status receipt is not UP")
    release = _optional_receipt_text(status_receipt.get("chembl_db_version"))
    if release == _UNKNOWN_METADATA:
        raise ValueError("ChEMBL status receipt lacks chembl_db_version")
    api_version = _optional_receipt_text(
        status_receipt.get("chembl_api_version"),
        status_receipt.get("api_version"),
    )
    return release, api_version


def _bound_metadata(row_value: str, receipt_value: str, field_name: str) -> str:
    """Prefer snapshot-row metadata and accept a receipt only when rows are silent."""
    if (
        row_value != _UNKNOWN_METADATA
        and receipt_value != _UNKNOWN_METADATA
        and row_value != receipt_value
    ):
        raise ValueError(f"{field_name} disagrees with the ChEMBL status receipt")
    if row_value != _UNKNOWN_METADATA:
        return row_value
    return receipt_value


def _optional_receipt_text(*values: object) -> str:
    for value in values:
        if value is None:
            continue
        stripped = str(value).strip()
        if stripped:
            return stripped
    return _UNKNOWN_METADATA


def _source_snapshot_fingerprint(
    *,
    target_rows: Iterable[Mapping[str, object]],
    target_component_rows: Iterable[Mapping[str, object]],
    protein_class_rows: Iterable[Mapping[str, object]],
) -> str:
    """Hash stable identifiers from source snapshots for manifest drift checks."""
    payload = {
        "targets": sorted(
            str(row.get("target_id"))
            for row in target_rows
            if row.get("target_id") is not None
        ),
        "target_components": sorted(
            str(row.get("component_id"))
            for row in target_component_rows
            if row.get("component_id") is not None
        ),
        "protein_classes": sorted(
            str(row.get("protein_class_id"))
            for row in protein_class_rows
            if row.get("protein_class_id") is not None
        ),
    }
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

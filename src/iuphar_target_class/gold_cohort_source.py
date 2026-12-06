"""Physical Gold v21 readback and portable projection for cohort #13796."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

TABLE_ID = "78adb08d-7826-4f81-a057-a3dfd55b8cfd"
VERSION = 21
ACTIVE = 9142
CLOSED = 37
# Public SHA-256 recorded in the Gold cohort manifest.
PROFILE_SHA = "27dea7c3e4f56edf2031ae0ce26ea8f432bc3f82cf87fb0ad8afe8071c6d393b"  # pragma: allowlist secret
# Public SHA-256 recorded in the Gold cohort manifest.
PROJECTION_SHA = "cc39166bb93672e0ab8367800ab4d7e3fa6fac84fdded2a6ea5e0a53af191e43"  # pragma: allowlist secret
BASELINE = 765
# Public SHA-256 recorded in the Gold cohort manifest.
BASELINE_SHA = "9c19c69e9af0f7fb9db692388918696ae87275c5d23cab198c9430f10ba94401"  # pragma: allowlist secret
CANDIDATES = 329
# Public SHA-256 recorded in the Gold cohort manifest.
CANDIDATE_SHA = "f58d6d7e8690a6f839f077936937d33ac4b238053d1add9f7b9502942a493aa7"  # pragma: allowlist secret

_COLUMNS = [
    "_is_current",
    "effective_class",
    "target_id",
    "pref_name",
    "target_type",
    "taxonomy_id",
    "target_components",
    "cross_references",
    "target_xref_go_component",
    "target_ec_numbers",
]


def verify_ids(rows: Iterable[Mapping[str, Any]], count: int, digest: str) -> None:
    """Check row identity independently of row order or local newline conventions."""
    ids = sorted(row["target_id"] for row in rows)
    if len(ids) != count or len(set(ids)) != count:
        raise ValueError(
            f"expected {count} unique target_id values, got {len(ids)} rows and {len(set(ids))} unique"
        )
    actual = hashlib.sha256("\n".join(ids).encode("utf-8")).hexdigest()
    if actual != digest:
        raise ValueError(f"target_id SHA-256 mismatch: expected {digest}, got {actual}")


def _records(value: Any) -> list[dict[str, Any]]:
    if value is None or value == "":
        return []
    parsed = json.loads(value) if isinstance(value, str) else value
    if isinstance(parsed, dict):
        return [parsed]
    if isinstance(parsed, list) and all(isinstance(item, dict) for item in parsed):
        return parsed
    raise ValueError("expected a ChEMBL record or an array of records")


def project_row(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Keep the fields used by the selector, with the component and taxon for review."""
    parts = _records(raw.get("target_components"))
    component = parts[0] if len(parts) == 1 else {}
    symbols = {
        synonym["component_synonym"].upper()
        for synonym in _records(component.get("target_component_synonyms"))
        if synonym.get("syn_type") == "GENE_SYMBOL" and synonym.get("component_synonym")
    }
    functions = {
        (xref["xref_id"], xref["xref_name"])
        for xref in _records(raw.get("cross_references"))
        if xref.get("xref_src_db") == "GoFunction"
        and xref.get("xref_id")
        and xref.get("xref_name")
    }
    components = (raw.get("target_xref_go_component") or "").split("|")
    return {
        "target_id": raw["target_id"],
        "pref_name": raw.get("pref_name"),
        "target_type": raw.get("target_type"),
        "taxonomy_id": raw.get("taxonomy_id"),
        "accession": component.get("accession"),
        "gene_symbols": sorted(symbols),
        "go_functions": [list(item) for item in sorted(functions)],
        "go_components": sorted(
            {term for term in components if term and term != "unknown"}
        ),
        "target_ec_numbers": raw.get("target_ec_numbers"),
    }


def verify_population(records: list[dict[str, Any]]) -> None:
    """Check the physical population independently of the proposed assignments."""
    active = [row for row in records if row["_is_current"] is True]
    closed = sum(row["_is_current"] is False for row in records)
    if (len(records), len(active), closed) != (ACTIVE + CLOSED, ACTIVE, CLOSED):
        raise ValueError(
            f"expected {ACTIVE + CLOSED} Gold rows, {ACTIVE} active and {CLOSED} closed"
        )
    ids = {row["target_id"] for row in active}
    if len(ids) != ACTIVE or None in ids:
        raise ValueError("missing or duplicate active Gold target_id")
    if {row["target_class_profile_sha256"] for row in active} != {PROFILE_SHA}:
        raise ValueError(f"active Gold profile differs from {PROFILE_SHA}")


def from_delta(path: Path) -> list[dict[str, Any]]:
    """Select the frozen active population before projecting its missing classes."""
    import pyarrow.dataset as ds
    from deltalake import DeltaTable

    table = DeltaTable(str(path), version=VERSION)
    if str(table.metadata().id) != TABLE_ID or table.version() != VERSION:
        raise ValueError(f"expected Gold Delta {TABLE_ID} v{VERSION}")
    dataset = table.to_pyarrow_dataset()
    population = dataset.to_table(
        columns=["target_id", "_is_current", "target_class_profile_sha256"]
    )
    verify_population(population.to_pylist())
    unresolved = dataset.scanner(
        columns=_COLUMNS,
        filter=ds.field("_is_current") & ds.field("effective_class").is_null(),
    ).to_table()
    rows = sorted(
        (project_row(raw) for raw in unresolved.to_pylist()),
        key=lambda row: row["target_id"],
    )
    verify_ids(rows, BASELINE, BASELINE_SHA)
    return rows

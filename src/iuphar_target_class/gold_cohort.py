"""Reproduce and verify the Gold v21 research cohort offline.

Run from an installed checkout with "python -m iuphar_target_class.gold_cohort".
Supply "--delta PATH" to read the original table or "--output-dir NEW_PATH" to
materialize the same three artifacts in a fresh directory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any
from uuid import uuid4

from .gold_cohort_rules import match_rules
from .gold_cohort_source import (
    ACTIVE,
    BASELINE,
    BASELINE_SHA,
    CANDIDATE_SHA,
    CANDIDATES,
    CLOSED,
    PROFILE_SHA,
    PROJECTION_SHA,
    TABLE_ID,
    VERSION,
    from_delta,
    verify_ids,
)

DEFAULT_BUNDLE = (
    Path(__file__).resolve().parents[2] / "data/iuphar_target_class/gold-cohort-v21"
)
SOURCE_FILENAME = "source.jsonl"


def _jsonl(rows: list[dict[str, Any]]) -> bytes:
    return "".join(
        json.dumps(row, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        + "\n"
        for row in rows
    ).encode("utf-8")


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _projected_source(bundle: Path) -> list[dict[str, Any]]:
    content = (bundle / SOURCE_FILENAME).read_bytes()
    if _sha(content) != PROJECTION_SHA:
        raise ValueError("portable Gold source.jsonl SHA-256 mismatch")
    return [json.loads(line) for line in content.splitlines()]


def build_bundle(rows: list[dict[str, Any]]) -> dict[str, bytes]:
    """Recompute the registry and its provenance using only source features."""
    rows = sorted(rows, key=lambda row: row["target_id"])
    verify_ids(rows, BASELINE, BASELINE_SHA)
    source = _jsonl(rows)
    if _sha(source) != PROJECTION_SHA:
        raise ValueError("Gold source projection SHA-256 mismatch")
    candidates = []
    for row in rows:
        hits = match_rules(row)
        if hits:
            candidates.append(
                {"target_id": row["target_id"], **hits[0], "also_matched": hits[1:]}
            )
    verify_ids(candidates, CANDIDATES, CANDIDATE_SHA)
    registry = _jsonl(candidates)
    manifest = {
        "schema_version": 1,
        "issue": 13796,
        "selector_version": "gold-cohort-v21.1",
        "purpose": "Research candidates for independent review",
        "source": {
            "table": "gold/chembl/target",
            "delta_table_id": TABLE_ID,
            "version": VERSION,
            "total_rows": ACTIVE + CLOSED,
            "active_rows": ACTIVE,
            "closed_rows": CLOSED,
            "active_target_class_profile_sha256": PROFILE_SHA,
            "baseline_filter": "_is_current = true AND effective_class IS NULL",
            "baseline_rows": BASELINE,
            "baseline_ids_sha256": BASELINE_SHA,
        },
        "files_sha256": {
            "source.jsonl": _sha(source),
            "candidates.jsonl": _sha(registry),
        },
        "candidate_rows": len(candidates),
        "candidate_ids_sha256": CANDIDATE_SHA,
        "id_serialization": "Unique target_id strings in lexicographic order, UTF-8, LF separator, no trailing LF",
        "jsonl_serialization": "Sorted keys, compact UTF-8 JSON, one row per LF including final LF",
        "primary_rules": dict(Counter(row["rule_id"] for row in candidates)),
        "proposed_classes": dict(Counter(row["proposed_class"] for row in candidates)),
        "multiple_rule_rows": sum(bool(row["also_matched"]) for row in candidates),
        "verification": {
            "portable": "python -m iuphar_target_class.gold_cohort",
            "physical": "python -m iuphar_target_class.gold_cohort --delta PATH_TO_GOLD_DELTA",
            "export": "python -m iuphar_target_class.gold_cohort --output-dir NEW_DIRECTORY",
        },
        "attribution": {
            "chembl": {
                "creator": "ChEMBL, EMBL-EBI",
                "source": "https://www.ebi.ac.uk/chembl/",
                "license": "https://creativecommons.org/licenses/by-sa/3.0/",
                "notice": "Target data projected and reordered from the frozen BioETL ChEMBL Gold table.",
            },
            "go": {
                "creator": "Gene Ontology Consortium and annotation contributors",
                "source": "https://geneontology.org/",
                "license": "https://creativecommons.org/licenses/by/4.0/",
                "terms_and_warranty": "https://geneontology.org/docs/go-citation-policy/",
                "notice": (
                    "GO identifiers and term labels are retained ChEMBL cross-references. "
                    "The Gold rows do not identify a GO release."
                ),
            },
            "derived_data_license": "https://creativecommons.org/licenses/by-sa/3.0/",
        },
    }
    manifest_bytes = (
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")
    return {
        SOURCE_FILENAME: source,
        "candidates.jsonl": registry,
        "manifest.json": manifest_bytes,
    }


def _export(files: dict[str, bytes], destination: Path) -> None:
    workspace = Path.cwd().resolve()
    destination = destination.resolve()
    if destination == workspace or not destination.is_relative_to(workspace):
        raise ValueError("output directory must be inside the working directory")
    if destination.exists():
        raise ValueError(f"output directory already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    # A normal sibling directory inherits the checkout ACL on Windows as well.
    staged = destination.with_name(f".{destination.name}-{uuid4().hex}")
    staged.mkdir()
    try:
        for name, content in files.items():
            (staged / name).write_bytes(content)
        staged.rename(destination)
    finally:
        if staged.exists():
            for name in files:
                (staged / name).unlink(missing_ok=True)
            staged.rmdir()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--bundle",
        default=DEFAULT_BUNDLE,
        type=Path,
        help="Directory with the frozen research artifacts",
    )
    parser.add_argument(
        "--delta",
        type=Path,
        help="Read the original Gold Delta table at the pinned version",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="Export artifacts to a new directory inside the working directory",
    )
    args = parser.parse_args(argv)
    rows = (
        from_delta(args.delta)
        if args.delta is not None
        else _projected_source(args.bundle)
    )
    files = build_bundle(rows)
    if args.output_dir:
        _export(files, args.output_dir)
    else:
        for name, expected in files.items():
            if (args.bundle / name).read_bytes() != expected:
                raise ValueError(f"Gold cohort bundle differs: {name}")
    sys.stdout.write(
        f"Gold v{VERSION}: {BASELINE} baseline, {CANDIDATES} candidates, ID SHA-256 {CANDIDATE_SHA}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

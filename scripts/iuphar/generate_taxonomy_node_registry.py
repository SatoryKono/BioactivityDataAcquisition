"""Generate the #14660 taxonomy node registry and companion reports."""

from __future__ import annotations

import argparse
import csv
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from iuphar_target_class.taxonomy_node_registry import build_registry, read_registry
from iuphar_target_class.taxonomy_node_serialize import dumps_pretty

OUT_REGISTRY = ROOT / "reports/quality/taxonomy_node_registry.json"
OUT_PATHS = ROOT / "reports/quality/taxonomy_node_paths.csv"
OUT_BINDINGS = ROOT / "reports/quality/taxonomy_catalog_bindings.csv"
OUT_JOURNAL = ROOT / "reports/quality/taxonomy_migration_journal.json"
OUT_COLLISIONS = ROOT / "reports/quality/taxonomy_collision_report.json"

PATH_FIELDS = (
    "graph_version",
    "family_id",
    "stable_id",
    "path_index",
    "full_path",
)
BINDING_FIELDS = (
    "catalog_key",
    "stable_id",
    "catalog_label",
    "status",
    "path_count",
    "vote_eligible",
)


def _atomic_write(path: Path, payload: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    if isinstance(payload, bytes):
        tmp.write_bytes(payload)
    else:
        tmp.write_text(payload, encoding="utf-8")
    os.replace(tmp, path)


def _csv_text(fieldnames: tuple[str, ...], rows: list[dict[str, object]]) -> str:
    from io import StringIO

    buffer = StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: row[key] for key in fieldnames})
    return buffer.getvalue()


def _mapping_rows(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list):
        raise TypeError("registry rows must be a list")
    rows: list[dict[str, object]] = []
    for item in value:
        if not isinstance(item, dict):
            raise TypeError("registry row must be an object")
        rows.append(item)
    return rows


def render_outputs(registry: dict[str, object]) -> dict[Path, str]:
    """Render every committed report from one registry payload."""
    return {
        OUT_REGISTRY: dumps_pretty(registry),
        OUT_PATHS: _csv_text(PATH_FIELDS, _mapping_rows(registry["paths"])),
        OUT_BINDINGS: _csv_text(
            BINDING_FIELDS,
            [
                {
                    **row,
                    "path_count": str(row["path_count"]),
                    "vote_eligible": "false",
                }
                for row in _mapping_rows(registry["catalog_bindings"])
            ],
        ),
        OUT_JOURNAL: dumps_pretty(
            {
                "graph_version": registry["graph_version"],
                "graph_sha256": registry["graph_sha256"],
                "events": registry["migration_journal"],
            }
        ),
        OUT_COLLISIONS: dumps_pretty(
            {
                "graph_version": registry["graph_version"],
                "graph_sha256": registry["graph_sha256"],
                "collisions": registry["collisions"],
                "branch_863_conflicts": registry["branch_863_conflicts"],
                "branch_863_unlabeled": registry["branch_863_unlabeled"],
                "handoff_14678": registry["handoff_14678"],
                "readback_examples": registry["readback_examples"],
            }
        ),
    }


def write_outputs(registry: dict[str, object]) -> None:
    """Write reports atomically."""
    for path, text in render_outputs(registry).items():
        _atomic_write(path, text)


def drifted_outputs(registry: dict[str, object]) -> list[str]:
    """Return committed reports that differ from the rebuilt registry."""
    read_registry(registry, expected_hash=str(registry["graph_sha256"]))
    mismatches: list[str] = []
    for path, text in render_outputs(registry).items():
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            mismatches.append(str(path.relative_to(ROOT)))
    return mismatches


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    registry = build_registry()
    if args.check:
        mismatches = drifted_outputs(registry)
        if mismatches:
            print(
                "registry artifacts drifted: " + ", ".join(mismatches),
                file=sys.stderr,
            )
            return 1
    else:
        write_outputs(registry)
    print(registry["graph_sha256"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

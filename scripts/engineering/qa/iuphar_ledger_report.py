"""Build a source-bound, non-adjudicating IUPHAR ledger evidence report."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

from bioetl.infrastructure.adapters.iuphar.supplemental_csv import (
    SupplementalRecord,
    parse_supplemental_csv,
)

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "configs/reference/iuphar/extended-v1"
SOURCES = ROOT / "configs/reference/iuphar/2026.3.1/sources/reviewed"
TARGET = "_IUPHAR_target.csv"
FAMILY = "_IUPHAR_family.csv"
OUTPUT = BASE / "ledger-source-evidence.json"


def _select_type_examples(
    name: str,
    rows: tuple[SupplementalRecord, ...],
    selected: dict[tuple[str, int], set[str]],
) -> None:
    seen: set[str] = set()
    for row in rows:
        typ = row.fields["type"]
        if row.fields["type_index"] == "3-02" and typ and typ not in seen:
            seen.add(typ)
            selected[name, row.record_number].add("3_02_type_example")


def _select_examples(
    targets: tuple[SupplementalRecord, ...],
    families: tuple[SupplementalRecord, ...],
    selected: dict[tuple[str, int], set[str]],
) -> None:
    for r in targets:
        if r.fields["target_id"] == "2351" and r.fields["HGNC_NAME"] in {
            "CALM1",
            "CALM2",
            "CALM3",
        }:
            selected[TARGET, r.record_number].add("calm_2351")
    for r in families:
        if r.fields["family_name"] == "Kinases":
            selected[FAMILY, r.record_number].add("kinases_homonym")
        if "-" in r.fields["family_id"]:
            selected[FAMILY, r.record_number].add("hyphenated_family_id")
    for n, rows in ((TARGET, targets), (FAMILY, families)):
        _select_type_examples(n, rows, selected)
    if (
        targets
        and "species" not in targets[0].fields
        and not targets[0].fields["subunit_id"]
    ):
        selected[TARGET, targets[0].record_number].add("species_component_gap_example")


def _select_mismatches(
    targets: tuple[SupplementalRecord, ...],
    families: tuple[SupplementalRecord, ...],
    selected: dict[tuple[str, int], set[str]],
) -> dict[tuple[str, int], list[SupplementalRecord]]:
    by_family = defaultdict(list)
    for family in families:
        by_family[family.fields["family_id"]].append(family)
    mismatches = defaultdict(list)
    for r in targets:
        v = r.fields
        for f in by_family[v["family_id"]]:
            if (
                v["family_id"]
                and v["type"]
                and f.fields["type"]
                and v["type"] != f.fields["type"]
            ):
                selected[TARGET, r.record_number].add("target_family_type_mismatch")
                selected[FAMILY, f.record_number].add("target_family_type_mismatch")
                mismatches[TARGET, r.record_number].append(f)
                mismatches[FAMILY, f.record_number].append(r)
    return mismatches


def build() -> dict:
    ledger = json.loads((BASE / "reviewed-inputs.json").read_bytes())
    sources = {
        n: parse_supplemental_csv((SOURCES / n).read_bytes(), n)
        for n in (TARGET, FAMILY)
    }
    if ledger["status"] != "DRAFT" or ledger["source_sha256"] != {
        n: s.sha256 for n, s in sources.items()
    }:
        raise ValueError("Ledger status or source hashes differ")
    targets, families = sources[TARGET].records, sources[FAMILY].records
    records = {n: {r.record_number: r for r in s.records} for n, s in sources.items()}
    selected: dict[tuple[str, int], set[str]] = defaultdict(set)
    _select_examples(targets, families, selected)
    mismatches = _select_mismatches(targets, families, selected)
    expected = []
    for (n, i), rules in sorted(
        selected.items(),
        key=lambda item: ((TARGET, FAMILY).index(item[0][0]), item[0][1]),
    ):
        expected.append(
            {
                "decision": "unresolved",
                "rules": sorted(rules),
                "source": n,
                "source_row": i,
                "source_sha256": sources[n].sha256,
                "record_sha256": records[n][i].sha256,
            }
        )
    if len(expected) != 158 or ledger["ledger"] != expected:
        raise ValueError("Ledger differs from deterministic selection")
    entries = []
    for entry in expected:
        n, i = entry["source"], entry["source_row"]
        row = records[n][i]
        opposite = FAMILY if n == TARGET else TARGET
        entries.append(
            {
                **entry,
                "source_fields": dict(row.fields),
                "mismatched_join_rows": [
                    {
                        "source": opposite,
                        "source_row": other.record_number,
                        "record_sha256": other.sha256,
                        "family_id": other.fields["family_id"],
                        "type": other.fields["type"],
                        "name": other.fields[
                            "target_name" if opposite == TARGET else "family_name"
                        ],
                    }
                    for other in mismatches[n, i]
                ],
            }
        )
    return {
        "artifact": "iuphar_ledger_source_evidence",
        "status": "DRAFT; all observations unresolved",
        "method": "Exact parsed CSV fields and hashes; one-based data records including blank records; record hash includes original line ending. Mismatches are exact nonempty family_id joins with unequal nonempty type strings.",
        "limitations": [
            "Source bytes and selection were checked; source truth, identity, membership, family edges, type, rejection and coverage were not independently validated.",
            "No biological adjudication or qualification is claimed. Independent evidence and owner review are needed for each proposed biological conclusion.",
            "Species is not a column in either source; an empty subunit_id does not establish absence of species or components.",
            "3-02 examples are first rows per distinct nonempty type, not exhaustive; unselected records remain unreviewed.",
            "String mismatch, homonymous names, hyphenated IDs and CALM rows alone do not resolve biological identity or source error.",
        ],
        "source_sha256": ledger["source_sha256"],
        "entry_count": len(entries),
        "entries": entries,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="compare against the saved report without writing",
    )
    args = parser.parse_args()
    result = json.dumps(build(), indent=2, ensure_ascii=False) + "\n"
    if args.check:
        if OUTPUT.read_text(encoding="utf-8") != result:
            raise SystemExit("Saved report differs from source evidence")
        print("Verified 158 source-bound ledger entries and saved report")
    else:
        OUTPUT.write_text(result, encoding="utf-8")
        print(f"Wrote {OUTPUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()

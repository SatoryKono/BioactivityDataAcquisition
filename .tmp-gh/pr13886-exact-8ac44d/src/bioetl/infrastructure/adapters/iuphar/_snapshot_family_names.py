"""Load reviewed family names bound to their supplemental source records."""

from __future__ import annotations

from iuphar_target_class.reference_annotations import FamilyName

from ._artifact_fields import text
from ._snapshot_extended_review import _provenance
from .supplemental_csv import SupplementalCsv

_FAMILY_CSV = "_IUPHAR_family.csv"


def _load_family_names(
    raw_names: list[object], hashes: dict[str, str], parsed: dict[str, SupplementalCsv]
) -> list[FamilyName]:
    names = []
    for row in raw_names:
        if not isinstance(row, dict) or set(row) != {"family_id", "name", "provenance"}:
            raise ValueError("invalid family name record")
        raw_provenance = row["provenance"]
        provenance = _provenance(raw_provenance, hashes)
        if not isinstance(raw_provenance, dict):
            raise ValueError("invalid family name provenance")
        source = text(raw_provenance, "source")
        if source != _FAMILY_CSV:
            raise ValueError("family name must refer to the pinned family source")
        number = provenance.source_row
        if not number.isascii() or not number.isdecimal() or str(int(number)) != number:
            raise ValueError("family name source row must be a positive record number")
        index = int(number) - 1
        records = parsed[source].records
        family_id, name = text(row, "family_id"), text(row, "name")
        if (
            index < 0
            or index >= len(records)
            or records[index].fields["family_id"] != family_id
            or records[index].fields["family_name"] != name
        ):
            raise ValueError("family name differs from its pinned source row")
        names.append(FamilyName(family_id, name, provenance))
    return names

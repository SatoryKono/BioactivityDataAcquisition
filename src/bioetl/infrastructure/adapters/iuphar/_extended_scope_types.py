"""Build source-qualified, taxon-scoped target type assertions."""

from __future__ import annotations

from typing import TypedDict

from iuphar_target_class.reference_catalog import Provenance, TypeAssertion


class TypeLedgerProvenance(TypedDict):
    """Provenance emitted by the verified candidate snapshot rebuild."""

    source: str
    source_sha256: str
    source_records: list[int]
    rule_version: str
    data_version: str


class TypeLedgerEntry(TypedDict):
    """One literal type entry from the verified candidate snapshot."""

    target_id: str
    family_id: str
    type: str
    Type_name: str
    type_index: str
    status: str
    provenance: TypeLedgerProvenance


def scoped_type_assertions(
    target: str,
    taxon: str,
    ledger: list[TypeLedgerEntry],
    species_origins: set[Provenance],
) -> list[TypeAssertion]:
    pairs = {
        (item["type"].strip(), item["Type_name"].strip(), item["type_index"].strip())
        for item in ledger
    }
    if len(pairs) != 1 or not all(next(iter(pairs))):
        return []
    _, type_name, type_index = next(iter(pairs))
    assertions = [
        TypeAssertion(target, type_name, type_index, taxon, "target", None, origin)
        for origin in species_origins
    ]
    for item in ledger:
        provenance = item["provenance"]
        for source_row in provenance["source_records"]:
            origin = Provenance(
                provenance["source"],
                str(source_row),
                provenance["source_sha256"],
                "self-qualification:target-type-consensus-v1",
            )
            assertions.append(
                TypeAssertion(
                    target, type_name, type_index, taxon, "target", None, origin
                )
            )
    return assertions

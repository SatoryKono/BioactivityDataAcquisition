"""Build source-qualified, taxon-scoped target type assertions."""

from __future__ import annotations

from iuphar_target_class.reference_catalog import Provenance, TypeAssertion


def scoped_type_assertions(
    target: str,
    taxon: str,
    ledger: list[dict],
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

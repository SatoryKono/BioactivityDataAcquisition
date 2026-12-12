"""Published parent-structure column vocabulary (PARENT-06).

The parent columns are additive and nullable: an ambiguous mixture keeps every
identifier null, and no parent column ever joins content hashes or entity
identity until a separate signed decision promotes the parent key.
"""

from __future__ import annotations

__all__ = [
    "PARENT_STRUCTURE_COLUMNS",
    "PARENT_STRUCTURE_COUNT_COLUMNS",
    "PARENT_STRUCTURE_METADATA_COLUMNS",
]

PARENT_STRUCTURE_COLUMNS: tuple[str, ...] = (
    "parent_isomeric_smiles",
    "parent_canonical_smiles",
    "parent_inchi",
    "parent_inchi_key",
    "parent_status",
    "parent_policy_version",
    "parent_dictionary_version",
    "parent_audit_source",
    "parent_was_neutralized",
    "parent_removed_counterions",
    "parent_removed_solvents",
    "parent_removed_water_count",
    "parent_input_source",
    "parent_warnings",
)

PARENT_STRUCTURE_COUNT_COLUMNS: tuple[str, ...] = ("parent_removed_water_count",)

PARENT_STRUCTURE_METADATA_COLUMNS: tuple[str, ...] = (
    "parent_status",
    "parent_policy_version",
    "parent_dictionary_version",
    "parent_audit_source",
    "parent_was_neutralized",
    "parent_input_source",
    "parent_warnings",
)

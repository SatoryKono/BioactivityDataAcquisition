"""Shared target classification detail column specifications."""

from __future__ import annotations

DETAIL_FIELD_SPECS: tuple[tuple[str, str], ...] = (
    ("iuphar_type_raw", "Raw IUPHAR source type. Null means not computed."),
    (
        "iuphar_source_completeness",
        "typed, family_only, source_unavailable or unannotated.",
    ),
    ("iuphar_family_ids", "Canonical JSON set of IUPHAR family ids."),
    ("iuphar_subclasses", "Canonical JSON set of IUPHAR subclasses."),
    ("iuphar_family_paths", "Canonical JSON set of {family_id, root_to_leaf}."),
    ("local_status", "Local-rule status. Null means not computed."),
    ("local_subclasses", "Canonical JSON set of local subclasses."),
    ("local_rule_ids", "Canonical JSON set of local rule ids."),
    ("effective_subclasses", "Canonical JSON set of effective subclasses."),
    ("conflict_codes", "Canonical JSON set of conflict codes."),
    ("classification_evidence_refs", "Canonical JSON struct of evidence id sets."),
)

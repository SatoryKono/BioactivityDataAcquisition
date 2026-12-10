"""Additive target entities for the opt-in IUPHAR 3.1.0 and 3.2.0 contracts."""

from __future__ import annotations

from dataclasses import dataclass

from bioetl.domain.entities.chembl_structures_foundation import Target


@dataclass(frozen=True, kw_only=True)
class TargetV31(Target):
    """Keep the legacy Target entity unchanged for off and shadow profiles."""

    iuphar_target_id: str | None = None
    iuphar_class: str | None = None
    iuphar_match_status: str | None = None
    iuphar_annotation_status: str | None = None
    local_class: str | None = None
    effective_class: str | None = None
    effective_source: str | None = None
    decision_status: str | None = None
    target_class_profile_sha256: str | None = None


@dataclass(frozen=True, kw_only=True)
class TargetV32(TargetV31):
    """Persist classifier detail without changing the nine V31 columns."""

    iuphar_type_raw: str | None = None
    iuphar_source_completeness: str | None = None
    iuphar_family_ids: str | None = None
    iuphar_subclasses: str | None = None
    iuphar_family_paths: str | None = None
    local_status: str | None = None
    local_subclasses: str | None = None
    local_rule_ids: str | None = None
    effective_subclasses: str | None = None
    conflict_codes: str | None = None
    classification_evidence_refs: str | None = None


@dataclass(frozen=True, kw_only=True)
class TargetV33(TargetV32):
    """Add the optional scalar family and type projections."""

    iuphar_family_name: str | None = None
    iuphar_family_id: str | None = None
    iuphar_type_name: str | None = None
    iuphar_type_index: str | None = None


@dataclass(frozen=True, kw_only=True)
class TargetV34(TargetV33):
    """Persist the qualified working subclass and its source separately."""

    target_working_subclass: str | None = None
    target_subgroup: str | None = None
    target_subclass_status: str | None = None
    target_subclass_evidence: str | None = None


@dataclass(frozen=True, kw_only=True)
class TargetV35(TargetV34):
    """Persist scoped EC assignments independently of the pharmacological class."""

    ec_top_level_categories: str | None = None
    ec_assignment_status: str | None = None
    ec_evidence: str | None = None


@dataclass(frozen=True, kw_only=True)
class TargetV36(TargetV35):
    """Identify the EC-derived effective subclass policy used for this row."""

    enzyme_subclass_projection_version: str | None = None


@dataclass(frozen=True, kw_only=True)
class TargetV37(TargetV35):
    """Identify the complete effective subclass projection."""

    effective_subclass_projection_version: str | None = None


@dataclass(frozen=True, kw_only=True)
class TargetV40(TargetV37):
    """Bind the effective subclass to its pinned family catalog."""

    target_subclass_family_catalog_sha256: str | None = None


__all__ = [
    "TargetV31",
    "TargetV32",
    "TargetV33",
    "TargetV34",
    "TargetV35",
    "TargetV36",
    "TargetV37",
    "TargetV40",
]

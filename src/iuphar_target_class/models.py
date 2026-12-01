"""Typed records for one target row and its evidence.

Derived classification fields stay null on ``invalid_input``. Local fields are
allowed only as empty values when ``local_status`` is ``not_supported``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

EXTENDED_RESULT_FIELDS = frozenset(
    {
        "iuphar_family_name",
        "iuphar_family_id",
        "iuphar_type_name",
        "iuphar_type_index",
        "family_scope",
        "type_scope",
        "accepted_annotation_ids",
    }
)


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """One component diagnostic. Errors stay here instead of an empty result."""

    code: str
    level: str
    message: str
    evidence_id: str | None = None


@dataclass(frozen=True, slots=True)
class EcNumber:
    """A parsed EC token. Partial numbers are not expanded or dropped."""

    raw: str
    valid: bool
    depth: int | None
    confirmed_levels: tuple[str, ...]
    category_name: str | None
    diagnostic: str | None


@dataclass(frozen=True, slots=True)
class RunProvenance:
    """Technical origin of one run. Unapproved versions stay null."""

    snapshot_id: str
    normalization_version: str | None
    rules_version: str | None
    schema_version: str | None
    retrieved_at: str
    run_started_at: str
    # RF-002 matching pin; None only for pre-binding kernel fixtures.
    matching_policy_version: str | None = None


@dataclass(frozen=True, slots=True)
class RawTargetRow:
    """One input row before normalization. Values are the original text."""

    input_row_id: str
    fields: dict[str, str | None]
    target_kind: str | None = None


@dataclass(frozen=True, slots=True)
class GlueFixture:
    """A proven glued identifier. The value is not repaired."""

    field: str
    original: str
    signs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ScopedIdentifier:
    """An input token and its source-defined scope, without inferred aliases."""

    raw_token: str
    namespace: str
    origin_group: str
    multiplicity_role: str
    species_scope: str | None = None
    entity_scope: str | None = None
    component_scope: str | None = None
    source_field: str | None = None
    source_record: str | None = None
    source_hash: str | None = None


@dataclass(frozen=True, slots=True)
class ValidatedInput:
    """Normalization output. Original text stays beside the normalized value."""

    input_row_id: str
    raw_fields: Mapping[str, str | None]
    normalized_fields: Mapping[str, str | None]
    target_id: str | None
    uniprot_accessions: tuple[str, ...]
    gene_symbol: str | None
    gene_id: str | None
    organism: str | None
    isoform_suffix: str | None
    isoform_id: str | None
    name: str | None
    synonyms: tuple[str, ...]
    keywords: tuple[str, ...]
    predicted_l1: str | None
    predicted_l2: str | None
    ec_raw: str | None
    ec_numbers: tuple[EcNumber, ...]
    target_kind: str | None
    taxon: str | None
    catalog_status: str | None
    input_validation_status: str
    input_errors: tuple[str, ...]
    diagnostics: tuple[Diagnostic, ...]
    row_sha256: str
    provenance: RunProvenance
    # RF-002: diagnostic-only UniProt xrefs; defaults keep legacy call sites valid.
    auxiliary_uniprot_accessions: tuple[str, ...] = ()
    equivalent_uniprot_accessions: tuple[str, ...] = ()
    ensembl_gene_ids: tuple[str, ...] = ()
    entrez_gene_ids: tuple[str, ...] = ()
    approved_hgnc_symbols: tuple[str, ...] = ()
    gene_names: tuple[str, ...] = ()
    scoped_identifiers: tuple[ScopedIdentifier, ...] = ()
    # EX-004: absent / present / unavailable; never collapse unavailable into absent.
    ec_input_state: str = "absent"
    # Canonical JSON of IdentityChannel records when the extended input is used.
    identity_channels_json: str | None = None

    def __post_init__(self) -> None:
        """Detach read-only field snapshots from caller-owned dictionaries."""
        object.__setattr__(self, "raw_fields", MappingProxyType(dict(self.raw_fields)))
        object.__setattr__(
            self, "normalized_fields", MappingProxyType(dict(self.normalized_fields))
        )
        for name in (
            "ensembl_gene_ids",
            "entrez_gene_ids",
            "approved_hgnc_symbols",
            "gene_names",
            "scoped_identifiers",
        ):
            object.__setattr__(self, name, tuple(getattr(self, name)))


@dataclass(frozen=True, slots=True)
class Evidence:
    """One child-table evidence record."""

    evidence_id: str
    input_row_id: str
    evidence_type: str
    source_id: str
    content: str
    run_id: str = ""


@dataclass(frozen=True, slots=True)
class MatchResult:
    """Matching output. ``matched`` requires a target id."""

    match_status: str | None
    matched_target_id: str | None
    candidate_target_ids: tuple[str, ...]
    match_method: tuple[str, ...]
    match_evidence_ids: tuple[str, ...]
    diagnostics: tuple[Diagnostic, ...] = ()
    accepted_annotation_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "accepted_annotation_ids", tuple(self.accepted_annotation_ids)
        )


@dataclass(frozen=True, slots=True)
class ProviderAnnotation:
    """Raw provider payload plus the fields the direct layer may read."""

    target_id: str | None
    type_raw: str | None
    family_ids: tuple[str, ...]
    payload_sha256: str | None
    taxon: str | None
    raw_payload: str | None
    iuphar_family_name: str | None = None
    iuphar_family_id: str | None = None
    iuphar_type_name: str | None = None
    iuphar_type_index: str | None = None
    family_scope: str | None = None
    type_scope: str | None = None
    accepted_annotation_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "accepted_annotation_ids", tuple(self.accepted_annotation_ids)
        )


@dataclass(frozen=True, slots=True)
class LocalInference:
    """Local layer. ``not_supported`` keeps the class empty."""

    local_status: str | None
    local_class: str | None
    local_subclasses: tuple[str, ...]
    local_rule_ids: tuple[str, ...]
    local_evidence_ids: tuple[str, ...]
    ec_categories: tuple[str, ...] = ()
    multiple_ec_categories: bool = False
    local_candidates: tuple[str, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()
    local_rules_by_evidence: tuple[tuple[str, tuple[str, ...]], ...] = ()
    supported_evidence_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ClassificationResult:
    """Final row. List fields are tuples; null means a scalar was not computed."""

    input_row_id: str
    snapshot_id: str
    input_validation_status: str
    input_errors: tuple[str, ...]
    match_status: str | None
    matched_target_id: str | None
    candidate_target_ids: tuple[str, ...]
    iuphar_annotation_status: str | None
    iuphar_class: str | None
    iuphar_subclass: str | None
    iuphar_class_candidates: tuple[str, ...]
    iuphar_type_raw: str | None
    iuphar_mapping_rule_id: str | None
    iuphar_mapping_version: str | None
    local_status: str | None
    local_class: str | None
    local_subclasses: tuple[str, ...]
    local_rule_ids: tuple[str, ...]
    effective_class: str | None
    effective_subclasses: tuple[str, ...]
    effective_source: str | None
    decision_status: str | None
    conflict_codes: tuple[str, ...]
    match_evidence_ids: tuple[str, ...]
    local_evidence_ids: tuple[str, ...]
    row_sha256: str
    provenance: RunProvenance
    diagnostics: tuple[Diagnostic, ...] = ()
    iuphar_family_name: str | None = None
    iuphar_family_id: str | None = None
    iuphar_type_name: str | None = None
    iuphar_type_index: str | None = None
    family_scope: str | None = None
    type_scope: str | None = None
    accepted_annotation_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "accepted_annotation_ids", tuple(self.accepted_annotation_ids)
        )

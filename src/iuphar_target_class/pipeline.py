"""Indexed, offline orchestration for target-class stages 0–3."""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Literal

from .bioetl_input import target_gene_aliases
from .ec_reconciliation import (
    has_reported_ec_without_selection,
    reconciliation_has_only_valid_tokens,
)
from .effective_policy import (
    CHANNEL_PRIORITY_RULE,
    CLASS_REVIEW_RULES_VERSIONS,
    EFFECTIVE_CLASS_REVIEW_RULES_VERSIONS,
    EXCHANGER_CLASS,
    ION_CHANNEL,
    KEYWORD_CLASS_RULE,
    REVIEWED_CLASS_RULE,
    TRANSCRIPTION_FACTOR_CLASS,
    WORKING_SUBCLASS_REVIEW_RULES_VERSIONS,
    activity_name_objection,
    allows_catalytic_name_fallback,
    class_review_objection,
    ec_categories,
    name_keyword_class,
    select_channel_priority,
    select_ec_class,
    select_keyword_class,
    select_reviewed_class,
)
from .enzyme_subclasses import (
    ENZYME_SUBCLASS_RULE,
    reviewed_enzyme_class,
    reviewed_multifunctional_form,
)
from .evidence import (
    ContractDefect,
    EvidenceDraft,
    EvidenceTable,
    build_evidence_table,
    require_class_chain,
)
from .gold_family_policy import GoldFamilyApproval, decide_gold_family
from .gtopdb_2026_3_1 import FAMILY_ROWS
from .hierarchy import (
    FamilyNode,
    HierarchyResult,
    allowed_subclass_vocabulary,
    hierarchy_for_graph_defect,
    is_synthetic_local_family_id,
    normalize_provider_class,
    validate_family_graph,
)
from .identifier_normalization import (
    approved_symbol_key,
    decode_token_escapes,
    normalize_text,
    parse_ensembl_gene,
    parse_entrez_gene,
)
from .identifier_roles import (
    ANCHOR_PRIORITY_POLICIES,
    EC_EFFECTIVE_POLICIES,
    EXCHANGER_POLICY_VERSION,
    EXTENDED_POLICY_VERSION,
    GOLD_FAMILY_POLICY_VERSION,
    RANKED_CLASS_POLICIES,
    REVIEWED_CLASS_POLICIES,
    TRANSCRIPTION_FACTOR_POLICIES,
    normalize_hgnc_ids,
)
from .identity_channels import channels_from_json, synonym_allowed_for_ec_state
from .iuphar_mapping import approved_class_mappings, approved_subclass_mappings
from .local_layer import apply_local, predictions_from_row
from .matching import (
    ENSEMBL_GENE,
    ENTREZ_GENE,
    EXACT_NAME,
    EXACT_SYNONYM,
    GENE_NAME,
    HGNC,
    HGNC_NAME,
    METHOD_ORDER,
    UNIPROT,
    Candidate,
    CatalogTarget,
    MatchQuery,
    _extended_hgnc_name_values,
    _target_hgnc_name_values,
    collect_candidates,
    validate_identity,
)
from .models import (
    ClassificationResult,
    Diagnostic,
    GlueFixture,
    LocalInference,
    MatchResult,
    ProviderAnnotation,
    RawTargetRow,
    RunProvenance,
    ValidatedInput,
)
from .normalization import isolated_invalid_result, normalize_missing, validate_input
from .policy import (
    GRAPH_MAX_DEPTH,
    GRAPH_MAX_VISITED_NODES,
    local_evidence_content,
    local_rules,
    validate_rules,
)
from .primary_component import project_primary_component
from .reference_annotations import (
    AcceptedReference,
    ExactScopeReference,
    ReferenceProjection,
    resolve_reference_annotations,
    resolve_reference_projection,
    validate_exact_scope_projection,
    validate_reference_projection,
)
from .reference_catalog import ReferenceCatalog, Scope, SearchResult
from .resolution import Resolution, ResolutionInput, select_effective_class
from .reviewed_classes import ReviewedClass, ReviewKey
from .reviewed_enzyme_evidence import ReviewedEnzymeEvidence


@dataclass(frozen=True, slots=True)
class IndexedSnapshot:
    """Immutable read projection for one fixed snapshot and mapping release."""

    snapshot_id: str
    mapping_version: str
    complete: bool
    catalog: tuple[CatalogTarget, ...]
    lookup: Mapping[tuple[str, str], tuple[int, ...]]
    annotations: Mapping[str, ProviderAnnotation]
    families: Mapping[str, tuple[FamilyNode, ...]]
    type_to_class: Mapping[str, str]
    family_to_class: Mapping[str, str]
    identifier_catalog: frozenset[str]
    complex_ids: frozenset[str]
    species_annotations: Mapping[tuple[str, str], ProviderAnnotation] = field(
        default_factory=dict
    )
    admission_complete: bool | None = None
    type_to_subclass: Mapping[str, str] = field(default_factory=dict)
    family_to_subclass: Mapping[str, str] = field(default_factory=dict)
    graph_defect: Diagnostic | None = None
    reviewed_classes: Mapping[ReviewKey, ReviewedClass] = field(default_factory=dict)
    reviewed_anchors: Mapping[tuple[str, str, str, str], str] = field(
        default_factory=dict
    )
    official_species: frozenset[str] | None = None
    accepted_reference: AcceptedReference | None = None
    reference_catalog: ReferenceCatalog | None = None

    gold_family_approvals: frozenset[GoldFamilyApproval] = frozenset()

    def __post_init__(self) -> None:
        """Copy every mapping so a later edit of the caller's dict is ignored."""
        object.__setattr__(
            self, "gold_family_approvals", frozenset(self.gold_family_approvals)
        )
        object.__setattr__(self, "lookup", _frozen_lookup(self.lookup))
        object.__setattr__(self, "annotations", _frozen_annotations(self.annotations))
        object.__setattr__(self, "families", _frozen_families(self.families))
        object.__setattr__(self, "type_to_class", _frozen_strings(self.type_to_class))
        object.__setattr__(
            self, "family_to_class", _frozen_strings(self.family_to_class)
        )
        object.__setattr__(
            self, "species_annotations", _frozen_species(self.species_annotations)
        )
        object.__setattr__(
            self, "type_to_subclass", _frozen_strings(self.type_to_subclass)
        )
        object.__setattr__(
            self, "family_to_subclass", _frozen_strings(self.family_to_subclass)
        )
        decisions = dict(self.reviewed_classes)
        if any(key != decision.key for key, decision in decisions.items()):
            raise ValueError("reviewed class key differs from its identity")
        object.__setattr__(self, "reviewed_classes", MappingProxyType(decisions))
        object.__setattr__(
            self, "reviewed_anchors", MappingProxyType(dict(self.reviewed_anchors))
        )

    def reference_shortlist(
        self, scope: Scope, value: str, *, stable_id: bool = False
    ) -> SearchResult | None:
        """Search exact typed scope independently of the legacy matcher.

        None means no reference catalog was supplied, not a complete empty search.
        The caller must not interpret this preliminary shortlist as a policy decision.
        """
        if self.reference_catalog is None:
            return None
        return self.reference_catalog.search(scope, value, stable_id=stable_id)

    def with_isolated_reference(self, catalog: ReferenceCatalog) -> IndexedSnapshot:
        """Attach a raw reference without treating its species as approved."""
        if self.complete or self.admission_complete is not False:
            raise ValueError("raw references require an incomplete isolated snapshot")
        return IndexedSnapshot(
            snapshot_id=self.snapshot_id,
            mapping_version=self.mapping_version,
            complete=self.complete,
            catalog=self.catalog,
            lookup=self.lookup,
            annotations=self.annotations,
            families=self.families,
            type_to_class=self.type_to_class,
            family_to_class=self.family_to_class,
            identifier_catalog=self.identifier_catalog,
            complex_ids=self.complex_ids,
            species_annotations=self.species_annotations,
            admission_complete=self.admission_complete,
            type_to_subclass=self.type_to_subclass,
            family_to_subclass=self.family_to_subclass,
            graph_defect=self.graph_defect,
            reviewed_classes=self.reviewed_classes,
            reviewed_anchors=self.reviewed_anchors,
            official_species=frozenset(),
            accepted_reference=self.accepted_reference,
            reference_catalog=catalog,
        )

    @classmethod
    def from_approved_gtopdb(
        cls,
        *,
        snapshot_id: str,
        release: str,
        complete: bool,
        catalog: tuple[CatalogTarget, ...],
        annotations: Mapping[str, ProviderAnnotation],
        complex_ids: frozenset[str] = frozenset(),
        species_annotations: Mapping[tuple[str, str], ProviderAnnotation] | None = None,
        admission_complete: bool | None = None,
        reviewed_classes: Mapping[ReviewKey, ReviewedClass] | None = None,
    ) -> IndexedSnapshot:
        """Bind a frozen provider snapshot to the exact approved release.

        The full pinned family graph is admitted before the snapshot exists.
        A cycle, a missing parent, or a root distance above the limit blocks
        the snapshot, including a branch that no requested target uses.
        """
        types, families = approved_class_mappings(release)
        type_sub, family_sub = approved_subclass_mappings(release)
        nodes = tuple(
            FamilyNode(str(family), tuple(map(str, parents)), source_type)
            for family, source_type, parents in FAMILY_ROWS
        )
        snapshot = cls.build(
            snapshot_id=snapshot_id,
            mapping_version=release,
            complete=complete,
            catalog=catalog,
            annotations=annotations,
            family_nodes=nodes,
            type_to_class=types,
            family_to_class=families,
            type_to_subclass=type_sub,
            family_to_subclass=family_sub,
            complex_ids=complex_ids,
            species_annotations=species_annotations,
            admission_complete=admission_complete,
        )
        if snapshot.graph_defect is not None:
            raise ValueError(
                "approved family graph is not admitted: "
                + snapshot.graph_defect.message
            )
        return (
            replace(snapshot, reviewed_classes=reviewed_classes)
            if reviewed_classes
            else snapshot
        )

    @classmethod
    def build(
        cls,
        *,
        snapshot_id: str,
        mapping_version: str,
        complete: bool,
        catalog: tuple[CatalogTarget, ...],
        annotations: Mapping[str, ProviderAnnotation],
        family_nodes: tuple[FamilyNode, ...],
        type_to_class: Mapping[str, str],
        family_to_class: Mapping[str, str],
        type_to_subclass: Mapping[str, str] | None = None,
        family_to_subclass: Mapping[str, str] | None = None,
        complex_ids: frozenset[str] = frozenset(),
        species_annotations: Mapping[tuple[str, str], ProviderAnnotation] | None = None,
        admission_complete: bool | None = None,
    ) -> IndexedSnapshot:
        """Index all channels once and verify recorded provider payload hashes."""
        lookup, families = _snapshot_indexes(catalog, family_nodes)
        _validate_provider_payloads(annotations)
        scoped = dict(species_annotations or {})
        _validate_species_payloads(scoped)
        admission = validate_family_graph(
            family_nodes,
            (),
            max_depth=GRAPH_MAX_DEPTH,
            max_visited_nodes=GRAPH_MAX_VISITED_NODES,
        )
        return cls(
            snapshot_id,
            mapping_version,
            complete,
            catalog,
            MappingProxyType({key: tuple(value) for key, value in lookup.items()}),
            MappingProxyType(dict(annotations)),
            MappingProxyType({key: tuple(value) for key, value in families.items()}),
            MappingProxyType(dict(type_to_class)),
            MappingProxyType(dict(family_to_class)),
            frozenset(
                value
                for (kind, value), _ in lookup.items()
                if kind in {"id", "uniprot", "hgnc", "gene_id", "gene_symbol"}
            ),
            complex_ids,
            MappingProxyType(scoped),
            admission_complete,
            MappingProxyType(dict(type_to_subclass or {})),
            MappingProxyType(dict(family_to_subclass or {})),
            admission,
        )


def _frozen_lookup(
    mapping: Mapping[tuple[str, str], tuple[int, ...]],
) -> Mapping[tuple[str, str], tuple[int, ...]]:
    return MappingProxyType({key: tuple(value) for key, value in mapping.items()})


def _frozen_families(
    mapping: Mapping[str, tuple[FamilyNode, ...]],
) -> Mapping[str, tuple[FamilyNode, ...]]:
    return MappingProxyType({key: tuple(value) for key, value in mapping.items()})


def _frozen_strings(mapping: Mapping[str, str]) -> Mapping[str, str]:
    return MappingProxyType(dict(mapping))


def _frozen_annotations(
    mapping: Mapping[str, ProviderAnnotation],
) -> Mapping[str, ProviderAnnotation]:
    return MappingProxyType(dict(mapping))


def _frozen_species(
    mapping: Mapping[tuple[str, str], ProviderAnnotation],
) -> Mapping[tuple[str, str], ProviderAnnotation]:
    return MappingProxyType(dict(mapping))


def _snapshot_indexes(
    catalog: tuple[CatalogTarget, ...], family_nodes: tuple[FamilyNode, ...]
) -> tuple[dict[tuple[str, str], list[int]], dict[str, list[FamilyNode]]]:
    """Retain source order inside each channel and family bucket."""
    lookup: dict[tuple[str, str], list[int]] = defaultdict(list)
    families: dict[str, list[FamilyNode]] = defaultdict(list)
    for index, record in enumerate(catalog):
        for pair in set(_channels(record)):
            lookup[pair].append(index)
    for node in family_nodes:
        families[node.family_id].append(node)
    return lookup, families


def _validate_provider_payloads(annotations: Mapping[str, ProviderAnnotation]) -> None:
    """Validate identity only after requiring the frozen payload and digest."""
    for key, value in annotations.items():
        if not value.raw_payload or not value.payload_sha256:
            raise ValueError("missing frozen provider payload or digest")
        actual = hashlib.sha256(value.raw_payload.encode()).hexdigest()
        if value.target_id != key or value.payload_sha256 != actual:
            raise ValueError("provider record identity or digest mismatch")


def _validate_species_payloads(
    annotations: Mapping[tuple[str, str], ProviderAnnotation],
) -> None:
    for (target_id, taxon), annotation in annotations.items():
        if annotation.taxon != taxon:
            raise ValueError("provider annotation belongs to another species")
        _validate_provider_payloads({target_id: annotation})


def _annotation(
    snapshot: IndexedSnapshot, target_id: str, taxon: str | None
) -> ProviderAnnotation | None:
    if snapshot.species_annotations:
        return snapshot.species_annotations.get((target_id, taxon or ""))
    return snapshot.annotations.get(target_id)


def _species_match(
    row: ValidatedInput, match: MatchResult, snapshot: IndexedSnapshot
) -> tuple[MatchResult, ProviderAnnotation | None]:
    key = match.matched_target_id
    if key is None or not snapshot.species_annotations or row.taxon is not None:
        return match, _annotation(snapshot, key or "", row.taxon)
    taxa = _variant_taxa(row, snapshot, key)
    if len(taxa) == 1:
        return match, _annotation(snapshot, key, next(iter(taxa)))
    return replace(
        match,
        match_status="insufficient_input",
        matched_target_id=None,
        diagnostics=(
            *match.diagnostics,
            Diagnostic(
                "species_identity_required",
                "warning",
                "provider identity has several species variants",
            ),
        ),
    ), None


def _variant_taxa(
    row: ValidatedInput, snapshot: IndexedSnapshot, key: str
) -> set[str | None]:
    variants = [item for item in snapshot.catalog if item.target_id == key]
    if row.uniprot_accessions:
        variants = [
            item
            for item in variants
            if set(item.uniprot_ids).intersection(row.uniprot_accessions)
        ]
    return {item.species for item in variants}


def _missing_variant(row: ValidatedInput, snapshot: IndexedSnapshot) -> bool:
    explicit = [item for item in snapshot.catalog if item.target_id == row.target_id]
    return bool(explicit) and not any(item.species == row.taxon for item in explicit)


def _scope_match(
    row: ValidatedInput, match: MatchResult, snapshot: IndexedSnapshot
) -> MatchResult:
    """A provider ID cannot establish coverage for a missing species variant."""
    if not snapshot.species_annotations or row.taxon is None:
        return match
    if (
        row.provenance.matching_policy_version
        in {*REVIEWED_CLASS_POLICIES, EXTENDED_POLICY_VERSION}
        and match.match_status == "identity_conflict"
    ):
        return match
    if snapshot.official_species is not None:
        if (match.matched_target_id, row.taxon) in snapshot.species_annotations:
            return match
        species = snapshot.official_species
    else:
        species = frozenset(taxon for _, taxon in snapshot.species_annotations)
    missing_variant = _missing_variant(row, snapshot)
    outside_species = row.taxon not in species
    if outside_species or (not snapshot.complete and missing_variant):
        return MatchResult(
            match_status="source_unavailable",
            matched_target_id=None,
            candidate_target_ids=match.candidate_target_ids,
            match_method=match.match_method,
            match_evidence_ids=match.match_evidence_ids,
            diagnostics=(
                *match.diagnostics,
                Diagnostic(
                    "unsupported_taxon"
                    if outside_species
                    and row.provenance.matching_policy_version in EC_EFFECTIVE_POLICIES
                    else "source_unavailable",
                    "warning",
                    "requested species identity is outside verified matching coverage",
                ),
            ),
        )
    return match


@dataclass(frozen=True, slots=True)
class CandidateRow:
    input_row_id: str
    target_id: str
    match_method: str


@dataclass(frozen=True, slots=True)
class RowResult:
    validated: ValidatedInput
    result: ClassificationResult
    evidence: EvidenceTable
    candidates: tuple[CandidateRow, ...]
    direct: HierarchyResult | None = None
    local: LocalInference | None = None
    annotation: ProviderAnnotation | None = None
    match_methods: tuple[str, ...] = ()
    provider_release: str | None = None
    reference_projection: ReferenceProjection | None = None


@dataclass(frozen=True, slots=True)
class ComponentRow:
    input_row_id: str
    component_id: str
    iuphar_type_raw: str | None
    iuphar_class: str | None
    annotation_status: str
    payload_sha256: str | None = None


@dataclass(frozen=True, slots=True)
class BatchResult:
    status: str
    rows: tuple[RowResult, ...]
    diagnostics: tuple[tuple[str, Diagnostic], ...]
    metrics: Mapping[str, int]
    components: tuple[ComponentRow, ...] = ()


def _channels(row: CatalogTarget) -> tuple[tuple[str, str], ...]:
    text_values = (*row.names, *row.synonyms, *(row.full_names or ()))
    # Keep legacy raw keys separate; extended searches use both raw canonical
    # values and this auxiliary bucket for values needing normalization.
    return (
        ("id", row.target_id),
        *(("uniprot", value) for value in row.uniprot_ids),
        *(("hgnc", value) for value in row.hgnc_ids),
        *(
            ("hgnc_name", approved_symbol_key(value))
            for value in _target_hgnc_name_values(row)
        ),
        *(("ensembl_gene", value) for value in row.ensembl_gene_ids),
        *(("entrez_gene", value) for value in row.entrez_gene_ids),
        *(("gene_name", normalize_text(value)) for value in row.gene_names),
        *(("text", value) for value in text_values),
        *(
            ("text_normalized", normalized)
            for value in text_values
            if (normalized := normalize_text(value)) != value
        ),
        *(("gene_id", row.gene_id) for _ in (0,) if row.gene_id),
        *(("gene_symbol", row.gene_symbol) for _ in (0,) if row.gene_symbol),
    )


def _shortlist(query: MatchQuery, ctx: IndexedSnapshot) -> tuple[CatalogTarget, ...]:
    # Legacy policy still reports candidate evidence for unsupported channels;
    # collecting those rows must not turn the fail-closed result into a match.
    hgnc_names = (
        _extended_hgnc_name_values(query)
        if query.extended_policy
        else query.approved_hgnc_symbols
    )
    hgnc_name_keys = tuple(
        ("hgnc_name", approved_symbol_key(value)) for value in hgnc_names
    )
    text_values = (*query.synonyms, *((query.name,) if query.name is not None else ()))
    text_keys = (
        tuple(
            (kind, normalize_text(value))
            for value in text_values
            for kind in ("text", "text_normalized")
        )
        if query.extended_policy
        else tuple(("text", value) for value in text_values)
    )
    keys = (
        ("id", query.target_id),
        ("gene_id", query.gene_id),
        ("gene_symbol", query.gene_symbol),
        *text_keys,
        *(("uniprot", value) for value in query.uniprot_ids),
        *(("hgnc", value) for value in query.hgnc_ids),
        *hgnc_name_keys,
        *(("ensembl_gene", value) for value in query.ensembl_gene_ids),
        *(("entrez_gene", value) for value in query.entrez_gene_ids),
        *(("gene_name", normalize_text(value)) for value in query.gene_names),
    )
    indexes = {i for k, v in keys if v is not None for i in ctx.lookup.get((k, v), ())}
    return tuple(ctx.catalog[i] for i in sorted(indexes))


def _conflict_catalog(
    shortlist: tuple[CatalogTarget, ...], ctx: IndexedSnapshot
) -> tuple[CatalogTarget, ...]:
    """Keep every species variant of a shortlisted IUPHAR id visible to conflicts."""
    ids = {row.target_id for row in shortlist}
    if not ids:
        return shortlist
    return tuple(row for row in ctx.catalog if row.target_id in ids)


def _auxiliary_diagnostic_catalog(
    query: MatchQuery,
    identity_catalog: tuple[CatalogTarget, ...],
    ctx: IndexedSnapshot,
) -> tuple[CatalogTarget, ...]:
    """Resolve auxiliary UniProt rows without admitting them to identity channels.

    RF-002: primary shortlist omits auxiliary xrefs on purpose. Diagnostics still
    need those catalog rows so a same-species hit becomes
    ``auxiliary_uniprot_divergence`` rather than a false
    ``unknown_auxiliary_uniprot``.
    """
    if not query.auxiliary_uniprot_ids:
        return identity_catalog
    indexes = {
        index
        for accession in query.auxiliary_uniprot_ids
        for index in ctx.lookup.get(("uniprot", accession), ())
    }
    if not indexes:
        return identity_catalog
    # An ID can have several species or accession variants.  Suppressing by
    # target ID loses diagnostic evidence from a different variant of that ID.
    seen = set(identity_catalog)
    extras = tuple(
        ctx.catalog[index]
        for index in sorted(indexes)
        if ctx.catalog[index] not in seen
    )
    if not extras:
        return identity_catalog
    return (*identity_catalog, *extras)


def _ancestor_records(
    ctx: IndexedSnapshot, ids: tuple[str, ...]
) -> tuple[FamilyNode, ...]:
    seen: set[str] = set()
    pending = list(ids)
    records: list[FamilyNode] = []
    while pending and len(seen) <= GRAPH_MAX_VISITED_NODES:
        key = pending.pop()
        if key in seen:
            continue
        seen.add(key)
        if is_synthetic_local_family_id(key):
            continue
        nodes = ctx.families.get(key, ())
        records.extend(nodes)
        pending.extend(parent for node in nodes for parent in node.parent_ids)
    return tuple(records)


def _direct(
    ctx: IndexedSnapshot,
    annotation: ProviderAnnotation | None,
) -> HierarchyResult | None:
    if annotation is None:
        return None
    type_name = annotation.type_raw.strip().lower() if annotation.type_raw else None
    if ctx.graph_defect is not None:
        return hierarchy_for_graph_defect(
            ctx.graph_defect,
            type_name=type_name,
            type_to_class=ctx.type_to_class,
            type_to_subclass=ctx.type_to_subclass,
        )
    return normalize_provider_class(
        type_name=type_name,
        family_ids=annotation.family_ids,
        nodes=_ancestor_records(ctx, annotation.family_ids),
        type_to_class=ctx.type_to_class,
        family_to_class=ctx.family_to_class,
        type_to_subclass=ctx.type_to_subclass,
        family_to_subclass=ctx.family_to_subclass,
    )


def _evidence(
    row: ValidatedInput,
    match: MatchResult,
    hits: tuple[Candidate, ...],
    annotation: ProviderAnnotation | None,
    direct: HierarchyResult | None,
    local: LocalInference,
    *,
    run_id: str,
    rule_id: str | None,
    mapping_version: str,
    policy_evidence: EvidenceDraft | None,
    reviewed_evidence: tuple[EvidenceDraft, ...] = (),
) -> EvidenceTable:
    draft = [
        EvidenceDraft(
            row.input_row_id, "match", hit.target_id, hit.match_method, "match"
        )
        for hit in hits
    ]
    for role, values in (
        ("primary_uniprot", row.uniprot_accessions),
        ("equivalent_uniprot", row.equivalent_uniprot_accessions),
        ("auxiliary_uniprot", row.auxiliary_uniprot_accessions),
    ):
        for accession in values:
            draft.append(
                EvidenceDraft(
                    row.input_row_id,
                    "match",
                    role,
                    accession,
                    "match",
                )
            )
    if annotation is not None and match.matched_target_id and annotation.raw_payload:
        draft.append(
            EvidenceDraft(
                row.input_row_id,
                "iuphar_raw",
                match.matched_target_id,
                annotation.raw_payload,
                "match",
            )
        )
    if rule_id and direct and match.matched_target_id:
        draft.append(
            EvidenceDraft(
                row.input_row_id,
                "iuphar_mapping",
                match.matched_target_id,
                f"{mapping_version}:{rule_id}:{direct.proof}",
                "match",
            )
        )
    rules_for_evidence = dict(local.local_rules_by_evidence)
    draft.extend(
        EvidenceDraft(
            row.input_row_id,
            "local_rule",
            hashlib.sha256(ref.encode()).hexdigest(),
            local_evidence_content(ref, rules_for_evidence[ref]),
            "local",
        )
        for ref in local.local_evidence_ids
    )
    if policy_evidence is not None:
        draft.append(policy_evidence)
    draft.extend(reviewed_evidence)
    return build_evidence_table(tuple(draft), run_id=run_id)


def _reviewed_anchor_evidence(
    row: ValidatedInput, match: MatchResult, snapshot: IndexedSnapshot
) -> tuple[EvidenceDraft, ...]:
    if not (match.matched_target_id and row.taxon and snapshot.reviewed_anchors):
        return ()
    hgnc_ids = _row_hgnc_ids(row, _source_business(row)) if row.taxon == "9606" else ()
    return tuple(
        EvidenceDraft(
            row.input_row_id,
            "match",
            "reviewed_supplement",
            f"{method}:{value}:{reference}",
            "match",
        )
        for method, values in ((UNIPROT, row.uniprot_accessions), (HGNC, hgnc_ids))
        for value in values
        if (
            reference := snapshot.reviewed_anchors.get(
                (match.matched_target_id, row.taxon, method, value)
            )
        )
    )


def _validate_target_reference(
    row: ValidatedInput,
    snapshot: IndexedSnapshot,
    extended_reference: ExactScopeReference | None,
    require_extended_reference: bool,
) -> None:
    if row.provenance.snapshot_id != snapshot.snapshot_id:
        raise ValueError("row provenance does not match snapshot")
    if (
        require_extended_reference or row.provenance.schema_version == "3.3.0"
    ) and extended_reference is None:
        raise ValueError("extended reference is required")
    if (
        extended_reference is not None
        and extended_reference.snapshot_id != snapshot.snapshot_id
    ):
        raise ValueError("extended reference snapshot does not match")


def classify_target(
    row: ValidatedInput,
    *,
    snapshot: IndexedSnapshot,
    run_id: str,
    extended_reference: ExactScopeReference | None = None,
    require_extended_reference: bool = False,
    reviewed_enzyme_evidence: ReviewedEnzymeEvidence | None = None,
) -> RowResult:
    """Orchestrate one normalized row without turning component errors into absence."""
    _validate_target_reference(
        row, snapshot, extended_reference, require_extended_reference
    )
    if row.input_validation_status == "invalid_input":
        return RowResult(
            row,
            isolated_invalid_result(row),
            build_evidence_table((), run_id=run_id),
            (),
        )
    query = _match_query(row, snapshot)
    subset = _shortlist(query, snapshot)
    hits = collect_candidates(query, subset)
    identity_catalog = _conflict_catalog(subset, snapshot)
    match = validate_identity(
        query,
        identity_catalog,
        hits,
        snapshot_complete=snapshot.complete,
        auxiliary_catalog=_auxiliary_diagnostic_catalog(
            query, identity_catalog, snapshot
        ),
    )
    match = _scope_match(row, match, snapshot)
    hits = _publication_hits(query, subset, hits, match)
    match = _match_complex_target(row, match, snapshot)
    match, annotation = _species_match(row, match, snapshot)
    # Confirmed taxon must be established before reference projection so family
    # / type scope uses the same organism as the match decision (Codex P2).
    if (
        match.match_status == "matched"
        and annotation is not None
        and annotation.taxon
        and row.taxon is None
    ):
        row = replace(row, taxon=annotation.taxon)
    reference_projection = None
    if snapshot.accepted_reference is not None:
        candidates = _reference_candidates(query, match)
        reference_projection = resolve_reference_annotations(
            candidates,
            snapshot.accepted_reference,
            taxon=row.taxon,
            entity="target",
        )
        validate_reference_projection(reference_projection, snapshot.accepted_reference)
    direct = _direct(snapshot, annotation)
    output = _complete(
        row,
        snapshot,
        run_id,
        hits,
        match,
        annotation,
        direct,
        reference_projection,
        reviewed_enzyme_evidence=reviewed_enzyme_evidence,
    )
    if extended_reference is None:
        return output
    projection = resolve_reference_projection(
        extended_reference,
        target_id=match.matched_target_id if match.match_status == "matched" else None,
        taxon=row.taxon,
        entity=row.target_kind,
    )
    base = output.result
    result = ClassificationResult(
        input_row_id=base.input_row_id,
        snapshot_id=base.snapshot_id,
        input_validation_status=base.input_validation_status,
        input_errors=base.input_errors,
        match_status=base.match_status,
        matched_target_id=base.matched_target_id,
        candidate_target_ids=base.candidate_target_ids,
        iuphar_annotation_status=base.iuphar_annotation_status,
        iuphar_class=base.iuphar_class,
        iuphar_subclass=base.iuphar_subclass,
        iuphar_class_candidates=base.iuphar_class_candidates,
        iuphar_type_raw=base.iuphar_type_raw,
        iuphar_mapping_rule_id=base.iuphar_mapping_rule_id,
        iuphar_mapping_version=base.iuphar_mapping_version,
        local_status=base.local_status,
        local_class=base.local_class,
        local_subclasses=base.local_subclasses,
        local_rule_ids=base.local_rule_ids,
        effective_class=base.effective_class,
        effective_subclasses=base.effective_subclasses,
        effective_source=base.effective_source,
        decision_status=base.decision_status,
        conflict_codes=base.conflict_codes,
        match_evidence_ids=base.match_evidence_ids,
        local_evidence_ids=base.local_evidence_ids,
        row_sha256=base.row_sha256,
        provenance=base.provenance,
        diagnostics=base.diagnostics,
        iuphar_family_name=projection.family_name,
        iuphar_family_id=projection.family_id,
        iuphar_type_name=projection.type_name,
        iuphar_type_index=projection.type_index,
        family_scope=projection.family_scope,
        type_scope=projection.type_scope,
        accepted_annotation_ids=projection.accepted_annotation_ids,
    )
    validate_exact_scope_projection(
        result, extended_reference, taxon=row.taxon, entity=row.target_kind
    )
    return RowResult(
        validated=output.validated,
        result=result,
        evidence=output.evidence,
        candidates=output.candidates,
        direct=output.direct,
        local=output.local,
        annotation=output.annotation,
        match_methods=output.match_methods,
        provider_release=output.provider_release,
        reference_projection=output.reference_projection,
    )


def _reference_candidates(query: MatchQuery, match: MatchResult) -> tuple[str, ...]:
    """Project ambiguous identities only when every alternative is covered."""
    if match.match_status == "matched" and match.matched_target_id:
        return (match.matched_target_id,)
    if (
        match.match_status != "ambiguous"
        or not query.extended_policy
        or not query.reference_results
        or any(
            (
                query.target_id,
                query.uniprot_ids,
                query.hgnc_ids,
                query.gene_id,
                query.gene_symbol,
                query.name,
                query.synonyms,
            )
        )
    ):
        return ()
    results = tuple(result for _, _, result in query.reference_results)
    if any(
        not result.coverage_complete
        or result.status not in {"matched", "ambiguous", "no_hit", "incompatible"}
        or any(entry.decision == "unresolved" for entry in result.ledger)
        or any(
            entry.decision == "rejected_with_proof"
            and entry.target_id in result.candidates
            for entry in result.ledger
        )
        for result in results
    ):
        return ()
    alternatives = {target for result in results for target in result.candidates}
    if not alternatives or alternatives != set(match.candidate_target_ids):
        return ()
    return tuple(sorted(alternatives))


def _match_query(row: ValidatedInput, snapshot: IndexedSnapshot) -> MatchQuery:
    extended = row.provenance.matching_policy_version == EXTENDED_POLICY_VERSION
    prioritize_anchors = (
        row.provenance.matching_policy_version in ANCHOR_PRIORITY_POLICIES
    ) or extended
    ranked = (
        row.provenance.matching_policy_version in RANKED_CLASS_POLICIES
        and row.target_kind == "protein"
    )
    business = _source_business(row) if prioritize_anchors else {}
    hgnc_names, ensembl_ids, entrez_ids, approved, gene_names = _query_identity_fields(
        row, extended=extended
    )
    ec_state: Literal["absent", "present", "unknown"] = (
        "unknown" if row.ec_input_state == "unavailable" else "absent"
    )
    has_valid_ec = any(
        number.valid for number in row.ec_numbers
    ) or has_reported_ec_without_selection(business)
    if has_valid_ec:
        ec_state = "present"
    query = MatchQuery(
        row.target_id,
        row.uniprot_accessions,
        row.gene_symbol,
        row.gene_id,
        row.taxon,
        row.name,
        row.synonyms,
        auxiliary_uniprot_ids=row.auxiliary_uniprot_accessions,
        hgnc_ids=(
            _row_hgnc_ids(row, business)
            if prioritize_anchors and row.taxon == "9606"
            else ()
        ),
        prioritize_anchors=prioritize_anchors,
        ranked_text=ranked or extended,
        use_synonyms=synonym_allowed_for_ec_state(
            "present" if has_valid_ec else row.ec_input_state,
            has_valid_ec=has_valid_ec,
            ranked_or_extended=ranked or extended,
        ),
        gene_aliases=target_gene_aliases(business) if ranked else (),
        require_known_species=(
            row.provenance.matching_policy_version in REVIEWED_CLASS_POLICIES
        ),
        extended_policy=extended,
        hgnc_names=hgnc_names,
        ensembl_gene_ids=ensembl_ids,
        entrez_gene_ids=entrez_ids,
        approved_hgnc_symbols=approved,
        gene_names=gene_names,
        identity_channels=(
            channels_from_json(row.identity_channels_json) if extended else ()
        ),
        evidence_origins=_evidence_origins(row) if extended else (),
        ec_state=ec_state,
    )
    if extended:
        query = replace(
            query, reference_results=_extended_reference_results(query, snapshot)
        )
    return query


_NAMESPACE_TO_MATCH_METHOD = {
    "hgnc_name": HGNC_NAME,
    "gene_name": GENE_NAME,
    "ensembl_gene": ENSEMBL_GENE,
    "entrez_gene": ENTREZ_GENE,
}


def _scoped_origin_value(method: str, raw_token: str) -> str:
    """Store namespace-normalized lookup values beside raw scoped tokens."""
    if method == GENE_NAME:
        # Match parse_channel_tokens: decode escapes before normalize_text.
        return normalize_text(decode_token_escapes(raw_token))
    if method == HGNC_NAME:
        return approved_symbol_key(raw_token)
    if method == ENSEMBL_GENE:
        return parse_ensembl_gene(raw_token).value or raw_token
    if method == ENTREZ_GENE:
        return parse_entrez_gene(raw_token).value or raw_token
    return raw_token


def _evidence_origins(row: ValidatedInput) -> tuple[tuple[str, str, str], ...]:
    """Map each scoped value to every origin; keep repeated values across groups."""
    triples: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for item in row.scoped_identifiers:
        method = _NAMESPACE_TO_MATCH_METHOD.get(item.namespace)
        if method is None:
            continue
        value = _scoped_origin_value(method, item.raw_token)
        key = (method, value, item.origin_group)
        if key in seen:
            continue
        seen.add(key)
        triples.append(key)
    return tuple(sorted(triples))


def _query_identity_fields(
    row: ValidatedInput, *, extended: bool
) -> tuple[
    tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...]
]:
    if extended:
        hgnc, ensembl, entrez, gene_names = _extended_query_fields(row, True)
        return hgnc, ensembl, entrez, (), gene_names
    legacy_input = (
        row.provenance.matching_policy_version is None
        and row.provenance.schema_version in {"3.0.0", "3.1.0"}
        and not row.raw_fields.get("input_contract_version")
        and row.identity_channels_json is None
    )
    if legacy_input:
        return (), (), (), (), ()
    return (
        (),
        row.ensembl_gene_ids,
        row.entrez_gene_ids,
        row.approved_hgnc_symbols,
        row.gene_names,
    )


def _extended_query_fields(
    row: ValidatedInput, extended: bool
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    if not extended:
        return (), (), (), ()
    if row.identity_channels_json is not None:
        return (
            row.approved_hgnc_symbols,
            row.ensembl_gene_ids,
            row.entrez_gene_ids,
            row.gene_names,
        )
    return (
        row.approved_hgnc_symbols,
        row.ensembl_gene_ids or _extended_tokens(row, "ensembl_gene_id"),
        row.entrez_gene_ids or _extended_tokens(row, "entrez_gene_id"),
        row.gene_names,
    )


def _extended_tokens(row: ValidatedInput, field: str) -> tuple[str, ...]:
    """Split CSV-like extended fields; shared missing markers never become IDs."""
    value = row.raw_fields.get(field) or ""
    tokens: list[str] = []
    for part in re.split(r"[;|,]", value):
        raw = part.strip()
        if not raw or raw in {"-", "NA", "null"}:
            continue
        normalized = normalize_missing(raw)
        if normalized is None:
            continue
        tokens.append(normalized)
    return tuple(dict.fromkeys(tokens))


def _extended_reference_results(
    query: MatchQuery, snapshot: IndexedSnapshot
) -> tuple[tuple[str, str, SearchResult], ...]:
    if snapshot.reference_catalog is None or query.organism is None:
        return ()
    hgnc_names = tuple(dict.fromkeys((*query.hgnc_names, *query.approved_hgnc_symbols)))
    synonyms = ()
    if query.use_synonyms and query.ec_state == "absent":
        names = (query.name,) if query.name else ()
        synonyms = tuple(dict.fromkeys((*query.synonyms, *names)))
    channels = (
        (ENSEMBL_GENE, "ensembl", "gene_id", query.ensembl_gene_ids, True),
        (ENTREZ_GENE, "entrez", "gene_id", query.entrez_gene_ids, True),
        (HGNC_NAME, "hgnc", "name", hgnc_names, False),
        (GENE_NAME, "gene", "gene_name", query.gene_names, False),
        (EXACT_NAME, "text", "full_name", (query.name,) if query.name else (), False),
        (
            EXACT_SYNONYM,
            "text",
            "synonym",
            synonyms,
            False,
        ),
    )
    return tuple(
        (
            method,
            value,
            snapshot.reference_catalog.search(
                Scope(namespace, field, query.organism, "target"),
                value,
                stable_id=stable,
            ),
        )
        for method, namespace, field, values, stable in channels
        for value in values
    )


def _source_business(row: ValidatedInput) -> Mapping[str, object]:
    business = row.raw_fields.get("source_business_data")
    if not business:
        return {}
    data = json.loads(business)
    return data if isinstance(data, dict) else {}


def _row_hgnc_ids(
    row: ValidatedInput, business: Mapping[str, object]
) -> tuple[str, ...]:
    explicit = row.raw_fields.get("hgnc")
    if (
        explicit is None
        and row.provenance.matching_policy_version in ANCHOR_PRIORITY_POLICIES
    ):
        value = business.get("target_xref_hgnc_ids")
        explicit = value if isinstance(value, str) else None
    return normalize_hgnc_ids(explicit)


def _match_complex_target(
    row: ValidatedInput, match: MatchResult, snapshot: IndexedSnapshot
) -> MatchResult:
    """A matching component alone cannot establish the complex identity."""
    if (
        row.target_kind == "complex"
        and match.matched_target_id is not None
        and match.matched_target_id not in snapshot.complex_ids
    ):
        match = replace(
            match,
            match_status="ambiguous",
            matched_target_id=None,
            diagnostics=(
                *match.diagnostics,
                Diagnostic(
                    "complex_component_only",
                    "warning",
                    "a component is not a match to the complex",
                ),
            ),
        )
    return match


def _publication_hits(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    hits: tuple[Candidate, ...],
    match: MatchResult,
) -> tuple[Candidate, ...]:
    """Expose the conflicting exact channels without confirming cross-species hits."""
    if match.match_status != "identity_conflict":
        return hits
    unfiltered_query = MatchQuery(
        target_id=query.target_id,
        uniprot_ids=query.uniprot_ids,
        gene_symbol=query.gene_symbol,
        gene_id=query.gene_id,
        organism=None,
        name=query.name,
        synonyms=query.synonyms,
        auxiliary_uniprot_ids=query.auxiliary_uniprot_ids,
        hgnc_ids=query.hgnc_ids,
        prioritize_anchors=query.prioritize_anchors,
        ranked_text=query.ranked_text,
        use_synonyms=query.use_synonyms,
        gene_aliases=query.gene_aliases,
        require_known_species=query.require_known_species,
        extended_policy=query.extended_policy,
        hgnc_names=query.hgnc_names,
        ensembl_gene_ids=query.ensembl_gene_ids,
        entrez_gene_ids=query.entrez_gene_ids,
        approved_hgnc_symbols=query.approved_hgnc_symbols,
        gene_names=query.gene_names,
        reference_results=query.reference_results,
        evidence_origins=query.evidence_origins,
        identity_channels=query.identity_channels,
        ec_state=query.ec_state,
    )
    unfiltered = collect_candidates(unfiltered_query, catalog)
    conflict = {
        hit
        for hit in unfiltered
        if hit.target_id in match.candidate_target_ids
        and hit.match_method in match.match_method
    }
    return tuple(
        sorted(
            set(hits) | conflict,
            key=lambda hit: (hit.target_id, METHOD_ORDER.index(hit.match_method)),
        )
    )


def _classification_diagnostics(
    row: ValidatedInput,
    match: MatchResult,
    annotation: ProviderAnnotation | None,
    direct: HierarchyResult | None,
    local: LocalInference,
    evidence: EvidenceTable,
) -> tuple[Diagnostic, ...]:
    missing_annotation = (
        (
            Diagnostic(
                "provider_annotation_unavailable",
                "warning",
                "matched record has no frozen annotation",
            ),
        )
        if match.matched_target_id and annotation is None
        else ()
    )
    raw_ref = next(
        (
            item.evidence_id
            for item in evidence.records
            if item.evidence_type == "iuphar_raw"
        ),
        None,
    )
    direct_diagnostics = (
        tuple(replace(item, evidence_id=raw_ref) for item in direct.diagnostics)
        if direct
        else ()
    )
    diagnostics = (
        *row.diagnostics,
        *match.diagnostics,
        *direct_diagnostics,
        *local.diagnostics,
        *missing_annotation,
    )
    return _bound_diagnostics(diagnostics, evidence)


def _bound_diagnostics(
    diagnostics: tuple[Diagnostic, ...], evidence: EvidenceTable
) -> tuple[Diagnostic, ...]:
    """An unverified candidate has no witness until a real child row exists."""
    records = {record.evidence_id for record in evidence.records}
    unverified = {
        "candidate_only",
        "dependent_prediction",
        "prediction_requires_explicit_rule",
        "invalid_ec",
    }
    result = []
    for item in diagnostics:
        if item.evidence_id is not None and item.evidence_id not in records:
            if item.code not in unverified:
                raise ContractDefect("unresolvable diagnostic evidence reference")
            item = replace(item, evidence_id=None)
        result.append(item)
    return tuple(result)


def _partial_basis(
    direct: HierarchyResult | None, annotation_status: str | None
) -> Literal["type", "family_mapping"] | None:
    if annotation_status != "partial":
        return None
    return "type" if direct and direct.proof == "type" else "family_mapping"


def _direct_metadata(
    direct: HierarchyResult | None, match: MatchResult
) -> tuple[str | None, str | None, str | None]:
    """Distinguish an unavailable matched annotation from an unmatched row."""
    direct_class = direct.iuphar_class if direct is not None else None
    rule_id = None
    if direct_class and direct is not None:
        rule_id = (
            f"iuphar_{'type' if direct.proof == 'type' else 'family'}:{direct_class}"
        )
    annotation_status = "not_available" if match.match_status == "matched" else None
    if direct is not None:
        annotation_status = direct.annotation_status
    return direct_class, rule_id, annotation_status


def _resolution_input(
    row: ValidatedInput,
    snapshot: IndexedSnapshot,
    match: MatchResult,
    annotation: ProviderAnnotation | None,
    direct: HierarchyResult | None,
    local: LocalInference,
    annotation_status: str | None,
    candidate_ids: tuple[str, ...],
    direct_class: str | None,
) -> ResolutionInput:
    """Project frozen classification inputs without changing fallback rules."""
    subclass = direct.iuphar_subclass if direct else None
    # Family-only subclass labels must be allowed even when type→subclass is empty.
    direct_vocabulary = allowed_subclass_vocabulary(
        snapshot.type_to_subclass, snapshot.family_to_subclass
    )
    return ResolutionInput(
        match_status=match.match_status or "contract_error",
        iuphar_annotation_status=annotation_status,
        local_status=local.local_status or "not_supported",
        iuphar_class=direct_class,
        iuphar_subclass=subclass,
        local_class=local.local_class,
        local_subclasses=local.local_subclasses,
        # family_only / partial reads confirmed_subclasses, not iuphar_subclass.
        confirmed_subclasses=(subclass,)
        if subclass and annotation_status == "partial"
        else (),
        direct_vocabulary=direct_vocabulary,
        partial_basis=_partial_basis(direct, annotation_status),
        target_kind=row.target_kind or "protein",
        complex_direct_match=match.matched_target_id in snapshot.complex_ids,
        iuphar_class_candidates=direct.iuphar_class_candidates if direct else (),
        local_candidates=local.local_candidates,
        raw_type=annotation.type_raw if annotation else None,
        matched_target_id=match.matched_target_id,
        candidate_target_ids=candidate_ids,
        # Keep a strong match, but surface independent-symbol conflicts for review.
        match_conflict_codes=_reviewable_conflicts(row, match),
    )


def _reviewable_conflicts(row: ValidatedInput, match: MatchResult) -> tuple[str, ...]:
    codes = tuple(
        item.code
        for item in match.diagnostics
        if item.code in {"symbol_conflict", "text_conflict"}
    )
    evidence = _source_business(row).get("target_ec_reconciliation_v1")
    if (
        isinstance(evidence, Mapping)
        and evidence.get("status") == "conflicting_activity_name"
    ):
        return (*codes, "conflicting_activity_name")
    return codes


def _has_channel_candidate(
    row: ValidatedInput,
    snapshot: IndexedSnapshot,
    outcome: Resolution,
    candidate_ids: tuple[str, ...],
) -> bool:
    classes = (
        outcome.iuphar_class,
        outcome.local_class,
        *outcome.iuphar_class_candidates,
        *outcome.local_candidates,
    )
    if ION_CHANNEL in classes:
        return True
    ids = candidate_ids
    annotations: Iterable[ProviderAnnotation | None]
    if row.taxon is None and snapshot.species_annotations:
        annotations = (
            annotation
            for (key, _), annotation in snapshot.species_annotations.items()
            if key in ids
        )
    else:
        annotations = (_annotation(snapshot, key, row.taxon) for key in ids)
    for annotation in annotations:
        direct = _direct(snapshot, annotation)
        if direct and ION_CHANNEL in (
            direct.iuphar_class,
            *direct.iuphar_class_candidates,
        ):
            return True
    return False


def _reconciled_ec_mixture(row: ValidatedInput) -> frozenset[int]:
    business = _source_business(row)
    reconciled = business.get("target_ec_reconciliation_v1")
    if (
        business.get("target_type") != "SINGLE PROTEIN"
        or not business.get("target_id")
        or not has_reported_ec_without_selection(business)
        or not isinstance(reconciled, Mapping)
        or reconciled.get("status") != "multiple_reported"
        or project_primary_component(
            business,
            taxon=row.taxon,
            include_annotations=(
                row.provenance.rules_version
                not in EFFECTIVE_CLASS_REVIEW_RULES_VERSIONS
            ),
        ).features
        is None
    ):
        return frozenset()
    groups = reconciled.get("groups")
    if (
        not isinstance(groups, list)
        or not all(type(group) is int and 1 <= group <= 7 for group in groups)
        or len(set(groups)) < 2
        or activity_name_objection(business, groups)
        or not reconciliation_has_only_valid_tokens(reconciled)
    ):
        return frozenset()
    return frozenset(groups)


def _eligible_channel_ids(
    candidate_ids: tuple[str, ...], hits: tuple[Candidate, ...]
) -> tuple[str, ...]:
    # The legacy policy retains new-channel hits as diagnostics only. They
    # cannot veto EC fallback unless an eligible legacy channel also hit.
    unsupported = {ENSEMBL_GENE, ENTREZ_GENE, HGNC_NAME, GENE_NAME}
    diagnostic_only = {hit.target_id for hit in hits if hit.match_method in unsupported}
    eligible = {hit.target_id for hit in hits if hit.match_method not in unsupported}
    return tuple(
        candidate
        for candidate in candidate_ids
        if candidate not in diagnostic_only or candidate in eligible
    )


def _fallback_effective_class(
    row: ValidatedInput,
    snapshot: IndexedSnapshot,
    match: MatchResult,
    outcome: Resolution,
    local: LocalInference,
    hits: tuple[Candidate, ...],
    *,
    ranked: bool,
) -> tuple[Resolution, str] | None:
    categories = ec_categories(row.ec_numbers)
    reconciled = _reconciled_ec_mixture(row) if not categories else frozenset()
    if not categories and not reconciled:
        return _fallback_keyword_class(row, match, outcome, ranked=ranked)
    if (
        outcome.effective_class == ION_CHANNEL
        or outcome.iuphar_class == ION_CHANNEL
        or (
            row.provenance.rules_version in EFFECTIVE_CLASS_REVIEW_RULES_VERSIONS
            and match.match_status in {"ambiguous", "identity_conflict"}
        )
    ):
        return None
    candidate_ids = (
        match.candidate_target_ids if ranked else outcome.candidate_target_ids
    )
    candidate_ids = _eligible_channel_ids(candidate_ids, hits)
    if _has_channel_candidate(row, snapshot, outcome, candidate_ids):
        return None
    categories = categories or reconciled
    if _keeps_effective_class(row, categories, outcome, match, local, ranked=ranked):
        return None
    content = (
        "EC groups " + ",".join(map(str, sorted(reconciled)))
        if reconciled
        else "|".join(sorted({item.raw for item in row.ec_numbers if item.valid}))
    )
    return select_ec_class(outcome, categories), content


def _fallback_keyword_class(
    row: ValidatedInput, match: MatchResult, outcome: Resolution, *, ranked: bool
) -> tuple[Resolution, str] | None:
    if not ranked or outcome.effective_class:
        return None
    keyword = name_keyword_class(
        row.name,
        allow_catalytic_labels=allows_catalytic_name_fallback(
            row.raw_fields.get("source_business_data")
        ),
        allow_transcription_factor=(
            row.provenance.matching_policy_version in TRANSCRIPTION_FACTOR_POLICIES
        ),
    )
    if keyword is None:
        return None
    label, term = keyword
    if (
        match.matched_target_id is None
        or label == TRANSCRIPTION_FACTOR_CLASS
        or row.provenance.matching_policy_version in REVIEWED_CLASS_POLICIES
    ):
        return select_keyword_class(outcome, label), f"{term}: {row.name}"
    return None


def _keeps_effective_class(
    row: ValidatedInput,
    categories: frozenset[int],
    outcome: Resolution,
    match: MatchResult,
    local: LocalInference,
    *,
    ranked: bool,
) -> bool:
    if (
        len(categories) != 1
        and row.provenance.rules_version not in EFFECTIVE_CLASS_REVIEW_RULES_VERSIONS
    ):
        return False
    if row.provenance.matching_policy_version in REVIEWED_CLASS_POLICIES:
        generic_ec = (
            outcome.effective_class == "Enzyme"
            and outcome.effective_source == "local_rule"
            and bool(local.supported_evidence_ids)
            and all(ref.startswith("ec:") for ref in local.supported_evidence_ids)
        )
        return bool(outcome.effective_class) and not generic_ec
    if ranked:
        return outcome.iuphar_class is not None
    outside_scope = any(d.code == "unsupported_taxon" for d in match.diagnostics)
    return bool(outcome.effective_class) and not outside_scope


def _reviewed_enzyme_fallback(
    row: ValidatedInput,
    match: MatchResult,
    outcome: Resolution,
    proof: ReviewedEnzymeEvidence | None,
) -> tuple[Resolution, EvidenceDraft] | None:
    """Use independently reviewed class evidence in the candidate policy."""
    if (
        outcome.effective_class is not None
        or outcome.decision_status != "unresolved"
        or match.match_status not in {"not_found", "source_unavailable"}
    ):
        return None
    business = _source_business(row)
    if proof is None:
        confirmed = reviewed_multifunctional_form(business)
        rule_id = ENZYME_SUBCLASS_RULE
        reference = "ChEMBL_37/5216/3516/class-1;Swiss-Prot/P11172/v249;PMID:8631878"
    else:
        confirmed = reviewed_enzyme_class(business, proof)
        rule_id = "reviewed-enzyme-class-2.0.0"
        reference = "ChEMBL_37/5216/3516/class-1"
    if confirmed:
        selected = replace(select_reviewed_class(outcome, "Enzyme"), rule_id=rule_id)
        return selected, EvidenceDraft(
            row.input_row_id,
            "local_rule",
            selected.rule_id,
            reference,
            "local",
        )
    return None


def _effective_policy(
    row: ValidatedInput,
    snapshot: IndexedSnapshot,
    match: MatchResult,
    outcome: Resolution,
    local: LocalInference,
    reviewed: ReviewedClass | None,
    hits: tuple[Candidate, ...],
    reviewed_enzyme_evidence: ReviewedEnzymeEvidence | None,
) -> tuple[Resolution, EvidenceDraft | None]:
    policy = row.provenance.matching_policy_version
    if (
        policy not in EC_EFFECTIVE_POLICIES
        or row.target_kind != "protein"
        or "contract_error" in outcome.conflict_codes
    ):
        return outcome, None
    if (
        outcome.iuphar_class is not None
        and _source_business(row).get("target_catalytic_axis_version") == "1.0.0"
    ):
        return outcome, None
    enzyme = _reviewed_enzyme_fallback(row, match, outcome, reviewed_enzyme_evidence)
    if enzyme is not None:
        return enzyme
    selected = select_channel_priority(outcome)
    if selected.rule_id == CHANNEL_PRIORITY_RULE:
        content = "Ion Channel and Enzyme in the matched annotation or supported local evidence"
    else:
        fallback = _fallback_effective_class(
            row,
            snapshot,
            match,
            outcome,
            local,
            hits,
            ranked=policy in RANKED_CLASS_POLICIES,
        )
        if fallback is None and outcome.effective_class is None:
            fallback = _reviewed_or_exchanger_fallback(row, outcome, reviewed)
        if fallback is None and policy == GOLD_FAMILY_POLICY_VERSION:
            return _gold_family_fallback(row, outcome, match, snapshot)
        if fallback is None:
            return outcome, None
        selected, content = fallback
    objection = _candidate_objection(row, snapshot, match, selected, reviewed, hits)
    return _policy_result(row, outcome, selected, content, objection, reviewed=reviewed)


def _reviewed_keyword_replacement(
    row: ValidatedInput, outcome: Resolution, reviewed: ReviewedClass | None
) -> tuple[Resolution, str] | None:
    """Recover a rejected name inference with a scoped RF-005 review."""
    if (
        reviewed is None
        or outcome.iuphar_class is not None
        or row.provenance.rules_version not in WORKING_SUBCLASS_REVIEW_RULES_VERSIONS
    ):
        return None
    selected = select_reviewed_class(outcome, reviewed.effective_class)
    if (
        class_review_objection(row, selected, reviewed, _source_business(row))
        is not None
    ):
        return None
    return selected, _review_content(reviewed)


def _candidate_objection(
    row: ValidatedInput,
    snapshot: IndexedSnapshot,
    match: MatchResult,
    selected: Resolution,
    reviewed: ReviewedClass | None,
    hits: tuple[Candidate, ...],
) -> tuple[str, str] | None:
    """Gate the candidate independently of the accepted identity policy."""
    if (
        row.provenance.matching_policy_version != GOLD_FAMILY_POLICY_VERSION
        or row.provenance.rules_version not in CLASS_REVIEW_RULES_VERSIONS
        or selected.rule_id not in {KEYWORD_CLASS_RULE, REVIEWED_CLASS_RULE}
    ):
        return None
    objection = class_review_objection(row, selected, reviewed, _source_business(row))
    if (
        objection is None
        and selected.rule_id == KEYWORD_CLASS_RULE
        and selected.effective_class == "Receptor"
        and _has_channel_candidate(
            row,
            snapshot,
            selected,
            _eligible_channel_ids(match.candidate_target_ids, hits),
        )
    ):
        return "class_review_channel", "competing channel annotation"
    return objection


def _policy_result(
    row: ValidatedInput,
    outcome: Resolution,
    selected: Resolution,
    content: str,
    objection: tuple[str, str] | None,
    *,
    reviewed: ReviewedClass | None,
) -> tuple[Resolution, EvidenceDraft]:
    """Resolve a rejected assertion or record the objection with its evidence."""
    if objection is not None and selected.rule_id == KEYWORD_CLASS_RULE:
        replacement = _reviewed_keyword_replacement(row, outcome, reviewed)
        if replacement is not None:
            selected, content = replacement
            objection = None
    if objection is not None:
        reason, detail = objection
        return replace(
            outcome,
            rule_id=reason,
            decision_status="requires_review",
            conflict_codes=(*outcome.conflict_codes, reason),
        ), EvidenceDraft(
            row.input_row_id,
            "local_rule",
            reason,
            f"{selected.rule_id}:{selected.effective_class}:{content}:{detail}",
            "local",
        )
    policy = row.provenance.matching_policy_version
    witness = EvidenceDraft(
        row.input_row_id,
        "local_rule",
        selected.rule_id,
        f"{policy}:{selected.effective_class}:{content}",
        "local",
    )
    return selected, witness


def _reviewed_or_exchanger_fallback(
    row: ValidatedInput,
    outcome: Resolution,
    reviewed: ReviewedClass | None,
) -> tuple[Resolution, str] | None:
    if reviewed is not None:
        return select_reviewed_class(
            outcome, reviewed.effective_class
        ), _review_content(reviewed)
    if (
        row.provenance.matching_policy_version
        in {EXCHANGER_POLICY_VERSION, GOLD_FAMILY_POLICY_VERSION}
        and "exchanger" in (row.name or "").casefold()
    ):
        return select_keyword_class(outcome, EXCHANGER_CLASS), f"exchanger: {row.name}"
    return None


def _bound_gold_business(
    row: ValidatedInput, target_id: str
) -> dict[str, object] | None:
    source = row.raw_fields.get("source_business_data")
    if not source:
        return None
    try:
        business = json.loads(source)
    except (ValueError, TypeError):
        return None
    if not isinstance(business, dict) or business.get("target_id") != target_id:
        return None
    name = business.get("pref_name")
    if not isinstance(name, str) or name.strip() != row.raw_fields.get("name"):
        return None
    return business


def _gold_family_fallback(
    row: ValidatedInput,
    outcome: Resolution,
    match: MatchResult,
    snapshot: IndexedSnapshot,
) -> tuple[Resolution, EvidenceDraft | None]:
    if outcome.effective_class is not None or outcome.decision_status != "unresolved":
        return outcome, None
    # An unavailable provider is the expected gap filled by qualified local
    # evidence. Identity conflicts and competing annotations still take priority.
    if set(outcome.conflict_codes).difference(
        {"source_unavailable"}
    ) or match.match_status in {
        "ambiguous",
        "identity_conflict",
    }:
        return outcome, None
    target_id = row.raw_fields.get("target_chembl_id")
    if not target_id or not row.name:
        return outcome, None
    business = _bound_gold_business(row, target_id)
    if business is None:
        return outcome, None
    projection = project_primary_component(business, taxon=row.taxon)
    if projection.features is None:
        reason = projection.reason
        if reason in {
            "ambiguous_component_gene_symbol",
            "conflicting_component_go_term",
            "primary_component_id_mismatch",
            "primary_component_accession_mismatch",
            "component_taxon_mismatch",
            "target_taxon_mismatch",
        }:
            code = "gold_family:" + reason
            pending = replace(
                outcome,
                rule_id=code,
                decision_status="requires_review",
                conflict_codes=(*outcome.conflict_codes, code),
            )
            return pending, EvidenceDraft(
                row.input_row_id, "local_rule", code, f"{target_id}:{reason}", "local"
            )
        return outcome, None
    decision = decide_gold_family(
        target_id,
        row.name,
        projection.features,
        ec_numbers=row.raw_fields.get("ec"),
        approved=snapshot.gold_family_approvals,
    )
    if decision is None:
        return outcome, None
    if decision.conflict:
        selected = replace(
            outcome,
            rule_id=decision.rule_id,
            decision_status="requires_review",
            conflict_codes=(*outcome.conflict_codes, decision.rule_id),
        )
    else:
        selected = replace(
            outcome,
            effective_class=decision.effective_class,
            effective_source="local_rule",
            local_class=decision.effective_class,
            decision_status="resolved",
            rule_id=decision.rule_id,
        )
    return selected, EvidenceDraft(
        row.input_row_id, "local_rule", decision.rule_id, decision.evidence, "local"
    )


def _reviewed_decision(
    row: ValidatedInput,
    snapshot: IndexedSnapshot,
    match: MatchResult,
) -> ReviewedClass | None:
    chembl_id = row.raw_fields.get("target_chembl_id")
    if (
        row.provenance.matching_policy_version not in REVIEWED_CLASS_POLICIES
        or match.match_status == "identity_conflict"
        or not chembl_id
        or not row.taxon
        or len(row.uniprot_accessions) != 1
    ):
        return None
    return snapshot.reviewed_classes.get(
        (chembl_id, row.taxon, row.uniprot_accessions[0])
    )


def _review_content(decision: ReviewedClass) -> str:
    return f"{decision.origin}:{':'.join(decision.key)}:{decision.reference}"


def _complete(
    row: ValidatedInput,
    snapshot: IndexedSnapshot,
    run_id: str,
    hits: tuple[Candidate, ...],
    match: MatchResult,
    annotation: ProviderAnnotation | None,
    direct: HierarchyResult | None,
    reference_projection: ReferenceProjection | None,
    *,
    reviewed_enzyme_evidence: ReviewedEnzymeEvidence | None,
) -> RowResult:
    rules = local_rules()
    local = apply_local(
        row.ec_numbers,
        rules=rules,
        keyword_ids=row.keywords,
        free_text=row.name,
        organism=row.taxon,
        predictions=predictions_from_row(
            predicted_l1=row.predicted_l1,
            predicted_l2=row.predicted_l2,
            raw_fields=row.raw_fields,
        ),
    )
    direct_class, rule_id, annotation_status = _direct_metadata(direct, match)
    candidate_ids = tuple(
        sorted(set(match.candidate_target_ids) | {hit.target_id for hit in hits})
    )
    outcome = select_effective_class(
        _resolution_input(
            row,
            snapshot,
            match,
            annotation,
            direct,
            local,
            annotation_status,
            candidate_ids,
            direct_class,
        )
    )
    reviewed = _reviewed_decision(row, snapshot, match)
    outcome, policy_evidence = _effective_policy(
        row, snapshot, match, outcome, local, reviewed, hits, reviewed_enzyme_evidence
    )
    reviewed_evidence = _reviewed_anchor_evidence(row, match, snapshot)
    if (
        reviewed is not None
        and reviewed.origin == "ortholog"
        and (
            policy_evidence is None or policy_evidence.source_id != REVIEWED_CLASS_RULE
        )
    ):
        reviewed_evidence += (
            EvidenceDraft(
                row.input_row_id,
                "local_rule",
                "reviewed_target_orthology",
                _review_content(reviewed),
                "local",
            ),
        )
    if outcome.effective_source == "keyword_rule" or (
        policy_evidence is not None
        and (
            policy_evidence.source_id == REVIEWED_CLASS_RULE
            or (
                outcome.effective_class is not None
                and policy_evidence.source_id.startswith("gold_family:")
            )
        )
    ):
        superseded = {"free_text_manual_review", "free_text_substring_ignored"}
        if outcome.effective_class == TRANSCRIPTION_FACTOR_CLASS:
            superseded.add("broad_nhr_rule_excluded")
        local = replace(
            local,
            local_status="supported",
            local_class=outcome.effective_class,
            diagnostics=tuple(
                item for item in local.diagnostics if item.code not in superseded
            ),
        )
    evidence = _evidence(
        row,
        match,
        hits,
        annotation,
        direct,
        local,
        run_id=run_id,
        rule_id=rule_id,
        mapping_version=snapshot.mapping_version,
        policy_evidence=policy_evidence,
        reviewed_evidence=reviewed_evidence,
    )
    result = ClassificationResult(
        input_row_id=row.input_row_id,
        snapshot_id=snapshot.snapshot_id,
        input_validation_status=row.input_validation_status,
        input_errors=row.input_errors,
        match_status=match.match_status,
        matched_target_id=match.matched_target_id,
        candidate_target_ids=candidate_ids,
        iuphar_annotation_status=annotation_status,
        iuphar_class=direct_class,
        iuphar_subclass=direct.iuphar_subclass if direct else None,
        iuphar_class_candidates=outcome.iuphar_class_candidates,
        iuphar_type_raw=outcome.raw_type,
        iuphar_mapping_rule_id=rule_id,
        iuphar_mapping_version=snapshot.mapping_version if rule_id else None,
        local_status=local.local_status,
        local_class=local.local_class,
        local_subclasses=local.local_subclasses,
        local_rule_ids=(
            (*local.local_rule_ids, policy_evidence.source_id)
            if policy_evidence
            else local.local_rule_ids
        ),
        effective_class=outcome.effective_class,
        effective_subclasses=outcome.effective_subclasses,
        effective_source=outcome.effective_source,
        decision_status=outcome.decision_status,
        conflict_codes=outcome.conflict_codes,
        match_evidence_ids=evidence.match_evidence_ids,
        local_evidence_ids=evidence.local_evidence_ids,
        row_sha256=row.row_sha256,
        provenance=row.provenance,
        diagnostics=(
            *_classification_diagnostics(
                row, match, annotation, direct, local, evidence
            ),
            *(
                (
                    Diagnostic(
                        policy_evidence.source_id,
                        "info",
                        policy_evidence.content,
                        next(
                            item.evidence_id
                            for item in evidence.records
                            if item.source_id == policy_evidence.source_id
                        ),
                    ),
                )
                if policy_evidence
                else ()
            ),
        ),
    )
    require_class_chain(result, annotation=annotation, table=evidence)
    candidates = tuple(
        CandidateRow(row.input_row_id, x.target_id, x.match_method) for x in hits
    )
    return RowResult(
        row,
        result,
        evidence,
        candidates,
        direct,
        local,
        annotation,
        match.match_method,
        snapshot.mapping_version,
        reference_projection,
    )


def _components(row: RowResult, snapshot: IndexedSnapshot) -> tuple[ComponentRow, ...]:
    if (
        row.validated.input_validation_status != "valid"
        or row.validated.target_kind != "complex"
    ):
        return ()
    raw = row.validated.raw_fields.get("component_ids") or ""
    return tuple(
        _component_row(
            row.result.input_row_id, component_id, snapshot, row.validated.taxon
        )
        for component_id in _component_ids(raw)
    )


def _component_ids(raw: str) -> list[str]:
    return sorted({part.strip() for part in re.split(r"[;|]", raw) if part.strip()})


def _component_row(
    input_row_id: str,
    component_id: str,
    snapshot: IndexedSnapshot,
    taxon: str | None = None,
) -> ComponentRow:
    namespace, sep, key = component_id.partition(":")
    annotation = (
        _annotation(snapshot, key, taxon)
        if sep and namespace.casefold() == "iuphar"
        else None
    )
    direct = _direct(snapshot, annotation)
    return ComponentRow(
        input_row_id,
        component_id,
        annotation.type_raw if annotation else None,
        direct.iuphar_class if direct else None,
        direct.annotation_status if direct else "not_available",
        annotation.payload_sha256 if annotation else None,
    )


def _batch_metrics(results: list[RowResult], invalid: int) -> Mapping[str, int]:
    return MappingProxyType(
        {
            "rows": len(results),
            "invalid_rows": invalid,
            "classified_rows": sum(bool(x.result.effective_class) for x in results),
            "class_null": sum(x.result.effective_class is None for x in results),
        }
    )


def _batch_diagnostics(
    results: list[RowResult],
) -> tuple[tuple[str, Diagnostic], ...]:
    return tuple(
        (x.result.input_row_id, d)
        for x in results
        for d in _bound_diagnostics(
            (*x.validated.diagnostics, *x.result.diagnostics), x.evidence
        )
    )


def _batch_status(results: list[RowResult], invalid: int) -> str:
    if not results:
        return "empty"
    if invalid == len(results):
        return "rejected"
    return "processed"


def classify_batch(
    rows: tuple[RawTargetRow, ...],
    *,
    snapshot: IndexedSnapshot,
    provenance: RunProvenance,
    run_id: str,
    glue_fixtures: tuple[GlueFixture, ...] = (),
    extended_reference: ExactScopeReference | None = None,
    require_extended_reference: bool = False,
    reviewed_enzyme_evidence: ReviewedEnzymeEvidence | None = None,
) -> BatchResult:
    """Classify a stable order of unique input IDs and keep all row diagnostics."""
    if snapshot.snapshot_id != provenance.snapshot_id or not run_id.strip():
        raise ValueError("missing run ID or mismatched snapshot provenance")
    if (
        require_extended_reference or provenance.schema_version == "3.3.0"
    ) and extended_reference is None:
        raise ValueError("extended reference is required")
    if (
        extended_reference is not None
        and extended_reference.snapshot_id != snapshot.snapshot_id
    ):
        raise ValueError("extended reference snapshot does not match")
    validate_rules(local_rules())
    identities = [row.input_row_id for row in rows]
    if len(identities) != len(set(identities)):
        raise ValueError("duplicate input row identities")
    results: list[RowResult] = []
    for row in sorted(rows, key=lambda item: item.input_row_id):
        v = validate_input(
            row,
            provenance=provenance,
            glue_fixtures=glue_fixtures,
            catalog=snapshot.identifier_catalog,
        )
        results.append(
            classify_target(
                v,
                snapshot=snapshot,
                run_id=run_id,
                extended_reference=extended_reference,
                require_extended_reference=require_extended_reference,
                reviewed_enzyme_evidence=reviewed_enzyme_evidence,
            )
        )
    invalid = sum(x.result.input_validation_status == "invalid_input" for x in results)
    metrics = _batch_metrics(results, invalid)
    diagnostics = _batch_diagnostics(results)
    status = _batch_status(results, invalid)
    return BatchResult(
        status,
        tuple(results),
        tuple(dict.fromkeys(diagnostics)),
        metrics,
        tuple(item for row in results for item in _components(row, snapshot)),
    )

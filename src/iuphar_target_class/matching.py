"""Collect IUPHAR candidates. This component does not use HTTP."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from .identifier_normalization import (
    approved_symbol_key,
    normalize_text,
    parse_ensembl_gene,
    parse_entrez_gene,
    parse_uniprot_isoform,
)
from .identity_channels import IdentityChannel, parse_channel_tokens
from .models import Diagnostic, MatchResult
from .reference_catalog import SearchResult

EXPLICIT = "explicit_target_id"
UNIPROT = "uniprot_xref"
HGNC = "hgnc"
HGNC_NAME = "hgnc_name"
ENSEMBL_GENE = "ensembl_gene"
ENTREZ_GENE = "entrez_gene"
GENE_NAME = "gene_name"
GENE_ID = "gene_id"
GENE_SYMBOL = "gene_symbol"
EXACT_NAME = "exact_name"
EXACT_SYNONYM = "exact_synonym"
METHOD_ORDER = (
    EXPLICIT,
    UNIPROT,
    HGNC,
    ENSEMBL_GENE,
    ENTREZ_GENE,
    HGNC_NAME,
    GENE_ID,
    GENE_SYMBOL,
    EXACT_NAME,
    GENE_NAME,
    EXACT_SYNONYM,
)
UNKNOWN_AUXILIARY = "unknown_auxiliary_uniprot"
AUXILIARY_DIVERGENCE = "auxiliary_uniprot_divergence"


@dataclass(frozen=True, slots=True)
class CatalogTarget:
    """One snapshot target used by matching."""

    target_id: str
    uniprot_ids: tuple[str, ...]
    gene_symbol: str | None
    gene_id: str | None
    species: str | None
    names: tuple[str, ...]
    synonyms: tuple[str, ...]
    hgnc_ids: tuple[str, ...] = ()
    full_names: tuple[str, ...] | None = None
    ensembl_gene_ids: tuple[str, ...] = ()
    entrez_gene_ids: tuple[str, ...] = ()
    approved_hgnc_symbols: tuple[str, ...] = ()
    hgnc_names: tuple[str, ...] = ()
    gene_names: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MatchQuery:
    """Identifiers already normalized. Original text is not repaired here.

    ``uniprot_ids`` are primary/trusted anchors (exact channels).
    ``auxiliary_uniprot_ids`` are diagnostic-only cross-references (RF-002);
    they must not open empty exact-channels or qualify as identity_conflict.
    """

    target_id: str | None
    uniprot_ids: tuple[str, ...]
    gene_symbol: str | None
    gene_id: str | None
    organism: str | None
    name: str | None
    synonyms: tuple[str, ...]
    auxiliary_uniprot_ids: tuple[str, ...] = ()
    hgnc_ids: tuple[str, ...] = ()
    prioritize_anchors: bool = False
    ranked_text: bool = False
    use_synonyms: bool = True
    gene_aliases: tuple[str, ...] = ()
    require_known_species: bool = False
    extended_policy: bool = False
    ensembl_gene_ids: tuple[str, ...] = ()
    entrez_gene_ids: tuple[str, ...] = ()
    approved_hgnc_symbols: tuple[str, ...] = ()
    hgnc_names: tuple[str, ...] = ()
    gene_names: tuple[str, ...] = ()
    # A result for every supplied typed value, including no-hit and unknown.
    reference_results: tuple[tuple[str, str, SearchResult], ...] = ()
    identity_channels: tuple[IdentityChannel, ...] = ()
    # Optional (match_method, value, origin_group). Same origin is one evidence
    # unit (OR across values/methods); distinct origins stay independent (AND).
    # Missing entries default to the method name as the origin.
    evidence_origins: tuple[tuple[str, str, str], ...] = ()
    ec_state: Literal["absent", "present", "unknown"] = "unknown"


@dataclass(frozen=True, slots=True)
class CrossReference:
    """One provider cross-reference. Selection uses the database id, not position."""

    database: str
    identifier: str


@dataclass(frozen=True, slots=True)
class Candidate:
    """One channel hit. The list order does not choose the status."""

    target_id: str
    match_method: str


def select_uniprot_accessions(
    references: tuple[CrossReference, ...],
) -> tuple[str, ...]:
    """Keep UniProt accessions wherever they sit in the provider list.

    Parameters
    ----------
    references : tuple[CrossReference, ...]
        Snapshot cross-references in provider order.

    Returns
    -------
    tuple[str, ...]
        Accessions whose database id is UniProt, in their original order.
    """
    return tuple(
        item.identifier for item in references if item.database.casefold() == "uniprot"
    )


def collect_candidates(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
) -> tuple[Candidate, ...]:
    """Ask every channel. The first hit does not stop the search.

    Parameters
    ----------
    query : MatchQuery
        Normalized identifiers and text; name and synonyms search both text fields.
    catalog : tuple[CatalogTarget, ...]
        Snapshot targets, without network access.

    Returns
    -------
    tuple[Candidate, ...]
        All channel hits in canonical order. The applicable policy determines
        whether a unique same-species text hit can confirm identity.
    """
    found = (
        *_identifier_candidates(query, catalog),
        *_gene_candidates(query, catalog),
        *_name_candidates(query, catalog),
    )
    return tuple(
        sorted(
            set(found),
            key=lambda item: (item.target_id, METHOD_ORDER.index(item.match_method)),
        )
    )


def _species_targets(
    query: MatchQuery, catalog: tuple[CatalogTarget, ...]
) -> tuple[CatalogTarget, ...]:
    if query.organism is None:
        return catalog
    return tuple(target for target in catalog if target.species == query.organism)


def _identifier_candidates(
    query: MatchQuery, catalog: tuple[CatalogTarget, ...]
) -> tuple[Candidate, ...]:
    found: list[Candidate] = []
    if query.target_id is not None:
        found.extend(
            Candidate(target.target_id, EXPLICIT)
            for target in catalog
            if target.target_id == query.target_id
        )
    if query.uniprot_ids:
        wanted = set(query.uniprot_ids)
        found.extend(
            Candidate(target.target_id, UNIPROT)
            for target in _species_targets(query, catalog)
            if set(target.uniprot_ids) & wanted
        )
    return tuple(found)


def _target_hgnc_name_values(target: CatalogTarget) -> tuple[str, ...]:
    """Canonical catalog HGNC_NAME values: hgnc_names plus approved_hgnc_symbols."""
    return _ids((*target.hgnc_names, *target.approved_hgnc_symbols))


def _hgnc_name_keys(values: tuple[str, ...]) -> tuple[str, ...]:
    """Search keys for HGNC_NAME: same uppercasing contract as parse_approved_symbol."""
    return tuple(
        dict.fromkeys(key for value in values if (key := approved_symbol_key(value)))
    )


def _normalized_text_values(values: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(key for value in values if (key := normalize_text(value)))
    )


def _gene_candidates(
    query: MatchQuery, catalog: tuple[CatalogTarget, ...]
) -> tuple[Candidate, ...]:
    if query.organism is None:
        return ()
    targets = _species_targets(query, catalog)
    hgnc_ids = set(query.hgnc_ids) if query.organism == "9606" else set()
    human = query.organism == "9606"
    # EX-006: approved_hgnc_symbols alone (fail-closed until extended_policy).
    # Extended: hgnc_names and approved_hgnc_symbols are one HGNC_NAME channel.
    if query.extended_policy and human:
        hgnc_name_query = _hgnc_name_keys(_extended_hgnc_name_values(query))
    elif human:
        hgnc_name_query = query.approved_hgnc_symbols
    else:
        hgnc_name_query = ()
    return (
        *(
            Candidate(target.target_id, method)
            for target in targets
            for method, supplied, recorded in (
                (ENSEMBL_GENE, query.ensembl_gene_ids, target.ensembl_gene_ids),
                (ENTREZ_GENE, query.entrez_gene_ids, target.entrez_gene_ids),
                (
                    GENE_NAME,
                    _normalized_text_values(query.gene_names)
                    if query.extended_policy
                    else query.gene_names,
                    _normalized_text_values(target.gene_names)
                    if query.extended_policy
                    else target.gene_names,
                ),
                (
                    HGNC_NAME,
                    hgnc_name_query,
                    (
                        _hgnc_name_keys(_target_hgnc_name_values(target))
                        if query.extended_policy
                        else target.approved_hgnc_symbols
                    ),
                ),
            )
            if set(supplied).intersection(recorded)
        ),
        *(
            Candidate(target.target_id, HGNC)
            for target in targets
            if hgnc_ids.intersection(target.hgnc_ids)
        ),
        *(
            Candidate(target.target_id, GENE_ID)
            for target in targets
            if query.gene_id is not None and target.gene_id == query.gene_id
        ),
        *(
            Candidate(target.target_id, GENE_SYMBOL)
            for target in targets
            if query.gene_symbol is not None and target.gene_symbol == query.gene_symbol
        ),
        *(
            Candidate(target.target_id, method)
            for target in targets
            for method, wanted, recorded in (
                (ENSEMBL_GENE, query.ensembl_gene_ids, target.ensembl_gene_ids),
                (ENTREZ_GENE, query.entrez_gene_ids, target.entrez_gene_ids),
                (
                    GENE_NAME,
                    _normalized_text_values(query.gene_names),
                    _normalized_text_values(target.gene_names),
                ),
            )
            if query.extended_policy and set(wanted).intersection(recorded)
        ),
    )


def _full_names(query: MatchQuery, target: CatalogTarget) -> tuple[str, ...]:
    if query.ranked_text or query.extended_policy:
        # Explicit empty tuple means "no full names"; None means unset fixture.
        if target.full_names is not None:
            return target.full_names
        return () if query.extended_policy else target.names
    if target.full_names is None:
        return target.names
    return target.full_names


def _matches_synonym(
    query: MatchQuery,
    wanted: set[str],
    synonyms: set[str],
    names: set[str],
    recorded_synonyms: tuple[str, ...],
    name: str | None,
    exact_name: bool,
) -> bool:
    """Apply the EC gate before matching synonym and ranked-name channels."""
    if not query.use_synonyms or (query.extended_policy and query.ec_state != "absent"):
        return False
    return bool(
        set(recorded_synonyms) & wanted
        or (
            query.ranked_text
            and (names.intersection(synonyms) or (name in names and not exact_name))
        )
    )


def _name_candidates(
    query: MatchQuery, catalog: tuple[CatalogTarget, ...]
) -> tuple[Candidate, ...]:
    found: list[Candidate] = []
    name = (
        normalize_text(query.name) or None
        if query.extended_policy and query.name is not None
        else query.name
    )
    synonyms = (
        set(_normalized_text_values(query.synonyms))
        if query.extended_policy
        else set(query.synonyms)
    )
    wanted = synonyms | ({name} if name is not None else set())
    for target in _species_targets(query, catalog):
        names = set(target.names)
        full_names = _full_names(query, target)
        recorded_synonyms = target.synonyms
        if query.extended_policy:
            names = set(map(normalize_text, names))
            full_names = tuple(map(normalize_text, full_names))
            recorded_synonyms = tuple(map(normalize_text, recorded_synonyms))
        exact_name = (
            name in full_names
            if query.ranked_text or query.extended_policy
            else bool(names & wanted)
        )
        if exact_name:
            found.append(Candidate(target.target_id, EXACT_NAME))
        if _matches_synonym(
            query, wanted, synonyms, names, recorded_synonyms, name, exact_name
        ):
            found.append(Candidate(target.target_id, EXACT_SYNONYM))
    return tuple(found)


def validate_identity(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    candidates: tuple[Candidate, ...],
    *,
    snapshot_complete: bool,
    auxiliary_catalog: tuple[CatalogTarget, ...] | None = None,
) -> MatchResult:
    """Turn the full candidate list into one match status.

    Parameters
    ----------
    query : MatchQuery
        Normalized query; this function does not validate the input-row schema.
        Primary ``uniprot_ids`` remain strict; ``auxiliary_uniprot_ids`` only
        contribute RF-002 diagnostics (see ``identifier_roles``).
    catalog : tuple[CatalogTarget, ...]
        Targets used for primary identity channels (may be a shortlist).
    candidates : tuple[Candidate, ...]
        Complete channel hits from ``collect_candidates``.
    snapshot_complete : bool
        Whether all required snapshot sources are present.
    auxiliary_catalog : tuple[CatalogTarget, ...] | None
        Optional broader catalog for auxiliary-xref diagnostics only. Defaults
        to ``catalog``. Must include auxiliary UniProt hits that are absent
        from a primary shortlist so divergence is not misreported as unknown.

    Returns
    -------
    MatchResult
        Conservative identity decision retaining all candidate ids. With no
        searchable query fields, ``not_found`` on a complete snapshot means
        no query-channel hits; it does not assert biological absence.
    """
    # EX-006 isolated channels fail closed until extended_policy resolution is selected.
    if (not query.extended_policy) and any(
        (
            query.ensembl_gene_ids,
            query.entrez_gene_ids,
            query.approved_hgnc_symbols,
            query.hgnc_names,
            query.gene_names,
        )
    ):
        ids = _ids(candidate.target_id for candidate in candidates)
        status = (
            "insufficient_input" if query.organism is None else "source_unavailable"
        )
        result = _result(status, None, ids, _methods(candidates, set(ids)), (status,))
    else:
        result = _decide(
            query, catalog, candidates, snapshot_complete=snapshot_complete
        )
    return _attach_auxiliary_diagnostics(
        query,
        catalog if auxiliary_catalog is None else auxiliary_catalog,
        result,
    )


def resolve_match(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    *,
    snapshot_complete: bool,
) -> MatchResult:
    """Search every channel, then choose one status. Catalog order is ignored.

    Parameters
    ----------
    query : MatchQuery
        Normalized query, validated separately from this pure matching API.
    catalog : tuple[CatalogTarget, ...]
        Provider targets belonging to one snapshot.
    snapshot_complete : bool
        Whether the snapshot contains all required sources.

    Returns
    -------
    MatchResult
        Complete candidates and their identity decision. Legacy policy keeps
        multi-candidate exact agreement ambiguous. Extended policy may narrow a
        strong multi-set with independent text, never by first-hit or majority.
    """
    return validate_identity(
        query,
        catalog,
        collect_candidates(query, catalog),
        snapshot_complete=snapshot_complete,
    )


def _decide(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    candidates: tuple[Candidate, ...],
    *,
    snapshot_complete: bool,
) -> MatchResult:
    """Choose one status from every channel. Catalog order is ignored."""
    if query.extended_policy:
        return _extended_decide(query, catalog, candidates, snapshot_complete)
    if query.require_known_species and query.organism is None:
        ids = _ids(candidate.target_id for candidate in candidates)
        return _result(
            "insufficient_input",
            None,
            ids,
            _methods(candidates, set(ids)),
            ("insufficient_input",),
        )
    species_conflict = _variant_species_conflict(query, catalog)
    if species_conflict is not None:
        return species_conflict
    anchor = _anchor_identity(query, catalog, candidates)
    if anchor is not None:
        return anchor
    explicit = _ids_of(candidates, EXPLICIT)
    uniprot = _ids_of(candidates, UNIPROT)
    gene_id = _ids_of(candidates, GENE_ID)
    gene_symbol = _ids_of(candidates, GENE_SYMBOL)
    named = _ids_of(candidates, EXACT_NAME, EXACT_SYNONYM)
    _, uniprot_species_gap = _uniprot_ids(query, catalog)
    exact_channels = _exact_channels(query, catalog, candidates)
    conflict_channels = _exact_channels(query, catalog, candidates, unfiltered=True)
    everyone = _union(explicit, uniprot, gene_id, gene_symbol, named)
    conflict = _identity_conflict(conflict_channels)
    if conflict is not None:
        return conflict
    if _missing_identity_input(query, uniprot_species_gap) or _explicit_species_gap(
        query, catalog
    ):
        return _result(
            "insufficient_input",
            None,
            everyone,
            _methods(candidates, set(everyone)),
            ("insufficient_input",),
        )

    if query.ranked_text:
        text_match = _ranked_text_identity(query, catalog, candidates)
        if text_match is not None:
            return text_match
        exact_channels = [
            (method, ids)
            for method, ids in exact_channels
            if method in {EXPLICIT, UNIPROT}
        ]

    agreed = _single_agreement(exact_channels)
    if agreed is not None and _agreement_matches(query, catalog, everyone, agreed):
        return _result(
            "matched",
            agreed,
            (agreed,),
            _methods(candidates, {agreed}),
            (),
        )
    if everyone:
        return _result(
            "ambiguous",
            None,
            everyone,
            _methods(candidates, set(everyone)),
            ("ambiguous_match",),
        )
    if not snapshot_complete:
        return _result("source_unavailable", None, (), (), ("source_unavailable",))
    return _result("not_found", None, (), (), ())


def _agreement_matches(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    everyone: tuple[str, ...],
    agreed: str,
) -> bool:
    return (
        set(everyone) == {agreed}
        and _matches_requested_species(query, catalog, agreed)
        and (
            not query.ranked_text
            or any(
                _compatible_text_variant(query, t)
                for t in _species_targets(query, catalog)
                if t.target_id == agreed
            )
        )
    )


def _extended_hgnc_name_values(query: MatchQuery) -> tuple[str, ...]:
    """Canonical HGNC_NAME channel: hgnc_names plus approved_hgnc_symbols."""
    return _ids((*query.hgnc_names, *query.approved_hgnc_symbols))


def _extended_decide_preflight(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    everyone: tuple[str, ...],
    methods: tuple[str, ...],
    hgnc_names: tuple[str, ...],
) -> MatchResult | None:
    """Fail closed on organism/species/reference gaps before identity resolution."""
    if query.organism is None or (hgnc_names and query.organism != "9606"):
        return _result(
            "insufficient_input", None, everyone, methods, ("insufficient_input",)
        )
    if (
        query.target_id is not None
        and any(target.target_id == query.target_id for target in catalog)
        and not _matches_requested_species(query, catalog, query.target_id)
    ):
        return _result(
            "source_unavailable", None, everyone, methods, ("source_unavailable",)
        )
    return _variant_species_conflict(query, catalog)


def _scoped_text_references_block(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
) -> bool:
    """True when attached exact_name/synonym searches are incomplete or inconsistent."""
    if not any(
        method in {EXACT_NAME, EXACT_SYNONYM}
        for method, _, _ in query.reference_results
    ):
        return False
    return not _extended_references_available(
        query, catalog, _extended_text_supplied(query)
    )


def _extended_apply_strong(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    candidates: tuple[Candidate, ...],
    everyone: tuple[str, ...],
    methods: tuple[str, ...],
    *,
    snapshot_complete: bool,
) -> MatchResult | None:
    """Resolve strong IDs; text may only narrow an ambiguous strong multi-set."""
    strong_result = _extended_strong_decision(query, catalog, candidates, methods)
    if strong_result is None:
        return None
    if strong_result.match_status != "ambiguous":
        return strong_result
    # Snapshot completeness does not waive scoped text search limits.
    if _scoped_text_references_block(query, catalog):
        return _result(
            "source_unavailable", None, everyone, methods, ("source_unavailable",)
        )
    narrowed = _extended_text_decision(
        query,
        candidates,
        everyone,
        methods,
        pool=set(strong_result.candidate_target_ids),
        strong_origins=_strong_evidence_origins(query, candidates, catalog),
        snapshot_complete=snapshot_complete,
        catalog=catalog,
    )
    return narrowed if narrowed is not None else strong_result


def _extended_text_or_absence(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    candidates: tuple[Candidate, ...],
    everyone: tuple[str, ...],
    methods: tuple[str, ...],
    *,
    snapshot_complete: bool,
) -> MatchResult:
    """Apply text evidence, then terminal absence / unavailability outcomes."""
    if _scoped_text_references_block(query, catalog):
        return _result(
            "source_unavailable", None, everyone, methods, ("source_unavailable",)
        )
    text_result = _extended_text_decision(
        query,
        candidates,
        everyone,
        methods,
        pool=None,
        strong_origins=frozenset(),
        snapshot_complete=snapshot_complete,
        catalog=catalog,
    )
    if text_result is not None:
        return text_result
    if _extended_references_exclude_matches(query):
        return _result("not_found", None, (), (), ())
    if not snapshot_complete:
        return _result("source_unavailable", None, (), (), ("source_unavailable",))
    # Synonym fallback (including name-as-synonym) needs confirmed EC absence.
    if query.ec_state != "absent" and query.synonyms:
        return _result("source_unavailable", None, (), (), ("source_unavailable",))
    if query.ec_state == "unknown" and query.name:
        return _result("source_unavailable", None, (), (), ("source_unavailable",))
    return _result("not_found", None, (), (), ())


def _extended_decide(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    candidates: tuple[Candidate, ...],
    snapshot_complete: bool,
) -> MatchResult:
    """Decide only from scoped, non-truncated facts; never infer coverage."""
    everyone = _ids(candidate.target_id for candidate in candidates)
    methods = _methods(candidates, set(everyone))
    hgnc_names = _extended_hgnc_name_values(query)
    preflight = _extended_decide_preflight(
        query, catalog, everyone, methods, hgnc_names
    )
    if preflight is not None:
        return preflight
    supplied = (
        (ENSEMBL_GENE, query.ensembl_gene_ids),
        (ENTREZ_GENE, query.entrez_gene_ids),
        (HGNC_NAME, hgnc_names),
        (GENE_NAME, query.gene_names),
    )
    if not _extended_references_available(query, catalog, supplied):
        return _result(
            "source_unavailable", None, everyone, methods, ("source_unavailable",)
        )
    required = _decide_required_groups(query, catalog, candidates, methods)
    if required is not None:
        return required
    strong = _extended_apply_strong(
        query,
        catalog,
        candidates,
        everyone,
        methods,
        snapshot_complete=snapshot_complete,
    )
    if strong is not None:
        return strong
    return _extended_text_or_absence(
        query,
        catalog,
        candidates,
        everyone,
        methods,
        snapshot_complete=snapshot_complete,
    )


def _decide_required_groups(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    candidates: tuple[Candidate, ...],
    methods: tuple[str, ...],
) -> MatchResult | None:
    required = [
        c for c in query.identity_channels if c.multiplicity_role == "required_group"
    ]
    if not required:
        return None
    if _unattributed_group_values(query):
        return _result("source_unavailable", None, (), methods, ("source_unavailable",))
    groups = _required_group_candidates(query, required)
    if groups is None:
        return _result("source_unavailable", None, (), methods, ("source_unavailable",))
    shared = set.intersection(*groups.values())
    anchor_error = _constrain_group_anchors(query, catalog, candidates, methods, shared)
    if anchor_error is not None:
        return anchor_error
    if not shared and all(groups.values()):
        return _result(
            "identity_conflict",
            None,
            _ids(set.union(*groups.values())),
            methods,
            ("identity_conflict",),
        )
    if len(shared) > 1:
        _narrow_to_stable_alternatives(query, set(groups), shared)
    stable = _has_stable_group_or_anchor(query, catalog, candidates, methods, shared)
    optional_result = _constrain_optional_groups(query, groups, shared, methods, stable)
    if optional_result is not None:
        return optional_result
    # Optional stable anchors may have narrowed shared; recompute before text.
    stable = _has_stable_group_or_anchor(query, catalog, candidates, methods, shared)
    text_error = _check_required_group_text(
        query, catalog, candidates, methods, shared, stable
    )
    if text_error is not None:
        return text_error
    ids = _ids(shared)
    if len(ids) == 1:
        return _required_group_matched_result(
            query, catalog, candidates, methods, shared, groups, ids[0], stable
        )
    if ids:
        return _result("ambiguous", None, ids, methods, ("ambiguous_match",))
    return _result("not_found", None, (), methods, ())


def _required_group_matched_result(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    candidates: tuple[Candidate, ...],
    methods: tuple[str, ...],
    shared: set[str],
    groups: dict[str, set[str]],
    matched_id: str,
    stable: bool,
) -> MatchResult:
    """Build matched / optional conflict result for a singleton required set."""
    optional = _check_optional_groups(query, matched_id, methods, stable)
    if optional is not None:
        return optional
    non_group = tuple(
        c for c in candidates if c.match_method not in _GROUP_METHODS.values()
    )
    codes = _independent_symbol_conflict_codes(non_group, matched_id)
    optional_codes = _optional_text_conflict_codes(query, set(groups), matched_id)
    field_codes = _independent_text_conflict_codes(
        query, candidates, matched_id, catalog
    )
    if stable:
        codes = tuple(dict.fromkeys((*codes, *optional_codes, *field_codes)))
    else:
        # R3 may keep a required-group match that synonym cannot overturn;
        # still surface independent text diagnostics.
        codes = tuple(dict.fromkeys((*codes, *field_codes)))
    return _result(
        "matched", matched_id, (matched_id,), _methods(candidates, shared), codes
    )


def _has_stable_group_or_anchor(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    candidates: tuple[Candidate, ...],
    methods: tuple[str, ...],
    shared: set[str],
) -> bool:
    if _has_stable_identity_group(query, shared):
        return True
    if len(shared) != 1:
        return False
    non_group = tuple(
        c for c in candidates if c.match_method not in _GROUP_METHODS.values()
    )
    anchor = _extended_strong_decision(query, catalog, non_group, methods)
    return (
        anchor is not None
        and anchor.match_status == "matched"
        and anchor.matched_target_id in shared
    )


def _narrow_to_stable_alternatives(
    query: MatchQuery, required_origins: set[str], shared: set[str]
) -> None:
    """Apply independently sourced stable constraints before optional text."""
    stable_channels = {"ensembl_gene", "entrez_gene"}
    optional = [
        channel
        for channel in query.identity_channels
        if channel.multiplicity_role == "alternative"
        and channel.status == "present"
        and channel.values
        and channel.origin_group not in required_origins
    ]
    mixed_origins = {
        channel.origin_group
        for channel in optional
        if channel.channel not in stable_channels
    }
    anchors = _required_group_candidates(
        query,
        [channel for channel in optional if channel.origin_group not in mixed_origins],
    )
    if anchors:
        narrowed = shared.intersection(*(ids for ids in anchors.values() if ids))
        if narrowed:
            shared.intersection_update(narrowed)


def _has_stable_identity_group(query: MatchQuery, shared: set[str]) -> bool:
    if len(shared) != 1:
        return False
    channels = [
        channel
        for channel in query.identity_channels
        if channel.channel in {"ensembl_gene", "entrez_gene"}
        and channel.multiplicity_role in {"required_group", "alternative"}
        and channel.status == "present"
        and channel.values
    ]
    groups = _required_group_candidates(query, channels)
    if groups is None:
        return False
    nonempty = [ids for ids in groups.values() if ids]
    if not nonempty:
        return False
    # Independently sourced stable groups AND together; a single singleton is
    # sufficient, and several multi-valued groups may jointly pin one target.
    return set.intersection(*nonempty) == shared


def _optional_text_conflict_codes(
    query: MatchQuery, required_origins: set[str], target: str
) -> tuple[str, ...]:
    channels = [
        channel
        for channel in query.identity_channels
        if channel.multiplicity_role == "alternative"
        and channel.status == "present"
        and channel.values
        and channel.origin_group not in required_origins
    ]
    groups = _required_group_candidates(query, channels)
    if groups is None:
        return ()
    code_by_channel = {"HGNC_NAME": "symbol_conflict", "gene_name": "text_conflict"}
    codes: set[str] = set()
    for origin, ids in groups.items():
        if not ids or target in ids:
            continue
        names = {
            channel.channel for channel in channels if channel.origin_group == origin
        }
        if names <= code_by_channel.keys():
            codes.update(code_by_channel[name] for name in names)
    return tuple(sorted(codes))


def _check_required_group_text(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    candidates: tuple[Candidate, ...],
    methods: tuple[str, ...],
    shared: set[str],
    stable: bool,
) -> MatchResult | None:
    if stable:
        # Confirmed stable identity keeps the match; name/synonym conflicts are
        # surfaced as diagnostics on the matched path instead of overturning it.
        return None
    if query.use_synonyms and query.synonyms and query.ec_state == "unknown":
        return _result("source_unavailable", None, (), methods, ("source_unavailable",))
    if not _extended_references_available(
        query, catalog, _extended_text_supplied(query)
    ):
        return _result("source_unavailable", None, (), methods, ("source_unavailable",))
    for method in (EXACT_NAME, EXACT_SYNONYM):
        text_ids = set(_ids_of(candidates, method))
        if not shared or not text_ids:
            continue
        if method == EXACT_SYNONYM and not _synonym_allowed_as_text_evidence(
            query, candidates, pool=set(shared)
        ):
            # R3: uncorroborated synonym may not overturn a required-group match.
            continue
        if shared.isdisjoint(text_ids):
            return _result(
                "ambiguous",
                None,
                _ids(shared | text_ids),
                methods,
                ("ambiguous_match",),
            )
        # Compatible independent text may refine an ambiguous required group.
        shared.intersection_update(text_ids)
    return None


def _constrain_optional_groups(
    query: MatchQuery,
    groups: dict[str, set[str]],
    shared: set[str],
    methods: tuple[str, ...],
    stable: bool,
) -> MatchResult | None:
    optional = [
        c
        for c in query.identity_channels
        if c.multiplicity_role == "alternative" and c.status == "present" and c.values
    ]
    optional_groups = _required_group_candidates(query, optional)
    if optional_groups is None:
        return _result("source_unavailable", None, (), methods, ("source_unavailable",))
    for origin, group in optional_groups.items():
        if origin in groups:
            continue
        if stable and all(
            c.channel in {"HGNC_NAME", "gene_name"}
            for c in optional
            if c.origin_group == origin
        ):
            continue
        if shared and group:
            if shared.isdisjoint(group):
                return _result(
                    "ambiguous",
                    None,
                    _ids(shared | group),
                    methods,
                    ("ambiguous_match",),
                )
            shared.intersection_update(group)
    return None


def _constrain_group_anchors(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    candidates: tuple[Candidate, ...],
    methods: tuple[str, ...],
    shared: set[str],
) -> MatchResult | None:
    non_group = tuple(
        c for c in candidates if c.match_method not in _GROUP_METHODS.values()
    )
    if _required_anchor_gap(query, catalog, non_group):
        return _result("source_unavailable", None, (), methods, ("source_unavailable",))
    strong = _extended_strong_decision(query, catalog, non_group, methods)
    if strong is not None:
        if strong.match_status not in {"matched", "ambiguous"}:
            return strong
        anchor_ids = set(strong.candidate_target_ids)
        if shared and anchor_ids.isdisjoint(shared):
            return _result(
                "identity_conflict",
                None,
                _ids(shared | anchor_ids),
                methods,
                ("identity_conflict",),
            )
        shared.intersection_update(anchor_ids)
    elif query.target_id or query.uniprot_ids or query.hgnc_ids or query.gene_id:
        return _result("source_unavailable", None, (), methods, ("source_unavailable",))
    return None


def _required_anchor_gap(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    candidates: tuple[Candidate, ...],
) -> bool:
    for supplied, method in (
        (query.target_id, EXPLICIT),
        (query.hgnc_ids, HGNC),
        (query.gene_id, GENE_ID),
    ):
        if supplied and not _ids_of(candidates, method):
            return True
    targets = _species_targets(query, catalog)
    return any(
        not any(value in row.uniprot_ids for row in targets)
        for value in query.uniprot_ids
    )


_GROUP_METHODS = {
    "HGNC_NAME": HGNC_NAME,
    "ensembl_gene": ENSEMBL_GENE,
    "entrez_gene": ENTREZ_GENE,
    "gene_name": GENE_NAME,
}


def _unattributed_group_values(query: MatchQuery) -> bool:
    declared: dict[str, set[str]] = {
        method: set() for method in _GROUP_METHODS.values()
    }
    for channel in query.identity_channels:
        if channel.status == "present":
            declared[_GROUP_METHODS[channel.channel]].update(channel.values)
    return any(
        not set(values).issubset(declared[method])
        for method, values in (
            (ENSEMBL_GENE, query.ensembl_gene_ids),
            (ENTREZ_GENE, query.entrez_gene_ids),
            (HGNC_NAME, (*query.hgnc_names, *query.approved_hgnc_symbols)),
            (GENE_NAME, query.gene_names),
        )
    )


def _extended_text_supplied(
    query: MatchQuery,
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    names = (query.name,) if query.name else ()
    synonyms = ()
    if query.use_synonyms and query.ec_state == "absent":
        synonyms = _ids((*query.synonyms, *names))
    return (
        (EXACT_NAME, names),
        (EXACT_SYNONYM, synonyms),
    )


def _extended_references_exclude_matches(query: MatchQuery) -> bool:
    return bool(
        query.reference_results
        and not any(
            (
                query.target_id,
                query.uniprot_ids,
                query.hgnc_ids,
                query.gene_id,
                query.gene_symbol,
            )
        )
        and not (query.ec_state == "unknown" and (query.name or query.synonyms))
        and all(
            result.coverage_complete and result.status in {"no_hit", "incompatible"}
            for _, _, result in query.reference_results
        )
    )


def _independent_symbol_conflict_codes(
    candidates: tuple[Candidate, ...], target: str
) -> tuple[str, ...]:
    """Return a conflict when an independent symbol channel excludes target."""
    for method in (HGNC_NAME, GENE_SYMBOL):
        ids = set(_ids_of(candidates, method))
        if ids and target not in ids:
            return ("symbol_conflict",)
    return ()


def _required_group_candidates(
    query: MatchQuery, required: list[IdentityChannel]
) -> dict[str, set[str]] | None:
    results = {
        (method, value): result for method, value, result in query.reference_results
    }
    groups: dict[str, set[str]] = {}
    for channel in required:
        parsed = {
            item.value
            for raw in channel.raw_tokens
            for item in parse_channel_tokens(channel.channel, raw)
            if item.value is not None
        }
        if (
            channel.status != "present"
            or not channel.values
            or not channel.source_field
            or not channel.source_record
            or not channel.source_hash
            or set(channel.values) != parsed
            or channel.taxon not in (None, query.organism)
            or channel.entity_scope not in (None, "target")
            or channel.component_scope not in (None, "single_protein", "unspecified")
        ):
            return None
        group = groups.setdefault(channel.origin_group, set())
        method = _GROUP_METHODS[channel.channel]
        for value in channel.values:
            result = results.get((method, value))
            if result is None or not _reference_result_available(method, result):
                return None
            group.update(result.candidates)
    return groups


def _check_optional_groups(
    query: MatchQuery, target: str, methods: tuple[str, ...], stable: bool
) -> MatchResult | None:
    optional = [
        c
        for c in query.identity_channels
        if c.multiplicity_role == "alternative" and c.status == "present" and c.values
    ]
    groups = _required_group_candidates(query, optional)
    if groups is None:
        return _result("source_unavailable", None, (), methods, ("source_unavailable",))
    for origin, group in groups.items():
        if stable and all(
            c.channel in {"HGNC_NAME", "gene_name"}
            for c in optional
            if c.origin_group == origin
        ):
            continue
        if group and target not in group:
            return _result(
                "ambiguous", None, _ids({target, *group}), methods, ("ambiguous_match",)
            )
    return None


def _accumulate_strong_origin_ids(
    groups: dict[str, set[str]],
    origin_methods: dict[str, set[str]],
    query: MatchQuery,
    method: str,
    value: str,
    ids: set[str],
) -> None:
    if not ids:
        return
    for origin in _origins_for(query, method, value):
        groups.setdefault(origin, set()).update(ids)
        origin_methods.setdefault(origin, set()).add(method)


def _strong_method_origin_groups(
    query: MatchQuery,
    candidates: tuple[Candidate, ...],
) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """OR same-origin strong method hits before AND across origins."""
    groups: dict[str, set[str]] = {}
    origin_methods: dict[str, set[str]] = {}
    for method in (EXPLICIT, HGNC, GENE_ID, ENSEMBL_GENE, ENTREZ_GENE):
        for value, ids in _strong_value_hits(query, candidates, method):
            _accumulate_strong_origin_ids(
                groups, origin_methods, query, method, value, ids
            )
    return groups, origin_methods


def _origin_conflict_methods(
    origin_methods: dict[str, set[str]], origins: set[str]
) -> tuple[str, ...]:
    """Keep channel methods (METHOD_ORDER), never origin-group keys."""
    found = {method for origin in origins for method in origin_methods.get(origin, ())}
    return tuple(method for method in METHOD_ORDER if method in found)


def _extended_strong_decision(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    candidates: tuple[Candidate, ...],
    methods: tuple[str, ...],
) -> MatchResult | None:
    """Resolve strong identifier channels before considering text matches."""
    groups, origin_methods = _strong_method_origin_groups(query, candidates)
    unfiltered = {origin: set(ids) for origin, ids in groups.items()}
    # Each primary UniProt accession is its own exact channel unless origins say OR.
    targets = _species_targets(query, catalog)
    for accession in query.uniprot_ids:
        for origin in _origins_for(query, UNIPROT, accession):
            origin_methods.setdefault(origin, set()).add(UNIPROT)
            unfiltered.setdefault(origin, set()).update(
                t.target_id for t in catalog if accession in t.uniprot_ids
            )
            groups.setdefault(origin, set()).update(
                target.target_id
                for target in targets
                if accession in target.uniprot_ids
            )
    groups = {origin: ids for origin, ids in groups.items() if ids}
    unfiltered = {origin: ids for origin, ids in unfiltered.items() if ids}
    if len(unfiltered) >= 2 and not set.intersection(*unfiltered.values()):
        conflict_ids = _ids(tid for ids in unfiltered.values() for tid in ids)
        return _result(
            "identity_conflict",
            None,
            conflict_ids,
            _origin_conflict_methods(origin_methods, set(unfiltered)),
            ("identity_conflict",),
        )
    if groups:
        shared = set.intersection(*groups.values())
        if not shared:
            return _result(
                "identity_conflict",
                None,
                _ids(tid for ids in groups.values() for tid in ids),
                _origin_conflict_methods(origin_methods, set(groups)) or methods,
                ("identity_conflict",),
            )
        if len(shared) == 1:
            target = next(iter(shared))
            codes = _independent_text_conflict_codes(query, candidates, target, catalog)
            return _result(
                "matched", target, _ids(shared), _methods(candidates, shared), codes
            )
        return _result("ambiguous", None, _ids(shared), methods, ("ambiguous_match",))
    return None


_SYMBOL_TEXT_METHODS = frozenset({HGNC_NAME, GENE_SYMBOL})
_WEAK_TEXT_METHODS = frozenset({EXACT_NAME, GENE_NAME, EXACT_SYNONYM})
_SNAPSHOT_GATED_TEXT = frozenset({EXACT_NAME, EXACT_SYNONYM, GENE_SYMBOL})
_STRONG_METHODS = frozenset(
    {EXPLICIT, UNIPROT, HGNC, GENE_ID, ENSEMBL_GENE, ENTREZ_GENE}
)
_SYNONYM_CORROBORATORS = frozenset(
    {
        EXPLICIT,
        UNIPROT,
        HGNC,
        GENE_ID,
        ENSEMBL_GENE,
        ENTREZ_GENE,
        GENE_SYMBOL,
        HGNC_NAME,
    }
)


def _evidence_value_key(method: str, value: str) -> str:
    if method in {GENE_NAME, EXACT_NAME, EXACT_SYNONYM}:
        return normalize_text(value)
    if method == HGNC_NAME:
        return approved_symbol_key(value)
    if method == ENSEMBL_GENE:
        return parse_ensembl_gene(value).value or value
    if method == ENTREZ_GENE:
        return parse_entrez_gene(value).value or value
    if method == UNIPROT:
        return parse_uniprot_isoform(value).value or value
    return value


def _origins_for(query: MatchQuery, method: str, value: str) -> tuple[str, ...]:
    """All origin groups recorded for ``(method, value)``; never keep only the first."""
    key = _evidence_value_key(method, value)
    found: list[str] = []
    seen: set[str] = set()
    for recorded_method, recorded_value, origin in query.evidence_origins:
        if recorded_method != method:
            continue
        if _evidence_value_key(recorded_method, recorded_value) != key:
            continue
        if origin in seen:
            continue
        seen.add(origin)
        found.append(origin)
    if found:
        return tuple(found)
    # UniProt accessions stay independent unless an explicit origin was recorded.
    if method == UNIPROT:
        return (f"{UNIPROT}:{key}",)
    return (method,)


def _uniprot_value_hits(
    query: MatchQuery,
    candidates: tuple[Candidate, ...],
    catalog: tuple[CatalogTarget, ...] | None,
) -> list[tuple[str, set[str]]]:
    """Per-accession UniProt hits only; never copy the method union onto a no_hit."""
    collected = set(_ids_of(candidates, UNIPROT))
    if not collected:
        return []
    hits: list[tuple[str, set[str]]] = []
    for recorded_method, value, result in query.reference_results:
        if recorded_method != UNIPROT:
            continue
        ids = set(result.candidates) & collected
        if ids:
            hits.append((value, ids))
    if hits:
        return hits
    if catalog is not None:
        for accession in query.uniprot_ids:
            ids = {
                target.target_id
                for target in catalog
                if accession in target.uniprot_ids
            } & collected
            if ids:
                hits.append((accession, ids))
        return hits
    values = query.uniprot_ids
    if len(values) == 1:
        return [(values[0], collected)]
    return [(UNIPROT, collected)]


def _strong_value_hits(
    query: MatchQuery,
    candidates: tuple[Candidate, ...],
    method: str,
    catalog: tuple[CatalogTarget, ...] | None = None,
) -> list[tuple[str, set[str]]]:
    """Map each strong query value to the target IDs it contributes."""
    if method == UNIPROT:
        return _uniprot_value_hits(query, candidates, catalog)
    collected = set(_ids_of(candidates, method))
    if not collected:
        return []
    if method in {ENSEMBL_GENE, ENTREZ_GENE, HGNC, GENE_ID, EXPLICIT}:
        hits: list[tuple[str, set[str]]] = []
        for recorded_method, value, result in query.reference_results:
            if recorded_method != method:
                continue
            ids = set(result.candidates) & collected
            if ids:
                hits.append((value, ids))
        if hits:
            return hits
    values = _query_values(query, method)
    if not values:
        return [(method, collected)]
    if len(values) == 1:
        return [(values[0], collected)]
    return [(method, collected)]


def _optional_singleton(value: str | None) -> tuple[str, ...]:
    return () if value is None else (value,)


def _query_values(query: MatchQuery, method: str) -> tuple[str, ...]:
    extractors = {
        EXPLICIT: lambda q: _optional_singleton(q.target_id),
        UNIPROT: lambda q: q.uniprot_ids,
        HGNC: lambda q: q.hgnc_ids,
        GENE_ID: lambda q: _optional_singleton(q.gene_id),
        ENSEMBL_GENE: lambda q: q.ensembl_gene_ids,
        ENTREZ_GENE: lambda q: q.entrez_gene_ids,
        HGNC_NAME: _extended_hgnc_name_values,
        GENE_NAME: lambda q: q.gene_names,
        GENE_SYMBOL: lambda q: _optional_singleton(q.gene_symbol),
        EXACT_NAME: lambda q: _optional_singleton(q.name),
        EXACT_SYNONYM: lambda q: q.synonyms,
    }
    extractor = extractors.get(method)
    return () if extractor is None else extractor(query)


def _text_value_hits(
    query: MatchQuery, candidates: tuple[Candidate, ...], method: str
) -> list[tuple[str, set[str]]]:
    """Map each query value to the target IDs it contributes on ``method``."""
    collected = set(_ids_of(candidates, method))
    if not collected:
        return []
    if method in {
        HGNC_NAME,
        GENE_NAME,
        ENSEMBL_GENE,
        ENTREZ_GENE,
        EXACT_NAME,
        EXACT_SYNONYM,
    }:
        hits: list[tuple[str, set[str]]] = []
        for recorded_method, value, result in query.reference_results:
            if recorded_method != method:
                continue
            ids = set(result.candidates) & collected
            if ids:
                hits.append((value, ids))
        if hits:
            return hits
    values = _query_values(query, method)
    if not values:
        return [(method, collected)]
    if len(values) == 1:
        return [(values[0], collected)]
    # Without per-value hits we cannot split by origin safely; keep one method unit.
    return [(method, collected)]


def _strong_evidence_origins(
    query: MatchQuery,
    candidates: tuple[Candidate, ...],
    catalog: tuple[CatalogTarget, ...] | None = None,
) -> frozenset[str]:
    """Origins of strong values with nonempty hits only (never no_hit siblings)."""
    origins: set[str] = set()
    for method in _STRONG_METHODS:
        for value, ids in _strong_value_hits(query, candidates, method, catalog):
            if not ids:
                continue
            origins.update(_origins_for(query, method, value))
    return frozenset(origins)


def _merge_origin_hit_group(
    groups: dict[str, tuple[set[str], set[str]]],
    query: MatchQuery,
    method: str,
    value: str,
    ids: set[str],
) -> None:
    for origin in _origins_for(query, method, value):
        methods_so_far, ids_so_far = groups.get(origin, (set(), set()))
        groups[origin] = (methods_so_far | {method}, ids_so_far | ids)


def _origin_conflict_evidence_groups(
    query: MatchQuery,
    candidates: tuple[Candidate, ...],
    catalog: tuple[CatalogTarget, ...] | None = None,
) -> dict[str, tuple[set[str], set[str]]]:
    """OR strong and text hits inside each origin before conflict diagnosis."""
    groups: dict[str, tuple[set[str], set[str]]] = {}
    for method in _STRONG_METHODS:
        for value, ids in _strong_value_hits(query, candidates, method, catalog):
            _merge_origin_hit_group(groups, query, method, value, ids)
    for method in (*_SYMBOL_TEXT_METHODS, *_WEAK_TEXT_METHODS):
        for value, ids in _text_value_hits(query, candidates, method):
            _merge_origin_hit_group(groups, query, method, value, ids)
    return groups


def _codes_for_independent_text_conflicts(
    groups: dict[str, tuple[set[str], set[str]]], target: str
) -> tuple[str, ...]:
    codes: list[str] = []
    text_methods_all = _SYMBOL_TEXT_METHODS | _WEAK_TEXT_METHODS
    for methods_in_group, ids in groups.values():
        if target in ids:
            continue
        text_methods = methods_in_group & text_methods_all
        if not text_methods:
            continue
        code = (
            "symbol_conflict"
            if text_methods & _SYMBOL_TEXT_METHODS
            else "text_conflict"
        )
        if code not in codes:
            codes.append(code)
    return tuple(codes)


def _independent_text_conflict_codes(
    query: MatchQuery,
    candidates: tuple[Candidate, ...],
    target: str,
    catalog: tuple[CatalogTarget, ...] | None = None,
) -> tuple[str, ...]:
    """Surface conflicts on origin groups, not on alternative values of one origin."""
    return _codes_for_independent_text_conflicts(
        _origin_conflict_evidence_groups(query, candidates, catalog), target
    )


def _extended_references_available(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    supplied: tuple[tuple[str, tuple[str, ...]], ...],
) -> bool:
    results = {
        (method, value): result for method, value, result in query.reference_results
    }
    for method, values in supplied:
        for value in values:
            result = results.get((method, value))
            if result is None or not _reference_result_available(method, result):
                return False
            # The typed catalog and scoped edge index must describe the same
            # search. A dangling edge is not a provider identity witness.
            actual = _ids(
                t.target_id
                for t in _species_targets(query, catalog)
                if _extended_catalog_holds(method, t, value, query)
            )
            if set(actual) != set(result.candidates):
                return False
    return True


def _extended_catalog_holds(
    method: str, target: CatalogTarget, value: str, query: MatchQuery
) -> bool:
    """Whether the typed catalog records ``value`` for the extended channel."""
    if method == ENSEMBL_GENE:
        return value in target.ensembl_gene_ids
    if method == ENTREZ_GENE:
        return value in target.entrez_gene_ids
    if method == GENE_NAME:
        normalized = normalize_text(value)
        return bool(normalized) and normalized in _normalized_text_values(
            target.gene_names
        )
    if method == HGNC_NAME:
        key = approved_symbol_key(value)
        return bool(key) and key in _hgnc_name_keys(_target_hgnc_name_values(target))
    if method == EXACT_NAME:
        normalized = normalize_text(value)
        return bool(normalized) and normalized in _normalized_text_values(
            target.full_names or ()
        )
    if method == EXACT_SYNONYM:
        normalized = normalize_text(value)
        return bool(normalized) and (
            normalized in map(normalize_text, target.synonyms)
            or (
                normalized in map(normalize_text, target.names)
                and (
                    normalized in map(normalize_text, query.synonyms)
                    or (
                        query.name is not None
                        and normalized == normalize_text(query.name)
                        and not _extended_catalog_holds(
                            EXACT_NAME, target, value, query
                        )
                    )
                )
            )
        )
    return False


def _reference_result_available(method: str, result: SearchResult) -> bool:
    return not (
        result.status in {"unknown", "resource_limit"}
        or any(entry.decision == "unresolved" for entry in result.ledger)
        or any(
            entry.decision == "rejected_with_proof"
            and entry.target_id in result.candidates
            for entry in result.ledger
        )
        or (
            result.status == "ambiguous"
            and any(entry.decision == "accepted" for entry in result.ledger)
        )
        or (
            method in {HGNC_NAME, GENE_NAME, EXACT_NAME, EXACT_SYNONYM}
            and not result.coverage_complete
        )
    )


def _synonym_allowed_as_text_evidence(
    query: MatchQuery,
    candidates: tuple[Candidate, ...],
    *,
    pool: set[str] | None,
) -> bool:
    """R3: uncorroborated synonym only when no other matching options remain."""
    if (
        not query.use_synonyms
        or query.ec_state != "absent"
        or not _ids_of(candidates, EXACT_SYNONYM)
    ):
        return False
    other_text = any(
        _ids_of(candidates, method)
        for method in (HGNC_NAME, EXACT_NAME, GENE_NAME, GENE_SYMBOL)
    )
    if other_text or pool is not None:
        synonym_ids = set(_ids_of(candidates, EXACT_SYNONYM))
        return any(
            synonym_ids & set(_ids_of(candidates, method))
            for method in _SYNONYM_CORROBORATORS
        )
    return True


def _text_methods(
    query: MatchQuery,
    candidates: tuple[Candidate, ...],
    *,
    pool: set[str] | None,
) -> tuple[str, ...]:
    """Text channels under R2/R3. Synonym needs corroboration when options remain."""
    methods = (HGNC_NAME, EXACT_NAME, GENE_NAME, GENE_SYMBOL)
    if _synonym_allowed_as_text_evidence(query, candidates, pool=pool):
        return (*methods, EXACT_SYNONYM)
    return methods


def _text_evidence_groups(
    query: MatchQuery,
    candidates: tuple[Candidate, ...],
    *,
    pool: set[str] | None,
    exclude_origins: frozenset[str] = frozenset(),
) -> list[tuple[str, set[str]]]:
    """Collapse same-origin text values (OR) before AND across origins."""
    groups: dict[str, set[str]] = {}
    for method in _text_methods(query, candidates, pool=pool):
        for value, ids in _text_value_hits(query, candidates, method):
            for origin in _origins_for(query, method, value):
                if origin in exclude_origins:
                    continue
                groups.setdefault(origin, set()).update(ids)
    return list(groups.items())


def _text_needs_snapshot_complete(
    query: MatchQuery,
    candidates: tuple[Candidate, ...],
    *,
    pool: set[str] | None,
) -> bool:
    """Name/synonym/symbol uniqueness needs a complete catalog search."""
    gated = [
        method
        for method in _text_methods(query, candidates, pool=pool)
        if method in _SNAPSHOT_GATED_TEXT and _ids_of(candidates, method)
    ]
    if not gated:
        return False
    # Scoped reference coverage can replace whole-catalog completeness.
    covered = {
        method
        for method, _value, result in query.reference_results
        if method in gated and result.coverage_complete
    }
    return any(method not in covered for method in gated)


def _narrow_text_groups_to_pool(
    groups: list[tuple[str, set[str]]],
    pool: set[str],
    methods: tuple[str, ...],
) -> MatchResult | list[tuple[str, set[str]]] | None:
    """Keep only in-pool text; outside independent groups block uniqueness."""
    narrowed: list[tuple[str, set[str]]] = []
    outside: set[str] = set()
    for origin, ids in groups:
        inside = ids & pool
        if inside:
            narrowed.append((origin, inside))
        elif ids:
            outside |= ids
    if outside:
        return _result(
            "ambiguous",
            None,
            _ids(pool | outside),
            methods,
            ("text_conflict", "ambiguous_match"),
        )
    return narrowed or None


def _extended_text_decision(
    query: MatchQuery,
    candidates: tuple[Candidate, ...],
    _everyone: tuple[str, ...],
    methods: tuple[str, ...],
    *,
    pool: set[str] | None,
    strong_origins: frozenset[str],
    snapshot_complete: bool,
    catalog: tuple[CatalogTarget, ...] | None = None,
) -> MatchResult | None:
    """Apply R2/R3 text after stable IDs. Channel order never picks A over B."""
    # Same-origin text must not AND-narrow a strong multi-set (Codex P2).
    exclude = strong_origins if pool is not None else frozenset()
    groups = _text_evidence_groups(
        query, candidates, pool=pool, exclude_origins=exclude
    )
    if not groups:
        return None
    if pool is not None:
        narrowed = _narrow_text_groups_to_pool(groups, pool, methods)
        if not isinstance(narrowed, list):
            return narrowed
        groups = narrowed
    shared = set.intersection(*(ids for _, ids in groups))
    union = set.union(*(ids for _, ids in groups))
    if not shared:
        return _result(
            "ambiguous",
            None,
            _ids(union),
            methods,
            ("text_conflict", "ambiguous_match"),
        )
    if len(shared) != 1:
        return _result("ambiguous", None, _ids(shared), methods, ("ambiguous_match",))
    if (
        _text_needs_snapshot_complete(query, candidates, pool=pool)
        and not snapshot_complete
    ):
        return _result(
            "source_unavailable", None, _ids(shared), methods, ("source_unavailable",)
        )
    target = next(iter(shared))
    codes = _independent_text_conflict_codes(query, candidates, target, catalog)
    return _result("matched", target, (target,), _methods(candidates, {target}), codes)


def _anchor_identity(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    candidates: tuple[Candidate, ...],
) -> MatchResult | None:
    """Apply anchor priority only after checking every trusted identity channel."""
    if not query.prioritize_anchors or query.organism is None:
        return None
    channels = _exact_channels(query, catalog, candidates, unfiltered=True)
    if query.require_known_species:
        channels = [
            channel for channel in channels if channel[0] in {EXPLICIT, UNIPROT}
        ]
    conflict = _identity_conflict([*channels, (HGNC, _ids_of(candidates, HGNC))])
    if conflict is not None:
        return conflict
    if not query.require_known_species and any(
        method == UNIPROT and not ids
        for method, ids in _exact_channels(query, catalog, candidates)
    ):
        everyone = _ids(candidate.target_id for candidate in candidates)
        if everyone:
            return _result(
                "ambiguous",
                None,
                everyone,
                _methods(candidates, set(everyone)),
                ("ambiguous_match",),
            )
        return None
    return _preferred_identity(candidates, explicit_target_id=query.target_id)


def _ranked_text_identity(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    candidates: tuple[Candidate, ...],
) -> MatchResult | None:
    if query.organism is None or query.target_id is not None:
        return None
    for method in (EXACT_NAME, EXACT_SYNONYM):
        ids = _ids_of(candidates, method)
        if not ids:
            continue
        if len(ids) != 1:
            return None
        if any(
            known_ids and ids[0] not in known_ids
            for _, known_ids in _exact_channels(query, catalog, candidates)
        ):
            return None
        variants = tuple(
            t for t in _species_targets(query, catalog) if t.target_id == ids[0]
        )
        if variants and all(
            _compatible_text_variant(query, target)
            and (method == EXACT_NAME or _corroborates_synonym(query, target))
            for target in variants
        ):
            return _result("matched", ids[0], ids, (method,), ())
        return None
    return None


def _compatible_text_variant(query: MatchQuery, target: CatalogTarget) -> bool:
    pairs = (
        (query.hgnc_ids, target.hgnc_ids),
        (
            _gene_names(query) if query.gene_symbol else (),
            (target.gene_symbol.casefold(),) if target.gene_symbol else (),
        ),
        (
            (query.gene_id,) if query.gene_id else (),
            (target.gene_id,) if target.gene_id else (),
        ),
    )
    compatible_uniprot = set(query.uniprot_ids).issubset(target.uniprot_ids) or (
        query.require_known_species and not target.uniprot_ids
    )
    return compatible_uniprot and all(
        not supplied or not recorded or not set(supplied).isdisjoint(recorded)
        for supplied, recorded in pairs
    )


def _gene_names(query: MatchQuery) -> set[str]:
    return {
        value.casefold() for value in (*query.gene_aliases, query.gene_symbol) if value
    }


def _corroborates_synonym(query: MatchQuery, target: CatalogTarget) -> bool:
    """A shared alias alone cannot identify a variant with sparse provider IDs."""
    return bool(
        (query.gene_id and query.gene_id == target.gene_id)
        or (target.gene_symbol and target.gene_symbol.casefold() in _gene_names(query))
    )


def _preferred_identity(
    candidates: tuple[Candidate, ...], *, explicit_target_id: str | None = None
) -> MatchResult | None:
    """Choose a same-species anchor before consulting lower-priority channels."""
    hgnc = set(_ids_of(candidates, HGNC))
    uniprot = set(_ids_of(candidates, UNIPROT))
    targets = hgnc | uniprot
    if not targets:
        return None
    if explicit_target_id is not None:
        explicit = _ids_of(candidates, EXPLICIT)
        if not explicit:
            return None
        conflict = _identity_conflict(
            [(EXPLICIT, explicit), (UNIPROT, _ids(uniprot)), (HGNC, _ids(hgnc))]
        )
        if conflict is not None:
            return conflict
    target_ids = _ids(targets)
    methods = tuple(method for method, ids in ((UNIPROT, uniprot), (HGNC, hgnc)) if ids)
    if len(target_ids) == 1:
        return _result("matched", target_ids[0], target_ids, methods, ())
    if hgnc and uniprot and hgnc.isdisjoint(uniprot):
        return _result(
            "identity_conflict", None, target_ids, methods, ("identity_conflict",)
        )
    return _result("ambiguous", None, target_ids, methods, ("ambiguous_match",))


def _identity_conflict(
    channels: list[tuple[str, tuple[str, ...]]],
) -> MatchResult | None:
    nonempty = [(method, ids) for method, ids in channels if ids]
    if len(nonempty) >= 2 and not set.intersection(*(set(ids) for _, ids in nonempty)):
        conflict_ids = _union(*(ids for _, ids in nonempty))
        methods = {method for method, _ in nonempty}
        return _result(
            "identity_conflict",
            None,
            conflict_ids,
            tuple(method for method in METHOD_ORDER if method in methods),
            ("identity_conflict",),
        )
    return None


def _variant_species_conflict(
    query: MatchQuery, catalog: tuple[CatalogTarget, ...]
) -> MatchResult | None:
    """A shared public ID cannot hide contradictory species-specific accessions."""
    if query.organism is None:
        return None
    variants = _multiple_species_ids(catalog)
    for accession in query.uniprot_ids:
        hits = _wrong_species_hits(query, catalog, accession)
        if any(item.target_id in variants for item in hits):
            return _result(
                "identity_conflict",
                None,
                _ids(item.target_id for item in hits),
                (UNIPROT,),
                ("identity_conflict",),
            )
    return None


def _multiple_species_ids(catalog: tuple[CatalogTarget, ...]) -> set[str]:
    variants: dict[str, set[str | None]] = {}
    for target in catalog:
        variants.setdefault(target.target_id, set()).add(target.species)
    return {key for key, species in variants.items() if len(species) > 1}


def _wrong_species_hits(
    query: MatchQuery, catalog: tuple[CatalogTarget, ...], accession: str
) -> list[CatalogTarget]:
    hits = [item for item in catalog if accession in item.uniprot_ids]
    if any(item.species == query.organism for item in hits):
        return []
    return hits


def _explicit_species_gap(
    query: MatchQuery, catalog: tuple[CatalogTarget, ...]
) -> bool:
    if query.organism is not None or query.target_id is None:
        return False
    variants = [item for item in catalog if item.target_id == query.target_id]
    if query.uniprot_ids:
        variants = [
            item
            for item in variants
            if set(item.uniprot_ids).intersection(query.uniprot_ids)
        ]
    return len({item.species for item in variants}) > 1


def _missing_identity_input(
    query: MatchQuery,
    uniprot_species_gap: bool,
) -> bool:
    gene_blocked = query.organism is None and (
        query.gene_symbol is not None or query.gene_id is not None
    )
    return uniprot_species_gap or gene_blocked


def enforce_match_invariant(result: MatchResult) -> MatchResult:
    """Matched requires a target id. Any other status must not carry one."""
    matched_without_id = (
        result.match_status == "matched" and not result.matched_target_id
    )
    id_without_matched = (
        bool(result.matched_target_id) and result.match_status != "matched"
    )
    if matched_without_id or id_without_matched:
        return MatchResult(
            match_status="contract_error",
            matched_target_id=None,
            candidate_target_ids=result.candidate_target_ids,
            match_method=(),
            match_evidence_ids=result.match_evidence_ids,
            diagnostics=(
                Diagnostic(
                    "contract_error",
                    "error",
                    "matched_target_id is inconsistent with match_status",
                ),
            ),
        )
    return result


def _uniprot_ids(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
) -> tuple[tuple[str, ...], bool]:
    hits = tuple(
        target for target in catalog if set(target.uniprot_ids) & set(query.uniprot_ids)
    )
    selected = _species_targets(query, hits)
    species_gap = (
        query.organism is None and len({target.species for target in hits}) > 1
    )
    return _ids(target.target_id for target in selected), species_gap


def _ids_of(candidates: tuple[Candidate, ...], *methods: str) -> tuple[str, ...]:
    selected = set(methods)
    return _ids(
        candidate.target_id
        for candidate in candidates
        if candidate.match_method in selected
    )


def _methods(
    candidates: tuple[Candidate, ...], target_ids: set[str]
) -> tuple[str, ...]:
    found = {
        candidate.match_method
        for candidate in candidates
        if candidate.target_id in target_ids
    }
    return tuple(method for method in METHOD_ORDER if method in found)


def _matches_requested_species(
    query: MatchQuery, catalog: tuple[CatalogTarget, ...], target_id: str
) -> bool:
    return query.organism is None or any(
        target.target_id == target_id and target.species == query.organism
        for target in catalog
    )


def _exact_channels(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    candidates: tuple[Candidate, ...],
    *,
    unfiltered: bool = False,
) -> list[tuple[str, tuple[str, ...]]]:
    channels: list[tuple[str, tuple[str, ...]]] = []
    if query.target_id is not None:
        channels.append((EXPLICIT, _ids_of(candidates, EXPLICIT)))
    targets = catalog if unfiltered else _species_targets(query, catalog)
    for identifier in query.uniprot_ids:
        hits = _ids(
            target.target_id for target in targets if identifier in target.uniprot_ids
        )
        channels.append((UNIPROT, hits))
    if query.organism is not None:
        channels.extend(
            (method, _ids_of(candidates, method))
            for method, supplied in (
                (GENE_ID, query.gene_id),
                (GENE_SYMBOL, query.gene_symbol),
            )
            if supplied is not None
        )
    return channels


def _single_agreement(
    channels: list[tuple[str, tuple[str, ...]]],
) -> str | None:
    nonempty = [set(ids) for _, ids in channels]
    if not nonempty:
        return None
    shared = set.intersection(*nonempty)
    if len(shared) == 1 and all(item == shared for item in nonempty):
        return next(iter(shared))
    return None


def _ids(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted(set(values)))


def _union(*groups: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(sorted({value for group in groups for value in group}))


def _result(
    status: str,
    matched: str | None,
    candidates: tuple[str, ...],
    method: tuple[str, ...],
    codes: tuple[str, ...],
) -> MatchResult:
    diagnostics = tuple(Diagnostic(code, "warning", code) for code in codes)
    return enforce_match_invariant(
        MatchResult(
            match_status=status,
            matched_target_id=matched,
            candidate_target_ids=candidates,
            match_method=method,
            match_evidence_ids=(),
            diagnostics=diagnostics,
        )
    )


def _attach_auxiliary_diagnostics(
    query: MatchQuery,
    catalog: tuple[CatalogTarget, ...],
    result: MatchResult,
) -> MatchResult:
    """Record unknown/divergent auxiliary UniProt xrefs without changing status.

    Auxiliary hits never open exact channels and never promote name-only rows
    to ``matched`` (RF-002 / ``identifier_roles.MATCHING_POLICY_VERSION``).
    """
    if not query.auxiliary_uniprot_ids:
        return result
    extras: list[Diagnostic] = []
    targets = _species_targets(query, catalog)
    for accession in query.auxiliary_uniprot_ids:
        hits = _ids(
            target.target_id for target in targets if accession in target.uniprot_ids
        )
        if not hits:
            extras.append(
                Diagnostic(
                    UNKNOWN_AUXILIARY,
                    "info",
                    f"{UNKNOWN_AUXILIARY}:{accession}",
                )
            )
            continue
        # RF-002: warn when any catalog hit differs from the primary decision,
        # even if the matched target is also among the hits.
        if result.matched_target_id is not None and any(
            target_id != result.matched_target_id for target_id in hits
        ):
            extras.append(
                Diagnostic(
                    AUXILIARY_DIVERGENCE,
                    "warning",
                    f"{AUXILIARY_DIVERGENCE}:{accession}",
                )
            )
    if not extras:
        return result
    return MatchResult(
        match_status=result.match_status,
        matched_target_id=result.matched_target_id,
        candidate_target_ids=result.candidate_target_ids,
        match_method=result.match_method,
        match_evidence_ids=result.match_evidence_ids,
        diagnostics=(*result.diagnostics, *extras),
    )

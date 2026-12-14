"""Reconcile source-bound EC annotations before classifying a joined target."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict

from .identity_channels import classify_ec_input_state
from .normalization import parse_ec_numbers


def _source_evidence(
    provider: str,
    source: Mapping[str, object],
    component_accessions: tuple[str, ...],
    tokenize: Callable[[object], tuple[str, ...]],
    *,
    allow_preliminary: bool,
) -> tuple[dict[str, object], dict[int, set[str]]]:
    raw = source.get("raw")
    malformed = False
    try:
        tokens = tokenize(raw)
    except ValueError:
        tokens = ()
        malformed = True
    parsed = sorted(
        set(parse_ec_numbers("|".join(tokens), allow_preliminary=allow_preliminary)),
        key=lambda token: token.raw,
    )
    accession = source.get("accession")
    bound = source.get("bound") is True and len(component_accessions) == 1
    if provider == "uniprot":
        bound = bound and component_accessions == (accession,)
    groups: dict[int, set[str]] = {}
    if bound:
        for token in parsed:
            if token.valid:
                groups.setdefault(int(token.confirmed_levels[0]), set()).add(token.raw)
    evidence = {
        "provider": provider,
        "column": source.get("column"),
        "source_hash": source.get("source_hash"),
        "target_id": source.get("target_id"),
        "primary_component_id": source.get("primary_component_id"),
        "accession": component_accessions[0]
        if provider == "chembl" and bound
        else accession,
        "taxonomy_id": source.get("taxonomy_id"),
        "component_bound": bound,
        "availability": classify_ec_input_state("|".join(tokens) or None),
        "raw": raw,
        "malformed_source_encoding": malformed,
        "preliminary_allowed": allow_preliminary,
        "parsed": [asdict(token) for token in parsed],
        "groups": sorted(groups),
    }
    return evidence, groups


def reconcile_ec_sources(
    sources: Mapping[str, object],
    *,
    component_accessions: tuple[str, ...],
    tokenize: Callable[[object], tuple[str, ...]],
    allow_preliminary: bool = False,
) -> tuple[str | None, dict[str, object]]:
    """Preserve source observations and classify only compatible, bound evidence.

    ``selected`` is filled only for ``single_group`` (or the unassigned
    ``unavailable`` sentinel). ``multiple_reported``, ``conflicting_sources``,
    and later ``conflicting_activity_name`` leave the kernel EC field empty.
    """
    evidence = []
    accepted = []
    for provider in ("chembl", "uniprot"):
        source = sources.get(provider)
        record, groups = _source_evidence(
            provider,
            source if isinstance(source, Mapping) else {},
            component_accessions,
            tokenize,
            allow_preliminary=allow_preliminary,
        )
        evidence.append(record)
        if groups:
            accepted.append(groups)
    reported = sorted({group for item in accepted for group in item})
    selected = None
    if not reported:
        status = "unassigned"
        if any(
            item["component_bound"] and item["availability"] == "unavailable"
            for item in evidence
        ):
            selected = "unavailable"
    elif len(accepted) == 2 and accepted[0].keys() != accepted[1].keys():
        status = "conflicting_sources"
    elif len(reported) > 1:
        status = "multiple_reported"
    else:
        status = "single_group"
        selected = "|".join(
            sorted(set.union(*(item[reported[0]] for item in accepted)))
        )
    return selected, {
        "version": "1.0.0",
        "status": status,
        "groups": reported,
        "sources": evidence,
    }


def has_reported_ec_without_selection(business: Mapping[str, object]) -> bool:
    """Bound observations still constrain identity matching when no EC was selected."""
    if not isinstance(business.get("target_ec_sources_v1"), Mapping):
        return False
    observed = business.get("target_ec_reconciliation_v1")
    if not isinstance(observed, Mapping):
        return False
    return observed.get("status") in {
        "multiple_reported",
        "conflicting_sources",
        "conflicting_activity_name",
    } and bool(observed.get("groups"))


def reconciliation_has_only_valid_tokens(reconciled: Mapping[str, object]) -> bool:
    """Reject mixtures whose reported groups omit invalid source tokens."""
    sources = reconciled.get("sources")
    return isinstance(sources, list) and all(
        map(_source_has_only_valid_tokens, sources)
    )


def _source_has_only_valid_tokens(source: object) -> bool:
    if not isinstance(source, Mapping):
        return False
    parsed = source.get("parsed")
    if not isinstance(parsed, list):
        return False
    return all(
        isinstance(token, Mapping) and token.get("valid") is True for token in parsed
    )

"""Separate observed EC labels from reaction evidence in offline RF-214 checks."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .ec_carryover_audit import classify_token
from .normalization import parse_ec_numbers


@dataclass(frozen=True, slots=True)
class ECLabels:
    """Observed labels only. A transfer never supplies a successor by itself."""

    complete: tuple[str, ...]
    partial: tuple[str, ...]
    transferred: tuple[str, ...]
    invalid: tuple[str, ...]


def _specified(value: str) -> bool:
    return value.strip().casefold() not in ("", "unknown", "unspecified")


def ec_labels(raw: str | None) -> ECLabels:
    """Preserve coexisting codes, including several in one top-level group."""
    if raw is None or raw.strip().casefold() == "unknown":
        return ECLabels((), (), (), ())
    complete, partial, transferred, invalid = [], [], [], []
    for code in sorted({item.raw for item in parse_ec_numbers(raw)}):
        token = classify_token(code)
        if not token["valid"]:
            invalid.append(code)
        elif token["transferred"]:
            transferred.append(code)
        elif token["incomplete"]:
            partial.append(code)
        else:
            complete.append(code)
    return ECLabels(tuple(complete), tuple(partial), tuple(transferred), tuple(invalid))


@dataclass(frozen=True, slots=True)
class ActivityScope:
    """A component of one target and the exact form assayed."""

    target_id: str
    component_id: str
    accession: str
    taxon: str
    component_form: str

    def __post_init__(self) -> None:
        for value in (
            self.target_id,
            self.component_id,
            self.accession,
            self.taxon,
            self.component_form,
        ):
            if not _specified(value):
                raise ValueError("incomplete activity scope")


@dataclass(frozen=True, slots=True)
class Assay:
    """One primary observation, with its source version and measured object."""

    scope: ActivityScope
    ec: str
    reaction: str
    primary_id: str
    source_version: str
    measured_object: str
    outcome: str


@dataclass(frozen=True, slots=True)
class ActivityEvidence:
    """A single question about this reaction, never a classification decision."""

    scope: ActivityScope
    ec: str
    reaction: str
    status: str
    primary_ids: tuple[str, ...]
    observations: tuple[Assay, ...]


def _supports(assay: Assay, scope: ActivityScope, ec: str, reaction: str) -> bool:
    return (
        assay.scope == scope
        and assay.ec == ec
        and assay.reaction == reaction
        and assay.measured_object == "subunit"
        and assay.outcome in ("active", "inactive")
        and _specified(assay.primary_id)
        and _specified(assay.source_version)
    )


def evaluate_activity(
    scope: ActivityScope,
    *,
    ec: str,
    reaction: str,
    assays: Iterable[Assay],
    applicable: bool = True,
) -> ActivityEvidence:
    """Only an explicit assay can establish activity or inactivity for one reaction."""
    if not applicable:
        return ActivityEvidence(scope, ec, reaction, "not_applicable", (), ())
    if not _specified(reaction) or ec_labels(ec).complete != (ec,):
        return ActivityEvidence(scope, ec, reaction, "unknown", (), ())
    observations = tuple(
        sorted(
            {a for a in assays if _supports(a, scope, ec, reaction)},
            key=lambda a: (a.primary_id, a.outcome, a.source_version),
        )
    )
    outcomes = {a.outcome for a in observations}
    status = "conflict" if len(outcomes) > 1 else next(iter(outcomes), "unknown")
    return ActivityEvidence(
        scope,
        ec,
        reaction,
        status,
        tuple(sorted({a.primary_id for a in observations})),
        observations,
    )

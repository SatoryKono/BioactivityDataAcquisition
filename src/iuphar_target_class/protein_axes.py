"""Read-only RF-214 projection of independent, component-bound observations."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from hashlib import sha256

from .molecular_function import FunctionEvidence, FunctionScope
from .protein_activity import ActivityEvidence, ActivityScope, evaluate_activity
from .protein_family_axis import ProteinFamily


@dataclass(frozen=True, slots=True)
class FamilyMembership:
    """A verified provider lookup and the identity of the component it covers."""

    subject: FunctionScope
    membership: ProteinFamily


@dataclass(frozen=True, slots=True)
class ProteinAxes:
    """Observations only. The physical classification is not an output of this join."""

    subject: FunctionScope
    membership: ProteinFamily | None
    functions: tuple[FunctionEvidence, ...]
    reactions: tuple[ActivityEvidence, ...]
    primary_references: tuple[str, ...]

    @property
    def protein_family_ids(self) -> tuple[str, ...]:
        """Return only directly reviewed memberships."""
        return self.membership.protein_family_ids if self.membership else ()

    @property
    def protein_subfamily_ids(self) -> tuple[str, ...]:
        """Preserve explicit subfamilies independently of functions."""
        return self.membership.protein_subfamily_ids if self.membership else ()

    @property
    def catalytic_status(self) -> str:
        """A negative finding for one reaction does not generalize to a protein."""
        states = {item.status for item in self.reactions}
        if "conflict" in states:
            return "conflict"
        if "active" in states:
            return "active"
        if states == {"not_applicable"}:
            return "not_applicable"
        return "unknown"


def _function_index(
    subject: FunctionScope, observations: Iterable[FunctionEvidence]
) -> tuple[FunctionEvidence, ...]:
    by_term: dict[str, FunctionEvidence] = {}
    for obs in observations:
        if obs.scope != subject:
            raise ValueError("foreign function component")
        if obs.term in by_term and by_term[obs.term] != obs:
            raise ValueError("competing function snapshots")
        by_term[obs.term] = obs
    return tuple(by_term[k] for k in sorted(by_term))


def _reaction_index(
    subject: FunctionScope,
    form: str,
    observations: Iterable[ActivityEvidence],
    excluded: frozenset[tuple[str, str]],
) -> tuple[ActivityEvidence, ...]:
    by_question: dict[tuple[str, str], ActivityEvidence] = {}
    for obs in observations:
        expected = ActivityScope(
            subject.target_id,
            str(subject.component_id),
            subject.accession,
            str(subject.taxon),
            form,
        )
        if obs.scope != expected or subject.product != subject.accession:
            raise ValueError("foreign activity form")
        verified = evaluate_activity(
            expected,
            ec=obs.ec,
            reaction=obs.reaction,
            assays=obs.observations,
            applicable=(obs.ec, obs.reaction) not in excluded,
        )
        if obs != verified:
            raise ValueError("unsupported activity result")
        key = (obs.ec, obs.reaction)
        if key in by_question and by_question[key] != obs:
            raise ValueError("competing activity results")
        by_question[key] = obs
    return tuple(by_question[k] for k in sorted(by_question))


def integrate_axes(
    subject: FunctionScope,
    *,
    form: str,
    family: FamilyMembership | None = None,
    functions: Iterable[FunctionEvidence] = (),
    reactions: Iterable[ActivityEvidence] = (),
    excluded: frozenset[tuple[str, str]] = frozenset(),
) -> ProteinAxes:
    """Keep independent axes and count a primary reference only once across GO and EC."""
    if sha256(form.encode()).hexdigest() != subject.description_sha256:
        raise ValueError("description mismatch")
    if family and family.subject != subject:
        raise ValueError("foreign family component")
    terms = _function_index(subject, functions)
    activities = _reaction_index(subject, form, reactions, excluded)
    references = {ref for obs in terms for ref in obs.primary_references}
    references.update(ref for item in activities for ref in item.primary_ids)
    return ProteinAxes(
        subject,
        family.membership if family else None,
        terms,
        activities,
        tuple(sorted(references)),
    )

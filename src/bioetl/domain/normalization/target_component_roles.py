"""Bind proven biological roles to target components and whole complexes.

The vocabulary is local to TC-RF-215. A ChEMBL ``relationship`` value is
composition, not a biological role. Historical Gold and Silver columns stay
unchanged; callers project assertions from the original component objects.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import NamedTuple

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_component_role_subjects import (
    RoleSubject,
    assertion_key,
    bind_complex_subject,
    bind_component_subjects,
    complex_subject_key,
    component_subject_key,
    decode_target_components,
)
from bioetl.domain.normalization.target_component_role_vocabulary import (
    ROLE_BOUNDARIES,
    ROLE_IDS,
    ROLE_VOCABULARY_VERSION,
    normalize_role_id,
)

__all__ = [
    "ROLE_BOUNDARIES",
    "ROLE_IDS",
    "ROLE_VOCABULARY_VERSION",
    "RoleAssertion",
    "RoleProjection",
    "RoleSubject",
    "assertion_key",
    "bind_complex_subject",
    "bind_component_subjects",
    "collect_role_links_before_fold",
    "complex_subject_key",
    "component_subject_key",
    "decode_target_components",
    "fold_role_assertions",
    "normalize_role_id",
    "project_role_assertions",
    "restore_role_triples",
    "serialize_role_projection",
]


class RoleAssertion(NamedTuple):
    """One proven or explicitly unknown role bound to one subject."""

    assertion_key: str
    subject: RoleSubject
    role_id: str
    references: tuple[str, ...]
    grounds: str
    subclass_eligible: bool


class RoleProjection(NamedTuple):
    """Canonical assertion set plus explicit uncertainty."""

    assertions: tuple[RoleAssertion, ...]
    uncertainty: tuple[str, ...]
    aggregation: str


def project_role_assertions(
    row: Mapping[str, object],
    reviewed: Sequence[Mapping[str, object]],
    *,
    version: str,
) -> RoleProjection:
    """Project role assertions from original components and reviewed evidence."""
    from bioetl.domain.normalization.target_component_role_review import (
        accept_review,
        aggregation_label,
        composition_uncertainty,
    )

    subjects = bind_component_subjects(row, version=version)
    complex_subject = bind_complex_subject(row, version=version)
    uncertainty = list(composition_uncertainty(row, subjects))
    accepted: list[RoleAssertion] = []
    for review in reviewed:
        assertion, reason = accept_review(
            row, review, subjects, complex_subject, version
        )
        _collect_review_result(accepted, uncertainty, assertion, reason)
    folded = fold_role_assertions(accepted)
    unique_reasons = tuple(dict.fromkeys(uncertainty))
    return RoleProjection(
        folded, unique_reasons, aggregation_label(row, subjects, unique_reasons)
    )


def fold_role_assertions(
    assertions: Iterable[RoleAssertion],
) -> tuple[RoleAssertion, ...]:
    """Merge references only when the full assertion key matches."""
    merged: dict[str, RoleAssertion] = {}
    for assertion in assertions:
        previous = merged.get(assertion.assertion_key)
        merged[assertion.assertion_key] = _merge_assertion(previous, assertion)
    return tuple(merged[key] for key in sorted(merged))


def restore_role_triples(
    projection: RoleProjection,
) -> tuple[tuple[str, str, tuple[str, ...]], ...]:
    """Return restored (component-or-complex, role, references) triples."""
    triples: list[tuple[str, str, tuple[str, ...]]] = []
    for assertion in projection.assertions:
        label = assertion.subject.component_id or assertion.subject.complex_id or ""
        triples.append((label, assertion.role_id, assertion.references))
    return tuple(triples)


def serialize_role_projection(projection: RoleProjection) -> str:
    """Serialize the assertion set in canonical key order."""
    payload = {
        "aggregation": projection.aggregation,
        "assertions": [_assertion_payload(item) for item in projection.assertions],
        "uncertainty": list(projection.uncertainty),
        "vocabulary_version": ROLE_VOCABULARY_VERSION,
    }
    return serialize_json_canonical(payload)


def collect_role_links_before_fold(
    rows: Sequence[Mapping[str, object]],
) -> tuple[RoleAssertion, ...]:
    """Collect role links from classification rows before leaf_id collapse."""
    from bioetl.domain.normalization.target_component_role_review import (
        assertions_from_classification_row,
    )

    collected: list[RoleAssertion] = []
    for row in rows:
        collected.extend(assertions_from_classification_row(row))
    return fold_role_assertions(collected)


def _collect_review_result(
    accepted: list[RoleAssertion],
    uncertainty: list[str],
    assertion: RoleAssertion | None,
    reason: str | None,
) -> None:
    if assertion is not None:
        accepted.append(assertion)
    elif reason is not None:
        uncertainty.append(reason)


def _merge_assertion(
    previous: RoleAssertion | None, assertion: RoleAssertion
) -> RoleAssertion:
    if previous is None:
        return assertion
    refs = tuple(sorted(set(previous.references) | set(assertion.references)))
    return previous._replace(references=refs)


def _assertion_payload(item: RoleAssertion) -> dict[str, object]:
    return {
        "assertion_key": item.assertion_key,
        "grounds": item.grounds,
        "references": list(item.references),
        "role_id": item.role_id,
        "subject_key": item.subject.key,
        "subject_type": item.subject.subject_type,
        "subclass_eligible": item.subclass_eligible,
    }

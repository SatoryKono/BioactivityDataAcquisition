"""Accept reviewed biological roles against bound component subjects."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from bioetl.domain.normalization.target_component_role_subjects import (
    RoleSubject,
    assertion_key,
    bind_complex_subject,
    bind_component_subjects,
    decode_target_components,
    text_token,
)
from bioetl.domain.normalization.target_component_role_vocabulary import (
    COMPLEX_TARGET_TYPES,
    FORM_TRANSFER_BLOCKS,
    ROLE_VOCABULARY_VERSION,
    SUBJECT_COMPLEX,
    SUBJECT_COMPONENT,
    UNKNOWN_ROLE_ID,
    normalize_role_id,
)
from bioetl.domain.normalization.target_component_roles import RoleAssertion


def composition_uncertainty(
    row: Mapping[str, object], subjects: Sequence[RoleSubject]
) -> tuple[str, ...]:
    """Record incomplete identity instead of selecting the first component."""
    components = decode_target_components(row.get("target_components"))
    reasons: list[str] = []
    if not components:
        reasons.append("missing_components")
    if len(components) != len(subjects):
        reasons.append("incomplete_component_identity")
    reasons.extend(_type_composition_reasons(row, subjects))
    return tuple(reasons)


def aggregation_label(
    row: Mapping[str, object],
    subjects: Sequence[RoleSubject],
    uncertainty: Sequence[str],
) -> str:
    """Describe aggregation only when composition is complete."""
    if uncertainty:
        return "uncertain"
    return _complete_aggregation(text_token(row.get("target_type")), len(subjects))


def accept_review(
    row: Mapping[str, object],
    review: Mapping[str, object],
    subjects: Sequence[RoleSubject],
    complex_subject: RoleSubject | None,
    version: str,
) -> tuple[RoleAssertion | None, str | None]:
    """Accept one reviewed role or return an explicit rejection reason."""
    role_id = normalize_role_id(review.get("role_id"))
    if role_id is None:
        return None, "unsupported_role"
    if _version_mismatch(review, version):
        return None, "version_mismatch"
    references = review_references(review)
    if _is_complex_review(review):
        return accept_complex_review(review, complex_subject, role_id, references)
    return accept_component_review(row, review, subjects, role_id, references)


def accept_component_review(
    row: Mapping[str, object],
    review: Mapping[str, object],
    subjects: Sequence[RoleSubject],
    role_id: str,
    references: tuple[str, ...],
) -> tuple[RoleAssertion | None, str | None]:
    """Bind a component role only after a complete identity match."""
    if composition_uncertainty(row, subjects):
        return None, "incomplete_composition_blocks_role_transfer"
    if _missing_grounds(role_id, references):
        return None, "role_without_independent_grounds"
    subject, reason = match_component_subject(review, subjects)
    if subject is None:
        return None, reason
    return build_assertion(subject, role_id, references, review), None


def accept_complex_review(
    review: Mapping[str, object],
    complex_subject: RoleSubject | None,
    role_id: str,
    references: tuple[str, ...],
) -> tuple[RoleAssertion | None, str | None]:
    """Bind a complex role only to an explicit complex subject."""
    if complex_subject is None:
        return None, "complex_role_requires_explicit_complex"
    review_complex = text_token(review.get("complex_id")) or complex_subject.complex_id
    if review_complex != complex_subject.complex_id:
        return None, "foreign_complex"
    return build_assertion(complex_subject, role_id, references, review), None


def match_component_subject(
    review: Mapping[str, object], subjects: Sequence[RoleSubject]
) -> tuple[RoleSubject | None, str | None]:
    """Match a review to one component by the full subject key."""
    component_id = text_token(review.get("component_id"))
    if component_id is None:
        return None, "unknown_component_is_not_complex"
    matched = [item for item in subjects if item.component_id == component_id]
    if not matched:
        return None, "foreign_component"
    return _confirm_component_scope(review, matched[0])


def review_references(review: Mapping[str, object]) -> tuple[str, ...]:
    """Collect independent evidence references in canonical order."""
    raw = review.get("references")
    if not isinstance(raw, (list, tuple)):
        return ()
    refs = [text_token(item) for item in raw]
    return tuple(sorted({item for item in refs if item is not None}))


def build_assertion(
    subject: RoleSubject,
    role_id: str,
    references: tuple[str, ...],
    review: Mapping[str, object],
) -> RoleAssertion:
    """Create one assertion; a role never becomes a new subclass."""
    grounds = text_token(review.get("grounds")) or _default_grounds(role_id, references)
    return RoleAssertion(
        assertion_key(subject, role_id),
        subject,
        role_id,
        references,
        grounds,
        False,
    )


def assertions_from_classification_row(
    row: Mapping[str, object],
) -> tuple[RoleAssertion, ...]:
    """Read one classification row as a role assertion when identity is complete."""
    role_id = normalize_role_id(row.get("role_id") or row.get("component_role"))
    if role_id is None:
        return ()
    subject = _classification_subject(row)
    if subject is None:
        return ()
    return (build_assertion(subject, role_id, review_references(row), row),)


def _complete_aggregation(target_type: str | None, subject_count: int) -> str:
    if target_type == "SINGLE PROTEIN" and subject_count == 1:
        return "single_component"
    if target_type in COMPLEX_TARGET_TYPES:
        return "heterogeneous_complex"
    if subject_count > 1:
        return "multi_component"
    return "uncertain"


def _version_mismatch(review: Mapping[str, object], version: str) -> bool:
    review_version = text_token(review.get("version"))
    return review_version is not None and review_version != version


def _is_complex_review(review: Mapping[str, object]) -> bool:
    subject_type = text_token(review.get("subject_type")) or SUBJECT_COMPONENT
    return subject_type == SUBJECT_COMPLEX


def _missing_grounds(role_id: str, references: tuple[str, ...]) -> bool:
    return role_id != UNKNOWN_ROLE_ID and not references


def _type_composition_reasons(
    row: Mapping[str, object], subjects: Sequence[RoleSubject]
) -> tuple[str, ...]:
    target_type = text_token(row.get("target_type"))
    if target_type in COMPLEX_TARGET_TYPES and len(subjects) < 2:
        return ("incomplete_complex_composition",)
    if target_type == "SINGLE PROTEIN" and len(subjects) != 1:
        return ("single_protein_component_count",)
    return ()


def _confirm_component_scope(
    review: Mapping[str, object], subject: RoleSubject
) -> tuple[RoleSubject | None, str | None]:
    mismatch = _scope_mismatch(review, subject)
    if mismatch is not None:
        return None, mismatch
    return _form_transfer_scope(review, subject)


def _form_transfer_scope(
    review: Mapping[str, object], subject: RoleSubject
) -> tuple[RoleSubject | None, str | None]:
    form = text_token(review.get("form"))
    if form is None or subject.form is None:
        return None, "ambiguous_form"
    if _form_blocks_transfer(subject.form):
        return None, "form_blocks_automatic_transfer"
    return subject, None


def _scope_mismatch(review: Mapping[str, object], subject: RoleSubject) -> str | None:
    for reason in (
        _field_mismatch(review, "accession", subject.accession, "accession_mismatch"),
        _field_mismatch(review, "taxon", subject.taxon, "taxon_conflict"),
        _field_mismatch(review, "form", subject.form, "incompatible_form"),
    ):
        if reason is not None:
            return reason
    return None


def _field_mismatch(
    review: Mapping[str, object], field: str, expected: str | None, reason: str
) -> str | None:
    actual = text_token(review.get(field))
    if actual is not None and expected != actual:
        return reason
    return None


def _form_blocks_transfer(form: str) -> bool:
    lowered = form.casefold()
    return any(token in lowered for token in FORM_TRANSFER_BLOCKS)


def _default_grounds(role_id: str, references: tuple[str, ...]) -> str:
    if role_id == UNKNOWN_ROLE_ID:
        return "unknown_role_unestablished"
    if references:
        return "reviewed_component_role"
    return "missing_independent_grounds"


def _classification_subject(row: Mapping[str, object]) -> RoleSubject | None:
    if text_token(row.get("target_id")) is None:
        return None
    version = text_token(row.get("role_version")) or ROLE_VOCABULARY_VERSION
    if _is_complex_review(row):
        return bind_complex_subject(row, version=version)
    subjects = bind_component_subjects(
        _classification_component_row(row), version=version
    )
    return subjects[0] if subjects else None


def _classification_component_row(row: Mapping[str, object]) -> dict[str, object]:
    return {
        "target_id": row.get("target_id"),
        "target_type": row.get("target_type") or "PROTEIN COMPLEX",
        "taxonomy_id": row.get("taxonomy_id") or row.get("taxon"),
        "target_components": [
            {
                "component_id": row.get("component_id"),
                "accession": row.get("accession"),
                "tax_id": row.get("taxon") or row.get("taxonomy_id"),
                "component_description": row.get("form")
                or row.get("component_description"),
            }
        ],
    }

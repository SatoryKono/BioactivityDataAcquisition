"""Subject keys for component and complex biological roles."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import NamedTuple

from bioetl.domain.normalization.target_component_role_vocabulary import (
    COMPLEX_TARGET_TYPES,
    SUBJECT_COMPLEX,
    SUBJECT_COMPONENT,
)


class RoleSubject(NamedTuple):
    """Stable identity of one component or of the whole complex."""

    subject_type: str
    target_id: str
    component_id: str | None
    accession: str | None
    taxon: str | None
    form: str | None
    version: str
    complex_id: str | None
    key: str


def text_token(value: object) -> str | None:
    """Normalize a scalar identity token."""
    normalized = _whole_number(value)
    if not _token_allowed(normalized):
        return None
    text = str(normalized).strip()
    return text or None


def _whole_number(value: object) -> object:
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _token_allowed(value: object) -> bool:
    return value is not None and not isinstance(value, bool)


def component_subject_key(
    *,
    target_id: str,
    component_id: str,
    accession: str,
    taxon: str,
    form: str,
    version: str,
) -> str:
    """Identify one component inside one target and one version."""
    return "|".join(
        (SUBJECT_COMPONENT, target_id, component_id, accession, taxon, form, version)
    )


def complex_subject_key(*, target_id: str, complex_id: str, version: str) -> str:
    """Identify the whole complex inside one target and one version."""
    return "|".join((SUBJECT_COMPLEX, target_id, complex_id, version))


def assertion_key(subject: RoleSubject, role_id: str) -> str:
    """Compose the assertion identity from subject type, subject key and role."""
    return "|".join((subject.subject_type, subject.key, role_id))


def decode_target_components(value: object) -> tuple[Mapping[str, object], ...]:
    """Read original component objects; flattened arrays are not a substitute."""
    parsed = _decode_json(value)
    if isinstance(parsed, Mapping):
        parsed = [parsed]
    if not isinstance(parsed, list):
        return ()
    return tuple(item for item in parsed if isinstance(item, Mapping))


def bind_component_subjects(
    row: Mapping[str, object], *, version: str
) -> tuple[RoleSubject, ...]:
    """Bind every original component object before empty flatten filtering."""
    target_id = text_token(row.get("target_id"))
    version_text = text_token(version)
    if target_id is None or version_text is None:
        return ()
    subjects: list[RoleSubject] = []
    for component in decode_target_components(row.get("target_components")):
        subject = component_subject(row, component, target_id, version_text)
        if subject is not None:
            subjects.append(subject)
    return tuple(subjects)


def bind_complex_subject(
    row: Mapping[str, object], *, version: str
) -> RoleSubject | None:
    """Return the complex subject only for an explicit complex target type."""
    target_id = text_token(row.get("target_id"))
    version_text = text_token(version)
    target_type = text_token(row.get("target_type"))
    if target_id is None or version_text is None:
        return None
    if target_type not in COMPLEX_TARGET_TYPES:
        return None
    complex_id = text_token(row.get("complex_id")) or target_id
    return RoleSubject(
        SUBJECT_COMPLEX,
        target_id,
        None,
        None,
        text_token(row.get("taxonomy_id")),
        None,
        version_text,
        complex_id,
        complex_subject_key(
            target_id=target_id, complex_id=complex_id, version=version_text
        ),
    )


def component_subject(
    row: Mapping[str, object],
    component: Mapping[str, object],
    target_id: str,
    version: str,
) -> RoleSubject | None:
    """Build one component subject when identity fields are complete."""
    component_id = text_token(component.get("component_id"))
    accession = text_token(component.get("accession"))
    form = text_token(component.get("component_description"))
    taxon = component_taxon(row, component)
    if component_id is None or accession is None:
        return None
    if form is None or taxon is None:
        return None
    return RoleSubject(
        SUBJECT_COMPONENT,
        target_id,
        component_id,
        accession,
        taxon,
        form,
        version,
        None,
        component_subject_key(
            target_id=target_id,
            component_id=component_id,
            accession=accession,
            taxon=taxon,
            form=form,
            version=version,
        ),
    )


def component_taxon(
    row: Mapping[str, object], component: Mapping[str, object]
) -> str | None:
    """Prefer the component taxon; inherit only for a single protein."""
    for key in ("tax_id", "taxonomy_id"):
        taxon = text_token(component.get(key))
        if taxon is not None:
            return taxon
    if text_token(row.get("target_type")) == "SINGLE PROTEIN":
        return text_token(row.get("taxonomy_id"))
    return None


def _decode_json(value: object) -> object:
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except ValueError:
        return None

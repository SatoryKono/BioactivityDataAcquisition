"""Validate scoped owner projections against their admitted before-state."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from contextvars import ContextVar

from bioetl.domain.composite.enriched_target_features import (
    composite_classification_fields_for_version,
)
from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_V40_FIELDS,
    target_classification_fields_for_version,
)
from bioetl.domain.normalization.target_effective_subclass_scope import row_accessions

type Row = Mapping[str, object]
_FIELDS = target_classification_fields_for_version("4.0.0")
_SEALED: ContextVar[tuple[str, Mapping[str, Row]] | None] = ContextVar(
    "candidate_sync", default=None
)


def consistent_accessions(row: Row, accession: str) -> bool:
    """Check optional joined links as well as both ChEMBL column names."""
    links = (
        "uniprot_accession",
        "uniprot.protein.accession",
        "uniprot.idmapping.uniprot_accession",
    )
    if any(row.get(k) not in (None, accession) for k in links):
        return False
    sources = ("component_accessions", "chembl.target.component_accessions")
    return all(
        row_accessions({"component_accessions": row[k]}) == [accession]
        for k in sources
        if k in row
    )


def has_unbound_candidate_axis(row: Row, accepted: Row, prefix: str) -> bool:
    """The candidate cannot seal an unbound role or gating assertion."""
    role = prefix + "component_role_ref"
    gating = prefix + "gating_mechanism"
    value = row.get(role)
    present = value is not None and not (isinstance(value, float) and math.isnan(value))
    return any((gating in row, gating in accepted, role in accepted, present))


def matches_working_sync(row: Row) -> bool:
    """Refuse self-certified evidence, stale aliases and unbound owner labels."""
    scope = _SEALED.get()
    if scope is None:
        return False
    layer, projections = scope
    expected = projections.get(str(row.get("target_id")))
    if expected is None:
        return False
    return _matches_sealed_fields(row, expected, layer)


def has_unbound_candidate_axis(row: Row, accepted: Row, prefix: str) -> bool:
    """The candidate cannot seal an unbound role or gating assertion."""
    role = prefix + "component_role_ref"
    gating = prefix + "gating_mechanism"
    value = row.get(role)
    present = value is not None and not (isinstance(value, float) and math.isnan(value))
    return any((gating in row, gating in accepted, role in accepted, present))


def _matches_sealed_fields(row: Row, expected: Row, layer: str) -> bool:
    required = {
        "entity_id",
        "taxonomy_id",
        "effective_source",
        "iuphar_class",
        "iuphar_subclasses",
        "iuphar_target_id",
        "target_subgroup",
        "target_class_profile_sha256",
        "target_working_subclass",
        "target_subclass_status",
        "effective_class",
        "effective_subclasses",
        "decision_status",
        "target_subclass_evidence",
        "effective_subclass_projection_version",
        *TARGET_CLASSIFICATION_V40_FIELDS,
    }
    fields = (
        *_FIELDS,
        "target_type",
        "primary_component_id",
        "target_components",
        "component_descriptions",
        "component_accessions",
    )
    if layer == "composite_gold_classification_projection":
        fields = composite_classification_fields_for_version("2.0.0")
    required.update(set(fields).intersection(expected))
    accession = json.loads(str(expected["target_subclass_evidence"]))["accession"]
    return (
        required.issubset(row)
        and consistent_accessions(row, accession)
        and _matches_aliases(row, expected)
    )


def _matches_aliases(row: Row, expected: Row) -> bool:
    fields = (
        *_FIELDS,
        "target_id",
        "entity_id",
        "target_type",
        "primary_component_id",
        "taxonomy_id",
        "target_components",
        "component_descriptions",
    )
    return all(
        row[alias] == expected.get(field)
        for field in fields
        for alias in (field, "chembl.target." + field)
        if alias in row
    )


def matches_owner(
    row: Mapping[str, object], accepted: Mapping[str, str | None] | None
) -> bool:
    """Require a matching active projection and, where supplied, source receipt."""
    return matches_working_sync(row) and (
        accepted is None or accepted.items() <= row.items()
    )

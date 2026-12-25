"""Validate scoped owner projections against their admitted before-state."""

from __future__ import annotations

import json
import math
import re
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
_QUALIFIED: ContextVar[Mapping[str, Mapping[str, Row]] | None] = ContextVar(
    "qualified_owner_projections", default=None
)


def candidate_numeric_identity(value: object) -> str:
    """Canonicalize integral component and taxon IDs across input/storage types."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if not re.fullmatch(r"[1-9]\d*", str(value), flags=re.ASCII):
        raise ValueError("invalid component or taxonomy")
    return str(value)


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


def owner_seal_fields(row: Row) -> dict[str, object]:
    """Retain only classification and identity fields needed at the write boundary."""
    fields = (
        *_FIELDS,
        "target_id",
        "entity_id",
        "target_type",
        "taxonomy_id",
        "primary_component_id",
        "target_components",
        "component_descriptions",
        "component_accessions",
        "uniprot_accession",
    )
    return {key: row[key] for key in fields if key in row}


def owner_source_row(row: Row) -> Row:
    """Bind the deterministic ChEMBL entity key before metadata materialization."""
    if "entity_id" not in row and isinstance(row.get("target_id"), str):
        return {**row, "entity_id": f"chembl:{row['target_id']}"}
    return row


def owner_evidence(row: Row) -> bool:
    """Identify a versioned owner decision or annotation requiring sealed replay."""
    raw = row.get("target_subclass_evidence")
    if not isinstance(raw, str):
        return False
    try:
        data = json.loads(raw)
    except ValueError:
        return False
    return isinstance(data, dict) and (
        "owner_admission" in data or "owner_review_disposition" in data
    )


def owner_unchanged_evidence(row: Row) -> bool:
    """Identify refusal or activity-only evidence that must retain base validation."""
    if not owner_evidence(row):
        return False
    evidence = json.loads(str(row["target_subclass_evidence"]))
    admission = evidence.get("owner_admission")
    return "owner_review_disposition" in evidence or (
        isinstance(admission, dict)
        and admission.get("operation") == "ANNOTATE_ACTIVITY"
    )


def restore_owner_unchanged(
    row: Row, accepted: Mapping[str, str | None] | None, *, layer: str | None
) -> tuple[Row, Mapping[str, str | None] | None] | None:
    """Verify the sealed metadata-only row, then restore its exact original evidence."""
    if not matches_owner(row, accepted, layer=layer):
        return None
    raw = _prior_owner_evidence(row)
    if raw is None:
        return None
    original = _ordinary_owner_original(row, raw)
    if original is None:
        return None
    reference = (
        None if accepted is None else {**accepted, "target_subclass_evidence": raw}
    )
    return original, reference


def _prior_owner_evidence(row: Row) -> str | None:
    evidence = json.loads(str(row["target_subclass_evidence"]))
    marker = evidence.get("owner_review_disposition", evidence.get("owner_admission"))
    if not isinstance(marker, dict):
        return None
    raw = marker.get("prior_subclass_evidence")
    return raw if isinstance(raw, str) else None


def _ordinary_owner_original(row: Row, raw: str) -> Row | None:
    original = {**row, "target_subclass_evidence": raw}
    qualified = "chembl.target.target_subclass_evidence"
    if qualified in row:
        original[qualified] = raw
    if (
        owner_evidence(original)
        or original.get("target_subclass_status") == "owner_approved"
    ):
        return None
    return original


def owner_validation_input(
    row: Row,
    accepted: Mapping[str, str | None] | None,
    *,
    layer: str | None,
    allow_unchanged: bool = True,
) -> tuple[Row, Mapping[str, str | None] | None] | None:
    """Use the base row for metadata-only evidence after verifying its exact layer seal."""
    if not owner_unchanged_evidence(row):
        return row, accepted
    if not allow_unchanged:
        return None
    return restore_owner_unchanged(row, accepted, layer=layer)


_OWNER_WRITE_IDENTITY = (
    "entity_id",
    "target_type",
    "taxonomy_id",
    "primary_component_id",
    "target_components",
    "component_descriptions",
    "component_accessions",
)


def _owner_write_row(row: Row, layer: str | None) -> Row:
    """Expose joined ChEMBL identity to the owner write check.

    Composite merge keeps seed identity under ``chembl.target.*`` and drops
    ``chembl.target.target_components`` before the write boundary. The sealed
    projection still binds those fields, so the check reads the surviving alias
    and, only for a composite layer, the sealed value when both keys are gone.
    """
    view = dict(row)
    target = view.get("target_id")
    alias_target = view.get("chembl.target.target_id")
    if target is None and isinstance(alias_target, str):
        view["target_id"] = alias_target
        target = alias_target
    for field in _OWNER_WRITE_IDENTITY:
        alias = "chembl.target." + field
        if alias not in view:
            continue
        # Composite coalesce can keep the seed alias and leave the canonical
        # identity key present but null. The write check must read that alias.
        missing = field not in view or view[field] is None
        if missing and (field not in view or view[alias] is not None):
            view[field] = view[alias]
    if not isinstance(layer, str) or not layer.startswith("composite"):
        return view
    qualified = _QUALIFIED.get()
    if qualified is None or not isinstance(target, str):
        return view
    expected = qualified.get(layer, {}).get(target)
    if expected is None:
        return view
    for field in _OWNER_WRITE_IDENTITY:
        alias = "chembl.target." + field
        if field not in view and alias not in view and field in expected:
            view[field] = expected[field]
    return view


def matches_working_sync(row: Row, *, layer: str | None = None) -> bool:
    """Refuse self-certified evidence, stale aliases and unbound owner labels."""
    row = _owner_write_row(row, layer)
    scope = _SEALED.get()
    if scope is not None:
        return _matches_active_sync(row, scope, layer)
    return _matches_qualified_sync(row, layer)


def _matches_active_sync(
    row: Row, scope: tuple[str, Mapping[str, Row]], layer: str | None
) -> bool:
    original_layer, projections = scope
    if layer is not None and layer != original_layer:
        return False
    expected = projections.get(str(row.get("target_id")))
    return expected is not None and _matches_sealed_fields(
        row, expected, original_layer
    )


def _matches_qualified_sync(row: Row, layer: str | None) -> bool:
    qualified = _QUALIFIED.get()
    # Actual write/DQ paths identify their physical layer. Generic readers must
    # restore a layer-specific qualification context before accepting evidence.
    if qualified is None or layer is None:
        return False
    expected = qualified.get(layer, {}).get(str(row.get("target_id")))
    return expected is not None and _matches_sealed_fields(row, expected, layer)


def has_unbound_candidate_axis(row: Row, accepted: Row, prefix: str) -> bool:
    """The candidate cannot seal an unbound role or gating assertion."""
    role = prefix + "component_role_ref"
    gating = prefix + "gating_mechanism"
    value = row.get(role)
    present = value is not None and not (isinstance(value, float) and math.isnan(value))
    return any((gating in row, gating in accepted, role in accepted, present))


def _required_sealed_fields(expected: Row, layer: str) -> set[str]:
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
    return required


_COMPOSITE_OWNER_LAYERS = frozenset(
    {
        "composite_silver_classification_projection",
        "composite_gold_classification_projection",
    }
)
# Composite merge drops the seed component payload before the write seal.
_COMPOSITE_DROPPED_SEAL_FIELDS = frozenset({"target_components"})


def _sealed_field_available(row: Row, field: str, layer: str) -> bool:
    """Accept the physical composite alias when the unprefixed key is absent."""
    if field in row or f"chembl.target.{field}" in row:
        return True
    return layer in _COMPOSITE_OWNER_LAYERS and field in _COMPOSITE_DROPPED_SEAL_FIELDS


def _sealed_fields_present(row: Row, required: set[str], layer: str) -> bool:
    return all(_sealed_field_available(row, field, layer) for field in required)


def _matches_sealed_fields(row: Row, expected: Row, layer: str) -> bool:
    required = _required_sealed_fields(expected, layer)
    accession = json.loads(str(expected["target_subclass_evidence"]))["accession"]
    return (
        not has_unbound_candidate_axis(row, expected, "")
        and not has_unbound_candidate_axis(row, expected, "chembl.target.")
        and _sealed_fields_present(row, required, layer)
        and consistent_accessions(row, accession)
        and _matches_aliases(row, expected)
        and _identity_aliases_agree(row)
    )


def _identity_aliases_agree(row: Row) -> bool:
    """Refuse a joined row whose plain and qualified identity keys disagree."""
    return all(
        _same_sealed_field(field, row[alias], row[field])
        for field in ("target_id", *_OWNER_WRITE_IDENTITY)
        for alias in ("chembl.target." + field,)
        if field in row and alias in row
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
        _same_sealed_field(field, row[alias], expected.get(field))
        for field in fields
        for alias in (field, "chembl.target." + field)
        if alias in row
    )


def _same_sealed_field(field: str, actual: object, expected: object) -> bool:
    if field in {"taxonomy_id", "primary_component_id"}:
        try:
            return candidate_numeric_identity(actual) == candidate_numeric_identity(
                expected
            )
        except ValueError:
            return False
    return actual == expected


def matches_owner(
    row: Mapping[str, object],
    accepted: Mapping[str, str | None] | None,
    *,
    layer: str | None = None,
) -> bool:
    """Require a matching active projection and, where supplied, source receipt."""
    return matches_working_sync(row, layer=layer) and (
        accepted is None or accepted.items() <= row.items()
    )

"""Conservative, pure projection from explicitly supplied accepted reference facts.

This is not a loader or an admission decision. Callers must supply an independently
accepted catalog and versioned family-name records; test fixtures do not admit data.
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import ClassificationResult
from .reference_catalog import Provenance, ReferenceCatalog


@dataclass(frozen=True, slots=True)
class FamilyName:
    family_id: str
    name: str
    provenance: Provenance

    def __post_init__(self) -> None:
        if not self.family_id.strip() or not self.name.strip():
            raise ValueError("family id and name must be non-blank")


@dataclass(frozen=True, slots=True)
class AcceptedReference:
    snapshot_id: str
    dictionary_version: str
    catalog: ReferenceCatalog
    family_names: tuple[FamilyName, ...]

    def __post_init__(self) -> None:
        if not self.snapshot_id.strip() or not self.dictionary_version.strip():
            raise ValueError("reference snapshot and dictionary version are required")
        object.__setattr__(self, "family_names", tuple(self.family_names))


@dataclass(frozen=True, slots=True)
class ReferenceProjection:
    family_name: str | None = None
    family_id: str | None = None
    type_name: str | None = None
    type_index: str | None = None
    family_scope: str | None = None
    type_scope: str | None = None
    accepted_annotation_ids: tuple[str, ...] = ()


def resolve_reference_projection(
    reference: AcceptedReference,
    *,
    target_id: str | None,
    taxon: str | None,
    entity: str | None,
) -> ReferenceProjection:
    """Resolve exact whole-entity scope; do not infer unknown or ambiguous facts.

    Graph specificity and candidate consensus intentionally remain unsupported:
    multiple distinct memberships or type pairs never select a first row.
    """
    if target_id is None or taxon is None or entity is None:
        return ReferenceProjection()
    memberships = tuple(
        item
        for item in reference.catalog.memberships
        if (item.target_id, item.taxon, item.entity, item.component)
        == (target_id, taxon, entity, None)
    )
    types = tuple(
        item
        for item in reference.catalog.type_assertions
        if (item.target_id, item.taxon, item.entity, item.component)
        == (target_id, taxon, entity, None)
    )
    if len(memberships) + len(types) > reference.catalog.limits.max_records:
        raise ValueError("reference annotation resource limit exceeded")
    family_ids = {item.family_id for item in memberships}
    names = {
        item.name for item in reference.family_names if item.family_id in family_ids
    }
    if family_ids - {item.family_id for item in reference.family_names}:
        raise ValueError("accepted family name dictionary is incomplete")
    family_id = (
        next(iter(family_ids)) if len(family_ids) == 1 and len(names) == 1 else None
    )
    family_name = next(iter(names)) if family_id else None
    pairs = {(item.type_name, item.type_index) for item in types}
    pair = next(iter(pairs)) if len(pairs) == 1 else (None, None)
    type_name, type_index = pair
    if (
        not type_name
        or not type_name.strip()
        or not type_index
        or not type_index.strip()
    ):
        type_name, type_index = None, None
    refs = set()
    if family_id:
        refs.update(item.provenance.decision_ref for item in memberships)
        refs.update(
            item.provenance.decision_ref
            for item in reference.family_names
            if item.family_id == family_id
        )
    if type_name:
        refs.update(item.provenance.decision_ref for item in types)
    scope = f"{taxon}:{entity}"
    return ReferenceProjection(
        family_name,
        family_id,
        type_name,
        type_index,
        scope if family_id else None,
        scope if type_name else None,
        tuple(sorted(refs)),
    )


def validate_reference_projection(
    result: ClassificationResult,
    accepted_reference: AcceptedReference,
    *,
    taxon: str | None,
    entity: str | None,
) -> None:
    """Reject assertions not derivable from the supplied exact scoped reference."""
    if result.snapshot_id != accepted_reference.snapshot_id:
        raise ValueError("reference snapshot does not match classification")
    target = result.matched_target_id if result.match_status == "matched" else None
    expected = resolve_reference_projection(
        accepted_reference, target_id=target, taxon=taxon, entity=entity
    )
    actual = ReferenceProjection(
        result.iuphar_family_name,
        result.iuphar_family_id,
        result.iuphar_type_name,
        result.iuphar_type_index,
        result.family_scope,
        result.type_scope,
        result.accepted_annotation_ids,
    )
    if actual != expected:
        raise ValueError("reference projection is not accepted for target and scope")

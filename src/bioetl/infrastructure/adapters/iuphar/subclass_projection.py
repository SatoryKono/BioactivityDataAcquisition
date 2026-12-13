"""Project confirmed provider subclass membership for the prepared physical contract."""

from __future__ import annotations

from collections.abc import Mapping

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_classification_values import (
    canonical_string_set,
)
from bioetl.domain.normalization.target_subclass_decision import (
    OFFICIAL_SUBCLASS_CLASSES,
)
from bioetl.domain.types import JsonDict
from iuphar_target_class.family_candidates import resolve_candidate_family
from iuphar_target_class.gtopdb_2026_3_1 import FAMILY_ROWS, TYPE_SUBCLASS_PAIRS
from iuphar_target_class.other_protein_groups import reviewed_other_group
from iuphar_target_class.pipeline import IndexedSnapshot, RowResult
from iuphar_target_class.primary_component import project_primary_component
from iuphar_target_class.receptor_groups import RECEPTOR_RULE, receptor_group
from iuphar_target_class.transporter_groups import TRANSPORTER_RULE, transporter_group

_OFFICIAL_BY_TYPE = dict(TYPE_SUBCLASS_PAIRS)
_FAMILY_TYPE_BY_ID = {
    str(family_id): family_type for family_id, family_type, _ in FAMILY_ROWS
}
_LOCAL_SUBCLASS_RULE = "target-subclass-1.1.0"
_SINGLE_PROTEIN = "SINGLE PROTEIN"
_CHANNEL_LABELS = frozenset(
    {
        "Ligand-gated ion channels",
        "Voltage-gated ion channels",
        "Other ion channels",
    }
)


def _id(value: object) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (str, int)):
        return str(value).strip() or None
    return None


def _section0_unassigned_gates(
    row: RowResult | None,
    evidence: JsonDict,
    status: str,
    *,
    iuphar_class: str,
) -> bool:
    """Full §0 gates for new Phase 2–3 unassigned locals (includes taxon 9606)."""
    return (
        status == "unassigned"
        and evidence.get("entity") == _SINGLE_PROTEIN
        and evidence.get("taxon") == "9606"
        and evidence.get("release") == "2026.3.1"
        and row is not None
        and row.result.match_status == "matched"
        and bool(row.result.matched_target_id)
        and row.annotation is not None
        and row.result.iuphar_class == iuphar_class
    )


def _membership(
    row: RowResult | None,
    entity: str | None,
    rejected: str | None,
    family_to_subclass: Mapping[str, str],
) -> tuple[str | None, str, str]:
    if entity != _SINGLE_PROTEIN:
        return None, "out_of_scope", "outside_single_protein"
    if rejected:
        return None, "unassigned", rejected
    if row is None or row.result.input_validation_status == "invalid_input":
        return None, "unassigned", "invalid_input"
    result = row.result
    if (
        result.match_status in {"identity_conflict", "ambiguous"}
        or result.iuphar_annotation_status == "conflicting"
    ):
        return None, "conflicting", "conflicting_provider_evidence"
    if result.match_status != "matched" or not result.matched_target_id:
        return None, "unassigned", result.match_status or "no_bound_target"
    if row.annotation is None:
        return None, "unassigned", "no_bound_provider_annotation"
    return _matched_membership(row, family_to_subclass)


def _matched_membership(
    row: RowResult, family_to_subclass: Mapping[str, str]
) -> tuple[str | None, str, str]:
    result = row.result
    direct_type = _OFFICIAL_BY_TYPE.get((result.iuphar_type_raw or "").strip().lower())
    family_types = {
        family_subclass
        for path in (row.direct.paths if row.direct else ())
        if (family_subclass := family_to_subclass.get(path.family_id, "").strip())
        in OFFICIAL_SUBCLASS_CLASSES
    }
    if len(family_types) > 1:
        return None, "conflicting", "provider_families_disagree"
    family_type = next(iter(family_types), None)
    if direct_type and family_type and direct_type != family_type:
        return None, "conflicting", "provider_type_and_family_disagree"
    label = direct_type or family_type
    if label is None or OFFICIAL_SUBCLASS_CLASSES[label] != result.iuphar_class:
        return None, "unassigned", "no_confirmed_provider_type"
    return (
        label,
        "official",
        "direct_provider_type" if direct_type else "direct_provider_family_type",
    )


def _channel_family_labels(row: RowResult) -> set[str]:
    """Resolve channel subclass labels from sealed FAMILY_ROWS → TYPE_SUBCLASS_PAIRS.

    Uses the GtoPdb closure rather than snapshot family_to_subclass so the local
    remains reachable when the official subclass map did not confirm a type
    (status unassigned) while family IDs still vote lgic/vgic/other_ic. Auxiliary
    subunits are never mapped through TYPE_SUBCLASS_PAIRS and are not emitted.
    """
    paths = row.direct.paths if row.direct is not None else ()
    labels: set[str] = set()
    for path in paths:
        family_type = _FAMILY_TYPE_BY_ID.get(path.family_id)
        if family_type is None:
            continue
        subclass = _OFFICIAL_BY_TYPE.get(family_type)
        if subclass in _CHANNEL_LABELS:
            labels.add(subclass)
    return labels


def _working_channel_membership(
    row: RowResult | None,
    evidence: JsonDict,
    label: str | None,
    status: str,
) -> tuple[str | None, str]:
    """Local ion-channel consensus for unassigned + Ion Channel under full §0 gates.

    Emits only Ligand-gated / Voltage-gated / Other ion channels. Never Auxiliary.
    """
    if row is None or not _section0_unassigned_gates(
        row, evidence, status, iuphar_class="Ion Channel"
    ):
        return label, status
    labels = _channel_family_labels(row)
    if len(labels) != 1:
        return label, status
    working = next(iter(labels))
    evidence.update(
        source="BioETL",
        provider_source="GtoPdb",
        rule_version=_LOCAL_SUBCLASS_RULE,
        reason="family_consensus_ion_channel",
    )
    return working, "local"


def _working_transport_membership(
    row: RowResult | None,
    evidence: JsonDict,
    label: str | None,
    status: str,
) -> tuple[str | None, str | None, str]:
    # Official/conflicting transport gate intentionally omits taxon 9606.
    # Do not widen this path silently for unassigned rows (Phase 3).
    if (
        evidence.get("entity") == _SINGLE_PROTEIN
        and evidence.get("release") == "2026.3.1"
        and row is not None
        and row.result.match_status == "matched"
        and row.result.matched_target_id
        and row.result.iuphar_class == "Transporter"
        and status in {"official", "conflicting"}
    ):
        paths = row.direct.paths if row.direct is not None else ()
        working, subgroup, transport_reason = transporter_group(
            paths, conflicting=status == "conflicting"
        )
        status = "fallback" if working == "Other Transporter" else "local"
        evidence.update(
            source="BioETL",
            provider_source="GtoPdb",
            rule_version=TRANSPORTER_RULE,
            reason=transport_reason,
        )
        return working, subgroup, status
    return label, None, status


def _working_unassigned_transport_membership(
    row: RowResult | None,
    evidence: JsonDict,
    label: str | None,
    status: str,
) -> tuple[str | None, str | None, str]:
    """New unassigned+Transporter local with full §0 gates including taxon 9606."""
    if row is None or not _section0_unassigned_gates(
        row, evidence, status, iuphar_class="Transporter"
    ):
        return label, None, status
    paths = row.direct.paths if row.direct is not None else ()
    working, subgroup, transport_reason = transporter_group(paths, conflicting=False)
    next_status = "fallback" if working == "Other Transporter" else "local"
    evidence.update(
        source="BioETL",
        provider_source="GtoPdb",
        rule_version=_LOCAL_SUBCLASS_RULE,
        reason=transport_reason,
    )
    return working, subgroup, next_status


def _other_protein_membership(
    business: Mapping[str, object],
    row: RowResult | None,
    evidence: JsonDict,
    status: str,
    family_snapshot: IndexedSnapshot | None,
    *,
    allow_local: bool,
) -> tuple[str | None, str] | None:
    if (
        row
        and family_snapshot
        and status == "unassigned"
        and allow_local
        and evidence.get("release") == "2026.3.1"
    ):
        reviewed = reviewed_other_group(
            business,
            evidence,
            resolve_candidate_family(row, family_snapshot),
            row.result.effective_class,
        )
        if reviewed is not None:
            working, facts = reviewed
            evidence.update(facts)
            return working, "local" if working else "unassigned"
    return None


def _receptor_subgroup(
    row: RowResult | None,
    evidence: JsonDict,
    label: str | None,
    status: str,
    release: str | None,
) -> str | None:
    if (
        status == "official"
        and row is not None
        and row.result.iuphar_class == "Receptor"
        and label
        and release
    ):
        subgroup, detail_reason = receptor_group(
            label, row.direct.paths if row.direct else (), release
        )
        evidence["subgroup_rule_version"] = RECEPTOR_RULE
        evidence["subgroup_reason"] = detail_reason
        return subgroup
    return None


def _official_subclasses(row: RowResult | None, label: str | None) -> str | None:
    if row is None or row.result.input_validation_status == "invalid_input":
        return None
    return canonical_string_set((label,) if label else ())


def subclass_projection(
    business: Mapping[str, object],
    row: RowResult | None,
    *,
    release: str | None,
    snapshot_id: str,
    profile_sha256: str,
    rejected: str | None,
    family_snapshot: IndexedSnapshot | None = None,
) -> dict[str, str | None]:
    """Keep computation scope, direct ID and component provenance visible after export."""
    entity = _id(business.get("target_type"))
    family_to_subclass = (
        family_snapshot.family_to_subclass if family_snapshot is not None else {}
    )
    label, status, reason = _membership(
        row,
        entity,
        rejected,
        family_to_subclass,
    )
    if status == "official" and not release:
        label, status, reason = None, "unassigned", "provider_release_unavailable"
    taxon = row.validated.taxon if row is not None else _id(business.get("taxonomy_id"))
    component = project_primary_component(business, taxon=taxon).features
    provider_id = row.result.matched_target_id if row is not None else None
    evidence: JsonDict = {
        "source": "GtoPdb" if provider_id else None,
        "release": release,
        "provider_target_id": provider_id,
        "target_id": _id(business.get("target_id")),
        "taxon": taxon,
        "entity": entity,
        "scope": "target" if status != "out_of_scope" else "out_of_scope",
        "component_id": component.component_id if component else None,
        "accession": component.accession if component else None,
        "snapshot_id": snapshot_id,
        "profile_sha256": profile_sha256,
        "rule_version": "target-subclass-1.0.0",
        "reason": reason,
    }
    if row is not None and row.annotation is not None:
        evidence["provider_payload_sha256"] = row.annotation.payload_sha256
    # Phase 2: after evidence seed, before transport / other-protein locals.
    working, status = _working_channel_membership(row, evidence, label, status)
    subgroup: str | None = None
    if status == "unassigned":
        # Phase 3 unassigned path — separate from official/conflicting transport gate.
        working, subgroup, status = _working_unassigned_transport_membership(
            row, evidence, working, status
        )
    else:
        working, subgroup, status = _working_transport_membership(
            row, evidence, working, status
        )
    local = _other_protein_membership(
        business, row, evidence, status, family_snapshot, allow_local=not rejected
    )
    if local is not None:
        working, status = local
    subgroup = _receptor_subgroup(row, evidence, label, status, release) or subgroup
    return {
        "iuphar_subclasses": _official_subclasses(row, label),
        "target_working_subclass": working,
        "target_subgroup": subgroup,
        "target_subclass_status": status,
        "target_subclass_evidence": serialize_json_canonical(evidence),
    }

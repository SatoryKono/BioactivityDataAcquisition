"""Phase 2–3 working-subclass locals under the §0 single-protein human gates."""

from __future__ import annotations

import json
from collections.abc import Mapping

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_subclass_reviews import (
    WORKING_REVIEW_REASON,
    WORKING_REVIEW_RULE,
    WORKING_REVIEW_SOURCE,
    reviewed_working_subclass,
)
from bioetl.domain.types import JsonDict
from iuphar_target_class.effective_policy import WORKING_SUBCLASS_REVIEW_RULES_VERSIONS
from iuphar_target_class.family_candidates import resolve_candidate_family
from iuphar_target_class.gtopdb_2026_3_1 import FAMILY_ROWS, TYPE_SUBCLASS_PAIRS
from iuphar_target_class.other_protein_groups import reviewed_other_group
from iuphar_target_class.pipeline import IndexedSnapshot, RowResult
from iuphar_target_class.primary_component import primary_component_form
from iuphar_target_class.transporter_groups import transporter_group

LOCAL_SUBCLASS_RULE = "target-subclass-1.1.0"
_SINGLE_PROTEIN = "SINGLE PROTEIN"
_OFFICIAL_BY_TYPE = dict(TYPE_SUBCLASS_PAIRS)
_FAMILY_TYPE_BY_ID = {
    str(family_id): family_type for family_id, family_type, _ in FAMILY_ROWS
}
_CHANNEL_LABELS = frozenset(
    {
        "Ligand-gated ion channels",
        "Voltage-gated ion channels",
        "Other ion channels",
    }
)


def section0_unassigned_gates(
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


def channel_family_labels(row: RowResult) -> set[str]:
    """Resolve channel labels from sealed FAMILY_ROWS → TYPE_SUBCLASS_PAIRS.

    Auxiliary subunits are never mapped through TYPE_SUBCLASS_PAIRS.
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


def working_channel_membership(
    row: RowResult | None,
    evidence: JsonDict,
    label: str | None,
    status: str,
) -> tuple[str | None, str]:
    """Local ion-channel consensus for unassigned + Ion Channel under full §0 gates."""
    if row is None or not section0_unassigned_gates(
        row, evidence, status, iuphar_class="Ion Channel"
    ):
        return label, status
    labels = channel_family_labels(row)
    if len(labels) != 1:
        return label, status
    working = next(iter(labels))
    evidence.update(
        source="BioETL",
        provider_source="GtoPdb",
        rule_version=LOCAL_SUBCLASS_RULE,
        reason="family_consensus_ion_channel",
    )
    return working, "local"


def working_unassigned_transport_membership(
    row: RowResult | None,
    evidence: JsonDict,
    label: str | None,
    status: str,
) -> tuple[str | None, str | None, str]:
    """Unassigned+Transporter local with full §0 gates including taxon 9606."""
    if row is None or not section0_unassigned_gates(
        row, evidence, status, iuphar_class="Transporter"
    ):
        return label, None, status
    paths = row.direct.paths if row.direct is not None else ()
    working, subgroup, transport_reason = transporter_group(paths, conflicting=False)
    next_status = "fallback" if working == "Other Transporter" else "local"
    evidence.update(
        source="BioETL",
        provider_source="GtoPdb",
        rule_version=LOCAL_SUBCLASS_RULE,
        reason=transport_reason,
    )
    return working, subgroup, next_status


def reviewed_working_membership(
    business: Mapping[str, object],
    row: RowResult | None,
    evidence: JsonDict,
    status: str,
    *,
    review_rules: str | None = None,
) -> tuple[str | None, str, str | None] | None:
    """Project a confirmed subclass while retaining the stored official fields."""
    if (
        row is None
        or (
            review_rules != "rf002-curated-1.0.0"
            and row.result.provenance.rules_version
            not in WORKING_SUBCLASS_REVIEW_RULES_VERSIONS
        )
        or row.result.decision_status != "resolved"
        or status != "unassigned"
        or evidence.get("release") != "2026.3.1"
        or evidence.get("reason") not in {"source_unavailable", "not_found"}
    ):
        return None
    review = reviewed_working_subclass(evidence, row.result.effective_class)
    if (
        review is None
        or business.get("pref_name") != review.form
        or primary_component_form(business) != review.form
    ):
        return None
    evidence.update(
        source=WORKING_REVIEW_SOURCE,
        rule_version=WORKING_REVIEW_RULE,
        reason=WORKING_REVIEW_REASON,
        references=list(review.references),
        form=review.form,
        admission="candidate",
    )
    return review.label, "local", review.subgroup


def _normalized_reviewed_hit(
    business: Mapping[str, object],
    row: RowResult | None,
    parsed: JsonDict,
    projection: Mapping[str, object],
    review_rules: str | None,
) -> tuple[str | None, str, str | None] | None:
    review = reviewed_working_subclass(parsed, projection.get("effective_class"))
    if (
        row is None
        or review is None
        or review_rules != "rf002-curated-1.0.0"
        or row.result.decision_status != "resolved"
        or projection.get("target_subclass_status") != "unassigned"
        or parsed.get("release") != "2026.3.1"
        or parsed.get("reason") not in {"source_unavailable", "not_found"}
        or business.get("pref_name") != review.form
        or primary_component_form(business) != review.form
    ):
        return None
    parsed.update(
        source=WORKING_REVIEW_SOURCE,
        rule_version=WORKING_REVIEW_RULE,
        reason=WORKING_REVIEW_REASON,
        references=list(review.references),
        form=review.form,
        admission="candidate",
    )
    return review.label, "local", review.subgroup


def reviewed_working_after_normalized_class(
    business: Mapping[str, object],
    row: RowResult | None,
    projection: Mapping[str, object],
    *,
    review_rules: str | None,
) -> dict[str, str | None]:
    """Fill a reviewed working scalar after V4 parent normalization."""
    if projection.get("target_working_subclass") is not None:
        return {}
    evidence = projection.get("target_subclass_evidence")
    if not isinstance(evidence, str):
        return {}
    parsed = json.loads(evidence)
    if not isinstance(parsed, dict):
        return {}
    local = reviewed_working_membership(
        business,
        row,
        parsed,
        str(projection.get("target_subclass_status")),
        review_rules=review_rules,
    ) or _normalized_reviewed_hit(business, row, parsed, projection, review_rules)
    if local is None:
        return {}
    working, status, subgroup = local
    return {
        "target_working_subclass": working,
        "target_subclass_status": status,
        "target_subgroup": subgroup,
        "target_subclass_evidence": serialize_json_canonical(parsed),
    }


def local_protein_membership(
    business: Mapping[str, object],
    row: RowResult | None,
    evidence: JsonDict,
    status: str,
    family_snapshot: IndexedSnapshot | None,
    *,
    allow_local: bool,
    review_rules: str | None,
) -> tuple[str | None, str, str | None] | None:
    """Prefer specific family evidence before enabling working membership."""
    if not allow_local:
        return None
    if (
        row
        and family_snapshot
        and status == "unassigned"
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
            return working, "local" if working else "unassigned", None
    return reviewed_working_membership(
        business, row, evidence, status, review_rules=review_rules
    )

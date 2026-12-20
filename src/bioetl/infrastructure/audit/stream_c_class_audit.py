"""Stream C audit primitives for the IUPHAR target-class program.

Covers the shared, deterministic parts of #14681 (class conflicts and parent
switches), #14682 (Other Protein Target subclass evidence), #14684
(orthology donors) and #14669 (concrete-subclass coverage).

Every public function is pure: it consumes row mappings and returns a
typed registry. Reading Delta snapshots stays in
:mod:`bioetl.infrastructure.audit.gold_v13_audit`; this module never mutates
Delta, never rewrites official IUPHAR fields and never grants write
authority. Review status ``HOLD`` and ``REJECT`` are outcomes, not writes.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import TypedDict

Row = Mapping[str, object]

GOLD_CONFLICT_PREDICATES: tuple[str, ...] = (
    "conflicting_activity_name",
    "direct_class_conflict",
    "direct_local_conflict",
)

EXPECTED_SHA_9142 = "e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf"
EXPECTED_SHA_149 = "0d198d974226ef901412635c0da1e4ee07751603d93ddd490b1c26c379e07d5a"
EXPECTED_SHA_254 = "6a4df5ffd2b51a0d0bb6c9438038ff41063f369443fc76dce3f9037a070d1390"
EXPECTED_SHA_67 = "a98316035a89501b9cc5c970030d7db7c10315986c958509540a928ea5fb86e9"
EXPECTED_SHA_536 = "5fdee1afd0e0d67160b5474b2ba193b7628c2b1962f4af17fe8ffba0919964b6"

EXPECTED_PARENT_SWITCHES = 31
ION_CHANNEL = "Ion Channel"
OTHER_PROTEIN_TARGET = "Other Protein Target"
EXPECTED_PARENT_SWITCH_GROUPS = {
    ("Receptor", ION_CHANNEL): 15,
    ("Enzyme", OTHER_PROTEIN_TARGET): 8,
    ("Receptor", OTHER_PROTEIN_TARGET): 5,
    (ION_CHANNEL, OTHER_PROTEIN_TARGET): 3,
}
EXPECTED_FILLED_CONFLICTS = 149
EXPECTED_RESIDUAL_CONFLICTS = 98
EXPECTED_FILLED_CONFLICT_PARENTS = {"Receptor": 142, "Transporter": 5, ION_CHANNEL: 2}
EXPECTED_OTHER_PROTEIN_GROUPS = {
    "FAMILY_ONLY": 233,
    "FUNCTION_ONLY": 195,
    "MEMBERSHIP_ONLY": 108,
}
EXPECTED_OTHER_PROTEIN_TOTAL = 536
EXPECTED_EXTENSION_685 = 86
EXPECTED_ORTHOLOGY = {"pairs": 380, "donors": 251, "recipients": 150}
EXPECTED_RECIPIENT_OUTCOMES = {
    "HOLD": 133,
    "PROPOSAL_PENDING": 15,
    "HYPOTHESIS_REJECTED": 2,
}
EXPECTED_DONOR_SOURCES = {"iuphar_normalized": 250, "ec_rule": 1}
EXPECTED_DONOR_SUBCLASS = {"official": 241, "local": 9}
EXPECTED_APPENDIX_ROUTES = {
    "parent": 67,
    "subclass": 158,
    "activity_annotation": 11,
    "review_required": 18,
}
DENOMINATOR = 9142
COVERAGE_THRESHOLD = 0.90
MIN_CONCRETE = 8228
MAX_NONCONCRETE = 914


class ParentSwitchCohort(TypedDict):
    """Already assigned parents that changed between operational and v13."""

    total: int
    groups: dict[str, int]
    ids: list[str]
    ids_sha256: str
    rows: list[dict[str, str]]


class ConflictCohort(TypedDict):
    """Gold conflict membership split into filled and residual parts."""

    total: int
    filled: int
    residual: int
    filled_ids: list[str]
    filled_ids_sha256: str
    residual_ids: list[str]
    residual_ids_sha256: str
    filled_parents: dict[str, int]
    codes: dict[str, list[str]]


class OtherProteinCohort(TypedDict):
    """Other Protein Target rows whose only basis is one evidence kind."""

    total: int
    groups: dict[str, list[str]]
    groups_sha256: dict[str, str]
    ids: list[str]
    ids_sha256: str
    extension_685: list[str]
    owner_parent_conflict: list[str]
    proposed_only: list[str]


class OrthologyCohort(TypedDict):
    """Donor, pair and recipient membership for cross-species transfer."""

    pairs: int
    donors: int
    recipients: int
    donor_sources: dict[str, int]
    donor_subclass: dict[str, int]
    recipient_outcomes: dict[str, int]
    donor_ids: list[str]
    recipient_ids: list[str]
    duplicate_pairs: list[str]
    transfer_allowed: int


class RouteCohort(TypedDict):
    """Appendix A route membership used by the L3A hand-offs."""

    total: int
    routes: dict[str, int]
    ids: list[str]
    ids_sha256: str
    parent_change_ids: list[str]
    parent_change_ids_sha256: str


class CoverageReport(TypedDict):
    """Concrete-subclass coverage against the 90 % threshold."""

    denominator: int
    concrete: int
    non_concrete: int
    minimum: int
    max_non_concrete: int
    met: bool
    numerator: int
    required_numerator: int
    shortfall: int


def sorted_ids_sha256(ids: Iterable[str]) -> str:
    """Hash sorted identifiers as UTF-8 with LF after each identifier."""
    return hashlib.sha256(
        "".join(f"{key}" + chr(10) for key in sorted(ids)).encode()
    ).hexdigest()


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def parent_switch_cohort(operational_rows: Iterable[Row]) -> ParentSwitchCohort:
    """Select the already assigned parents that changed to Gold v13."""
    switches = [
        row
        for row in operational_rows
        if _text(row.get("class_delta")) == "RF006_CHANGE"
    ]
    ids = [_text(row.get("target_id")) for row in switches]
    if any(not key for key in ids) or len(set(ids)) != len(ids):
        raise ValueError("duplicate or absent target in parent switches")
    groups = Counter(
        f"{_text(row.get('operational'))} -> {_text(row.get('gold_v13'))}"
        for row in switches
    )
    if len(switches) != EXPECTED_PARENT_SWITCHES:
        raise ValueError("parent switch count drift")
    expected = {
        f"{key[0]} -> {key[1]}": value
        for key, value in EXPECTED_PARENT_SWITCH_GROUPS.items()
    }
    if dict(groups) != expected:
        raise ValueError("parent switch groups drift")
    return {
        "total": len(switches),
        "groups": dict(groups),
        "ids": sorted(ids),
        "ids_sha256": sorted_ids_sha256(ids),
        "rows": [
            {
                "target_id": _text(row.get("target_id")),
                "accession": _text(row.get("accession")),
                "taxonomy_id": _text(row.get("taxonomy_id")),
                "operational": _text(row.get("operational")),
                "gold_v13": _text(row.get("gold_v13")),
                "class_delta": _text(row.get("class_delta")),
                "concrete_delta": _text(row.get("concrete_delta")),
                "in_extension": _text(row.get("in_extension")),
                "ref": _text(row.get("ref")),
            }
            for row in switches
        ],
    }


def conflict_cohort(
    gold_rows: Iterable[Row],
    gap_rows: Iterable[Row],
    *,
    predicates: Sequence[str] = GOLD_CONFLICT_PREDICATES,
) -> ConflictCohort:
    """Split Gold conflicts into filled assignments and the residual ledger."""
    from bioetl.infrastructure.audit.gold_v13_audit import (
        tier,
        verify_conflicts,
    )

    materialised = list(gold_rows)
    report = verify_conflicts(materialised, gap_rows, predicates)
    source = {str(row["target_id"]): row for row in materialised}
    filled = sorted(
        key
        for key, codes in report["by_id"].items()
        if codes and tier(source[key]) == "specific"
    )
    residual = sorted(set(report["by_id"]) - set(filled))
    parents = Counter(_text(source[key].get("effective_class")) for key in filled)
    if len(filled) != EXPECTED_FILLED_CONFLICTS:
        raise ValueError("filled conflict count drift")
    if len(residual) != EXPECTED_RESIDUAL_CONFLICTS:
        raise ValueError("residual conflict count drift")
    if dict(parents) != EXPECTED_FILLED_CONFLICT_PARENTS:
        raise ValueError("filled conflict parents drift")
    if sorted_ids_sha256(filled) != EXPECTED_SHA_149:
        raise ValueError("filled conflict digest drift")
    return {
        "total": int(report["conflicts"]),
        "filled": len(filled),
        "residual": len(residual),
        "filled_ids": filled,
        "filled_ids_sha256": sorted_ids_sha256(filled),
        "residual_ids": residual,
        "residual_ids_sha256": sorted_ids_sha256(residual),
        "filled_parents": dict(parents),
        "codes": {key: list(value) for key, value in sorted(report["by_id"].items())},
    }


def _other_protein_selection_rows(gap_rows: Iterable[Row]) -> list[Row]:
    """Keep the held Other Protein Target rows of the residual ledger."""
    return [
        row
        for row in gap_rows
        if _text(row.get("parent")) == OTHER_PROTEIN_TARGET
        and _text(row.get("outcome")) == "HOLD"
    ]


def _other_protein_row_flags(row: Row) -> tuple[str, str, bool, bool, bool]:
    """Return decision, target id and the three review flags of one row."""
    return (
        _text(row.get("decision")),
        _text(row.get("target_id")),
        _text(row.get("extension685")) == "1",
        _text(row.get("owner_parent_conflict")) == "1",
        bool(_text(row.get("proposed_only"))),
    )


def _other_protein_group_state(
    gap_rows: Iterable[Row],
) -> tuple[dict[str, list[str]], list[str], list[str], list[str]]:
    """Collect the group members and the three review flags of the cohort."""
    groups: dict[str, list[str]] = {key: [] for key in EXPECTED_OTHER_PROTEIN_GROUPS}
    extension_685: list[str] = []
    owner_conflict: list[str] = []
    proposed: list[str] = []
    for row in _other_protein_selection_rows(gap_rows):
        decision, key, is_extension, is_conflict, is_proposed = (
            _other_protein_row_flags(row)
        )
        if decision in groups:
            groups[decision].append(key)
        if is_extension:
            extension_685.append(key)
        if is_conflict:
            owner_conflict.append(key)
        if is_proposed:
            proposed.append(key)
    return groups, extension_685, owner_conflict, proposed


def other_protein_subclass_cohort(gap_rows: Iterable[Row]) -> OtherProteinCohort:
    """Select the three disjoint single-basis Other Protein Target groups."""
    groups, extension_685, owner_conflict, proposed = _other_protein_group_state(
        gap_rows
    )
    sizes = {name: len(values) for name, values in groups.items()}
    if sizes != EXPECTED_OTHER_PROTEIN_GROUPS:
        raise ValueError("Other Protein Target group sizes drift")
    union = set().union(*(set(values) for values in groups.values()))
    if len(union) != EXPECTED_OTHER_PROTEIN_TOTAL:
        raise ValueError("Other Protein Target groups are not disjoint")
    if sorted_ids_sha256(union) != EXPECTED_SHA_536:
        raise ValueError("Other Protein Target cohort digest drift")
    selected = sorted(set(extension_685) & union)
    if len(selected) != EXPECTED_EXTENSION_685:
        raise ValueError("extension 685 overlap drift")
    return {
        "total": len(union),
        "groups": {name: sorted(values) for name, values in groups.items()},
        "groups_sha256": {
            name: sorted_ids_sha256(values) for name, values in groups.items()
        },
        "ids": sorted(union),
        "ids_sha256": sorted_ids_sha256(union),
        "extension_685": selected,
        "owner_parent_conflict": sorted(set(owner_conflict) & union),
        "proposed_only": sorted(set(proposed) & union),
    }


def orthology_cohort(
    pair_rows: Iterable[Row], gap_rows: Iterable[Row]
) -> OrthologyCohort:
    """Measure donor, pair and recipient membership for cross-species transfer."""
    pairs = list(pair_rows)
    keys = [
        (_text(row.get("target_id")), _text(row.get("matched_id"))) for row in pairs
    ]
    if any(not target or not donor for target, donor in keys):
        raise ValueError("pair without target or donor")
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate (target_id, matched_id) pair")
    donors: dict[str, Row] = {}
    for row in pairs:
        donors.setdefault(_text(row.get("matched_id")), row)
    recipients = sorted({target for target, _ in keys})
    outcomes = {
        _text(row.get("target_id")): _text(row.get("outcome")) for row in gap_rows
    }
    recipient_outcomes = Counter(outcomes.get(key, "ABSENT") for key in recipients)
    donor_sources = Counter(
        _text(row.get("donor_l1_source")) for row in donors.values()
    )
    donor_subclass = Counter(
        _text(row.get("donor_l2_status"))
        for row in donors.values()
        if _text(row.get("donor_l1_source")) == "iuphar_normalized"
    )
    if len(pairs) != EXPECTED_ORTHOLOGY["pairs"]:
        raise ValueError("pair count drift")
    if len(donors) != EXPECTED_ORTHOLOGY["donors"]:
        raise ValueError("donor count drift")
    if len(recipients) != EXPECTED_ORTHOLOGY["recipients"]:
        raise ValueError("recipient count drift")
    if dict(donor_sources) != EXPECTED_DONOR_SOURCES:
        raise ValueError("donor source drift")
    if dict(donor_subclass) != EXPECTED_DONOR_SUBCLASS:
        raise ValueError("donor subclass drift")
    if dict(recipient_outcomes) != EXPECTED_RECIPIENT_OUTCOMES:
        raise ValueError("recipient outcome drift")
    return {
        "pairs": len(pairs),
        "donors": len(donors),
        "recipients": len(recipients),
        "donor_sources": dict(donor_sources),
        "donor_subclass": dict(donor_subclass),
        "recipient_outcomes": dict(recipient_outcomes),
        "donor_ids": sorted(donors),
        "recipient_ids": recipients,
        "duplicate_pairs": [],
        "transfer_allowed": sum(
            1 for row in pairs if _text(row.get("transfer")).upper() == "YES"
        ),
    }


def appendix_route_cohort(extract_rows: Iterable[Row]) -> RouteCohort:
    """Verify appendix A route membership and the parent-change subset."""
    rows = list(extract_rows)
    ids = [_text(row.get("target_id")) for row in rows]
    if len(rows) != 254 or any(not key for key in ids):
        raise ValueError("appendix extract size drift")
    if len(set(ids)) != len(ids):
        raise ValueError("appendix extract contains duplicates")
    if sorted_ids_sha256(ids) != EXPECTED_SHA_254:
        raise ValueError("appendix extract digest drift")
    routes = Counter(_text(row.get("route")) for row in rows)
    if dict(routes) != EXPECTED_APPENDIX_ROUTES:
        raise ValueError("appendix route drift")
    parent_change = [
        _text(row.get("target_id"))
        for row in rows
        if _text(row.get("parent")) != _text(row.get("proposed_parent"))
    ]
    if len(parent_change) != 67:
        raise ValueError("appendix parent-change count drift")
    if sorted_ids_sha256(parent_change) != EXPECTED_SHA_67:
        raise ValueError("appendix parent-change digest drift")
    return {
        "total": len(rows),
        "routes": dict(routes),
        "ids": sorted(ids),
        "ids_sha256": sorted_ids_sha256(ids),
        "parent_change_ids": sorted(parent_change),
        "parent_change_ids_sha256": sorted_ids_sha256(parent_change),
    }


def concrete_coverage(
    subclass_sets: Mapping[str, Sequence[str]],
    *,
    allowed: Iterable[str],
    denominator: int = DENOMINATOR,
    minimum: int = MIN_CONCRETE,
) -> CoverageReport:
    """Count targets carrying at least one allowed concrete subclass."""
    permitted = set(allowed)
    concrete = 0
    for labels in subclass_sets.values():
        if any(label in permitted for label in labels):
            concrete += 1
    non_concrete = denominator - concrete
    met = 10 * concrete >= 9 * denominator
    return {
        "denominator": denominator,
        "concrete": concrete,
        "non_concrete": non_concrete,
        "minimum": minimum,
        "max_non_concrete": MAX_NONCONCRETE,
        "met": met,
        "numerator": 10 * concrete,
        "required_numerator": 9 * denominator,
        "shortfall": max(0, minimum - concrete),
    }


def labels_from_json(raw: object) -> list[str]:
    """Read a stored subclass array without inventing a label."""
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        values = [str(item) for item in raw]
    else:
        parsed = json.loads(str(raw))
        if not isinstance(parsed, list):
            raise ValueError("invalid subclass array")
        values = [str(item) for item in parsed]
    return [value for value in values if value.strip()]

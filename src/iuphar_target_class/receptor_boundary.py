"""TC-RF-209 read-only receptor boundary review.

Missing appendix cohorts, unsigned substitutions and absent independent
review keep the report BLOCKED. A protein name never authorizes a class
change, and official IUPHAR fields are not written.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TypedDict

from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from iuphar_target_class.hierarchy import FamilyPath
from iuphar_target_class.receptor_groups import receptor_group

BLOCKED = "BLOCKED"
HOLD = "HOLD"
NOT_VERIFIABLE = "NOT_VERIFIABLE"
_NAME_MARKERS = ("receptor", "рецептор")
_OFFICIAL_FIELDS = (
    "iuphar_class",
    "iuphar_subclasses",
    "iuphar_target_id",
    "iuphar_family",
)


# Component 4097 is absent from pinned repository extracts. It is taken
# from the live ChEMBL target record CHEMBL5742, retrieved 2026-12-20.
# Shared HGNC:1158 still does not merge the two components.
class _TspoIdentity(TypedDict):
    taxon: str
    component_id: str
    accession: str
    component_status: str
    source: str


TSPO_PINNED: dict[str, _TspoIdentity] = {
    "CHEMBL5139": {
        "taxon": "9606",
        "component_id": "3443",
        "accession": "B1AH88",
        "component_status": "pinned",
        "source": "identity-check+chembl-api",
    },
    "CHEMBL5742": {
        "taxon": "9606",
        "component_id": "4097",
        "accession": "P30536",
        "component_status": "pinned",
        "source": "chembl-api",
    },
}
RELATED_ABSENT = (
    "PGRMC1",
    "PGRMC2",
    "NCOR1",
    "NCOR2",
    "PPARGC1A",
    "REEP5",
)


class _Report(TypedDict):
    status: str
    write_allowed: bool
    independent_review: str
    missing_inputs: list[str]
    original_count: int | None
    transition_count: int | None
    intersection: list[str] | None
    controls: list[dict[str, object]]
    new_assignments: int


def name_authorizes_class_change(name: str, official_type: str) -> bool:
    """A receptor word or a similar ligand name is not a class decision."""
    del name, official_type
    return False


def tspo_assignment_confirmed(
    target_id: str, taxon: str, component_id: str, accession: str
) -> bool:
    """Confirm only the pinned TSPO identity. A swapped accession stays false."""
    pinned = TSPO_PINNED.get(target_id)
    if pinned is None or taxon != pinned["taxon"] or accession != pinned["accession"]:
        return False
    return component_id == pinned["component_id"]


def chembl3875_axes() -> dict[str, object]:
    """Keep Trhr2, Mlnr and their union as separate unfused matches."""
    return {
        "target_id": "CHEMBL3875",
        "taxon": "10116",
        "component_id": "2195",
        "accession": "A6IZR3",
        "trhr2": {
            "provider_id": "754",
            "mouse_symbol": "Trhr2",
            "mouse_entrez": "170732",
            "rat_symbol": "Mlnr",
            "confirmed_link": False,
        },
        "mlnr": {
            "uniprot_gene": "Mlnr",
            "gene_id": "252859",
            "rat_swissprot": "",
            "human_mlnr_accession": "O43193",
            "confirmed_link": False,
        },
        "union_fused": False,
        "original_class_preserved": True,
        "status": HOLD,
    }


def replay_receptor_paths(
    label: str,
    paths: Sequence[FamilyPath],
    release: str,
    *,
    direct_function_evidence: bool,
) -> dict[str, object]:
    """Record each path and the combined receptor_group result separately."""
    per_path = [
        {
            "path": list(path.root_to_leaf),
            "group": receptor_group(label, (path,), release)[0],
            "reason": receptor_group(label, (path,), release)[1],
        }
        for path in paths
    ]
    group, reason = receptor_group(label, paths, release)
    function_reason = (
        "direct_receptor_function"
        if direct_function_evidence
        else "missing_direct_receptor_function"
    )
    return {
        "label": label,
        "release": release,
        "paths": per_path,
        "combined_group": group,
        "combined_reason": reason,
        "function_reason": function_reason,
        "class_change": False,
    }


def label_substitution_rejected(row: Mapping[str, object], label: str) -> bool:
    """Measure ordinary validation of a label-only substitution."""
    swapped = dict(row)
    swapped["effective_subclasses"] = f'["{label}"]'
    return not valid_effective_subclasses(swapped)


def official_fields_unchanged(
    before: Mapping[str, object], after: Mapping[str, object]
) -> bool:
    return all(before.get(field) == after.get(field) for field in _OFFICIAL_FIELDS)


def _missing_inputs(
    original: Sequence[str] | None,
    transitions: Sequence[str] | None,
    other_to_receptor: Sequence[str] | None,
    hydrolase: Sequence[str] | None,
    gpcr: Sequence[str] | None,
) -> list[str]:
    missing: list[str] = []
    expected = (
        ("original_receptors_20", original, 20),
        ("receptor_transitions_21", transitions, 21),
        ("other_protein_to_receptor_15", other_to_receptor, 15),
        ("hydrolase_substitutions_20", hydrolase, 20),
        ("gpcr_substitutions_86", gpcr, 86),
    )
    for name, values, size in expected:
        if values is None:
            missing.append(name)
        elif len(values) != size or len(set(values)) != size:
            missing.append(f"{name}_identity")
    missing.append("independent_reviewer")
    missing.append("gold_v13_delta")
    missing.append("appendix_a_signed_protocol")
    return missing


def verify_receptor_boundary(
    *,
    original_receptors: Sequence[str] | None = None,
    transitions: Sequence[str] | None = None,
    other_protein_to_receptor: Sequence[str] | None = None,
    hydrolase_ids: Sequence[str] | None = None,
    gpcr_ids: Sequence[str] | None = None,
    controls: Sequence[Mapping[str, object]] = (),
) -> _Report:
    """Return BLOCKED unless every required cohort and review is present.

    Supplied lists are counted only when their size and uniqueness match.
    This function never fills a missing cohort from names or Gold leftovers.
    """
    missing = _missing_inputs(
        original_receptors,
        transitions,
        other_protein_to_receptor,
        hydrolase_ids,
        gpcr_ids,
    )
    intersection: list[str] | None = None
    if original_receptors is not None and transitions is not None:
        intersection = sorted(set(original_receptors) & set(transitions))
    recorded = [dict(item) for item in controls]
    return {
        "status": BLOCKED if missing else HOLD,
        "write_allowed": False,
        "independent_review": NOT_VERIFIABLE,
        "missing_inputs": missing,
        "original_count": None
        if original_receptors is None
        else len(original_receptors),
        "transition_count": None if transitions is None else len(transitions),
        "intersection": intersection,
        "controls": recorded,
        "new_assignments": 0,
    }


def related_protein_hold(symbol: str) -> dict[str, object]:
    """Absent related proteins stay on HOLD and outside the 20 and 86 counts."""
    if symbol not in RELATED_ABSENT:
        raise ValueError(f"unlisted related protein: {symbol}")
    return {
        "symbol": symbol,
        "status": HOLD,
        "reason": "absent_from_pinned_iuphar_and_no_independent_receptor_action",
        "counted_in_20": False,
        "counted_in_86": False,
        "class_change": False,
    }


def name_marker_present(text: str) -> bool:
    lowered = text.casefold()
    return any(marker in lowered for marker in _NAME_MARKERS)

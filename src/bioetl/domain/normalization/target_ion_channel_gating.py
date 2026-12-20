"""Ion-channel gating axis kept separate from official subclass labels.

The axis stores proven opening mechanisms with observation context. Official
VGIC/LGIC labels, structural family membership, modulation, conductance and
selectivity never fill a mechanism by themselves.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from typing import Final

from bioetl.domain.normalization.json import serialize_json_canonical

GATING_DICTIONARY_VERSION: Final = "tc-rf-216.gating.v1"
GATING_AXIS_NAME: Final = "gating_mechanism"
IUPHAR_CHANNEL_GUIDE_DOI: Final = "10.1111/bph.16178"

OFFICIAL_CHANNEL_SUBCLASSES: Final = frozenset(
    {
        "Ligand-gated ion channels",
        "Voltage-gated ion channels",
        "Other ion channels",
        "Ligand-gated ion channel",
        "Voltage-gated ion channel",
        "Other ion channel",
        "Ion Channel.Ligand-gated ion channel",
        "Ion Channel.Voltage-gated ion channel",
        "Ion Channel.Other ion channel",
    }
)
NON_SPECIFIC_SUBCLASS_LABELS: Final = frozenset(
    {
        "Other protein targets",
        "Other Protein",
        "Unresolved ion channel subclass",
        "Unresolved enzyme subclass",
        "Unresolved transporter subclass",
        "Unresolved",
    }
)
GATING_STIMULI: Final = frozenset(
    {
        "voltage",
        "extracellular_ligand",
        "intracellular_ligand",
        "cyclic_nucleotide",
        "calcium",
        "sodium",
        "proton",
        "lipid",
        "mechanical",
        "temperature",
        "constitutive_leak",
    }
)
NON_GATING_DIMENSIONS: Final = frozenset(
    {
        "modulation",
        "conductance",
        "selectivity",
        "structural_class",
        "official_subclass",
        "family",
    }
)
COMPONENT_ROLES: Final = frozenset(
    {"pore_forming", "heteromer_component", "auxiliary", "unknown"}
)
PORE_ROLES: Final = frozenset({"pore_forming", "heteromer_component"})
ASSERTION_STATUSES: Final = frozenset({"proven", "uncertain"})
COMBINATIONS: Final = frozenset({"single", "joint", "independent"})
CONTEXT_FIELDS: Final = (
    "species",
    "isoform",
    "complex_composition",
    "observation",
)
SCHEMA_INCLUSION_DECISION: Final = {
    "axis": GATING_AXIS_NAME,
    "dictionary_version": GATING_DICTIONARY_VERSION,
    "included": False,
    "decision": "exclude",
    "reason": (
        "Axis inclusion needs an owner decision and proven mechanisms from "
        "TC-RF-208 plus taxonomy inputs from TC-RF-211/212/213. Production "
        "Gold schemas stay unchanged."
    ),
}

type _Row = Mapping[str, object]


class GatingContractError(ValueError):
    """Raised when a gating assertion violates the RF-216 contract."""


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value.strip() != value:
        raise GatingContractError(f"{field} must be a non-empty trimmed string")
    return value


def _string_list(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise GatingContractError(f"{field} must be a sequence of strings")
    items = tuple(_text(item, field) for item in value)
    return items


def _sorted_unique(values: Sequence[str]) -> tuple[str, ...]:
    return tuple(sorted(set(values)))


def infer_mechanism_from_official_subclass(label: object) -> dict[str, object]:
    """Official VGIC/LGIC labels never assign a gating mechanism."""
    subclass = label if isinstance(label, str) else None
    return {
        "dictionary_version": GATING_DICTIONARY_VERSION,
        "official_subclass": subclass,
        "status": "uncertain",
        "assertions": [],
        "reason": "official_subclass_is_not_functional_evidence",
    }


def _require_context(raw: object) -> dict[str, str]:
    if not isinstance(raw, Mapping):
        raise GatingContractError("observation context must be an object")
    context = {field: _text(raw.get(field), field) for field in CONTEXT_FIELDS}
    extra = sorted(set(raw) - set(CONTEXT_FIELDS))
    if extra:
        raise GatingContractError(f"unknown context fields: {extra}")
    return context


def _require_stimuli(raw: object, combination: str) -> tuple[str, ...]:
    stimuli = _sorted_unique(_string_list(raw, "stimuli"))
    unknown = [item for item in stimuli if item not in GATING_STIMULI]
    if unknown:
        raise GatingContractError(f"unknown gating stimuli: {unknown}")
    blocked = [item for item in stimuli if item in NON_GATING_DIMENSIONS]
    if blocked:
        raise GatingContractError(
            f"non-gating dimensions cannot open a channel: {blocked}"
        )
    if combination == "single" and len(stimuli) != 1:
        raise GatingContractError("single combination requires exactly one stimulus")
    if combination == "joint" and len(stimuli) < 2:
        raise GatingContractError("joint combination requires at least two stimuli")
    if combination == "independent" and len(stimuli) != 1:
        raise GatingContractError(
            "independent observations stay separate single-stimulus assertions"
        )
    return stimuli


def _require_member(
    value: object, field: str, allowed: frozenset[str], label: str
) -> str:
    text = _text(value, field)
    if text not in allowed:
        raise GatingContractError(f"unsupported {label}: {text}")
    return text


def _stimuli_for_status(
    raw: Mapping[str, object], status: str, combination: str
) -> tuple[str, ...]:
    if status == "uncertain" and not raw.get("stimuli"):
        return ()
    return _require_stimuli(raw.get("stimuli", ()), combination)


def _require_proven_evidence(
    status: str,
    role: str,
    sources: tuple[str, ...],
    stimuli: tuple[str, ...],
) -> None:
    if status != "proven":
        return
    if role not in PORE_ROLES:
        raise GatingContractError(
            "proven gating requires a pore-forming or heteromer component role"
        )
    if not sources:
        raise GatingContractError("proven gating requires applicable source_refs")
    if not stimuli:
        raise GatingContractError("proven gating requires at least one stimulus")
    if any(source in OFFICIAL_CHANNEL_SUBCLASSES for source in sources):
        raise GatingContractError(
            "official subclass labels are not applicable gating sources"
        )


def _require_simultaneous(raw: Mapping[str, object], combination: str) -> bool:
    simultaneous = raw.get("simultaneous", combination == "joint")
    if combination == "joint" and simultaneous is not True:
        raise GatingContractError("joint opening requires simultaneous stimulus action")
    if combination != "joint" and simultaneous is True:
        raise GatingContractError(
            "simultaneous action is reserved for joint assertions"
        )
    return bool(simultaneous) if combination == "joint" else False


def normalize_assertion(raw: Mapping[str, object]) -> dict[str, object]:
    """Return one canonical gating assertion or raise."""
    dimension = raw.get("dimension", "gating_stimulus")
    if dimension != "gating_stimulus":
        raise GatingContractError("only gating_stimulus is stored on this axis")
    status = _require_member(
        raw.get("status"), "status", ASSERTION_STATUSES, "assertion status"
    )
    role = _require_member(
        raw.get("component_role"), "component_role", COMPONENT_ROLES, "component role"
    )
    combination = _require_member(
        raw.get("combination", "single"), "combination", COMBINATIONS, "combination"
    )
    form_id = _text(raw.get("form_id"), "form_id")
    context = _require_context(raw.get("context"))
    sources = _sorted_unique(_string_list(raw.get("source_refs", ()), "source_refs"))
    stimuli = _stimuli_for_status(raw, status, combination)
    _require_proven_evidence(status, role, sources, stimuli)
    simultaneous = _require_simultaneous(raw, combination)
    assertion = {
        "form_id": form_id,
        "component_role": role,
        "dimension": "gating_stimulus",
        "combination": combination,
        "stimuli": list(stimuli),
        "simultaneous": bool(simultaneous) if combination == "joint" else False,
        "context": context,
        "source_refs": list(sources),
        "status": status,
    }
    assertion["assertion_id"] = hashlib.sha256(
        serialize_json_canonical(assertion).encode("utf-8")
    ).hexdigest()
    return assertion


def _canonical_assertions(
    raw_assertions: Sequence[Mapping[str, object]],
) -> list[dict[str, object]]:
    normalized = [normalize_assertion(item) for item in raw_assertions]
    unique: dict[str, dict[str, object]] = {}
    for item in normalized:
        unique[str(item["assertion_id"])] = item
    return [unique[key] for key in sorted(unique)]


def normalize_gating_record(
    raw: Mapping[str, object], *, axis_enabled: bool
) -> dict[str, object]:
    """Canonicalize a form record. Disabled axis keeps historical subclass fields."""
    official = raw.get("official_subclass")
    if official is not None and not isinstance(official, str):
        raise GatingContractError("official_subclass must be a string or omitted")
    historical = {
        "form_id": raw.get("form_id"),
        "official_subclass": official,
        "effective_class": raw.get("effective_class"),
        "effective_subclasses": raw.get("effective_subclasses"),
        "target_working_subclass": raw.get("target_working_subclass"),
    }
    if not axis_enabled:
        return {
            **historical,
            "dictionary_version": GATING_DICTIONARY_VERSION,
            "axis_enabled": False,
            "status": "historical",
            "assertions": [],
            "reason": "axis_excluded_from_schema_version",
        }
    assertions_raw = raw.get("assertions", ())
    if not isinstance(assertions_raw, Sequence) or isinstance(
        assertions_raw, (str, bytes)
    ):
        raise GatingContractError("assertions must be a sequence")
    assertions = _canonical_assertions(
        [item for item in assertions_raw if isinstance(item, Mapping)]
    )
    if len(assertions) != len(list(assertions_raw)):
        raise GatingContractError("each assertion must be an object")
    proven = [item for item in assertions if item["status"] == "proven"]
    status = "proven" if proven else "uncertain"
    return {
        **historical,
        "dictionary_version": GATING_DICTIONARY_VERSION,
        "axis_enabled": True,
        "status": status,
        "assertions": assertions,
        "reason": "proven_mechanisms" if proven else "mechanism_uncertain",
    }


def reread_gating_record(
    raw: Mapping[str, object], *, axis_enabled: bool, reverse: bool = False
) -> dict[str, object]:
    """Reread assertions in either input order and keep the full conditioned set."""
    payload = dict(raw)
    assertions = payload.get("assertions", ())
    if isinstance(assertions, Sequence) and not isinstance(assertions, (str, bytes)):
        ordered = list(assertions)
        payload["assertions"] = list(reversed(ordered)) if reverse else ordered
    return normalize_gating_record(payload, axis_enabled=axis_enabled)


def _assertion_objects(value: object) -> tuple[Mapping[str, object], ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise GatingContractError("assertions must be a sequence")
    items: list[Mapping[str, object]] = []
    for item in value:
        if not isinstance(item, Mapping):
            raise GatingContractError("each assertion must be an object")
        items.append(item)
    return tuple(items)


def reject_auxiliary_transfer(
    source: Mapping[str, object], auxiliary_form_id: str
) -> None:
    """Pore gating never transfers onto an auxiliary subunit."""
    record = normalize_gating_record(source, axis_enabled=True)
    if any(
        item["status"] == "proven" for item in _assertion_objects(record["assertions"])
    ):
        raise GatingContractError(
            f"gating mechanism cannot transfer to auxiliary subunit {auxiliary_form_id}"
        )


def specific_subclass_coverage(rows: Sequence[_Row]) -> int:
    """Count targets with at least one concrete subclass label."""
    covered: set[str] = set()
    for row in rows:
        target_id = row.get("target_id")
        if not isinstance(target_id, str) or not target_id:
            continue
        labels = row.get("effective_subclasses", ())
        values: tuple[str, ...]
        if isinstance(labels, str):
            values = (labels,)
        elif isinstance(labels, Sequence):
            values = tuple(str(item) for item in labels)
        else:
            values = ()
        working = row.get("target_working_subclass")
        if isinstance(working, str):
            values = (*values, working)
        if any(_is_specific_label(label) for label in values):
            covered.add(target_id)
    return len(covered)


def _is_specific_label(label: str) -> bool:
    if label in NON_SPECIFIC_SUBCLASS_LABELS or label.startswith("Unresolved"):
        return False
    return bool(label)


def coverage_unchanged_when_only_gating_changes(
    before: Sequence[_Row], after: Sequence[_Row]
) -> bool:
    """Gating-only edits must not change specific-subclass coverage."""
    return specific_subclass_coverage(before) == specific_subclass_coverage(after)


__all__ = [
    "ASSERTION_STATUSES",
    "COMBINATIONS",
    "COMPONENT_ROLES",
    "CONTEXT_FIELDS",
    "GATING_AXIS_NAME",
    "GATING_DICTIONARY_VERSION",
    "GATING_STIMULI",
    "IUPHAR_CHANNEL_GUIDE_DOI",
    "NON_GATING_DIMENSIONS",
    "NON_SPECIFIC_SUBCLASS_LABELS",
    "OFFICIAL_CHANNEL_SUBCLASSES",
    "PORE_ROLES",
    "SCHEMA_INCLUSION_DECISION",
    "GatingContractError",
    "coverage_unchanged_when_only_gating_changes",
    "infer_mechanism_from_official_subclass",
    "normalize_assertion",
    "normalize_gating_record",
    "reject_auxiliary_transfer",
    "reread_gating_record",
    "specific_subclass_coverage",
]

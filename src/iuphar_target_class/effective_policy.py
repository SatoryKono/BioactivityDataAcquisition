"""Resolve channel conflicts and infer effective classes from EC categories."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping

from .models import EcNumber
from .policy import EC_SINGULAR
from .resolution import Resolution

ION_CHANNEL = "Ion Channel"
EXCHANGER_CLASS = "Transporters.SLC superfamily of solute carriers"
TRANSCRIPTION_FACTOR_CLASS = "Receptor.Nuclear receptor"
CHANNEL_PRIORITY_RULE = "ion_channel_over_enzyme"
EC_CLASS_RULE = "ec_effective_class"
KEYWORD_CLASS_RULE = "name_keyword_effective_class"
REVIEWED_CLASS_RULE = "reviewed_target_effective_class"

_NAME_KEYWORDS = {
    ION_CHANNEL: r"channels?|chanels?",
    "Receptor": r"receptors?",
    "Transporter": r"transporters?",
    "Enzyme.Transferase": r"kinases?|elongases?|transferases?",
    "Enzyme.Oxidoreductase": r"oxidases?|dehydrogenases?|reductases?|oxidoreductases?",
    "Enzyme.Hydrolase": r"hydrolases?|phosphatases?|proteases?|peptidases?|esterases?|nucleases?",
    "Enzyme.Lyase": r"lyases?",
    "Enzyme.Isomerase": r"isomerases?|racemases?|epimerases?",
    "Enzyme.Ligase": r"ligases?",
    "Enzyme.Translocase": r"translocases?",
}
_ASSIGNED_NAME_WORDS = {
    label: re.compile(
        rf"\b(?:{pattern})\b(?![\s-]+(?:inhibitors?|blockers?|activators?|agonists?|"
        r"antagonists?|ligands?|binding|associated|interacting|regulators?|substrates?)\b)",
        re.IGNORECASE,
    )
    for label, pattern in _NAME_KEYWORDS.items()
}
_ENZYME_PREFIX = "Enzyme."
_EC_LABELS = dict(EC_SINGULAR)
_FUNCTIONAL_RELATION = re.compile(
    r"\b(?:inhibitors?|blockers?|activators?|agonists?|antagonists?|ligands?|"
    r"binding|associated|interacting|regulators?|substrates?)\b",
    re.IGNORECASE,
)
_FUNCTIONAL_RELATION_PREFIX = re.compile(
    r"\b(?:(?:inhibitor|blocker|activator|agonist|antagonist|ligand|regulator|substrate|"
    r"partner|subunit|protease|peptidase|cofactor|coactivator|corepressor)s?"
    r"[\s-]+(?:of|for)|(?:binding|bound)[\s-]+to|"
    r"(?:interacting|associated)[\s-]+with)\b[^,;()]*$",
    re.IGNORECASE,
)
_TRANSCRIPTION_FACTOR = re.compile(r"\btranscription[\s-]+factors?\b", re.IGNORECASE)
_CATALYTIC_INACTIVE = re.compile(
    r"^inactive\b|\binactive\b(?=[\s)\]]*$)|\bpseudo[\s-]?kinases?\b|"
    r"\bcatalytically[\s-]+inactive\b",
    re.IGNORECASE,
)
_TRANSCRIPTION_FACTOR_RELATED = re.compile(
    r"\b(?:binding|interacting|associated|inhibitors?|activators?|regulators?|"
    r"substrates?|proteases?|peptidases?|subunits?|polypeptides?|cofactors?|coactivators?|corepressors?)\b",
    re.IGNORECASE,
)


def ec_categories(numbers: tuple[EcNumber, ...]) -> frozenset[int]:
    """Use the confirmed top level, including for partial EC codes."""
    return frozenset(int(item.confirmed_levels[0]) for item in numbers if item.valid)


def select_channel_priority(outcome: Resolution) -> Resolution:
    confirmed = {
        outcome.iuphar_class,
        outcome.local_class,
        *outcome.iuphar_class_candidates,
    }
    enzyme_classes = {
        label
        for label in confirmed
        if label == "Enzyme" or (label or "").startswith(_ENZYME_PREFIX)
    }
    if (
        ION_CHANNEL not in confirmed
        or not enzyme_classes
        or not confirmed.issubset({ION_CHANNEL, None, *enzyme_classes})
        or outcome.effective_class == ION_CHANNEL
    ):
        return outcome
    return _with_effective_class(
        outcome,
        ION_CHANNEL,
        "channel_priority",
        CHANNEL_PRIORITY_RULE,
        decision_status=outcome.decision_status,
    )


def name_keyword_class(
    name: str | None,
    *,
    allow_transcription_factor: bool = False,
    allow_catalytic_labels: bool = True,
) -> tuple[str, str] | None:
    """Use standalone functional terms in the target name as local evidence."""
    matches = {
        label: hit.group().lower()
        for label, expression in _ASSIGNED_NAME_WORDS.items()
        if (hit := _functional_name_hit(name or "", expression)) is not None
    }
    if ION_CHANNEL in matches and all(
        label == ION_CHANNEL or label.startswith(_ENZYME_PREFIX) for label in matches
    ):
        return ION_CHANNEL, matches[ION_CHANNEL]
    if not matches and allow_transcription_factor and name:
        hit = _TRANSCRIPTION_FACTOR.search(name)
        if (
            hit
            and not _FUNCTIONAL_RELATION_PREFIX.search(name[: hit.start()])
            and not _TRANSCRIPTION_FACTOR_RELATED.search(name[hit.end() :])
        ):
            return TRANSCRIPTION_FACTOR_CLASS, hit.group().lower()
    if len(matches) != 1:
        return None
    label, term = next(iter(matches.items()))
    if not allow_catalytic_labels and label.startswith(_ENZYME_PREFIX):
        return None
    return label, term


def catalytic_inactivity(name: object) -> str | None:
    """Return a name qualifier that calls for review of catalytic evidence."""
    if not isinstance(name, str):
        return None
    text = name.strip()
    hit = _CATALYTIC_INACTIVE.search(text)
    if not hit or re.search(
        r"\b(?:not|formerly|no\s+longer)\s+$", text[: hit.start()], re.I
    ):
        return None
    return hit.group().lower()


def conflicting_catalytic_name(name: object, groups: object) -> str | None:
    """Keep a specific catalytic name as a review hint when bound EC disagrees."""
    if not isinstance(name, str) or not isinstance(groups, list) or not groups:
        return None
    hint = name_keyword_class(name)
    if hint is None or not hint[0].startswith(_ENZYME_PREFIX):
        return None
    labels = {f"{_ENZYME_PREFIX}{_EC_LABELS[group]}" for group in groups}
    return hint[1] if hint[0] not in labels else None


def activity_name_objection(
    business: Mapping[str, object], groups: object
) -> dict[str, str]:
    """Return a scoped objection to EC with the original qualifying name."""
    if not groups:
        return {}
    for key in ("pref_name", "ec_component_form"):
        name = business.get(key)
        if not isinstance(name, str):
            continue
        inactive = catalytic_inactivity(name)
        qualifier = inactive or conflicting_catalytic_name(name, groups)
        if qualifier:
            return {
                "qualified_name": name,
                "qualified_name_field": key,
                "name_qualification": qualifier,
                "reason": "declared_inactivity"
                if inactive
                else "catalytic_name_disagrees_with_ec",
            }
    return {}


def uses_activity_validation(data: Mapping[str, object]) -> bool:
    """Select validated catalytic evidence for the opt-in activity or EC axis."""
    return (
        data.get("target_ec_policy") == "validated_activity_v1"
        or data.get("target_catalytic_axis_version") == "1.0.0"
    )


def allows_catalytic_name_fallback(source_business_data: str | None) -> bool:
    """Read the pinned candidate policy from normalized runtime input."""
    if not source_business_data:
        return True
    try:
        data = json.loads(source_business_data)
    except ValueError:
        return True
    return not isinstance(data, dict) or not uses_activity_validation(data)


def _functional_name_hit(
    name: str, expression: re.Pattern[str]
) -> re.Match[str] | None:
    """Keep binding qualifiers before a term, but reject relations to that term."""
    return next(
        (
            hit
            for hit in expression.finditer(name)
            if not _FUNCTIONAL_RELATION_PREFIX.search(name[: hit.start()])
            and not _FUNCTIONAL_RELATION.search(name[hit.end() :])
        ),
        None,
    )


def select_ec_class(outcome: Resolution, categories: frozenset[int]) -> Resolution:
    """Map confirmed EC top levels to an effective class without Multitarget.

    Multiple distinct categories resolve to bare ``Enzyme``. The writers
    separately assign the working subclass from scoped EC evidence or reviewed
    form evidence. A single recognized level uses ``_EC_LABELS`` (including
    7 → Translocase). Empty or unrecognized categories leave the outcome unchanged.
    """
    if len(categories) > 1:
        return _select_local_class(outcome, "Enzyme", "ec_rule", EC_CLASS_RULE)
    if len(categories) != 1:
        return outcome
    group = next(iter(categories))
    label = _EC_LABELS.get(group)
    if label is None:
        return outcome
    return _select_local_class(
        outcome, f"{_ENZYME_PREFIX}{label}", "ec_rule", EC_CLASS_RULE
    )


def select_keyword_class(outcome: Resolution, label: str) -> Resolution:
    return _select_local_class(outcome, label, "keyword_rule", KEYWORD_CLASS_RULE)


def select_reviewed_class(outcome: Resolution, label: str) -> Resolution:
    return _select_local_class(outcome, label, "local_rule", REVIEWED_CLASS_RULE)


def _select_local_class(
    outcome: Resolution, label: str, source: str, rule: str
) -> Resolution:
    return _with_effective_class(
        outcome,
        label,
        source,
        rule,
        decision_status=(
            "resolved"
            if outcome.decision_status == "unresolved"
            else outcome.decision_status
        ),
    )


def _with_effective_class(
    outcome: Resolution, label: str, source: str, rule: str, *, decision_status: str
) -> Resolution:
    """Retain provider evidence and conflicts when selecting a local class."""
    return Resolution(
        effective_class=label,
        effective_source=source,
        effective_subclasses=(),
        decision_status=decision_status,
        rule_id=rule,
        conflict_codes=outcome.conflict_codes,
        run_incomplete=outcome.run_incomplete,
        iuphar_class=outcome.iuphar_class,
        iuphar_subclass=outcome.iuphar_subclass,
        local_class=outcome.local_class,
        local_subclasses=outcome.local_subclasses,
        iuphar_class_candidates=outcome.iuphar_class_candidates,
        local_candidates=outcome.local_candidates,
        evidence_ids=outcome.evidence_ids,
        raw_type=outcome.raw_type,
        matched_target_id=outcome.matched_target_id,
        candidate_target_ids=outcome.candidate_target_ids,
        component_results=outcome.component_results,
        partial_basis=outcome.partial_basis,
    )

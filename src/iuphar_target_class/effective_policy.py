"""Resolve channel conflicts and infer effective classes from EC categories."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping

from .models import EcNumber, ValidatedInput
from .policy import EC_SINGULAR
from .primary_component import project_primary_component
from .resolution import Resolution
from .reviewed_classes import LEGACY_NUCLEAR_CLASS, ReviewedClass, candidate_local_class

ION_CHANNEL = "Ion Channel"
EXCHANGER_CLASS = "Transporters.SLC superfamily of solute carriers"
TRANSCRIPTION_FACTOR_CLASS = LEGACY_NUCLEAR_CLASS
CHANNEL_PRIORITY_RULE = "ion_channel_over_enzyme"
EC_CLASS_RULE = "ec_effective_class"
KEYWORD_CLASS_RULE = "name_keyword_effective_class"
REVIEWED_CLASS_RULE = "reviewed_target_effective_class"

# Explicit kernel-only candidate. The production snapshot keeps its pinned rules.
CLASS_REVIEW_CANDIDATE_VERSION = "local-rules-2026.12.14-candidate"
EFFECTIVE_CLASS_REVIEW_RULES_VERSION = "local-rules-2026.12.15-rf004-candidate"
WORKING_SUBCLASS_REVIEW_RULES_VERSION = "local-rules-2026.12.15-rf005-candidate"
RF006_RELEASE_RULES_VERSION = "local-rules-2026.12.16-rf006"
L2A_CANDIDATE_RULES_VERSION = "local-rules-2026.12.17-l2a-candidate"
L2B_CANDIDATE_RULES_VERSION = "local-rules-2026.12.17-l2b-candidate"
L2C_CANDIDATE_RULES_VERSION = "local-rules-2026.12.18-l2c-candidate"
L2D_CANDIDATE_RULES_VERSION = "local-rules-2026.12.21-l2d-candidate"
WORKING_SUBCLASS_REVIEW_RULES_VERSIONS = frozenset(
    {
        WORKING_SUBCLASS_REVIEW_RULES_VERSION,
        RF006_RELEASE_RULES_VERSION,
        L2A_CANDIDATE_RULES_VERSION,
        L2B_CANDIDATE_RULES_VERSION,
        L2C_CANDIDATE_RULES_VERSION,
        L2D_CANDIDATE_RULES_VERSION,
    }
)
EFFECTIVE_CLASS_REVIEW_RULES_VERSIONS = WORKING_SUBCLASS_REVIEW_RULES_VERSIONS | {
    EFFECTIVE_CLASS_REVIEW_RULES_VERSION
}
CLASS_REVIEW_RULES_VERSIONS = EFFECTIVE_CLASS_REVIEW_RULES_VERSIONS | {
    CLASS_REVIEW_CANDIDATE_VERSION
}
_RECEPTOR_RELATION = re.compile(
    r"\breceptors?[\s\u2010-\u2014-]+(?:bound|binding|associated)\b", re.IGNORECASE
)
_RYANODINE = re.compile(r"\bryanodine[\s-]+receptors?\b", re.IGNORECASE)
_CHANNEL_FUNCTIONS = frozenset({"GO:0005219", "GO:0022848", "GO:0005230"})
# Public content digest from the pinned reviewed-inputs.json references.
_REVIEW_SOURCE = (
    "gold-class-decisions.csv@sha256:"
    "893461f1f25588f2f5b213413bce982283e0215db285fb2f33ca8607df8bba9a"  # pragma: allowlist secret
)
# Withdraw only these exact legacy assertions. A reference group is not a
# family-wide rule, nor does withdrawal establish a replacement class.
_ISOMERASE = "Enzyme.Isomerase"
_DEFERRED_DECISIONS = frozenset(
    ReviewedClass(
        target,
        taxon,
        accession,
        label,
        "manual_review",
        f"{_REVIEW_SOURCE}#{target}/{group}",
    )
    for target, taxon, accession, label, group in (
        ("CHEMBL1781866", "9031", "Q02440", _ISOMERASE, "manual_469"),
        ("CHEMBL2176819", "10116", "P37285", _ISOMERASE, "cluster"),
        ("CHEMBL3694", "10116", "P38650", _ISOMERASE, "manual_469"),
        ("CHEMBL4105888", "9606", "Q7Z406", _ISOMERASE, "manual_469"),
        ("CHEMBL4295640", "10116", "F1MAB8", _ISOMERASE, "cluster"),
        ("CHEMBL4295791", "9913", "P79114", _ISOMERASE, "cluster"),
        ("CHEMBL4295803", "10116", "Q05096", _ISOMERASE, "manual_469"),
        ("CHEMBL4295870", "10090", "Q6URW6", _ISOMERASE, "manual_469"),
        ("CHEMBL4295928", "10090", "Q99104", _ISOMERASE, "manual_469"),
        ("CHEMBL4295979", "9606", "Q9UKN7", _ISOMERASE, "cluster"),
        ("CHEMBL4295980", "9606", "Q9UKX2", _ISOMERASE, "manual_469"),
        ("CHEMBL4523160", "9606", "P02656", ION_CHANNEL, "cluster"),
        ("CHEMBL4523403", "9606", "Q8NI77", _ISOMERASE, "manual_469"),
        ("CHEMBL4549", "9606", "P04114", ION_CHANNEL, "cluster"),
        ("CHEMBL4680039", "9913", "Q9BE41", _ISOMERASE, "manual_469"),
        ("CHEMBL4680041", "9823", "Q9TV63", _ISOMERASE, "manual_469"),
        ("CHEMBL4879522", "10090", "Q9JMH9", _ISOMERASE, "cluster"),
        ("CHEMBL5291576", "10090", "Q91WD7", _ISOMERASE, "manual_469"),
        ("CHEMBL5724621", "9606", "B0I1T2", _ISOMERASE, "cluster"),
        ("CHEMBL5724913", "9606", "Q14204", _ISOMERASE, "manual_469"),
        ("CHEMBL5864", "9606", "P33176", _ISOMERASE, "cluster"),
        ("CHEMBL5870", "9606", "Q02224", _ISOMERASE, "manual_469"),
        ("CHEMBL5984", "9606", "P02647", ION_CHANNEL, "cluster"),
        ("CHEMBL6066183", "10090", "Q6RT24", _ISOMERASE, "manual_469"),
        ("CHEMBL6067031", "9606", "O43795", _ISOMERASE, "manual_469"),
        ("CHEMBL6067061", "9606", "O00160", _ISOMERASE, "cluster"),
    )
)

_NAME_KEYWORDS = {
    ION_CHANNEL: r"channels?|chanels?",
    "Receptor": r"receptors?",
    "Transporter": r"transporters?",
    "Enzyme.Transferase": r"kinases?|elongases?|transferases?",
    "Enzyme.Oxidoreductase": r"oxidases?|dehydrogenases?|reductases?|oxidoreductases?",
    "Enzyme.Hydrolase": r"hydrolases?|phosphatases?|proteases?|peptidases?|esterases?|nucleases?",
    "Enzyme.Lyase": r"lyases?",
    _ISOMERASE: r"isomerases?|racemases?|epimerases?",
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


def candidate_local_projection(local: str | None) -> dict[str, str]:
    """Return the V4 local name without changing the frozen kernel decision."""
    if local == TRANSCRIPTION_FACTOR_CLASS:
        return {"local_class": candidate_local_class(local)}
    return {}


def class_review_objection(
    row: ValidatedInput,
    selected: Resolution,
    reviewed: ReviewedClass | None,
    business: Mapping[str, object],
) -> tuple[str, str] | None:
    """Return a reason and a witness for a deferred local assertion."""
    if selected.rule_id not in {KEYWORD_CLASS_RULE, REVIEWED_CLASS_RULE}:
        return None
    if selected.effective_class == TRANSCRIPTION_FACTOR_CLASS:
        return "class_review_nuclear_receptor", "no direct nuclear receptor evidence"
    if selected.rule_id == REVIEWED_CLASS_RULE:
        if reviewed in _DEFERRED_DECISIONS:
            return "class_review_manual", "independent functional review pending"
        return None
    if selected.effective_class != "Receptor":
        return None
    if _RECEPTOR_RELATION.search(row.name or ""):
        return "class_review_receptor_relation", "relation to a receptor"
    if _RYANODINE.search(row.name or ""):
        return "class_review_channel", "ryanodine receptor"
    return _channel_function_objection(row, business)


def _channel_function_objection(
    row: ValidatedInput, business: Mapping[str, object]
) -> tuple[str, str] | None:
    """Use only molecular functions bound to the identified primary component."""
    component = project_primary_component(business, taxon=row.taxon).features
    if (
        component is not None
        and business.get("target_id") == row.raw_fields.get("target_chembl_id")
        and row.uniprot_accessions == (component.accession,)
    ):
        for term in component.go_terms:
            if term.aspect == "MF" and term.go_id in _CHANNEL_FUNCTIONS:
                return "class_review_channel", f"{component.component_id}:{term.go_id}"
    return None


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

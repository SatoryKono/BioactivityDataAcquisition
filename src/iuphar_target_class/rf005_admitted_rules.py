"""RF-005 admitted step 1/3/4/6 rules for biologically identifiable gaps.

Labels stay inside the frozen cascade vocabulary. A rule never invents a parent
and never assigns Uncharacterized proteins.
"""

from __future__ import annotations

from collections.abc import Iterable

from bioetl.domain.normalization.target_cascade_contract import CASCADE_PARENTS
from iuphar_target_class.cascade_catalog import Hit

# Exact molecular-function terms. Broad parent GO nodes are excluded.
# Bare "atp synthase" is excluded so A-type and V-type names cannot vote F-type.
_NAME_RULES: tuple[tuple[str, str, str], ...] = (
    ("abc transporter", "Transporter", "ABC"),
    ("atp-binding cassette", "Transporter", "ABC"),
    ("abc efflux", "Transporter", "ABC"),
    ("f-type atpase", "Transporter", "F-type ATPases"),
    ("f-atpase", "Transporter", "F-type ATPases"),
    ("atp synthase f", "Transporter", "F-type ATPases"),
)
_GO_RULES: tuple[tuple[str, str, str], ...] = (
    ("GO:0008559", "Transporter", "ABC"),
    ("GO:0046933", "Transporter", "F-type ATPases"),
)
# Family comments are matched as case-folded substrings, same as catalog step 4.
_FAMILY_RULES: tuple[tuple[str, str, str], ...] = (
    ("abc transporter", "Transporter", "ABC"),
    ("atp-binding cassette", "Transporter", "ABC"),
    ("f-type atpase", "Transporter", "F-type ATPases"),
    ("f-atpase", "Transporter", "F-type ATPases"),
)
# Pfam identifiers already use the catalog step-6 contract.
_DOMAIN_RULES: tuple[tuple[str, str, str], ...] = (
    ("PF01061", "Transporter", "ABC"),
    ("PF00006", "Transporter", "F-type ATPases"),
    ("PF02874", "Transporter", "F-type ATPases"),
)


def _hit(parent: str, label: str, step: int, basis: str) -> Hit | None:
    if CASCADE_PARENTS.get(label) != parent:
        return None
    return Hit(label, step, basis)


def rf005_name(parent: str, words: Iterable[str]) -> Hit | None:
    """Admit a standalone or composite name token for a known parent."""
    observed = tuple(word.casefold() for word in words if word)
    blocked = ("v-type", "v-atpase", "a-type atpase", "a-atpase")
    if any(token in word for word in observed for token in blocked):
        observed = tuple(
            word
            for word in observed
            if "atp synthase" not in word and "f-type" not in word
        )
    for term, expected_parent, label in _NAME_RULES:
        if parent == expected_parent and any(term in word for word in observed):
            hit = _hit(parent, label, 1, "name|" + term)
            if hit is not None:
                return hit
    return None


def rf005_function(parent: str, terms: Iterable[str]) -> Hit | None:
    """Admit an exact GO function term for a known parent."""
    observed = {term for term in terms if term}
    for term, expected_parent, label in _GO_RULES:
        if parent == expected_parent and term in observed:
            hit = _hit(parent, label, 3, term + "|rf005")
            if hit is not None:
                return hit
    return None


def rf005_family(parent: str, phrases: Iterable[str]) -> Hit | None:
    """Admit a UniProt similarity phrase for a known parent."""
    observed = tuple(phrase.casefold() for phrase in phrases if phrase)
    for term, expected_parent, label in _FAMILY_RULES:
        if parent == expected_parent and any(term in phrase for phrase in observed):
            hit = _hit(parent, label, 4, "family|" + term)
            if hit is not None:
                return hit
    return None


def rf005_domain(parent: str, domains: Iterable[str]) -> Hit | None:
    """Admit a Pfam identifier for a known parent."""
    observed = {domain for domain in domains if domain}
    for term, expected_parent, label in _DOMAIN_RULES:
        if parent == expected_parent and term in observed:
            hit = _hit(parent, label, 6, term)
            if hit is not None:
                return hit
    return None

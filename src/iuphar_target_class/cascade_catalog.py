"""Frozen donor, EC and GO indices for the Target 4.0 qualification."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from types import MappingProxyType
from typing import Any, NamedTuple

from bioetl.domain.normalization.target_candidate_policy import CandidatePolicy
from bioetl.domain.normalization.target_cascade_contract import (
    CASCADE_CATALOG_SHA256,
    CASCADE_MODES,
    CASCADE_PARENTS,
)

type Row = Mapping[str, object]
type Pairs = tuple[tuple[str, str], ...]
type Donors = Mapping[str, Pairs]
CATALOG_SHA256 = CASCADE_CATALOG_SHA256


class Hit(NamedTuple):
    """One compatible, reproducible piece of candidate evidence."""

    label: str
    step: int
    basis: str


def _vocabulary(policy: CandidatePolicy) -> Mapping[str, str]:
    if dict(policy.modes) != dict(CASCADE_MODES):
        raise ValueError("Frozen parent mode is outside the cascade vocabulary")
    return CASCADE_PARENTS


def _index(
    raw: Mapping[str, list[object]], slot: int, parents: Mapping[str, str]
) -> Donors:
    donors: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for key, values in raw.items():
        label = str(values[1])
        if parents.get(label) != values[0]:
            continue
        terms = values[slot]
        if isinstance(terms, list):
            for word in terms:
                donors[str(word)].append((key, label))
    return MappingProxyType({k: tuple(v) for k, v in donors.items()})


@dataclass(frozen=True, slots=True)
class Catalog:
    """Construct once from the admission and explicit LF-normalized release bytes."""

    parents: Mapping[str, str]
    names: Donors
    genes: Donors
    go: Mapping[str, tuple[str, ...]]
    rules: Mapping[str, Pairs]
    ec: Mapping[str, str]

    def nonliteral_relationship(
        self,
        parent: str,
        working: str,
        labels: Sequence[str],
        *,
        ec_status: str,
    ) -> str:
        """Classify a nonliteral pair without granting scientific approval.

        A broad label can admit a compatible refinement candidate. Two distinct
        specific labels require separate evidence, even with the same parent.
        """
        if working == "Multifunctional" and ec_status == "multiple_groups":
            return "ADR066_ACTIVITY_ONLY"
        if not labels or any(self.parents.get(label) != parent for label in labels):
            return "PARENT_OR_UNADMITTED_LABEL_CONFLICT"
        if (parent, working) in (
            ("Enzyme", "Enzymes"),
            ("Other Protein Target", "Other protein targets"),
        ):
            return "BROAD_TO_SPECIFIC_CANDIDATE"
        return "DIFFERENT_SPECIFIC_LABEL_HOLD"

    def canonical_pair_disposition(
        self,
        parent: str | None,
        working: str | None,
        labels: Sequence[str],
    ) -> str:
        """Classify a parent/array/scalar triple without scientific admission."""
        if parent is None:
            return (
                "UNKNOWN_CLASS_NONEMPTY_SUBCLASS" if working or labels else "NULL_HOLD"
            )
        if any(self.parents.get(label) != parent for label in labels):
            return "PARENT_OR_UNADMITTED_LABEL_CONFLICT"
        if working is None:
            return "MISSING_SCALAR" if labels else "NULL_HOLD"
        if self.parents.get(working) != parent:
            return "PARENT_OR_UNADMITTED_LABEL_CONFLICT"
        if labels and working not in labels:
            return "DIFFERENT_SPECIFIC_LABEL_HOLD"
        if labels and labels != [working]:
            return "ARRAY_SCALAR_MISMATCH"
        return "COMPATIBLE_PAIR"

    @classmethod
    def load(cls, raw: bytes, policy: CandidatePolicy) -> Catalog:
        data = raw.replace(b"\r\n", b"\n")
        if sha256(data).hexdigest() != CATALOG_SHA256:
            raise ValueError("Unexpected Target cascade catalog")
        sections: dict[str, dict[str, Any]] = defaultdict(dict)
        for line in data.splitlines():
            section, key, value = json.loads(line)
            sections[section][key] = value
        parents = _vocabulary(policy)
        donors = sections["donors"]
        terms = {}
        for term, (title, roots) in sections["go"].items():
            terms[term] = tuple(roots)
            if title:
                terms[title] = tuple(roots)
        rules = {k: tuple((a, b) for a, b in v) for k, v in sections["rules"].items()}
        return cls(
            parents,
            _index(donors, 2, parents),
            _index(donors, 3, parents),
            MappingProxyType(terms),
            MappingProxyType(rules),
            MappingProxyType(sections["ec"]),
        )

    def transfer(
        self, key: str, parent: str, words: Iterable[str], step: int
    ) -> Hit | None:
        """One vote per other donor after parent filtering."""
        index = self.names if step == 1 else self.genes
        records = {
            (donor, label, word)
            for word in words
            for donor, label in index.get(word, ())
            if donor != key and self.parents[label] == parent
        }
        if not records:
            return None
        counts = Counter(label for _, label in {(k, v) for k, v, _ in records})
        winner = min(counts, key=lambda item: (-counts[item], item))
        word, donor = min((w, k) for k, label, w in records if label == winner)
        return Hit(winner, step, donor + "|" + word)

    def enzyme(self, numbers: Iterable[str]) -> Hit | None:
        codes = sorted(
            {
                v
                for v in numbers
                if re.fullmatch(r"[1-7](?:\.(?:\d+|n\d+|-)){3}", v, flags=re.ASCII)
            }
        )
        if not codes:
            return None
        label = self.ec[codes[0][0]]
        if len({v[0] for v in codes}) > 1:
            label = "Multifunctional"
        elif any(v.startswith("2.7.") for v in codes):
            label = "Kinase"
        return Hit(label, 2, "|".join(codes))

    def function(self, parent: str, terms: Iterable[str]) -> Hit | None:
        terms = sorted(set(terms))
        functions = {term: self.go.get(term, ()) for term in terms}
        regulator = any("GO:0016247" in roots for roots in functions.values())
        matches: dict[str, str] = {}
        for root, label in self.rules["go"]:
            if self.parents.get(label) != parent or (
                regulator and root == "GO:0022832"
            ):
                continue
            for term, roots in functions.items():
                if root in roots and term not in {"GO:0003723", "rna binding"}:
                    matches.setdefault(label, term + "|" + root)
        if not matches:
            return None
        if parent == "Enzyme" and len(matches) > 1:
            return Hit("Multifunctional", 3, ";".join(matches.values()))
        first = next(iter(matches))
        return Hit(first, 3, matches[first])

"""Pure, exact-form parent-fragment classification; never edits a structure."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class FragmentCategory(StrEnum):
    """Disjoint dictionary categories, including explicitly unreviewed seeds."""

    WATER = "water"
    SOLVENTS = "solvents"
    PHARMACEUTICAL_SALTS = "pharmaceutical_salts"
    RETAINED_COUNTERIONS = "retained_counterions"
    UNREVIEWED_SALTS = "unreviewed_salts"


class FragmentRole(StrEnum):
    """Candidate roles, not evidence of the role in an individual record."""

    WATER = "water_candidate"
    SOLVENT = "solvent_candidate"
    COUNTERION = "counterion_candidate"
    PROTECTED = "protected_fragment"
    UNREVIEWED = "unreviewed_fragment"


class RemovalPolicy(StrEnum):
    """Document future eligibility without granting removal authority."""

    RETAIN = "retain"
    REQUIRES_ROLE_PROOF = "requires_role_proof"


@dataclass(frozen=True, slots=True)
class FragmentSource:
    """Identifiable versioned source and exact evidence locator."""

    url: str
    revision: str
    locator: str


@dataclass(frozen=True, slots=True)
class FragmentForm:
    """An explicitly allowed literal representation and its formal charge."""

    smiles: str
    formal_charge: int
    basis: str


@dataclass(frozen=True, slots=True)
class FragmentEntry:
    """Versioned candidate with an auditable, non-executable removal basis."""

    entry_id: str
    name: str
    version: str
    category: FragmentCategory
    role: FragmentRole
    forms: tuple[FragmentForm, ...]
    provenance: tuple[FragmentSource, ...]
    removal_policy: RemovalPolicy
    removal_conditions: tuple[str, ...]
    rationale: str
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FragmentClassification:
    """Always preserves the supplied fragment, including unknown forms."""

    input_smiles: str
    entry: FragmentEntry | None
    dictionary_version: str
    dictionary_sha256: str

    @property
    def action(self) -> str:
        """Classification alone can only retain."""
        return "retain"

    @property
    def warnings(self) -> tuple[str, ...]:
        """Expose policy warnings without suppressing unknown fragments."""
        return self.entry.warnings if self.entry else ("UNKNOWN_FRAGMENT_RETAINED",)


@dataclass(frozen=True, slots=True)
class ParentFragmentCatalog:
    """Immutable whitelist; ambiguity fails closed rather than using priority."""

    version: str
    sha256: str
    entries: tuple[FragmentEntry, ...]

    def __post_init__(self) -> None:
        _validate_identities(self.entries, self.version)
        _validate_unique_forms(self.entries)

    def classify(self, smiles: str) -> FragmentClassification:
        """Resolve only whole literal forms; no splitting, rewriting or expansion."""
        entry = next(
            (
                entry
                for entry in self.entries
                if any(form.smiles == smiles for form in entry.forms)
            ),
            None,
        )
        return FragmentClassification(smiles, entry, self.version, self.sha256)


def _validate_identities(entries: tuple[FragmentEntry, ...], version: str) -> None:
    ids: set[str] = set()
    for entry in entries:
        if entry.version != version or entry.entry_id in ids:
            raise ValueError("Conflicting entry identity or dictionary version")
        ids.add(entry.entry_id)


def _validate_unique_forms(entries: tuple[FragmentEntry, ...]) -> None:
    forms = tuple(form.smiles for entry in entries for form in entry.forms)
    if len(forms) != len(set(forms)):
        raise ValueError("Conflicting categories or duplicate allowed form")

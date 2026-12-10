"""Pure, exact-form parent-fragment classification; never edits a structure."""

from __future__ import annotations

from dataclasses import dataclass

from bioetl.domain.types.parent_fragments import (
    FragmentCategory,
    FragmentEntry,
    FragmentForm,
    FragmentRole,
    FragmentSource,
    RemovalPolicy,
)

__all__ = [
    "FragmentCategory",
    "FragmentClassification",
    "FragmentEntry",
    "FragmentForm",
    "FragmentRole",
    "FragmentSource",
    "ParentFragmentCatalog",
    "RemovalPolicy",
]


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

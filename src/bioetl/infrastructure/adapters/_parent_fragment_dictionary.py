"""Whitelist matching for parent-fragment resolution.

The module indexes the pinned whitelist by canonical structure and by formal
charge. A component matches an entry only when both agree; a charge variant of
a known form stays unknown, and a form the toolkit cannot read stays a
documented defect instead of a silent match.
"""

from __future__ import annotations

from dataclasses import dataclass

from bioetl.domain.normalization.parent_fragments import ParentFragmentCatalog
from bioetl.domain.types.parent_fragments import FragmentEntry
from bioetl.infrastructure.adapters._parent_fragment_support import (
    FragmentToolkit,
    canonical_smiles,
    formal_charge,
)

__all__ = ["DictionaryIndex", "build_dictionary_index", "effective_charge"]


@dataclass(frozen=True, slots=True)
class DictionaryIndex:
    """The pinned whitelist indexed by canonical structure and charge."""

    exact: dict[tuple[str, int], FragmentEntry | None]
    structural: dict[str, FragmentEntry | None]
    unparsable: tuple[str, ...] = ()

    def match(self, smiles: str, charge: int) -> tuple[FragmentEntry | None, bool]:
        """Match one component against the indexed whitelist.

        Args:
            smiles: Canonical SMILES of the component.
            charge: Formal charge of the component.
        Returns:
            The matched entry and whether the exact allowed form was found.
        """
        key = (smiles, charge)
        if key in self.exact:
            return self.exact[key], self.exact[key] is not None
        return self.structural.get(smiles), False


def build_dictionary_index(
    kit: FragmentToolkit, catalog: ParentFragmentCatalog
) -> DictionaryIndex:
    """Index every allowed form of the pinned whitelist.

    Args:
        kit: The imported chemistry toolkit.
        catalog: The pinned whitelist with its digest already verified.
    Returns:
        The indexed whitelist with the forms the toolkit could not read.
    """
    exact: dict[tuple[str, int], FragmentEntry | None] = {}
    structural: dict[str, FragmentEntry | None] = {}
    unparsable: list[str] = []
    for entry in catalog.entries:
        for form in entry.forms:
            parsed = _parse_form(kit, form.smiles)
            if parsed is None:
                unparsable.append(f"{entry.entry_id}:{form.smiles}")
                continue
            smiles, charge = parsed
            exact[(smiles, charge)] = _merge_entry(exact.get((smiles, charge)), entry)
            structural[smiles] = _merge_entry(structural.get(smiles), entry)
    return DictionaryIndex(
        exact=exact, structural=structural, unparsable=tuple(sorted(unparsable))
    )


def effective_charge(entry: FragmentEntry | None, charge: int) -> int:
    """Return the ionic charge a counterion carries inside a salt.

    A counterion written without its charge still carries the ionic charge of
    the entry, so a neutral-written chloride balances a protonated base.
    """
    if entry is None or charge != 0:
        return charge
    charged = {form.formal_charge for form in entry.forms if form.formal_charge != 0}
    if len(charged) == 1:
        return charged.pop()
    return 0


def _merge_entry(
    current: FragmentEntry | None, entry: FragmentEntry
) -> FragmentEntry | None:
    """Keep one entry per structure and mark a conflict as unknown."""
    if current is None:
        return entry
    if current.entry_id == entry.entry_id:
        return current
    return None


def _parse_form(kit: FragmentToolkit, smiles: str) -> tuple[str, int] | None:
    """Return the canonical structure and charge of one dictionary form."""
    molecule = kit.chem.MolFromSmiles(smiles)
    if molecule is None:
        return None
    return canonical_smiles(kit, molecule), formal_charge(molecule)

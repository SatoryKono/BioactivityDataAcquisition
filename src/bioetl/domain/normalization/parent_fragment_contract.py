"""Pure contracts for parent-fragment resolution.

The contract is toolkit-free and free of I/O. It records how the fragments of
one source structure were resolved, never how the fragments were perceived. A
fragment leaves the structure only with a recorded chemical reason; every
other fragment is retained, counted and reported with its multiplicity.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from bioetl.domain.types import JsonDict
from bioetl.domain.types.parent_fragments import (
    FragmentCategory,
    FragmentRole,
    RemovalPolicy,
)

PARENT_FRAGMENT_POLICY_VERSION = "1.0.0"


class ParentFragmentStatus(StrEnum):
    """Outcome of one fragment-resolution request."""

    RESOLVED = "resolved"
    UNCHANGED = "unchanged"
    MIXTURE_PRESERVED = "mixture_preserved"
    AMBIGUOUS_RETAINED = "ambiguous_retained"
    INVALID_SMILES = "invalid_smiles"
    MISSING_STRUCTURE = "missing_structure"
    TOOLKIT_UNAVAILABLE = "toolkit_unavailable"


class FragmentDisposition(StrEnum):
    """The documented fate of one resolved fragment."""

    RETAINED_API = "retained_api"
    RETAINED_CANDIDATE = "retained_candidate"
    RETAINED_SPECTATOR = "retained_spectator"
    REMOVED_WATER = "removed_water"
    REMOVED_SOLVENT = "removed_solvent"
    REMOVED_COUNTERION = "removed_counterion"


# Dispositions that describe a fragment that left the source structure.
REMOVED_DISPOSITIONS: frozenset[FragmentDisposition] = frozenset(
    {
        FragmentDisposition.REMOVED_WATER,
        FragmentDisposition.REMOVED_SOLVENT,
        FragmentDisposition.REMOVED_COUNTERION,
    }
)

# Statuses that publish a single parent structure. Every other status keeps
# the parent null, because an ambiguous mixture never replaces the input.
PARENT_PUBLISHING_STATUSES: frozenset[ParentFragmentStatus] = frozenset(
    {
        ParentFragmentStatus.RESOLVED,
        ParentFragmentStatus.UNCHANGED,
    }
)


@dataclass(frozen=True, slots=True, kw_only=True)
class FragmentEvidence:
    """Chemical evidence about one component, independent of any toolkit.

    The evidence is everything the decision logic needs: the identity of the
    component, its formal charge, the dictionary entry that matched it and the
    ionizable centers the perception layer found. A toolkit object never
    reaches the decision.
    """

    smiles: str
    formal_charge: int
    entry_id: str | None = None
    entry_name: str | None = None
    role: FragmentRole | None = None
    category: FragmentCategory | None = None
    removal_policy: RemovalPolicy | None = None
    effective_charge: int = 0
    cation_sites: int = 0
    anion_sites: int = 0
    carbon_atoms: int = 0
    form_verified: bool = True
    dictionary_warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Reject evidence that cannot describe a chemical fragment."""
        self._validate_identity()
        self._validate_counts()
        self._validate_warnings()

    def _validate_identity(self) -> None:
        """Validate the structure identity and the two charges."""
        if not isinstance(self.smiles, str) or not self.smiles.strip():
            raise ValueError("Fragment evidence requires a nonempty SMILES")
        if type(self.formal_charge) is not int:
            raise TypeError("formal_charge must be an integer")
        if type(self.effective_charge) is not int:
            raise TypeError("effective_charge must be an integer")

    def _validate_counts(self) -> None:
        """Validate the counted ionizable centers and the carbon count."""
        counts = (
            (self.carbon_atoms, "carbon_atoms"),
            (self.cation_sites, "cation_sites"),
            (self.anion_sites, "anion_sites"),
        )
        for value, label in counts:
            if type(value) is not int or value < 0:
                raise ValueError(f"{label} must be a non-negative count")

    def _validate_warnings(self) -> None:
        """Validate the dictionary warnings."""
        if not isinstance(self.dictionary_warnings, tuple):
            raise TypeError("dictionary_warnings must be a tuple of strings")


@dataclass(frozen=True, slots=True, kw_only=True)
class ParentFragment:
    """One resolved fragment with its disposition, reason and multiplicity."""

    smiles: str
    formal_charge: int
    disposition: FragmentDisposition
    multiplicity: int = 1
    name: str | None = None
    role: FragmentRole | None = None
    reason: str = ""
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Reject a fragment report that contradicts itself."""
        self._validate_identity()
        self._validate_disposition()
        self._validate_multiplicity()
        self._validate_warnings()

    def _validate_identity(self) -> None:
        """Validate the structure identity and its charge."""
        if not isinstance(self.smiles, str) or not self.smiles.strip():
            raise ValueError("A resolved fragment requires a nonempty SMILES")
        if type(self.formal_charge) is not int:
            raise TypeError("formal_charge must be an integer")

    def _validate_disposition(self) -> None:
        """Validate the documented fate of the fragment."""
        if not isinstance(self.disposition, FragmentDisposition):
            raise TypeError("disposition must be a FragmentDisposition")

    def _validate_multiplicity(self) -> None:
        """Validate the counted occurrences of the fragment."""
        if type(self.multiplicity) is not int or self.multiplicity < 1:
            raise ValueError("multiplicity must be a positive integer")

    def _validate_warnings(self) -> None:
        """Validate the carried warnings."""
        if not isinstance(self.warnings, tuple):
            raise TypeError("warnings must be a tuple of strings")

    @property
    def is_removed(self) -> bool:
        """Return whether the fragment left the source structure."""
        return self.disposition in REMOVED_DISPOSITIONS

    def to_payload(self) -> JsonDict:
        """Serialize the fragment with its multiplicity and reason."""
        return {
            "disposition": self.disposition.value,
            "formal_charge": self.formal_charge,
            "multiplicity": self.multiplicity,
            "name": self.name,
            "reason": self.reason,
            "role": self.role.value if self.role is not None else None,
            "smiles": self.smiles,
            "warnings": list(self.warnings),
        }


__all__ = [
    "PARENT_FRAGMENT_POLICY_VERSION",
    "PARENT_PUBLISHING_STATUSES",
    "REMOVED_DISPOSITIONS",
    "FragmentDisposition",
    "FragmentEvidence",
    "ParentFragment",
    "ParentFragmentStatus",
]

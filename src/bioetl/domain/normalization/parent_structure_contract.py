"""Pure contracts for parent-structure extraction.

The contract is RDKit-free and free of I/O. It records what a parent
extraction decided, never how the decision was made, and it never hides an
unverified fragment behind a single published structure.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from bioetl.domain.types import JsonDict

PARENT_STRUCTURE_POLICY_VERSION = "1.0.0"


class ParentStructureStatus(StrEnum):
    """Outcome of a parent-structure request."""

    UNCHANGED = "unchanged"
    CLEANED = "cleaned"
    MIXTURE_PRESERVED = "mixture_preserved"
    NON_PHARMACEUTICAL_COUNTERION = "non_pharmaceutical_counterion"
    INVALID_SMILES = "invalid_smiles"
    MISSING_STRUCTURE = "missing_structure"
    TOOLKIT_UNAVAILABLE = "toolkit_unavailable"
    INVALID_IDENTIFIER = "invalid_identifier"


# Documented primary-status priority. One request reports exactly one primary
# status; every other applicable signal is preserved as a warning. A mixture
# outranks a non-pharmaceutical counterion because a mixture keeps the whole
# input ambiguous, while a counterion leaves one unambiguous API component.
STATUS_PRIORITY: tuple[ParentStructureStatus, ...] = (
    ParentStructureStatus.INVALID_SMILES,
    ParentStructureStatus.MISSING_STRUCTURE,
    ParentStructureStatus.TOOLKIT_UNAVAILABLE,
    ParentStructureStatus.INVALID_IDENTIFIER,
    ParentStructureStatus.MIXTURE_PRESERVED,
    ParentStructureStatus.NON_PHARMACEUTICAL_COUNTERION,
    ParentStructureStatus.CLEANED,
    ParentStructureStatus.UNCHANGED,
)

PARENT_STRUCTURE_STATUSES: tuple[ParentStructureStatus, ...] = STATUS_PRIORITY

# Statuses that keep one unambiguous API component and may publish parent
# identifiers. Every other status keeps the parent identifiers null so that a
# simplified structure never replaces an unverified input.
PARENT_PUBLISHING_STATUSES: frozenset[ParentStructureStatus] = frozenset(
    {
        ParentStructureStatus.UNCHANGED,
        ParentStructureStatus.CLEANED,
        ParentStructureStatus.NON_PHARMACEUTICAL_COUNTERION,
    }
)


def primary_status(*signals: ParentStructureStatus) -> ParentStructureStatus:
    """Return the documented primary status for the applicable signals.

    Args:
        signals: Status signals observed for one request.
    Returns:
        The signal that wins under the documented priority.
    """
    if not signals:
        raise ValueError("A parent request requires at least one status signal")
    known = [signal for signal in signals if signal in STATUS_PRIORITY]
    if not known:
        raise ValueError("Unknown parent-structure status signal")
    return min(known, key=STATUS_PRIORITY.index)


@dataclass(frozen=True, slots=True, kw_only=True)
class RemovedFragment:
    """A fragment that a confirmed parent extraction removed."""

    name: str
    multiplicity: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("A removed fragment requires a name")
        if type(self.multiplicity) is not int or self.multiplicity < 1:
            raise ValueError(
                "A removed fragment multiplicity must be a positive integer"
            )

    def to_payload(self) -> JsonDict:
        """Serialize the removal with its multiplicity."""
        return {"name": self.name, "multiplicity": self.multiplicity}


@dataclass(frozen=True, slots=True, kw_only=True)
class ParentStructureResult:
    """The decision of a parent-structure request.

    A null identifier means "not determined". A count of zero means
    "determined, nothing removed". The two are never interchangeable.
    """

    status: ParentStructureStatus
    policy_version: str
    parent_isomeric_smiles: str | None = None
    parent_canonical_smiles: str | None = None
    parent_inchi: str | None = None
    parent_inchi_key: str | None = None
    removed_counterions: tuple[RemovedFragment, ...] = ()
    removed_solvents: tuple[RemovedFragment, ...] = ()
    removed_water_count: int | None = None
    was_neutralized: bool | None = None
    warnings: tuple[str, ...] = ()
    toolkit_available: bool = True
    dictionary_version: str | None = None
    audit_source: str | None = None

    def __post_init__(self) -> None:
        """Reject a decision whose fields contradict each other."""
        self._validate_core_fields()
        self._validate_warnings()
        self._validate_removed_fragments()
        self._validate_optional_fields()
        self._validate_metadata_versions()
        self._validate_parent_identifiers()
        self._validate_status_invariants()

    def _validate_core_fields(self) -> None:
        """Validate the status and the policy version."""
        if not isinstance(self.status, ParentStructureStatus):
            raise TypeError("status must be a ParentStructureStatus")
        if not isinstance(self.policy_version, str) or not self.policy_version.strip():
            raise ValueError("policy_version is required")

    def _validate_warnings(self) -> None:
        """Validate that warnings are a tuple of strings."""
        if not isinstance(self.warnings, tuple):
            raise TypeError("warnings must be a tuple of strings")
        for warning in self.warnings:
            if not isinstance(warning, str):
                raise TypeError("warnings must be a tuple of strings")

    def _validate_removed_fragments(self) -> None:
        """Validate the removed counterion and solvent collections."""
        for fragments, label in (
            (self.removed_counterions, "removed_counterions"),
            (self.removed_solvents, "removed_solvents"),
        ):
            if not isinstance(fragments, tuple):
                raise TypeError(f"{label} must be a tuple of RemovedFragment")
            for fragment in fragments:
                if not isinstance(fragment, RemovedFragment):
                    raise TypeError(f"{label} must be a tuple of RemovedFragment")

    def _validate_optional_fields(self) -> None:
        """Validate the optional count, the neutralization flag, and the toolkit flag."""
        self._validate_removed_water_count()
        self._validate_neutralization_flag()
        self._validate_toolkit_flag()

    def _validate_removed_water_count(self) -> None:
        """Validate the removed water count when it is reported."""
        count = self.removed_water_count
        if count is not None and (type(count) is not int or count < 0):
            raise ValueError("removed_water_count must be null or a non-negative count")

    def _validate_neutralization_flag(self) -> None:
        """Validate the neutralization flag when it is reported."""
        if self.was_neutralized is not None and not isinstance(
            self.was_neutralized, bool
        ):
            raise TypeError("was_neutralized must be null or a boolean")

    def _validate_toolkit_flag(self) -> None:
        """Validate the toolkit availability flag."""
        if not isinstance(self.toolkit_available, bool):
            raise TypeError("toolkit_available must be a boolean")

    def _validate_metadata_versions(self) -> None:
        """Validate the optional dictionary version and audit source."""
        for version, label in (
            (self.dictionary_version, "dictionary_version"),
            (self.audit_source, "audit_source"),
        ):
            if version is not None and (
                not isinstance(version, str) or not version.strip()
            ):
                raise ValueError(f"{label} must be null or a nonempty string")

    def _parent_identifiers(self) -> tuple[str | None, ...]:
        """Return the published parent identifiers in a stable order."""
        return (
            self.parent_isomeric_smiles,
            self.parent_canonical_smiles,
            self.parent_inchi,
            self.parent_inchi_key,
        )

    def _validate_parent_identifiers(self) -> None:
        """Validate that every parent identifier is null or a string."""
        for identifier in self._parent_identifiers():
            if identifier is not None and not isinstance(identifier, str):
                raise TypeError("Parent identifiers must be null or strings")

    def _validate_status_invariants(self) -> None:
        """Reject a decision whose status contradicts its own content."""
        published = self._published_identifier_present()
        self._validate_publishing_status(published)
        self._validate_mixture_status()
        self._validate_toolkit_status(published)

    def _published_identifier_present(self) -> bool:
        """Return whether the decision publishes at least one parent identifier."""
        return any(identifier is not None for identifier in self._parent_identifiers())

    def _validate_publishing_status(self, published: bool) -> None:
        """Reject a status that keeps the input ambiguous but publishes a parent."""
        if self.status not in PARENT_PUBLISHING_STATUSES and published:
            raise ValueError(
                "A status that keeps the input ambiguous must not publish a parent"
            )

    def _validate_mixture_status(self) -> None:
        """Reject a preserved mixture that reports a removed fragment."""
        if self.status is not ParentStructureStatus.MIXTURE_PRESERVED:
            return
        if self._mixture_reports_removal():
            raise ValueError("A preserved mixture removes nothing")

    def _mixture_reports_removal(self) -> bool:
        """Return whether the decision reports any removed fragment."""
        return bool(
            self.removed_counterions
            or self.removed_solvents
            or self.removed_water_count
        )

    def _validate_toolkit_status(self, published: bool) -> None:
        """Reject a decision that contradicts the toolkit availability."""
        if not self.toolkit_available:
            self._reject_unavailable_toolkit_decision(published)
        elif self.status is ParentStructureStatus.TOOLKIT_UNAVAILABLE:
            raise ValueError(
                "The toolkit_unavailable status requires toolkit_available=False"
            )

    def _reject_unavailable_toolkit_decision(self, published: bool) -> None:
        """Reject a decision that was made without an available toolkit."""
        if self.status is not ParentStructureStatus.TOOLKIT_UNAVAILABLE:
            raise ValueError("An unavailable toolkit cannot publish a parent structure")
        if published:
            raise ValueError("An unavailable toolkit cannot publish a parent structure")

    def to_payload(self) -> JsonDict:
        """Serialize the decision with stable keys, warnings, and nulls."""
        return {
            "parent_canonical_smiles": self.parent_canonical_smiles,
            "parent_inchi": self.parent_inchi,
            "parent_inchi_key": self.parent_inchi_key,
            "parent_isomeric_smiles": self.parent_isomeric_smiles,
            "removed_counterions": [
                fragment.to_payload() for fragment in self.removed_counterions
            ],
            "removed_solvents": [
                fragment.to_payload() for fragment in self.removed_solvents
            ],
            "removed_water_count": self.removed_water_count,
            "was_neutralized": self.was_neutralized,
            "status": self.status.value,
            "warnings": list(self.warnings),
            "policy_version": self.policy_version,
            "toolkit_available": self.toolkit_available,
            "dictionary_version": self.dictionary_version,
            "audit_source": self.audit_source,
        }


PARENT_STRUCTURE_COLUMNS: tuple[str, ...] = (
    "parent_isomeric_smiles",
    "parent_canonical_smiles",
    "parent_inchi",
    "parent_inchi_key",
    "parent_status",
    "parent_policy_version",
    "parent_dictionary_version",
    "parent_audit_source",
    "parent_was_neutralized",
    "parent_removed_counterions",
    "parent_removed_solvents",
    "parent_removed_water_count",
    "parent_input_source",
    "parent_warnings",
)

# Parent columns never participate in content hashes or entity identity until a
# separate signed decision promotes the parent key. They stay additive and
# nullable so earlier readers and the Delta compat layer keep working.
PARENT_STRUCTURE_COUNT_COLUMNS: tuple[str, ...] = ("parent_removed_water_count",)

PARENT_STRUCTURE_METADATA_COLUMNS: tuple[str, ...] = (
    "parent_status",
    "parent_policy_version",
    "parent_dictionary_version",
    "parent_audit_source",
    "parent_was_neutralized",
    "parent_input_source",
    "parent_warnings",
)


__all__ = [
    "PARENT_PUBLISHING_STATUSES",
    "PARENT_STRUCTURE_COLUMNS",
    "PARENT_STRUCTURE_COUNT_COLUMNS",
    "PARENT_STRUCTURE_METADATA_COLUMNS",
    "PARENT_STRUCTURE_POLICY_VERSION",
    "PARENT_STRUCTURE_STATUSES",
    "STATUS_PRIORITY",
    "ParentStructureResult",
    "ParentStructureStatus",
    "RemovedFragment",
    "primary_status",
]

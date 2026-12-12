"""The immutable decision of one parent-fragment resolution request.

The result is the audit surface of the stage: it keeps the final fragments,
the reason of every removal, the exact multiplicity of every counted
fragment and the balance between the input and the reported components.
"""

from __future__ import annotations

from dataclasses import dataclass

from bioetl.domain.normalization.parent_fragment_contract import (
    PARENT_PUBLISHING_STATUSES,
    FragmentDisposition,
    ParentFragment,
    ParentFragmentStatus,
)
from bioetl.domain.types import JsonDict


@dataclass(frozen=True, slots=True, kw_only=True)
class ParentFragmentResult:
    """The decision of one fragment-resolution request.

    The fragment balance is exact: the removed multiplicities plus the
    retained multiplicities equal the number of input components. A null
    parent means "not determined"; it never means "nothing is left".
    """

    status: ParentFragmentStatus
    policy_version: str
    source_smiles: str
    input_component_count: int
    fragments: tuple[ParentFragment, ...] = ()
    parent_smiles: str | None = None
    warnings: tuple[str, ...] = ()
    toolkit_available: bool = True
    dictionary_version: str | None = None

    def __post_init__(self) -> None:
        """Reject a decision whose fields contradict each other."""
        self._validate_core_fields()
        self._validate_fragments()
        self._validate_balance()
        self._validate_parent()
        self._validate_toolkit_status()

    def _validate_core_fields(self) -> None:
        """Validate the status, the policy version and the source SMILES."""
        self._validate_status()
        self._validate_policy_version()
        self._validate_source()
        self._validate_component_count()
        self._validate_warnings()

    def _validate_status(self) -> None:
        """Validate the resolution status."""
        if not isinstance(self.status, ParentFragmentStatus):
            raise TypeError("status must be a ParentFragmentStatus")

    def _validate_policy_version(self) -> None:
        """Validate the applied policy version."""
        if not isinstance(self.policy_version, str) or not self.policy_version.strip():
            raise ValueError("policy_version is required")

    def _validate_source(self) -> None:
        """Validate the verbatim source structure."""
        if not isinstance(self.source_smiles, str):
            raise TypeError("source_smiles must be a string")

    def _validate_component_count(self) -> None:
        """Validate the number of input components."""
        if (
            type(self.input_component_count) is not int
            or self.input_component_count < 0
        ):
            raise ValueError("input_component_count must be a non-negative count")

    def _validate_warnings(self) -> None:
        """Validate the collected warnings."""
        if not isinstance(self.warnings, tuple):
            raise TypeError("warnings must be a tuple of strings")

    def _validate_fragments(self) -> None:
        """Validate the resolved fragment collection."""
        if not isinstance(self.fragments, tuple):
            raise TypeError("fragments must be a tuple of ParentFragment")
        for fragment in self.fragments:
            if not isinstance(fragment, ParentFragment):
                raise TypeError("fragments must be a tuple of ParentFragment")

    def _validate_balance(self) -> None:
        """Reject a decision whose fragment balance does not add up."""
        if self.removed_count + self.retained_count != self.input_component_count:
            raise ValueError("Fragment balance does not match the input count")

    def _validate_parent(self) -> None:
        """Reject a published parent that contradicts the decision status."""
        if self.parent_smiles is None:
            return
        if self.status not in PARENT_PUBLISHING_STATUSES:
            raise ValueError("An ambiguous decision must not publish a parent")

    def _validate_toolkit_status(self) -> None:
        """Reject a decision that contradicts the toolkit availability."""
        absent = self.status is ParentFragmentStatus.TOOLKIT_UNAVAILABLE
        if absent is not (not self.toolkit_available):
            raise ValueError(
                "The toolkit_unavailable status requires toolkit_available=False"
            )

    @property
    def removed_fragments(self) -> tuple[ParentFragment, ...]:
        """Return the fragments that left the source structure."""
        return tuple(fragment for fragment in self.fragments if fragment.is_removed)

    @property
    def retained_fragments(self) -> tuple[ParentFragment, ...]:
        """Return the fragments that stayed in the source structure."""
        return tuple(fragment for fragment in self.fragments if not fragment.is_removed)

    @property
    def removed_water(self) -> tuple[ParentFragment, ...]:
        """Return the removed water fragments."""
        return self._removed_by(FragmentDisposition.REMOVED_WATER)

    @property
    def removed_solvents(self) -> tuple[ParentFragment, ...]:
        """Return the removed solvent fragments."""
        return self._removed_by(FragmentDisposition.REMOVED_SOLVENT)

    @property
    def removed_counterions(self) -> tuple[ParentFragment, ...]:
        """Return the removed counterion fragments."""
        return self._removed_by(FragmentDisposition.REMOVED_COUNTERION)

    def _removed_by(
        self, disposition: FragmentDisposition
    ) -> tuple[ParentFragment, ...]:
        """Return the removed fragments of one documented disposition."""
        return tuple(
            fragment
            for fragment in self.fragments
            if fragment.disposition is disposition
        )

    @property
    def removed_count(self) -> int:
        """Return the number of components that left the structure."""
        return sum(fragment.multiplicity for fragment in self.removed_fragments)

    @property
    def retained_count(self) -> int:
        """Return the number of components that stayed in the structure."""
        return sum(fragment.multiplicity for fragment in self.retained_fragments)

    def to_payload(self) -> JsonDict:
        """Serialize the decision with stable keys, warnings and nulls."""
        return {
            "dictionary_version": self.dictionary_version,
            "fragments": [fragment.to_payload() for fragment in self.fragments],
            "input_component_count": self.input_component_count,
            "parent_smiles": self.parent_smiles,
            "policy_version": self.policy_version,
            "removed_count": self.removed_count,
            "removed_counterions": [
                fragment.to_payload() for fragment in self.removed_counterions
            ],
            "removed_solvents": [
                fragment.to_payload() for fragment in self.removed_solvents
            ],
            "removed_water": [fragment.to_payload() for fragment in self.removed_water],
            "retained_count": self.retained_count,
            "source_smiles": self.source_smiles,
            "status": self.status.value,
            "toolkit_available": self.toolkit_available,
            "warnings": list(self.warnings),
        }


__all__ = ["ParentFragmentResult"]

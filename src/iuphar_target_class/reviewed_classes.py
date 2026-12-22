"""Exact identity keys for approved local target-class assignments."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .policy import EC_SINGULAR, WORKING_CLASSES

ReviewKey = tuple[str, str, str]
LEGACY_NUCLEAR_CLASS = "Receptor.Nuclear receptor"
CANDIDATE_NUCLEAR_CLASS = "Receptor.Nuclear hormone receptor"
_CLASSES = frozenset(
    (
        *WORKING_CLASSES,
        *(f"Enzyme.{category}" for _, category in EC_SINGULAR),
        LEGACY_NUCLEAR_CLASS,
    )
)


@dataclass(frozen=True, slots=True)
class ReviewedClass:
    """A reviewed class with a reference to its identity and class evidence."""

    target_chembl_id: str
    taxon: str
    primary_uniprot: str
    effective_class: str
    origin: str
    reference: str

    def __post_init__(self) -> None:
        if not (
            re.fullmatch(r"CHEMBL[1-9]\d*", self.target_chembl_id, re.ASCII)
            and re.fullmatch(r"[1-9]\d*", self.taxon, re.ASCII)
            and re.fullmatch(
                r"[A-Z\d]{6,10}(?:-[1-9]\d*)?", self.primary_uniprot, re.ASCII
            )
        ):
            raise ValueError("invalid reviewed target identity key")
        if self.effective_class not in _CLASSES:
            raise ValueError("unrecognized reviewed effective class")
        if (
            self.origin not in {"manual_review", "ortholog"}
            or not self.reference.strip()
        ):
            raise ValueError("reviewed class requires an origin and evidence reference")

    def candidate_record(self) -> dict[str, str]:
        """Export a local assertion without upgrading its scientific authority."""
        return {
            "target_chembl_id": self.target_chembl_id,
            "taxon": self.taxon,
            "primary_uniprot": self.primary_uniprot,
            "local_class": candidate_local_class(self.effective_class),
            "origin": self.origin,
            "review_reference": self.reference,
        }

    @property
    def key(self) -> ReviewKey:
        return self.target_chembl_id, self.taxon, self.primary_uniprot


def candidate_local_class(label: str) -> str:
    """Rename the historical assertion only in the candidate projection."""
    return CANDIDATE_NUCLEAR_CLASS if label == LEGACY_NUCLEAR_CLASS else label

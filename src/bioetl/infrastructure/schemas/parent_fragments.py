"""Strict file schemas for the versioned parent-fragment reference bundle."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from bioetl.domain.normalization.parent_fragments import (
    FragmentCategory,
    FragmentEntry,
    FragmentForm,
    FragmentRole,
    FragmentSource,
    RemovalPolicy,
)

NonEmpty = Annotated[str, StringConstraints(strip_whitespace=False, min_length=1)]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_min_length=1)


class FragmentSourceConfig(_StrictModel):
    """Version and locator are mandatory even for local policy evidence."""

    url: Annotated[str, StringConstraints(pattern=r"^https://")]
    revision: NonEmpty
    locator: NonEmpty


class FragmentFormConfig(_StrictModel):
    """No toolkit-dependent normalization is performed during loading."""

    smiles: NonEmpty
    formal_charge: Annotated[int, Field(strict=True)]
    basis: NonEmpty


class FragmentEntryConfig(_StrictModel):
    """Validated source representation of one domain entry."""

    entry_id: NonEmpty
    name: NonEmpty
    version: NonEmpty
    category: FragmentCategory
    role: FragmentRole
    forms: Annotated[tuple[FragmentFormConfig, ...], Field(min_length=1)]
    provenance: Annotated[tuple[FragmentSourceConfig, ...], Field(min_length=1)]
    removal_policy: RemovalPolicy
    removal_conditions: Annotated[tuple[NonEmpty, ...], Field(min_length=1)]
    rationale: NonEmpty
    warnings: tuple[NonEmpty, ...]

    def to_domain(self) -> FragmentEntry:
        """Detach immutable domain values from the I/O validation model."""
        return FragmentEntry(
            entry_id=self.entry_id,
            name=self.name,
            version=self.version,
            category=self.category,
            role=self.role,
            forms=tuple(FragmentForm(**form.model_dump()) for form in self.forms),
            provenance=tuple(
                FragmentSource(**ref.model_dump()) for ref in self.provenance
            ),
            removal_policy=self.removal_policy,
            removal_conditions=self.removal_conditions,
            rationale=self.rationale,
            warnings=self.warnings,
        )


class FragmentDictionaryConfig(_StrictModel):
    """Every file owns a single category and version."""

    version: NonEmpty
    category: FragmentCategory
    entries: Annotated[tuple[FragmentEntryConfig, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def validate_entries(self) -> FragmentDictionaryConfig:
        """Reject mixed versions and misfiled categories."""
        if any(
            e.category != self.category or e.version != self.version
            for e in self.entries
        ):
            raise ValueError("Dictionary category/version mismatch")
        return self


class ParentFragmentManifest(_StrictModel):
    """Manifest bytes are independently pinned by the caller."""

    schema_version: Literal[1]
    version: NonEmpty
    matching: Literal["exact_whitelisted_smiles"]
    default_action: Literal["retain"]
    upstream_commit: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]
    files: dict[NonEmpty, Digest]

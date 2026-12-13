"""Optional RDKit implementation of parent-structure extraction (PARENT-05).

The adapter chains the confirmed stages: normalization, fragment resolution
with the pinned whitelist, a managed Uncharger and identifier serialization.
It never tautomerizes, it never resets isotopes, and it keeps the permanent
charge of quaternary ammonium and N-substituted pyridinium centers.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from bioetl.domain.normalization.parent_fragment_contract import (
    ParentFragmentStatus,
)
from bioetl.domain.normalization.parent_fragment_result import ParentFragmentResult
from bioetl.domain.normalization.parent_fragments import ParentFragmentCatalog
from bioetl.domain.normalization.parent_normalization_contract import (
    ParentNormalizationResult,
    ParentNormalizationStatus,
)
from bioetl.domain.normalization.parent_structure_contract import (
    ParentStructureResult,
    ParentStructureStatus,
)
from bioetl.domain.normalization.parent_structure_decision import (
    EXTRACTION_AUDIT_SOURCE,
    NeutralizedParent,
    assemble_parent_structure,
    only_protected_company,
    single_unambiguous_candidate,
)
from bioetl.infrastructure.adapters._parent_structure_support import (
    RejectedParentStructure,
    StructureKit,
    load_structure_kit,
    neutralize_candidate,
)
from bioetl.infrastructure.adapters.parent_fragment_resolution import (
    RdkitParentFragmentResolution,
)
from bioetl.infrastructure.adapters.parent_normalization import (
    RdkitParentNormalization,
)

if TYPE_CHECKING:
    from bioetl.domain.config.runtime import ParentStructurePolicy

__all__ = ["RdkitParentStructure"]


class RdkitParentStructure:
    """Extract a confirmed parent without losing unverified fragments."""

    def __init__(self, catalog: ParentFragmentCatalog) -> None:
        """Store the pinned whitelist that authorizes fragment removal."""
        self._catalog = catalog
        self._normalization = RdkitParentNormalization()
        self._fragments = RdkitParentFragmentResolution(catalog)

    def extract_parent(
        self, smiles: str, /, *, policy: ParentStructurePolicy
    ) -> ParentStructureResult:
        """Extract the parent structure for one source structure."""
        text = smiles.strip() if isinstance(smiles, str) else ""
        if not text:
            return _refused(
                policy, ParentStructureStatus.MISSING_STRUCTURE, "missing_structure"
            )
        if not policy.enabled:
            return ParentStructureResult(
                status=ParentStructureStatus.UNCHANGED,
                policy_version=policy.policy_version,
                warnings=("parent_extraction_disabled",),
            )
        try:
            kit = load_structure_kit()
        except (ImportError, OSError):
            return _refused(
                policy,
                ParentStructureStatus.TOOLKIT_UNAVAILABLE,
                "toolkit_unavailable",
            )
        try:
            return self._extract(kit, text, policy)
        except RejectedParentStructure as error:
            return ParentStructureResult(
                status=ParentStructureStatus.INVALID_IDENTIFIER,
                policy_version=policy.policy_version,
                warnings=(str(error),),
                dictionary_version=self._catalog.version,
                audit_source=EXTRACTION_AUDIT_SOURCE,
            )
        except (RuntimeError, ValueError, OverflowError) as error:
            return _refused(
                policy,
                ParentStructureStatus.INVALID_SMILES,
                f"toolkit_calculation_error:{type(error).__name__}",
            )

    def _extract(
        self,
        kit: StructureKit,
        text: str,
        policy: ParentStructurePolicy,
    ) -> ParentStructureResult:
        """Normalize, resolve, neutralize and assemble one parent decision."""
        normalized = self._normalization.normalize(text, policy=policy)
        if normalized.status is ParentNormalizationStatus.TOOLKIT_UNAVAILABLE:
            return _from_normalization(normalized, policy)
        if normalized.status in (
            ParentNormalizationStatus.INVALID_SMILES,
            ParentNormalizationStatus.MISSING_STRUCTURE,
        ):
            return _from_normalization(normalized, policy)
        resolved = self._fragments.resolve_fragments(
            normalized.normalized_smiles or text, policy=policy
        )
        neutralized = self._neutralize_candidate(kit, resolved)
        return assemble_parent_structure(
            resolved,
            neutralized=neutralized,
            policy_version=policy.policy_version,
            extra_warnings=normalized.warnings,
        )

    def _neutralize_candidate(
        self, kit: StructureKit, resolved: ParentFragmentResult
    ) -> NeutralizedParent | None:
        """Neutralize the single unambiguous parent candidate, if there is one."""
        if resolved.parent_smiles is not None:
            return neutralize_candidate(kit, resolved.parent_smiles)
        if resolved.status is not ParentFragmentStatus.AMBIGUOUS_RETAINED:
            return None
        candidate = single_unambiguous_candidate(resolved)
        if candidate is None or not only_protected_company(resolved, candidate):
            return None
        return neutralize_candidate(kit, candidate.smiles)


def _from_normalization(
    normalized: ParentNormalizationResult,
    policy: ParentStructurePolicy,
) -> ParentStructureResult:
    """Map a refused normalization to the parent-structure vocabulary."""
    status = {
        ParentNormalizationStatus.TOOLKIT_UNAVAILABLE: (
            ParentStructureStatus.TOOLKIT_UNAVAILABLE
        ),
        ParentNormalizationStatus.INVALID_SMILES: ParentStructureStatus.INVALID_SMILES,
        ParentNormalizationStatus.MISSING_STRUCTURE: (
            ParentStructureStatus.MISSING_STRUCTURE
        ),
    }[normalized.status]
    return ParentStructureResult(
        status=status,
        policy_version=policy.policy_version,
        warnings=normalized.warnings,
        toolkit_available=normalized.toolkit_available,
    )


def _refused(
    policy: ParentStructurePolicy,
    status: ParentStructureStatus,
    reason: str,
) -> ParentStructureResult:
    """Build a refusal that publishes no parent structure."""
    return ParentStructureResult(
        status=status,
        policy_version=policy.policy_version,
        warnings=(reason,),
        toolkit_available=status is not ParentStructureStatus.TOOLKIT_UNAVAILABLE,
    )

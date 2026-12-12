"""Optional RDKit implementation of the parent-fragment resolution stage.

The adapter perceives the components of one source structure, matches them
against the pinned whitelist and hands the chemical evidence to the domain
decision. It never removes a fragment on its own and it never edits a
structure.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from bioetl.domain.normalization.parent_fragment_contract import (
    FragmentEvidence,
    ParentFragmentStatus,
)
from bioetl.domain.normalization.parent_fragment_decision import (
    resolve_fragment_evidence,
)
from bioetl.domain.normalization.parent_fragment_result import (
    ParentFragmentResult,
)
from bioetl.domain.normalization.parent_fragments import ParentFragmentCatalog
from bioetl.infrastructure.adapters._parent_fragment_dictionary import (
    DictionaryIndex,
    build_dictionary_index,
    effective_charge,
)
from bioetl.infrastructure.adapters._parent_fragment_support import (
    FragmentToolkit,
    Molecule,
    anion_sites,
    canonical_smiles,
    carbon_atoms,
    cation_sites,
    formal_charge,
    load_fragment_toolkit,
)

if TYPE_CHECKING:
    from bioetl.domain.config.runtime import ParentStructurePolicy

__all__ = ["RdkitParentFragmentResolution"]


class _RejectedStructure(ValueError):
    """A structure the toolkit refused to parse."""


class RdkitParentFragmentResolution:
    """Resolve the fragments of a structure with a pinned whitelist.

    The whitelist is supplied by the caller with its digest already pinned, so
    the adapter never discovers a dictionary on its own and never reads a
    mutable directory.
    """

    def __init__(self, catalog: ParentFragmentCatalog) -> None:
        """Store the pinned whitelist that authorizes fragment removal."""
        self._catalog = catalog
        self._index: DictionaryIndex | None = None

    def resolve_fragments(
        self, smiles: str, /, *, policy: ParentStructurePolicy
    ) -> ParentFragmentResult:
        """Resolve the fragments of one source structure.

        Args:
            smiles: Source structure to analyse.
            policy: Resolved parent-extraction policy.
        Returns:
            The fragment decision with the exact removal balance and a
            documented reason for every removed and every retained fragment.
        """
        text = smiles.strip() if isinstance(smiles, str) else ""
        if not text:
            return _refused(
                policy,
                ParentFragmentStatus.MISSING_STRUCTURE,
                "missing_structure",
                smiles if isinstance(smiles, str) else "",
            )
        try:
            kit = load_fragment_toolkit()
        except (ImportError, OSError):
            return _refused(
                policy,
                ParentFragmentStatus.TOOLKIT_UNAVAILABLE,
                "toolkit_unavailable",
                smiles,
            )
        try:
            evidence = self._collect_evidence(kit, text)
        except _RejectedStructure:
            return _refused(
                policy,
                ParentFragmentStatus.INVALID_SMILES,
                "smiles_parse_failed",
                smiles,
            )
        except (RuntimeError, ValueError, OverflowError):
            return _refused(
                policy,
                ParentFragmentStatus.INVALID_SMILES,
                "toolkit_calculation_error",
                smiles,
            )
        result = resolve_fragment_evidence(
            evidence,
            source_smiles=smiles,
            policy_version=policy.policy_version,
            dictionary_version=self._catalog.version,
        )
        return self._with_dictionary_warnings(result)

    def unparsable_dictionary_forms(self) -> tuple[str, ...]:
        """Return the pinned dictionary forms the toolkit could not read.

        The forms are upstream literals that the toolkit refuses to parse. A
        component that matches such a form stays unknown and is retained, so
        the defect can only cost a removal, never a fragment.
        """
        return self._dictionary_index().unparsable

    def _collect_evidence(
        self, kit: FragmentToolkit, text: str
    ) -> tuple[FragmentEvidence, ...]:
        """Perceive every component of the source structure."""
        molecule = _parse(kit, text)
        fragments = kit.chem.GetMolFrags(molecule, asMols=True, sanitizeFrags=True)
        return tuple(self._evidence_for(kit, fragment) for fragment in fragments)

    def _evidence_for(
        self, kit: FragmentToolkit, fragment: Molecule
    ) -> FragmentEvidence:
        """Build the chemical evidence of one component."""
        smiles = canonical_smiles(kit, fragment)
        charge = formal_charge(fragment)
        entry, verified = self._dictionary_index().match(smiles, charge)
        return FragmentEvidence(
            smiles=smiles,
            formal_charge=charge,
            entry_id=entry.entry_id if entry is not None else None,
            entry_name=entry.name if entry is not None else None,
            role=entry.role if entry is not None else None,
            category=entry.category if entry is not None else None,
            removal_policy=entry.removal_policy if entry is not None else None,
            effective_charge=effective_charge(entry, charge),
            cation_sites=cation_sites(fragment),
            anion_sites=anion_sites(fragment),
            carbon_atoms=carbon_atoms(fragment),
            form_verified=verified,
            dictionary_warnings=entry.warnings if entry is not None else (),
        )

    def _dictionary_index(self) -> DictionaryIndex:
        """Return the indexed whitelist and build it once."""
        if self._index is None:
            self._index = build_dictionary_index(load_fragment_toolkit(), self._catalog)
        return self._index

    def _with_dictionary_warnings(
        self, result: ParentFragmentResult
    ) -> ParentFragmentResult:
        """Report that the pinned whitelist was not fully machine-readable."""
        if not self.unparsable_dictionary_forms():
            return result
        warnings = {*result.warnings, "dictionary_forms_not_parsable"}
        return ParentFragmentResult(
            status=result.status,
            policy_version=result.policy_version,
            source_smiles=result.source_smiles,
            input_component_count=result.input_component_count,
            fragments=result.fragments,
            parent_smiles=result.parent_smiles,
            warnings=tuple(sorted(warnings)),
            toolkit_available=result.toolkit_available,
            dictionary_version=result.dictionary_version,
        )


def _parse(kit: FragmentToolkit, smiles: str) -> Molecule:
    """Parse one SMILES with an explicit result and full sanitization."""
    params = kit.chem.SmilesParserParams()
    params.parseName = False
    params.allowCXSMILES = True
    params.strictCXSMILES = True
    params.sanitize = True
    params.removeHs = True
    molecule = kit.chem.MolFromSmiles(smiles, params)
    if molecule is None or molecule.GetNumAtoms() == 0:
        raise _RejectedStructure("smiles_parse_failed")
    return cast("Molecule", molecule)


def _refused(
    policy: ParentStructurePolicy,
    status: ParentFragmentStatus,
    reason: str,
    source_smiles: str,
) -> ParentFragmentResult:
    """Build a refusal that publishes no fragment decision."""
    return ParentFragmentResult(
        status=status,
        policy_version=policy.policy_version,
        source_smiles=source_smiles,
        input_component_count=0,
        warnings=(reason,),
        toolkit_available=status is not ParentFragmentStatus.TOOLKIT_UNAVAILABLE,
    )

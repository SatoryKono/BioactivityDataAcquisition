"""Optional RDKit implementation of the parent-structure normalization stage."""

from __future__ import annotations

from functools import lru_cache
from importlib import import_module
from typing import TYPE_CHECKING, cast

from bioetl.domain.normalization.parent_normalization_contract import (
    ParentNormalizationResult,
    ParentNormalizationStatus,
)
from bioetl.infrastructure.adapters._parent_normalization_support import (
    Molecule,
    Toolkit,
    has_organic_component,
    metal_atoms,
    metal_separated,
    protection_reasons,
)

if TYPE_CHECKING:
    from bioetl.domain.config.runtime import ParentStructurePolicy

__all__ = ["RdkitParentNormalization"]


class RejectedNormalization(ValueError):
    """A refusal with a machine-readable reason."""

    def __init__(self, reason: str, *, status: ParentNormalizationStatus) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status


@lru_cache(maxsize=1)
def _load_rdkit() -> Toolkit:
    """Import RDKit on first use and fail closed when it is unavailable."""
    root = import_module("rdkit.rdBase")
    version = getattr(root, "rdkitVersion", None)
    if not isinstance(version, str) or not version.strip():
        raise ImportError("RDKit version unavailable")
    chem = import_module("rdkit.Chem")
    standardize = import_module("rdkit.Chem.MolStandardize.rdMolStandardize")
    if standardize.Normalizer is None or standardize.Reionizer is None:
        raise ImportError("RDKit standardization guards unavailable")
    return Toolkit(chem=chem, standardize=standardize, version=version)


def _parse(kit: Toolkit, smiles: str) -> Molecule:
    """Parse one SMILES with an explicit result and full sanitization."""
    params = kit.chem.SmilesParserParams()
    params.parseName = False
    params.allowCXSMILES = True
    params.strictCXSMILES = True
    params.sanitize = True
    params.removeHs = True
    molecule = kit.chem.MolFromSmiles(smiles, params)
    if molecule is None or molecule.GetNumAtoms() == 0:
        raise RejectedNormalization(
            "smiles_parse_failed", status=ParentNormalizationStatus.INVALID_SMILES
        )
    return cast("Molecule", molecule)


def _canonical(kit: Toolkit, molecule: Molecule) -> str:
    """Return the canonical isomeric SMILES of one molecule."""
    if tuple(molecule.GetStereoGroups()):
        return _canonical_with_stereo_groups(kit, molecule)
    return str(kit.chem.MolToSmiles(molecule, canonical=True, isomericSmiles=True))


def _canonical_with_stereo_groups(kit: Toolkit, molecule: Molecule) -> str:
    """Serialize enhanced stereo groups instead of dropping them."""
    writer = getattr(kit.chem, "MolToCXSmiles", None)
    if writer is None:
        raise RejectedNormalization(
            "enhanced_stereochemistry_unsupported",
            status=ParentNormalizationStatus.INVALID_SMILES,
        )
    return str(writer(molecule, canonical=True, isomericSmiles=True))


def _component_count(kit: Toolkit, molecule: Molecule) -> int:
    """Return the number of connected components of one molecule."""
    fragments = kit.chem.GetMolFrags(molecule)
    return len(fragments)


def _specified_stereo_count(kit: Toolkit, molecule: Molecule) -> int:
    """Count the explicitly specified stereo elements of one molecule."""
    specified = kit.chem.StereoSpecified.Specified
    entries = kit.chem.FindPotentialStereo(molecule, cleanIt=False, flagPossible=True)
    return sum(1 for entry in entries if entry.specified == specified)


def _require_stereo_preserved(
    kit: Toolkit, source: Molecule, normalized: Molecule
) -> None:
    """Reject a normalization that loses explicitly specified stereochemistry."""
    if _specified_stereo_count(kit, normalized) < _specified_stereo_count(kit, source):
        raise RejectedNormalization(
            "stereo_lost_during_normalization",
            status=ParentNormalizationStatus.INVALID_SMILES,
        )


def _disconnect_confirmed_salt(
    kit: Toolkit, molecule: Molecule
) -> tuple[Molecule, tuple[str, ...], bool]:
    """Disconnect a metal only from a confirmed salt representation.

    The returned flag is true only when the disconnection actually broke a
    metal-ligand bond. A structure that already arrives as a separated ion
    pair is confirmed, not split.
    """
    metals = metal_atoms(molecule)
    if not metals:
        return molecule, (), False
    reasons: set[str] = set()
    for metal in metals:
        reasons.update(protection_reasons(metal))
    if reasons:
        return molecule, tuple(sorted(reasons)), False
    if not has_organic_component(kit, molecule):
        return molecule, ("no_organic_counterion",), False
    disconnected = kit.standardize.MetalDisconnector().Disconnect(molecule)
    broken = _component_count(kit, disconnected) > _component_count(kit, molecule)
    return cast("Molecule", disconnected), (), broken


def _refused(
    policy: ParentStructurePolicy,
    status: ParentNormalizationStatus,
    reason: str,
    source_smiles: str,
) -> ParentNormalizationResult:
    """Build a refusal that publishes no normalized structure."""
    return ParentNormalizationResult(
        status=status,
        policy_version=policy.policy_version,
        source_smiles=source_smiles,
        warnings=(reason,),
        toolkit_available=status is not ParentNormalizationStatus.TOOLKIT_UNAVAILABLE,
    )


class RdkitParentNormalization:
    """Normalize a source structure without losing an unverified fragment."""

    def normalize(
        self, smiles: str, /, *, policy: ParentStructurePolicy
    ) -> ParentNormalizationResult:
        """Normalize one source structure or report a documented refusal."""
        text = smiles.strip() if isinstance(smiles, str) else ""
        if not text:
            return _refused(
                policy,
                ParentNormalizationStatus.MISSING_STRUCTURE,
                "missing_structure",
                smiles if isinstance(smiles, str) else "",
            )
        try:
            kit = _load_rdkit()
        except (ImportError, OSError):
            return _refused(
                policy,
                ParentNormalizationStatus.TOOLKIT_UNAVAILABLE,
                "toolkit_unavailable",
                smiles,
            )
        try:
            return self._normalize(kit, text, policy, smiles)
        except RejectedNormalization as error:
            return _refused(policy, error.status, error.reason, smiles)
        except (RuntimeError, ValueError, OverflowError):
            return _refused(
                policy,
                ParentNormalizationStatus.INVALID_SMILES,
                "toolkit_calculation_error",
                smiles,
            )

    def _normalize(
        self, kit: Toolkit, text: str, policy: ParentStructurePolicy, source: str
    ) -> ParentNormalizationResult:
        """Normalize, ionize and disconnect one parsed structure."""
        molecule = _parse(kit, text)
        normalized = kit.standardize.Normalizer().normalize(molecule)
        _require_stereo_preserved(kit, molecule, normalized)
        ionized = kit.standardize.Reionizer().reionize(normalized)
        disconnected, reasons, applied = _disconnect_confirmed_salt(kit, ionized)
        components = _component_count(kit, disconnected)
        split = applied and metal_separated(kit, disconnected)
        if components < _component_count(kit, molecule):
            raise RejectedNormalization(
                "component_removed", status=ParentNormalizationStatus.INVALID_SMILES
            )
        result_smiles = _canonical(kit, disconnected)
        source_canonical = _canonical(kit, molecule)
        status = (
            ParentNormalizationStatus.NORMALIZED
            if result_smiles != source_canonical
            else ParentNormalizationStatus.UNCHANGED
        )
        return ParentNormalizationResult(
            status=status,
            policy_version=policy.policy_version,
            source_smiles=source,
            normalized_smiles=result_smiles,
            component_count=components,
            metal_bonds_split=split,
            warnings=reasons,
        )

"""Optional RDKit implementation of the parent-structure normalization stage."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from importlib import import_module
from typing import TYPE_CHECKING, Protocol, cast

from bioetl.domain.normalization.parent_normalization_contract import (
    ParentNormalizationResult,
    ParentNormalizationStatus,
)

if TYPE_CHECKING:
    from types import ModuleType

    from bioetl.domain.config.runtime import ParentStructurePolicy

__all__ = ["RdkitParentNormalization"]

# Metals whose disconnection is chemically wrong or ambiguous: they form
# coordination and organometallic structures where the metal-ligand bonds
# carry the chemistry. The parent-extraction task names Pt, Ru, Au and Fe.
PROTECTED_METAL_ELEMENTS = frozenset({"Pt", "Ru", "Au", "Fe"})

# Every element treated as a metal by the salt-confirmation rule.
METAL_ELEMENTS = frozenset(
    {
        "Al",
        "Ba",
        "Be",
        "Bi",
        "Ca",
        "Cd",
        "Ce",
        "Co",
        "Cr",
        "Cs",
        "Cu",
        "Fe",
        "Ga",
        "Gd",
        "Hg",
        "In",
        "Ir",
        "K",
        "La",
        "Li",
        "Mg",
        "Mn",
        "Mo",
        "Na",
        "Nb",
        "Nd",
        "Ni",
        "Os",
        "Pb",
        "Pd",
        "Pr",
        "Pt",
        "Rb",
        "Re",
        "Rh",
        "Ru",
        "Sb",
        "Sc",
        "Sm",
        "Sn",
        "Sr",
        "Ta",
        "Ti",
        "Tl",
        "V",
        "W",
        "Y",
        "Yb",
        "Zn",
        "Zr",
    }
)

_CARBON_ATOMIC_NUMBER = 6
_HEAVY_ATOMIC_NUMBER = 2


class _Atom(Protocol):
    def GetAtomicNum(self) -> int: ...

    def GetSymbol(self) -> str: ...

    def GetNeighbors(self) -> list[_Atom]: ...


class _Molecule(Protocol):
    def GetAtoms(self) -> Iterable[_Atom]: ...

    def GetNumAtoms(self) -> int: ...


@dataclass(frozen=True, slots=True)
class Toolkit:
    """The lazily imported RDKit modules the stage needs."""

    chem: ModuleType
    standardize: ModuleType
    version: str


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


def _parse(kit: Toolkit, smiles: str) -> _Molecule:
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
    return cast("_Molecule", molecule)


def _canonical(kit: Toolkit, molecule: _Molecule) -> str:
    """Return the canonical isomeric SMILES of one molecule."""
    return str(kit.chem.MolToSmiles(molecule, canonical=True, isomericSmiles=True))


def _component_count(kit: Toolkit, molecule: _Molecule) -> int:
    """Return the number of connected components of one molecule."""
    fragments = kit.chem.GetMolFrags(molecule)
    return len(fragments)


def _specified_stereo_count(kit: Toolkit, molecule: _Molecule) -> int:
    """Count the explicitly specified stereo elements of one molecule."""
    specified = kit.chem.StereoSpecified.Specified
    entries = kit.chem.FindPotentialStereo(molecule, cleanIt=False, flagPossible=True)
    return sum(1 for entry in entries if entry.specified == specified)


def _require_stereo_preserved(
    kit: Toolkit, source: _Molecule, normalized: _Molecule
) -> None:
    """Reject a normalization that loses explicitly specified stereochemistry."""
    if _specified_stereo_count(kit, normalized) < _specified_stereo_count(kit, source):
        raise RejectedNormalization(
            "stereo_lost_during_normalization",
            status=ParentNormalizationStatus.INVALID_SMILES,
        )


def _heavy_neighbours(metal: _Atom) -> list[_Atom]:
    """Return the non-hydrogen neighbours of one metal atom."""
    return [
        atom
        for atom in metal.GetNeighbors()
        if atom.GetAtomicNum() >= _HEAVY_ATOMIC_NUMBER
    ]


def _metal_atoms(molecule: _Molecule) -> list[_Atom]:
    """Return the metal atoms of one molecule."""
    return [atom for atom in molecule.GetAtoms() if atom.GetSymbol() in METAL_ELEMENTS]


def _protection_reasons(metal: _Atom) -> tuple[str, ...]:
    """Return the reasons a metal must keep its ligands."""
    if metal.GetSymbol() in PROTECTED_METAL_ELEMENTS:
        return ("coordination_complex_protected",)
    neighbours = _heavy_neighbours(metal)
    if len(neighbours) > 1:
        return ("coordination_complex_protected",)
    if any(atom.GetAtomicNum() == _CARBON_ATOMIC_NUMBER for atom in neighbours):
        return ("organometallic_bond_protected",)
    return ()


def _has_organic_component(kit: Toolkit, molecule: _Molecule) -> bool:
    """Return whether the molecule keeps at least one carbon-bearing fragment."""
    for fragment in kit.chem.GetMolFrags(molecule, asMols=True):
        if any(
            atom.GetAtomicNum() == _CARBON_ATOMIC_NUMBER for atom in fragment.GetAtoms()
        ):
            return True
    return False


def _metal_separated(kit: Toolkit, molecule: _Molecule) -> bool:
    """Return whether a metal ended up in its own carbon-free fragment."""
    for fragment in kit.chem.GetMolFrags(molecule, asMols=True):
        atoms = list(fragment.GetAtoms())
        if not any(atom.GetSymbol() in METAL_ELEMENTS for atom in atoms):
            continue
        if not any(atom.GetAtomicNum() == _CARBON_ATOMIC_NUMBER for atom in atoms):
            return True
    return False


def _disconnect_confirmed_salt(
    kit: Toolkit, molecule: _Molecule
) -> tuple[_Molecule, tuple[str, ...], bool]:
    """Disconnect a metal only from a confirmed salt representation."""
    metals = _metal_atoms(molecule)
    if not metals:
        return molecule, (), False
    reasons: set[str] = set()
    for metal in metals:
        reasons.update(_protection_reasons(metal))
    if reasons:
        return molecule, tuple(sorted(reasons)), False
    if not _has_organic_component(kit, molecule):
        return molecule, ("no_organic_counterion",), False
    disconnected = kit.standardize.MetalDisconnector().Disconnect(molecule)
    return disconnected, (), True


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
        split = applied and _metal_separated(kit, disconnected)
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

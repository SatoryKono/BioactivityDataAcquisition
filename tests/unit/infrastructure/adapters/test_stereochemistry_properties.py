"""Order-independent chemical reference, Hypothesis properties, and ADR-014 determinism tests.

Covers STEREO-06 (#13955):
- order-independent chemical reference evaluation across shuffled execution orders;
- property-based invariants (non-negative counters, mirror-closed parity only when
  reflection-closed with explicit non-closed controls, atom-order permutation invariance,
  and repeat-call stability);
- cross-process ADR-014 determinism under distinct PYTHONHASHSEED values with a pinned
  StereoPolicy and RDKit version.
"""

from __future__ import annotations

import importlib
import json
import os
import random
import subprocess
import sys
from pathlib import Path
from typing import Any, Final

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

import bioetl
from bioetl.domain.config.runtime import StereoPolicy
from bioetl.domain.normalization.chemical_standardization_contract import (
    EnantiomerCountResult,
    StereochemistryStatus,
)
from bioetl.infrastructure.adapters import stereochemistry as adapter

pytestmark = [pytest.mark.unit]

_POLICY: Final[StereoPolicy] = StereoPolicy(enabled=True)

# Mirror-closed (unassigned stereocenters) reference corpus: chiral_isomers == 2 * enantiomer_pairs.
_MIRROR_CLOSED_REFERENCE_CASES: Final[
    tuple[tuple[str, StereochemistryStatus, tuple[int, int, int]], ...]
] = (
    (
        "O=C(O)C(O)C(O)C(=O)O",
        StereochemistryStatus.COMPUTED,
        (1, 2, 1),
    ),  # tartaric acid (meso + dl)
    ("CCC(C)O", StereochemistryStatus.COMPUTED, (1, 2, 0)),  # 2-butanol
    ("CC(N)C(=O)O", StereochemistryStatus.COMPUTED, (1, 2, 0)),  # alanine
    ("CC(O)C(O)CC", StereochemistryStatus.COMPUTED, (2, 4, 0)),  # 2,3-pentanediol
    ("CC12CCC(CC1=O)C2(C)C", StereochemistryStatus.COMPUTED, (1, 2, 0)),  # camphor
    ("CC(O)C=CC", StereochemistryStatus.COMPUTED, (2, 4, 0)),  # pent-3-en-2-ol
    ("CC=CC", StereochemistryStatus.ACHIRAL, (0, 0, 2)),  # but-2-ene
    ("c1ccccc1", StereochemistryStatus.ACHIRAL, (0, 0, 1)),  # benzene
    ("CCO", StereochemistryStatus.ACHIRAL, (0, 0, 1)),  # ethanol
)

# Partially or fully assigned reference controls: NOT reflection-closed, so parity MUST NOT hold.
_NON_CLOSED_REFERENCE_CASES: Final[
    tuple[tuple[str, StereochemistryStatus, tuple[int, int, int]], ...]
] = (
    ("CC[C@@H](C)O", StereochemistryStatus.COMPUTED, (0, 1, 0)),  # (R)-2-butanol
    ("C[C@H](N)C(=O)O", StereochemistryStatus.COMPUTED, (0, 1, 0)),  # L-alanine
    (
        "O=C(O)[C@H](O)C(O)C(=O)O",
        StereochemistryStatus.COMPUTED,
        (0, 1, 1),
    ),  # partial tartaric
    (
        "C[C@@]12CC[C@@H](C1(C)C)CC2=O",
        StereochemistryStatus.COMPUTED,
        (0, 1, 0),
    ),  # (R,R)-camphor
    (
        "CC[C@H](C)[C@H](O)[C@H](C)CC",
        StereochemistryStatus.ACHIRAL,
        (0, 0, 1),
    ),  # selected meso
    ("C/C=C/C", StereochemistryStatus.ACHIRAL, (0, 0, 1)),  # (E)-but-2-ene
)

_ALL_REFERENCE_CASES: Final[
    tuple[tuple[str, StereochemistryStatus, tuple[int, int, int]], ...]
] = _MIRROR_CLOSED_REFERENCE_CASES + _NON_CLOSED_REFERENCE_CASES

_HYPOTHESIS_SETTINGS = settings(
    max_examples=25,
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)

_SUBSTITUENTS = ("C", "CC", "O", "N", "F", "Cl", "OC", "C(=O)O")


def _counts(result: EnantiomerCountResult) -> tuple[int | None, int | None, int | None]:
    return result.enantiomer_pairs, result.chiral_isomers, result.achiral_isomers


def _serialize_result(result: EnantiomerCountResult) -> dict[str, object]:
    return dict(result.to_payload())


@st.composite
def _mirror_closed_acyclic_smiles(draw: st.DrawFn) -> str:
    """Generate valid unassigned acyclic SMILES guaranteed to be mirror-closed."""
    choice = draw(st.integers(min_value=0, max_value=2))
    if choice == 0:
        # Tetrahedral center C(a)(b)(c)d without @/@@ assignments.
        a = draw(st.sampled_from(_SUBSTITUENTS))
        b = draw(st.sampled_from(_SUBSTITUENTS))
        c = draw(st.sampled_from(_SUBSTITUENTS))
        return f"C({a})({b})({c})C"
    if choice == 1:
        # Two adjacent unassigned centers.
        a = draw(st.sampled_from(("C", "O", "F", "Cl")))
        b = draw(st.sampled_from(("C", "O", "N", "F")))
        return f"CC({a})C({b})CC"
    # Unassigned double bond + optional tetrahedral center.
    a = draw(st.sampled_from(("C", "O", "F")))
    return f"CC({a})C=CC"


@pytest.fixture
def rdkit_version() -> str:
    """Skip without the optional toolkit and return the pinned RDKit version."""
    rdkit = pytest.importorskip("rdkit")
    assert rdkit.__version__ == "2026.09.3", (
        "Update references deliberately with the chemistry lock"
    )
    return str(rdkit.__version__)


@pytest.fixture(autouse=True)
def _clear_adapter_cache() -> None:
    adapter._count_cached.cache_clear()


def test_reference_corpus_is_order_independent_across_shuffles(
    rdkit_version: str,
) -> None:
    """Evaluating reference molecules in arbitrary shuffled orders yields identical results."""
    del rdkit_version
    calculator = adapter.RdkitStereochemistry()

    canonical_results: dict[str, dict[str, object]] = {}
    for smiles, expected_status, expected_counts in _ALL_REFERENCE_CASES:
        res = calculator.count_enantiomers(smiles, policy=_POLICY)
        assert res.status is expected_status
        assert _counts(res) == expected_counts
        assert res.warnings == ()
        canonical_results[smiles] = _serialize_result(res)

    for seed in (1, 17, 42, 2026):
        shuffled = list(_ALL_REFERENCE_CASES)
        random.Random(seed).shuffle(shuffled)
        # Cold run after cache clear.
        adapter._count_cached.cache_clear()
        for smiles, _, _ in shuffled:
            cold_res = calculator.count_enantiomers(smiles, policy=_POLICY)
            assert _serialize_result(cold_res) == canonical_results[smiles]
        # Warm run in reverse shuffled order.
        for smiles, _, _ in reversed(shuffled):
            warm_res = calculator.count_enantiomers(smiles, policy=_POLICY)
            assert _serialize_result(warm_res) == canonical_results[smiles]


@pytest.mark.hypothesis
@_HYPOTHESIS_SETTINGS
@given(smiles=_mirror_closed_acyclic_smiles())
def test_property_non_negative_and_mirror_closed_parity(smiles: str) -> None:
    """Mirror-closed (unassigned) molecules always satisfy n >= 0 and chiral == 2 * pairs."""
    pytest.importorskip("rdkit")
    result = adapter.RdkitStereochemistry().count_enantiomers(smiles, policy=_POLICY)
    assert result.status in {
        StereochemistryStatus.COMPUTED,
        StereochemistryStatus.ACHIRAL,
    }
    assert result.enantiomer_pairs is not None and result.enantiomer_pairs >= 0
    assert result.chiral_isomers is not None and result.chiral_isomers >= 0
    assert result.achiral_isomers is not None and result.achiral_isomers >= 0
    assert result.chiral_isomers == 2 * result.enantiomer_pairs
    assert result.chiral_isomers + result.achiral_isomers >= 1


def test_non_closed_assigned_controls_do_not_force_even_chiral_parity(
    rdkit_version: str,
) -> None:
    """Explicit negative control: partially/fully assigned chiral inputs are not mirror-closed."""
    del rdkit_version
    calculator = adapter.RdkitStereochemistry()
    for smiles, expected_status, expected_counts in _NON_CLOSED_REFERENCE_CASES:
        result = calculator.count_enantiomers(smiles, policy=_POLICY)
        assert result.status is expected_status
        assert _counts(result) == expected_counts
        assert result.enantiomer_pairs is not None and result.enantiomer_pairs >= 0
        assert result.chiral_isomers is not None and result.chiral_isomers >= 0
        assert result.achiral_isomers is not None and result.achiral_isomers >= 0
        if result.status is StereochemistryStatus.COMPUTED:
            # Assigned single enantiomer or partial assignment breaks 2*pairs parity.
            assert result.chiral_isomers != 2 * result.enantiomer_pairs


@pytest.mark.hypothesis
@_HYPOTHESIS_SETTINGS
@given(
    case=st.sampled_from(_ALL_REFERENCE_CASES),
    perm_seed=st.integers(min_value=1, max_value=10_000),
)
def test_property_atom_order_permutation_and_repeat_invariance(
    case: tuple[str, StereochemistryStatus, tuple[int, int, int]],
    perm_seed: int,
) -> None:
    """Random atom-order SMILES permutations and repeated calls preserve exact results."""
    pytest.importorskip("rdkit")
    chem: Any = importlib.import_module("rdkit.Chem")

    smiles, expected_status, expected_counts = case
    mol = chem.MolFromSmiles(smiles)
    assert mol is not None

    # Deterministic atom-index permutation via chem.RenumberAtoms (version-stable in RDKit).
    atom_indices = list(range(mol.GetNumAtoms()))
    random.Random(perm_seed).shuffle(atom_indices)
    renumbered = chem.RenumberAtoms(mol, atom_indices)
    permuted_smiles = chem.MolToSmiles(renumbered, canonical=False, isomericSmiles=True)

    calculator = adapter.RdkitStereochemistry()
    adapter._count_cached.cache_clear()
    first = calculator.count_enantiomers(smiles, policy=_POLICY)
    permuted = calculator.count_enantiomers(permuted_smiles, policy=_POLICY)
    repeated = calculator.count_enantiomers(permuted_smiles, policy=_POLICY)

    assert (first.status, _counts(first)) == (expected_status, expected_counts)
    assert _serialize_result(permuted) == _serialize_result(first)
    assert _serialize_result(repeated) == _serialize_result(first)


def test_cross_process_adr014_determinism_under_distinct_hash_seeds(
    rdkit_version: str,
    tmp_path: Path,
) -> None:
    """Separate processes with different PYTHONHASHSEED values yield identical ADR-014 outputs."""
    src_path = str(Path(next(iter(bioetl.__path__))).resolve().parent)
    smiles_list = [smiles for smiles, _, _ in _ALL_REFERENCE_CASES]

    worker_code = """
import json, sys
import rdkit
from bioetl.domain.config.runtime import StereoPolicy
from bioetl.infrastructure.adapters import stereochemistry as adapter

policy = StereoPolicy(enabled=True)
calc = adapter.RdkitStereochemistry()
smiles_list = json.loads(sys.argv[1])
out = {}
for smi in smiles_list:
    payload = dict(calc.count_enantiomers(smi, policy=policy).to_payload())
    payload["rdkit_version"] = rdkit.__version__
    out[smi] = payload
print(json.dumps(out, sort_keys=True))
"""

    process_outputs: list[tuple[str, dict[str, dict[str, object]]]] = []
    for hash_seed in ("0", "42", "99991"):
        env = dict(os.environ)
        env["PYTHONHASHSEED"] = hash_seed
        existing_pythonpath = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = (
            f"{src_path}{os.pathsep}{existing_pythonpath}"
            if existing_pythonpath
            else src_path
        )
        completed = subprocess.run(
            [sys.executable, "-c", worker_code, json.dumps(smiles_list)],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        parsed = json.loads(completed.stdout)
        process_outputs.append((hash_seed, parsed))

    baseline_seed, baseline_payload = process_outputs[0]
    for smi, entry in baseline_payload.items():
        assert entry["rdkit_version"] == rdkit_version, smi
        assert entry["policy_version"] == _POLICY.policy_version, smi

    for hash_seed, payload in process_outputs[1:]:
        assert payload == baseline_payload, (
            f"ADR-014 cross-process mismatch between PYTHONHASHSEED={baseline_seed} "
            f"and PYTHONHASHSEED={hash_seed}"
        )

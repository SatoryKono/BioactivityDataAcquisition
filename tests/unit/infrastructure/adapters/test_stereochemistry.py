"""Contract and exact RDKit controls for the optional stereochemistry adapter."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from bioetl.domain.config.runtime import StereoEmbeddingMode, StereoPolicy
from bioetl.domain.normalization.chemical_standardization_contract import (
    EnantiomerCountResult,
    StereochemistryStatus,
)
from bioetl.domain.ports import StereochemistryPort
from bioetl.infrastructure.adapters import stereochemistry as adapter

pytestmark = pytest.mark.unit

_TARTARIC = "O=C(O)C(O)C(O)C(=O)O"
_PSEUDO_SELECTED = "CC[C@H](C)[C@H](O)[C@H](C)CC"
_PSEUDO_UNASSIGNED = "CCC(C)C(O)C(C)CC"
_R_BUTANOL = "CC[C@@H](C)O"
_CAMPHOR_UNASSIGNED = "CC12CCC(CC1=O)C2(C)C"
_CAMPHOR_RR = "C[C@@]12CC[C@@H](C1(C)C)CC2=O"
_POLICY = StereoPolicy(enabled=True)


@pytest.fixture
def toolkit() -> adapter.Toolkit:
    pytest.importorskip("rdkit")
    return adapter._load_rdkit()


@pytest.fixture(autouse=True)
def clear_cache() -> None:
    adapter._count_cached.cache_clear()


def _counts(result: EnantiomerCountResult) -> tuple[int | None, int | None, int | None]:
    return result.enantiomer_pairs, result.chiral_isomers, result.achiral_isomers


def test_missing_structure_never_imports_the_toolkit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unusable():
        pytest.fail("A missing structure tried to import RDKit")

    monkeypatch.setattr(adapter, "_load_rdkit", unusable)
    calculator: StereochemistryPort = adapter.RdkitStereochemistry()
    assert isinstance(calculator, StereochemistryPort)
    for text in ("", "  \t "):
        result = calculator.count_enantiomers(text, policy=_POLICY)
        assert result.status is StereochemistryStatus.MISSING_STRUCTURE
        assert _counts(result) == (None, None, None)


def test_missing_native_toolkit_has_no_counters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unavailable():
        raise ModuleNotFoundError("rdkit")

    monkeypatch.setattr(adapter, "_load_rdkit", unavailable)
    result = adapter.RdkitStereochemistry().count_enantiomers("CCO", policy=_POLICY)
    assert result.status is StereochemistryStatus.TOOLKIT_UNAVAILABLE
    assert result.warnings == ("toolkit_unavailable",)
    assert _counts(result) == (None, None, None)


@pytest.mark.parametrize(
    ("smiles", "status", "expected"),
    [
        pytest.param(
            _TARTARIC, StereochemistryStatus.COMPUTED, (1, 2, 1), id="tartaric-meso"
        ),
        pytest.param(
            "O=C(O)[C@H](O)C(O)C(=O)O",
            StereochemistryStatus.COMPUTED,
            (0, 1, 1),
            id="tartaric-partial",
        ),
        pytest.param(
            _PSEUDO_SELECTED,
            StereochemistryStatus.ACHIRAL,
            (0, 0, 1),
            id="selected-pseudoasymmetric-s",
        ),
        pytest.param(
            _R_BUTANOL,
            StereochemistryStatus.COMPUTED,
            (0, 1, 0),
            id="selected-r-2-butanol",
        ),
        pytest.param(
            _CAMPHOR_UNASSIGNED,
            StereochemistryStatus.COMPUTED,
            (1, 2, 0),
            id="unassigned-camphor",
        ),
        pytest.param(
            _CAMPHOR_RR,
            StereochemistryStatus.COMPUTED,
            (0, 1, 0),
            id="selected-r-r-camphor",
        ),
        pytest.param(
            "CC=CC", StereochemistryStatus.ACHIRAL, (0, 0, 2), id="e-z-but-2-ene"
        ),
        pytest.param(
            "C/C=C/C",
            StereochemistryStatus.ACHIRAL,
            (0, 0, 1),
            id="selected-e-but-2-ene",
        ),
        pytest.param(
            "CC(O)C=CC",
            StereochemistryStatus.COMPUTED,
            (2, 4, 0),
            id="e-z-and-one-tetrahedral",
        ),
        pytest.param(
            "c1ccccc1", StereochemistryStatus.ACHIRAL, (0, 0, 1), id="benzene"
        ),
        pytest.param(
            "O=C=O", StereochemistryStatus.ACHIRAL, (0, 0, 1), id="carbon-dioxide"
        ),
    ],
)
def test_reference_sets(
    toolkit: adapter.Toolkit,
    smiles: str,
    status: StereochemistryStatus,
    expected: tuple[int, int, int],
) -> None:
    result = adapter.RdkitStereochemistry().count_enantiomers(smiles, policy=_POLICY)
    assert (result.status, _counts(result)) == (status, expected)
    assert result.warnings == ()


@pytest.mark.parametrize(
    ("unmapped", "mapped", "expected"),
    [
        (_TARTARIC, "O=C(O)[CH:1](O)[CH:2](O)C(=O)O", (1, 2, 1)),
        (
            "O=C(O)[C@H](O)C(O)C(=O)O",
            "O=C(O)[C@H:1](O)[CH:2](O)C(=O)O",
            (0, 1, 1),
        ),
    ],
)
def test_atom_maps_do_not_change_counts_or_cache_identity(
    toolkit: adapter.Toolkit,
    unmapped: str,
    mapped: str,
    expected: tuple[int, int, int],
) -> None:
    counter = adapter.RdkitStereochemistry()
    reference = counter.count_enantiomers(unmapped, policy=_POLICY)
    assert _counts(reference) == expected
    before = adapter._count_cached.cache_info()

    assert counter.count_enantiomers(mapped, policy=_POLICY) == reference
    assert adapter._count_cached.cache_info().hits == before.hits + 1


@pytest.mark.parametrize(
    ("implicit", "explicit", "expected"),
    [
        (_TARTARIC, "O=C(O)C([H])(O)C(O)C(=O)O", (1, 2, 1)),
        ("CC[C@@H](C)O", "CC[C@]([H])(O)C", (0, 1, 0)),
        ("C/C=C\\C", "[H]/C(C)=C/C", (0, 0, 1)),
    ],
)
def test_removable_hydrogen_preserves_counts_and_cache_identity(
    toolkit: adapter.Toolkit,
    implicit: str,
    explicit: str,
    expected: tuple[int, int, int],
) -> None:
    calculator = adapter.RdkitStereochemistry()
    reference = calculator.count_enantiomers(implicit, policy=_POLICY)
    assert _counts(reference) == expected
    before = adapter._count_cached.cache_info()

    assert calculator.count_enantiomers(explicit, policy=_POLICY) == reference
    assert adapter._count_cached.cache_info().hits == before.hits + 1


def test_isotopic_hydrogen_keeps_distinct_stereochemistry(
    toolkit: adapter.Toolkit,
) -> None:
    calculator = adapter.RdkitStereochemistry()
    assert _counts(calculator.count_enantiomers(_TARTARIC, policy=_POLICY)) == (1, 2, 1)
    before = adapter._count_cached.cache_info()

    result = calculator.count_enantiomers("O=C(O)C([2H])(O)C(O)C(=O)O", policy=_POLICY)
    assert _counts(result) == (2, 4, 0)
    assert adapter._count_cached.cache_info().misses == before.misses + 1


@pytest.mark.parametrize(
    ("smiles", "reason"),
    [
        ("C1CC(", "smiles_parse_failed"),
        ("CC[NH3+].[Cl-]", "multicomponent_input"),
        ("O=C(O)C(O)C(O)C(=O)O.O", "multicomponent_input"),
        ("CC(=O)NC1=CC=C(C=C1)O.CC(=O)OC1=CC=CC=C1C(=O)O", "multicomponent_input"),
        ("Cl[Pt@SP1](Cl)(N)N", "unsupported_stereochemistry"),
        ("CC=C=CC", "unsupported_stereochemistry"),
        ("CC=C=C=CC", "unsupported_stereochemistry"),
        ("CN=C=NC", "unsupported_stereochemistry"),
        ("C[C@H](C)C", "ambiguous_stereochemistry"),
        ("C[C@]([H])(C)C", "ambiguous_stereochemistry"),
        ("*CCO", "unsupported_query_structure"),
    ],
)
def test_invalid_or_unsupported_input_returns_null_counters(
    toolkit: adapter.Toolkit, smiles: str, reason: str
) -> None:
    result = adapter.RdkitStereochemistry().count_enantiomers(smiles, policy=_POLICY)
    assert result.status is StereochemistryStatus.INVALID_SMILES
    assert result.warnings == (reason,)
    assert _counts(result) == (None, None, None)


def test_absolute_cxsmiles_never_aliases_relative_groups_in_cache(
    toolkit: adapter.Toolkit,
) -> None:
    calculator = adapter.RdkitStereochemistry()
    absolute = calculator.count_enantiomers(f"{_R_BUTANOL} |a:2|", policy=_POLICY)
    assert _counts(absolute) == (0, 1, 0)
    before = adapter._count_cached.cache_info()
    for group in ("&1:2", "o1:2"):
        result = calculator.count_enantiomers(f"{_R_BUTANOL} |{group}|", policy=_POLICY)
        assert result.status is StereochemistryStatus.INVALID_SMILES
        assert result.warnings == ("unsupported_enhanced_stereo",)
        assert _counts(result) == (None, None, None)
    assert adapter._count_cached.cache_info() == before


def test_upper_bound_blocks_even_when_the_final_set_would_fit(
    toolkit: adapter.Toolkit,
) -> None:
    calculator = adapter.RdkitStereochemistry()
    limited = calculator.count_enantiomers(
        _TARTARIC, policy=replace(_POLICY, max_isomers_limit=3)
    )
    complete = calculator.count_enantiomers(
        _TARTARIC, policy=replace(_POLICY, max_isomers_limit=4)
    )
    assert limited.status is StereochemistryStatus.LIMIT_EXCEEDED
    assert limited.warnings == ("enumeration_upper_bound",)
    assert _counts(limited) == (None, None, None)
    assert _counts(complete) == (1, 2, 1)


def test_native_upper_bound_never_overflows_or_starts_enumeration(
    toolkit: adapter.Toolkit, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*args, **kwargs):
        pytest.fail("The native enumerator was called with an unrepresentable bound")

    monkeypatch.setattr(toolkit.enumeration, "StereoisomerEnumerator", forbidden)
    result = adapter.RdkitStereochemistry().count_enantiomers(
        "Br" + "C(Cl)" * 32 + "F",
        policy=replace(_POLICY, max_isomers_limit=2**40),
    )
    assert result.status is StereochemistryStatus.LIMIT_EXCEEDED
    assert _counts(result) == (None, None, None)


def test_bound_overrun_still_rejects_a_partial_native_result(
    toolkit: adapter.Toolkit, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Enumerator:
        def GetStereoisomerCount(self) -> int:
            return 1

        def __iter__(self):
            molecule = toolkit.chem.MolFromSmiles("CCO")
            return iter((molecule, molecule))

    monkeypatch.setattr(
        toolkit.enumeration, "StereoisomerEnumerator", lambda *args: _Enumerator()
    )
    result = adapter.RdkitStereochemistry().count_enantiomers(
        "CCO", policy=replace(_POLICY, max_isomers_limit=1)
    )
    assert result.warnings == ("enumeration_limit",)
    assert _counts(result) == (None, None, None)


def test_perception_ambiguity_and_parallel_operations_do_not_change_global_state(
    toolkit: adapter.Toolkit, monkeypatch: pytest.MonkeyPatch
) -> None:
    chem = toolkit.chem
    initial = chem.GetUseLegacyStereoPerception()
    original_setter = chem.SetUseLegacyStereoPerception

    def forbidden(_value: bool):
        pytest.fail("The adapter tried to change the process-wide perception flag")

    monkeypatch.setattr(chem, "SetUseLegacyStereoPerception", forbidden)
    calculator = adapter.RdkitStereochemistry()

    def run(smiles: str):
        result = calculator.count_enantiomers(smiles, policy=_POLICY)
        return result, chem.GetUseLegacyStereoPerception()

    try:
        original_setter(True)
        with ThreadPoolExecutor(max_workers=2) as pool:
            legacy, selected = pool.map(run, (_PSEUDO_UNASSIGNED, _PSEUDO_SELECTED))
        assert legacy[0].warnings == ("legacy_dependent_stereo",)
        assert _counts(legacy[0]) == (None, None, None)
        assert _counts(selected[0]) == (0, 0, 1)
        assert legacy[1] is True and selected[1] is True
        original_setter(False)
        modern, ambient = run(_PSEUDO_UNASSIGNED)
        assert _counts(modern) == (2, 4, 2)
        assert ambient is False
    finally:
        original_setter(initial)


def test_polycyclic_embedding_uses_configured_seed_and_failure_is_inconclusive(
    toolkit: adapter.Toolkit, monkeypatch: pytest.MonkeyPatch
) -> None:
    observed: list[tuple[int, int]] = []

    def embed(_molecule, params) -> int:
        observed.append((params.randomSeed, params.numThreads))
        return -1

    monkeypatch.setattr(toolkit.geometry, "EmbedMolecule", embed)
    calculator = adapter.RdkitStereochemistry()
    policy = replace(_POLICY, random_seed=71)
    single_cycle = calculator.count_enantiomers("c1ccccc1", policy=policy)
    polycyclic = calculator.count_enantiomers(_CAMPHOR_UNASSIGNED, policy=policy)
    always = calculator.count_enantiomers(
        "CCO", policy=replace(policy, try_embedding_mode=StereoEmbeddingMode.ALWAYS)
    )
    never = calculator.count_enantiomers(
        _CAMPHOR_UNASSIGNED,
        policy=replace(policy, try_embedding_mode=StereoEmbeddingMode.NEVER),
    )
    assert _counts(single_cycle) == (0, 0, 1)
    assert _counts(never) == (1, 2, 0)
    for result in (polycyclic, always):
        assert result.warnings == ("embedding_inconclusive",)
        assert _counts(result) == (None, None, None)
    assert observed == [(71, 1), (71, 1)]


def test_cache_separates_policy_controls_and_actual_toolkit_version(
    toolkit: adapter.Toolkit, monkeypatch: pytest.MonkeyPatch
) -> None:
    calculator = adapter.RdkitStereochemistry()
    first = calculator.count_enantiomers("CCO", policy=_POLICY)
    assert calculator.count_enantiomers("OCC", policy=_POLICY) is first
    assert adapter._count_cached.cache_info().hits == 1
    for changed in (
        replace(_POLICY, policy_version="2.0.0"),
        replace(_POLICY, random_seed=1),
        replace(_POLICY, max_isomers_limit=8),
        replace(_POLICY, try_embedding_mode=StereoEmbeddingMode.NEVER),
    ):
        assert calculator.count_enantiomers("CCO", policy=changed) is not first
    monkeypatch.setattr(
        adapter, "_load_rdkit", lambda: replace(toolkit, version="0.0.0-test")
    )
    assert calculator.count_enantiomers("CCO", policy=_POLICY) is not first
    info = adapter._count_cached.cache_info()
    assert (info.hits, info.misses, info.maxsize, info.currsize) == (1, 6, 256, 6)


def test_toolkit_runtime_errors_return_a_machine_readable_outcome(
    toolkit: adapter.Toolkit, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args, **kwargs):
        raise RuntimeError("Synthetic native failure")

    monkeypatch.setattr(toolkit.chem, "MolFromSmiles", fail)
    result = adapter.RdkitStereochemistry().count_enantiomers("CCO", policy=_POLICY)
    assert result.warnings == ("toolkit_calculation_error",)
    assert _counts(result) == (None, None, None)


def test_embedding_exception_is_inconclusive_without_partial_counters(
    toolkit: adapter.Toolkit, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args, **kwargs):
        raise RuntimeError("Synthetic embedding failure")

    monkeypatch.setattr(toolkit.geometry, "EmbedMolecule", fail)
    policy = replace(_POLICY, try_embedding_mode=StereoEmbeddingMode.ALWAYS)
    result = adapter.RdkitStereochemistry().count_enantiomers("CCO", policy=policy)
    assert result.warnings == ("embedding_inconclusive",)
    assert _counts(result) == (None, None, None)


def test_empty_native_iterator_abstains(
    toolkit: adapter.Toolkit, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _EmptyEnumerator:
        def GetStereoisomerCount(self) -> int:
            return 1

        def __iter__(self):
            return iter(())

    monkeypatch.setattr(
        toolkit.enumeration, "StereoisomerEnumerator", lambda *args: _EmptyEnumerator()
    )
    result = adapter.RdkitStereochemistry().count_enantiomers("CCO", policy=_POLICY)
    assert result.warnings == ("enumeration_inconclusive",)
    assert _counts(result) == (None, None, None)


def test_zero_upper_estimate_cannot_be_an_exact_zero(
    toolkit: adapter.Toolkit, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _ZeroEstimate:
        def GetStereoisomerCount(self) -> int:
            return 0

        def __iter__(self):
            pytest.fail("An invalid native estimate should stop enumeration")

    monkeypatch.setattr(
        toolkit.enumeration, "StereoisomerEnumerator", lambda *args: _ZeroEstimate()
    )
    result = adapter.RdkitStereochemistry().count_enantiomers("CCO", policy=_POLICY)
    assert result.warnings == ("enumeration_inconclusive",)
    assert _counts(result) == (None, None, None)


def test_partial_native_stereo_assignment_is_rejected(
    toolkit: adapter.Toolkit, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _UnassignedEnumerator:
        def GetStereoisomerCount(self) -> int:
            return 2

        def __iter__(self):
            return iter((toolkit.chem.MolFromSmiles("CC=CC"),))

    monkeypatch.setattr(
        toolkit.enumeration,
        "StereoisomerEnumerator",
        lambda *args: _UnassignedEnumerator(),
    )
    result = adapter.RdkitStereochemistry().count_enantiomers("CC=CC", policy=_POLICY)
    assert result.warnings == ("enumeration_inconclusive",)
    assert _counts(result) == (None, None, None)


def test_isomeric_key_cannot_drop_assigned_stereo(
    toolkit: adapter.Toolkit, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(adapter, "isomeric_key", lambda *_: "CC(O)CC")
    result = adapter.RdkitStereochemistry().count_enantiomers(
        _R_BUTANOL, policy=_POLICY
    )
    assert result.warnings == ("isomeric_key_inconclusive",)
    assert _counts(result) == (None, None, None)


def test_nonreciprocal_mirror_mapping_is_rejected(
    toolkit: adapter.Toolkit, monkeypatch: pytest.MonkeyPatch
) -> None:
    mirror = "O=C(O)[C@H](O)[C@@H](O)C(=O)O"
    monkeypatch.setattr(adapter, "_mirror_key", lambda *_: mirror)
    result = adapter.RdkitStereochemistry().count_enantiomers(_TARTARIC, policy=_POLICY)
    assert result.warnings == ("mirror_inconclusive",)
    assert _counts(result) == (None, None, None)


def test_changed_process_perception_is_neither_published_nor_cached(
    toolkit: adapter.Toolkit, monkeypatch: pytest.MonkeyPatch
) -> None:
    sequence = iter((True, False))
    monkeypatch.setattr(
        adapter.Toolkit, "uses_legacy_perception", lambda _: next(sequence)
    )
    calculator = adapter.RdkitStereochemistry()
    result = calculator.count_enantiomers("CCO", policy=_POLICY)
    assert result.warnings == ("stereo_perception_changed",)
    assert _counts(result) == (None, None, None)
    assert adapter._count_cached.cache_info().currsize == 0

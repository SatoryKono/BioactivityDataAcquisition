"""Run-scoped parent-structure service checks (PARENT-06).

The service projects nullable additive columns, routes stereochemistry
counting only to confirmed stereochemistry-safe parents, and never emits
quarantine verdicts: parent-only statuses cannot quarantine a record alone.
"""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import create_autospec

import pytest

from bioetl.application.core.normalization_fallbacks import (
    extract_parent_if_enabled,
)
from bioetl.application.core.parent_structure import (
    ParentService,
    is_stereo_safe_parent,
    project_parent_silver_records,
    resolve_stereo_input,
)
from bioetl.application.pipelines.chembl.molecule_transformer import (
    MoleculeTransformer,
)
from bioetl.domain.config.runtime import ParentStructurePolicy, StereoPolicy
from bioetl.domain.normalization.chemical_standardization_contract import (
    EnantiomerCountResult,
    StereochemistryStatus,
)
from bioetl.domain.normalization.parent_structure_columns import (
    PARENT_STRUCTURE_COLUMNS,
)
from bioetl.domain.normalization.parent_structure_contract import (
    ParentStructureResult,
    ParentStructureStatus,
)
from bioetl.domain.ports import LoggerPort, MetricsPort

pytestmark = pytest.mark.unit

_PARENT = ParentStructurePolicy(enabled=True)
_DISABLED_PARENT = ParentStructurePolicy()
_STEREO = StereoPolicy(enabled=True)


class _StubExtractor:
    """Return a canned parent decision for any input structure."""

    def __init__(self, result: ParentStructureResult) -> None:
        self._result = result
        self.seen: list[str] = []

    def extract_parent(
        self, smiles: str, /, *, policy: ParentStructurePolicy
    ) -> ParentStructureResult:
        """Record the input and return the canned decision."""
        self.seen.append(smiles)
        assert policy.enabled
        return self._result


class _StubCalculator:
    """Return canned enantiomer counts for any input structure."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, str]] = []

    def count_enantiomers(
        self, smiles: str, /, *, policy: StereoPolicy
    ) -> EnantiomerCountResult:
        """Record the input and return achiral counts."""
        assert policy.enabled
        return EnantiomerCountResult(
            status=StereochemistryStatus.ACHIRAL,
            policy_version=policy.policy_version,
            enantiomer_pairs=0,
            chiral_isomers=0,
            achiral_isomers=1,
        )


def _cleaned() -> ParentStructureResult:
    """Build a published cleaned parent with an audited removal."""
    from bioetl.domain.normalization.parent_structure_contract import RemovedFragment

    return ParentStructureResult(
        status=ParentStructureStatus.CLEANED,
        policy_version="1.0.0",
        parent_isomeric_smiles="CC(=O)O",
        parent_canonical_smiles="CC(=O)O",
        parent_inchi="InChI=1S/C2H4O2/c1-2(3)4/h1H3,(H,3,4)",
        parent_inchi_key="QTBSBXVTEAMEQO-UHFFFAOYSA-N",
        removed_counterions=(RemovedFragment(name="Sodium", multiplicity=1),),
        removed_water_count=0,
        was_neutralized=True,
        dictionary_version="1.0.0",
        audit_source="fragment-catalog+uncharger",
    )


def _mixture() -> ParentStructureResult:
    """Build an ambiguous mixture with null identifiers and a reason."""
    return ParentStructureResult(
        status=ParentStructureStatus.MIXTURE_PRESERVED,
        policy_version="1.0.0",
        warnings=("multiple_api_candidates_preserved",),
        dictionary_version="1.0.0",
        audit_source="fragment-catalog+uncharger",
    )


def _and_or_parent() -> ParentStructureResult:
    """Build a published parent that keeps an explicit AND/OR group."""
    return ParentStructureResult(
        status=ParentStructureStatus.UNCHANGED,
        policy_version="1.0.0",
        parent_isomeric_smiles="C[C@H](N)C(=O)O |&1:1|",
        parent_canonical_smiles="C[C@H](N)C(=O)O |&1:1|",
        removed_water_count=0,
        was_neutralized=False,
        dictionary_version="1.0.0",
        audit_source="fragment-catalog+uncharger",
    )


def test_disabled_policy_extracts_nothing() -> None:
    """An opt-out run returns null without calling the extractor."""
    extractor = _StubExtractor(_cleaned())
    assert (
        extract_parent_if_enabled("CCN", policy=_DISABLED_PARENT, extractor=extractor)
        is None
    )
    assert extractor.seen == []


def test_missing_structure_is_reported_without_a_parent() -> None:
    """A blank structure reports missing input instead of extracting."""
    extractor = _StubExtractor(_cleaned())
    result = extract_parent_if_enabled("   ", policy=_PARENT, extractor=extractor)
    assert result is not None
    assert result.status is ParentStructureStatus.MISSING_STRUCTURE
    assert result.parent_isomeric_smiles is None
    assert extractor.seen == []


def test_cleaned_parent_projects_nullable_additive_columns() -> None:
    """A cleaned parent projects every declared column with an audit trail."""
    service = ParentService(_PARENT, _StubExtractor(_cleaned()))
    fields = service.record_parent_fields(
        standardized="CC(=O)O.[Na]",
        fallback="CC(=O)O.[Na]",
        fallback_source="canonical_smiles",
    )
    assert set(fields) == set(PARENT_STRUCTURE_COLUMNS)
    assert fields["parent_isomeric_smiles"] == "CC(=O)O"
    assert fields["parent_status"] == "cleaned"
    assert fields["parent_removed_counterions"] == [
        {"name": "Sodium", "multiplicity": 1}
    ]
    assert fields["parent_removed_water_count"] == 0
    assert fields["parent_was_neutralized"] is True
    assert fields["parent_input_source"] == "standardized_isomeric_smiles"
    assert "quarantine" not in fields


def test_ambiguous_parent_keeps_identifiers_null_with_a_reason() -> None:
    """Ambiguity keeps identifiers null; counters stay null with a reason."""
    service = ParentService(_PARENT, _StubExtractor(_mixture()))
    fields = service.record_parent_fields(
        standardized="c1ccccc1O.CC(=O)O",
        fallback=None,
        fallback_source="canonical_smiles",
    )
    assert fields["parent_status"] == "mixture_preserved"
    assert fields["parent_isomeric_smiles"] is None
    assert fields["parent_canonical_smiles"] is None
    assert fields["parent_inchi"] is None
    assert fields["parent_inchi_key"] is None
    assert fields["parent_removed_water_count"] is None
    assert fields["parent_was_neutralized"] is None
    assert fields["parent_warnings"] == ["multiple_api_candidates_preserved"]


def test_parent_only_statuses_never_quarantine() -> None:
    """Parent-only outcomes emit no quarantine verdict on their own."""
    for result in (
        _cleaned(),
        _mixture(),
        ParentStructureResult(
            status=ParentStructureStatus.NON_PHARMACEUTICAL_COUNTERION,
            policy_version="1.0.0",
            parent_isomeric_smiles="CCN",
            parent_canonical_smiles="CCN",
            removed_water_count=0,
            dictionary_version="1.0.0",
            audit_source="fragment-catalog+uncharger",
        ),
        ParentStructureResult(
            status=ParentStructureStatus.TOOLKIT_UNAVAILABLE,
            policy_version="1.0.0",
            warnings=("toolkit_unavailable",),
            toolkit_available=False,
        ),
    ):
        fields = ParentService.project(result, "standardized_isomeric_smiles")
        assert not {key for key in fields if "quarantine" in key}


def test_stereo_safe_parent_routes_counting_to_the_parent() -> None:
    """Counting runs on a confirmed parent and labels its provenance."""
    smiles, source = resolve_stereo_input(
        standardized="CC(=O)O.[Na]",
        fallback="CC(=O)O.[Na]",
        fallback_source="canonical_smiles",
        parent=_cleaned(),
    )
    assert smiles == "CC(=O)O"
    assert source == "parent_isomeric_smiles"
    assert is_stereo_safe_parent(_cleaned())


def test_mixture_falls_back_to_the_standardized_structure() -> None:
    """A mixture never becomes an unambiguous isomer for counting."""
    smiles, source = resolve_stereo_input(
        standardized="c1ccccc1O.CC(=O)O",
        fallback="c1ccccc1O.CC(=O)O",
        fallback_source="canonical_smiles",
        parent=_mixture(),
    )
    assert smiles == "c1ccccc1O.CC(=O)O"
    assert source == "standardized_isomeric_smiles"
    assert not is_stereo_safe_parent(_mixture())


def test_and_or_group_never_becomes_an_unambiguous_isomer() -> None:
    """An AND/OR parent is published but stays out of the counting input."""
    smiles, source = resolve_stereo_input(
        standardized="C[C@H](N)C(=O)O |&1:1|",
        fallback=None,
        fallback_source="canonical_smiles",
        parent=_and_or_parent(),
    )
    assert smiles == "C[C@H](N)C(=O)O |&1:1|"
    assert source == "standardized_isomeric_smiles"
    assert not is_stereo_safe_parent(_and_or_parent())


def test_four_flag_combinations_cover_joint_acceptance() -> None:
    """Both flags off keep base values; parent-only audits without counters."""
    from bioetl.application.core.stereochemistry import StereochemistryService

    business_data = {
        "canonical_smiles": "CC(=O)O.[Na]",
        "molecule_structures": '{"standardized_isomeric_smiles": "CC(=O)O.[Na]"}',
    }

    def enrich(
        *, parent: bool, stereo: bool, extractor: _StubExtractor | None = None
    ) -> dict:
        transformer = MoleculeTransformer.__new__(MoleculeTransformer)
        if parent:
            assert extractor is not None
            transformer.configure_parent(ParentService(_PARENT, extractor))
        if stereo:
            transformer.configure_stereochemistry(
                StereochemistryService(_STEREO, _StubCalculator())
            )
        return transformer._enrich_normalized_business_data(
            None, 0, dict(business_data)
        )

    both_off = enrich(parent=False, stereo=False)
    assert both_off == business_data

    stereo_only = enrich(parent=False, stereo=True)
    assert stereo_only["stereochemistry_input_source"] == "standardized_isomeric_smiles"
    assert "parent_status" not in stereo_only

    parent_only = enrich(
        parent=True, stereo=False, extractor=_StubExtractor(_cleaned())
    )
    assert parent_only["parent_status"] == "cleaned"
    assert "enantiomer_pairs" not in parent_only

    both_on = enrich(parent=True, stereo=True, extractor=_StubExtractor(_cleaned()))
    assert both_on["parent_status"] == "cleaned"
    assert both_on["stereochemistry_input_source"] == "parent_isomeric_smiles"

    ambiguous = enrich(parent=True, stereo=True, extractor=_StubExtractor(_mixture()))
    assert ambiguous["parent_status"] == "mixture_preserved"
    assert ambiguous["stereochemistry_input_source"] == "standardized_isomeric_smiles"
    assert ambiguous["parent_isomeric_smiles"] is None


def test_projection_keeps_records_without_a_data_schema() -> None:
    """Without a data schema the projection keeps every record untouched."""
    from types import SimpleNamespace

    records = [{**dict.fromkeys(PARENT_STRUCTURE_COLUMNS), "extra": 1}]
    schema = SimpleNamespace(names=[*PARENT_STRUCTURE_COLUMNS])
    assert project_parent_silver_records(records, schema, None) == records


def test_projection_drops_undeclared_fields_outside_the_physical_schema() -> None:
    """Declared silver groups outside the physical schema do not persist."""
    from types import SimpleNamespace

    records = [{**dict.fromkeys(PARENT_STRUCTURE_COLUMNS, 1), "extra": 1}]

    class _Group:
        fields = ["extra"]

    class _DataSchema:
        def get_layer_groups(self, _layer: str) -> list[_Group]:
            return [_Group()]

    schema = SimpleNamespace(names=[*PARENT_STRUCTURE_COLUMNS])
    assert project_parent_silver_records(records, schema, _DataSchema()) == [
        dict.fromkeys(PARENT_STRUCTURE_COLUMNS, 1)
    ]


def test_parent_telemetry_carries_no_structures() -> None:
    """Warnings and labels carry provenance, never SMILES payloads."""
    metrics = create_autospec(MetricsPort, instance=True)
    logger = create_autospec(LoggerPort, instance=True)
    from bioetl.application.observability.parent_structure_telemetry import (
        ParentStructureTelemetryRecorder,
    )

    telemetry = ParentStructureTelemetryRecorder(
        provider="chembl", metrics=metrics, logger=logger, policy=_PARENT
    )
    telemetry.stage_record(index=0, status="cleaned", duration_seconds=0.1)
    telemetry.log_warnings(
        status="cleaned",
        policy_version="1.0.0",
        warnings=("counterion_removed_after_charge_confirmation",),
        input_source="standardized_isomeric_smiles",
    )
    for call in logger.warning.call_args_list:
        assert "CC(=O)O" not in str(call)
    metrics.increment_counter.assert_not_called()


def test_no_parent_decision_preserves_absence_in_projection_and_counting() -> None:
    assert ParentService.project(None, None) == {}
    assert not is_stereo_safe_parent(None)


def test_parent_with_lost_stereochemistry_is_not_a_counting_input() -> None:
    parent = replace(_cleaned(), warnings=("stereo_lost_during_neutralization",))

    assert not is_stereo_safe_parent(parent)
    assert resolve_stereo_input(
        standardized="CCO",
        fallback=None,
        fallback_source="canonical_smiles",
        parent=parent,
    ) == ("CCO", "standardized_isomeric_smiles")

"""Factory checks for the opt-in parent-structure service (PARENT-06)."""

from __future__ import annotations

from unittest.mock import create_autospec
from uuid import UUID

import pytest
from prometheus_client import REGISTRY

from bioetl.application.core.parent_structure import ParentService
from bioetl.application.observability.parent_structure_telemetry import (
    PARENT_BATCH_DURATION_METRIC,
    PARENT_RECORDS_METRIC,
    PARENT_STATE_EVENTS_METRIC,
)
from bioetl.composition.factories.transformer_dependencies import (
    COMPOUND_STEREOCHEMISTRY_PIPELINES,
    build_parent_service,
)
from bioetl.domain.config.runtime import ParentStructurePolicy
from bioetl.domain.normalization.parent_fragments import ParentFragmentCatalog
from bioetl.domain.normalization.parent_structure_contract import ParentStructureStatus
from bioetl.domain.ports import MetricsPort
from bioetl.domain.types import BatchID
from bioetl.infrastructure.observability.prometheus_metric_registries import (
    COUNTERS,
    HISTOGRAMS,
)
from bioetl.infrastructure.observability.prometheus_metrics import PrometheusMetrics

pytestmark = pytest.mark.unit

_CATALOG = ParentFragmentCatalog(version="1.0.0", sha256="a" * 64, entries=())


@pytest.fixture
def parent_metrics(monkeypatch: pytest.MonkeyPatch) -> PrometheusMetrics:
    """Preserve the real metric definitions without leaking test label series."""
    for collector in (
        COUNTERS[PARENT_STATE_EVENTS_METRIC],
        COUNTERS[PARENT_RECORDS_METRIC],
        HISTOGRAMS[PARENT_BATCH_DURATION_METRIC],
    ):
        monkeypatch.setattr(collector, "_metrics", {})
    return PrometheusMetrics()


def test_parent_applies_to_the_compound_pipelines() -> None:
    """ChEMBL molecules and PubChem compounds share the parent scope."""
    assert COMPOUND_STEREOCHEMISTRY_PIPELINES == {"chembl_molecule", "pubchem_compound"}


def test_disabled_policy_builds_no_service() -> None:
    """An opt-out run keeps production without a parent service."""
    metrics = create_autospec(MetricsPort, instance=True)
    assert (
        build_parent_service(
            provider="chembl",
            pipeline_name="chembl_molecule",
            policy=ParentStructurePolicy(),
            catalog=_CATALOG,
            metrics=metrics,
        )
        is None
    )


@pytest.mark.parametrize(
    ("provider", "pipeline"),
    [("chembl", "chembl_molecule"), ("pubchem", "pubchem_compound")],
)
@pytest.mark.parametrize(
    ("enabled", "catalog", "expected_service"),
    [(False, _CATALOG, False), (True, None, False), (True, _CATALOG, True)],
)
def test_compound_parent_factory_emits_to_prometheus(
    provider: str,
    pipeline: str,
    enabled: bool,
    catalog: ParentFragmentCatalog | None,
    expected_service: bool,
    parent_metrics: PrometheusMetrics,
) -> None:
    """The real adapter accepts state signals from each factory branch."""
    service = build_parent_service(
        provider=provider,
        pipeline_name=pipeline,
        policy=ParentStructurePolicy(enabled=enabled),
        catalog=catalog,
        metrics=parent_metrics,
    )
    assert isinstance(service, ParentService) is expected_service


def test_registered_parent_metrics_are_emitted_once_per_batch(
    parent_metrics: PrometheusMetrics,
) -> None:
    service = build_parent_service(
        provider="chembl",
        pipeline_name="chembl_molecule",
        policy=ParentStructurePolicy(enabled=True),
        catalog=_CATALOG,
        metrics=parent_metrics,
    )
    assert service is not None and service.telemetry is not None
    labels = {"provider": "chembl"}
    duration_count = f"{PARENT_BATCH_DURATION_METRIC}_count"
    before_batches = REGISTRY.get_sample_value(duration_count, labels) or 0
    before = {}
    for index, status in enumerate(ParentStructureStatus):
        record_labels = {**labels, "status": status.value}
        before[status] = (
            REGISTRY.get_sample_value(PARENT_RECORDS_METRIC, record_labels) or 0
        )
        service.telemetry.stage_record(
            index=index, status=status.value, duration_seconds=0.25
        )
    batch_id = BatchID(UUID(int=1))
    service.telemetry.commit_batch(batch_id)
    service.telemetry.commit_batch(batch_id)
    for status, count in before.items():
        assert (
            REGISTRY.get_sample_value(
                PARENT_RECORDS_METRIC, {**labels, "status": status.value}
            )
            == count + 1
        )
    assert REGISTRY.get_sample_value(duration_count, labels) == before_batches + 1


def test_non_compound_pipeline_builds_no_service() -> None:
    """Pipelines outside the compound scope never get a parent service."""
    assert (
        build_parent_service(
            provider="chembl",
            pipeline_name="chembl_activity",
            policy=ParentStructurePolicy(enabled=True),
            catalog=_CATALOG,
            metrics=None,
        )
        is None
    )


def test_missing_catalog_builds_no_service() -> None:
    """An enabled policy without a pinned catalog degrades to no service."""
    metrics = create_autospec(MetricsPort, instance=True)
    assert (
        build_parent_service(
            provider="chembl",
            pipeline_name="chembl_molecule",
            policy=ParentStructurePolicy(enabled=True),
            catalog=None,
            metrics=metrics,
        )
        is None
    )


def test_enabled_policy_with_catalog_builds_a_service() -> None:
    """An opt-in run with a pinned catalog gets an audited parent service."""
    service = build_parent_service(
        provider="pubchem",
        pipeline_name="pubchem_compound",
        policy=ParentStructurePolicy(enabled=True),
        catalog=_CATALOG,
        metrics=None,
    )
    assert isinstance(service, ParentService)
    assert service.policy.enabled is True


def test_builder_parent_opt_in_defaults_off() -> None:
    """The builder keeps the parent seam present but production untouched."""
    from bioetl.composition.factories.pipeline.transformer_builder import (
        TransformerBuilder,
    )

    builder = TransformerBuilder(
        provider="chembl",
        pipeline_name="chembl_molecule",
        entity_type_extractor=lambda _name: None,
    )
    assert builder.parent_execution is None
    assert builder.stereochemistry is None


def test_parent_columns_never_overlap_stereo_or_identity() -> None:
    """Parent columns stay additive: no shared names with stereochemistry."""
    from bioetl.domain.normalization.chemical_standardization_contract import (
        STEREOCHEMISTRY_COLUMNS,
    )
    from bioetl.domain.normalization.parent_structure_columns import (
        PARENT_STRUCTURE_COLUMNS,
    )

    assert set(PARENT_STRUCTURE_COLUMNS).isdisjoint(STEREOCHEMISTRY_COLUMNS)


def test_builder_identity_excludes_parent_columns_from_content_hash() -> None:
    """PARENT on/off must keep the same content_hash for one business record."""
    from types import SimpleNamespace

    from bioetl.composition.factories.pipeline.transformer_builder import (
        TransformerBuilder,
    )
    from bioetl.domain.normalization.parent_structure_columns import (
        PARENT_STRUCTURE_COLUMNS,
    )

    yaml_config = SimpleNamespace(
        content_hash_policy=None,
        content_hash=SimpleNamespace(include=[], exclude=[]),
    )
    builder = TransformerBuilder(
        provider="chembl",
        pipeline_name="chembl_molecule",
        entity_type_extractor=lambda _name: None,
    )
    identity = builder._build_identity_service(
        yaml_config,  # type: ignore[arg-type]
        stereochemistry_enabled=False,
    )
    assert set(PARENT_STRUCTURE_COLUMNS).issubset(
        identity._content_hash_exclude_fields or set()
    )
    base = {"canonical_smiles": "CC(=O)O.[Na]", "pref_name": "acetate"}
    parented = {
        **base,
        "parent_status": "cleaned",
        "parent_inchi_key": "AAAAAAAAAAAAA-AAAAAAAAAA-A",
        "parent_audit_source": "policy",
    }
    assert identity.compute_content_hash(
        "chembl", base
    ) == identity.compute_content_hash("chembl", parented)

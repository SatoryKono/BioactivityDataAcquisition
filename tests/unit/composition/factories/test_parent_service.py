"""Factory checks for the opt-in parent-structure service (PARENT-06)."""

from __future__ import annotations

from unittest.mock import create_autospec

import pytest

from bioetl.application.core.parent_structure import ParentService
from bioetl.composition.factories.transformer_dependencies import (
    COMPOUND_STEREOCHEMISTRY_PIPELINES,
    build_parent_service,
)
from bioetl.domain.config.runtime import ParentStructurePolicy
from bioetl.domain.normalization.parent_fragments import ParentFragmentCatalog
from bioetl.domain.ports import MetricsPort

pytestmark = pytest.mark.unit

_CATALOG = ParentFragmentCatalog(version="1.0.0", sha256="a" * 64, entries=())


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
    assert builder.parent_policy is None
    assert builder.parent_catalog is None
    assert builder.stereochemistry is None


def test_parent_columns_never_overlap_stereo_or_identity() -> None:
    """Parent columns stay additive: no shared names with stereochemistry."""
    from bioetl.domain.normalization.chemical_standardization_contract import (
        STEREOCHEMISTRY_COLUMNS,
    )
    from bioetl.domain.normalization.parent_structure_contract import (
        PARENT_STRUCTURE_COLUMNS,
    )

    assert set(PARENT_STRUCTURE_COLUMNS).isdisjoint(STEREOCHEMISTRY_COLUMNS)

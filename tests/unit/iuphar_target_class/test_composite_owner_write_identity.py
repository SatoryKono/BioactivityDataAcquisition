"""Composite owner writes must bind prefixed and excluded ChEMBL identity."""

from __future__ import annotations

import pytest

import polars as pl

from bioetl.application.composite.helpers.target_classification_values import (
    materialize_v40_target_identity,
)
from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.normalization.target_owner_projection import project_owner
from bioetl.domain.normalization.target_owner_qualification import (
    _owner_qualification_rows,
)
from bioetl.infrastructure.adapters.iuphar import IupharTargetClassificationAdapter
from bioetl.infrastructure.adapters.iuphar.candidate_cascade import (
    load_candidate_cascade,
)
from bioetl.infrastructure.adapters.iuphar.ec_projection import prepare_ec_input
from bioetl.infrastructure.adapters.iuphar.target_owner_human_admission import (
    human_owner_qualification,
)
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile
from tests.unit.iuphar_target_class.test_owner_admission_runtime import (
    _operation_fixture,
)
from tests.unit.iuphar_target_class.test_owner_rf003_qualification import (
    _forms,
    _reviews,
)
from tests.unit.iuphar_target_class.test_rf003_cascade_integration_15153 import (
    _CANDIDATE,
    _TIME,
    _form_business,
    _overlap_ids,
)
from tests.unit.iuphar_target_class.test_target_candidate_policy import (
    policy as policy,
    review as review,
)

pytestmark = pytest.mark.unit

_LAYER = "composite_silver_classification_projection"
_IDENTITY = (
    "entity_id",
    "target_id",
    "target_type",
    "taxonomy_id",
    "primary_component_id",
    "target_components",
    "component_descriptions",
    "component_accessions",
)


def _joined_write_row(result: dict[str, object]) -> dict[str, object]:
    joined = {
        f"chembl.target.{key}": value
        for key, value in result.items()
        if key in _IDENTITY or key.startswith("target_") or key in result
    }
    for key, value in result.items():
        if key not in _IDENTITY:
            joined[key] = value
    joined.pop("target_id", None)
    joined.pop("chembl.target.target_components", None)
    for key in _IDENTITY:
        if key != "target_id":
            joined.pop(key, None)
    return joined


def test_composite_owner_write_accepts_prefixed_identity_after_component_drop(
    policy, review
):
    prior, auth, original = _operation_fixture(review, "SYNC_WORKING_SUBCLASS")
    target = prior.request.target_id
    with _owner_qualification_rows({target: auth}):
        delta = project_owner(prior, original, policy, composite=True)
        assert delta
        result = {**original, **delta}
        assert valid_effective_subclasses(
            result,
            projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
            owner_layer=_LAYER,
        )
        joined = _joined_write_row(result)
        assert "target_id" not in joined
        assert "entity_id" not in joined
        assert "target_components" not in joined
        assert "chembl.target.target_components" not in joined
        assert valid_effective_subclasses(
            joined,
            projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
            owner_layer=_LAYER,
        )
        stale = {**joined, "chembl.target.entity_id": "chembl:FOREIGN"}
        assert not valid_effective_subclasses(
            stale,
            projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
            owner_layer=_LAYER,
        )
        disagreed = {
            **joined,
            "entity_id": result["entity_id"],
            "chembl.target.entity_id": "chembl:FOREIGN",
        }
        assert not valid_effective_subclasses(
            disagreed,
            projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
            owner_layer=_LAYER,
        )


def test_composite_unchanged_owner_restores_qualified_evidence_alias():
    profile = load_review_profile()
    candidate = load_candidate_cascade(_CANDIDATE, profile)
    adapter = IupharTargetClassificationAdapter(
        profile,
        table_contract="4.0.0",
        joined_ec_sources=True,
        candidate_cascade=candidate,
    )
    policy, raw, _reviews_by_id = _reviews()
    forms = _forms()
    target = _overlap_ids()[0]
    business = prepare_ec_input(_form_business(forms[target]), joined=True)
    fields = target_classification_fields_for_version("4.0.0")
    with human_owner_qualification(raw, policy):
        projection = adapter.classify_record(
            business, input_row_id=target, run_id="composite-hold", run_started_at=_TIME
        ).projection
        result = {**business, **projection}
        accepted = {name: projection.get(name) for name in fields}
        joined = _joined_write_row(result)
        assert (
            joined["chembl.target.target_subclass_evidence"]
            == projection["target_subclass_evidence"]
        )
        assert valid_effective_subclasses(
            joined,
            accepted=accepted,
            projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
            owner_layer=_LAYER,
        )
        stale = {
            **joined,
            "chembl.target.target_subclass_evidence": "stale-owner-alias",
        }
        assert not valid_effective_subclasses(
            stale,
            accepted=accepted,
            projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
            owner_layer=_LAYER,
        )
        nulled = {
            **joined,
            "taxonomy_id": None,
            "chembl.target.taxonomy_id": result["taxonomy_id"],
        }
        assert valid_effective_subclasses(
            nulled,
            accepted=accepted,
            projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
            owner_layer=_LAYER,
        )
        disagreed = {
            **nulled,
            "taxonomy_id": "1",
        }
        assert not valid_effective_subclasses(
            disagreed,
            accepted=accepted,
            projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
            owner_layer=_LAYER,
        )


def test_v40_identity_fills_null_canonical_taxonomy_from_seed_alias():
    frame = pl.DataFrame(
        {
            "target_id": ["CHEMBL6066440"],
            "chembl.target.target_id": ["CHEMBL6066440"],
            "taxonomy_id": [None],
            "chembl.target.taxonomy_id": [9606],
            "chembl.target.target_type": ["SINGLE PROTEIN"],
        }
    )
    filled = materialize_v40_target_identity(frame)
    assert filled["taxonomy_id"].to_list() == [9606]
    assert filled["target_type"].to_list() == ["SINGLE PROTEIN"]
    kept = materialize_v40_target_identity(
        filled.with_columns(pl.lit(10090).alias("taxonomy_id"))
    )
    assert kept["taxonomy_id"].to_list() == [10090]


def test_standalone_owner_write_still_requires_unprefixed_identity(policy, review):
    prior, auth, original = _operation_fixture(review, "SYNC_WORKING_SUBCLASS")
    target = prior.request.target_id
    with _owner_qualification_rows({target: auth}):
        delta = project_owner(prior, original, policy, composite=False)
        assert delta
        result = {**original, **delta}
        missing = dict(result)
        missing.pop("target_components")
        assert not valid_effective_subclasses(
            missing,
            projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
            owner_layer="target_silver",
        )

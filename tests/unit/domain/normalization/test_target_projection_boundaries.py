"""Reject unbound component, review and classification data at projection boundaries."""

from __future__ import annotations

import json
from unittest.mock import Mock

import pytest

from bioetl.domain.normalization import target_working_subclass_sync as sync
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v35_normalization_profile,
)
from bioetl.domain.normalization.target_candidate_correction import validate_binding
from bioetl.domain.normalization.target_classification_correction_contract import (
    CandidateCorrection,
)
from bioetl.domain.normalization.target_composite_gold_validation import (
    _component_fields,
    valid_projected_effective_subclasses,
)
from bioetl.domain.normalization.target_curated_membership import valid_curated
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
    scoped_family_subclasses,
)
from bioetl.domain.normalization.target_family_subclass_catalog import (
    FAMILY_SUBCLASS_RELEASE,
    FAMILY_SUBCLASS_SNAPSHOT,
    _family_projection,
)
from bioetl.domain.normalization.target_subclass_reviews import (
    SubclassReview,
    reviewed_working_subclass,
)

pytestmark = pytest.mark.unit


def test_blank_component_form_cannot_bind_owner_request() -> None:
    request = Mock(spec=CandidateCorrection, accession="P30556")
    row = {"target_components": "{}", "component_descriptions": "  "}
    with pytest.raises(ValueError, match="Owner registry identity mismatch"):
        validate_binding(request, row)


def test_accession_scope_accepts_tuples_and_rejects_malformed_array() -> None:
    assert sync.consistent_accessions({"component_accessions": ("P30556",)}, "P30556")
    assert not sync.consistent_accessions(
        {"component_accessions": '["P30556"'}, "P30556"
    )


def test_incomplete_observation_cannot_supply_projected_component_fields() -> None:
    assert not _component_fields(
        {"entity": "SINGLE PROTEIN", "accession": "P30556", "taxon": 9606}
    )


def test_reviews_must_bind_the_same_target_and_use_a_curated_label() -> None:
    assert not valid_curated({"target_id": "CHEMBL263"}, {"target_id": "CHEMBL227"})
    assert reviewed_working_subclass({"target_id": 227}, "Receptor") is None
    review = SubclassReview("P30556", "132", "9606", "unreviewed", ())
    assert _family_projection({}, {}, review) == {}


def test_unbound_or_ambiguous_transporter_paths_cannot_vote() -> None:
    working = {
        "provider_target_id": "1",
        "profile_sha256": "a" * 64,
        "snapshot_id": FAMILY_SUBCLASS_SNAPSHOT,
        "release": FAMILY_SUBCLASS_RELEASE,
        "provider_payload_sha256": "b" * 64,
        "scope": "target",
        "entity": "SINGLE PROTEIN",
        "taxon": "9606",
        "component_id": "132",
        "accession": "P30556",
    }
    row = {
        "iuphar_target_id": "1",
        "target_class_profile_sha256": working["profile_sha256"],
        "iuphar_match_status": "matched",
        "iuphar_annotation_status": "complete",
        "effective_class": "Transporter",
        "iuphar_family_ids": '["leaf"]',
        "iuphar_family_paths": json.dumps(
            [
                None,
                {"family_id": "other", "root_to_leaf": ["136", "other"]},
                {"family_id": "leaf", "root_to_leaf": ["136", "other"]},
                {"family_id": "leaf", "root_to_leaf": ["136", "863", "leaf"]},
            ]
        ),
    }
    assert scoped_family_subclasses(row, working) == ()
    row["iuphar_family_paths"] = json.dumps(
        [{"family_id": "leaf", "root_to_leaf": ["136", "leaf"]}]
    )
    (family,) = scoped_family_subclasses(row, working)
    assert family.label == "ABC"


@pytest.mark.parametrize(
    "marker", [None, {"prior_subclass_evidence": '{"owner_admission":{}}'}]
)
def test_sealed_annotations_require_ordinary_prior_evidence(marker: object) -> None:
    layer = "target_gold"
    row: dict[str, object] = dict.fromkeys(sync._required_sealed_fields({}, layer))
    row.update(
        target_id="CHEMBL227",
        taxonomy_id=9606,
        target_subclass_evidence=json.dumps(
            {"accession": "P30556", "owner_review_disposition": marker}
        ),
    )
    token = sync._SEALED.set((layer, {"CHEMBL227": row}))
    try:
        assert sync.matches_working_sync(row, layer=layer)
        assert not sync.matches_working_sync(row, layer="target_silver")
        assert (
            sync.owner_validation_input(row, None, layer=layer, allow_unchanged=False)
            is None
        )
        assert not valid_projected_effective_subclasses(
            row, projection_version=EFFECTIVE_SUBCLASS_V4_VERSION, owner_layer=layer
        )
    finally:
        sync._SEALED.reset(token)


def test_malformed_write_seal_is_rejected_during_gold_validation() -> None:
    row = {
        "target_id": "CHEMBL227",
        "target_subclass_evidence": '{"owner_review_disposition":{}}',
    }
    token = sync._SEALED.set(
        ("target_gold", {"CHEMBL227": {"target_subclass_evidence": "["}})
    )
    try:
        assert not valid_projected_effective_subclasses(
            row, projection_version=EFFECTIVE_SUBCLASS_V4_VERSION
        )
    finally:
        sync._SEALED.reset(token)


def test_target_profile_canonicalizes_ec_groups_and_rejects_duplicates() -> None:
    normalize = (
        target_v35_normalization_profile()
        .field_rules["ec_top_level_categories"]
        .normalizer
    )
    assert normalize("[1, 2]") == "[1,2]"
    with pytest.raises(ValueError, match="invalid EC classification field"):
        normalize("[1,1]")

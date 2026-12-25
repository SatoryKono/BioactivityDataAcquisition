"""V40 owner rows must pass schema DQ and candidate write-gate replay."""

from __future__ import annotations

import json
from dataclasses import fields, replace
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import polars as pl
import pytest

from bioetl.application.composite.helpers import target_classification_stage as stages
from bioetl.application.services.target_runtime.classification import (
    TargetClassificationRunState,
)
from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_classification_correction import (
    CandidateCorrection,
)
from bioetl.domain.normalization.target_owner_qualification import (
    OwnerAuthorization,
    _owner_qualification_rows,
)
from bioetl.domain.normalization.target_owner_review import OwnerReview
from bioetl.domain.normalization.target_subclass_decision import valid_subclass_decision
from bioetl.domain.schemas.chembl.target import TargetSchemaV40
from bioetl.infrastructure.adapters.iuphar import IupharTargetClassificationAdapter
from bioetl.infrastructure.adapters.iuphar.candidate_cascade import (
    load_candidate_cascade,
)
from tests.unit.iuphar_target_class._owner_signed_review_fixtures import _ROLES, _sha
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile
from tests.unit.iuphar_target_class.test_enzyme_subclasses import _protein
from tests.unit.iuphar_target_class.test_target_candidate_policy import (
    policy as policy,
    review as review,
)

pytestmark = pytest.mark.unit

_RUN = "3b7ed7fc-6377-47c3-b266-8e5e13de3f75"
_STARTED = "2026-12-22T00:00:00+00:00"


def _business() -> dict[str, object]:
    business = _protein(
        "CHEMBL980016", "Q00006", 9016, "Synthetic enzyme", ("1.1.1.34", "7.1.1.1")
    )
    business["target_components"] = json.dumps(business["target_components"][0])
    business["component_accessions"] = json.dumps(business["component_accessions"])
    business["component_descriptions"] = json.dumps(["Synthetic enzyme"])
    return business


def _adapter_and_review(review_fixture, business, base):
    profile = load_review_profile()
    cascade = load_candidate_cascade(Path("configs/reference/iuphar"), profile)
    row_id = str(business["target_id"])
    initial, _ = review_fixture
    req = CandidateCorrection(
        **{f.name: getattr(initial, f.name) for f in fields(CandidateCorrection)}
    )
    labels = frozenset(json.loads(str(base["effective_subclasses"])))
    req = replace(
        req,
        target_id=row_id,
        entity_id=f"chembl:{row_id}",
        component_id="9016",
        accession="Q00006",
        form_sha256=_sha(str(business["component_descriptions"]).encode()),
        previous_class=base["effective_class"],
        proposed_class=base["effective_class"],
        previous_subclasses=labels,
        proposed_subclasses=labels,
        previous_working_subclass=base["target_working_subclass"],
        previous_status=base["target_subclass_status"],
        previous_decision_status=base["decision_status"],
        iuphar_class=base["iuphar_class"],
        operation="ANNOTATE_ACTIVITY",
        review_status="HOLD",
        independent_conclusion=None,
        approvals=frozenset({"owner"}),
    )
    owner = OwnerReview(
        req,
        "Oxidoreductase",
        "MATCHED_RF112",
        "synthetic",
        "synthetic",
        "Oxidoreductase",
    )
    adapter = IupharTargetClassificationAdapter(
        profile,
        table_contract="4.0.0",
        candidate_cascade=replace(
            cascade, reviews={row_id: owner}, composite_reviews={row_id: owner}
        ),
    )
    return adapter, row_id


def _assert_v40_owner_checks(physical: dict[str, object]) -> None:
    frame = pd.DataFrame([physical])
    assert bool(TargetSchemaV40.subclass_decision(frame).all())
    assert bool(TargetSchemaV40.effective_subclass(frame).all())


@pytest.mark.parametrize("disposition", ["APPLY", "HOLD"])
def test_qualified_owner_row_passes_v40_schema_and_write_gate(review, disposition):
    business = _business()
    profile = load_review_profile()
    starting = IupharTargetClassificationAdapter(
        profile,
        table_contract="4.0.0",
        candidate_cascade=load_candidate_cascade(
            Path("configs/reference/iuphar"), profile
        ),
    )
    row_id = str(business["target_id"])
    base = starting.classify_record(
        business, input_row_id=row_id, run_id=_RUN, run_started_at=_STARTED
    ).projection
    adapter, row_id = _adapter_and_review(review, business, base)
    auth = OwnerAuthorization(
        "synthetic-activity-review",
        disposition,
        "1" * 64,
        "2" * 64,
        "3" * 64,
        _ROLES,
        formal_verdict="APPROVED" if disposition == "APPLY" else disposition,
        reason="Synthetic signed activity rationale",
        reason_source_field="scope_reason",
    )
    item = TargetClassificationInput(row_id, business)
    with _owner_qualification_rows({row_id: auth}) as scope:
        result = adapter.classify_record(
            business, input_row_id=row_id, run_id=_RUN, run_started_at=_STARTED
        )
        adapter.verify_candidate_decision(item, result, _RUN, _STARTED)
        physical = {**business, **result.projection, "entity_id": f"chembl:{row_id}"}
        assert row_id in scope.sealed.get("target_silver", {})
        assert valid_subclass_decision(physical) is False
        assert valid_subclass_decision(physical, owner_layer="target_silver")
        _assert_v40_owner_checks(physical)


def test_stale_owner_hold_is_sealed_and_replays_before_write(review):
    business = _business()
    profile = load_review_profile()
    starting = IupharTargetClassificationAdapter(
        profile,
        table_contract="4.0.0",
        candidate_cascade=load_candidate_cascade(
            Path("configs/reference/iuphar"), profile
        ),
    )
    row_id = str(business["target_id"])
    base = starting.classify_record(
        business, input_row_id=row_id, run_id=_RUN, run_started_at=_STARTED
    ).projection
    adapter, row_id = _adapter_and_review(review, business, base)
    stale = adapter._candidate_cascade.reviews[row_id]
    stale_review = replace(
        stale,
        request=replace(stale.request, previous_working_subclass="Hydrolase"),
    )
    adapter = IupharTargetClassificationAdapter(
        profile,
        table_contract="4.0.0",
        candidate_cascade=replace(
            adapter._candidate_cascade,
            reviews={row_id: stale_review},
            composite_reviews={row_id: stale_review},
        ),
    )
    auth = OwnerAuthorization(
        "synthetic-activity-review",
        "HOLD",
        "1" * 64,
        "2" * 64,
        "3" * 64,
        _ROLES,
        formal_verdict="HOLD",
        reason="Synthetic signed activity rationale",
        reason_source_field="scope_reason",
    )
    item = TargetClassificationInput(row_id, business)
    with _owner_qualification_rows({row_id: auth}) as scope:
        result = adapter.classify_record(
            business, input_row_id=row_id, run_id=_RUN, run_started_at=_STARTED
        )
        evidence = json.loads(str(result.projection["target_subclass_evidence"]))
        assert evidence["owner_review_disposition"]["reason"] == (
            "Stale owner before-state"
        )
        assert row_id in scope.sealed.get("target_silver", {})
        adapter.verify_candidate_decision(item, result, _RUN, _STARTED)
        physical = {**business, **result.projection, "entity_id": f"chembl:{row_id}"}
        _assert_v40_owner_checks(physical)
        assert (
            serialize_json_canonical(evidence)
            == result.projection["target_subclass_evidence"]
        )


class _CompositeEvidence:
    def begin_attempt(self, *, run_id: str, attempt_id: str) -> None:
        return None

    def prepare_result(
        self, result: object, *, run_id: str, batch_id: str, attempt_id: str
    ) -> None:
        return None

    def seal_attempt(
        self,
        *,
        run_id: str,
        attempt_id: str,
        rows: tuple[tuple[str, str], ...],
        targets: object,
    ) -> str:
        return "d" * 64


def test_qualified_owner_row_passes_v40_composite_hash_gate(review):
    business = _business()
    profile = load_review_profile()
    starting = IupharTargetClassificationAdapter(
        profile,
        table_contract="4.0.0",
        candidate_cascade=load_candidate_cascade(
            Path("configs/reference/iuphar"), profile
        ),
    )
    row_id = str(business["target_id"])
    base = starting.classify_record(
        business, input_row_id=row_id, run_id=_RUN, run_started_at=_STARTED
    ).projection
    adapter, row_id = _adapter_and_review(review, business, base)
    adapter = IupharTargetClassificationAdapter(
        profile,
        table_contract="4.0.0",
        joined_ec_sources=True,
        candidate_cascade=adapter._candidate_cascade,
    )
    auth = OwnerAuthorization(
        "synthetic-activity-review",
        "HOLD",
        "1" * 64,
        "2" * 64,
        "3" * 64,
        _ROLES,
        formal_verdict="HOLD",
        reason="Synthetic signed activity rationale",
        reason_source_field="scope_reason",
    )
    joined = {
        **{f"chembl.target.{name}": value for name, value in business.items()},
        **{f"chembl.target.{name}": value for name, value in base.items()},
        "entity_id": f"chembl:{row_id}",
        "content_hash": "b" * 64,
        "uniprot.idmapping.uniprot_accession": "Q00006",
    }
    session = TargetClassificationRunState(
        classifier=adapter,
        candidate_reference=adapter.verify_candidate_decision,
        evidence=_CompositeEvidence(),
        mode="enrich",
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
        occurrence_id_factory=lambda: "v40-composite-owner",
    )
    stage = stages.CompositeTargetClassification(
        session, table_contract="4.0.0", gold_contract_version="2.0.0"
    )
    with _owner_qualification_rows({row_id: auth}):
        classified = stage.apply(
            pl.DataFrame([joined]),
            run_id="v40-composite-owner",
            started_at=datetime(2026, 12, 22, tzinfo=UTC),
        )
        assert (
            classified["taxonomy_id"][0] == classified["chembl.target.taxonomy_id"][0]
        )
        assert (
            classified["target_components"][0]
            == classified["chembl.target.target_components"][0]
        )
        dropped = classified.drop("chembl.target.target_components")
        sealed = stage.seal_decision(dropped)
        assert sealed["taxonomy_id"][0] == sealed["chembl.target.taxonomy_id"][0]
        assert "chembl.target.target_components" not in sealed.columns
        assert (
            sealed["target_components"][0] == joined["chembl.target.target_components"]
        )
        hashed = stage.refresh_content_hash(sealed)
        assert hashed.height == 1
        assert hashed["target_id"][0] == row_id

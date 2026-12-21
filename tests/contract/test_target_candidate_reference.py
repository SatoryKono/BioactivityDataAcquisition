"""Candidate replay protects the standalone boundary before publishing evidence."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from bioetl.application.services.target_runtime.classification import (
    TargetClassificationRunState,
)
from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.infrastructure.adapters.iuphar import IupharTargetClassificationAdapter
from tests.contract.target_candidate_mutations import MUTATIONS, mutate
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
_START = datetime(2026, 12, 14, 6, 24, 39, tzinfo=UTC)
_CTRL = Path("tests/fixtures/iuphar/target-classification-rf002/business.jsonl")


@pytest.fixture(scope="module")
def controls():
    raw = _CTRL.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(raw).hexdigest() == (
        "f0e211fdf6c831184c9069bc67e909eb514738ad8c56c561d5efb2af390141a1"
    )
    rows = [json.loads(line) for line in raw.splitlines()]
    adapter = IupharTargetClassificationAdapter(
        load_review_profile(), table_contract="3.7.0"
    )
    inputs = tuple(
        TargetClassificationInput("chembl.target:" + r["target_id"], r) for r in rows
    )
    batch = adapter.classify_batch(
        inputs, run_id="audit", run_started_at=_START.isoformat()
    )
    return adapter, {
        r["target_id"]: (item, result)
        for r, item, result in zip(rows, inputs, batch.results, strict=True)
    }


@pytest.mark.parametrize(("target_id", "mutation"), MUTATIONS)
def test_replay_refuses_modified_classification_before_publication(
    controls, target_id, mutation
):
    reference, cases = controls
    item, result = cases[target_id]
    bad = replace(result, projection=mutate(result.projection, mutation))
    classifier = Mock()
    classifier.classify_record.return_value = bad
    session = TargetClassificationRunState(
        classifier=classifier,
        evidence=Mock(),
        mode="enrich",
        normalization_version="test",
        rules_version="test",
        classification_schema_version="3.3.0",
        matching_policy_version="test",
        candidate_reference=reference.verify_candidate_decision,
    )
    context = SimpleNamespace(
        run_id="audit",
        replay_timestamp_anchor=None,
        started_at=_START,
        source_batch_id=None,
    )
    with pytest.raises(ValueError, match="invalid candidate target decision"):
        session.enrich(context, 0, dict(item.business_data))
    assert not session._pending
    assert not session._expected
    assert not session.evidence.mock_calls
    classifier.classify_record.return_value = result
    assert session.enrich(context, 0, dict(item.business_data)) == {
        **item.business_data,
        **result.projection,
    }


def test_reference_rejects_wrong_row_missing_null_and_wrong_version(controls):
    reference, cases = controls
    item, result = cases["CHEMBL3610"]
    missing = dict(result.projection)
    assert missing.pop("target_working_subclass") is None
    for bad in (
        replace(result, input_row_id="foreign"),
        replace(result, projection=missing),
    ):
        with pytest.raises(ValueError, match="identity mismatch"):
            reference.verify_candidate_decision(item, bad, "audit", _START.isoformat())
    prior = IupharTargetClassificationAdapter(
        load_review_profile(), table_contract="3.6.0"
    )
    with pytest.raises(ValueError, match="requires V37"):
        prior.verify_candidate_decision(item, result, "audit", _START.isoformat())


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("taxonomy_id", "10116"),
        ("primary_component_id", 80.0),
        ("component_accessions", '["P11172"]'),
        ("target_type", "PROTEIN COMPLEX"),
        ("target_id", "CHEMBL3610"),
        ("target_subgroup", "invented"),
    ],
)
def test_qualified_alias_must_agree_with_original(controls, key, value):
    _, cases = controls
    item, result = cases["CHEMBL1785"]
    row = {**item.business_data, **result.projection, "chembl.target." + key: value}
    assert not valid_effective_subclasses(row, accepted=result.projection)


@pytest.mark.parametrize(
    ("target_id", "mutation"),
    [
        ("CHEMBL3610", "override_no_go"),
        ("CHEMBL1786", "empty_ec_sources"),
        ("CHEMBL1786", "unknown_reason"),
        ("CHEMBL1786", "missing_parent"),
        ("CHEMBL1786", "unknown_source"),
        ("CHEMBL1786", "unknown_rule"),
    ],
)
def test_internal_contradictions_fail_even_if_present_in_reference(
    controls, target_id, mutation
):
    _, cases = controls
    item, result = cases[target_id]
    inconsistent = mutate(result.projection, mutation)
    row = {**item.business_data, **inconsistent}
    assert not valid_effective_subclasses(row, accepted=inconsistent)


@pytest.mark.parametrize("prefix", ["", "chembl.target."])
@pytest.mark.parametrize("axis", ["component_role_ref", "gating_mechanism"])
def test_disabled_axis_cannot_be_authorized_by_reference(controls, prefix, axis):
    _, cases = controls
    item, result = cases["CHEMBL1785"]
    forged = {**result.projection, prefix + axis: "unreviewed"}
    row = {**item.business_data, **forged}
    assert not valid_effective_subclasses(row, accepted=forged)

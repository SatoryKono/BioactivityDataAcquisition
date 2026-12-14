"""Candidate decisions are restored by key, then verified before any row hash."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock

import polars as pl
import pytest

from bioetl.application.composite.helpers import target_classification_stage as stages
from bioetl.application.composite.helpers.target_classification_features import (
    SOURCE_HASH_FIELD,
)
from bioetl.application.services.target_runtime.classification import (
    TargetClassificationRunState,
)
from bioetl.infrastructure.adapters.iuphar import IupharTargetClassificationAdapter
from tests.contract.target_candidate_mutations import MUTATIONS, mutate
from tests.integration.composite.test_target_classification_post_join import (
    _Evidence,
    _SOURCE_HASH,
    _STARTED,
    _transporter_fallback_profile,
)
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile

pytestmark = [pytest.mark.integration, pytest.mark.no_api]
_FIXTURE = Path("tests/fixtures/iuphar/target-classification-rf002/business.jsonl")
_TARGET = "chembl.target.target_id"
_WORKING = "target_working_subclass"
_QUALIFIED = f"chembl.target.{_WORKING}"


def _joined(row):
    return {
        **{f"chembl.target.{name}": value for name, value in row.items()},
        "uniprot.idmapping.uniprot_accession": json.loads(row["component_accessions"])[
            0
        ],
        "entity_id": "chembl:" + row["target_id"],
        "content_hash": _SOURCE_HASH,
    }


def _candidate(profile, rows):
    adapter = IupharTargetClassificationAdapter(
        profile, table_contract="3.7.0", joined_ec_sources=True
    )
    session = TargetClassificationRunState(
        classifier=adapter,
        candidate_reference=adapter.verify_candidate_decision,
        evidence=_Evidence(),
        mode="enrich",
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
        occurrence_id_factory=lambda: "candidate-check",
    )
    stage = stages.CompositeTargetClassification(
        session, table_contract="3.7.0", gold_contract_version="1.7.0"
    )
    frame = pl.DataFrame([_joined(row) for row in rows])
    return stage, stage.apply(frame, run_id="candidate-check", started_at=_STARTED)


@pytest.fixture(scope="module")
def controls():
    return {
        row["target_id"]: row
        for row in map(json.loads, _FIXTURE.read_text(encoding="utf-8").splitlines())
    }


@pytest.mark.parametrize(("target_id", "mutation"), MUTATIONS)
def test_candidate_restores_frame_but_refuses_changed_cache(
    controls, target_id, mutation
):
    stage, frame = _candidate(load_review_profile(), [controls[target_id]])
    original = frame.row(0, named=True)
    changed = mutate(original, mutation)
    patch = {name: value for name, value in changed.items() if original[name] != value}
    stale = frame.with_columns(
        pl.lit(value).alias(prefix + key)
        for prefix in ("", "chembl.target.")
        for key, value in patch.items()
    )
    sealed = stage.seal_decision(stale)
    for key in patch:
        assert sealed[key][0] == sealed[f"chembl.target.{key}"][0] == original[key]
    assert stage.refresh_content_hash(sealed)["content_hash"][0] != _SOURCE_HASH

    stage._decisions[target_id].update(patch)
    with pytest.raises(ValueError, match="decisions changed"):
        stage.seal_decision(stale)
    with pytest.raises(ValueError, match="decisions changed"):
        stage.refresh_content_hash(sealed)


def test_candidate_reorders_and_restores_explicit_nulls(controls):
    stage, frame = _candidate(load_review_profile(), controls.values())
    stale = (
        frame.reverse()
        .drop(_WORKING)
        .with_columns(
            pl.lit("Cyclins").alias(_QUALIFIED),
            pl.lit(None, dtype=pl.String).alias("target_id"),
        )
    )
    sealed = stage.seal_decision(stale)
    hashed = stage.refresh_content_hash(sealed)
    assert hashed[_WORKING].equals(hashed[_QUALIFIED])
    assert dict(hashed.select(_TARGET, _WORKING).iter_rows()) == {
        "CHEMBL1785": "G protein-coupled receptors",
        "CHEMBL1786": "Hydrolase",
        "CHEMBL1807": "P-type ATPases",
        "CHEMBL3610": None,
        "CHEMBL5216": "Multifunctional",
    }
    assert hashed["content_hash"].n_unique() == len(controls)


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("target_id", "CHEMBL1786"),
        (_TARGET, None),
        (_TARGET, "CHEMBL0"),
        ("primary_component_id", 999),
        ("chembl.target.primary_component_id", None),
        ("taxonomy_id", 10116),
        ("chembl.target.component_accessions", '["P11172"]'),
        ("uniprot.idmapping.uniprot_accession", "P11172"),
        ("target_type", "PROTEIN COMPLEX"),
        (SOURCE_HASH_FIELD, "changed"),
    ],
)
def test_candidate_refuses_rebound_scope(controls, column, value):
    stage, frame = _candidate(load_review_profile(), [controls["CHEMBL1785"]])
    changed = frame.with_columns(pl.lit(value).alias(column))
    with pytest.raises(ValueError, match="candidate"):
        stage.seal_decision(changed)
    with pytest.raises(ValueError, match="candidate"):
        stage.refresh_content_hash(changed)


def test_candidate_requires_complete_batch_before_first_hash(controls, monkeypatch):
    stage, frame = _candidate(load_review_profile(), controls.values())
    sealed = stage.seal_decision(frame)
    hash_row = Mock(side_effect=AssertionError("hashed before validation"))
    monkeypatch.setattr(stages, "row_hash", hash_row)
    for bad in (
        sealed.drop("target_classification_owner"),
        sealed.drop("target_subgroup"),
        sealed.drop(_TARGET),
        sealed.head(0),
        pl.concat([sealed.head(-1), sealed.head(1)]),
        sealed.with_columns(pl.lit("bad").alias(_QUALIFIED)),
        sealed.with_columns(pl.lit("[]").alias("ec_evidence")),
        sealed.with_columns(
            pl.when(pl.col(_TARGET) == sealed[_TARGET][-1])
            .then(pl.lit("invented"))
            .otherwise(pl.col(_WORKING))
            .alias(_WORKING)
        ),
    ):
        with pytest.raises(ValueError, match="candidate"):
            stage.refresh_content_hash(bad)
    stage._decisions.clear()
    with pytest.raises(ValueError, match="decisions changed"):
        stage.seal_decision(sealed)
    with pytest.raises(ValueError, match="decisions changed"):
        stage.refresh_content_hash(sealed)
    hash_row.assert_not_called()


def test_candidate_verifier_cannot_be_changed_or_bypassed(controls):
    stage, frame = _candidate(load_review_profile(), [controls["CHEMBL1786"]])
    session = stage._session
    with pytest.raises(ValueError, match="requires V37"):
        stages.CompositeTargetClassification(session, table_contract="3.3.0")
    session.candidate_reference = None
    with pytest.raises(ValueError, match="verifier changed"):
        stage.apply(frame, run_id="rebound", started_at=_STARTED)
    with pytest.raises(ValueError, match="not been classified"):
        stage.refresh_content_hash(frame)
    with pytest.raises(ValueError, match="not been classified"):
        stage.seal_decision(frame)


def test_candidate_accepts_supported_transporter_fallbacks():
    profile, cases = _transporter_fallback_profile()
    rows = []
    for provider, accession, _, _ in cases:
        component = {
            "component_id": int(provider),
            "accession": accession,
            "component_type": "PROTEIN",
            "relationship": "SINGLE PROTEIN",
        }
        rows.append(
            {
                "target_id": "CHEMBL" + provider,
                "target_type": "SINGLE PROTEIN",
                "taxonomy_id": 9606,
                "component_accessions": json.dumps([accession]),
                "primary_component_id": int(provider),
                "target_components": json.dumps(component),
            }
        )
    stage, frame = _candidate(profile, rows)
    result = stage.refresh_content_hash(stage.seal_decision(frame))
    assert result[_WORKING].to_list() == ["Other Transporter"] * len(cases)
    assert result["target_subclass_status"].to_list() == ["fallback"] * len(cases)
    reasons = [json.loads(raw)["reason"] for raw in result["target_subclass_evidence"]]
    assert reasons == [case[-1] for case in cases]

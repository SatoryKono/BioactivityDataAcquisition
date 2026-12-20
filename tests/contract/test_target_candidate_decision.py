"""AUD-002 checks on the candidate standalone Silver and Gold contracts."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pandera.pandas as pa
import pytest

from bioetl.domain.contracts.gold.chembl_target_classification import (
    ChEMBLTargetGoldSchemaV37,
    TargetSchemaV37,
)
from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from bioetl.domain.schemas.chembl.target import build_candidate_decision_model
from bioetl.infrastructure.adapters.iuphar import IupharTargetClassificationAdapter
from tests.contract.schemas._schema_row_helpers import minimal_schema_dataframe
from tests.contract.target_candidate_mutations import MUTATIONS, mutate
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
_CONTROLS = Path("tests/fixtures/iuphar/target-classification-rf002/business.jsonl")
_NO_GO = "CHEMBL3610"


@pytest.fixture(scope="module")
def replay():
    """Recompute all 32 fields from the pinned profile and business inputs only."""
    inputs = [json.loads(line) for line in _CONTROLS.read_text("utf-8").splitlines()]
    adapter = IupharTargetClassificationAdapter(
        load_review_profile(), table_contract="3.7.0"
    )
    batch = adapter.classify_batch(
        tuple(TargetClassificationInput(row["target_id"], row) for row in inputs),
        run_id="rf002",
        run_started_at="2026-12-14T06:24:39+00:00",
    )
    accepted = {result.input_row_id: result.projection for result in batch.results}
    rows = {row["target_id"]: {**row, **accepted[row["target_id"]]} for row in inputs}
    return rows, accepted


@pytest.fixture(scope="module", params=[TargetSchemaV37, ChEMBLTargetGoldSchemaV37])
def contract(request, replay):
    rows, accepted = replay
    base = request.param
    template = minimal_schema_dataframe(base)
    defaults = template.iloc[0].to_dict()
    records = [
        {**defaults, **row, "description": row["target_description"]}
        for row in rows.values()
    ]
    frame = pd.DataFrame(records, columns=template.columns)
    return base, build_candidate_decision_model(base, accepted), frame


def _reject(model, frame) -> set[int]:
    with pytest.raises(pa.errors.SchemaErrors) as exc:
        model.validate(frame, lazy=True)
    failures = exc.value.failure_cases
    rejected = set(failures.loc[failures["check"] == "candidate_decision", "index"])
    assert rejected
    return rejected


def test_candidate_preserves_reviewed_controls_and_abstention(contract) -> None:
    base, candidate, frame = contract
    observed = candidate.validate(frame)
    pd.testing.assert_frame_equal(observed, base.validate(frame))
    rows = observed.set_index("target_id")
    assert rows["target_working_subclass"].dropna().to_dict() == {
        "CHEMBL1785": "G protein-coupled receptors",
        "CHEMBL1786": "Hydrolase",
        "CHEMBL1807": "P-type ATPases",
        "CHEMBL5216": "Multifunctional",
    }
    assert rows.at[_NO_GO, "target_subclass_status"] == "unassigned"
    evidence = rows["target_subclass_evidence"].map(json.loads)
    assert evidence[_NO_GO]["admission"] == "No-Go"
    assert evidence["CHEMBL5216"]["reason"] == "same_protein_reviewed_form"


@pytest.mark.parametrize(("target_id", "mutation"), MUTATIONS)
def test_candidate_rejects_changed_decision(contract, target_id, mutation) -> None:
    _, candidate, frame = contract
    control = frame[frame["target_id"] == target_id]
    changed = mutate(control.iloc[0].to_dict(), mutation)
    assert _reject(candidate, pd.DataFrame([changed], columns=frame.columns)) == {0}


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("component_accessions", '["P11172"]'),
        ("primary_component_id", None),
        ("target_type", None),
    ],
)
def test_abstention_still_binds_the_component(contract, column, value) -> None:
    _, candidate, frame = contract
    control = frame[frame["target_id"] == _NO_GO]
    assert _reject(candidate, control.assign(**{column: value})) == set(control.index)


def test_candidate_requires_the_original_key_in_the_reference(contract, replay) -> None:
    base, _, frame = contract
    _, accepted = replay
    moved = dict(accepted)
    moved["CHEMBL999999"] = moved.pop(_NO_GO)
    candidate = build_candidate_decision_model(base, moved)
    assert _reject(candidate, frame) == set(frame.index[frame["target_id"] == _NO_GO])


def test_candidate_freezes_each_reference_decision(contract, replay) -> None:
    base, _, frame = contract
    _, accepted = replay
    source = {key: dict(projection) for key, projection in accepted.items()}
    candidate = build_candidate_decision_model(base, source)
    source["CHEMBL1785"]["target_subgroup"] = "B"
    del source[_NO_GO]
    pd.testing.assert_frame_equal(candidate.validate(frame), base.validate(frame))
    control = frame[frame["target_id"] == "CHEMBL1785"]
    _reject(candidate, control.assign(target_subgroup="B"))


def test_candidate_requires_explicit_nulls_in_the_reference(contract, replay) -> None:
    base, _, frame = contract
    _, accepted = replay
    incomplete = dict(accepted[_NO_GO])
    assert incomplete.pop("target_subgroup") is None
    candidate = build_candidate_decision_model(base, {**accepted, _NO_GO: incomplete})
    _reject(candidate, frame)


def test_rf105_official_gpcr_keeps_canonical_label_and_ligand_rename_stays_empty(
    contract, replay
) -> None:
    _, _, frame = contract
    rows, accepted = replay
    observed = frame.set_index("target_id")
    gpcr = observed.loc["CHEMBL1785"]
    assert gpcr["target_working_subclass"] == "G protein-coupled receptors"
    assert json.loads(gpcr["effective_subclasses"]) == ["G protein-coupled receptors"]
    assert json.loads(gpcr["iuphar_subclasses"]) == ["G protein-coupled receptors"]
    assert accepted[_NO_GO]["effective_subclasses"] == "[]"
    renamed = {
        **rows[_NO_GO],
        "pref_name": "G protein-coupled receptor ligand",
        "target_description": "G protein-coupled receptor ligand",
    }
    adapter = IupharTargetClassificationAdapter(
        load_review_profile(), table_contract="3.7.0"
    )
    projection = (
        adapter.classify_batch(
            (TargetClassificationInput(_NO_GO, renamed),),
            run_id="rf105",
            run_started_at="2026-12-14T06:24:39+00:00",
        )
        .results[0]
        .projection
    )
    assert projection["effective_subclasses"] == "[]"
    assert projection["target_working_subclass"] is None
    assert "GPCR" not in str(projection["effective_subclasses"])
    assert "Nuclear receptor" not in str(projection["effective_subclasses"])

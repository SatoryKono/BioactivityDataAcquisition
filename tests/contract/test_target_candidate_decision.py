"""AUD-002 checks on the candidate standalone Silver and Gold contracts."""

from __future__ import annotations

import csv
import json
from collections.abc import Mapping
from pathlib import Path

import pandas as pd
import pandera.pandas as pa
import pytest
from iuphar_target_class.resolution import ResolutionInput, select_effective_class
from iuphar_target_class.reviewed_profile import load_gpcr_profile

from bioetl.domain.composite.enriched_target_features import (
    composite_classification_fields_for_version,
)
from bioetl.domain.contracts.gold.chembl_target_classification import (
    ChEMBLTargetGoldSchemaV37,
    TargetSchemaV37,
)
from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from bioetl.domain.normalization.target_composite_gold_validation import (
    valid_projected_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_VERSION,
    valid_effective_subclasses,
)
from bioetl.domain.schemas.chembl.target import build_candidate_decision_model
from bioetl.infrastructure.adapters.iuphar import IupharTargetClassificationAdapter
from tests.contract.schemas._schema_row_helpers import minimal_schema_dataframe
from tests.contract.target_candidate_mutations import MUTATIONS, mutate
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
_CONTROLS = Path("tests/fixtures/iuphar/target-classification-rf002/business.jsonl")
_NO_GO = "CHEMBL3610"
_ROOT = Path(__file__).resolve().parents[2]
_CONNECTION = _ROOT / "reports/evidence/14834/connection.json"
_GPCR = "G protein-coupled receptors"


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


@pytest.mark.parametrize(
    ("parent", "source", "field", "labels"),
    [
        (
            "Ion Channel",
            "iuphar_normalized",
            "iuphar_subclasses",
            '["Other ion channels"]',
        ),
        (
            "Receptor",
            "iuphar_normalized",
            "iuphar_subclasses",
            '["G protein-coupled receptors"]',
        ),
        ("Ion Channel", "local_rule", "local_subclasses", '["a","b"]'),
        ("Receptor", "local_rule", "local_subclasses", '["a","b"]'),
        ("Other Protein Target", "local_rule", "local_subclasses", '["a","b"]'),
    ],
)
def test_unprojected_preserves_the_selected_source_only(
    parent: str, source: str, field: str, labels: str
) -> None:
    row = {
        "effective_class": parent,
        "effective_source": source,
        "effective_subclass_projection_version": EFFECTIVE_SUBCLASS_VERSION,
        "effective_subclasses": labels,
        "iuphar_class": parent,
        field: labels,
    }
    assert valid_effective_subclasses(row)
    assert valid_projected_effective_subclasses(row)
    for crossed in ("keyword_rule", "channel_priority"):
        assert not valid_effective_subclasses({**row, "effective_source": crossed})
    for changed in ("[]", '["a"]', '["a","b","c"]', '["Hydrolase"]'):
        assert not valid_effective_subclasses({**row, "effective_subclasses": changed})
    del row[field]
    assert not valid_projected_effective_subclasses(row)
    assert not valid_effective_subclasses(row)


@pytest.mark.parametrize(
    ("review", "supported"),
    [
        ("REVIEW_DISAGREEMENT", ()),
        ("synthetic_cleared", ()),
        ("synthetic_cleared", (_GPCR,)),
    ],
)
def test_gpcr_import_is_invariant_across_synthetic_states(
    review: str, supported: tuple[str, ...]
) -> None:
    """Exercise supplied local inputs, without issuing a grant for CHEMBL4892."""
    target = "CHEMBL4892"
    profile = load_gpcr_profile(_ROOT)
    original = json.loads(_CONNECTION.read_bytes())["examples"][target]
    historical = profile.project(target, original)
    record = historical.assessment.record
    assert record["review"] == "REVIEW_DISAGREEMENT" and record["disposition"] == "HOLD"
    assert historical.readback.l2d_admission == "DENIED"
    # The counterfactuals cover local resolution, not a new version of RF-103.
    row = {**original}
    if review == "synthetic_cleared":
        source = select_effective_class(
            ResolutionInput(
                match_status="not_found",
                iuphar_annotation_status=None,
                local_status="supported",
                local_class="Receptor",
                local_subclasses=supported,
                local_vocabulary=frozenset({record["canonical"]}),
            )
        )
        assert (
            source.decision_status == "resolved"
            and source.effective_class == "Receptor"
        )
        row.update(
            effective_source=source.effective_source,
            local_subclasses=json.dumps(source.local_subclasses),
            effective_subclasses=json.dumps(source.effective_subclasses),
        )
        with pytest.raises(ValueError, match="unverified"):
            profile.project(target, row)
    del row["target_subgroup"]
    assert valid_effective_subclasses(row)
    assert json.loads(row["effective_subclasses"]) == list(supported)
    assert not valid_effective_subclasses({**row, "effective_subclasses": '["GPCR"]'})
    assert (record["raw"], record["canonical"]) == ("GPCR", _GPCR)
    assert row["iuphar_target_id"] is None and row["iuphar_subclasses"] == "[]"
    assert all(row[f] == v for f, v in original.items() if f.startswith("iuphar_"))
    assert profile.project(target, original).readback.effective_subclasses == "[]"


@pytest.mark.parametrize(
    "change",
    [
        {"taxonomy_id": 9606},
        {"primary_component_id": 0},
        {"effective_class": "Other Protein Target"},
        {"pref_name": "Receptor ligand"},
        {"pref_name": "Receptor-associated auxiliary subunit"},
        {"iuphar_class": "Receptor", "iuphar_subclasses": '["Catalytic receptors"]'},
        {
            "iuphar_class": "Receptor",
            "iuphar_subclasses": '["Nuclear hormone receptors"]',
        },
    ],
)
def test_gpcr_review_cannot_transfer_to_a_different_target(
    change: dict[str, object],
) -> None:
    profile = load_gpcr_profile(_ROOT)
    key = "CHEMBL4892"
    row = json.loads(_CONNECTION.read_bytes())["examples"][key]
    with pytest.raises(ValueError, match="unverified"):
        profile.project(key, {**row, **change})


def test_unprojected_channel_and_receptor_label_substitutions() -> None:
    """Replay the #14839 channel fields and the #14818 receptor controls."""
    root = Path("reports/evidence")
    with (root / "14839/channels.csv").open(encoding="utf-8", newline="") as stream:
        channels = list(csv.DictReader(stream))
    with (root / "14818/controls.csv").open(encoding="utf-8", newline="") as stream:
        receptors = list(csv.DictReader(stream))
    with (root / "14818/gold-slice.jsonl").open(encoding="utf-8") as stream:
        gold = {row["target_id"]: row for row in map(json.loads, stream)}
    assert len({r["target_id"] for r in channels}) == len(channels) == 83
    assert len({r["target_id"] for r in receptors}) == len(receptors) == 106
    assert (
        sum(r["substitution"] == "G protein-coupled receptors" for r in receptors) == 86
    )
    for row in channels:
        assert row["effective_class"] == "Ion Channel"
        # Replay the source and effective set recorded in the registry.
        row["effective_subclass_projection_version"] = EFFECTIVE_SUBCLASS_VERSION
        _check_unprojected(row, "Hydrolase")
    for case in receptors:
        _check_unprojected(gold[case["target_id"]], case["substitution"])


def _check_unprojected(row: Mapping[str, object], label: str) -> None:
    key = row["target_id"]
    assert row["effective_subclasses"] == "[]"
    assert valid_effective_subclasses(row), key
    changed = {"effective_subclasses": json.dumps([label])}
    assert not valid_effective_subclasses({**row, **changed}), key
    fields = composite_classification_fields_for_version("1.7.0")
    projected = {"target_id": key, **{k: row[k] for k in fields if k in row}}
    assert valid_projected_effective_subclasses(projected), key
    assert not valid_projected_effective_subclasses({**projected, **changed}), key

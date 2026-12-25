"""#15159 preparation harness: defaults, 193 inventory, denominators, rollback."""

from __future__ import annotations

import csv
import json
import os
from collections import Counter
from pathlib import Path

import pytest
import yaml
from deltalake import DeltaTable

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
    TargetClassificationResult,
)
from bioetl.domain.normalization.target_candidate_policy import CandidatePolicy
from bioetl.domain.normalization.target_composite_gold_validation import (
    valid_projected_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.infrastructure.adapters.iuphar.adapter import (
    IupharTargetClassificationAdapter,
)
from bioetl.infrastructure.adapters.iuphar.candidate_cascade import (
    load_candidate_cascade,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_human_admission import (
    human_owner_qualification,
)
from bioetl.infrastructure.export.xlsx_workbook import restore_xlsx_table
from scripts.ops.target_v37_fresh_root import main as rehearsal
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[3]
_SCENARIOS = _ROOT / "reports/evidence/14801/scenarios.csv"
_PATHS = _ROOT / "reports/evidence/14801/paths-193.csv"
_RF002 = _ROOT / "tests/fixtures/iuphar/target-classification-rf002/curated-v4.json"
_WHEN = "2026-12-24T00:00:00+00:00"
_RUN = "15159-prep"
_LOCAL_PATHS = (
    "valid_effective_subclasses",
    "valid_effective_subclasses_with_independent_accepted",
    "verify_candidate_decision",
    "valid_projected_effective_subclasses",
)
_READBACK_PATHS = (
    "target_run_1_readback",
    "target_run_2_readback",
    "composite_run_1_readback",
    "composite_run_2_readback",
)
_FULL_TABLES = {
    "target_silver": (
        _ROOT / "data/output/silver/chembl/target",
        10714,
    ),
    "target_gold": (_ROOT / "data/output/gold/chembl/target", 9142),
    "composite_silver": (
        _ROOT / "data/output/silver/composite/target",
        10714,
    ),
    "composite_gold": (
        _ROOT / "data/output/gold/composite/target",
        9142,
    ),
}
_CONTROL_ROWS = {
    "target_silver": 1000,
    "target_gold": 922,
    "composite_silver": 1000,
    "composite_gold": 1000,
}
_NO_COMPONENT = ("CHEMBL5500294", "CHEMBL5500295")
_REMOVE_SUPPORT_IDS = (
    "CHEMBL2366456",
    "CHEMBL2830",
    "CHEMBL3085616",
    "CHEMBL4169",
)


def _csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _cases() -> list[dict[str, str]]:
    return [
        row
        for row in _csv(_SCENARIOS)
        if row["group"] in {"LABEL_BYPASS", "RECONSTRUCTED_103"}
    ]


def _delta_ids(path: Path) -> set[str]:
    table = DeltaTable(str(path))
    columns = ["target_id"]
    schema_names = set(table.schema().to_arrow().names)
    if "_is_current" in schema_names:
        columns.append("_is_current")
    rows = table.to_pyarrow_table(columns=columns).to_pylist()
    if "_is_current" in schema_names:
        rows = [row for row in rows if row["_is_current"]]
    ids = [str(row["target_id"]) for row in rows]
    assert len(ids) == len(set(ids))
    return set(ids)


def _candidate_adapter() -> IupharTargetClassificationAdapter:
    profile = load_review_profile()
    cascade = load_candidate_cascade(_ROOT / "configs/reference/iuphar", profile)
    return IupharTargetClassificationAdapter(
        profile, table_contract="4.0.0", candidate_cascade=cascade
    )


def _mutate(row: dict[str, object], case: dict[str, str]) -> dict[str, object]:
    actual = json.loads(str(row.get("effective_subclasses") or "[]"))
    copy = json.loads(case["copy_labels"])
    mutation = case["mutation"]
    if mutation == "unbound_label_only" and actual == copy:
        mutation = "remove_support"
    mutated = dict(row)
    if mutation == "remove_support":
        mutated["target_subclass_evidence"] = "{}"
        mutated["classification_evidence_refs"] = "[]"
        mutated["target_subclass_status"] = "unassigned"
        return mutated
    mutated["effective_subclasses"] = json.dumps(copy)
    return mutated


def _path_results(
    adapter: IupharTargetClassificationAdapter,
    item: TargetClassificationInput,
    result: TargetClassificationResult,
    row: dict[str, object],
    mutated: dict[str, object],
    *,
    owner_layer: str | None = None,
) -> dict[str, tuple[bool, bool]]:
    version = EFFECTIVE_SUBCLASS_V4_VERSION
    orig_plain = valid_effective_subclasses(
        row, projection_version=version, owner_layer=owner_layer
    )
    mut_plain = valid_effective_subclasses(
        mutated, projection_version=version, owner_layer=owner_layer
    )
    orig_ref = valid_effective_subclasses(
        row,
        accepted=result.projection,
        projection_version=version,
        owner_layer=owner_layer,
    )
    mut_ref = valid_effective_subclasses(
        mutated,
        accepted=result.projection,
        projection_version=version,
        owner_layer=owner_layer,
    )
    try:
        adapter.verify_candidate_decision(item, result, _RUN, _WHEN)
        orig_pre = True
    except Exception:
        orig_pre = False
    projection = dict(result.projection)
    for key in (
        "effective_subclasses",
        "target_subclass_evidence",
        "classification_evidence_refs",
        "target_subclass_status",
    ):
        if mutated.get(key) != row.get(key):
            projection[key] = mutated[key]
    try:
        adapter.verify_candidate_decision(
            item,
            TargetClassificationResult(result.input_row_id, projection),
            _RUN,
            _WHEN,
        )
        mut_pre = True
    except Exception:
        mut_pre = False
    # Owner-qualified rows seal identity fields. A composite field subset drops
    # those keys, so the projected path validates the classified row itself.
    orig_compact = valid_projected_effective_subclasses(
        row, projection_version=version, owner_layer=owner_layer
    )
    mut_compact = valid_projected_effective_subclasses(
        mutated, projection_version=version, owner_layer=owner_layer
    )
    return {
        "valid_effective_subclasses": (orig_plain, mut_plain),
        "valid_effective_subclasses_with_independent_accepted": (
            orig_ref,
            mut_ref,
        ),
        "verify_candidate_decision": (orig_pre, mut_pre),
        "valid_projected_effective_subclasses": (orig_compact, mut_compact),
    }


def test_operational_defaults_and_historical_passport_stay_legacy() -> None:
    target = yaml.safe_load(
        (_ROOT / "configs/entities/chembl/target.yaml").read_bytes()
    )
    admission = json.loads(
        (_ROOT / "configs/reference/iuphar/operational-admission.json").read_bytes()
    )
    candidate = json.loads(
        (_ROOT / "configs/reference/iuphar/candidate-v4/admission-v1.json").read_bytes()
    )
    passport = json.loads((_ROOT / "reports/evidence/15101/passport.json").read_bytes())
    assert target["pipeline"]["target_classification"]["table_contract"] == "3.7.0"
    assert admission["table_contract"] == "3.7.0"
    assert admission["composite_contract"] == "1.7.0"
    assert candidate["table_contract"] == "4.0.0"
    assert candidate["composite_contract"] == "2.0.0"
    assert candidate["authority"] == "qualification-only"
    assert passport["production_cutover"] is False
    assert passport["scientific_accuracy"] == "NOT_ASSESSED"


def test_193_inventory_covers_eight_required_paths() -> None:
    cases = {row["case_id"]: row for row in _cases()}
    paths = _csv(_PATHS)
    keys = {(row["case_id"], row["target_id"], row["path"]) for row in paths}
    assert len(cases) == 193
    assert Counter(row["group"] for row in cases.values()) == {
        "LABEL_BYPASS": 90,
        "RECONSTRUCTED_103": 103,
    }
    assert len(paths) == len(keys) == 193 * 8
    assert {row["path"] for row in paths} == set(_LOCAL_PATHS + _READBACK_PATHS)
    assert Counter(row["path"] for row in paths) == dict.fromkeys(
        _LOCAL_PATHS + _READBACK_PATHS, 193
    )
    assert {
        row["target_id"]
        for row in cases.values()
        if row["mutation"] == "remove_support"
    } == set(_REMOVE_SUPPORT_IDS)


def test_candidate_chembl227_requires_support_removal_after_rf002() -> None:
    records = json.loads(_RF002.read_bytes())["records"]
    adapter = _candidate_adapter()
    item = TargetClassificationInput("CHEMBL227", records["CHEMBL227"])
    result = adapter.classify_batch((item,), run_id=_RUN, run_started_at=_WHEN).results[
        0
    ]
    row = {**records["CHEMBL227"], **result.projection, "target_id": "CHEMBL227"}
    case = next(
        item_case for item_case in _cases() if item_case["target_id"] == "CHEMBL227"
    )
    assert json.loads(case["copy_labels"]) == ["G protein-coupled receptors"]
    assert json.loads(str(row["effective_subclasses"])) == [
        "G protein-coupled receptors"
    ]
    mutated = _mutate(row, case)
    observed = _path_results(adapter, item, result, row, mutated)
    for original_ok, mutated_ok in observed.values():
        assert original_ok is True
        assert mutated_ok is False


def test_candidate_local_193_paths_when_business_jsonl_present() -> None:
    source = os.getenv("BIOETL_15159_BUSINESS_JSONL")
    if not source:
        pytest.skip("Set BIOETL_15159_BUSINESS_JSONL to frozen business inputs")
    business = {
        row["target_id"]: row
        for row in (
            json.loads(line)
            for line in Path(source).read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    }
    cases = _cases()
    missing = [row["target_id"] for row in cases if row["target_id"] not in business]
    assert missing == []
    assert all(business[row["target_id"]].get("entity_id") for row in cases)
    adapter = _candidate_adapter()
    candidate = _ROOT / "configs/reference/iuphar/candidate-v4"
    policy = CandidatePolicy((candidate / "admission-v1.json").read_bytes())
    owner_raw = (candidate / "owner-decisions-v1.jsonl").read_bytes()
    false_admits: list[tuple[str, str]] = []
    orig_fail: list[tuple[str, str]] = []
    with human_owner_qualification(owner_raw, policy):
        items = tuple(
            TargetClassificationInput(row["target_id"], business[row["target_id"]])
            for row in cases
        )
        classified = adapter.classify_batch(items, run_id=_RUN, run_started_at=_WHEN)
        by_id = {result.input_row_id: result for result in classified.results}
        for case in cases:
            item = TargetClassificationInput(
                case["target_id"], business[case["target_id"]]
            )
            result = by_id[case["target_id"]]
            row = {
                **business[case["target_id"]],
                **result.projection,
                "target_id": case["target_id"],
            }
            observed = _path_results(
                adapter,
                item,
                result,
                row,
                _mutate(row, case),
                owner_layer="target_silver",
            )
            for path, (original_ok, mutated_ok) in observed.items():
                if not original_ok:
                    orig_fail.append((case["target_id"], path))
                if mutated_ok:
                    false_admits.append((case["target_id"], path))
    assert orig_fail == []
    assert false_admits == []


def test_full_and_control_denominators_when_physical_tables_present() -> None:
    missing = [name for name, (path, _) in _FULL_TABLES.items() if not path.is_dir()]
    if missing:
        pytest.skip("Physical candidate tables absent: " + ",".join(missing))
    ids = {name: _delta_ids(path) for name, (path, _) in _FULL_TABLES.items()}
    for name, (_, expected) in _FULL_TABLES.items():
        assert len(ids[name]) == expected, name
    silver_only = ids["target_silver"] - ids["target_gold"]
    assert len(silver_only) == 1572
    for key in _NO_COMPONENT:
        assert key in ids["target_silver"]
        assert key not in ids["target_gold"]
    control_root = os.getenv("BIOETL_15159_CONTROL_ROOT")
    if not control_root:
        pytest.skip("Set BIOETL_15159_CONTROL_ROOT to isolated control copies")
    control = Path(control_root)
    mapping = {
        "target_silver": control / "silver/chembl/target",
        "target_gold": control / "gold/chembl/target",
        "composite_silver": control / "silver/composite/target",
        "composite_gold": control / "gold/composite/target",
    }
    for name, expected in _CONTROL_ROWS.items():
        assert mapping[name].is_dir(), name
        assert len(_delta_ids(mapping[name])) == expected, name


def test_xlsx_round_trip_when_exports_present() -> None:
    export_root = os.getenv("BIOETL_15159_XLSX_ROOT")
    if not export_root:
        pytest.skip("Set BIOETL_15159_XLSX_ROOT to candidate XLSX exports")
    root = Path(export_root)
    workbooks = sorted(root.rglob("*.xlsx"))
    assert workbooks
    for path in workbooks:
        restored = restore_xlsx_table(str(path))
        assert restored.num_rows >= 0
        assert "target_id" in restored.column_names


def test_rollback_baseline_requires_authentic_control_tables() -> None:
    control_root = os.getenv("BIOETL_15159_CONTROL_ROOT")
    if not control_root:
        pytest.skip("Set BIOETL_15159_CONTROL_ROOT to authentic control copies")
    output = Path(control_root) / "v40-baseline.json"
    code = rehearsal(
        [
            "baseline",
            "--release-id",
            "15159-prep",
            "--config-root",
            str(_ROOT / "configs"),
            "--data-root",
            str(control_root),
            "--v40-rehearsal",
            "--output",
            str(output),
        ]
    )
    assert code == 0
    payload = json.loads(output.read_bytes())
    assert len(payload["tables"]) == 4

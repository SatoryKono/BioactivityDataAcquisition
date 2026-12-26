"""#15159 preparation harness: defaults, 193 inventory, denominators, rollback."""

from __future__ import annotations

import csv
import hashlib
import json
import os
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import deltalake
import pytest
import yaml
from deltalake import DeltaTable

from bioetl.domain.composite.enriched_target_features import (
    composite_classification_fields_for_version,
)
from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
    TargetClassificationResult,
)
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
_TABLE_PATHS = {
    "target_silver": "silver/chembl/target",
    "target_gold": "gold/chembl/target",
    "composite_silver": "silver/composite/target",
    "composite_gold": "gold/composite/target",
}
# Native control key sets from #15346, sorted UTF-8 with a final LF.
_CONTROL_SILVER = "d52a275a088e28cfbaca191c71d0fdb2f366c8a8f60a5d775d980cec152bc42d"
_CONTROL_GOLD = "e3edb3e5fb894fb5e415d9a1fbc7683768004bda0c585077b91ed204104f50cb"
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


def _current_ids(rows: list[dict[str, object]]) -> set[str]:
    ids: set[str] = set()
    for row in rows:
        if not row.get("_is_current", True):
            continue
        key = row["target_id"]
        assert isinstance(key, str) and key.strip(), "missing target_id"
        assert key not in ids, f"duplicate target_id: {key}"
        ids.add(key)
    return ids


def _delta_ids(path: Path) -> set[str]:
    table = DeltaTable(str(path))
    columns = ["target_id"]
    if any(field.name == "_is_current" for field in table.schema().fields):
        columns.append("_is_current")
    return _current_ids(table.to_pyarrow_table(columns=columns).to_pylist())


def _scope_ids(root: Path) -> dict[str, set[str]]:
    ids = {}
    for name, relative in _TABLE_PATHS.items():
        path = root / relative
        assert path.resolve() == path, f"redirected table: {name}"
        assert (path / "_delta_log").is_dir(), f"missing Delta table: {name}"
        ids[name] = _delta_ids(path)
    return ids


def _check_scope(
    ids: dict[str, set[str]],
    *,
    silver_count: int,
    gold_count: int,
    silver_sha: str,
    gold_sha: str,
) -> None:
    silver, gold = ids["target_silver"], ids["target_gold"]
    assert len(silver) == silver_count
    assert len(gold) == gold_count
    assert ids["composite_silver"] == silver, "Composite Silver key mismatch"
    assert ids["composite_gold"] == silver, "Composite Gold key mismatch"
    assert ids["composite_gold"] & gold == gold, "Target Gold outside Composite"
    for keys, expected in ((silver, silver_sha), (gold, gold_sha)):
        data = ("\n".join(sorted(keys)) + "\n").encode("utf-8")
        assert hashlib.sha256(data).hexdigest() == expected, "key set drift"


def _separate_roots(full: Path, control: Path) -> None:
    assert not (full.is_relative_to(control) or control.is_relative_to(full)), (
        "full and control roots overlap"
    )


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
) -> dict[str, tuple[bool, bool]]:
    version = EFFECTIVE_SUBCLASS_V4_VERSION
    orig_plain = valid_effective_subclasses(row, projection_version=version)
    mut_plain = valid_effective_subclasses(mutated, projection_version=version)
    orig_ref = valid_effective_subclasses(
        row, accepted=result.projection, projection_version=version
    )
    mut_ref = valid_effective_subclasses(
        mutated, accepted=result.projection, projection_version=version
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
    fields = composite_classification_fields_for_version("2.0.0")
    projected = {
        "target_id": row["target_id"],
        **{key: row[key] for key in fields if key in row},
    }
    mut_projected = {
        **projected,
        **{
            key: mutated[key]
            for key in (
                "effective_subclasses",
                "target_subclass_evidence",
                "classification_evidence_refs",
                "target_subclass_status",
            )
            if key in mutated
        },
    }
    orig_compact = valid_projected_effective_subclasses(
        projected, projection_version=version
    )
    mut_compact = valid_projected_effective_subclasses(
        mut_projected, projection_version=version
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
    adapter = _candidate_adapter()
    items = tuple(
        TargetClassificationInput(row["target_id"], business[row["target_id"]])
        for row in cases
    )
    classified = adapter.classify_batch(items, run_id=_RUN, run_started_at=_WHEN)
    by_id = {result.input_row_id: result for result in classified.results}
    false_admits: list[tuple[str, str]] = []
    orig_fail: list[tuple[str, str]] = []
    for case in cases:
        item = TargetClassificationInput(case["target_id"], business[case["target_id"]])
        result = by_id[case["target_id"]]
        row = {
            **business[case["target_id"]],
            **result.projection,
            "target_id": case["target_id"],
        }
        observed = _path_results(adapter, item, result, row, _mutate(row, case))
        for path, (original_ok, mutated_ok) in observed.items():
            if not original_ok:
                orig_fail.append((case["target_id"], path))
            if mutated_ok:
                false_admits.append((case["target_id"], path))
    assert orig_fail == []
    assert false_admits == []


def test_full_and_control_denominators_when_physical_tables_present(
    record_testsuite_property: Callable[[str, str], None],
) -> None:
    full_root = os.getenv("BIOETL_15159_FULL_ROOT")
    control_root = os.getenv("BIOETL_15159_CONTROL_ROOT")
    if full_root is None and control_root is None:
        pytest.skip("Set BIOETL_15159_CONTROL_ROOT to isolated control copies")
    assert control_root and control_root.strip(), "missing BIOETL_15159_CONTROL_ROOT"
    assert full_root is None or full_root.strip(), "empty BIOETL_15159_FULL_ROOT"
    full = (Path(full_root) if full_root else _ROOT / "data/output").resolve()
    control = Path(control_root).resolve()
    _separate_roots(full, control)
    record_testsuite_property("deltalake", deltalake.__version__)
    passport = json.loads((_ROOT / "reports/evidence/15101/passport.json").read_bytes())
    ids = _scope_ids(full)
    _check_scope(
        ids,
        silver_count=10714,
        gold_count=9142,
        silver_sha=passport["source_silver"]["sorted_ids_lf"],
        gold_sha=passport["source_gold"]["sorted_ids_lf"],
    )
    silver_only = ids["target_silver"] - ids["target_gold"]
    assert len(silver_only) == 1572
    assert set(_NO_COMPONENT) <= silver_only
    baseline = _scope_ids(control)
    _check_scope(
        baseline,
        silver_count=1000,
        gold_count=922,
        silver_sha=_CONTROL_SILVER,
        gold_sha=_CONTROL_GOLD,
    )
    for name, keys in baseline.items():
        assert keys <= ids[name], name


def test_current_ids_reject_duplicate_and_missing_keys() -> None:
    current: dict[str, object] = {"target_id": "A", "_is_current": True}
    assert _current_ids([current, {"target_id": "A", "_is_current": False}]) == {"A"}
    with pytest.raises(AssertionError, match="duplicate target_id"):
        _current_ids([current, {"target_id": "A"}])
    with pytest.raises(AssertionError, match="missing target_id"):
        _current_ids([{"target_id": None}])


@pytest.mark.parametrize("table", ["composite_silver", "composite_gold", "target_gold"])
def test_scope_rejects_equal_size_key_swap(table: str) -> None:
    ids = {name: {"A", "B"} for name in _TABLE_PATHS}
    ids["target_gold"] = {"A"}
    ids[table] = {"B"} if table == "target_gold" else {"A", "C"}
    with pytest.raises(AssertionError, match="key set drift|key mismatch"):
        _check_scope(
            ids,
            silver_count=2,
            gold_count=1,
            silver_sha=hashlib.sha256(b"A\nB\n").hexdigest(),
            gold_sha=hashlib.sha256(b"A\n").hexdigest(),
        )


def test_physical_roots_cannot_overlap(tmp_path: Path) -> None:
    for control in (tmp_path, tmp_path / "nested", tmp_path.parent):
        with pytest.raises(AssertionError, match="roots overlap"):
            _separate_roots(tmp_path, control)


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

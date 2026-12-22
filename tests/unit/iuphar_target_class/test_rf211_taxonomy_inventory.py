"""RF-211 inventory stays read-only and does not claim a live Gold match."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from iuphar_target_class import rf211_taxonomy_inventory as inventory
from iuphar_target_class.rf211_taxonomy_inventory import (
    AXES,
    COMPARISON_BLOCKED,
    GOLD_ROWS,
    GOLD_PROFILE_SHA256,
    HANDOFF_ISSUES,
    PARENTS,
    PLAN_FEATURES,
    build_inventory,
    check_inventory,
    inspect_delta,
    main,
    render_markdown,
)

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]


def test_inventory_keeps_parents_axes_and_zero_writes() -> None:
    payload = build_inventory(ROOT)
    assert payload["parents"] == list(PARENTS)
    assert payload["plan_features"] == list(PLAN_FEATURES)
    assert [axis["axis"] for axis in payload["axes"]] == [axis["axis"] for axis in AXES]
    assert len(payload["axes"]) == 10
    assert payload["new_physical_columns"] == 0
    assert payload["data_writes"] == 0
    assert payload["accepted_gain"] == 0
    assert payload["handoff"]["issues"] == list(HANDOFF_ISSUES)
    assert payload["handoff"]["new_physical_columns"] == []
    assert payload["other_protein_vocabulary"]["approved_gold"] is False
    assert payload["other_protein_vocabulary"]["human_approval_filled"] == 0


def test_gold_comparison_does_not_claim_row_equality() -> None:
    payload = build_inventory(ROOT)
    comparison = payload["gold_v13"]["comparison"]
    assert payload["gold_v13"]["denominator"] == GOLD_ROWS
    assert comparison["stored_rows_rewritten"] == 0
    assert comparison["compared_rows"] == 0
    assert comparison["row_for_row_equal"] is None
    if not comparison["live_table_present"]:
        assert comparison["status"] == COMPARISON_BLOCKED


def test_examples_keep_observed_parents() -> None:
    payload = build_inventory(ROOT)
    by_case = {item["case"]: item for item in payload["examples"]}
    trpm7 = by_case["trpm7"]["observed"]
    assert trpm7["target_id"] == "CHEMBL1250412"
    assert trpm7["target_class"] == "Ion Channel"
    assert payload["trpm7_snapshot"]["iuphar_target_id"] == "499"
    assert {item["family_type"] for item in payload["trpm7_snapshot"]["families"]} == {
        "vgic",
        "enzyme",
    }
    regulatory = by_case["regulatory_subunit"]["observed"]
    assert regulatory["gene"] == "PPP1R10"
    assert regulatory["decision"] == "HOLD_SCREEN"
    ligand = by_case["endogenous_ligand"]["observed"]
    assert ligand["parent"] == "Other Protein Target"
    assert ligand["gene"] == "IL5"
    multi = by_case["multifunction_protein"]["observed"]
    assert multi["parent"] == "Enzyme"
    assert multi["gene"] == "HSD3B1"
    receptor = by_case["catalytic_receptor"]["observed"]
    assert receptor["target_class"] == "Receptor"
    assert all(item["approved_gold"] is False for item in payload["examples"])


def test_committed_evidence_matches_rebuild() -> None:
    payload = build_inventory(ROOT)
    check_inventory(ROOT, payload)
    markdown = render_markdown(payload)
    assert "row_for_row_equal: None" in markdown
    stored = json.loads(
        (
            ROOT / "reports/evidence/target-gold-v13/rf211-taxonomy-inventory.json"
        ).read_text(encoding="utf-8")
    )
    assert (
        stored["gold_v13"]["comparison"]["status"]
        == payload["gold_v13"]["comparison"]["status"]
    )


def test_provider_axis_does_not_invent_a_gold_column() -> None:
    provider = next(axis for axis in AXES if axis["axis"] == "provider")
    assert "no Gold column named provider" in provider["existing_field"]
    field_names = {item["name"] for item in build_inventory(ROOT)["fields"]}
    assert "provider" not in field_names
    assert "effective_class" in field_names
    assert "target_xref_go_function" in field_names
    assert "target_ec_numbers" in field_names


def test_inventory_is_independent_of_local_tables(tmp_path: Path) -> None:
    expected = build_inventory(ROOT)
    for relative in expected["source_sha256"]:
        dest = tmp_path / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, dest)
    delta = tmp_path / "reports/local/old-copy/_delta_log"
    delta.mkdir(parents=True)
    (delta / "00000000000000000000.json").write_text(
        json.dumps({"metaData": {"id": expected["gold_v13"]["delta_id"]}}),
        encoding="utf-8",
    )
    assert build_inventory(tmp_path) == expected


def test_explicit_delta_check_cannot_rewrite_evidence(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as error:
        main(["--write", "--gold-delta", str(tmp_path)])
    assert error.value.code == 2


def test_delta_identity_checked_before_scanning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    import deltalake

    def foreign_table(path: str, *, version: int) -> object:
        assert version == 13
        return SimpleNamespace(metadata=lambda: SimpleNamespace(id="other"))

    monkeypatch.setattr(deltalake, "DeltaTable", foreign_table)
    with pytest.raises(ValueError, match="identity"):
        inspect_delta(tmp_path)


def test_delta_population_rejects_substitution_and_stale_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(inventory, "GOLD_ROWS", 2)
    monkeypatch.setattr(
        inventory, "GOLD_IDS_SHA256", hashlib.sha256(b"A\nB\n").hexdigest()
    )
    rows = [
        {
            "target_id": target,
            "_is_current": True,
            "target_class_profile_sha256": GOLD_PROFILE_SHA256,
        }
        for target in ("B", "A")
    ]
    inventory._validate_population(rows)
    for change, reason in (
        ({"target_id": "A"}, "duplicate"),
        ({"target_id": "C"}, "digest"),
        ({"_is_current": False}, "historical"),
        ({"target_class_profile_sha256": "other"}, "profile"),
    ):
        with pytest.raises(ValueError, match=reason):
            inventory._validate_population([rows[0] | change, rows[1]])


def test_role_uses_a_separate_review_reference_without_reinterpreting_subgroups() -> (
    None
):
    payload = build_inventory(ROOT)
    role = next(axis for axis in payload["axes"] if axis["axis"] == "role")
    assert role["target_key"] == "component_role_ref"
    assert role["entity_level"] == "component"
    assert role["cardinality"] == "0..1"
    assert "unknown" in role["absence"]
    assert role["target_key"] not in {item["name"] for item in payload["fields"]}
    assert payload["handoff"]["new_physical_columns"] == []
    adr = (
        ROOT
        / "docs/02-architecture/decisions/ADR-068-multidimensional-target-taxonomy.md"
    ).read_text(encoding="utf-8")
    assert adr.startswith(f"Version: {payload['adr_version']}\n")
    mapping = next(line for line in adr.splitlines() if line.startswith("| `role` |"))
    assert f"`{role['target_key']}`" in mapping
    assert "target_subgroup" not in mapping


_DECISIONS = ROOT / "docs/02-architecture/decisions"
_ADR = _DECISIONS / "ADR-068-multidimensional-target-taxonomy.md"
_TABLE = _DECISIONS / "notes/TC-RF-211-axes-correspondence-table.md"


def _axis_rows(text: str, heading: str, columns: int) -> dict[str, list[str]]:
    table = text.split(heading, 1)[1].split("\n\n", 1)[0]
    rows = {}
    for line in table.splitlines()[2:]:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        assert len(cells) == columns and all(cells)
        name = cells[0].strip("`")
        assert name not in rows
        rows[name] = cells
    return rows


def _check_accepted_axes(adr: str, appendix: str) -> None:
    assert "Status: Accepted" in adr.splitlines()[:7]
    assert "The owner approved a separate logical `component_role_ref`" in adr
    definitions = _axis_rows(adr, "| Source axis |", 9)
    mapping = _axis_rows(appendix, "| Ось B.1 |", 8)
    assert set(definitions) == set(mapping) == {item["axis"] for item in AXES}
    assert len(definitions) == 10
    for item in AXES:
        axis = item["axis"]
        decision, correspondence = definitions[axis], mapping[axis]
        assert decision[2].split()[0] == item["decision"]
        assert (
            correspondence[1].split()[0].rstrip(",")
            == {"keep": "сохранение", "split": "разделение"}[item["decision"]]
        )
        assert (
            decision[4:6]
            == correspondence[3:5]
            == [item["entity_level"], item["cardinality"]]
        )
        # Three composite or descriptive labels differ from their machine keys.
        key = {
            "provider": "provider dump",
            "catalysis": "`ec_assignment_status`",
            "provenance": "evidence envelope",
        }.get(axis, f"`{item['target_key']}`")
        assert key in decision[3] and key in correspondence[2]
    assert "target_subgroup" not in definitions["role"][3]
    assert "target_subgroup" not in mapping["role"][2]
    assert "`target_ec_numbers`" in definitions["catalysis"][-1]
    assert "`target_ec_numbers`" in mapping["catalysis"][-1]


def test_accepted_adr_and_correspondence_cover_the_same_ten_axes() -> None:
    assert len({item["axis"] for item in AXES}) == 10
    _check_accepted_axes(
        _ADR.read_text(encoding="utf-8"), _TABLE.read_text(encoding="utf-8")
    )


@pytest.mark.parametrize(
    ("document", "old", "new"),
    [
        ("adr", "Status: Accepted", "Status: Proposed"),
        ("adr", "| `family` |", "| `function` |"),
        ("adr", "| split from catalysis |", "| keep |"),
        ("adr", "logical `component_role_ref` |", "`target_subgroup` |"),
        ("appendix", "| `location` |", "| `process` |"),
        ("appendix", "| component | 0..1 |", "| target | 0..1 |"),
        ("appendix", "| component | 0..1 |", "| component | 0..n |"),
    ],
)
def test_accepted_axes_reject_drift(document: str, old: str, new: str) -> None:
    inputs = {
        "adr": _ADR.read_text(encoding="utf-8"),
        "appendix": _TABLE.read_text(encoding="utf-8"),
    }
    assert old in inputs[document]
    inputs[document] = inputs[document].replace(old, new, 1)
    with pytest.raises(AssertionError):
        _check_accepted_axes(**inputs)


_COMPATIBILITY = ROOT / "reports/evidence/target-gold-v13/rf211-compatibility.json"
_LEGACY_COLUMNS = {
    "iuphar_target_id",
    "iuphar_class",
    "iuphar_subclasses",
    "local_class",
    "local_subclasses",
    "effective_class",
    "effective_subclasses",
    "effective_source",
    "decision_status",
    "conflict_codes",
    "classification_evidence_refs",
    "target_working_subclass",
    "target_subgroup",
    "target_subclass_status",
    "target_subclass_evidence",
}


def _check_compatibility(receipt: dict) -> None:
    assert receipt["decision"] == "ADR-068 1.2.0"
    assert receipt["target_contract"] == inventory.TARGET_CONTRACT
    assert receipt["composite_contract"] == inventory.COMPOSITE_CONTRACT
    assert receipt["keys"] == ["target_id", "entity_id", "primary_component_id"]
    assert (
        receipt["new_assignments"]
        == receipt["data_writes"]
        == receipt["new_columns"]
        == 0
    )
    assert receipt["production"] == inventory.PRODUCTION_DECISION == "NO_GO"
    delta = receipt["delta"]
    assert delta["id"] == inventory.GOLD_DELTA_ID
    assert delta["version"] == inventory.GOLD_VERSION
    assert delta["profile_sha256"] == GOLD_PROFILE_SHA256
    assert delta["ids_sha256"] == inventory.GOLD_IDS_SHA256
    assert delta["rows"] == GOLD_ROWS
    assert delta["inputs"]["full"] == delta["inputs"]["repeat"]
    assert delta["export_sha256_from_inventory"] == inventory.GOLD_PARQUET_SHA256
    assert inventory.GOLD_PARQUET_SHA256 not in delta["inputs"]["full"]["part_sha256"]
    route = receipt["route"]
    assert route["logical_reference"] == "component_role_ref"
    assert route["review_key"] == ["target", "component", "form", "review_version"]
    assert route["preserve"] == "target_subgroup"
    assert route["no_review"] == "unknown"
    assert route["conflict"] == "CONFLICT_HOLD"
    assert route["cardinality"] == "0..1"
    assert {item["name"] for item in receipt["fields"]} == _LEGACY_COLUMNS
    assert len(receipt["fields"]) == len(_LEGACY_COLUMNS)
    for field in receipt["fields"]:
        assert field["differences"] == 0
        assert field["before_sha256"] == field["after_sha256"]
        assert len(bytes.fromhex(field["before_sha256"])) == 32
        if field["name"] == "target_subgroup":
            assert field["populated"] == 848


def test_rf211_compatibility_preserves_the_historical_projection() -> None:
    receipt = json.loads(_COMPATIBILITY.read_bytes())
    _check_compatibility(receipt)
    sources = receipt["sources"]
    inputs = {
        _ADR,
        _TABLE,
        ROOT / "reports/evidence/target-gold-v13/rf211-taxonomy-inventory.json",
        ROOT / "src/iuphar_target_class/rf211_taxonomy_inventory.py",
    }
    assert set(sources) == {path.relative_to(ROOT).as_posix() for path in inputs}
    for path in inputs:
        content = path.read_bytes().replace(b"\r\n", b"\n")
        assert (
            hashlib.sha256(content).hexdigest()
            == sources[path.relative_to(ROOT).as_posix()]
        )


@pytest.mark.parametrize(
    ("section", "key", "changed"),
    [
        ("route", "logical_reference", "target_subgroup"),
        ("route", "no_review", "absent"),
        ("route", "review_key", ["target", "component", "review_version"]),
        ("route", "review_key", ["target", "form", "review_version"]),
        ("route", "cardinality", "0..n"),
        ("delta", "ids_sha256", "0" * 64),
        ("delta", "version", 14),
        ("delta", "rows", GOLD_ROWS - 1),
        ("fields", "after_sha256", "0" * 64),
        ("fields", "differences", 1),
    ],
)
def test_rf211_compatibility_rejects_drift(
    section: str, key: str, changed: object
) -> None:
    receipt = json.loads(_COMPATIBILITY.read_bytes())
    group = receipt[section]
    if section == "fields":
        group = next(item for item in group if item["name"] == "target_subgroup")
    group[key] = changed
    with pytest.raises(AssertionError):
        _check_compatibility(receipt)

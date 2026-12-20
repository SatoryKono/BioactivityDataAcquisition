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

"""Isolated RF-115 inventory: freeze stays BLOCKED without closed inputs."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iuphar_target_class.reference_coverage import (
    EXTENDED_REFERENCE_FIELDS,
    SUPPORTED_REFERENCE_FIELDS,
)
from iuphar_target_class.rf115_reference_inventory import (
    CLAIMED_CARDS,
    INDEPENDENT_COUNT,
    INDEPENDENT_LF_SHA256,
    INDEPENDENT_USER22_OVERLAP,
    INPUT_SHA256,
    L2C_HOLD_IDS,
    LEDGER_FIELDS,
    LEDGER_NAME,
    NAMED_CONTROL_IDS,
    PROPOSALS22_COUNT,
    PROPOSALS22_LF_SHA256,
    RULE_VERSION,
    SUMMARY_NAME,
    USER22_COUNT,
    USER22_LF_SHA256,
    _absent_paths,
    _require_absent,
    build_inventory,
    file_digest,
    lf_digest,
)
from iuphar_target_class.stage0.io import canonical_csv_bytes, canonical_json_bytes
from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).resolve().parents[3]
_EVIDENCE = _ROOT / "reports/evidence/target-gold-v13"


def _inventory() -> tuple[dict[str, object], list[dict[str, str]]]:
    return build_inventory(_ROOT)


def test_pinned_input_hashes_match_repository_bytes() -> None:
    for name, digest in INPUT_SHA256.items():
        assert file_digest(_EVIDENCE / name) == digest


def test_recomputed_cohorts_do_not_treat_user22_as_rf008_22() -> None:
    summary, _named = _inventory()
    recomputed = summary["recomputed"]
    assert isinstance(recomputed, dict)
    assert recomputed["independent_unique"] == INDEPENDENT_COUNT
    assert recomputed["user22_unique"] == USER22_COUNT
    assert recomputed["proposals_22_unique"] == PROPOSALS22_COUNT
    assert recomputed["independent_intersect_user22"] == INDEPENDENT_USER22_OVERLAP
    assert recomputed["independent_intersect_proposals_22"] == 0
    assert recomputed["independent_sorted_lf_sha256"] == INDEPENDENT_LF_SHA256
    assert recomputed["user22_sorted_lf_sha256"] == USER22_LF_SHA256
    assert recomputed["proposals_22_sorted_lf_sha256"] == PROPOSALS22_LF_SHA256
    assert lf_digest(NAMED_CONTROL_IDS) != INDEPENDENT_LF_SHA256


def test_freeze_stays_blocked_and_claimed_cards_are_not_gold() -> None:
    summary, named = _inventory()
    assert summary["freeze"] == "BLOCKED"
    assert summary["accepted_gain"] == 0
    assert summary["approved_gold_cards"] == 0
    assert summary["hold_is_gold"] is False
    assert summary["silver_writes"] == 0
    gold = summary["gold"]
    assert isinstance(gold, dict)
    assert gold["writes"] == 0
    claimed = summary["claimed"]
    assert isinstance(claimed, dict)
    assert claimed["cards"] == CLAIMED_CARDS
    assert claimed["status"] == "CLAIMED_UNVERIFIED"
    registry = summary["registry_979"]
    assert isinstance(registry, dict)
    assert registry["status"] == "BLOCKED"
    assert registry["decisions"] == 0
    protocol = summary["protocol_a"]
    assert isinstance(protocol, dict)
    assert protocol["status"] == "BLOCKED"
    rf100 = summary["rf100"]
    assert isinstance(rf100, dict)
    assert rf100["chembl"] == "READY"
    assert rf100["composite"] == "BLOCKED"
    assert all(row["subclass_status"] == "UNCONFIRMED" for row in named)
    assert all(row["hold_is_gold"] == "0" for row in named)


def test_rf008_field_sets_omit_effective_subclasses() -> None:
    fields = SUPPORTED_REFERENCE_FIELDS | EXTENDED_REFERENCE_FIELDS
    assert "effective_subclasses" not in fields
    summary, _named = _inventory()
    recomputed = summary["recomputed"]
    assert isinstance(recomputed, dict)
    assert recomputed["rf008_fields_include_effective_subclasses"] is False


def test_named_controls_keep_hold_and_require_separate_subclass_labels() -> None:
    _summary, named = _inventory()
    by_id = {row["target_id"]: row for row in named}
    assert tuple(sorted(by_id)) == NAMED_CONTROL_IDS
    transferase = by_id["CHEMBL2730"]
    assert transferase["in_user22"] == "1"
    assert transferase["in_independent_685"] == "0"
    assert transferase["class_observed"] == "Enzyme"
    assert transferase["reason"] == "TRANSFERASE_REQUIRES_SEPARATE_LABELING"
    lyase = by_id["CHEMBL4523497"]
    assert lyase["reason"] == "LYASE_REQUIRES_SEPARATE_LABELING"
    for target_id in L2C_HOLD_IDS:
        row = by_id[target_id]
        assert row["in_l2c"] == "1"
        assert row["prior_independent_verdict"] == "HOLD"
        assert row["reason"] == "L2C_PARENT_ROLE_HOLD_NOT_GOLD"
    for target_id in ("CHEMBL2364674", "CHEMBL2364679"):
        row = by_id[target_id]
        assert row["in_independent_685"] == "0"
        assert row["in_user22"] == "0"
        assert row["reason"] == "GOLD_SUBCLASS_LOSS_UNCONFIRMED"
    published = json.dumps(named)
    assert "Transferase" not in published
    assert "Lyase" not in published
    assert "Hydrolase" not in published


def test_published_artifacts_match_rebuild() -> None:
    summary, named = _inventory()
    assert summary["rule_version"] == RULE_VERSION
    published = json.loads((_EVIDENCE / SUMMARY_NAME).read_bytes())
    assert published == summary
    assert (_EVIDENCE / SUMMARY_NAME).read_bytes() == canonical_json_bytes(summary)
    assert (_EVIDENCE / LEDGER_NAME).read_bytes() == canonical_csv_bytes(
        LEDGER_FIELDS, named
    )


@pytest.mark.parametrize(
    "path",
    [
        "src/iuphar_target_class/rf115_reference_inventory.py",
        "docs/05-operations/runbooks/iuphar-rf115-reference-inventory.md",
        "reports/evidence/target-gold-v13/rf115-reference-inventory.json",
        "reports/evidence/target-gold-v13/rf115-named-controls.csv",
    ],
)
def test_shadow_compare_routes_rf115_inventory(path: str) -> None:
    """RF-115 inventory paths keep an explicit Class-lane shadow route."""
    selection = build_shadow_compare([path], repo_root=_ROOT)
    assert (
        "tests/unit/iuphar_target_class/test_rf115_reference_inventory.py"
        in selection["selected"]
    )
    assert selection["covers_full_suite"] is False


def test_absent_blind_and_registry_inputs_stay_absent() -> None:
    summary, _named = _inventory()
    inputs = summary["inputs"]
    assert isinstance(inputs, dict)
    absent = inputs["absent"]
    assert isinstance(absent, dict)
    assert set(absent.values()) == {"ABSENT"}
    assert not (
        _ROOT / "configs/reference/iuphar/reviewed-subclasses/v1/input.csv"
    ).exists()
    assert not (_EVIDENCE / "blind-review-v2.csv").exists()


@pytest.mark.parametrize("name", ["protocol-A-254-ids", "rf008-class-control-90-ids"])
@pytest.mark.parametrize("suffix", ["", ".csv", ".json"])
def test_new_control_inputs_require_review(
    tmp_path: Path, name: str, suffix: str
) -> None:
    evidence = tmp_path / "reports/evidence/target-gold-v13"
    evidence.mkdir(parents=True)
    (evidence / (name + suffix)).touch()
    with pytest.raises(ValueError, match=name):
        _require_absent(_absent_paths(tmp_path))

"""Replay the #14798 RF-111 protocol run from committed inputs."""

from __future__ import annotations

import csv
import json
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[3]
_OUT = _ROOT / "reports/evidence/14798"
_PIN = _ROOT / "reports/evidence/14797/input-manifest.json"
_GOLD = _ROOT / "reports/evidence/target-gold-v13"
_OWNER = _ROOT / "reports/evidence/14782/decisions-979.csv"


def _sha(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _id_sha(ids: set[str]) -> str:
    payload = "".join(f"{key}\n" for key in sorted(ids)).encode("utf-8")
    return sha256(payload).hexdigest()


def _csv_ids(path: Path) -> set[str]:
    with path.open(newline="", encoding="utf-8") as handle:
        return {row["target_id"] for row in csv.DictReader(handle)}


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _manifest() -> dict[str, object]:
    payload = json.loads(_PIN.read_bytes())
    if not isinstance(payload, dict):
        raise TypeError("14797 manifest is not an object")
    return payload


def _run() -> dict[str, object]:
    payload = json.loads((_OUT / "run.json").read_bytes())
    if not isinstance(payload, dict):
        raise TypeError("14798 run is not an object")
    return payload


def _flag(value: object) -> str:
    return "1" if value else "0"


def test_committed_run_replays_pinned_cohorts_and_stays_blocked() -> None:
    manifest = _manifest()
    run = _run()
    controls = manifest["controls"]
    assert isinstance(controls, list)
    historical = {str(row["target_id"]) for row in controls}
    owner = _csv_ids(_OWNER)
    added = _csv_ids(_GOLD / "rf005a-independent.csv")
    blind_doc = json.loads((_GOLD / "rf115-inputs.json").read_bytes())
    blind = set(blind_doc["accepted_as_blank_input_only"])
    groups = manifest["groups"]
    overlap = manifest["overlap"]
    assert isinstance(groups, dict)
    assert isinstance(overlap, dict)
    assert _id_sha(historical) == groups["historical"]["sorted_id_lf_sha256"]
    assert _id_sha(owner) == groups["registry"]["sorted_id_lf_sha256"]
    assert _id_sha(added) == groups["added_parents"]["sorted_id_lf_sha256"]
    assert _id_sha(blind) == groups["blind"]["sorted_id_lf_sha256"]
    assert _id_sha(owner & added) == groups["registry_and_added"]["sorted_id_lf_sha256"]
    outside = blind - owner - added
    assert _id_sha(outside) == groups["outside_controls"]["sorted_id_lf_sha256"]
    assert historical & added == set()
    assert historical & owner == set(overlap["shared_target_ids"])
    assert len(owner) + len(added) - len(owner & added) + len(outside) == 1536

    rf008 = _rows(_OUT / "rf008-cases.csv")
    rf115 = _rows(_OUT / "rf115-cases.csv")
    assert [row["target_id"] for row in rf008] == sorted(historical)
    assert [row["target_id"] for row in rf115] == sorted(blind)
    by_id = {str(row["target_id"]): row for row in controls}
    for row in rf008:
        pinned = by_id[row["target_id"]]
        assert row["cohort"] == pinned["cohort"]
        assert row["gold_v13"] == _flag(pinned["gold_v13"])
        assert row["exclusion_from_gold"] == (pinned["exclusion_from_gold"] or "")
        assert row["overlap_registry_979"] == _flag(pinned["overlap_registry_979"])
        assert row["overlap_added_685"] == _flag(pinned["overlap_added_685"])
        assert row["source_links"] == str(pinned["source_links"])
        assert row["scientific_disposition"] == "remainder"
        if pinned["gold_v13"]:
            assert row["composition_disposition"] == "accepted"
        else:
            assert row["composition_disposition"] == "rejected"
            assert row["composition_reason"].startswith("excluded_from_gold_v13:")
    assert sum(row["composition_disposition"] == "accepted" for row in rf008) == 92
    rejected = [row for row in rf008 if row["composition_disposition"] == "rejected"]
    assert len(rejected) == 20
    assert {row["exclusion_from_gold"] for row in rejected} == {
        "unicellular",
        "acellular",
    }
    assert sum(row["exclusion_from_gold"] == "acellular" for row in rejected) == 1

    panels = {
        "registry_979": 0,
        "added_685": 0,
        "registry_and_added": 0,
        "outside_control": 0,
    }
    for row in rf115:
        target_id = row["target_id"]
        in_owner = target_id in owner
        in_added = target_id in added
        if in_owner and in_added:
            expected = "registry_and_added"
        elif in_owner:
            expected = "registry_979"
        elif in_added:
            expected = "added_685"
        else:
            expected = "outside_control"
        assert row["panel"] == expected
        assert row["disposition"] == "remainder"
        assert row["reason"] == "NO_INDEPENDENT_LABEL_FREEZE_BLOCKED"
        panels[expected] += 1
    assert panels == {
        "registry_979": 751,
        "added_685": 457,
        "registry_and_added": 228,
        "outside_control": 100,
    }

    assert run["check_status"] == "BLOCKED"
    assert run["release_decision"] == "NO-GO"
    assert run["new_rf008_receipt"] is None
    assert run["biological_accuracy_accepted"] is False
    assert run["rf008_cases_sha256"] == _sha(_OUT / "rf008-cases.csv")
    assert run["rf115_cases_sha256"] == _sha(_OUT / "rf115-cases.csv")
    assert run["input_manifest_sha256"] == _sha(_PIN)
    assert run["protocol_sha256"] == _sha(_ROOT / "reports/evidence/14797/protocol.md")
    input_sha = run["input_sha256"]
    assert isinstance(input_sha, dict)
    for relative, expected in input_sha.items():
        assert _sha(_ROOT / relative) == expected
    prerequisites = run["prerequisites"]
    assert isinstance(prerequisites, dict)
    assert prerequisites["qualified_l2d_candidate"] is False
    assert prerequisites["gold_sampling_started"] is False
    assert prerequisites["independent_seed"] is None
    assert prerequisites["new_rf008_command"] == "NOT_RUN"
    assert blind_doc["freeze"] == "BLOCKED"
    assert blind_doc["independent_review"] == "PENDING"
    # RF-109 may stage the pinned, unadmitted template after the RF-111 run.
    catalog = _ROOT / "configs/reference/iuphar"
    directory = catalog / "v37-offline-l2d"
    template = directory / "profile-offline.template.json"
    assert list(catalog.glob("*l2d*")) == [directory]
    assert list(directory.iterdir()) == [template]
    assert template.resolve() == template
    assert _sha(template) == (
        "e1ad32a8dd861809e8d7608a79617d63ed2341e4d5b014b717100081cae0e1cf"
    )
    assert json.loads(template.read_bytes())["acceptance"] is None


def test_historical_receipts_are_rebound_and_not_reused() -> None:
    manifest = _manifest()
    run = _run()
    qualification = json.loads((_GOLD / "rf005b-qualification.json").read_bytes())
    historical = manifest["historical_rf008"]
    rebound = run["historical_rf008_rebinding"]
    assert isinstance(historical, dict)
    assert isinstance(rebound, dict)
    for name, pinned in historical.items():
        observed = qualification["rf008"][name]
        assert observed["receipt"] == pinned["receipt"]
        assert observed["run_id"] == pinned["run_id"]
        assert observed["biological_accuracy_accepted"] is False
        assert rebound[name]["reused_as_new_rf111_receipt"] is False
        assert rebound[name]["receipt"] != run["new_rf008_receipt"]


def test_named_ledger_rejects_drop_duplicate_and_substitution() -> None:
    rows = _rows(_OUT / "rf115-cases.csv")
    ids = [row["target_id"] for row in rows]
    groups = _manifest()["groups"]
    assert isinstance(groups, dict)
    pinned = groups["blind"]["sorted_id_lf_sha256"]
    assert _id_sha(set(ids)) == pinned
    dropped = ids[1:]
    duplicated = [*ids, ids[0]]
    substituted = ["CHEMBL999999999", *ids[1:]]
    assert len(dropped) != 1536
    assert _id_sha(set(dropped)) != pinned
    assert len(set(duplicated)) == 1536
    assert len(duplicated) != len(set(duplicated))
    assert len(substituted) == 1536
    assert _id_sha(set(substituted)) != pinned


def test_parent_match_with_extra_or_lost_subclass_is_not_a_full_set_pass() -> None:
    expected = ["Hydrolase", "Peptidase"]
    parent_only = ["Hydrolase"]
    extra = ["Hydrolase", "Kinase", "Peptidase"]
    lost_same_count = ["Hydrolase", "Kinase"]
    assert parent_only != expected
    assert extra != expected
    assert lost_same_count != expected
    assert len(lost_same_count) == len(expected)
    run = _run()
    counts = run["counts"]
    assert isinstance(counts, dict)
    assert counts["accepted_scientific"] == 0
    assert counts["rf115_remainder"] == 1536


def _weighted_share(
    known_correct: list[Fraction],
    known_checked: list[Fraction],
    unknown_weights: list[Fraction],
) -> tuple[Fraction, Fraction, Fraction]:
    numerator = sum(known_correct, Fraction(0))
    checked = sum(known_checked, Fraction(0))
    unknown = sum(unknown_weights, Fraction(0))
    return (
        numerator / checked,
        numerator / (checked + unknown),
        (numerator + unknown) / (checked + unknown),
    )


def _refuse_empty_stratum(*, selected_groups: int) -> None:
    if selected_groups < 1:
        raise ValueError("empty stratum")


def test_hand_check_weights_missing_conclusion_and_empty_stratum() -> None:
    weight_a = Fraction(2)
    weight_b = Fraction(3, 2)
    share, low, high = _weighted_share(
        [weight_a, weight_b],
        [weight_a, weight_a, weight_b],
        [weight_b],
    )
    assert share == Fraction(7, 11)
    assert low == Fraction(1, 2)
    assert high == Fraction(5, 7)
    doubled_component, _, _ = _weighted_share(
        [weight_a, weight_a, weight_b],
        [weight_a, weight_a, weight_a, weight_b],
        [weight_b],
    )
    assert doubled_component != share
    run = _run()
    hand = run["hand_check"]
    assert isinstance(hand, dict)
    assert hand["share_known_checked"] == "7/11"
    assert hand["bound_unknown_as_wrong"] == "1/2"
    assert hand["bound_unknown_as_correct"] == "5/7"
    assert hand["repeated_component_counted_once"] is True
    assert hand["seed"] is None
    assert hand["real_gold_sampling"] == "NOT_RUN"
    with pytest.raises(ValueError, match="empty stratum"):
        _refuse_empty_stratum(selected_groups=0)


def test_missing_conclusion_is_not_counted_correct_in_the_known_share() -> None:
    weight = Fraction(3, 2)
    share, _, _ = _weighted_share([weight], [weight, weight], [])
    treated_missing_as_correct, _, _ = _weighted_share(
        [weight, weight],
        [weight, weight],
        [],
    )
    assert share == Fraction(1, 2)
    assert treated_missing_as_correct == 1
    assert share != treated_missing_as_correct


def test_blank_card_and_historical_pass_are_not_scientific_acceptance() -> None:
    run = _run()
    rf115 = _rows(_OUT / "rf115-cases.csv")
    assert {row["disposition"] for row in rf115} == {"remainder"}
    rebound = run["historical_rf008_rebinding"]
    assert isinstance(rebound, dict)
    assert all(item["status"] == "PASS" for item in rebound.values())
    assert run["biological_accuracy_accepted"] is False
    assert run["check_status"] != "PASS"


def _verify_frame(rows: list[dict[str, str]]) -> set[str]:
    silver = {r["target_id"] for r in rows}
    assert len(silver) == len(rows)
    assert {r["gold"] for r in rows} == {"True", "False"}
    gold = {r["target_id"] for r in rows if r["gold"] == "True"}
    groups = json.loads(_PIN.read_bytes())["groups"]
    for name, keys in (("silver", silver), ("gold", gold)):
        assert _id_sha(keys) == groups[name]["sorted_id_lf_sha256"]
        assert len(keys) == groups[name]["count"]
    return gold


@pytest.mark.parametrize("field", ["duplicate", "substitution", "swap", "invalid"])
def test_reconciliation_rejects_frame_drift(field: str) -> None:
    rows = _rows(_OUT.parent / "14801/targets.csv")
    first = next(r for r in rows if r["gold"] == "True")
    if field == "duplicate":
        rows.append(first)
    elif field == "substitution":
        first["target_id"] = "CHEMBL999999999"
    elif field == "swap":
        other = next(r for r in rows if r["gold"] == "False")
        first["gold"], other["gold"] = other["gold"], first["gold"]
    else:
        first["gold"] = "true"
    with pytest.raises(AssertionError):
        _verify_frame(rows)


_AUDIT = _OUT / "reconciliation-14799/recount.json"


def test_reconciliation_binds_sources_and_keeps_both_outcomes_blocked() -> None:
    audit = json.loads(_AUDIT.read_bytes())
    run = _run()
    assert (audit["issue"], audit["parent"], audit["protocol"]) == (
        14799,
        14626,
        run["protocol"],
    )
    pins = audit["input_sha256"]
    assert set(pins) == {
        "14797/protocol.md",
        "14797/input-manifest.json",
        "14798/run.json",
        "14798/rf008-cases.csv",
        "14798/rf115-cases.csv",
        "14801/run.json",
        "14801/targets.csv",
        "14878/integration.json",
        "target-gold-v13/qualification.json",
        "target-gold-v13/rf003b-pairs.csv",
    }
    for name, digest in pins.items():
        assert _sha(_OUT.parent / name) == digest
    for name, digest in json.loads((_OUT / "run.json").read_bytes())[
        "input_sha256"
    ].items():
        assert _sha(_ROOT / name) == digest
    regression = json.loads((_OUT.parent / "14801/run.json").read_bytes())
    assert regression["output_sha256"]["targets.csv"] == pins["14801/targets.csv"]
    for layer in ("silver", "gold"):
        assert (
            regression["versions"][layer]
            == json.loads(_PIN.read_bytes())["frames"][layer]
        )
    assert regression["qualified"] is False
    assert run["new_rf008_receipt"] is None
    assert audit["qualification"] == {
        "candidate_sha256": None,
        "rf008": "BLOCKED",
        "rf115": "BLOCKED",
        "receipt": None,
        "approved_reference": None,
        "seed": None,
        "accuracy": None,
        "decision": "NO-GO",
        "parent_ready": False,
        "production_admitted": False,
    }


def test_reconciliation_rebuilds_both_panels_from_recovered_frame() -> None:
    audit = json.loads(_AUDIT.read_bytes())
    rows = _rows(_OUT.parent / "14801/targets.csv")
    gold = _verify_frame(rows)
    silver = {r["target_id"] for r in rows}
    assert audit["frames"] == {
        "source": "14801/targets.csv",
        "silver": len(rows),
        "gold": len(gold),
        "silver_only": len(silver - gold),
        "unverified_candidate_evidence": len(silver),
        "unsampled_gold": len(gold),
    }
    controls = _rows(_OUT / "rf008-cases.csv")
    old = {r["target_id"] for r in controls}
    blind = _csv_ids(_OUT / "rf115-cases.csv")
    assert old <= silver and blind <= gold
    assert old & blind == old & _csv_ids(_OWNER)
    for row in controls:
        inside = row["target_id"] in gold
        assert row["gold_v13"] == _flag(inside)
        assert row["composition_disposition"] == ("accepted" if inside else "rejected")
        assert (
            row["scientific_reason"]
            == "NO_QUALIFIED_L2D_CANDIDATE_AND_NO_INDEPENDENT_FREEZE"
        )
    sources = [
        s for c in json.loads(_PIN.read_bytes())["controls"] for s in c["source_sha256"]
    ]
    assert audit["panels"] == {
        "rf008": {
            "source": "14798/rf008-cases.csv",
            "named": len(old),
            "gold_eligible": len(old & gold),
            "excluded": {
                reason: sum(r["exclusion_from_gold"] == reason for r in controls)
                for reason in ("unicellular", "acellular")
            },
            "source_links": len(sources),
            "distinct_source_hashes": len(set(sources)),
            "scientific_remainder": len(old),
        },
        "rf115": {
            "source": "14798/rf115-cases.csv",
            "named": len(blind),
            "scientific_remainder": len(blind),
        },
        "intersection": len(old & blind),
        "union": len(old | blind),
        "union_in_gold": len((old | blind) & gold),
    }


def test_reconciliation_keeps_donors_and_recipients_together() -> None:
    audit = json.loads(_AUDIT.read_bytes())
    links = json.loads((_OUT.parent / "14878/integration.json").read_bytes())
    edges = {
        (r["target_id"], r["matched_id"]) for r in _rows(_GOLD / "rf003b-pairs.csv")
    }
    assert edges == {(p["target_id"], p["matched_id"]) for p in links["pairs"]}
    groups = {r["target_id"]: r["component_group"] for r in links["recipients"]}
    donors = {r["matched_id"] for r in links["donors"]}
    assert groups.keys() == {i for i, _ in edges}
    assert donors == {j for _, j in edges}
    assert donors.isdisjoint(groups)
    assert len({(groups[i], j) for i, j in edges}) == len(donors)
    gold = _verify_frame(_rows(_OUT.parent / "14801/targets.csv"))
    assert donors | groups.keys() <= gold
    panels = _csv_ids(_OUT / "rf008-cases.csv") | _csv_ids(_OUT / "rf115-cases.csv")
    linked = len(set(groups.values()))
    assert audit["known_links"] == {
        "pairs": len(edges),
        "recipients": len(groups),
        "donors": len(donors),
        "linked_groups": linked,
        "groups_including_singletons": len(gold - donors - groups.keys()) + linked,
        "complete": False,
        "donors_on_panels": len(donors & panels),
        "recipients_on_panels": len(groups.keys() & panels),
    }


def test_reconciliation_detects_archived_probability_and_recomputes_variance() -> None:
    audit = json.loads(_AUDIT.read_bytes())["synthetic"]
    hand = json.loads((_OUT / "run.json").read_bytes())["hand_check"]
    a, b = hand["stratum_a"], hand["stratum_b"]
    assert Fraction(b["n"], b["N"]) != Fraction(b["inclusion_probability"])
    assert audit["archived_design_check"] == "FAIL"
    sizes, unequal = audit["replays"]
    assert sizes["populations"] == [a["N"], b["N"]] == [4, 4]
    assert unequal["populations"] == [4, 3]
    for case in (sizes, unequal):
        assert case["selected"] == [a["n"], b["n"]] == [2, 2]
        n_a, n_b = case["populations"]
        wa, wb = Fraction(n_a, 2), Fraction(n_b, 2)
        assert case["weights"] == [str(wa), str(wb)]
        assert case["probabilities"] == [str(1 / wa), str(1 / wb)]
        # A has one correct component (observed twice) and one error.
        # B has one correct component and one unknown, with residual zero.
        correct, checked = wa + wb, 2 * wa + wb
        ratio = correct / checked
        assert case["numerator"] == str(correct)
        assert case["denominator"] == str(checked)
        assert case["known_share"] == str(ratio)
        assert case["lower"] == str(correct / (checked + wb))
        assert case["upper"] == str((correct + wb) / (checked + wb))
        # For two sampled groups the residual sample variance is (z1-z2)^2 / 2.
        var_a = Fraction(n_a * (n_a - 2), 4)
        var_b = Fraction(n_b * (n_b - 2), 4) * (1 - ratio) ** 2
        assert case["variance"] == str((var_a + var_b) / checked**2)

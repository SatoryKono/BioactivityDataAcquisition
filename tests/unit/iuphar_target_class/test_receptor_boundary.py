"""TC-RF-209 checks pinned identities and refuses invented cohort verdicts."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
from iuphar_target_class.hierarchy import FamilyPath
from iuphar_target_class.receptor_boundary import (
    BLOCKED,
    HOLD,
    NOT_VERIFIABLE,
    RELATED_ABSENT,
    chembl3875_axes,
    name_authorizes_class_change,
    name_marker_present,
    official_fields_unchanged,
    related_protein_hold,
    replay_receptor_paths,
    tspo_assignment_confirmed,
    verify_receptor_boundary,
)

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).resolve().parents[3]
_GOLD = _ROOT / "reports/evidence/target-gold-v13"
_RAW = (
    _ROOT
    / "configs/reference/iuphar/2026.3.1/sources/acquisition/raw"
    / "targets_and_families.csv"
)
_IDENTITY = (
    _ROOT / "tests/fixtures/iuphar/target-classification-rf003/identity-check.json"
)


def _csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _raw_targets() -> dict[str, dict[str, str]]:
    lines = _RAW.read_text(encoding="utf-8").splitlines()
    rows = list(csv.DictReader(lines[1:]))
    return {row["Target id"]: row for row in rows}


def _review(name: str, target_id: str) -> dict[str, str]:
    return next(row for row in _csv(_GOLD / name) if row["target_id"] == target_id)


def _object(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return value


def _rows(value: object) -> list[dict[str, object]]:
    assert isinstance(value, list)
    return [_object(item) for item in value]


def test_missing_cohorts_stay_blocked_and_do_not_invent_ids() -> None:
    report = verify_receptor_boundary()
    assert report["status"] == BLOCKED
    assert report["write_allowed"] is False
    assert report["independent_review"] == NOT_VERIFIABLE
    assert report["original_count"] is None
    assert report["transition_count"] is None
    assert report["intersection"] is None
    assert report["new_assignments"] == 0
    official = {"iuphar_class": "Other Protein Target", "iuphar_subclasses": "[]"}
    assert official_fields_unchanged(official, dict(official))
    assert not official_fields_unchanged(
        official, {**official, "iuphar_class": "Receptor"}
    )
    assert "original_receptors_20" in report["missing_inputs"]
    assert "receptor_transitions_21" in report["missing_inputs"]
    assert "hydrolase_substitutions_20" in report["missing_inputs"]
    assert "gpcr_substitutions_86" in report["missing_inputs"]
    assert "appendix_a_signed_protocol" in report["missing_inputs"]


def test_supplied_lists_are_rejected_when_size_is_kept_but_ids_repeat() -> None:
    repeated = [f"CHEMBL{index}" for index in range(19)] + ["CHEMBL0"]
    report = verify_receptor_boundary(original_receptors=repeated)
    assert report["status"] == BLOCKED
    assert "original_receptors_20_identity" in report["missing_inputs"]


def test_pinned_tspo_pair_rejects_accession_swaps_both_ways() -> None:
    identity = json.loads(_IDENTITY.read_text(encoding="utf-8"))
    chembl = identity["chembl_silver"]["targets"]
    assert chembl["CHEMBL5139"] == {
        "accession": "B1AH88",
        "component_id": "3443",
        "taxon": "9606",
    }
    assert "CHEMBL5742" not in chembl
    review_5139 = _review("rf002b-review.csv", "CHEMBL5139")
    review_5742 = _review("rf002b-review.csv", "CHEMBL5742")
    assert review_5139["primary_accession"] == "B1AH88"
    assert review_5139["decision"] == "HOLD_DIFFERENT_ACCESSION"
    assert review_5742["primary_accession"] == "P30536"
    assert review_5742["gtopdb_accession"] == "P30536"
    raw = _raw_targets()["2879"]
    assert raw["Human SwissProt"] == "P30536"
    assert raw["HGNC id"] == "1158"
    assert raw["Type"] == "other_protein"
    assert "B1AH88" not in raw["Human SwissProt"].split("|")
    assert tspo_assignment_confirmed("CHEMBL5139", "9606", "3443", "B1AH88")
    assert not tspo_assignment_confirmed("CHEMBL5139", "9606", "3443", "P30536")
    assert not tspo_assignment_confirmed("CHEMBL5139", "9606", "4097", "B1AH88")
    assert tspo_assignment_confirmed("CHEMBL5742", "9606", "4097", "P30536")
    assert not tspo_assignment_confirmed("CHEMBL5742", "9606", "4097", "B1AH88")
    assert not tspo_assignment_confirmed("CHEMBL5742", "9606", "3443", "P30536")
    assert not tspo_assignment_confirmed("CHEMBL5742", "9606", "unverified", "P30536")
    remaining = {row["target_id"]: row for row in _csv(_GOLD / "rf005c-remaining.csv")}
    assert remaining["CHEMBL5139"]["parent"] == "Other Protein Target"
    assert remaining["CHEMBL5742"]["parent"] == "Other Protein Target"


def test_sigma_names_do_not_override_official_other_protein_type() -> None:
    raw = _raw_targets()
    assert raw["2553"]["HGNC symbol"] == "TMEM97"
    assert raw["2553"]["Human SwissProt"] == "Q5BJF2"
    assert raw["2553"]["Type"] == "other_protein"
    assert raw["2552"]["HGNC symbol"] == "SIGMAR1"
    assert raw["2552"]["Human SwissProt"] == "Q99720"
    assert raw["2552"]["Rat SwissProt"] == "Q9R0C9"
    assert raw["2552"]["Mouse SwissProt"] == "O55242"
    human = _review("rf001b-review.csv", "CHEMBL4105907")
    sigma = _review("rf001b-review.csv", "CHEMBL287")
    assert human["uniprot"] == "Q5BJF2" and human["component_id"] == "17759"
    assert sigma["uniprot"] == "Q99720" and sigma["component_id"] == "186"
    assert human["parent"] == sigma["parent"] == "Other Protein Target"
    assert name_marker_present("Sigma2 receptor")
    assert not name_authorizes_class_change("Sigma2 receptor", "other_protein")
    assert not name_authorizes_class_change(raw["2552"]["Target name"], "other_protein")


def test_chembl3875_partial_axes_are_not_one_confirmed_link() -> None:
    raw = _raw_targets()["754"]
    assert raw["RGD symbol"] == "Mlnr"
    assert raw["Rat Entrez Gene"] == "252859"
    assert raw["Rat SwissProt"] == ""
    assert raw["MGI symbol"] == "Trhr2"
    assert raw["Mouse Entrez Gene"] == "170732"
    assert raw["Human SwissProt"] == ""
    human_mlnr = _raw_targets()["297"]
    assert human_mlnr["Human SwissProt"] == "O43193"
    assert human_mlnr["Family name"] == "Motilin receptor"
    identity = json.loads(_IDENTITY.read_text(encoding="utf-8"))
    assert identity["chembl_silver"]["targets"]["CHEMBL3875"]["accession"] == "A6IZR3"
    assert "Gene Names (primary)\tOrganism" in identity["tsv"]
    assert "A6IZR3\tA6IZR3_RAT\tMlnr\t10116\tunreviewed\t252859;" in identity["tsv"]
    pair = next(
        row
        for row in _csv(_GOLD / "rf003b-pairs.csv")
        if row["matched_id"] == "CHEMBL3875"
    )
    assert pair["matched_class"] == "Receptor"
    assert pair["transfer"] == "NO"
    assert pair["recipient_verdict"] == "DECISION_HOLD"
    assert "UNREVIEWED" in pair["constraints"]
    axes = chembl3875_axes()
    assert _object(axes["trhr2"])["confirmed_link"] is False
    assert _object(axes["mlnr"])["confirmed_link"] is False
    assert axes["union_fused"] is False
    assert axes["original_class_preserved"] is True
    assert axes["status"] == HOLD


def test_receptor_group_separates_unmapped_conflict_and_missing_function() -> None:
    mapped = FamilyPath("1", ("694", "1"), "")
    adhesion = FamilyPath("17", ("694", "17"), "")
    other = FamilyPath("999999", ("694", "999999"), "")
    confirmed = replay_receptor_paths(
        "G protein-coupled receptors",
        (mapped,),
        "2026.3.1",
        direct_function_evidence=True,
    )
    assert confirmed["combined_group"] == "A"
    assert confirmed["combined_reason"] == "reviewed_receptor_family"
    assert _rows(confirmed["paths"])[0]["reason"] == "reviewed_receptor_family"
    conflict = replay_receptor_paths(
        "G protein-coupled receptors",
        (mapped, adhesion),
        "2026.3.1",
        direct_function_evidence=True,
    )
    assert conflict["combined_reason"] == "conflicting_receptor_families"
    assert _rows(conflict["paths"])[1]["group"] == "Adhesion"
    unmapped = replay_receptor_paths(
        "G protein-coupled receptors",
        (mapped, other),
        "2026.3.1",
        direct_function_evidence=False,
    )
    assert unmapped["combined_reason"] == "unmapped_receptor_family"
    assert unmapped["function_reason"] == "missing_direct_receptor_function"
    stale = replay_receptor_paths(
        "G protein-coupled receptors",
        (mapped,),
        "unreviewed",
        direct_function_evidence=True,
    )
    assert stale["combined_reason"] == "unreviewed_receptor_release"
    assert stale["class_change"] is False


def test_related_proteins_absent_from_pinned_iuphar_stay_outside_counts() -> None:
    blob = _RAW.read_text(encoding="utf-8")
    for symbol in RELATED_ABSENT:
        assert symbol not in blob
        hold = related_protein_hold(symbol)
        assert hold["status"] == HOLD
        assert hold["counted_in_20"] is False
        assert hold["counted_in_86"] is False
        assert hold["class_change"] is False
    with pytest.raises(ValueError, match="unlisted"):
        related_protein_hold("TSPO")


def test_immune_and_coreceptor_controls_keep_other_protein_parent() -> None:
    remaining = {row["target_id"]: row for row in _csv(_GOLD / "rf005c-remaining.csv")}
    for target_id in (
        "CHEMBL2034810",
        "CHEMBL4630802",
        "CHEMBL1744526",
        "CHEMBL1842",
        "CHEMBL3218",
        "CHEMBL4523377",
        "CHEMBL2375202",
        "CHEMBL4630886",
    ):
        assert remaining[target_id]["parent"] == "Other Protein Target"
    aim2 = _review("rf001b-review.csv", "CHEMBL4630802")
    assert "рецептора не заменяет" in aim2["limitations"]
    ly96 = _raw_targets()["2890"]
    assert "co-receptor" in ly96["synonyms"]
    assert ly96["Type"] == "other_protein"
    assert not name_authorizes_class_change(ly96["Target name"], ly96["Type"])

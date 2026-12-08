"""Refine a confirmed provider subclass only through reviewed family IDs."""

import csv
import hashlib
import json
from pathlib import Path

import pytest
from iuphar_target_class.hierarchy import FamilyPath
from iuphar_target_class.receptor_groups import RECEPTOR_RULE, receptor_group

pytestmark = pytest.mark.unit


def _path(*nodes):
    return FamilyPath(nodes[-1], tuple(nodes), "")


def test_receptor_paths_require_concordant_reviewed_membership():
    gpcr = "G protein-coupled receptors"
    first, second = _path("694", "1"), _path("688", "694", "1")
    assert receptor_group(gpcr, (second, first), "2026.3.1")[0] == "A"
    assert receptor_group(gpcr, (first, _path("694", "17")), "2026.3.1") == (
        None,
        "conflicting_receptor_families",
    )
    assert receptor_group(gpcr, (first,), "unreviewed") == (
        None,
        "unreviewed_receptor_release",
    )
    for hint in (
        "7TM",
        "transcription factor",
        "receptor ligand",
        "Receptor.Nuclear receptor",
    ):
        assert receptor_group(hint, (), "2026.3.1")[0] is None
    assert receptor_group(gpcr, (_path("694"),), "2026.3.1")[0] is None


@pytest.mark.parametrize(
    ("family_id", "expected"),
    [
        ("4", "A"),  # Adrenoceptors
        ("20", "A"),  # Dopamine receptors
        ("11", "B"),  # Calcitonin receptors
        ("19", "B"),  # Corticotropin-releasing factor receptors
        ("12", "C"),  # Calcium-sensing receptor
        ("26", "C"),  # GABA-B receptors
        ("25", "Frizzled"),
        ("17", "Adhesion"),
    ],
)
def test_reviewed_gpcr_family_links(family_id, expected):
    gpcr = "G protein-coupled receptors"
    path = _path("688", "694", family_id)
    assert receptor_group(gpcr, (path,), "2026.3.1") == (
        expected,
        "reviewed_receptor_family",
    )
    assert receptor_group(gpcr, (path, _path("694", "999999")), "2026.3.1") == (
        None,
        "unmapped_receptor_family",
    )


def test_published_gpcr_evidence_binds_the_groups_to_pinned_ids():
    root = Path(__file__).resolve().parents[3] / "reports/evidence/13923"
    receipt = json.loads((root / "qualification.ndjson").read_text(encoding="utf-8"))
    assert receipt["rule_version"] == RECEPTOR_RULE
    for name, checksum in receipt["artifacts"].items():
        assert hashlib.sha256((root / name).read_bytes()).hexdigest() == checksum
    with (root / "family-evidence.tsv").open(encoding="utf-8", newline="") as stream:
        families = list(csv.DictReader(stream, delimiter="\t"))
    assert len(families) == receipt["initially_unmapped_families"] == 42
    for family in families:
        key = family["family_id"]
        assert receptor_group(
            "G protein-coupled receptors",
            (_path("694", key),),
            family["release"],
        ) == (family["group"], "reviewed_receptor_family")

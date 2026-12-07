"""Refine a confirmed provider subclass only through reviewed family IDs."""

import pytest
from iuphar_target_class.hierarchy import FamilyPath
from iuphar_target_class.receptor_groups import receptor_group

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

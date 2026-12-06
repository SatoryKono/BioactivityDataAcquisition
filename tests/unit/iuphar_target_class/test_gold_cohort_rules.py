"""Specificity checks for the Gold candidate selection, before biological review."""

import pytest

from iuphar_target_class.gold_cohort_rules import match_rules

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("name", "symbols", "terms", "expected"),
    [
        (
            "Solute carrier family 26 member 6",
            ["SLC26A6"],
            [],
            "Transporters.SLC superfamily of solute carriers",
        ),
        ("Solute carrier family 26 member 6", ["SLC26A9"], [], None),
        ("Solute carrier family 26 member 6 binding protein", ["SLC26A6"], [], None),
        (
            "Transient receptor potential cation channel subfamily C member 5",
            ["TRPC5"],
            [],
            "Ion Channel",
        ),
        (
            "Transient receptor potential cation channel subfamily C member 5",
            ["TRPA5"],
            [],
            None,
        ),
        (
            "Rho-related GTP-binding protein RhoC",
            ["RHOC"],
            [["GO:0003924", "GTPase activity"]],
            "Enzyme.Hydrolase",
        ),
        (
            "Rho-related GTP-binding protein RhoC",
            ["RHOC"],
            [["GO:0005525", "GTP binding"]],
            None,
        ),
        (
            "Rho guanine nucleotide exchange factor 6",
            ["ARHGEF6"],
            [["GO:0005085", "guanyl-nucleotide exchange factor activity"]],
            "Other Protein Target",
        ),
        (
            "Small ribosomal subunit protein uS3",
            [],
            [["GO:0003735", "structural constituent of ribosome"]],
            None,
        ),
        (
            "Small ribosomal subunit protein mS29",
            [],
            [["GO:0003735", "structural constituent of ribosome"]],
            None,
        ),
        (
            "Bone morphogenetic protein 1",
            ["BMP1"],
            [["GO:0008083", "growth factor activity"]],
            None,
        ),
        (
            "Fibroblast growth factor 14",
            ["FGF14"],
            [["GO:0008083", "growth factor activity"]],
            None,
        ),
        (
            "RNA-binding protein 12B",
            ["RBM12B"],
            [["GO:0003723", "RNA binding"]],
            "Other Protein Target",
        ),
        ("Uncharacterized protein", [], [["GO:0003723", "RNA binding"]], None),
        (
            "Translation initiation factor eIF2B subunit epsilon",
            ["EIF2B5"],
            [["GO:0003743", "translation initiation factor activity"]],
            None,
        ),
    ],
)
def test_family_identity_and_counterexamples(name, symbols, terms, expected):
    row = {
        "target_id": "SYNTHETIC",
        "pref_name": name,
        "target_type": "SINGLE PROTEIN",
        "gene_symbols": symbols,
        "go_functions": terms,
        "go_components": [],
        "target_ec_numbers": None,
    }
    matches = match_rules(row)
    assert [item["proposed_class"] for item in matches] == (
        [expected] if expected else []
    )
    assert all(item["rule_id"] and item["evidence"] for item in matches)
    assert match_rules({**row, "target_type": "PROTEIN COMPLEX"}) == []

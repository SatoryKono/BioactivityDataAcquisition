"""Bound human proteasome candidates for the reviewed Gold family policy.

The 19S motor (PDB 6MSB, 5GJQ) hydrolyses ATP. The noncatalytic lid
members (PMC12700817) and outer 20S ring (Reactome R-HSA-9907912)
have positive structural roles. Never inherit the EC of the complex.
These selectors confer no approval, even for an exact member match.
"""

from __future__ import annotations

from .gold_cohort_rules import RuleMatch
from .primary_component import PrimaryComponentFeatures

_PROTEIN_BINDING = "GO:0005515"
_MOTOR = "proteasome_psmc_v1"
_LID = "proteasome_psmd_v1"
_RING = "proteasome_psma_v1"
PROTEASOME_CLASSES = {
    _MOTOR: "Enzyme",
    _LID: "Other Protein Target",
    _RING: "Other Protein Target",
}
# UniProt primary accession and ChEMBL name suffix. PSMC numbering and
# subunit numbers differ. PSMD7 and PSMA6 have competing MF annotations.
_MEMBERS = {
    "PSMC1": (_MOTOR, "P62191", "4"),
    "PSMC2": (_MOTOR, "P35998", "7"),
    "PSMC3": (_MOTOR, "P17980", "6A"),
    "PSMC4": (_MOTOR, "P43686", "6B"),
    "PSMC5": (_MOTOR, "P62195", "8"),
    "PSMC6": (_MOTOR, "P62333", "10B"),
    "PSMD3": (_LID, "O43242", "3"),
    "PSMD6": (_LID, "Q15008", "6"),
    "PSMD8": (_LID, "P48556", "8"),
    "PSMD12": (_LID, "O00232", "12"),
    "PSMD13": (_LID, "Q9UNM6", "13"),
    "PSMA1": (_RING, "P25786", "1"),
    "PSMA2": (_RING, "P25787", "2"),
    "PSMA3": (_RING, "P25788", "3"),
    "PSMA5": (_RING, "P28066", "5"),
    "PSMA7": (_RING, "O14818", "7"),
}
_CONTEXT = {
    _MOTOR: ("26s proteasome regulatory subunit ", "GO:0008540"),
    _LID: ("26s proteasome non-atpase regulatory subunit ", "GO:0005838"),
    _RING: ("proteasome subunit alpha type-", "GO:0019773"),
}
# Fail closed on new functional annotations until reviewed. Cellular
# component membership alone cannot distinguish catalysts and regulators.
_ALLOWED_MF = {
    _MOTOR: {
        "GO:0003723",
        "GO:0005102",
        _PROTEIN_BINDING,
        "GO:0005524",
        "GO:0008134",
        "GO:0016887",
        "GO:0030674",
        "GO:0031531",
        "GO:0042802",
        "GO:0140296",
        "GO:0140297",
    },
    _LID: {_PROTEIN_BINDING, "GO:0005198", "GO:0030234"},
    _RING: {_PROTEIN_BINDING, "GO:0001530", "GO:0031625", "GO:0042802"},
}


def proteasome_candidate(
    pref_name: str, features: PrimaryComponentFeatures, *, ec_numbers: str | None
) -> RuleMatch | None:
    """Require a single projected human component and a reviewed function set."""
    member = _MEMBERS.get(features.gene_symbol or "")
    if member is None or features.taxon != "9606" or ec_numbers:
        return None
    rule, accession, suffix = member
    prefix, compartment = _CONTEXT[rule]
    if features.accession != accession or " ".join(pref_name.casefold().split()) != (
        prefix + suffix.casefold()
    ):
        return None
    cc = {q.go_id for q in features.go_terms if q.aspect == "CC"}
    mf = {q.go_id for q in features.go_terms if q.aspect == "MF"}
    if compartment not in cc or not mf or not mf <= _ALLOWED_MF[rule]:
        return None
    if rule == _MOTOR and "GO:0016887" not in mf:
        return None
    return {
        "rule_id": rule,
        "proposed_class": PROTEASOME_CLASSES[rule],
        "evidence": {
            "gene_symbol": features.gene_symbol,
            "accession": accession,
            "go_component": compartment,
            "go_functions": sorted(mf),
        },
    }

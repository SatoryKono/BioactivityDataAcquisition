"""Reviewed assertions scoped to an exact ChEMBL component, taxon and accession."""

from __future__ import annotations

from typing import NamedTuple


class SubclassReview(NamedTuple):
    accession: str
    component_id: str
    taxon: str
    label: str
    references: tuple[str, ...]
    form: str | None = None
    reaction_levels: tuple[tuple[int, ...], ...] = ()
    subgroup: str | None = None

    @property
    def codes(self) -> tuple[str, ...]:
        """Render verified EC levels, including a missing reaction number."""
        return tuple(
            ".".join(map(str, levels)) + (".-" if len(levels) == 3 else "")
            for levels in self.reaction_levels
        )


_REGULATORY = "Regulatory enzyme subunit"
_MULTI = "Multifunctional"

ENZYME_REVIEWS = {
    "CHEMBL1950": SubclassReview(
        "P01008", "273", "9606", "Enzyme inhibitor", ("UniProt:P01008",)
    ),
    "CHEMBL2117": SubclassReview(
        "O43741", "459", "9606", _REGULATORY, ("UniProt:O43741",)
    ),
    "CHEMBL2393": SubclassReview(
        "P54619", "735", "9606", _REGULATORY, ("UniProt:P54619",)
    ),
    "CHEMBL2453": SubclassReview(
        "Q9UGJ0", "794", "9606", _REGULATORY, ("UniProt:Q9UGJ0",)
    ),
    "CHEMBL2506": SubclassReview(
        "P27986", "846", "9606", _REGULATORY, ("UniProt:P27986",)
    ),
    "CHEMBL3143": SubclassReview(
        "P00451", "1468", "9606", "Enzyme cofactor", ("UniProt:P00451",)
    ),
    "CHEMBL3847": SubclassReview(
        "Q9Y478", "2164", "9606", _REGULATORY, ("UniProt:Q9Y478",)
    ),
    "CHEMBL3860": SubclassReview(
        "O43924", "2178", "9606", "Enzyme-associated protein", ("UniProt:O43924",)
    ),
    "CHEMBL4928": SubclassReview(
        "P10644", "3241", "9606", _REGULATORY, ("UniProt:P10644",)
    ),
    "CHEMBL1835": SubclassReview(
        "P24557",
        "135",
        "9606",
        _MULTI,
        ("UniProt:P24557", "PMID:22735388"),
        "Thromboxane-A synthase",
        ((4, 2, 1, 152), (5, 3, 99, 5)),
    ),
    "CHEMBL2172": SubclassReview(
        "Q925U2",
        "513",
        "10116",
        "Lyase",
        ("UniProt:Q925U2", "IUBMB:4.4.1.20"),
        "Leukotriene C4 synthase",
        ((2, 5, 1), (4, 4, 1, 20)),
    ),
    "CHEMBL2179": SubclassReview(
        "P04062",
        "520",
        "9606",
        _MULTI,
        ("UniProt:P04062", "PMID:24211208", "PMID:26724485"),
        "Lysosomal acid glucosylceramidase",
        ((2, 4, 1), (3, 2, 1), (3, 2, 1, 45), (3, 2, 1, 46)),
    ),
    "CHEMBL2392": SubclassReview(
        "P06746",
        "734",
        "9606",
        _MULTI,
        ("UniProt:P06746", "PMID:9572863"),
        "DNA polymerase beta",
        ((2, 7, 7, 7), (4, 2, 99), (4, 2, 99, 18)),
    ),
    "CHEMBL4834": SubclassReview(
        "Q9UP65",
        "3150",
        "9606",
        _MULTI,
        ("UniProt:Q9UP65", "PMID:15944408"),
        "Cytosolic phospholipase A2 gamma",
        ((2, 3, 1), (3, 1, 1, 4), (3, 1, 1, 5)),
    ),
    "CHEMBL4878": SubclassReview(
        "Q16678",
        "3194",
        "9606",
        _MULTI,
        ("UniProt:Q16678", "IUBMB:4.2.1.152"),
        "Cytochrome P450 1B1",
        ((1, 14, 14, 1), (4, 2, 1, 152)),
    ),
    "CHEMBL5216": SubclassReview(
        "P11172",
        "3516",
        "9606",
        _MULTI,
        ("UniProt:P11172", "PMID:8631878"),
        "Uridine 5'-monophosphate synthase",
        ((2, 4, 2, 10), (4, 1, 1, 23)),
    ),
}

TRANSPORTER_REVIEWS = {
    "CHEMBL3313": SubclassReview(
        "P81721",
        "1633",
        "7787",
        "SLC",
        ("UniProt:P81721", "GtoPdb:ligand:4759"),
        subgroup="SLC18",
    ),
    "CHEMBL4271": SubclassReview(
        "Q27963",
        "2590",
        "9913",
        "SLC",
        ("UniProt:Q27963", "PMID:8307150"),
        subgroup="SLC18",
    ),
}

TRANSPORTER_ROLE_REVIEWS = {
    "CHEMBL1971": SubclassReview(
        "O60706", "294", "9606", "KATP regulatory subunit", ("UniProt:O60706",)
    ),
    "CHEMBL2071": SubclassReview(
        "Q09428", "412", "9606", "KATP regulatory subunit", ("UniProt:Q09428",)
    ),
    "CHEMBL3256": SubclassReview(
        "P54709", "1577", "9606", "Non-catalytic beta subunit", ("UniProt:P54709",)
    ),
    "CHEMBL4771": SubclassReview(
        "P18598", "3087", "10116", "Non-catalytic beta subunit", ("UniProt:P18598",)
    ),
}

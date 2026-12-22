"""Reviewed assertions scoped to an exact ChEMBL component, taxon and accession."""

from __future__ import annotations

from collections.abc import Mapping

from bioetl.domain.normalization.target_ec_tokens import (
    SubclassReview as SubclassReview,
)

# Previously agreed RF-001b proposals. These identities are not provider IDs.
OTHER_PROTEIN_REVIEWS = {
    "CHEMBL1250349": SubclassReview(
        "P01109",
        "5176",
        "9031",
        "Basic helix-loop-helix (BHLH) TFs",
        ("InterPro:IPR050433", "InterPro:IPR011598", "PMID:29786076"),
        form="Myc proto-oncogene protein",
    ),
    "CHEMBL2311237": SubclassReview(
        "P63158",
        "7223",
        "10090",
        "High Mobility Group (HMG) proteins",
        ("GeneID:15289", "InterPro:IPR009071"),
        form="High mobility group protein B1",
    ),
    "CHEMBL4630804": SubclassReview(
        "O70305",
        "19419",
        "10090",
        "Ataxin proteins",
        ("GeneID:20239", "InterPro:IPR045117"),
        form="Ataxin-2",
    ),
    "CHEMBL4680035": SubclassReview(
        "Q62296",
        "19627",
        "10090",
        "TEAD (transcriptional enhanced associate domain) transcription factors",
        ("GeneID:21679", "InterPro:IPR000818"),
        form="Transcriptional enhancer factor TEF-3",
    ),
    "CHEMBL5045": SubclassReview(
        "Q6P6Q7",
        "3356",
        "10116",
        "STAT transcription factors",
        ("GeneID:25124", "InterPro:IPR001217", "InterPro:IPR035859"),
        form="Signal transducer and activator of transcription",
    ),
}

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

from bioetl.domain.normalization.profiles.chembl_protein_class import (  # noqa: E402
    RF107_TRANSPORTER_REVIEWS,
)
from bioetl.domain.normalization.profiles.chembl_target_component import (  # noqa: E402
    ION_CHANNEL_REVIEWS as ION_CHANNEL_REVIEWS,
)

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
    **RF107_TRANSPORTER_REVIEWS,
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


WORKING_REVIEW_SOURCE = "BioETL exact working subclass review"
WORKING_REVIEW_RULE = "reviewed-working-subclass-1.0.0"
WORKING_REVIEW_REASON = "independent_exact_protein_review"

_REVIEWS = {
    "CHEMBL3041": (
        "Receptor",
        SubclassReview(
            "P79350",
            "1368",
            "9913",
            "G protein-coupled receptors",
            ("UniProt:P79350", "PMID:10581406"),
            form="Mu-type opioid receptor",
        ),
    ),
    "CHEMBL4271": (
        "Transporter",
        TRANSPORTER_REVIEWS["CHEMBL4271"]._replace(
            form="Synaptic vesicular amine transporter"
        ),
    ),
}


def reviewed_working_subclass(
    evidence: Mapping[str, object], parent: object
) -> SubclassReview | None:
    """Resolve a reviewed family using the parent and exact component identity."""
    target = evidence.get("target_id")
    if not isinstance(target, str):
        return None
    scoped = _REVIEWS.get(target)
    if scoped is None:
        return None
    expected_parent, review = scoped
    actual = (
        parent,
        evidence.get("entity"),
        evidence.get("accession"),
        evidence.get("component_id"),
        evidence.get("taxon"),
    )
    expected = (
        expected_parent,
        "SINGLE PROTEIN",
        review.accession,
        review.component_id,
        review.taxon,
    )
    return review if actual == expected else None


def valid_reviewed_working_subclass(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> bool:
    """Reject a local assignment whose exact review does not match the row."""
    review = reviewed_working_subclass(evidence, row.get("effective_class"))
    if review is None:
        return False
    actual = (
        row.get("target_subclass_status"),
        row.get("decision_status"),
        row.get("target_working_subclass"),
        row.get("target_subgroup"),
        evidence.get("source"),
        evidence.get("rule_version"),
        evidence.get("reason"),
        evidence.get("admission"),
        evidence.get("form"),
        evidence.get("references"),
    )
    expected = (
        "local",
        "resolved",
        review.label,
        review.subgroup,
        WORKING_REVIEW_SOURCE,
        WORKING_REVIEW_RULE,
        WORKING_REVIEW_REASON,
        "candidate",
        review.form,
        list(review.references),
    )
    return actual == expected


NUCLEAR_RECEPTOR_SUBCLASS = "Nuclear receptor"
NUCLEAR_HORMONE = "Nuclear hormone receptor"
NUCLEAR_WORKING = "Nuclear hormone receptors"
NUCLEAR_RECEPTOR_MEMBERSHIP = {
    "iuphar_class": "Receptor",
    "iuphar_match_status": "matched",
    "target_subclass_status": "official",
    "target_working_subclass": NUCLEAR_WORKING,
}


def confirmed_nuclear_receptor(row: Mapping[str, object]) -> bool:
    """Use official classification from a matched provider target."""
    return all(
        row.get(field) == value for field, value in NUCLEAR_RECEPTOR_MEMBERSHIP.items()
    )


def _invalid_nuclear_spelling(row: Mapping[str, object], labels: list[object]) -> bool:
    legacy = (NUCLEAR_RECEPTOR_SUBCLASS, f"Receptor.{NUCLEAR_RECEPTOR_SUBCLASS}")
    scalar = (row.get("local_class"), row.get("target_working_subclass"))
    return any(value in legacy for value in scalar) or any(
        label in (*legacy, NUCLEAR_WORKING) for label in labels
    )


def valid_nuclear_membership(row: Mapping[str, object], labels: list[object]) -> bool:
    """Only a matched receptor supports the singular/plural V4 pair."""
    working = row.get("target_working_subclass")
    if _invalid_nuclear_spelling(row, labels):
        return False
    if NUCLEAR_HORMONE not in labels and working not in (
        NUCLEAR_HORMONE,
        NUCLEAR_WORKING,
    ):
        return True
    return (row.get("effective_class"), labels) == (
        "Receptor",
        [NUCLEAR_HORMONE],
    ) and confirmed_nuclear_receptor(row)


def projects_effective_subclass(row: Mapping[str, object]) -> bool:
    parent = row.get("effective_class")
    return (
        parent in ("Enzyme", "Transporter")
        or (parent == "Receptor" and confirmed_nuclear_receptor(row))
        or (
            parent == "Ion Channel" and str(row.get("target_id")) in ION_CHANNEL_REVIEWS
        )
    )

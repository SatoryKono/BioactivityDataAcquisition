"""Reviewed assertions scoped to an exact ChEMBL component, taxon and accession."""

from __future__ import annotations

from collections.abc import Mapping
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

_RF001A = "569c0da7f933c81c1823060cfd40ed4ac7a6ac4fb39c80d667d601655cdec6a8"  # pragma: allowlist secret
_RF003B = "bdc1a05d03348fccc59b9f27040893c369e9c8aba42b34c20f3763a8ea55a768"  # pragma: allowlist secret


def _ledger(packet: str, digest: str, target_id: str) -> str:
    return f"{packet}-review.csv@sha256:{digest}#{target_id}"


def _slc(
    accession: str,
    component_id: str,
    taxon: str,
    form: str,
    *references: str,
) -> SubclassReview:
    # RF-107: keep target_subgroup optional; family membership is not inferred
    # from the preferred name or an optional subgroup field.
    return SubclassReview(
        accession,
        component_id,
        taxon,
        "SLC",
        (f"UniProt:{accession}", *references),
        form=form,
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
    # RF-107 / #14622 — 20 SLC + one local V-type ATPases assignment.
    "CHEMBL1781859": _slc(
        "P46720",
        "4903",
        "10116",
        "Solute carrier organic anion transporter family member 1A1",
        "PMID:9918568",
        _ledger("rf001a", _RF001A, "CHEMBL1781859"),
    ),
    "CHEMBL1781861": _slc(
        "Q9QZX8",
        "4905",
        "10116",
        "Solute carrier organic anion transporter family member 1B2",
        "PMID:11677211",
        _ledger("rf001a", _RF001A, "CHEMBL1781861"),
    ),
    "CHEMBL2073692": _slc(
        "O88397",
        "5913",
        "10116",
        "Solute carrier organic anion transporter family member 1A5",
        "PMID:11093941",
        _ledger("rf001a", _RF001A, "CHEMBL2073692"),
    ),
    "CHEMBL2073696": _slc(
        "Q9QXZ6",
        "5917",
        "10090",
        "Solute carrier organic anion transporter family member 1A1",
        "PMID:10600646",
        _ledger("rf001a", _RF001A, "CHEMBL2073696"),
    ),
    "CHEMBL2073707": _slc(
        "P70502",
        "5928",
        "10116",
        "Solute carrier organic anion transporter family member 1A3",
        _ledger("rf003b", _RF003B, "CHEMBL2073707"),
    ),
    "CHEMBL2073715": _slc(
        "Q9WTN6",
        "5936",
        "10090",
        "Solute carrier family 22 member 21",
        "PMID:11010964",
        _ledger("rf001a", _RF001A, "CHEMBL2073715"),
    ),
    "CHEMBL2865": _slc(
        "P23791",
        "1195",
        "9986",
        "Sodium/hydrogen exchanger 1",
        "PMID:8244988",
        _ledger("rf001a", _RF001A, "CHEMBL2865"),
    ),
    "CHEMBL2986": _slc(
        "P27922",
        "1317",
        "9913",
        "Sodium-dependent dopamine transporter",
        "PMID:1722321",
        _ledger("rf001a", _RF001A, "CHEMBL2986"),
    ),
    "CHEMBL3494": _slc(
        "P48766",
        "1815",
        "10141",
        "Sodium/calcium exchanger 1",
        "PMID:7986817",
        _ledger("rf001a", _RF001A, "CHEMBL3494"),
    ),
    "CHEMBL3509590": _slc(
        "Q95KY9",
        "9825",
        "9913",
        "Solute carrier organic anion transporter family member",
        _ledger("rf003b", _RF003B, "CHEMBL3509590"),
    ),
    "CHEMBL3509595": _slc(
        "P36836",
        "9830",
        "9986",
        "Solute carrier family 15 member 1",
        _ledger("rf003b", _RF003B, "CHEMBL3509595"),
    ),
    "CHEMBL3770": _slc(
        "P50482",
        "2087",
        "9986",
        "Sodium/hydrogen exchanger 2",
        "PMID:7685025",
        _ledger("rf001a", _RF001A, "CHEMBL3770"),
    ),
    "CHEMBL4523388": _slc(
        "Q8CIW6",
        "18892",
        "10090",
        "Solute carrier family 26 member 6",
        "PMID:11459928",
        _ledger("rf001a", _RF001A, "CHEMBL4523388"),
    ),
    "CHEMBL5291533": _slc(
        "Q90632",
        "20341",
        "9031",
        "Monocarboxylate transporter 3",
        _ledger("rf003b", _RF003B, "CHEMBL5291533"),
    ),
    "CHEMBL5453": _slc(
        "Q9MYX0",
        "3746",
        "9544",
        "Sodium-dependent serotonin transporter",
        "PMID:11223167",
        _ledger("rf001a", _RF001A, "CHEMBL5453"),
    ),
    "CHEMBL5465310": _slc(
        "Q3T9M1",
        "22845",
        "10090",
        "Sphingosine-1-phosphate transporter MFSD2B",
        _ledger("rf003b", _RF003B, "CHEMBL5465310"),
    ),
    "CHEMBL5465311": _slc(
        "Q3T9X0",
        "22846",
        "10090",
        "Solute carrier family 2, facilitated glucose transporter member 9",
        _ledger("rf003b", _RF003B, "CHEMBL5465311"),
    ),
    "CHEMBL6067237": _slc(
        "Q14728",
        "24094",
        "9606",
        "Major facilitator superfamily domain-containing protein 10",
        _ledger("rf003b", _RF003B, "CHEMBL6067237"),
    ),
    "CHEMBL6184": _slc(
        "Q63380",
        "4763",
        "10116",
        "Transporter",
        _ledger("rf003b", _RF003B, "CHEMBL6184"),
    ),
    "CHEMBL6197": _slc(
        "Q7JHP9",
        "4776",
        "9544",
        "Transporter",
        _ledger("rf003b", _RF003B, "CHEMBL6197"),
    ),
    "CHEMBL2683": SubclassReview(
        "Q9I8D0",
        "1019",
        "9031",
        "V-type ATPases",
        (
            "UniProt:Q9I8D0",
            _ledger("rf003b", _RF003B, "CHEMBL2683"),
        ),
        form="V-type proton ATPase 116 kDa subunit a 1",
    ),
}

# RF-107 / #14622 — pore-forming Voltage-gated ion channel components only.
ION_CHANNEL_REVIEWS = {
    "CHEMBL2366456": SubclassReview(
        "O35505",
        "8011",
        "10141",
        "Voltage-gated ion channels",
        (
            "UniProt:O35505",
            "PMID:10101289",
            _ledger("rf001a", _RF001A, "CHEMBL2366456"),
        ),
        form="Voltage-dependent L-type calcium channel subunit alpha-1C",
    ),
    "CHEMBL2830": SubclassReview(
        "P15381",
        "1159",
        "9986",
        "Voltage-gated ion channels",
        (
            "UniProt:P15381",
            "PMID:2169433",
            _ledger("rf001a", _RF001A, "CHEMBL2830"),
        ),
        form="Voltage-dependent L-type calcium channel subunit alpha-1C",
    ),
    "CHEMBL3085616": SubclassReview(
        "Q9TSZ3",
        "8250",
        "9615",
        "Voltage-gated ion channels",
        (
            "UniProt:Q9TSZ3",
            "PMID:11417212",
            _ledger("rf001a", _RF001A, "CHEMBL3085616"),
        ),
        form="Voltage-gated inwardly rectifying potassium channel KCNH2",
    ),
    "CHEMBL4169": SubclassReview(
        "P07293",
        "5025",
        "9986",
        "Voltage-gated ion channels",
        (
            "UniProt:P07293",
            _ledger("rf003b", _RF003B, "CHEMBL4169"),
        ),
        form="Voltage-dependent L-type calcium channel subunit alpha-1S",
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

"""RF-107 exact-component SLC, V-type ATPase and ion-channel reviews."""

from __future__ import annotations

from collections.abc import Mapping

from bioetl.domain.normalization.target_subclass_reviews import SubclassReview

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


RF107_TRANSPORTER_REVIEWS = {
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


def verified_ion_channel_review(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> SubclassReview | None:
    """Admit only an exact pore-forming component for a reviewed channel."""
    from bioetl.domain.normalization.target_effective_subclass_scope import (
        scoped_subclass_review,
    )

    if evidence.get("reason") not in {"source_unavailable", "not_found"}:
        return None
    return scoped_subclass_review(row, evidence, ION_CHANNEL_REVIEWS)


def ion_channel_decision(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> tuple[str, str, str, tuple[str, ...], str | None, str | None]:
    """Return the reviewed pore-forming channel decision or an unresolved abstention."""
    if review := verified_ion_channel_review(row, evidence):
        return (
            review.label,
            "family",
            "reviewed_component_family",
            review.references,
            review.subgroup,
            "pore-forming alpha subunit",
        )
    return (
        "Unresolved ion channel subclass",
        "unresolved",
        str(evidence["reason"]),
        (),
        None,
        None,
    )

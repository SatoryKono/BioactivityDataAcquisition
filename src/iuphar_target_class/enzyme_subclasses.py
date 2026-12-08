"""Refine a confirmed Enzyme using the separately reconciled catalytic axis."""

from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256

from .bioetl_input import reconciled_target_ec
from .policy import EC_SINGULAR
from .primary_component import project_primary_component
from .reviewed_enzyme_evidence import (
    ReviewedEnzymeEvidence,
    matches_reviewed_sequence,
)

ENZYME_SUBCLASS_RULE = "enzyme-ec-subclasses-1.0.0"
_UMPS_NAME = "Uridine 5'-monophosphate synthase"
# EC numbers are four-level reaction identifiers, not network addresses.
_UMPS_REACTION_LEVELS = ((2, 4, 2, 10), (4, 1, 1, 23))
_UMPS_CODES = frozenset(".".join(map(str, levels)) for levels in _UMPS_REACTION_LEVELS)
_GROUP_LABELS = dict(EC_SINGULAR)

# ChEMBL component 3516 and Swiss-Prot P11172 v249 encode the same full-length
# protein. PMID 8631878 distinguishes it from the two isolated domain constructs.
UMPS_FORM_REVIEW = {
    "chembl_target": "CHEMBL5216",
    "chembl_release": "ChEMBL_37",
    "component_id": "3516",
    "accession": "P11172",
    "taxon": "9606",
    "length": 480,
    "sequence_sha256": (
        "c303d7e7724c7beedc8089712b3939a89de9ef2ec912b0e488240d9c7393bb88"  # pragma: allowlist secret
    ),
    "chembl_component_sha256": (
        "acb38202e380178c0f1f3213b3c6cf9e730a02648128b509105a2da82551ceda"  # pragma: allowlist secret
    ),
    "chembl_target_sha256": (
        "bb81b902f572679456bd3b3ec5df8e17e594ccb31095d557b5e0c00a37fa4741"  # pragma: allowlist secret
    ),
    "chembl_classification_id": 1,
    "chembl_classification_sha256": (
        "dba76e79e8d29d31b814c22445b0257c571a5fbfad1d6bf53750888f0355daca"  # pragma: allowlist secret
    ),
    "uniprot_entry_version": 249,
    "uniprot_record_sha256": (
        "dad869a3d77bd217fac356293b2f1d0c49245f70a9af939f1b66a55208148f75"  # pragma: allowlist secret
    ),
    "form_publication": "PMID:8631878",
}


def reviewed_multifunctional_form(business: Mapping[str, object]) -> bool:
    """Require both reactions on the reviewed protein and ChEMBL construct."""
    if (
        business.get("target_catalytic_axis_version") != "1.0.0"
        or business.get("target_id") != "CHEMBL5216"
        or business.get("pref_name") != _UMPS_NAME
        or business.get("ec_component_form") != _UMPS_NAME
    ):
        return False
    primary = project_primary_component(business, taxon="9606").features
    if primary is None or (primary.accession, primary.component_id) != (
        "P11172",
        "3516",
    ):
        return False
    sequence = business.get("ec_component_sequence")
    if sequence is not None:
        if not isinstance(sequence, str) or not sequence.isascii():
            return False
        digest = sha256(sequence.upper().encode("ascii")).hexdigest()
        if digest != UMPS_FORM_REVIEW["sequence_sha256"]:
            return False
    codes = business.get("ec_component_codes")
    if not isinstance(codes, (list, tuple)) or set(codes) != _UMPS_CODES:
        return False
    _, reconciled = reconciled_target_ec(business)
    return reconciled["status"] == "multiple_reported" and reconciled["groups"] == [
        2,
        4,
    ]


def enzyme_working_subclass(
    effective_class: str | None,
    status: str | None,
    groups: list[int],
    business: Mapping[str, object],
) -> str | None:
    """Assign a working subtype only within an independently confirmed Enzyme."""
    if effective_class != "Enzyme":
        return None
    if status == "single_group" and len(groups) == 1:
        return _GROUP_LABELS.get(groups[0])
    if status == "multiple_groups" and reviewed_multifunctional_form(business):
        return "Multifunctional"
    return None


def _reported_provider(
    business: Mapping[str, object], provider: str
) -> Mapping[str, object]:
    sources = business.get("target_ec_sources_v1")
    observed = sources.get(provider) if isinstance(sources, Mapping) else None
    if isinstance(observed, Mapping) and observed.get("bound") is True:
        return observed
    return {}


def _matches_reviewed_row(business: Mapping[str, object]) -> bool:
    chembl = _reported_provider(business, "chembl")
    if (
        business.get("target_catalytic_axis_version") != "1.0.0"
        or business.get("target_id") != "CHEMBL5216"
        or business.get("pref_name") != _UMPS_NAME
        or business.get("ec_component_form") != _UMPS_NAME
        or business.get("chembl_release") not in (None, "ChEMBL_37")
        or chembl.get("release") not in (None, "ChEMBL_37")
    ):
        return False
    sequence = business.get("ec_component_sequence")
    if sequence is not None and not matches_reviewed_sequence(sequence):
        return False
    primary = project_primary_component(business, taxon="9606").features
    return primary is not None and (primary.accession, primary.component_id) == (
        "P11172",
        "3516",
    )


def reviewed_enzyme_class(
    business: Mapping[str, object], proof: ReviewedEnzymeEvidence | None
) -> bool:
    """Bind ChEMBL class membership independently of the catalytic decision."""
    return bool(proof and proof.class_verified and _matches_reviewed_row(business))


def _complete_reaction_codes(source: Mapping[str, object]) -> set[str]:
    tokens = source.get("parsed")
    if not isinstance(tokens, list):
        return set()
    return {
        str(levels[-1])
        for token in tokens
        if isinstance(token, Mapping)
        and token.get("valid") is True
        and isinstance(levels := token.get("confirmed_levels"), (list, tuple))
        and levels
    }


def _matches_reviewed_ec_sources(business: Mapping[str, object]) -> bool:
    _, reconciled = reconciled_target_ec(business)
    sources = reconciled["sources"]
    if (
        reconciled["status"] != "multiple_reported"
        or reconciled["groups"] != [2, 4]
        or not isinstance(sources, list)
    ):
        return False
    for source in sources:
        if not isinstance(source, Mapping) or not source.get("groups"):
            continue
        if (
            source.get("target_id") != "CHEMBL5216"
            or str(source.get("primary_component_id")) != "3516"
            or str(source.get("taxonomy_id")) != "9606"
            or source.get("accession") != "P11172"
            or _complete_reaction_codes(source) != _UMPS_CODES
        ):
            return False
    return True


def _matches_reported_uniprot_version(business: Mapping[str, object]) -> bool:
    uniprot = _reported_provider(business, "uniprot")
    return all(
        value is None or str(value) == "249"
        for value in (
            uniprot.get("entry_version"),
            business.get("uniprot_entry_version"),
            business.get("entry_version"),
        )
    )


def verified_multifunctional_form(
    business: Mapping[str, object], proof: ReviewedEnzymeEvidence | None
) -> bool:
    """Bind the active-form proof and both complete reactions to the selected row."""
    if (
        not proof
        or not proof.form_verified
        or not _matches_reviewed_row(business)
        or not _matches_reported_uniprot_version(business)
    ):
        return False
    codes = business.get("ec_component_codes")
    if not isinstance(codes, (list, tuple)) or not all(
        isinstance(code, str) for code in codes
    ):
        return False
    return set(codes) == _UMPS_CODES and _matches_reviewed_ec_sources(business)

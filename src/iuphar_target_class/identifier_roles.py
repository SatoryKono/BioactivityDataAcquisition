"""RF-002 UniProt identifier roles for classification matching.

Separates primary object accessions from auxiliary cross-references so unknown
xref tokens do not create empty exact-channels. This module versions the
matching/normalization policy change; it does not rewrite historical results
or claim biological accuracy. Independent qualification remains RF-008.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType

RF002_CONTRACT_VERSION = "rf002-2026-11-23"
RF002_ISSUE = "https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13310"
RF002_EPIC = "https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13308"
MATCHING_POLICY_VERSION = "rf002-uniprot-roles-2026-11-23"
ANCHOR_PRIORITY_POLICY_VERSION = "hgnc-primary-uniprot-priority-v1"
CHANNEL_EC_POLICY_VERSION = "hgnc-uniprot-channel-ec-v1"
RANKED_CLASS_POLICY_VERSION = "hgnc-uniprot-name-ec-keyword-v1"
TRANSCRIPTION_FACTOR_POLICY_VERSION = "hgnc-uniprot-name-ec-keyword-tf-v1"
REVIEWED_CLASS_POLICY_VERSION = "hgnc-uniprot-reviewed-target-class-v1"
EXCHANGER_POLICY_VERSION = "hgnc-uniprot-reviewed-target-class-v2"
GOLD_FAMILY_POLICY_VERSION = "hgnc-uniprot-reviewed-target-class-v3"
# Contract only: existing selectors, receipts and defaults do not activate it.
EXTENDED_POLICY_VERSION = "hgnc-uniprot-extended-target-class-v1"
EXTENDED_POLICY_CAPABILITIES = frozenset(
    {"stable_gene_ids", "approved_symbol", "text_only", "reviewed_class"}
)
EXTENDED_IDENTIFIER_ROLES: Mapping[str, str] = MappingProxyType(
    {
        "hgnc_id": "Stable HGNC identifier; numeric lookup key, raw prefix retained.",
        "ensembl_gene_id": "Stable Ensembl gene identifier, separate namespace.",
        "entrez_gene_id": "Stable Entrez GeneID, separate namespace.",
        "approved_symbol": "Approved human HGNC symbol; not an HGNC full name or stable ID.",
        "gene_name": "Gene name text, not a stable identifier or approved symbol.",
        "synonym": "Synonym text, not a stable identifier.",
    }
)
EXTENDED_MATCHING_RULES: Mapping[str, str] = MappingProxyType(
    {
        "gene_only": "A unique eligible target with an IUPHAR ID may match on a gene identifier alone.",
        "synonym_only": "A unique eligible target with an IUPHAR ID may match on synonym text alone.",
        "groups": (
            "OR within accepted alternatives of one object; AND across independent "
            "required groups. Complex components are not aliases."
        ),
        "conflict": (
            "Disjoint stable identifiers cause identity_conflict; a conflicting independent "
            "symbol requires review, not replacement of a strong match."
        ),
        "reviewed_class": (
            "Reviewed class capability requires explicit extended policy selection and separate admission."
        ),
    }
)
REVIEWED_CLASS_POLICIES = frozenset(
    {
        REVIEWED_CLASS_POLICY_VERSION,
        EXCHANGER_POLICY_VERSION,
        GOLD_FAMILY_POLICY_VERSION,
    }
)
TRANSCRIPTION_FACTOR_POLICIES = REVIEWED_CLASS_POLICIES | {
    TRANSCRIPTION_FACTOR_POLICY_VERSION
}
RANKED_CLASS_POLICIES = TRANSCRIPTION_FACTOR_POLICIES | {RANKED_CLASS_POLICY_VERSION}
EC_EFFECTIVE_POLICIES = RANKED_CLASS_POLICIES | {CHANNEL_EC_POLICY_VERSION}
ANCHOR_PRIORITY_POLICIES = EC_EFFECTIVE_POLICIES | {ANCHOR_PRIORITY_POLICY_VERSION}


def normalize_hgnc_ids(value: str | None) -> tuple[str, ...]:
    """Normalize explicit HGNC identifiers without interpreting other namespaces."""
    identifiers = (
        re.fullmatch(r"(?:HGNC:\s*)?((?a:[1-9]\d*))", token.strip(), re.IGNORECASE)
        for token in re.split(r"[|,;]", value or "")
    )
    return tuple(dict.fromkeys(match[1] for match in identifiers if match))


def parse_hgnc_id_with_prefix(value: str) -> tuple[str, str | None] | None:
    """Return the legacy numeric lookup key and the original HGNC prefix, if any."""
    match = re.fullmatch(
        r"(?:(HGNC:)\s*)?((?a:[1-9]\d*))", value.strip(), re.IGNORECASE
    )
    return (match[2], match[1]) if match else None


# Profiles / receipts recorded under the pre-RF-002 merge of component + xref
# into one mandatory ``uniprot`` channel do not qualify this policy.
LEGACY_MATCHING_POLICY_VERSION = "pre-rf002-merged-uniprot-anchors"

IDENTIFIER_ROLES: Mapping[str, Mapping[str, str]] = MappingProxyType(
    {
        "primary": MappingProxyType(
            {
                "source_field": "component_accessions",
                "kernel_field": "uniprot",
                "meaning": (
                    "Primary UniProt accessions of the ChEMBL target object "
                    "(component list). Mandatory exact-channel anchors."
                ),
                "matching": "exact_channel",
            }
        ),
        "proven_equivalent": MappingProxyType(
            {
                "source_field": "target_xref_uniprot_ids ∩ component_accessions",
                "kernel_field": "uniprot_equivalent",
                "meaning": (
                    "Xref tokens that duplicate a primary accession. Recorded in "
                    "evidence; they do not open a second mandatory exact channel."
                ),
                "matching": "evidence_only",
            }
        ),
        "auxiliary_xref": MappingProxyType(
            {
                "source_field": "target_xref_uniprot_ids \\ component_accessions",
                "kernel_field": "uniprot_xref",
                "meaning": (
                    "Auxiliary UniProt cross-references. Unknown values yield "
                    "diagnostics; they must not force false ambiguity."
                ),
                "matching": "diagnostic_only",
            }
        ),
    }
)

# This historical RF-002 document describes MATCHING_POLICY_VERSION only;
# its byte-stable name-only statement is not the extended policy contract.
COMPONENT_SCOPE_POLICY: Mapping[str, str] = MappingProxyType(
    {
        "single_protein": (
            "For SINGLE PROTEIN, primary component accessions identify the object."
        ),
        "complex_or_family": (
            "A component accession match does not prove identity of a multi-component "
            "complex, protein family, or group object; pipeline keeps "
            "complex_component_only / ambiguous when the matched catalog id is not "
            "itself a complex."
        ),
        "name_only": (
            "Text channels (exact_name / exact_synonym) never confirm identity alone."
        ),
    }
)

DIAGNOSTIC_CODES: Mapping[str, str] = MappingProxyType(
    {
        "unknown_auxiliary_uniprot": (
            "Auxiliary UniProt xref has no catalog hit under the active species guard"
        ),
        "auxiliary_uniprot_divergence": (
            "Auxiliary UniProt xref hits a different catalog target than the primary "
            "decision; recorded as diagnostic, not identity_conflict"
        ),
        "identity_conflict": (
            "Two or more trusted/primary exact channels disagree; unchanged from "
            "pre-RF-002 strict API"
        ),
    }
)


def identifier_roles_document() -> dict[str, object]:
    """Serializable RF-002 contract for manifests, docs, and policy embedding."""
    return {
        "artifact": "iuphar_rf002_identifier_roles",
        "biological_accuracy_accepted": False,
        "component_scope_policy": dict(COMPONENT_SCOPE_POLICY),
        "contract_version": RF002_CONTRACT_VERSION,
        "diagnostic_codes": dict(DIAGNOSTIC_CODES),
        "epic": RF002_EPIC,
        "identifier_roles": {
            key: dict(value) for key, value in IDENTIFIER_ROLES.items()
        },
        "issue": RF002_ISSUE,
        "legacy_matching_policy_version": LEGACY_MATCHING_POLICY_VERSION,
        "matching_policy_version": MATCHING_POLICY_VERSION,
        "profile_qualification": (
            "Profile envelopes and acceptance receipts must pin "
            "matching_policy_version to MATCHING_POLICY_VERSION. A pre-RF-002 "
            "receipt/profile (missing pin or legacy_matching_policy_version) is "
            "rejected by load_profile / validate_acceptance_receipt. RF-008 "
            "performs independent biological admission"
        ),
        "strict_primary_api": True,
    }


__all__ = [
    "COMPONENT_SCOPE_POLICY",
    "DIAGNOSTIC_CODES",
    "EXTENDED_IDENTIFIER_ROLES",
    "EXTENDED_MATCHING_RULES",
    "EXTENDED_POLICY_CAPABILITIES",
    "EXTENDED_POLICY_VERSION",
    "IDENTIFIER_ROLES",
    "LEGACY_MATCHING_POLICY_VERSION",
    "MATCHING_POLICY_VERSION",
    "RF002_CONTRACT_VERSION",
    "RF002_EPIC",
    "RF002_ISSUE",
    "identifier_roles_document",
    "parse_hgnc_id_with_prefix",
]

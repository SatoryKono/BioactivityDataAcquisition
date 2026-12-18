"""Normalization profile for the ChEMBL Target Component Silver schema."""

from __future__ import annotations

from collections.abc import Mapping

from bioetl.domain.normalization.profiles._chembl_reference_identifier_rules import (
    chembl_reference_identifier_rules,
)
from bioetl.domain.normalization.profiles._standard_profile_builder import (
    build_standard_profile,
)
from bioetl.domain.normalization.profiles.chembl_pseudo_nulls import (
    chembl_pseudo_null_fields,
)
from bioetl.domain.normalization.profiles.profile_normalizers import (
    normalize_profile_chembl_organism_name,
)
from bioetl.domain.schemas.chembl.target_component import TargetComponentSchema

from ._chembl_vocab import chembl_enum
from .chembl_json_ordering_policy import chembl_json_fields

__all__ = [
    "CHEMBL_TARGET_COMPONENT_PROFILE",
    "CHEMBL_TARGET_COMPONENT_SCHEMA_FIELDS",
]

CHEMBL_TARGET_COMPONENT_SCHEMA_FIELDS = tuple(
    TargetComponentSchema.to_schema().columns.keys()
)
TARGET_COMPONENT_TYPES = chembl_enum("target_component", "component_type")

_META_FIELDS = frozenset(
    {
        "entity_id",
        "content_hash",
        "_run_id",
        "_run_type",
        "_source_batch_id",
        "_ingestion_ts",
        "_index",
        "_dq_error",
        "_dq_warn",
    }
)
_INT_FIELDS = frozenset({"component_id", "taxonomy_id", "protein_classification_id"})
_STRICT_JSON_FIELDS = chembl_json_fields("chembl_target_component")
_ENUM_FIELDS = {"component_type": TARGET_COMPONENT_TYPES}
_REFERENCE_IDENTIFIER_RULES = chembl_reference_identifier_rules("target_component")
_SPECIAL_RULES = {
    **_REFERENCE_IDENTIFIER_RULES,
    "organism": (
        normalize_profile_chembl_organism_name,
        "Normalize target-component organism display name using the shared curated ChEMBL organism aliases.",
    ),
}

CHEMBL_TARGET_COMPONENT_PROFILE = build_standard_profile(
    profile_name="chembl.target_component",
    description="Canonical field-level normalization policy for the ChEMBL Target Component Silver schema.",
    schema_fields=CHEMBL_TARGET_COMPONENT_SCHEMA_FIELDS,
    meta_fields=_META_FIELDS,
    int_fields=_INT_FIELDS,
    strict_json_fields=_STRICT_JSON_FIELDS,
    enum_fields=_ENUM_FIELDS,
    special_rules=_SPECIAL_RULES,
    null_fields=chembl_pseudo_null_fields("target_component"),
)

CHEMBL_TARGET_COMPONENT_PROFILE.assert_covers_schema(
    CHEMBL_TARGET_COMPONENT_SCHEMA_FIELDS
)

from bioetl.domain.normalization.target_subclass_reviews import (  # noqa: E402
    SubclassReview,
)

_RF001A = "569c0da7f933c81c1823060cfd40ed4ac7a6ac4fb39c80d667d601655cdec6a8"  # pragma: allowlist secret
_RF003B = "bdc1a05d03348fccc59b9f27040893c369e9c8aba42b34c20f3763a8ea55a768"  # pragma: allowlist secret


def _ledger(packet: str, digest: str, target_id: str) -> str:
    return f"{packet}-review.csv@sha256:{digest}#{target_id}"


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

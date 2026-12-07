"""Shared pure field projection for runtime classification and canonical export."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from typing import Literal

from iuphar_target_class.ec_reconciliation import reconcile_ec_sources
from iuphar_target_class.effective_policy import (
    catalytic_inactivity,
    conflicting_catalytic_name,
    name_keyword_class,
)
from iuphar_target_class.identifier_roles import (
    EC_EFFECTIVE_POLICIES,
    EXTENDED_POLICY_VERSION,
    RANKED_CLASS_POLICIES,
    REVIEWED_CLASS_POLICIES,
    TRANSCRIPTION_FACTOR_POLICIES,
)
from iuphar_target_class.identity_channels import (
    CHANNEL_KERNEL_FIELDS,
    EXTENDED_IDENTITY_CHANNELS,
    ChannelName,
    IdentityChannel,
    channels_to_json,
    chembl_silver_channel_projection,
    classify_ec_input_state,
    declared_channel_projection,
    digest_source_payload,
    strip_classifier_owned_fields,
)
from iuphar_target_class.normalization import parse_ec_numbers
from iuphar_target_class.stage0.io import canonical_json_bytes

_TAXONOMY_ERROR = "taxonomy_id must be a positive integer"
_SOURCE_TAXA = {
    "Homo sapiens": "9606",
    "Mus musculus": "10090",
    "Rattus norvegicus": "10116",
}


_MISSING_MARKERS = frozenset({"n/a", "#n/a"})
InputContractVersion = Literal[
    "chembl_target_kernel_v1", "chembl_target_kernel_extended_v1"
]
KERNEL_V1 = "chembl_target_kernel_v1"
KERNEL_EXTENDED_V1 = "chembl_target_kernel_extended_v1"


def input_contract_for_policy(
    matching_policy_version: str | None,
) -> InputContractVersion:
    """Map matching policy to the kernel input contract version."""
    if matching_policy_version == EXTENDED_POLICY_VERSION:
        return KERNEL_EXTENDED_V1
    return KERNEL_V1


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or text.casefold() in {"unknown", *_MISSING_MARKERS}:
        return None
    return text


def _tokens(value: object, *, allow_bracket_text: bool = False) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (list, tuple)):
        return tuple(
            part
            for item in value
            for part in _tokens(item, allow_bracket_text=allow_bracket_text)
        )
    text = _text(value)
    if text is None:
        return ()
    if text.startswith("["):
        try:
            loaded = json.loads(text)
        except json.JSONDecodeError:
            if not allow_bracket_text:
                raise
        else:
            if not isinstance(loaded, list):
                raise ValueError("expected a JSON identifier array")
            return _tokens(loaded, allow_bracket_text=allow_bracket_text)
    return tuple(part for raw in re.split(r"[|;]", text) if (part := _text(raw)))


def _taxon(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(_TAXONOMY_ERROR)
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise ValueError(_TAXONOMY_ERROR)
        value = int(value)
    text = str(value).strip()
    if not text.isascii() or not text.isdecimal() or text.startswith("0"):
        raise ValueError(_TAXONOMY_ERROR)
    return text


def plain_target_value(value: object) -> object:
    """Normalize nested business payloads for shared runtime/export digests.

    Nullable Silver schema fields materialize as explicit ``None``; runtime
    classifier inputs omit the same keys. Dropping null-valued mapping entries
    keeps ``source_business_data`` identical across both paths.
    """
    if isinstance(value, Mapping):
        return {
            key: plain_target_value(item)
            for key, item in value.items()
            if item is not None
        }
    if isinstance(value, (list, tuple)):
        return [plain_target_value(item) for item in value]
    return value


def target_gene_aliases(data: Mapping[str, object]) -> tuple[str, ...]:
    return _tokens(data.get("target_gene_synonyms"), allow_bracket_text=True)


def _declared_projection_fields(data: Mapping[str, object]) -> dict[str, str | None]:
    """Project explicitly supplied identity fields and controlled keywords."""
    result = {
        field: "|".join(_tokens(data.get(field))) or None
        for field in ("ensembl_gene_id", "entrez_gene_id", "hgnc_name", "gene_name")
        if field in data
    }
    keyword_ids = "|".join(_tokens(data.get("controlled_keyword_ids"))) or None
    if keyword_ids is not None:
        result["keywords"] = keyword_ids
    return result


def allows_preliminary_ec(policy: str | None) -> bool:
    """Whether the selected computational policy accepts preliminary EC codes."""
    return policy in RANKED_CLASS_POLICIES or policy == EXTENDED_POLICY_VERSION


def reconciled_target_ec(
    data: Mapping[str, object], *, allow_preliminary: bool = False
) -> tuple[str | None, dict[str, object]]:
    """Reconcile a prepared provider pair with the same tokenizer used for kernel input."""
    sources = data.get("target_ec_sources_v1")
    return reconcile_ec_sources(
        sources if isinstance(sources, Mapping) else {},
        component_accessions=tuple(
            dict.fromkeys(_tokens(data.get("component_accessions")))
        ),
        tokenize=_tokens,
        allow_preliminary=allow_preliminary,
    )


def _with_qualified_ec(
    clean: Mapping[str, object], *, allow_preliminary: bool
) -> Mapping[str, object]:
    """Bind provider evidence before taxonomy eligibility and kernel projection."""
    ec_sources = clean.get("target_ec_sources_v1")
    if not isinstance(ec_sources, Mapping):
        return clean
    ec, evidence = reconciled_target_ec(clean, allow_preliminary=allow_preliminary)
    if ec is None and evidence.get("status") == "unassigned":
        raw_ec = _text(clean.get("target_ec_numbers"))
        if raw_ec and classify_ec_input_state(raw_ec) == "unavailable":
            # Preserve the row's explicit unavailable marker for the synonym
            # gate, never an EC token that reconciliation rejected.
            ec = raw_ec
    if clean.get("target_ec_policy") == "validated_activity_v1":
        name = clean.get("pref_name")
        inactive = catalytic_inactivity(name)
        qualifier = inactive or conflicting_catalytic_name(name, evidence["groups"])
        if qualifier:
            evidence["name_qualification"] = qualifier
            evidence["qualified_name"] = name
            if evidence["groups"]:
                evidence["reason"] = (
                    "declared_inactivity"
                    if inactive
                    else "catalytic_name_disagrees_with_ec"
                )
                evidence["ec_status"] = evidence["status"]
                evidence["status"] = "conflicting_activity_name"
                ec = None
    return {
        **clean,
        "target_ec_numbers": ec,
        "target_ec_reconciliation_v1": evidence,
    }


def project_target_fields(
    data: Mapping[str, object],
    taxon: str | None,
    *,
    input_contract_version: InputContractVersion = KERNEL_V1,
    source_record: str | None = None,
    source_hash: str | None = None,
    matching_policy_version: str | None = None,
    allow_preliminary_ec: bool | None = None,
) -> dict[str, str | None]:
    """Project ChEMBL target fields onto the offline classification kernel.

    RF-002 (#13310): ``component_accessions`` are primary UniProt anchors;
    ``target_xref_uniprot_ids`` are split into proven equivalents (overlap with
    primary) and auxiliary xrefs. Only primary values fill ``uniprot`` so
    unknown auxiliary tokens cannot open empty exact-channels. A joined
    ``uniprot_accession`` is a primary anchor from the dependency join, not an
    auxiliary xref. All original business fields remain in
    ``source_business_data``.

    EX-004 extended contract adds source-bound HGNC_NAME / Ensembl / Entrez /
    gene_name channels with explicit absent/blocked provenance when ChEMBL
    Silver has no proven binding. Classifier-owned outputs are stripped from
    the extended business payload and never become identity anchors.
    """
    clean: Mapping[str, object] = (
        strip_classifier_owned_fields(data)
        if input_contract_version == KERNEL_EXTENDED_V1
        else data
    )
    if allow_preliminary_ec is None:
        allow_preliminary = (
            matching_policy_version in RANKED_CLASS_POLICIES
            or input_contract_version == KERNEL_EXTENDED_V1
        )
    else:
        allow_preliminary = allow_preliminary_ec
    clean = _with_qualified_ec(clean, allow_preliminary=allow_preliminary)
    primary = tuple(
        dict.fromkeys(
            (
                *_tokens(clean.get("component_accessions")),
                *_tokens(clean.get("uniprot_accession")),
            )
        )
    )
    xref = tuple(dict.fromkeys(_tokens(clean.get("target_xref_uniprot_ids"))))
    primary_set = set(primary)
    proven = tuple(item for item in xref if item in primary_set)
    auxiliary = tuple(item for item in xref if item not in primary_set)
    synonyms = tuple(
        dict.fromkeys(
            (
                *_tokens(clean.get("target_protein_synonyms"), allow_bracket_text=True),
                *target_gene_aliases(clean),
            )
        )
    )
    # Independent family assertion may arrive only from a declared source role.
    family_assertion = _text(clean.get("independent_family_assertion"))
    projected = {
        "target_chembl_id": _text(clean.get("target_id")),
        # ChEMBL identity is never passed as the kernel's explicit IUPHAR ID.
        "target_id": _text(clean.get("iuphar_target_id")),
        "uniprot": "|".join(primary) or None,
        "uniprot_equivalent": "|".join(proven) or None,
        "uniprot_xref": "|".join(auxiliary) or None,
        "organism": taxon,
        "source_organism": _text(clean.get("organism")),
        "name": _text(clean.get("pref_name")),
        "synonyms": "|".join(synonyms) or None,
        "ec": "|".join(_tokens(clean.get("target_ec_numbers"))) or None,
        "gene_symbol": _text(clean.get("gene_symbol")),
        "gene_id": _text(clean.get("gene_id")),
        "source_business_data": canonical_json_bytes(plain_target_value(clean)).decode(
            "utf-8"
        ),
    }
    # Source-owned extended identity only when the producer supplied the keys.
    # HGNC xref IDs are not HGNC_NAME; gene synonyms never become gene_name.
    _apply_contract_identity_fields(
        projected,
        clean,
        input_contract_version=input_contract_version,
        taxon=taxon,
        source_record=source_record,
        source_hash=source_hash,
        family_assertion=family_assertion,
    )
    return projected


def _apply_contract_identity_fields(
    projected: dict[str, str | None],
    clean: Mapping[str, object],
    *,
    input_contract_version: InputContractVersion,
    taxon: str | None,
    source_record: str | None,
    source_hash: str | None,
    family_assertion: str | None,
) -> None:
    """Attach contract-specific identity fields to the kernel projection."""
    if input_contract_version != KERNEL_EXTENDED_V1:
        projected.update(_declared_projection_fields(clean))
        return
    keyword_ids = "|".join(_tokens(clean.get("controlled_keyword_ids"))) or None
    if keyword_ids is not None:
        projected["keywords"] = keyword_ids
    channels = _extended_identity_channels(
        clean,
        taxon=taxon,
        source_record=source_record,
        source_hash=source_hash or digest_source_payload(plain_target_value(clean)),
    )
    projected.update(_channel_value_fields(channels))
    projected["identity_channels"] = channels_to_json(channels)
    projected["input_contract_version"] = KERNEL_EXTENDED_V1
    if family_assertion is not None:
        projected["independent_family_assertion"] = family_assertion


def _extended_identity_channels(
    data: Mapping[str, object],
    *,
    taxon: str | None,
    source_record: str | None,
    source_hash: str | None,
) -> tuple[IdentityChannel, ...]:
    """Prefer declared source-owned fields; otherwise record ChEMBL absent/blocked."""
    declared = _declared_channel_values(data)
    if not declared:
        return chembl_silver_channel_projection(
            taxon=taxon,
            source_record=source_record,
            source_hash=source_hash,
            component_scope=_component_scope(data),
        )
    channels: list[IdentityChannel] = []
    defaults = {
        channel.channel: channel
        for channel in chembl_silver_channel_projection(
            taxon=taxon,
            source_record=source_record,
            source_hash=source_hash,
            component_scope=_component_scope(data),
        )
    }
    for name in EXTENDED_IDENTITY_CHANNELS:
        declaration = declared.get(name)
        if declaration is None:
            channels.append(defaults[name])
            continue
        field, raw = declaration
        channels.append(
            declared_channel_projection(
                channel=name,
                raw_field_value=raw,
                source_field=field,
                source_record=source_record,
                source_hash=source_hash,
                taxon=taxon,
                component_scope=_component_scope(data),
            )
        )
    return tuple(channels)


def _declared_identity_raw(value: object) -> str | None:
    """Normalize list/tuple/JSON-array identity payloads for channel projection.

    Container elements stay atomic so escaped separators inside a token are not
    opened as new boundaries; plain strings keep escape-aware ``split_tokens``.
    """
    if isinstance(value, (list, tuple)):
        parts = [
            part for item in value if (part := _declared_identity_raw(item)) is not None
        ]
        return "|".join(parts) or None
    text = _text(value)
    if text is not None and text.startswith("["):
        loaded = json.loads(text)
        if not isinstance(loaded, list):
            raise ValueError("expected a JSON identifier array")
        return _declared_identity_raw(loaded)
    return text


def _declared_channel_values(
    data: Mapping[str, object],
) -> dict[ChannelName, tuple[str, str]]:
    """Collect explicitly declared channel fields without guessing namespaces."""
    declared: dict[ChannelName, tuple[str, str]] = {}
    for channel in EXTENDED_IDENTITY_CHANNELS:
        field = CHANNEL_KERNEL_FIELDS[channel]
        aliases = (field, channel)
        if channel in {"ensembl_gene", "entrez_gene"}:
            aliases = (*aliases, f"{channel}_id")
        supplied = [
            (key, text)
            for key in dict.fromkeys(aliases)
            if (text := _declared_identity_raw(data.get(key))) is not None
        ]
        if len({text for _, text in supplied}) > 1:
            raise ValueError(f"conflicting declared source fields for {channel}")
        if supplied:
            declared[channel] = supplied[0]
    return declared


def _channel_value_fields(
    channels: tuple[IdentityChannel, ...],
) -> dict[str, str | None]:
    fields: dict[str, str | None] = {}
    for channel in channels:
        field = CHANNEL_KERNEL_FIELDS[channel.channel]
        fields[field] = "|".join(channel.values) or None
    return fields


def _component_scope(data: Mapping[str, object]) -> str:
    target_type = _text(data.get("target_type"))
    if target_type == "SINGLE PROTEIN":
        return "single_protein"
    if target_type is None:
        return "unspecified"
    return "component_only"


def _has_bound_ec_for_eligibility(data: Mapping[str, object], *, ranked: bool) -> bool:
    projected = _with_qualified_ec(data, allow_preliminary=ranked)
    evidence = projected.get("target_ec_reconciliation_v1")
    if isinstance(evidence, Mapping) and evidence.get("groups"):
        return True
    ec = "|".join(_tokens(projected.get("target_ec_numbers")))
    return any(
        number.valid for number in parse_ec_numbers(ec, allow_preliminary=ranked)
    )


def target_input_eligibility(
    data: Mapping[str, object],
    species: frozenset[str],
    *,
    policy: str | None = None,
) -> tuple[str | None, str | None]:
    if data.get("target_type") != "SINGLE PROTEIN":
        return None, "unsupported_target_type"
    try:
        taxon = _taxon(data.get("taxonomy_id"))
    except ValueError:
        return None, "invalid_taxonomy_id"
    if policy in REVIEWED_CLASS_POLICIES:
        return taxon, _taxonomy_name_ineligibility(taxon, data.get("organism"))
    if taxon is not None and taxon not in species:
        if policy not in EC_EFFECTIVE_POLICIES:
            return taxon, "unsupported_taxon"
        reason = _taxonomy_name_ineligibility(taxon, data.get("organism"))
        if reason is not None:
            return taxon, reason
        ranked = policy in RANKED_CLASS_POLICIES
        valid_ec = _has_bound_ec_for_eligibility(data, ranked=ranked)
        if not valid_ec and not (
            ranked
            and name_keyword_class(
                _text(data.get("pref_name")),
                allow_transcription_factor=policy in TRANSCRIPTION_FACTOR_POLICIES,
                allow_catalytic_labels=data.get("target_ec_policy")
                != "validated_activity_v1",
            )
        ):
            return taxon, "unsupported_taxon"
    return taxon, _taxonomy_name_ineligibility(taxon, data.get("organism"))


def _taxonomy_name_ineligibility(taxon: str | None, organism: object) -> str | None:
    """Check name/taxonomy consistency after the species eligibility check."""
    source_taxon = _SOURCE_TAXA.get(_text(organism) or "")
    if source_taxon is None:
        return None
    if taxon is None:
        return "missing_taxonomy_for_known_organism"
    if taxon != source_taxon:
        return "taxonomy_name_conflict"
    return None


__all__ = [
    "KERNEL_EXTENDED_V1",
    "KERNEL_V1",
    "input_contract_for_policy",
    "plain_target_value",
    "project_target_fields",
    "target_gene_aliases",
    "target_input_eligibility",
]

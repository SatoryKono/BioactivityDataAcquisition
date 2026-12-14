"""Source-bound extended identity channels for EX-004.

Channel values require a proven provider binding. Missing bindings are recorded
as ``absent`` or ``blocked``; they are never filled with synthetic fixtures.
Syntax parsers establish token shape only — not biological approval.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Final, Literal

from iuphar_target_class.identifier_normalization import (
    ParsedIdentifier,
    decode_token_escapes,
    normalize_text,
    parse_approved_symbol,
    parse_ensembl_gene,
    parse_entrez_gene,
    split_tokens,
)
from iuphar_target_class.models import Diagnostic, ScopedIdentifier
from iuphar_target_class.stage0.io import canonical_json_bytes, sha256_bytes

ChannelName = Literal["HGNC_NAME", "ensembl_gene", "entrez_gene", "gene_name"]
ChannelStatus = Literal["present", "absent", "blocked"]
EcInputState = Literal["absent", "present", "unavailable"]
MultiplicityRole = Literal["alternative", "required_group"]

EXTENDED_IDENTITY_CHANNELS: tuple[ChannelName, ...] = (
    "HGNC_NAME",
    "ensembl_gene",
    "entrez_gene",
    "gene_name",
)
# Kernel / CSV field names for the four channels.
CHANNEL_KERNEL_FIELDS: Mapping[ChannelName, str] = {
    "HGNC_NAME": "hgnc_name",
    "ensembl_gene": "ensembl_gene",
    "entrez_gene": "entrez_gene",
    "gene_name": "gene_name",
}
# ChEMBL Silver production bindings: prove absence/block per channel.
# Ensembl/Entrez are outside XrefHelper and TARGET_XREF_SOURCE_DB_VALUES.
# HGNC xrefs are IDs; xref_name is not an approved symbol.
# target_gene_synonyms are aliases, not primary gene_name.
CHEMBL_SILVER_CHANNEL_BINDINGS: Mapping[ChannelName, tuple[ChannelStatus, str]] = {
    "ensembl_gene": (
        "absent",
        "no_governed_chembl_xref_binding_for_ensembl_gene",
    ),
    "entrez_gene": (
        "absent",
        "no_governed_chembl_xref_binding_for_entrez_gene",
    ),
    "HGNC_NAME": (
        "blocked",
        "target_xref_hgnc_ids_are_not_approved_symbol",
    ),
    "gene_name": (
        "blocked",
        "target_gene_synonyms_are_aliases_not_primary_gene_name",
    ),
}

# The standalone Silver business contract excludes joined identity channels.
# Exact keys only. Qualified aliases, classification outputs and future fields
# must not become input to a new candidate via the saved business payload.
CANDIDATE_REPLAY_V1: Final = "chembl_target_silver_business_v1"
_CANDIDATE_BUSINESS_FIELDS = (
    "target_id",
    "target_type",
    "pref_name",
    "taxonomy_id",
    "organism",
    "organism_class",
    "species_group_flag",
    "target_description",
    "target_protein_synonyms",
    "target_gene_synonyms",
    "target_ec_numbers",
    "target_xref_pdb_ids",
    "target_xref_go_component",
    "target_xref_go_function",
    "target_xref_go_process",
    "target_xref_hgnc_ids",
    "target_xref_reactome_ids",
    "target_xref_uniprot_ids",
    "primary_component_id",
    "component_accessions",
    "component_descriptions",
    "component_ids",
    "component_types",
    "component_relationships",
    "target_components",
    "cross_references",
    "target_component_synonyms",
)
CLASSIFIER_OWNED_INPUT_FIELDS: frozenset[str] = frozenset(
    {
        "iuphar_target_id",
        "iuphar_class",
        "iuphar_match_status",
        "iuphar_annotation_status",
        "local_class",
        "effective_class",
        "effective_source",
        "decision_status",
        "target_class_profile_sha256",
        "iuphar_type_raw",
        "iuphar_source_completeness",
        "iuphar_family_ids",
        "iuphar_subclasses",
        "iuphar_family_paths",
        "local_status",
        "local_subclasses",
        "local_rule_ids",
        "effective_subclasses",
        "conflict_codes",
        "classification_evidence_refs",
        "iuphar_family_name",
        "iuphar_family_id",
        "iuphar_type_name",
        "iuphar_type_index",
        "family_scope",
        "type_scope",
        "accepted_annotation_ids",
        "predicted_l1",
        "predicted_l2",
        "legacy_iuphar_class",
        "qualified_seed_class",
        "qualified_seed_subclass",
        "qualified_seed_family_id",
        "qualified_seed_family_name",
    }
)
_EC_UNAVAILABLE_MARKERS = frozenset({"unavailable", "#unavailable"})
_EC_ABSENT_MARKERS = frozenset({"#n/a", "N/A", "n/a", "-", "NA", "null"})
_PARSERS: Mapping[ChannelName, Callable[[str], ParsedIdentifier]] = {
    "HGNC_NAME": parse_approved_symbol,
    "ensembl_gene": parse_ensembl_gene,
    "entrez_gene": parse_entrez_gene,
    "gene_name": lambda token: ParsedIdentifier(
        token,
        "gene_name",
        normalize_text(decode_token_escapes(token)) or None,
    ),
}


@dataclass(frozen=True, slots=True)
class IdentityChannel:
    """One source-bound identity channel with full provenance or an explicit gap."""

    channel: ChannelName
    status: ChannelStatus
    source_field: str | None
    source_record: str | None
    source_hash: str | None
    taxon: str | None
    entity_scope: str | None
    component_scope: str | None
    origin_group: str
    multiplicity_role: MultiplicityRole
    values: tuple[str, ...]
    raw_tokens: tuple[str, ...]
    reason: str | None = None
    diagnostics: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def classify_ec_input_state(raw: str | None) -> EcInputState:
    """Distinguish missing, unavailable, and present EC payloads."""
    if raw is None:
        return "absent"
    text = raw.strip()
    if not text or text in _EC_ABSENT_MARKERS:
        return "absent"
    if text.casefold() in _EC_UNAVAILABLE_MARKERS:
        return "unavailable"
    return "present"


def synonym_allowed_for_ec_state(
    state: str, *, has_valid_ec: bool, ranked_or_extended: bool
) -> bool:
    """R3 synonym gate: absent may reserve a synonym; unavailable is not absent."""
    if not ranked_or_extended:
        return True
    if state == "unavailable":
        return False
    if state == "absent":
        return True
    return not has_valid_ec


def candidate_replay_enabled(version: str | None) -> bool:
    """Keep historical inputs unchanged and reject unknown replay versions."""
    if version not in (None, CANDIDATE_REPLAY_V1):
        raise ValueError("unsupported candidate Silver replay version")
    return version is not None


def candidate_business_fields(row: Mapping[str, object]) -> dict[str, object]:
    """Project present standalone ChEMBL fields before EC and identity parsing."""
    return {key: row[key] for key in _CANDIDATE_BUSINESS_FIELDS if key in row}


def strip_classifier_owned_fields(
    data: Mapping[str, object],
) -> dict[str, object]:
    """Drop classifier-owned outputs so they cannot re-enter as identity anchors."""
    return {
        key: value for key, value in data.items() if not _classifier_owned_field(key)
    }


def _classifier_owned_field(key: str) -> bool:
    leaf = key.rsplit(".", 1)[-1]
    return any(
        leaf == name or leaf.startswith(name + "__") or leaf.endswith("__" + name)
        for name in CLASSIFIER_OWNED_INPUT_FIELDS
    )


def parse_channel_tokens(
    channel: ChannelName, raw: str
) -> tuple[ParsedIdentifier, ...]:
    """Parse one channel field; malformed tokens stay diagnosable in-namespace."""
    parser = _PARSERS[channel]
    return tuple(parser(token) for token in split_tokens(raw))


def build_scoped_identifiers(
    channels: Sequence[IdentityChannel],
) -> tuple[ScopedIdentifier, ...]:
    """Materialize scoped tokens for present channels; retain invalid raw text."""
    scoped: list[ScopedIdentifier] = []
    for channel in channels:
        if channel.status != "present":
            continue
        namespace = CHANNEL_KERNEL_FIELDS[channel.channel]
        for raw in channel.raw_tokens:
            scoped.append(
                ScopedIdentifier(
                    raw_token=raw,
                    namespace=namespace,
                    origin_group=channel.origin_group,
                    multiplicity_role=channel.multiplicity_role,
                    species_scope=channel.taxon,
                    entity_scope=channel.entity_scope,
                    component_scope=channel.component_scope,
                    source_field=channel.source_field,
                    source_record=channel.source_record,
                    source_hash=channel.source_hash,
                )
            )
    return tuple(scoped)


def chembl_silver_channel_projection(
    *,
    taxon: str | None,
    source_record: str | None,
    source_hash: str | None,
    entity_scope: str = "target",
    component_scope: str = "single_protein",
) -> tuple[IdentityChannel, ...]:
    """Record exact absent/blocked status for ChEMBL Silver production channels."""
    channels: list[IdentityChannel] = []
    for name in EXTENDED_IDENTITY_CHANNELS:
        status, reason = CHEMBL_SILVER_CHANNEL_BINDINGS[name]
        channels.append(
            IdentityChannel(
                channel=name,
                status=status,
                source_field=None,
                source_record=source_record,
                source_hash=source_hash,
                taxon=taxon,
                entity_scope=entity_scope,
                component_scope=component_scope,
                origin_group=CHANNEL_KERNEL_FIELDS[name],
                multiplicity_role="alternative",
                values=(),
                raw_tokens=(),
                reason=reason,
            )
        )
    return tuple(channels)


def declared_channel_projection(
    *,
    channel: ChannelName,
    raw_field_value: str,
    source_field: str,
    source_record: str | None,
    source_hash: str | None,
    taxon: str | None,
    entity_scope: str = "target",
    component_scope: str = "single_protein",
) -> IdentityChannel:
    """Project an explicitly declared offline/source-owned channel field."""
    parsed = parse_channel_tokens(channel, raw_field_value)
    diagnostics: list[str] = []
    values: list[str] = []
    raw_tokens = tuple(item.raw_token for item in parsed)
    for item in parsed:
        if item.valid and item.value is not None:
            if channel == "HGNC_NAME" and taxon not in (None, "9606"):
                diagnostics.append(f"hgnc_name_requires_human_taxon:{item.raw_token}")
                continue
            values.append(item.value)
        else:
            diagnostics.append(
                f"invalid_{CHANNEL_KERNEL_FIELDS[channel]}:{item.raw_token}"
            )
    return IdentityChannel(
        channel=channel,
        status="present",
        source_field=source_field,
        source_record=source_record,
        source_hash=source_hash,
        taxon=taxon,
        entity_scope=entity_scope,
        component_scope=component_scope,
        origin_group=CHANNEL_KERNEL_FIELDS[channel],
        multiplicity_role="alternative",
        values=tuple(dict.fromkeys(values)),
        raw_tokens=raw_tokens,
        reason=None,
        diagnostics=tuple(diagnostics),
    )


def channels_to_json(channels: Sequence[IdentityChannel]) -> str:
    """Canonical JSON for cohort/runtime parity of channel provenance."""
    payload = [channel.as_dict() for channel in channels]
    return canonical_json_bytes(payload).decode("utf-8")


def channels_from_json(raw: str | None) -> tuple[IdentityChannel, ...]:
    """Parse previously projected channel provenance without inventing status."""
    if not raw:
        return ()
    payload = json.loads(raw)
    if not isinstance(payload, list):
        raise ValueError("identity_channels must be a JSON array")
    channels: list[IdentityChannel] = []
    for item in payload:
        if not isinstance(item, dict):
            raise ValueError("identity_channels entries must be objects")
        if (
            item.get("channel") not in EXTENDED_IDENTITY_CHANNELS
            or item.get("status") not in {"present", "absent", "blocked"}
            or item.get("multiplicity_role") not in {"alternative", "required_group"}
            or not isinstance(item.get("origin_group"), str)
            or not item["origin_group"]
            or any(
                not isinstance(item.get(key, []), list)
                or any(not isinstance(value, str) for value in item.get(key, []))
                for key in ("values", "raw_tokens", "diagnostics")
            )
        ):
            raise ValueError("invalid identity_channels entry")
        channels.append(
            IdentityChannel(
                channel=item["channel"],
                status=item["status"],
                source_field=item.get("source_field"),
                source_record=item.get("source_record"),
                source_hash=item.get("source_hash"),
                taxon=item.get("taxon"),
                entity_scope=item.get("entity_scope"),
                component_scope=item.get("component_scope"),
                origin_group=item["origin_group"],
                multiplicity_role=item["multiplicity_role"],
                values=tuple(item.get("values") or ()),
                raw_tokens=tuple(item.get("raw_tokens") or ()),
                reason=item.get("reason"),
                diagnostics=tuple(item.get("diagnostics") or ()),
            )
        )
    return tuple(channels)


def channel_diagnostics(channels: Sequence[IdentityChannel]) -> tuple[Diagnostic, ...]:
    """Surface per-channel gaps and invalid tokens as input diagnostics."""
    diagnostics: list[Diagnostic] = []
    for channel in channels:
        if channel.status in {"absent", "blocked"} and channel.reason:
            diagnostics.append(
                Diagnostic(
                    f"identity_channel_{channel.status}",
                    "info",
                    f"{channel.channel}:{channel.reason}",
                )
            )
        for message in channel.diagnostics:
            diagnostics.append(Diagnostic("invalid_identity_token", "warning", message))
    return tuple(diagnostics)


def digest_source_payload(payload: object) -> str:
    """Stable SHA-256 over canonical JSON for source-hash provenance."""
    return sha256_bytes(canonical_json_bytes(payload))


__all__ = [
    "CANDIDATE_REPLAY_V1",
    "CHANNEL_KERNEL_FIELDS",
    "CHEMBL_SILVER_CHANNEL_BINDINGS",
    "CLASSIFIER_OWNED_INPUT_FIELDS",
    "EXTENDED_IDENTITY_CHANNELS",
    "ChannelName",
    "ChannelStatus",
    "EcInputState",
    "IdentityChannel",
    "build_scoped_identifiers",
    "candidate_business_fields",
    "candidate_replay_enabled",
    "channel_diagnostics",
    "channels_from_json",
    "channels_to_json",
    "chembl_silver_channel_projection",
    "classify_ec_input_state",
    "declared_channel_projection",
    "digest_source_payload",
    "parse_channel_tokens",
    "strip_classifier_owned_fields",
    "synonym_allowed_for_ec_state",
]

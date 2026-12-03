"""Input normalization. Missing markers become None; original text stays."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from typing import cast

from .identifier_normalization import (
    normalize_text,
    parse_approved_symbol,
    parse_ensembl_gene,
    parse_entrez_gene,
    split_tokens,
)
from .identifier_roles import EXTENDED_POLICY_VERSION, RANKED_CLASS_POLICIES
from .identity_channels import (
    CHANNEL_KERNEL_FIELDS,
    IdentityChannel,
    build_scoped_identifiers,
    channel_diagnostics,
    channels_from_json,
    classify_ec_input_state,
    parse_channel_tokens,
)
from .models import (
    ClassificationResult,
    Diagnostic,
    EcNumber,
    GlueFixture,
    RawTargetRow,
    RunProvenance,
    ValidatedInput,
)
from .policy import BASE_MISSING_MARKERS, EC_CATEGORIES
from .stage0.io import canonical_json_bytes, sha256_bytes

_NAMED_MARKERS = frozenset(marker for marker in BASE_MISSING_MARKERS if marker)
# Shared absence markers for gene_name and HGNC_NAME; compared casefolded.
_CHANNEL_ABSENCE_MARKERS = frozenset({"", "-", "na", "null", "n/a", "#n/a"})
_EC_NAMES = dict(EC_CATEGORIES)
_MULTI_FIELDS = (
    "uniprot",
    "uniprot_equivalent",
    "uniprot_xref",
    "synonyms",
    "ec",
    "keywords",
    "ensembl_gene",
    "entrez_gene",
    "hgnc_name",
    "gene_name",
)
_SCALAR_FIELDS = (
    "target_id",
    "gene_symbol",
    "gene_id",
    "organism",
    "isoform_suffix",
    "isoform_id",
    "name",
    "predicted_l1",
    "predicted_l2",
    "independent_family_assertion",
    "input_contract_version",
    "identity_channels",
)
_KIND = frozenset({"protein", "complex"})
_CHANNEL_PARSERS = {
    "ensembl_gene": parse_ensembl_gene,
    "entrez_gene": parse_entrez_gene,
    "hgnc_name": parse_approved_symbol,
}


def normalize_missing(value: str | None) -> str | None:
    """Map the plan's base markers to None. Any other text is unchanged."""
    if value is None:
        return None
    if value.strip() == "" or value.strip() in _NAMED_MARKERS:
        return None
    return value


def normalize_identifiers(
    value: str | None,
    *,
    field: str,
    glue_fixtures: tuple[GlueFixture, ...],
) -> tuple[str | None, str | None]:
    """Return the normalized id and an error when a glue fixture matches.

    A glued value is not rewritten. ``920840`` stays ``920840``.
    Multi-value fields are checked after a real ``;`` or ``|`` split, so one
    glued token cannot hide behind a second identifier.
    """
    subjects = _glue_subjects(value, field)
    for fixture in glue_fixtures:
        if fixture.field == field and fixture.original in subjects and fixture.signs:
            return value, f"glued identifier in {field}"
    return normalize_missing(value), None


def _glue_subjects(value: str | None, field: str) -> tuple[str, ...]:
    """Values compared to a glue fixture. Multi fields contribute each element."""
    if value is None:
        return ()
    if field not in _MULTI_FIELDS:
        return (value.strip(),)
    if field in _CHANNEL_PARSERS or field == "gene_name":
        return (value, *split_tokens(value))
    return (value, *_split_multi(value))


def parse_ec_numbers(
    raw: str | None, *, allow_preliminary: bool = False
) -> tuple[EcNumber, ...]:
    """Parse one EC field. Invalid tokens stay, with a diagnostic message."""
    normalized = normalize_missing(raw)
    if normalized is None:
        return ()
    return tuple(
        _parse_ec_token(token, allow_preliminary=allow_preliminary)
        for token in _split_multi(normalized)
    )


def _normalized_input_fields(
    row: RawTargetRow,
    *,
    glue_fixtures: tuple[GlueFixture, ...] = (),
) -> tuple[dict[str, str | None], list[str]]:
    """Validate identity before normalizing fields in their declared order."""
    errors: list[str] = []
    if not row.input_row_id:
        errors.append("input_row_id is empty")
    if any(mark in row.input_row_id for mark in ("/", "\n", "\r")):
        errors.append("invalid evidence identity")
    if row.target_kind not in _KIND:
        errors.append("target_kind must be protein or complex")
    if error := _source_business_error(row.fields.get("source_business_data")):
        errors.append(error)
    if error := _identity_channels_error(row.fields.get("identity_channels")):
        errors.append(error)
    normalized: dict[str, str | None] = {}
    for field_name in (*_SCALAR_FIELDS, *_MULTI_FIELDS):
        original = row.fields.get(field_name)
        value, glue_error = normalize_identifiers(
            original,
            field=field_name,
            glue_fixtures=glue_fixtures,
        )
        normalized[field_name] = value
        if glue_error is not None:
            errors.append(glue_error)
    return normalized, errors


def _source_business_error(value: str | None) -> str | None:
    """Reject malformed business JSON before the row reaches classification."""
    if not value:
        return None
    try:
        data = json.loads(value)
    except (TypeError, ValueError, RecursionError):
        return "source_business_data must be a JSON object"
    return (
        None if isinstance(data, dict) else "source_business_data must be a JSON object"
    )


def _identity_channels_error(value: str | None) -> str | None:
    if not value:
        return None
    try:
        channels = channels_from_json(value)
    except (TypeError, ValueError, KeyError, RecursionError):
        return "identity_channels must be a valid channel array"
    roles: dict[str, str] = {}
    for channel in channels:
        role = roles.setdefault(channel.origin_group, channel.multiplicity_role)
        if role != channel.multiplicity_role:
            return "identity_channels origin has conflicting roles"
    return None


def _copy_input_row(row: RawTargetRow) -> RawTargetRow:
    """Keep the concrete row type while detaching caller-owned source fields."""
    # dataclasses.replace preserves the concrete class and its subclass fields.
    copied: object = replace(row, fields=dict(row.fields))
    return cast(RawTargetRow, copied)


def _serialized_gene_name_matches(
    direct: str, channels: tuple[IdentityChannel, ...], values: set[str]
) -> bool:
    normalized = normalize_text(direct)
    return normalized in values or any(
        normalized == "|".join(channel.values)
        for channel in channels
        if channel.channel == "gene_name" and channel.status == "present"
    )


def _direct_channel_errors(
    normalized: dict[str, str | None], raw_channels: str
) -> list[str]:
    channels = channels_from_json(raw_channels)
    errors: list[str] = []
    for name in ("ensembl_gene", "entrez_gene", "HGNC_NAME", "gene_name"):
        field = CHANNEL_KERNEL_FIELDS[name]
        direct = normalized.get(field)
        if not direct:
            continue
        tokens = parse_channel_tokens(name, direct)
        channel_values = {
            value
            for channel in channels
            if channel.channel == name and channel.status == "present"
            for value in channel.values
        }
        if name == "gene_name" and _serialized_gene_name_matches(
            direct, channels, channel_values
        ):
            continue
        if name == "HGNC_NAME":
            channel_values.update(
                token.value
                for channel in channels
                if channel.channel == name and channel.status == "present"
                for raw in channel.raw_tokens
                if f"hgnc_name_requires_human_taxon:{raw}" in channel.diagnostics
                for token in parse_channel_tokens(name, raw)
                if token.value is not None
            )
        if any(
            token.value is None or token.value not in channel_values
            for token in tokens
            if name not in {"HGNC_NAME", "gene_name"}
            or token.raw_token.strip().casefold() not in _CHANNEL_ABSENCE_MARKERS
        ):
            errors.append(f"{field} is inconsistent with identity_channels")
    return errors


def validate_input(
    row: RawTargetRow,
    *,
    provenance: RunProvenance,
    glue_fixtures: tuple[GlueFixture, ...] = (),
    catalog: frozenset[str] = frozenset(),
    snapshot_taxon: str | None = None,
) -> ValidatedInput:
    """Validate one row. An invalid row does not compute derived fields."""
    row = _copy_input_row(row)
    fixtures: tuple[GlueFixture, ...] = glue_fixtures
    normalized, errors = _normalized_input_fields(row, glue_fixtures=fixtures)
    raw_channels = normalized.get("identity_channels")
    if raw_channels and not errors:
        errors.extend(_direct_channel_errors(normalized, raw_channels))
    if (
        raw_channels
        and not errors
        and provenance.matching_policy_version != EXTENDED_POLICY_VERSION
        and any(
            c.multiplicity_role == "required_group"
            for c in channels_from_json(raw_channels)
        )
    ):
        errors.append("required identity groups require extended matching policy")
    row_hash = sha256_bytes(canonical_json_bytes(row.fields))
    if errors:
        return _invalid(
            row,
            provenance,
            tuple(errors),
            row_hash,
        )
    ec_raw = row.fields.get("ec")
    ec_input_state = classify_ec_input_state(ec_raw)
    ec_numbers = (
        ()
        if ec_input_state in {"absent", "unavailable"}
        else parse_ec_numbers(
            ec_raw,
            allow_preliminary=(
                provenance.matching_policy_version in RANKED_CLASS_POLICIES
                or provenance.matching_policy_version == EXTENDED_POLICY_VERSION
            ),
        )
    )
    diagnostics = _ec_diagnostics(ec_numbers)
    if ec_input_state == "unavailable":
        diagnostics.append(
            Diagnostic(
                "ec_input_unavailable",
                "info",
                "EC marked unavailable; not treated as absent for synonym reserve",
            )
        )
    taxon, taxon_diagnostic = _taxon(
        normalized.get("organism"),
        snapshot_taxon,
    )
    if taxon_diagnostic is not None:
        diagnostics.append(taxon_diagnostic)
    channels, channel_values, channel_diagnostics = _identity_channel_state(
        row.fields, normalized, taxon
    )
    diagnostics.extend(channel_diagnostics)
    supplied = _supplied_ids(normalized)
    if not supplied:
        catalog_status: str | None = "not_applicable"
    elif any(identifier in catalog for identifier in supplied):
        catalog_status = "found"
    else:
        catalog_status = "not_found"
    return ValidatedInput(
        input_row_id=row.input_row_id,
        raw_fields=dict(row.fields),
        normalized_fields=normalized,
        target_id=normalized.get("target_id"),
        uniprot_accessions=_split_stored(normalized.get("uniprot")),
        gene_symbol=normalized.get("gene_symbol"),
        gene_id=normalized.get("gene_id"),
        organism=normalized.get("organism"),
        isoform_suffix=normalized.get("isoform_suffix"),
        isoform_id=normalized.get("isoform_id"),
        name=normalized.get("name"),
        synonyms=_split_stored(normalized.get("synonyms")),
        keywords=_split_stored(normalized.get("keywords")),
        predicted_l1=normalized.get("predicted_l1"),
        predicted_l2=normalized.get("predicted_l2"),
        ec_raw=ec_raw,
        ec_numbers=ec_numbers,
        target_kind=row.target_kind,
        taxon=taxon,
        catalog_status=catalog_status,
        input_validation_status="valid",
        input_errors=(),
        diagnostics=tuple(diagnostics),
        row_sha256=row_hash,
        provenance=provenance,
        auxiliary_uniprot_accessions=_split_stored(normalized.get("uniprot_xref")),
        equivalent_uniprot_accessions=_split_stored(
            normalized.get("uniprot_equivalent")
        ),
        ensembl_gene_ids=channel_values["ensembl_gene"],
        entrez_gene_ids=channel_values["entrez_gene"],
        approved_hgnc_symbols=channel_values["hgnc_name"],
        gene_names=channel_values["gene_name"],
        scoped_identifiers=build_scoped_identifiers(channels),
        ec_input_state=ec_input_state,
        identity_channels_json=normalized.get("identity_channels"),
    )


def _ec_diagnostics(ec_numbers: tuple[EcNumber, ...]) -> list[Diagnostic]:
    """Keep malformed-token warnings in their original input order."""
    diagnostics: list[Diagnostic] = []
    for number in ec_numbers:
        if not number.valid and number.diagnostic is not None:
            diagnostics.append(
                Diagnostic("invalid_ec", "warning", number.diagnostic),
            )
    return diagnostics


def validate_batch(
    rows: tuple[RawTargetRow, ...],
    *,
    provenance: RunProvenance,
    glue_fixtures: tuple[GlueFixture, ...] = (),
    catalog: frozenset[str] = frozenset(),
    snapshot_taxon: str | None = None,
) -> tuple[ValidatedInput, ...]:
    """Validate every row. One invalid row does not stop the batch."""
    return tuple(
        validate_input(
            row,
            provenance=provenance,
            glue_fixtures=glue_fixtures,
            catalog=catalog,
            snapshot_taxon=snapshot_taxon,
        )
        for row in rows
    )


def isolated_invalid_result(row: ValidatedInput) -> ClassificationResult:
    """Build the invalid_input contract: identity and provenance only."""
    if row.input_validation_status != "invalid_input":
        message = "isolated result requires invalid_input"
        raise ValueError(message)
    return ClassificationResult(
        input_row_id=row.input_row_id,
        snapshot_id=row.provenance.snapshot_id,
        input_validation_status="invalid_input",
        input_errors=row.input_errors,
        match_status=None,
        matched_target_id=None,
        candidate_target_ids=(),
        iuphar_annotation_status=None,
        iuphar_class=None,
        iuphar_subclass=None,
        iuphar_class_candidates=(),
        iuphar_type_raw=None,
        iuphar_mapping_rule_id=None,
        iuphar_mapping_version=None,
        local_status=None,
        local_class=None,
        local_subclasses=(),
        local_rule_ids=(),
        effective_class=None,
        effective_subclasses=(),
        effective_source=None,
        decision_status=None,
        conflict_codes=(),
        match_evidence_ids=(),
        local_evidence_ids=(),
        row_sha256=row.row_sha256,
        provenance=row.provenance,
        diagnostics=(),
    )


@dataclass(frozen=True, slots=True)
class BatchQuality:
    """Stable QC for one batch. It carries no clock and no assigned class."""

    status: str
    row_count: int
    invalid_count: int
    classified_count: int
    input_row_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class BatchClassification:
    """Boundary result. Valid rows are not classified here."""

    status: str
    rows: tuple[ClassificationResult, ...]
    quality: BatchQuality


def classify_batch(
    rows: tuple[RawTargetRow, ...],
    *,
    provenance: RunProvenance,
    glue_fixtures: tuple[GlueFixture, ...] = (),
    catalog: frozenset[str] = frozenset(),
    snapshot_taxon: str | None = None,
) -> BatchClassification:
    """Classify only the empty and all-invalid boundaries.

    An empty batch is a deterministic empty result plus QC. A batch whose
    every row is ``invalid_input`` is rejected and keeps no class. Any valid
    row is refused so it cannot pass silently.
    """
    if not rows:
        quality = BatchQuality("empty", 0, 0, 0, ())
        return BatchClassification("empty", (), quality)
    validated = validate_batch(
        rows,
        provenance=provenance,
        glue_fixtures=glue_fixtures,
        catalog=catalog,
        snapshot_taxon=snapshot_taxon,
    )
    if any(row.input_validation_status != "invalid_input" for row in validated):
        message = "classify_batch does not assign classes"
        raise ValueError(message)
    results = tuple(isolated_invalid_result(row) for row in validated)
    quality = BatchQuality(
        "rejected",
        len(results),
        len(results),
        0,
        tuple(row.input_row_id for row in results),
    )
    return BatchClassification("rejected", results, quality)


def require_approved_normalization(provenance: RunProvenance) -> None:
    """Refuse an accepted run while the marker version is unapproved."""
    if not (provenance.normalization_version or "").strip():
        message = "missing_markers version не утверждена"
        raise ValueError(message)


def _invalid(
    row: RawTargetRow,
    provenance: RunProvenance,
    errors: tuple[str, ...],
    row_hash: str,
) -> ValidatedInput:
    return ValidatedInput(
        input_row_id=row.input_row_id,
        raw_fields=dict(row.fields),
        normalized_fields={},
        target_id=None,
        uniprot_accessions=(),
        gene_symbol=None,
        gene_id=None,
        organism=None,
        isoform_suffix=None,
        isoform_id=None,
        name=None,
        synonyms=(),
        keywords=(),
        predicted_l1=None,
        predicted_l2=None,
        ec_raw=row.fields.get("ec"),
        ec_numbers=(),
        target_kind=row.target_kind,
        taxon=None,
        catalog_status=None,
        input_validation_status="invalid_input",
        input_errors=errors,
        diagnostics=(),
        row_sha256=row_hash,
        provenance=provenance,
        ec_input_state=classify_ec_input_state(row.fields.get("ec")),
    )


def _empty_channel_values() -> dict[str, tuple[str, ...]]:
    return {
        "ensembl_gene": (),
        "entrez_gene": (),
        "hgnc_name": (),
        "gene_name": (),
    }


def _hgnc_taxon_blocks(taxon: str | None) -> bool:
    return taxon not in (None, "9606")


def _append_invalid_token(
    diagnostics: list[Diagnostic], field: str, raw_token: str
) -> None:
    diagnostics.append(
        Diagnostic(
            "invalid_identity_token",
            "warning",
            f"invalid_{field}:{raw_token}",
        )
    )


def _append_hgnc_taxon_isolation(diagnostics: list[Diagnostic]) -> None:
    diagnostics.append(
        Diagnostic(
            "hgnc_taxon_isolation",
            "warning",
            "HGNC_NAME values are not transferred to non-human taxon peers",
        )
    )


def _values_from_present_channels(
    channels: tuple[IdentityChannel, ...],
    taxon: str | None,
    diagnostics: list[Diagnostic],
) -> dict[str, tuple[str, ...]]:
    values = _empty_channel_values()
    for channel in channels:
        if channel.status != "present":
            continue
        field = CHANNEL_KERNEL_FIELDS[channel.channel]
        if (
            (channel.taxon is not None and channel.taxon != taxon)
            or channel.entity_scope not in (None, "target")
            or channel.component_scope not in (None, "single_protein", "unspecified")
        ):
            diagnostics.append(
                Diagnostic(
                    "identity_channel_scope_mismatch",
                    "warning",
                    f"{channel.channel}: incompatible identity scope",
                )
            )
            continue
        if channel.channel == "HGNC_NAME" and _hgnc_taxon_blocks(taxon):
            _append_hgnc_taxon_isolation(diagnostics)
            values[field] = ()
            continue
        present = (
            tuple(
                value
                for value in channel.values
                if value.strip().casefold() not in _CHANNEL_ABSENCE_MARKERS
            )
            if channel.channel in {"gene_name", "HGNC_NAME"}
            else channel.values
        )
        values[field] = tuple(dict.fromkeys((*values[field], *present)))
    return values


def _parse_named_channel_field(
    field: str,
    raw: str,
    taxon: str | None,
    diagnostics: list[Diagnostic],
    *,
    legacy: bool,
) -> tuple[str, ...]:
    parser = _CHANNEL_PARSERS[field]
    tokens = (
        tuple(re.split(r"[;|,]", raw))
        if legacy and field == "hgnc_name"
        else split_tokens(raw)
    )
    if field == "hgnc_name":
        tokens = tuple(
            token
            for token in tokens
            if token.strip().casefold() not in _CHANNEL_ABSENCE_MARKERS
        )
    parsed = tuple(parser(token) for token in tokens)
    for item in parsed:
        if item.value is None:
            _append_invalid_token(diagnostics, field, item.raw_token)
    if field == "hgnc_name" and _hgnc_taxon_blocks(taxon):
        _append_hgnc_taxon_isolation(diagnostics)
        return ()
    return tuple(dict.fromkeys(item.value for item in parsed if item.value is not None))


def _parse_gene_name_field(
    raw: str, diagnostics: list[Diagnostic], *, legacy: bool
) -> tuple[str, ...]:
    inputs = re.findall(r"(?:\\.|&[#\w]+;|[^;,])+", raw) if legacy else (raw,)
    parsed = tuple(
        token
        for value in inputs
        for token in parse_channel_tokens("gene_name", value)
        if token.raw_token.strip().casefold() not in _CHANNEL_ABSENCE_MARKERS
    )
    for item in parsed:
        if item.value is None:
            _append_invalid_token(diagnostics, "gene_name", item.raw_token)
    return tuple(dict.fromkeys(item.value for item in parsed if item.value is not None))


def _identity_channel_state(
    raw_fields: dict[str, str | None],
    normalized: dict[str, str | None],
    taxon: str | None,
) -> tuple[
    tuple[IdentityChannel, ...],
    dict[str, tuple[str, ...]],
    list[Diagnostic],
]:
    """Resolve present channel values without cross-namespace promotion."""
    diagnostics: list[Diagnostic] = []
    raw_json = normalized.get("identity_channels") or raw_fields.get(
        "identity_channels"
    )
    if raw_json:
        channels = channels_from_json(raw_json)
        diagnostics.extend(channel_diagnostics(channels))
        return (
            channels,
            _values_from_present_channels(channels, taxon, diagnostics),
            diagnostics,
        )
    values = _empty_channel_values()
    for field in _CHANNEL_PARSERS:
        raw = normalized.get(field)
        if raw is None:
            continue
        values[field] = _parse_named_channel_field(
            field,
            raw,
            taxon,
            diagnostics,
            legacy=not normalized.get("input_contract_version"),
        )
    gene_name = normalized.get("gene_name")
    if gene_name is not None:
        values["gene_name"] = _parse_gene_name_field(
            gene_name, diagnostics, legacy=not normalized.get("input_contract_version")
        )
    return (), values, diagnostics


def _parse_ec_token(token: str, *, allow_preliminary: bool) -> EcNumber:
    parts = token.split(".")
    if not 1 <= len(parts) <= 4 or not _ascii_digits(parts[0]):
        return _bad_ec(token)
    try:
        top = int(parts[0])
    except ValueError:
        return _bad_ec(token)
    if top not in _EC_NAMES:
        return _bad_ec(token)
    seen_dash = False
    depth = 0
    levels: list[str] = []
    prefix: list[str] = []
    for index, part in enumerate(parts):
        if (
            allow_preliminary
            and index == 3
            and not seen_dash
            and re.fullmatch(r"n[1-9]\d*", part, re.IGNORECASE | re.ASCII)
        ):
            # A preliminary entry confirms the numeric hierarchy through level three.
            break
        if part == "-":
            seen_dash = True
            continue
        if seen_dash or not _ascii_digits(part):
            return _bad_ec(token)
        depth += 1
        prefix.append(part)
        levels.append(".".join(prefix))
    return EcNumber(
        raw=token,
        valid=True,
        depth=depth,
        confirmed_levels=tuple(levels),
        category_name=_EC_NAMES[top],
        diagnostic=None,
    )


def _ascii_digits(value: str) -> bool:
    return value.isascii() and value.isdigit()


def _bad_ec(token: str) -> EcNumber:
    return EcNumber(
        raw=token,
        valid=False,
        depth=None,
        confirmed_levels=(),
        category_name=None,
        diagnostic=f"invalid EC token: {token}",
    )


def _split_multi(value: str) -> tuple[str, ...]:
    return tuple(
        part.strip()
        for part in re.split(r"[;|]", value)
        if normalize_missing(part) is not None
    )


def _split_stored(value: str | None) -> tuple[str, ...]:
    if value is None:
        return ()
    return _split_multi(value)


def _supplied_ids(normalized: dict[str, str | None]) -> tuple[str, ...]:
    values: list[str] = []
    target_id = normalized.get("target_id")
    if target_id is not None:
        values.append(target_id)
    values.extend(_split_stored(normalized.get("uniprot")))
    gene_id = normalized.get("gene_id")
    if gene_id is not None:
        values.append(gene_id)
    return tuple(values)


def _taxon(
    organism: str | None,
    snapshot_taxon: str | None,
) -> tuple[str | None, Diagnostic | None]:
    if snapshot_taxon and organism and snapshot_taxon != organism:
        return snapshot_taxon, Diagnostic(
            "taxon_source_conflict",
            "warning",
            "organism differs from the snapshot taxon; GtoPdb taxon is used",
        )
    if snapshot_taxon:
        return snapshot_taxon, None
    return organism, None

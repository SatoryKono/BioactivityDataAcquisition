"""Import and render the target-class batch without rewriting source data."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from types import MappingProxyType

from .comparison import (
    ParityInputs,
    ParityPublication,
    build_m_parity_report,
    write_m_parity_report,
)
from .csv_io import read_csv_records
from .delivery import _create_new, _path_inside_root, result_names
from .family_candidates import FamilyAssertion, render_family_candidate_companion
from .models import EXTENDED_RESULT_FIELDS, RawTargetRow, RunProvenance
from .pipeline import BatchResult, IndexedSnapshot, RowResult, classify_batch
from .reference_annotations import (
    AcceptedReference,
    ExactScopeReference,
    validate_exact_scope_projection,
    validate_reference_projection,
)
from .stage0.io import canonical_json_bytes

BIOETL_TARGET_KERNEL_CSV_V1 = "bioetl_target_kernel_csv_v1"
BIOETL_TARGET_KERNEL_CSV_V2 = "bioetl_target_kernel_csv_v2"
HISTORICAL_OUTPUT_VERSIONS = frozenset({"3.0.0", "3.1.0"})
SUPPORTED_OUTPUT_VERSIONS = frozenset({"3.0.0", "3.1.0", "3.3.0"})
_CLASSIFICATION_JSON = "classification.json"
OUTPUT_ARTIFACT_NAMES = (
    _CLASSIFICATION_JSON,
    "evidence.json",
    "candidates.json",
    "components.json",
    "diagnostics.json",
    "metrics.json",
)
_INVALID_CSV_ROW_WIDTH = "invalid CSV row width"
_BIOETL_KERNEL_COLUMNS_V1 = frozenset(
    {
        "input_row_id",
        "target_kind",
        "target_chembl_id",
        "target_id",
        "uniprot",
        "organism",
        "name",
    }
)
_BIOETL_KERNEL_EXTENDED_COLUMNS = (
    "ensembl_gene_id",
    "entrez_gene_id",
    "hgnc_name",
    "gene_name",
)
_BIOETL_KERNEL_COLUMNS_V2 = _BIOETL_KERNEL_COLUMNS_V1 | frozenset(
    _BIOETL_KERNEL_EXTENDED_COLUMNS
)
_IMPORT_PROVENANCE_COLUMNS = frozenset(
    {"import_profile", "source_path", "source_sha256", "source_record"}
)


def read_bioetl_target_kernel_csv_v1(
    content: bytes, *, source_path: str, target_kind: str
) -> tuple[RawTargetRow, ...]:
    """Read explicit kernel fields with canonical TaxID text, without guessing.

    This profile keeps ChEMBL and provider identity separate. Species names,
    padded TaxIDs and unknown sentinels must be converted by a source-owned
    producer before this boundary; blank taxonomy remains explicitly missing.
    """
    return _read_bioetl_target_kernel_csv(
        content,
        source_path=source_path,
        target_kind=target_kind,
        format_version=BIOETL_TARGET_KERNEL_CSV_V1,
        required_columns=_BIOETL_KERNEL_COLUMNS_V1,
        forbidden_columns=_BIOETL_KERNEL_EXTENDED_COLUMNS,
    )


def read_bioetl_target_kernel_csv_v2(
    content: bytes, *, source_path: str, target_kind: str
) -> tuple[RawTargetRow, ...]:
    """Read the extended kernel CSV; version is explicit, never inferred by header."""
    return _read_bioetl_target_kernel_csv(
        content,
        source_path=source_path,
        target_kind=target_kind,
        format_version=BIOETL_TARGET_KERNEL_CSV_V2,
        required_columns=_BIOETL_KERNEL_COLUMNS_V2,
        forbidden_columns=(),
    )


def _read_bioetl_target_kernel_csv(
    content: bytes,
    *,
    source_path: str,
    target_kind: str,
    format_version: str,
    required_columns: frozenset[str],
    forbidden_columns: tuple[str, ...] | frozenset[str],
) -> tuple[RawTargetRow, ...]:
    if not source_path.strip() or target_kind not in {"protein", "complex"}:
        raise ValueError(
            "canonical CSV import requires a source and explicit target kind"
        )
    headers, source_rows = read_csv_records(content)
    _require_bioetl_kernel_header(
        headers,
        format_version=format_version,
        required_columns=required_columns,
        forbidden_columns=frozenset(forbidden_columns),
    )
    if (
        format_version == BIOETL_TARGET_KERNEL_CSV_V1
        and {"hgnc_name", "gene_name"}.intersection(headers)
        and any(
            row.get("input_contract_version") != "chembl_target_kernel_extended_v1"
            for row in source_rows
        )
    ):
        raise ValueError("invalid extended v1 input contract")
    digest = hashlib.sha256(content).hexdigest()
    rows = tuple(
        _bioetl_kernel_row(
            raw,
            record,
            source_path,
            target_kind,
            digest,
            format_version=format_version,
        )
        for record, raw in enumerate(source_rows, 1)
    )
    if len({row.input_row_id for row in rows}) != len(rows):
        raise ValueError("duplicate canonical CSV input_row_id")
    return rows


def _require_bioetl_kernel_header(
    headers: Sequence[str],
    *,
    format_version: str,
    required_columns: frozenset[str],
    forbidden_columns: frozenset[str],
) -> None:
    if (
        len(headers) != len(set(headers))
        or not required_columns.issubset(headers)
        or bool(_IMPORT_PROVENANCE_COLUMNS.intersection(headers))
        or bool(
            forbidden_columns.intersection(headers)
            - (
                {"hgnc_name", "gene_name"}
                if "input_contract_version" in headers
                else set()
            )
        )
        or any(not header.strip() for header in headers)
    ):
        raise ValueError(f"invalid {format_version} header")


def _bioetl_kernel_identity(raw: dict[str, str], target_kind: str) -> str:
    """Require a coherent row before constructing its source provenance."""
    if None in raw or any(value is None for value in raw.values()):
        raise ValueError(_INVALID_CSV_ROW_WIDTH)
    identity = raw["input_row_id"]
    if not identity.strip() or any(mark in identity for mark in ("/", "\n", "\r")):
        raise ValueError("invalid canonical CSV input_row_id")
    if raw["target_kind"] != target_kind:
        raise ValueError("canonical CSV target_kind differs from selected profile")
    return identity


def _require_canonical_taxon(taxon: str) -> None:
    if taxon and re.fullmatch(r"[1-9]\d*", taxon, flags=re.ASCII) is None:
        raise ValueError(
            "canonical CSV organism must be a positive ASCII TaxID or blank"
        )


def _bioetl_kernel_row(
    raw: dict[str, str],
    record: int,
    source_path: str,
    target_kind: str,
    digest: str,
    *,
    format_version: str,
) -> RawTargetRow:
    identity = _bioetl_kernel_identity(raw, target_kind)
    _require_canonical_taxon(raw["organism"])
    fields: dict[str, str | None] = {
        key: value
        for key, value in raw.items()
        if key not in {"input_row_id", "target_kind"}
    }
    fields.update(
        import_profile=format_version,
        source_path=source_path,
        source_sha256=digest,
        source_record=str(record),
    )
    return RawTargetRow(identity, fields, target_kind)


def read_legacy_batch(content: bytes) -> tuple[RawTargetRow, ...]:
    """Decode a CSV, retaining original legacy class only as a source field."""
    headers, source_rows = read_csv_records(content)
    if len(headers) != len(set(headers)) or not {
        "input_row_id",
        "target_kind",
    }.issubset(headers):
        raise ValueError("invalid CSV header: expected unique columns and row ID/kind")
    rows: list[RawTargetRow] = []
    for row in source_rows:
        if None in row or any(value is None for value in row.values()):
            raise ValueError(_INVALID_CSV_ROW_WIDTH)
        fields: dict[str, str | None] = {
            k: v for k, v in row.items() if k not in {"input_row_id", "target_kind"}
        }
        rows.append(RawTargetRow(row["input_row_id"], fields, row["target_kind"]))
    return tuple(rows)


def read_chembl_target_csv_v1(
    content: bytes, *, source_path: str, target_kind: str
) -> tuple[RawTargetRow, ...]:
    """Adapt the pinned project export with an explicitly approved row kind.

    No ChEMBL identifier becomes an IUPHAR ID and no species/kind is guessed.
    All source columns and byte/record provenance remain alongside aliases.
    """
    if not source_path or target_kind not in {"protein", "complex"}:
        raise ValueError(
            "project CSV import requires a source and explicit target kind"
        )
    headers, source_rows = read_csv_records(content)
    expected = (
        "target_chembl_id",
        "isoform_ids",
        "isoform_names",
        "isoforms",
        "organism",
        "pH_dependence",
        "primaryAccession",
        "target_names",
        "target_uniprot_id",
    )
    if headers != expected:
        raise ValueError("invalid chembl_target_csv_v1 header")
    digest = hashlib.sha256(content).hexdigest()
    identity = hashlib.sha256(source_path.encode("utf-8")).hexdigest()
    rows = [
        _chembl_target_row(raw, record, source_path, target_kind, digest, identity)
        for record, raw in enumerate(source_rows, 1)
    ]
    return tuple(rows)


def _chembl_target_row(
    raw: dict[str, str],
    record: int,
    source_path: str,
    target_kind: str,
    digest: str,
    identity: str,
) -> RawTargetRow:
    """Preserve source columns and record identity after strict width checks."""
    if None in raw or any(value is None for value in raw.values()):
        raise ValueError(_INVALID_CSV_ROW_WIDTH)
    names = tuple(
        name.strip() for name in raw["target_names"].split("|") if name.strip()
    )
    fields = {
        **raw,
        "uniprot": raw["primaryAccession"],
        "name": names[0] if names else None,
        "synonyms": "|".join(names[1:]),
        "import_profile": "chembl_target_csv_v1",
        "source_path": source_path,
        "source_sha256": digest,
        "source_record": str(record),
    }
    return RawTargetRow(f"stage0:{identity}:{digest}:{record}", fields, target_kind)


def _component_id_projection(raw: Mapping[str, str | None]) -> list[str]:
    return sorted(
        {
            item.strip()
            for item in re.split(r"[;|]", raw.get("component_ids") or "")
            if item.strip()
        }
    )


def _classification_context_fields(
    output: RowResult, is_valid: bool
) -> dict[str, object]:
    """Keep local inference and valid-only input projections in source order."""
    return {
        "local_candidates": output.local.local_candidates if output.local else (),
        "ec_categories": output.local.ec_categories if output.local else None,
        "multiple_ec_categories": output.local.multiple_ec_categories
        if output.local
        else None,
        "ec_numbers": [asdict(number) for number in output.validated.ec_numbers]
        if is_valid
        else None,
        "upstream_confidence": _source_confidence(output.validated.raw_fields)
        if is_valid
        else None,
    }


def _extended_fields_asserted(entry: Mapping[str, object]) -> bool:
    return any(
        entry.get(field) is not None and entry.get(field) != ()
        for field in EXTENDED_RESULT_FIELDS
    )


def _require_validated_extended_projection(
    output: RowResult,
    entry: Mapping[str, object],
    extended_reference: ExactScopeReference | None,
) -> None:
    """Serialize non-empty extended assertions only after exact-scope validation."""
    if not _extended_fields_asserted(entry):
        return
    if extended_reference is None:
        raise ValueError("extended reference projection is not validated")
    validate_exact_scope_projection(
        output.result,
        extended_reference,
        taxon=output.validated.taxon,
        entity=output.validated.target_kind,
    )


def _classification_row(
    output: RowResult,
    *,
    output_version: str = "3.1.0",
    extended_reference: ExactScopeReference | None = None,
) -> dict[str, object]:
    """Keep the computed row projection separate from child-table rendering."""
    entry = asdict(output.result)
    if output_version in HISTORICAL_OUTPUT_VERSIONS | {"candidate-v1"}:
        for field in EXTENDED_RESULT_FIELDS:
            del entry[field]
    elif output_version == "3.3.0":
        _require_validated_extended_projection(output, entry, extended_reference)
    else:
        raise ValueError("unsupported classification output version")
    raw = output.validated.raw_fields
    legacy_class = (
        raw.get("legacy_iuphar_class")
        or raw.get("old_iuphar_class")
        or raw.get("iuphar_class")
    )
    is_valid = output.validated.input_validation_status == "valid"
    entry.update(
        legacy_iuphar_class=legacy_class,
        legacy_source_status="unverified_historical" if legacy_class else None,
        target_chembl_id=raw.get("target_chembl_id"),
        target_kind=output.validated.target_kind,
        taxon_id=output.validated.taxon,
        uniprot_accessions=output.validated.uniprot_accessions,
        component_ids=_component_id_projection(raw),
        name=output.validated.name,
        isoform_id=output.validated.isoform_id,
        isoform_suffix=output.validated.isoform_suffix,
        raw_fields=dict(raw),
        normalized_fields={
            key: value
            for key, value in output.validated.normalized_fields.items()
            if output_version not in HISTORICAL_OUTPUT_VERSIONS
            or key
            not in {
                "ensembl_gene",
                "entrez_gene",
                "hgnc_name",
                "gene_name",
                "identity_channels",
                "input_contract_version",
                "independent_family_assertion",
            }
        },
        match_method=output.match_methods,
        provider_release=output.provider_release,
        payload_sha256=output.annotation.payload_sha256 if output.annotation else None,
        iuphar_family_ids=output.annotation.family_ids if output.annotation else (),
        iuphar_subclasses=list(output.direct.iuphar_subclasses)
        if output.direct
        else [],
        iuphar_annotation_capability=(
            output.direct.annotation_capability if output.direct else None
        ),
        iuphar_family_paths=[asdict(path) for path in output.direct.paths]
        if output.direct
        else [],
        **_classification_context_fields(output, is_valid),
    )
    if (
        output_version in HISTORICAL_OUTPUT_VERSIONS
        and EXTENDED_RESULT_FIELDS.intersection(entry)
    ):
        raise ValueError("historical classification projection leaked extended fields")
    return entry


def render_batch(
    result: BatchResult,
    *,
    output_version: str = "3.1.0",
    extended_reference: ExactScopeReference | None = None,
) -> Mapping[str, bytes]:
    """Return deterministic output/evidence/candidates/diagnostics/QC bytes."""
    if output_version not in SUPPORTED_OUTPUT_VERSIONS:
        raise ValueError("unsupported classification output version")
    rows = [
        _classification_row(
            output,
            output_version=output_version,
            extended_reference=extended_reference,
        )
        for output in result.rows
    ]
    artifacts = {
        _CLASSIFICATION_JSON: canonical_json_bytes(rows),
        "evidence.json": canonical_json_bytes(
            [asdict(item) for output in result.rows for item in output.evidence.records]
        ),
        "candidates.json": canonical_json_bytes(
            [asdict(item) for output in result.rows for item in output.candidates]
        ),
        "components.json": canonical_json_bytes(
            [asdict(item) for item in result.components]
        ),
        "diagnostics.json": canonical_json_bytes(
            [
                {"input_row_id": row, **asdict(diagnostic)}
                for row, diagnostic in result.diagnostics
            ]
        ),
        "metrics.json": canonical_json_bytes(
            {
                "status": result.status,
                **result.metrics,
            }
        ),
    }
    if tuple(artifacts) != OUTPUT_ARTIFACT_NAMES:
        raise ValueError("classification output package must keep the six named files")
    return MappingProxyType(artifacts)


def publish_family_candidate_companion(
    result: BatchResult,
    *,
    snapshot: IndexedSnapshot,
    assertions: tuple[FamilyAssertion, ...],
    destination: Path,
    root: Path,
) -> str:
    """Write one optional, immutable candidate artifact and return its SHA-256."""
    path = _path_inside_root(destination, root)
    payload = render_family_candidate_companion(result, snapshot, assertions)
    if not _create_new(path, payload, root=root):
        raise FileExistsError("family candidate destination already exists")
    return hashlib.sha256(payload).hexdigest()


def render_candidate_reference_companion(
    result: BatchResult, *, reference: AcceptedReference
) -> bytes:
    """Serialize the isolated candidate's projections and their full source facts.

    This is a qualification companion, not an admission or a V33 output.
    Each row remains singular even where multiple memberships or alternatives
    contributed to its projection.
    """
    rows: list[dict[str, object]] = []
    for output in result.rows:
        projection = output.reference_projection
        if projection is None:
            if output.result.input_validation_status == "invalid_input":
                rows.append(
                    {"input_row_id": output.result.input_row_id, "projection": None}
                )
                continue
            raise ValueError("candidate reference projection is missing")
        validate_reference_projection(projection, reference)
        rows.append(
            {
                "input_row_id": output.result.input_row_id,
                "projection": asdict(projection),
            }
        )
    catalog = reference.catalog
    return canonical_json_bytes(
        {
            "artifact": "bioetl_iuphar_candidate_reference_companion",
            "schema_version": 1,
            "acceptance": None,
            "dictionary_version": reference.version,
            "families": [asdict(item) for item in reference.families],
            "family_aliases": [asdict(item) for item in reference.family_aliases],
            "identity_edges": [asdict(item) for item in catalog.identity_edges],
            "memberships": [asdict(item) for item in catalog.memberships],
            "family_graph": [asdict(item) for item in catalog.family_graph],
            "type_assertions": [asdict(item) for item in catalog.type_assertions],
            "coverage": [asdict(item) for item in catalog.coverage],
            "ledger": [asdict(item) for item in catalog.ledger],
            "limits": asdict(catalog.limits),
            "rows": rows,
        }
    )


def isolated_candidate_snapshot_id(
    source_snapshot: bytes, raw_source_snapshot: bytes | None = None
) -> str:
    """Bind an isolated candidate identity to every source snapshot it uses."""
    identity = "isolated-candidate:" + hashlib.sha256(source_snapshot).hexdigest()
    if raw_source_snapshot is not None:
        identity += ":" + hashlib.sha256(raw_source_snapshot).hexdigest()
    return identity


def _validated_raw_candidate_source(
    raw_source_snapshot: bytes | None, reference: AcceptedReference
) -> dict[str, object] | None:
    """Require candidate identity edges to match their retained source bytes."""
    if raw_source_snapshot is None:
        if reference.catalog.identity_edges:
            raise ValueError(
                "isolated candidate identity edges require their source snapshot"
            )
        return None
    document = json.loads(raw_source_snapshot)
    if (
        not isinstance(document, dict)
        or document.get("artifact") != "bioetl_iuphar_raw_species_candidate_snapshot"
        or type(document.get("schema_version")) is not int
        or document.get("schema_version") not in (1, 2)
        or document.get("acceptance", False) is not None
        or document.get("complete") is not False
        or document.get("identity_edges")
        != [asdict(edge) for edge in reference.catalog.identity_edges]
    ):
        raise ValueError("invalid isolated raw candidate source snapshot")
    return document


def render_isolated_candidate_qualification(
    rows: tuple[RawTargetRow, ...],
    *,
    snapshot: IndexedSnapshot,
    source_snapshot: bytes,
    provenance: RunProvenance,
    run_id: str,
    raw_source_snapshot: bytes | None = None,
) -> bytes:
    """Recompute isolated candidate output from input rows and a verified snapshot.

    The caller must load the snapshot from verified candidate dependencies.
    This artifact is qualification evidence, not an admission or V33 output.
    """
    reference = snapshot.accepted_reference
    if (
        reference is None
        or snapshot.reference_catalog != reference.catalog
        or snapshot.complete
        or snapshot.admission_complete is not False
        or snapshot.snapshot_id
        != isolated_candidate_snapshot_id(source_snapshot, raw_source_snapshot)
    ):
        raise ValueError(
            "isolated candidate qualification requires an incomplete reference snapshot"
        )
    source_document = json.loads(source_snapshot)
    if (
        not isinstance(source_document, dict)
        or source_document.get("artifact")
        != "bioetl_iuphar_extended_candidate_snapshot"
        or type(source_document.get("schema_version")) is not int
        or source_document.get("schema_version") not in (2, 3)
        or not isinstance(source_document.get("type_ledger"), list)
        or (
            source_document.get("schema_version") == 3
            and not isinstance(source_document.get("source_identity_facts"), list)
        )
    ):
        raise ValueError("invalid isolated candidate source snapshot")
    raw_document = _validated_raw_candidate_source(raw_source_snapshot, reference)
    result = classify_batch(
        rows, snapshot=snapshot, provenance=provenance, run_id=run_id
    )
    output = [
        _classification_row(classified, output_version="candidate-v1")
        for classified in result.rows
    ]
    for row, classified in zip(output, result.rows, strict=True):
        projection = classified.reference_projection
        for field in (
            "iuphar_family_name",
            "iuphar_family_id",
            "iuphar_type_name",
            "iuphar_type_index",
            "family_scope",
            "type_scope",
        ):
            row[field] = getattr(projection, field) if projection is not None else None
    companion = json.loads(
        render_candidate_reference_companion(result, reference=reference)
    )
    # Unresolved type facts are not accepted assertions, but must remain visible
    # alongside the derived dictionary, including their original provenance.
    companion["source_snapshot"] = source_document
    if raw_document is not None:
        companion["raw_source_snapshot"] = raw_document
    dictionary = {key: value for key, value in companion.items() if key != "rows"}
    return canonical_json_bytes(
        {
            "artifact": "bioetl_iuphar_isolated_candidate_qualification",
            "schema_version": 1,
            "acceptance": None,
            "snapshot_id": snapshot.snapshot_id,
            "reference_sha256": hashlib.sha256(
                canonical_json_bytes(dictionary)
            ).hexdigest(),
            "classification": output,
            "reference_companion": companion,
        }
    )


def write_isolated_candidate_qualification(
    destination: Path,
    *,
    root: Path,
    rows: tuple[RawTargetRow, ...],
    snapshot: IndexedSnapshot,
    source_snapshot: bytes,
    provenance: RunProvenance,
    run_id: str,
    raw_source_snapshot: bytes | None = None,
) -> str:
    """Publish an immutable isolated qualification and return its SHA-256."""
    payload = render_isolated_candidate_qualification(
        rows,
        snapshot=snapshot,
        source_snapshot=source_snapshot,
        provenance=provenance,
        run_id=run_id,
        raw_source_snapshot=raw_source_snapshot,
    )
    if not _create_new(destination, payload, root=root):
        raise FileExistsError("candidate qualification destination already exists")
    return hashlib.sha256(payload).hexdigest()


def _source_confidence(raw: Mapping[str, str | None]) -> dict[str, str | None] | None:
    keys = ("confidence", "confidence_method", "confidence_version", "confidence_scale")
    return (
        {key: raw.get(key) for key in keys}
        if all(raw.get(key) for key in keys)
        else None
    )


def run_csv_pipeline(
    source: Path,
    *,
    root: Path,
    snapshot: IndexedSnapshot,
    provenance: RunProvenance,
    run_id: str,
    parity: ParityPublication | None = None,
) -> tuple[BatchResult, Path | None]:
    """Read the legacy CSV, run the indexed pipeline, publish its bytes once.

    ``parity`` is optional. When it is present the seal and historical rows
    were fixed before this call, and the M parity report is written beside the
    source. It is not a member of the proof package.
    """
    source_path = _path_inside_root(source, root)
    if not provenance.rules_version:
        raise ValueError("the export needs a named rules version")
    result = classify_batch(
        read_legacy_batch(source_path.read_bytes()),
        snapshot=snapshot,
        provenance=provenance,
        run_id=run_id,
    )
    published = publish_batch(
        source_path,
        root=root,
        snapshot_id=snapshot.snapshot_id,
        rules_version=provenance.rules_version,
        run_id=run_id,
        result=result,
    )
    if parity is not None:
        publish_m_parity(result, parity, directory=source_path.parent, root=root)
    return result, published


def publish_m_parity(
    result: BatchResult,
    publication: ParityPublication,
    *,
    directory: Path,
    root: Path,
) -> Path:
    """Write ``m-parity-report.json`` from a sealed request and this batch."""
    report = build_m_parity_report(
        ParityInputs(
            original_m=publication.original_m,
            new_result=parity_rows_from_batch(result),
            saved_excel=publication.saved_excel,
            independent_reference=publication.independent_reference,
            control_run=publication.control_run,
            basis_seal=publication.basis_seal,
        )
    )
    return write_m_parity_report(report, _path_inside_root(directory, root))


def parity_rows_from_batch(
    result: BatchResult,
    *,
    output_version: str = "3.1.0",
    extended_reference: ExactScopeReference | None = None,
) -> tuple[dict[str, str], ...]:
    """Project classified rows onto the string fields the parity report compares."""
    return tuple(
        _parity_row(
            _classification_row(
                output,
                output_version=output_version,
                extended_reference=extended_reference,
            )
        )
        for output in result.rows
    )


_PARITY_SCALAR_FIELDS = (
    "capability",
    "decision_status",
    "effective_class",
    "effective_source",
    "gene_id",
    "gene_symbol",
    "input_row_id",
    "input_validation_status",
    "isoform_id",
    "isoform_suffix",
    "iuphar_annotation_status",
    "iuphar_class",
    "iuphar_family_name",
    "iuphar_family_id",
    "iuphar_type_name",
    "iuphar_type_index",
    "family_scope",
    "type_scope",
    "iuphar_mapping_rule_id",
    "iuphar_mapping_version",
    "iuphar_subclass",
    "iuphar_type_raw",
    "legacy_iuphar_class",
    "local_class",
    "local_status",
    "match_status",
    "matched_target_id",
    "normalization_version",
    "organism",
    "payload_sha256",
    "provider_release",
    "rules_version",
    "schema_version",
    "snapshot_id",
    "target_id",
    "target_kind",
    "uniprot",
)
_PARITY_SEQUENCE_FIELDS = (
    "accepted_annotation_ids",
    "candidate_target_ids",
    "conflict_codes",
    "effective_subclasses",
    "family_ids",
    "iuphar_class_candidates",
    "iuphar_family_ids",
    "iuphar_family_paths",
    "input_errors",
    "local_candidates",
    "local_rule_ids",
    "local_subclasses",
    "match_method",
)
_PARITY_IDENTITY_FROM_RAW = (
    "gene_id",
    "gene_symbol",
    "organism",
    "target_id",
    "uniprot",
)
_PARITY_VERSION_FIELDS = (
    "normalization_version",
    "rules_version",
    "schema_version",
)


def _parity_row(entry: Mapping[str, object]) -> dict[str, str]:
    flat = _parity_flat(entry)
    row: dict[str, str] = {}
    for field in _PARITY_SCALAR_FIELDS:
        text = _parity_scalar(flat.get(field))
        if text is not None:
            row[field] = text
        elif field in EXTENDED_RESULT_FIELDS and field in flat and flat[field] is None:
            row[field] = "null"
    for field in _PARITY_SEQUENCE_FIELDS:
        text = _parity_sequence(flat.get(field))
        if text is not None:
            row[field] = text
    provenance = flat.get("provenance")
    if isinstance(provenance, str):
        row["provenance"] = provenance
    return row


def _parity_flat(entry: Mapping[str, object]) -> dict[str, object]:
    flat = dict(entry)
    raw = entry.get("raw_fields")
    if isinstance(raw, Mapping):
        for key in _PARITY_IDENTITY_FROM_RAW:
            if flat.get(key) is None:
                flat[key] = raw.get(key)
    provenance = entry.get("provenance")
    if isinstance(provenance, Mapping):
        for key in _PARITY_VERSION_FIELDS:
            if flat.get(key) is None:
                flat[key] = provenance.get(key)
        flat["provenance"] = _parity_json(dict(provenance))
    return flat


def _parity_scalar(value: object) -> str | None:
    if isinstance(value, str):
        return value
    return None


def _parity_sequence(value: object) -> str | None:
    if not isinstance(value, list | tuple):
        return None
    return _parity_json(list(value))


def _parity_json(value: object) -> str:
    return json.dumps(
        _json_ready(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _json_ready(value: object) -> object:
    if isinstance(value, list | tuple):
        return [_json_ready(item) for item in value]
    if isinstance(value, Mapping):
        return {str(key): _json_ready(item) for key, item in value.items()}
    return value


def publish_batch(
    source: Path,
    *,
    root: Path,
    snapshot_id: str,
    rules_version: str,
    run_id: str,
    result: BatchResult,
) -> Path | None:
    """Publish one immutable result package beside the source, without overwrite."""
    source = _path_inside_root(source, root)
    _, name = result_names(
        source.name,
        snapshot_id=snapshot_id,
        rules_version=rules_version,
        run_id=run_id,
    )
    destination = source.with_name(name + ".targetclass.json")
    if len(destination.name.encode()) > 255:
        raise ValueError("name_too_long")
    artifacts = render_batch(result)
    package = canonical_json_bytes(
        {
            "snapshot_id": snapshot_id,
            "rules_version": rules_version,
            "run_id": run_id,
            "source_name": source.name,
            "artifacts": {
                key: {
                    "sha256": hashlib.sha256(value).hexdigest(),
                    "json": value.decode(),
                }
                for key, value in artifacts.items()
            },
        }
    )
    return destination if _create_new(destination, package, root=root) else None

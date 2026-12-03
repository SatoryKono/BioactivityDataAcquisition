"""Acceptance receipt checks for a pinned IUPHAR profile."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Literal

from iuphar_target_class.acceptance_replay import verify_extended_receipt_bindings
from iuphar_target_class.identifier_roles import (
    ANCHOR_PRIORITY_POLICIES,
    EXTENDED_POLICY_VERSION,
    MATCHING_POLICY_VERSION,
    REVIEWED_CLASS_POLICY_VERSION,
)
from iuphar_target_class.policy import (
    LOCAL_CATALOG_VERSION,
    LOCAL_RULE_CATALOG_VERSION,
    PLAN_VERSION,
)
from iuphar_target_class.reference_annotations import ExactScopeReference
from iuphar_target_class.stage0.io import sha256_bytes
from iuphar_target_class.stage0.v2 import VerifiedStage0V2, verify_stage0_v2

from ._manifest import (
    checked_document,
    header,
    referenced_path,
    require_sha256,
    text,
)
from ._receipt_validation import (
    validate_acceptance_receipt as validate_acceptance_receipt,
)
from .canonical_target_rows import render_canonical_target_rows
from .cohort_contract import CohortExportRequest
from .cohort_projection import _source_rows
from .snapshot_loader import load_reference_bundle, load_snapshot_manifest
from .snapshot_models import (
    CLASSIFICATION_SCHEMA_VERSION,
    EXTENDED_PROFILE_VERSIONS,
    NORMALIZATION_VERSION,
    LoadedIupharProfile,
    LoadedIupharSnapshot,
)
from .snapshot_reviewed_inputs import (
    optional_exact_scope_overlay,
    optional_reference_pins,
)

_ADAPTER_VERSIONS = (
    NORMALIZATION_VERSION,
    LOCAL_CATALOG_VERSION,
    CLASSIFICATION_SCHEMA_VERSION,
    MATCHING_POLICY_VERSION,
)
_VERSION_KEYS = (
    "normalization_version",
    "rules_version",
    "classification_schema_version",
    "matching_policy_version",
)
_ADMITTED_PROFILE_VERSIONS = frozenset(
    {
        (
            NORMALIZATION_VERSION,
            PLAN_VERSION,
            CLASSIFICATION_SCHEMA_VERSION,
            MATCHING_POLICY_VERSION,
        ),
        (
            NORMALIZATION_VERSION,
            LOCAL_CATALOG_VERSION,
            CLASSIFICATION_SCHEMA_VERSION,
            MATCHING_POLICY_VERSION,
        ),
        *(
            (
                NORMALIZATION_VERSION,
                LOCAL_CATALOG_VERSION,
                CLASSIFICATION_SCHEMA_VERSION,
                policy,
            )
            for policy in ANCHOR_PRIORITY_POLICIES
        ),
        (
            NORMALIZATION_VERSION,
            LOCAL_RULE_CATALOG_VERSION,
            "3.2.0",
            MATCHING_POLICY_VERSION,
        ),
    }
)


def verify_stage0_canonical_conversion(
    path: Path, manifest_sha256: str, selected_sources: tuple[str, ...]
) -> None:
    """Re-execute each frozen conversion from its copied normalized source."""
    frozen = verify_stage0_v2(path, manifest_sha256, selected_sources)
    copies = frozen.document.get("copies")
    if not isinstance(copies, list):
        raise ValueError("Stage-0 conversion copies are missing")
    for copy in copies:
        if isinstance(copy, dict) and copy.get("role") == "cohort":
            _verify_conversion_copy(path, copy, frozen)


def _verify_conversion_copy(
    path: Path, copy: Mapping[str, object], frozen: VerifiedStage0V2
) -> None:
    name = copy.get("source_path")
    ledger_name = copy.get("conversion_ledger_source")
    if not isinstance(name, str) or not isinstance(ledger_name, str):
        raise ValueError("Stage-0 conversion identities are missing")
    ledger = json.loads(frozen.evidence_payloads[ledger_name])
    if not isinstance(ledger, dict) or not isinstance(ledger.get("raw_source"), dict):
        raise ValueError("Stage-0 conversion source is missing")
    raw_hash, raw_matches = _conversion_raw_matches(ledger["raw_source"], frozen)
    request = _conversion_request(path, copy, ledger, raw_hash)
    canonical, row_ids, records = render_canonical_target_rows(
        _source_rows(raw_matches[0], request.source_format), request=request
    )
    metadata = ledger.get("canonical")
    if (
        canonical != frozen.cohort_payloads[name]
        or records != ledger.get("records")
        or not isinstance(metadata, dict)
        or metadata.get("row_ids") != list(row_ids)
    ):
        raise ValueError("Stage-0 canonical conversion differs from its raw source")


def _conversion_raw_matches(
    raw_source: Mapping[str, object], frozen: VerifiedStage0V2
) -> tuple[str, list[bytes]]:
    raw_hash = raw_source.get("sha256")
    raw_matches = [
        raw
        for raw in frozen.evidence_payloads.values()
        if sha256_bytes(raw) == raw_hash
    ]
    if not isinstance(raw_hash, str) or not raw_matches:
        raise ValueError("Stage-0 conversion raw source is missing")
    return raw_hash, raw_matches


def _conversion_request(
    path: Path, copy: Mapping[str, object], ledger: Mapping[str, object], raw_hash: str
) -> CohortExportRequest:
    source_format, contract, format_version = _conversion_formats(copy, ledger)
    mapping_reference = ledger.get("technical_mapping_reference")
    environment = ledger.get("environment")
    direct_column = ledger.get("direct_iuphar_id_column")
    schema_version = ledger.get("source_schema_version")
    if (
        not isinstance(mapping_reference, str)
        or not isinstance(environment, str)
        or not isinstance(schema_version, str)
        or ledger.get("target_kind") != "protein"
        or (direct_column is not None and not isinstance(direct_column, str))
    ):
        raise ValueError("invalid Stage-0 conversion configuration")
    return CohortExportRequest(
        source_path=path,
        source_sha256=raw_hash,
        source_format=source_format,
        source_schema_version=schema_version,
        approval_reference=mapping_reference,
        environment=environment,
        direct_iuphar_id_column=direct_column,
        input_contract_version=contract,
        canonical_format_version=format_version,
    )


def _conversion_formats(
    copy: Mapping[str, object], ledger: Mapping[str, object]
) -> tuple[
    Literal["chembl_target_silver_csv_v1", "chembl_target_silver_arrow_ipc_v1"],
    Literal["chembl_target_kernel_v1", "chembl_target_kernel_extended_v1"],
    Literal["bioetl_target_kernel_csv_v1", "bioetl_target_kernel_csv_v2"],
]:
    source_format: Literal[
        "chembl_target_silver_csv_v1", "chembl_target_silver_arrow_ipc_v1"
    ]
    if ledger.get("source_format") == "chembl_target_silver_csv_v1":
        source_format = "chembl_target_silver_csv_v1"
    elif ledger.get("source_format") == "chembl_target_silver_arrow_ipc_v1":
        source_format = "chembl_target_silver_arrow_ipc_v1"
    else:
        raise ValueError("unsupported Stage-0 conversion source format")
    contract: Literal["chembl_target_kernel_v1", "chembl_target_kernel_extended_v1"]
    if ledger.get("input_contract_version") == "chembl_target_kernel_extended_v1":
        contract = "chembl_target_kernel_extended_v1"
    elif (
        ledger.get("input_contract_version", "chembl_target_kernel_v1")
        == "chembl_target_kernel_v1"
    ):
        contract = "chembl_target_kernel_v1"
    else:
        raise ValueError("unsupported Stage-0 conversion input contract")
    format_version: Literal[
        "bioetl_target_kernel_csv_v1", "bioetl_target_kernel_csv_v2"
    ]
    if copy.get("format_version") == "bioetl_target_kernel_csv_v2":
        format_version = "bioetl_target_kernel_csv_v2"
    elif copy.get("format_version") == "bioetl_target_kernel_csv_v1":
        format_version = "bioetl_target_kernel_csv_v1"
    else:
        raise ValueError("unsupported Stage-0 canonical format")
    return source_format, contract, format_version


def _load_acceptance(
    document: Mapping[str, object],
    root: Path,
    snapshot: LoadedIupharSnapshot,
    required: bool,
    reference_pins: Mapping[str, str],
) -> tuple[str, str, tuple[str, str, str, str], Mapping[str, object]] | None:
    reference = document.get("acceptance")
    if reference is None:
        if required:
            raise ValueError("enrich requires executed IUPHAR reference acceptance")
        return None
    path, digest = referenced_path(root, reference)
    receipt = checked_document(path, digest)
    if required and receipt.get("schema_version") != 2:
        raise ValueError("new enrich requires bounded reference acceptance schema 2")
    validate_acceptance_receipt(
        receipt,
        snapshot_manifest_sha256=snapshot.snapshot_manifest_sha256,
        reference_pins=reference_pins,
    )
    versions = (
        text(receipt, "normalization_version"),
        text(receipt, "rules_version"),
        text(receipt, "classification_schema_version"),
        text(receipt, "matching_policy_version"),
    )
    return digest, path.as_uri(), versions, receipt


def _require_reviewed_inputs(
    snapshot: LoadedIupharSnapshot,
    matching_policy: str,
    *,
    require_acceptance: bool,
) -> None:
    has_reviewed_inputs = "reviewed_inputs" in snapshot.manifest
    if has_reviewed_inputs and matching_policy not in {
        REVIEWED_CLASS_POLICY_VERSION,
        EXTENDED_POLICY_VERSION,
    }:
        raise ValueError("reviewed inputs require the reviewed matching policy")
    if (
        require_acceptance
        and matching_policy == REVIEWED_CLASS_POLICY_VERSION
        and not has_reviewed_inputs
    ):
        raise ValueError("reviewed enrich requires pinned reviewed inputs")


def _validate_profile_fields(document: Mapping[str, object], is_extended: bool) -> None:
    if "reference_catalog" in document:
        raise ValueError("reference bundle is unsupported in legacy catalog fields")
    if is_extended and (
        set(document) - {"reference_receipt"}
        != {
            "artifact",
            "schema_version",
            "snapshot",
            "acceptance",
            "reference_bundle",
            *_VERSION_KEYS,
        }
    ):
        raise ValueError("invalid extended profile fields")


def _validate_profile_snapshot(
    snapshot: LoadedIupharSnapshot, is_extended: bool, require_acceptance: bool
) -> None:
    if is_extended and snapshot.manifest.get("schema_version") != 2:
        raise ValueError("extended profiles require source-verified snapshot schema 2")
    if require_acceptance and snapshot.manifest.get("schema_version") != 2:
        raise ValueError("new enrich requires source-verified snapshot schema 2")
    if require_acceptance and not (
        snapshot.completeness.complete and snapshot.completeness.publishable
    ):
        raise ValueError("enrich requires a complete, publishable IUPHAR snapshot")


def _validate_profile_acceptance(
    document: Mapping[str, object],
    root: Path,
    snapshot: LoadedIupharSnapshot,
    versions: tuple[str, ...],
    loaded: tuple[str, str, tuple[str, str, str, str], Mapping[str, object]] | None,
    reference: ExactScopeReference | None,
    *,
    require_acceptance: bool,
    is_extended: bool,
) -> tuple[str | None, str | None]:
    if loaded is None:
        if require_acceptance and document.get("extended_reference") is not None:
            raise ValueError("exact-scope overlay requires acceptance")
        return None, None
    acceptance_hash, acceptance_uri, receipt_versions, receipt = loaded
    if receipt_versions != versions:
        raise ValueError("acceptance versions differ from the selected IUPHAR profile")
    if require_acceptance:
        _validate_required_acceptance_overlay(document, receipt)
        if is_extended:
            _verify_extended_profile_acceptance(
                document, root, snapshot, receipt, reference
            )
    return acceptance_hash, acceptance_uri


def _validate_required_acceptance_overlay(
    document: Mapping[str, object], receipt: Mapping[str, object]
) -> None:
    if document.get("extended_reference") is not None:
        raise ValueError(
            "exact-scope overlay has no source-verified production acceptance contract"
        )
    if receipt.get("extended_reference_sha256") is not None:
        raise ValueError("accepted exact-scope overlay is missing from profile")


def _verify_extended_profile_acceptance(
    document: Mapping[str, object],
    root: Path,
    snapshot: LoadedIupharSnapshot,
    receipt: Mapping[str, object],
    reference: ExactScopeReference | None,
) -> None:
    if reference is None:
        raise ValueError("extended acceptance requires a reference bundle")
    reference_path, reference_hash = referenced_path(
        root, document.get("reference_bundle")
    )
    verify_extended_receipt_bindings(
        document,
        receipt,
        snapshot=snapshot.snapshot,
        snapshot_sha256=snapshot.snapshot_manifest_sha256,
        retrieved_at=snapshot.retrieved_at,
        species_taxon_ids=snapshot.species_taxon_ids,
        reference=reference,
        reference_path=reference_path,
        reference_digest=reference_hash,
        verify_conversion=verify_stage0_canonical_conversion,
    )


def load_profile(
    path: Path, expected_sha256: str, *, require_acceptance: bool = True
) -> LoadedIupharProfile:
    """Resolve the noncircular profile→snapshot+acceptance dependency graph."""
    path = path.resolve()
    document = checked_document(path, expected_sha256)
    header(document, "bioetl_iuphar_profile", versions=(1, 2, 3))
    is_extended = document["schema_version"] == 3
    _validate_profile_fields(document, is_extended)
    snapshot_path, snapshot_hash = referenced_path(
        path.parent, document.get("snapshot")
    )
    snapshot = load_snapshot_manifest(snapshot_path, snapshot_hash)
    _validate_profile_snapshot(snapshot, is_extended, require_acceptance)
    versions = tuple(text(document, key) for key in _VERSION_KEYS)
    if is_extended != (versions == EXTENDED_PROFILE_VERSIONS):
        raise ValueError("IUPHAR profile versions differ from the executing adapter")
    pins, uris = optional_reference_pins(document, path.parent)
    reference = None
    if is_extended:
        reference_path, reference_hash = referenced_path(
            path.parent, document.get("reference_bundle")
        )
        reference = load_reference_bundle(
            reference_path, reference_hash, snapshot=snapshot
        )
        snapshot = replace(
            snapshot,
            snapshot=replace(snapshot.snapshot, reference_catalog=reference.catalog),
        )
    loaded_acceptance = _load_acceptance(
        document, path.parent, snapshot, require_acceptance, pins
    )
    _require_reviewed_inputs(
        snapshot, versions[-1], require_acceptance=require_acceptance
    )
    if (
        versions[-1] in ANCHOR_PRIORITY_POLICIES
        and snapshot.manifest.get("schema_version") != 2
    ):
        raise ValueError(
            "HGNC anchor priority requires source-verified snapshot schema 2"
        )
    if versions not in _ADMITTED_PROFILE_VERSIONS and not is_extended:
        raise ValueError("IUPHAR profile versions differ from the executing adapter")
    acceptance_hash, acceptance_uri = _validate_profile_acceptance(
        document,
        path.parent,
        snapshot,
        versions,
        loaded_acceptance,
        reference,
        require_acceptance=require_acceptance,
        is_extended=is_extended,
    )
    return LoadedIupharProfile(
        snapshot,
        require_sha256(expected_sha256),
        path.as_uri(),
        acceptance_hash,
        versions[0],
        versions[1],
        versions[2],
        versions[3],
        reference_pins=pins,
        reference_uris=uris,
        acceptance_uri=acceptance_uri,
        extended_reference=reference
        if is_extended
        else optional_exact_scope_overlay(
            document,
            root=path.parent,
            snapshot_id=snapshot.snapshot.snapshot_id,
        ),
    )

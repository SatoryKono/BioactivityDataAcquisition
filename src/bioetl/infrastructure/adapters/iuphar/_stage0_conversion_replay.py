"""Replay frozen Stage-0 conversions against their original source bytes."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from iuphar_target_class.stage0.io import sha256_bytes
from iuphar_target_class.stage0.v2 import VerifiedStage0V2, verify_stage0_v2

from .canonical_target_rows import render_canonical_target_rows
from .cohort_contract import CohortExportRequest
from .cohort_projection import _source_rows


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

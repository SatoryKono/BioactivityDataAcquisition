"""Verify pinned qualification evidence and its frozen Stage-0 conversion."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from bioetl.infrastructure.adapters.iuphar import decode_json
from bioetl.infrastructure.adapters.iuphar.canonical_target_rows import (
    render_canonical_target_rows,
)
from bioetl.infrastructure.adapters.iuphar.cohort_contract import (
    ARROW_SOURCE_FORMAT,
    CANONICAL_FORMAT_V2,
    CSV_SOURCE_FORMAT,
    KERNEL_EXTENDED_V1,
    NORMALIZED_TARGET_SCHEMA,
    CohortExportRequest,
)
from bioetl.infrastructure.adapters.iuphar.cohort_projection import _source_rows
from bioetl.infrastructure.storage.target_migration_dependencies import _local_path
from bioetl.infrastructure.storage.target_qualification_models import (
    CandidateQualificationInput,
)
from iuphar_target_class.stage0.v2 import verify_stage0_v2


def _read_pinned(path: Path, digest: str) -> bytes:
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("candidate qualification dependency digest mismatch")
    return raw


def _object_document(payload: bytes) -> dict[str, object]:
    """Read an object using the adapter's duplicate-key-rejecting decoder."""
    document = decode_json(payload)
    if not isinstance(document, dict):
        raise ValueError("expected a JSON object")
    return document


def _stage0_source_format(
    ledger: dict[str, object],
) -> Literal["chembl_target_silver_csv_v1", "chembl_target_silver_arrow_ipc_v1"]:
    if ledger.get("source_format") == CSV_SOURCE_FORMAT:
        return "chembl_target_silver_csv_v1"
    if ledger.get("source_format") == ARROW_SOURCE_FORMAT:
        return "chembl_target_silver_arrow_ipc_v1"
    raise ValueError("unsupported qualification conversion contract")


def _stage0_raw_source(
    ledger: dict[str, object], evidence_payloads: Mapping[str, bytes]
) -> tuple[object, bytes | None]:
    """Locate the evidence payload identified by the conversion ledger."""
    raw_record = ledger.get("raw_source")
    if not isinstance(raw_record, dict):
        raise ValueError("qualification conversion lacks raw source")
    raw_digest = raw_record.get("sha256")
    raw_source = next(
        (
            data
            for data in evidence_payloads.values()
            if hashlib.sha256(data).hexdigest() == raw_digest
        ),
        None,
    )
    return raw_digest, raw_source


def _verify_stage0_conversion(
    manifest: Path,
    ledger: dict[str, object],
    evidence_payloads: Mapping[str, bytes],
    cohort_bytes: bytes,
) -> None:
    """Reproduce the frozen cohort from its pinned raw conversion evidence."""
    raw_digest, raw_source = _stage0_raw_source(ledger, evidence_payloads)
    source_format = _stage0_source_format(ledger)
    mapping_reference = ledger.get("technical_mapping_reference")
    environment = ledger.get("environment")
    if (
        raw_source is None
        or not isinstance(raw_digest, str)
        or not isinstance(mapping_reference, str)
        or not isinstance(environment, str)
        or ledger.get("input_contract_version") != KERNEL_EXTENDED_V1
        or ledger.get("direct_iuphar_id_column") is not None
        or ledger.get("target_kind") != "protein"
        or ledger.get("biological_accuracy_accepted") is not False
        or ledger.get("eligibility_approval_granted") is not False
        or ledger.get("final_profile_identity") is not None
    ):
        raise ValueError("unsupported qualification conversion contract")
    export = CohortExportRequest(
        source_path=manifest,
        source_sha256=raw_digest,
        source_format=source_format,
        source_schema_version=NORMALIZED_TARGET_SCHEMA,
        approval_reference=mapping_reference,
        environment=environment,
        input_contract_version=KERNEL_EXTENDED_V1,
        canonical_format_version=CANONICAL_FORMAT_V2,
    )
    reproduced, _, records = render_canonical_target_rows(
        _source_rows(raw_source, source_format), request=export
    )
    if reproduced != cohort_bytes or records != ledger.get("records"):
        raise ValueError("qualification conversion differs from frozen raw source")


def _stage0_dependencies(
    root: Path, request: CandidateQualificationInput, cohort_bytes: bytes
) -> dict[str, str]:
    """Verify and retain the entire frozen Stage-0 occurrence and conversion."""
    manifest = _local_path(root, str(request.stage0_manifest), base=root)
    document = _object_document(_read_pinned(manifest, request.stage0_manifest_sha256))
    dependencies = {
        manifest.relative_to(root).as_posix(): request.stage0_manifest_sha256
    }
    artifacts, copies = document.get("artifact_sha256"), document.get("copies")
    if not isinstance(artifacts, dict) or not isinstance(copies, list):
        raise ValueError("invalid qualification Stage-0 occurrence")
    references = list(artifacts.items())
    for item in copies:
        if not isinstance(item, dict):
            raise ValueError("invalid qualification Stage-0 copy")
        references.append((item.get("copy_path"), item.get("sha256")))
    for name, digest in references:
        if (
            not isinstance(name, str)
            or Path(name).is_absolute()
            or not isinstance(digest, str)
        ):
            raise ValueError("invalid qualification Stage-0 reference")
        path = _local_path(root, name, base=manifest.parent)
        _read_pinned(path, digest)
        relative = path.relative_to(root).as_posix()
        if relative in dependencies and dependencies[relative] != digest:
            raise ValueError("qualification Stage-0 dependency overlaps")
        dependencies[relative] = digest
    stage = verify_stage0_v2(
        manifest, request.stage0_manifest_sha256, (request.stage0_cohort_source,)
    )
    if stage.cohort_payloads[request.stage0_cohort_source] != cohort_bytes:
        raise ValueError("qualification cohort differs from frozen Stage-0 cohort")
    entry = next(
        item
        for item in copies
        if item.get("source_path") == request.stage0_cohort_source
    )
    ledger = _object_document(
        stage.evidence_payloads[entry["conversion_ledger_source"]]
    )
    _verify_stage0_conversion(manifest, ledger, stage.evidence_payloads, cohort_bytes)
    return dependencies

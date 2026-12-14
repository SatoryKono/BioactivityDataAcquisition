"""Replay a saved, pinned EX-007 qualification without granting admission."""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path

import meteorjson as orjson

from bioetl.infrastructure.adapters.iuphar import (
    load_isolated_extended_qualification,
)
from bioetl.infrastructure.adapters.iuphar.canonical_target_rows import (
    render_canonical_target_rows,
)
from bioetl.infrastructure.adapters.iuphar.cohort_contract import (
    CANONICAL_FORMAT_V2,
    KERNEL_EXTENDED_V1,
    NORMALIZED_TARGET_SCHEMA,
    CohortExportRequest,
    columns_for_input_contract,
)
from bioetl.infrastructure.config.target_classification_profile import (
    target_classification_fields_for_version,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    _local_path,
    collect_target_candidate_dependencies,
)
from bioetl.infrastructure.storage.target_qualification_evidence import (
    _object_document,
    _read_pinned,
    _stage0_dependencies,
)
from bioetl.infrastructure.storage.target_qualification_models import (
    CandidateQualificationInput as CandidateQualificationInput,
)
from bioetl.infrastructure.storage.target_qualification_models import (
    CandidateQualificationRecord as CandidateQualificationRecord,
)
from bioetl.infrastructure.storage.target_qualification_models import (
    QualificationLimits as QualificationLimits,
)
from bioetl.infrastructure.storage.target_qualification_models import (
    QualificationProvenance as QualificationProvenance,
)
from iuphar_target_class.candidate_projection_validation import (
    validate_saved_candidate_projections,
)
from iuphar_target_class.identity_channels import strip_classifier_owned_fields
from iuphar_target_class.models import RunProvenance
from iuphar_target_class.pipeline_io import (
    read_bioetl_target_kernel_csv_v2,
    render_isolated_candidate_qualification,
)
from iuphar_target_class.reference_catalog import Limits


def add_candidate_qualification(
    workspace: Path,
    dependencies: dict[str, str],
    request: CandidateQualificationInput | None,
) -> CandidateQualificationRecord | None:
    """Verify an optional qualification and add its pinned dependencies."""
    if request is None:
        return None
    qualification, candidate_dependencies = verify_candidate_qualification(
        workspace, request
    )
    for name, digest in candidate_dependencies.items():
        if name in dependencies and dependencies[name] != digest:
            raise ValueError("target dependency changed during collection")
        dependencies[name] = digest
    return qualification


def verify_qualification_frozen_binding(
    workspace: Path, silver: Path, request: CandidateQualificationInput
) -> None:
    """Bind physical Silver to the pinned migration input occurrence, not just row IDs."""
    from deltalake import DeltaTable

    from bioetl.infrastructure.storage.target_candidate_output import (
        _assert_local_files,
    )
    from bioetl.infrastructure.storage.target_classification_migration_bundle import (
        _tree_hashes,
    )
    from bioetl.infrastructure.storage.target_migration_row_ops import by_id, read_delta

    root = workspace.resolve(strict=True)
    manifest = _local_path(root, str(request.frozen_inputs), base=root)
    document = _object_document(_read_pinned(manifest, request.frozen_inputs_sha256))
    if (document.get("artifact"), document.get("schema_version")) != (
        "bioetl_target_candidate_inputs",
        1,
    ):
        raise ValueError("unsupported target input freeze")
    table = DeltaTable(str(silver))
    _assert_local_files(table, silver)
    facts = {
        "uri": silver.resolve().as_uri(),
        "version": table.version(),
        "table_id": table.metadata().id,
        "files": _tree_hashes(silver),
    }
    inputs, cohorts = document.get("inputs"), document.get("cohorts")
    if not isinstance(inputs, dict) or inputs.get("silver") != facts:
        raise ValueError("physical Silver differs from frozen migration inputs")
    keys = [list(key) for key in sorted(by_id(read_delta(silver)))]
    if not isinstance(cohorts, dict) or cohorts.get("silver") != keys:
        raise ValueError("physical Silver cohort differs from frozen migration inputs")


def _silver_business_rows(silver: Path) -> dict[str, dict[str, object]]:
    """Read all physical rows and reject ambiguous Silver identities."""
    from bioetl.infrastructure.storage.target_migration_row_ops import (
        business_fields,
        read_delta,
    )

    physical = read_delta(silver)
    identities = [row.get("target_id") for row in physical]
    if not identities or any(
        not isinstance(value, str) or not value for value in identities
    ):
        raise ValueError("Silver target_id must be nonempty")
    if len(set(identities)) != len(identities):
        raise ValueError("duplicate physical Silver target_id")
    classifier_fields = frozenset(target_classification_fields_for_version("3.3.0"))
    return {
        str(row["target_id"]): {
            key: value
            for key, value in strip_classifier_owned_fields(
                business_fields(row)
            ).items()
            if key not in classifier_fields
        }
        for row in physical
    }


def _declared_source_metadata(row: dict[str, str]) -> tuple[str, int]:
    """Read producer declarations, without treating them as source attestation."""
    try:
        channels = orjson.loads(row["identity_channels"])
        if not isinstance(channels, list) or not channels:
            raise ValueError("missing identity channels")
        metadata = {(item["source_hash"], item["source_record"]) for item in channels}
        if len(metadata) != 1:
            raise ValueError("inconsistent identity channel metadata")
        source_hash, source_record = metadata.pop()
        if (
            not isinstance(source_hash, str)
            or re.fullmatch(r"[0-9a-f]{64}", source_hash) is None
        ):
            raise ValueError("invalid source hash")
        if (
            not isinstance(source_record, str)
            or re.fullmatch(r"[1-9]\d*", source_record, flags=re.ASCII) is None
        ):
            raise ValueError("invalid source record")
        return source_hash, int(source_record)
    except (ValueError, TypeError, KeyError) as exc:
        raise ValueError("ambiguous qualification producer metadata") from exc


def _ordered_qualification_rows(
    cohort_rows: list[dict[str, str]], indexed: dict[str, dict[str, object]]
) -> tuple[list[dict[str, object]], str]:
    """Resolve the declared order only when it covers the complete Silver table."""
    ordered: dict[int, dict[str, object]] = {}
    hashes: set[str] = set()
    for row in cohort_rows:
        identity = row.get("input_row_id", "")
        if not identity.startswith("chembl.target:") or identity[14:] not in indexed:
            raise ValueError("qualification cohort differs from physical Silver")
        source_hash, number = _declared_source_metadata(row)
        if number in ordered:
            raise ValueError("duplicate qualification source record")
        ordered[number] = indexed[identity[14:]]
        hashes.add(source_hash)
    if (
        len(ordered) != len(indexed)
        or set(ordered) != set(range(1, len(indexed) + 1))
        or len(hashes) != 1
    ):
        raise ValueError("qualification cohort is not the complete physical Silver")
    return [ordered[index] for index in range(1, len(ordered) + 1)], next(iter(hashes))


def verify_qualification_silver_binding(
    workspace: Path,
    silver: Path,
    request: CandidateQualificationInput,
    *,
    replay_version: str | None = None,
) -> None:
    """Reproduce a full extended cohort from physical Silver, without provenance claims.

    Channel source hashes and record numbers are producer declarations used only
    for byte reproduction; they do not authenticate an external source file.
    Only the default direct-identity mapping and complete table are supported.
    """
    root = workspace.resolve(strict=True)
    cohort = _local_path(root, str(request.cohort), base=root)
    raw = _read_pinned(cohort, request.cohort_sha256)
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8"), newline=""))
    expected_columns = tuple(
        dict.fromkeys(
            (
                *columns_for_input_contract(KERNEL_EXTENDED_V1),
                "ensembl_gene_id",
                "entrez_gene_id",
            )
        )
    )
    if (
        tuple(reader.fieldnames or ()) != expected_columns
        or request.target_kind != "protein"
    ):
        raise ValueError("unsupported qualification cohort contract")
    cohort_rows = list(reader)
    ordered, source_hash = _ordered_qualification_rows(
        cohort_rows, _silver_business_rows(silver)
    )
    export = CohortExportRequest(
        source_path=Path("declared-source"),
        source_sha256=source_hash,
        source_format="chembl_target_silver_arrow_ipc_v1",
        source_schema_version=NORMALIZED_TARGET_SCHEMA,
        approval_reference="reproduction-only",
        environment="reproduction-only",
        input_contract_version=KERNEL_EXTENDED_V1,
        canonical_format_version=CANONICAL_FORMAT_V2,
    )
    canonical, _, _ = render_canonical_target_rows(
        ordered, request=export, replay_version=replay_version
    )
    if canonical != raw:
        raise ValueError("qualification canonical cohort differs from physical Silver")


def _replay_candidate_qualification(
    root: Path,
    request: CandidateQualificationInput,
    profile: Path,
    raw_profile: Path | None,
    cohort: Path,
    cohort_bytes: bytes,
    output_bytes: bytes,
) -> str:
    """Validate saved projections and independently replay the pinned output."""
    candidate = load_isolated_extended_qualification(
        profile,
        request.profile_sha256,
        usage="isolated_qualification",
        limits=request.limits,
        raw_profile=raw_profile,
        raw_profile_sha256=request.raw_profile_sha256,
    )
    rows = read_bioetl_target_kernel_csv_v2(
        cohort_bytes,
        source_path=cohort.relative_to(root).as_posix(),
        target_kind=request.target_kind,
    )
    validate_saved_candidate_projections(
        output_bytes,
        rows,
        snapshot=candidate.snapshot,
        provenance=request.provenance,
        run_id=request.run_id,
    )
    expected = render_isolated_candidate_qualification(
        rows,
        snapshot=candidate.snapshot,
        source_snapshot=candidate.candidate.snapshot_bytes,
        provenance=request.provenance,
        run_id=request.run_id,
        raw_source_snapshot=candidate.raw_snapshot_bytes,
    )
    if output_bytes != expected:
        raise ValueError(
            "saved candidate qualification differs from independent replay"
        )
    return candidate.candidate.snapshot_sha256


def verify_candidate_qualification(
    workspace: Path, request: CandidateQualificationInput
) -> tuple[CandidateQualificationRecord, dict[str, str]]:
    """Replay the output from a separately pinned cohort and verified candidate.

    The expected IDs and scopes come from the cohort and matcher, not from the
    saved output. External pins establish integrity, not curator acceptance.
    """
    root = workspace.resolve(strict=True)
    profile = _local_path(root, str(request.profile), base=root)
    cohort = _local_path(root, str(request.cohort), base=root)
    output = _local_path(root, str(request.output), base=root)
    raw_profile = (
        _local_path(root, str(request.raw_profile), base=root)
        if request.raw_profile is not None
        else None
    )
    dependencies = collect_target_candidate_dependencies(
        workspace=root,
        profile=profile,
        profile_sha256=request.profile_sha256,
        raw_profile=raw_profile,
        raw_profile_sha256=request.raw_profile_sha256,
    )
    cohort_bytes = _read_pinned(cohort, request.cohort_sha256)
    output_bytes = _read_pinned(output, request.output_sha256)
    frozen_inputs = _local_path(root, str(request.frozen_inputs), base=root)
    _read_pinned(frozen_inputs, request.frozen_inputs_sha256)
    stage_dependencies = _stage0_dependencies(root, request, cohort_bytes)
    stage_dependencies[frozen_inputs.relative_to(root).as_posix()] = (
        request.frozen_inputs_sha256
    )
    for name, digest in stage_dependencies.items():
        if name in dependencies and dependencies[name] != digest:
            raise ValueError("candidate qualification dependencies overlap")
        dependencies[name] = digest
    for path, digest in (
        (cohort, request.cohort_sha256),
        (output, request.output_sha256),
    ):
        relative = path.relative_to(root).as_posix()
        if relative in dependencies and dependencies[relative] != digest:
            raise ValueError("candidate qualification dependencies overlap")
        dependencies[relative] = digest
    snapshot_sha256 = _replay_candidate_qualification(
        root, request, profile, raw_profile, cohort, cohort_bytes, output_bytes
    )
    provenance = request.provenance
    record: CandidateQualificationRecord = {
        "profile": profile.relative_to(root).as_posix(),
        "profile_sha256": request.profile_sha256,
        "cohort": cohort.relative_to(root).as_posix(),
        "cohort_sha256": request.cohort_sha256,
        "output": output.relative_to(root).as_posix(),
        "output_sha256": request.output_sha256,
        "limits": {
            "max_records": request.limits.max_records,
            "max_candidates": request.limits.max_candidates,
        },
        "provenance": {
            "snapshot_id": provenance.snapshot_id,
            "normalization_version": provenance.normalization_version,
            "rules_version": provenance.rules_version,
            "schema_version": provenance.schema_version,
            "retrieved_at": provenance.retrieved_at,
            "run_started_at": provenance.run_started_at,
            "matching_policy_version": provenance.matching_policy_version,
        },
        "run_id": request.run_id,
        "target_kind": request.target_kind,
        "snapshot_sha256": snapshot_sha256,
        "frozen_inputs": frozen_inputs.relative_to(root).as_posix(),
        "frozen_inputs_sha256": request.frozen_inputs_sha256,
        "stage0_manifest": _local_path(root, str(request.stage0_manifest), base=root)
        .relative_to(root)
        .as_posix(),
        "stage0_manifest_sha256": request.stage0_manifest_sha256,
        "stage0_cohort_source": request.stage0_cohort_source,
    }
    if raw_profile is not None and request.raw_profile_sha256 is not None:
        record["raw_profile"] = raw_profile.relative_to(root).as_posix()
        record["raw_profile_sha256"] = request.raw_profile_sha256
    return record, dict(sorted(dependencies.items()))


def qualification_from_record(
    record: CandidateQualificationRecord,
) -> CandidateQualificationInput:
    """Reconstruct the pinned replay request from a persisted journal."""
    binding_fields = (
        "frozen_inputs",
        "frozen_inputs_sha256",
        "stage0_manifest",
        "stage0_manifest_sha256",
        "stage0_cohort_source",
    )
    missing = [field for field in binding_fields if field not in record]
    if missing:
        raise ValueError(
            "candidate qualification journal lacks frozen binding fields "
            f"({', '.join(missing)}); prepare a new bound qualification"
        )
    return CandidateQualificationInput(
        profile=Path(record["profile"]),
        profile_sha256=record["profile_sha256"],
        cohort=Path(record["cohort"]),
        cohort_sha256=record["cohort_sha256"],
        output=Path(record["output"]),
        output_sha256=record["output_sha256"],
        limits=Limits(**record["limits"]),
        provenance=RunProvenance(**record["provenance"]),
        run_id=record["run_id"],
        target_kind=record["target_kind"],
        frozen_inputs=Path(record["frozen_inputs"]),
        frozen_inputs_sha256=record["frozen_inputs_sha256"],
        stage0_manifest=Path(record["stage0_manifest"]),
        stage0_manifest_sha256=record["stage0_manifest_sha256"],
        stage0_cohort_source=record["stage0_cohort_source"],
        raw_profile=Path(record["raw_profile"]) if "raw_profile" in record else None,
        raw_profile_sha256=record.get("raw_profile_sha256"),
    )

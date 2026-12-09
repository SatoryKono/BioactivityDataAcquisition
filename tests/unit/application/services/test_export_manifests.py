# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# pyright: reportUndefinedVariable=false
# pyright: reportPossiblyUnboundVariable=false
# pyright: reportTypedDictNotRequiredAccess=false
# pyright: reportOptionalSubscript=false
# pyright: reportOptionalOperand=false
# pyright: reportOptionalCall=false
# pyright: reportOptionalIterable=false
# pyright: reportIncompatibleMethodOverride=false
# pyright: reportIncompatibleVariableOverride=false
# pyright: reportUninitializedInstanceVariable=false
# pyright: reportReturnType=false
# pyright: reportInvalidCast=false
# pyright: reportAssignmentType=false
# pyright: reportImplicitAbstractClass=false
# pyright: reportFunctionMemberAccess=false
# pyright: reportConstantRedefinition=false
# pyright: reportInvalidTypeForm=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""Tests for dataset snapshot export sidecar manifests."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pyarrow as pa
import pytest

from bioetl.application.services.export_lineage.export_manifests import (
    build_export_checksum_manifest,
    build_export_sidecar_payloads,
    write_export_sidecar_manifests,
)
from bioetl.application.services.export_lineage.export_models import (
    SnapshotProvenance,
    extract_snapshot_provenance,
)
from bioetl.domain.ports import ExportFileFingerprint


pytestmark = pytest.mark.unit


class _FixedClock:
    def now(self) -> datetime:
        return datetime(2026, 5, 1, 2, 3, 4, 987654, tzinfo=UTC)


def _fingerprint(
    path: str = "exports/silver_chembl_activity.csv",
) -> ExportFileFingerprint:
    return ExportFileFingerprint(
        path=Path(path),
        size_bytes=11,
        sha256="a" * 64,
    )


def test_build_export_sidecar_payloads_is_deterministic_for_stable_inputs() -> None:
    first = build_export_sidecar_payloads(
        table_name="chembl.activity",
        layer="silver",
        export_format="csv",
        row_count=2,
        columns=("activity_id", "molecule_id"),
        data_fingerprint=_fingerprint(),
        timestamp_opts=("2026-04-28T00:00:00Z", False, None),
        run_ids=("run-1",),
        code_revision="abc123",
    )
    second = build_export_sidecar_payloads(
        table_name="chembl.activity",
        layer="silver",
        export_format="csv",
        row_count=2,
        columns=("activity_id", "molecule_id"),
        data_fingerprint=_fingerprint(),
        timestamp_opts=("2026-04-28T00:00:00Z", False, None),
        run_ids=("run-1",),
        code_revision="abc123",
    )

    assert first == second
    assert first.provenance_manifest["dataset_bundle_id"] == first.dataset_bundle_id
    assert first.licensing_manifest["dataset_bundle_id"] == first.dataset_bundle_id
    assert first.provenance_manifest["run_ids"] == ["run-1"]
    assert first.provenance_manifest["table_version"] is None
    assert first.provenance_manifest["table_version_status"] == (
        "unversioned_legacy_reader"
    )
    assert first.provenance_manifest["target_class_profile_sha256"] is None
    assert first.provenance_manifest["target_class_profile_sha256_status"] == (
        "not_collected"
    )
    assert first.licensing_manifest["code_license"] == {
        "license_name": "MIT",
        "license_url": "https://opensource.org/license/mit",
        "scope": "BioETL source code only",
    }


def test_build_export_sidecar_payloads_includes_composite_provider_licenses() -> None:
    sidecars = build_export_sidecar_payloads(
        table_name="composite.publication",
        layer="gold",
        export_format="csv",
        row_count=3,
        columns=("publication_id", "title"),
        data_fingerprint=_fingerprint("exports/gold_composite_publication.csv"),
        timestamp_opts=("2026-04-28T00:00:00Z", False, None),
    )

    providers = [
        entry["provider"]
        for entry in sidecars.licensing_manifest["data_licenses"]
        if isinstance(entry, dict)
    ]

    assert providers == ["chembl", "openalex", "pubmed", "semanticscholar"]
    assert "must not be treated as MIT-licensed data" in str(
        sidecars.licensing_manifest["mixed_license_behavior"]
    )


def test_build_export_sidecar_payloads_records_governed_export_metadata() -> None:
    sidecars = build_export_sidecar_payloads(
        table_name="chembl.activity",
        layer="silver",
        export_format="csv",
        row_count=2,
        columns=("activity_id", "molecule_id"),
        data_fingerprint=_fingerprint(),
        timestamp_opts=("2026-04-28T00:00:00Z", False, None),
        access=(
            "operator@example.test",
            "viewer",
            "filters-sha256",
            "2026-05-01T00:00:00Z",
            "default",
            "export-audit:abc123",
        ),
        redacted_columns=("raw_payload",),
    )

    governance = sidecars.provenance_manifest["export_governance"]

    assert governance == {
        "audit_ref": "export-audit:abc123",
        "requester": "operator@example.test",
        "role": "viewer",
        "filters_hash": "filters-sha256",
        "expires_at": "2026-05-01T00:00:00Z",
        "redaction_profile": "default",
        "redacted_columns": ["raw_payload"],
    }


def test_build_export_sidecar_payloads_unknown_provider_strict_mode_fails() -> None:
    with pytest.raises(ValueError, match="Missing provider attribution"):
        build_export_sidecar_payloads(
            table_name="unknown.entity",
            layer="silver",
            export_format="csv",
            row_count=1,
            columns=("id",),
            data_fingerprint=_fingerprint("exports/silver_unknown_entity.csv"),
            timestamp_opts=("2026-04-28T00:00:00Z", False, None),
            strict=True,
        )


def test_build_export_sidecar_payloads_requires_generated_at_by_default() -> None:
    with pytest.raises(ValueError, match="generated_at must be provided"):
        build_export_sidecar_payloads(
            table_name="chembl.activity",
            layer="silver",
            export_format="csv",
            row_count=2,
            columns=("activity_id",),
            data_fingerprint=_fingerprint(),
        )


def test_build_export_sidecar_payloads_allows_operator_timestamp_opt_in() -> None:
    sidecars = build_export_sidecar_payloads(
        table_name="chembl.activity",
        layer="silver",
        export_format="csv",
        row_count=2,
        columns=("activity_id",),
        data_fingerprint=_fingerprint(),
        timestamp_opts=(None, True, None),
    )

    assert isinstance(sidecars.provenance_manifest["generated_at"], str)
    assert sidecars.provenance_manifest["generated_at"]


def test_build_export_checksum_manifest_lists_data_and_sidecar_files() -> None:
    payload = build_export_checksum_manifest(
        dataset_bundle_id="bundle-1",
        generated_at="2026-04-28T00:00:00Z",
        fingerprints=(
            _fingerprint("exports/data.csv"),
            _fingerprint("exports/data.provenance-manifest.json"),
        ),
    )

    assert payload["manifest_type"] == "bioetl.dataset_snapshot.checksums"
    assert payload["algorithm"] == "sha256"
    assert payload["files"] == [
        {
            "path": "exports/data.csv",
            "size_bytes": 11,
            "sha256": "a" * 64,
        },
        {
            "path": "exports/data.provenance-manifest.json",
            "size_bytes": 11,
            "sha256": "a" * 64,
        },
    ]


def test_build_export_checksum_manifest_requires_generated_at_by_default() -> None:
    with pytest.raises(ValueError, match="generated_at must be provided"):
        build_export_checksum_manifest(
            dataset_bundle_id="bundle-1",
            generated_at=None,
            fingerprints=(_fingerprint("exports/data.csv"),),
        )


def test_operator_timestamp_opt_in_can_use_clock_port() -> None:
    sidecars = build_export_sidecar_payloads(
        table_name="chembl.activity",
        layer="silver",
        export_format="csv",
        row_count=2,
        columns=("activity_id",),
        data_fingerprint=_fingerprint(),
        timestamp_opts=(None, True, _FixedClock()),
    )

    assert sidecars.provenance_manifest["generated_at"] == "2026-05-01T02:03:04Z"
    assert sidecars.licensing_manifest["generated_at"] == "2026-05-01T02:03:04Z"


def test_checksum_manifest_operator_timestamp_opt_in_can_use_clock_port() -> None:
    payload = build_export_checksum_manifest(
        dataset_bundle_id="bundle-1",
        generated_at=None,
        fingerprints=(_fingerprint("exports/data.csv"),),
        allow_nondeterministic_generated_at=True,
        clock=_FixedClock(),
    )

    assert payload["generated_at"] == "2026-05-01T02:03:04Z"


def test_extract_snapshot_provenance_distinguishes_verified_absent_and_ambiguous_fields() -> (
    None
):
    digest_a = "a" * 64
    digest_b = "b" * 64

    ordinary = pa.table({"activity_id": [1, 2]}).replace_schema_metadata(
        {b"bioetl.table_version": b"0"}
    )
    assert extract_snapshot_provenance(ordinary) == SnapshotProvenance(
        requested_table_version=None,
        table_version=0,
        table_version_status="verified",
        schema_version="not_collected",
        target_class_profile_sha256=None,
        target_class_profile_sha256_status="column_not_present",
    )

    verified = pa.table(
        {
            "target_id": ["CHEMBL1", "CHEMBL2"],
            "target_class_profile_sha256": [digest_a, digest_a],
        }
    ).replace_schema_metadata(
        {
            b"bioetl.table_version": b"5",
            b"bioetl.schema_version": b"3.7.0",
        }
    )
    assert extract_snapshot_provenance(verified, requested_version=5) == (
        SnapshotProvenance(
            requested_table_version=5,
            table_version=5,
            table_version_status="verified",
            schema_version="3.7.0",
            target_class_profile_sha256=digest_a,
            target_class_profile_sha256_status="verified",
        )
    )

    empty_snapshot = pa.table(
        {
            "target_id": pa.array([], type=pa.string()),
            "target_class_profile_sha256": pa.array([], type=pa.string()),
        }
    ).replace_schema_metadata({b"bioetl.table_version": b"1"})
    assert (
        extract_snapshot_provenance(empty_snapshot).target_class_profile_sha256_status
        == "empty_snapshot"
    )

    partial_null = pa.table(
        {
            "target_id": ["CHEMBL1", "CHEMBL2"],
            "target_class_profile_sha256": [digest_a, None],
        }
    )
    partial_null = partial_null.replace_schema_metadata({b"bioetl.table_version": b"1"})
    assert (
        extract_snapshot_provenance(partial_null).target_class_profile_sha256_status
        == "partial_or_null"
    )

    invalid_digest = pa.table(
        {
            "target_id": ["CHEMBL1"],
            "target_class_profile_sha256": ["not-a-sha256"],
        }
    )
    invalid_digest = invalid_digest.replace_schema_metadata(
        {b"bioetl.table_version": b"1"}
    )
    assert (
        extract_snapshot_provenance(invalid_digest).target_class_profile_sha256_status
        == "invalid_sha256"
    )

    ambiguous = pa.table(
        {
            "target_id": ["CHEMBL1", "CHEMBL2"],
            "target_class_profile_sha256": [digest_a, digest_b],
        }
    )
    ambiguous = ambiguous.replace_schema_metadata({b"bioetl.table_version": b"1"})
    assert (
        extract_snapshot_provenance(ambiguous).target_class_profile_sha256_status
        == "ambiguous_multiple_values"
    )

    legacy = verified.replace_schema_metadata({b"bioetl.schema_version": b"3.7.0"})
    assert extract_snapshot_provenance(legacy) == SnapshotProvenance()

    blank_schema = pa.table({"id": [1]}).replace_schema_metadata(
        {b"bioetl.table_version": b"1", b"bioetl.schema_version": b"   "}
    )
    assert extract_snapshot_provenance(blank_schema).schema_version == "not_collected"

    bad_utf8_schema = pa.table({"id": [1]}).replace_schema_metadata(
        {b"bioetl.table_version": b"1", b"bioetl.schema_version": b"\xff\xfe"}
    )
    with pytest.raises(ValueError, match="bioetl.schema_version metadata"):
        extract_snapshot_provenance(bad_utf8_schema)


def test_write_export_sidecar_manifests_persists_verified_and_fallback_snapshot_provenance() -> (
    None
):
    digest = "c" * 64
    table = pa.table(
        {
            "target_id": ["CHEMBL1"],
            "target_class_profile_sha256": [digest],
        }
    ).replace_schema_metadata(
        {
            b"bioetl.table_version": b"7",
            b"bioetl.schema_version": b"3.7.0",
        }
    )
    written_manifests: dict[str, dict[str, object]] = {}
    writer = MagicMock()
    writer.fingerprint_file.side_effect = lambda *, path: ExportFileFingerprint(
        path=Path(path),
        size_bytes=25,
        sha256="d" * 64,
    )

    def _capture_manifest(
        *,
        manifest_name: str,
        payload: dict[str, object],
        output_dir: str,
    ) -> str:
        written_manifests[manifest_name] = payload
        return str(Path(output_dir) / f"{manifest_name}.json")

    writer.write_manifest.side_effect = _capture_manifest

    paths = write_export_sidecar_manifests(
        writer=writer,
        table=table,
        table_name="chembl.target",
        layer="gold",
        export_format="csv",
        output_path=Path("exports/gold_chembl_target.csv"),
        row_count=1,
        timestamp_opts=("2026-06-30T00:00:00Z", False, None),
        access=(
            "operator@example.test",
            "viewer",
            None,
            None,
            "default",
            "export-audit:verified7",
        ),
    )

    assert paths == (
        Path("exports/gold_chembl_target.provenance-manifest.json"),
        Path("exports/gold_chembl_target.licensing-manifest.json"),
        Path("exports/gold_chembl_target.checksums-manifest.json"),
    )
    provenance = written_manifests["gold_chembl_target.provenance-manifest"]
    assert provenance["schema_version"] == "1.0.0"
    assert provenance["table_version"] == 7
    assert provenance["table_version_status"] == "verified"
    assert provenance["requested_table_version"] is None
    assert provenance["target_class_profile_sha256"] == digest
    assert provenance["target_class_profile_sha256_status"] == "verified"
    assert provenance["source_columns"] == [
        "target_id",
        "target_class_profile_sha256",
    ]
    assert provenance["schema_contract"] == {
        "contract_ref": "gold:chembl.target",
        "schema_version": "3.7.0",
        "field_count": 2,
    }
    assert provenance["export_governance"]["audit_ref"] == "export-audit:verified7"
    checksums = written_manifests["gold_chembl_target.checksums-manifest"]
    assert len(checksums["files"]) == 3

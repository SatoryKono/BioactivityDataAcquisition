"""Physical Delta binding for isolated target qualification cohorts."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pytest
from deltalake import write_deltalake

from bioetl.infrastructure.adapters.iuphar.canonical_target_rows import (
    render_canonical_target_rows,
)
from bioetl.infrastructure.adapters.iuphar.cohort_contract import (
    ARROW_SOURCE_FORMAT,
    CANONICAL_FORMAT_V2,
    KERNEL_EXTENDED_V1,
    NORMALIZED_TARGET_SCHEMA,
    CohortExportRequest,
)
from bioetl.infrastructure.storage.target_candidate_qualification import (
    verify_qualification_silver_binding,
)
from iuphar_target_class.stage0.io import sha256_bytes

pytestmark = pytest.mark.unit


def test_physical_delta_binding_and_negative_controls(tmp_path: Path) -> None:
    rows = [
        {
            "target_id": "CHEMBL1",
            "target_type": "SINGLE PROTEIN",
            "taxonomy_id": 9606,
            "pref_name": "Alpha",
            "organism": "Homo sapiens",
            "component_accessions": ["P12345"],
        },
        {
            "target_id": "CHEMBL2",
            "target_type": "SINGLE PROTEIN",
            "taxonomy_id": 9606,
            "pref_name": "Beta",
            "organism": "Homo sapiens",
            "component_accessions": ["Q12345"],
        },
    ]
    silver = tmp_path / "silver"
    write_deltalake(str(silver), pa.Table.from_pylist(rows))
    export = CohortExportRequest(
        source_path=Path("source.arrow"),
        source_sha256="a" * 64,
        source_format=ARROW_SOURCE_FORMAT,
        source_schema_version=NORMALIZED_TARGET_SCHEMA,
        approval_reference="test",
        environment="test",
        input_contract_version=KERNEL_EXTENDED_V1,
        canonical_format_version=CANONICAL_FORMAT_V2,
    )
    cohort = tmp_path / "cohort.csv"

    def pin(data):
        cohort.write_bytes(data)
        return SimpleNamespace(
            cohort=cohort, cohort_sha256=sha256_bytes(data), target_kind="protein"
        )

    canonical, _, _ = render_canonical_target_rows(rows, request=export)
    verify_qualification_silver_binding(tmp_path, silver, pin(canonical))
    missing, _, _ = render_canonical_target_rows(rows[:1], request=export)
    with pytest.raises(ValueError, match="complete physical Silver"):
        verify_qualification_silver_binding(tmp_path, silver, pin(missing))
    changed = [dict(row) for row in rows]
    changed[0]["pref_name"] = "Other"
    altered, _, _ = render_canonical_target_rows(changed, request=export)
    with pytest.raises(ValueError, match="differs from physical Silver"):
        verify_qualification_silver_binding(tmp_path, silver, pin(altered))
    write_deltalake(
        str(silver), pa.Table.from_pylist([rows[0], rows[0]]), mode="overwrite"
    )
    with pytest.raises(ValueError, match="duplicate physical"):
        verify_qualification_silver_binding(tmp_path, silver, pin(canonical))


@pytest.fixture
def binding_cohort(tmp_path: Path):
    rows = [
        {
            "target_id": target_id,
            "target_type": "SINGLE PROTEIN",
            "taxonomy_id": 9606,
            "pref_name": name,
            "organism": "Homo sapiens",
            "component_accessions": [accession],
        }
        for target_id, name, accession in (
            ("CHEMBL1", "Alpha", "P12345"),
            ("CHEMBL2", "Beta", "Q12345"),
        )
    ]
    silver = tmp_path / "silver"
    write_deltalake(str(silver), pa.Table.from_pylist(rows))
    request = CohortExportRequest(
        source_path=Path("source.arrow"),
        source_sha256="a" * 64,
        source_format=ARROW_SOURCE_FORMAT,
        source_schema_version=NORMALIZED_TARGET_SCHEMA,
        approval_reference="test",
        environment="test",
        input_contract_version=KERNEL_EXTENDED_V1,
        canonical_format_version=CANONICAL_FORMAT_V2,
    )
    canonical, _, _ = render_canonical_target_rows(rows, request=request)
    reader = csv.DictReader(io.StringIO(canonical.decode(), newline=""))
    columns = list(reader.fieldnames or ())
    return tmp_path, silver, rows, columns, list(reader), canonical


def _check_cohort(root: Path, silver: Path, data: bytes) -> None:
    cohort = root / "cohort.csv"
    cohort.write_bytes(data)
    verify_qualification_silver_binding(
        root,
        silver,
        SimpleNamespace(
            cohort=cohort, cohort_sha256=sha256_bytes(data), target_kind="protein"
        ),
    )


def _cohort_bytes(columns, rows) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode()


def test_binding_rejects_unsupported_cohort_header(binding_cohort):
    root, silver, _, columns, rows, _ = binding_cohort
    columns[0] = "unsupported_row_id"
    for row in rows:
        row["unsupported_row_id"] = row.pop("input_row_id")
    with pytest.raises(ValueError, match="unsupported qualification cohort contract"):
        _check_cohort(root, silver, _cohort_bytes(columns, rows))


@pytest.mark.parametrize("target_id", ["", None])
def test_binding_rejects_empty_physical_target_id(binding_cohort, target_id):
    root, silver, physical, _, _, canonical = binding_cohort
    physical[0]["target_id"] = target_id
    write_deltalake(str(silver), pa.Table.from_pylist(physical), mode="overwrite")
    with pytest.raises(ValueError, match="Silver target_id must be nonempty"):
        _check_cohort(root, silver, canonical)


def test_binding_rejects_unknown_cohort_identity(binding_cohort):
    root, silver, _, columns, rows, _ = binding_cohort
    rows[0]["input_row_id"] = "chembl.target:CHEMBL999"
    with pytest.raises(ValueError, match="cohort differs from physical Silver"):
        _check_cohort(root, silver, _cohort_bytes(columns, rows))


def test_binding_rejects_duplicate_cohort_in_place_of_another_target(binding_cohort):
    root, silver, _, columns, rows, _ = binding_cohort
    duplicate = dict(rows[0])
    channels = json.loads(duplicate["identity_channels"])
    for channel in channels:
        channel["source_record"] = "2"
    duplicate["identity_channels"] = json.dumps(channels)
    with pytest.raises(ValueError, match="duplicate target identity"):
        _check_cohort(root, silver, _cohort_bytes(columns, [rows[0], duplicate]))


@pytest.mark.parametrize(
    "case",
    [
        "missing_channels",
        "missing_hash",
        "inconsistent_hash",
        "invalid_hash",
        "invalid_record",
        "non_ascii_record",
    ],
)
def test_binding_rejects_ambiguous_producer_metadata(binding_cohort, case):
    root, silver, _, columns, rows, _ = binding_cohort
    channels = json.loads(rows[0]["identity_channels"])
    if case == "missing_channels":
        channels = []
    elif case == "missing_hash":
        del channels[0]["source_hash"]
    elif case == "inconsistent_hash":
        channels[0]["source_hash"] = "b" * 64
    elif case == "invalid_hash":
        for channel in channels:
            channel["source_hash"] = "not-a-sha256"
    elif case == "invalid_record":
        for channel in channels:
            channel["source_record"] = "01"
    else:
        for channel in channels:
            channel["source_record"] = "1١"
    rows[0]["identity_channels"] = json.dumps(channels)
    with pytest.raises(ValueError, match="ambiguous qualification producer metadata"):
        _check_cohort(root, silver, _cohort_bytes(columns, rows))


@pytest.mark.parametrize(
    ("source_record", "message"),
    [("1", "duplicate qualification source record"), ("3", "complete physical Silver")],
)
def test_binding_rejects_ambiguous_source_record_order(
    binding_cohort, source_record, message
):
    root, silver, _, columns, rows, _ = binding_cohort
    channels = json.loads(rows[1]["identity_channels"])
    for channel in channels:
        channel["source_record"] = source_record
    rows[1]["identity_channels"] = json.dumps(channels)
    with pytest.raises(ValueError, match=message):
        _check_cohort(root, silver, _cohort_bytes(columns, rows))


def test_binding_rejects_extra_physical_row(binding_cohort):
    root, silver, physical, _, _, canonical = binding_cohort
    physical.append({**physical[1], "target_id": "CHEMBL3"})
    write_deltalake(str(silver), pa.Table.from_pylist(physical), mode="overwrite")
    with pytest.raises(ValueError, match="complete physical Silver"):
        _check_cohort(root, silver, canonical)

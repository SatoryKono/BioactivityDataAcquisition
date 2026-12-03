"""EX-004 (#13517) closing evidence on a pinned real cohort slice.

Self-qualification (owner п.312): prove ChEMBL Silver channel gaps, extended
format v2 parity, and fail-closed production admission without inventing
provider values. Offline IUPHAR catalog bindings stay provenance-bound.
"""

from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pytest

from bioetl.application.pipelines.chembl.target_helpers import (
    SynonymHelper,
    XrefHelper,
)
from bioetl.domain.behavior._dq_rule_evaluators_vocab import (
    TARGET_XREF_SOURCE_DB_VALUES,
)
from bioetl.infrastructure.adapters.iuphar.canonical_target_rows import (
    render_canonical_target_rows,
)
from bioetl.infrastructure.adapters.iuphar.cohort_contract import (
    ARROW_SOURCE_FORMAT,
    CANONICAL_FORMAT_V2,
    KERNEL_EXTENDED_V1,
    KERNEL_V1,
    NORMALIZED_TARGET_SCHEMA,
    CohortExportRequest,
)
from bioetl.infrastructure.adapters.iuphar.cohort_projection import (
    export_canonical_cohort,
)
from bioetl.infrastructure.adapters.iuphar import load_profile
from bioetl.infrastructure.adapters.iuphar.supplemental_csv import (
    parse_supplemental_csv,
)
from iuphar_target_class.bioetl_input import project_target_fields
from iuphar_target_class.csv_io import read_csv_records
from iuphar_target_class.identity_channels import (
    CHEMBL_SILVER_CHANNEL_BINDINGS,
    channels_from_json,
)
from iuphar_target_class.stage0.io import sha256_bytes
from tests.helpers.iuphar_snapshot import synthetic_snapshot_bundle, write_fixture_json

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "iuphar" / "ex004"
SILVER_FIXTURE = FIXTURE_DIR / "chembl204_p00734_normalized_silver.json"
CATALOG_SLICE = FIXTURE_DIR / "iuphar_target_2362_p00734.csv"
EXTENDED_V1 = REPO_ROOT / "configs" / "reference" / "iuphar" / "extended-v1"
CANDIDATE_PROFILE = EXTENDED_V1 / "candidate-profile.json"


def _load_silver_row() -> dict[str, object]:
    payload = json.loads(SILVER_FIXTURE.read_text(encoding="utf-8"))
    assert payload["schema"] == "chembl.target.normalized_silver.v1"
    assert payload["provenance"]["target_chembl_id"] == "CHEMBL204"
    assert payload["provenance"]["component_accession"] == "P00734"
    row = dict(payload["row"])
    assert row["target_id"] == "CHEMBL204"
    assert row["target_type"] == "SINGLE PROTEIN"
    assert "ensembl_gene" not in row
    assert "entrez_gene" not in row
    assert "hgnc_name" not in row
    assert "gene_name" not in row
    return row


def test_chembl204_silver_bindings_are_absent_or_blocked_with_provenance() -> None:
    """Real SINGLE PROTEIN cohort: ChEMBL Silver gaps stay explicit."""
    row = _load_silver_row()
    source_hash = sha256_bytes(SILVER_FIXTURE.read_bytes())
    projected = project_target_fields(
        row,
        "9606",
        input_contract_version=KERNEL_EXTENDED_V1,
        source_record="CHEMBL204",
        source_hash=source_hash,
    )
    channels = {
        item.channel: item
        for item in channels_from_json(projected["identity_channels"])
    }
    for name, (status, reason) in CHEMBL_SILVER_CHANNEL_BINDINGS.items():
        assert channels[name].status == status
        assert channels[name].reason == reason
        assert channels[name].values == ()
        assert channels[name].source_record == "CHEMBL204"
        assert channels[name].source_hash == source_hash
        assert channels[name].taxon == "9606"
        assert channels[name].component_scope == "single_protein"
        assert projected[channels[name].origin_group] is None

    # F033 VERIFY: HGNC xref remains ID-only; Ensembl/Entrez are outside XrefHelper.
    assert "ENSEMBL" not in TARGET_XREF_SOURCE_DB_VALUES
    assert "ENTREZ" not in TARGET_XREF_SOURCE_DB_VALUES
    assert "ENTREZGENE" not in TARGET_XREF_SOURCE_DB_VALUES
    assert row["target_xref_hgnc_ids"] == "HGNC:3535"
    assert row["target_gene_synonyms"] == "F2"
    assert (
        XrefHelper.project_component_xrefs(
            json.loads(str(row["target_components"]))[0]["target_component_xrefs"]
        )["target_xref_hgnc_ids"]
        == "HGNC:3535"
    )
    assert (
        SynonymHelper.project_component_synonyms(
            json.loads(str(row["target_components"]))
        )["target_gene_synonyms"]
        == "F2"
    )


def test_chembl204_extended_v2_runtime_csv_arrow_parity_and_stage0() -> None:
    """Runtime / CSV / Arrow share extended fields; Stage-0 v2 admits the export."""
    row = _load_silver_row()
    source_hash = sha256_bytes(SILVER_FIXTURE.read_bytes())
    runtime = project_target_fields(
        row,
        "9606",
        input_contract_version=KERNEL_EXTENDED_V1,
        source_record="CHEMBL204",
        source_hash=source_hash,
    )
    legacy = project_target_fields(row, "9606")
    legacy_again = project_target_fields(row, "9606")
    assert legacy == legacy_again
    assert "identity_channels" not in legacy

    v1_request = CohortExportRequest(
        source_path=SILVER_FIXTURE,
        source_sha256=source_hash,
        source_format=ARROW_SOURCE_FORMAT,
        source_schema_version=NORMALIZED_TARGET_SCHEMA,
        approval_reference="ex004-chembl204-silver",
        environment="test",
        input_contract_version=KERNEL_V1,
    )
    v1_bytes, _, _ = render_canonical_target_rows([row], request=v1_request)
    v1_again, _, _ = render_canonical_target_rows([row], request=v1_request)
    assert v1_bytes == v1_again

    extended_request = CohortExportRequest(
        source_path=SILVER_FIXTURE,
        source_sha256=source_hash,
        source_format=ARROW_SOURCE_FORMAT,
        source_schema_version=NORMALIZED_TARGET_SCHEMA,
        approval_reference="ex004-chembl204-silver",
        environment="test",
        input_contract_version=KERNEL_EXTENDED_V1,
        canonical_format_version=CANONICAL_FORMAT_V2,
    )
    table = pa.Table.from_pylist([row])
    arrow_rows = table.to_pylist()
    csv_like = [
        {
            key: "" if value is None else str(value)
            for key, value in arrow_rows[0].items()
        }
    ]
    extended_arrow, _, _ = render_canonical_target_rows(
        arrow_rows, request=extended_request
    )
    extended_csv, _, _ = render_canonical_target_rows(
        csv_like, request=extended_request
    )
    assert extended_arrow == extended_csv
    _, canonical_rows = read_csv_records(extended_arrow)
    runtime_channels = {
        item.channel: item for item in channels_from_json(runtime["identity_channels"])
    }
    export_channels = {
        item.channel: item
        for item in channels_from_json(canonical_rows[0]["identity_channels"])
    }
    for name, (status, reason) in CHEMBL_SILVER_CHANNEL_BINDINGS.items():
        assert runtime_channels[name].status == export_channels[name].status == status
        assert runtime_channels[name].reason == export_channels[name].reason == reason
        assert runtime_channels[name].values == export_channels[name].values == ()
        assert export_channels[name].source_hash
        assert export_channels[name].source_record
    for field in ("hgnc_name", "ensembl_gene", "entrez_gene", "gene_name"):
        assert canonical_rows[0].get(field) in (None, "")
        assert runtime.get(field) is None


def test_chembl204_export_ledger_preserves_gap_bindings(tmp_path: Path) -> None:
    """Canonical v2 export keeps absent/blocked channels and refuse biological claim."""
    import csv

    from bioetl.infrastructure.adapters.iuphar.cohort_contract import CSV_SOURCE_FORMAT

    row = _load_silver_row()
    source = tmp_path / "chembl204.csv"
    with source.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(row.keys()))
        writer.writeheader()
        writer.writerow(
            {key: "" if value is None else str(value) for key, value in row.items()}
        )
    export = export_canonical_cohort(
        CohortExportRequest(
            source,
            sha256_bytes(source.read_bytes()),
            CSV_SOURCE_FORMAT,
            NORMALIZED_TARGET_SCHEMA,
            "ex004-chembl204-silver",
            "unit-test",
            input_contract_version=KERNEL_EXTENDED_V1,
            canonical_format_version=CANONICAL_FORMAT_V2,
        ),
        output_dir=tmp_path / "export",
    )
    ledger = json.loads(export.conversion_ledger_path.read_bytes())
    assert ledger["schema_version"] == 2
    assert ledger["input_contract_version"] == KERNEL_EXTENDED_V1
    assert ledger["biological_accuracy_accepted"] is False
    assert ledger["records"][0]["input_contract_version"] == KERNEL_EXTENDED_V1
    _, canonical_rows = read_csv_records(export.canonical_path.read_bytes())
    channels = {
        item.channel: item
        for item in channels_from_json(canonical_rows[0]["identity_channels"])
    }
    for name, (status, reason) in CHEMBL_SILVER_CHANNEL_BINDINGS.items():
        assert channels[name].status == status
        assert channels[name].reason == reason
        assert channels[name].source_hash == export.raw_sha256


def test_offline_catalog_bindings_carry_provenance_for_present_channels() -> None:
    """IUPHAR reviewed catalog record 44 supplies HGNC_NAME/gene_name only."""
    raw = CATALOG_SLICE.read_bytes()
    parsed = parse_supplemental_csv(raw, "_IUPHAR_target.csv")
    assert len(parsed.records) == 1
    record = parsed.records[0]
    assert record.record_number == 1  # one-row slice
    fields = record.fields
    assert fields["target_id"] == "2362"
    assert fields["swissprot"] == "P00734"
    assert fields["HGNC_NAME"] == "F2"
    assert fields["gene_name"] == "F2"
    assert fields.get("ensembl_gene") in (None, "")
    assert fields.get("entrez_gene") in (None, "")

    # Full catalog record number/sha for provenance (owner-cited record 44).
    full = parse_supplemental_csv(
        (
            REPO_ROOT
            / "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_target.csv"
        ).read_bytes(),
        "_IUPHAR_target.csv",
    )
    full_rec = next(item for item in full.records if item.fields["target_id"] == "2362")
    assert full_rec.record_number == 44
    projected = project_target_fields(
        {
            "target_id": "CHEMBL204",
            "target_type": "SINGLE PROTEIN",
            "taxonomy_id": 9606,
            "organism": "Homo sapiens",
            "component_accessions": "P00734",
            "HGNC_NAME": fields["HGNC_NAME"],
            "gene_name": fields["gene_name"],
            "ensembl_gene": fields.get("ensembl_gene") or None,
            "entrez_gene": fields.get("entrez_gene") or None,
        },
        "9606",
        input_contract_version=KERNEL_EXTENDED_V1,
        source_record=str(full_rec.record_number),
        source_hash=full_rec.sha256,
    )
    channels = {
        item.channel: item
        for item in channels_from_json(projected["identity_channels"])
    }
    assert channels["HGNC_NAME"].status == "present"
    assert channels["HGNC_NAME"].values == ("F2",)
    assert channels["HGNC_NAME"].source_record == "44"
    assert channels["HGNC_NAME"].source_hash == full_rec.sha256
    assert channels["gene_name"].status == "present"
    assert channels["gene_name"].values == ("f2",)
    assert channels["ensembl_gene"].status == "absent"
    assert channels["entrez_gene"].status == "absent"


def test_production_admission_fail_closed_for_draft_extended_v1(tmp_path: Path) -> None:
    """п.312 self-check: DRAFT extended-v1 is not an accepted overlay."""
    draft = (EXTENDED_V1 / "DRAFT.md").read_text(encoding="utf-8")
    assert "DRAFT" in draft
    assert "unapproved" in draft.lower() or "unreviewed" in draft.lower()
    reviewed = json.loads((EXTENDED_V1 / "reviewed-inputs.json").read_text())
    assert reviewed["status"] == "DRAFT"
    policy = json.loads((EXTENDED_V1 / "admission-policy.json").read_text())
    assert policy["status"] == "DRAFT"
    candidate = json.loads(CANDIDATE_PROFILE.read_text(encoding="utf-8"))
    assert candidate.get("acceptance") in (None, {})

    root, _ = synthetic_snapshot_bundle(tmp_path)
    candidate_bytes = CANDIDATE_PROFILE.read_bytes()
    (root / "candidate.json").write_bytes(candidate_bytes)
    profile = json.loads((root / "profile.json").read_bytes())
    profile["extended_reference"] = {
        "path": "candidate.json",
        "sha256": sha256_bytes(candidate_bytes),
    }
    digest = write_fixture_json(root / "draft-profile.json", profile)
    with pytest.raises(
        ValueError, match="no source-verified production acceptance contract"
    ):
        load_profile(root / "draft-profile.json", digest, require_acceptance=True)
    # Even shadow loading cannot treat the candidate profile as an overlay artifact.
    with pytest.raises(ValueError, match="unsupported IUPHAR artifact schema"):
        load_profile(root / "draft-profile.json", digest, require_acceptance=False)

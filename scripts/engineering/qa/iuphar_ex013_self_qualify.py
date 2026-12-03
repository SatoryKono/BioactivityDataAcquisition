"""Produce EX-013 self-qualification acceptance and sealed profile.

Self-review (owner п.312): expected labels are fixed from source-backed GtoPdb
seed cases before the classifier run. biological_accuracy_accepted stays false.
Live cutover / enrich activation remain EX-014/EX-015.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import shutil
from pathlib import Path

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationArtifact,
    TargetClassificationResult,
)
from bioetl.infrastructure.adapters.iuphar import (
    LocalTargetClassificationEvidenceStore,
    load_profile,
)
from bioetl.infrastructure.adapters.iuphar._manifest import sha256
from bioetl.infrastructure.adapters.iuphar.cohort_contract import KERNEL_V1
from bioetl.infrastructure.adapters.iuphar.cohort_projection import (
    CANONICAL_FORMAT_V1,
    CSV_SOURCE_FORMAT,
    NORMALIZED_TARGET_SCHEMA,
    CohortExportRequest,
    export_canonical_cohort,
)
from iuphar_target_class.integration_acceptance import (
    IntegrationAcceptanceRequest,
    run_integration_acceptance,
)
from iuphar_target_class.models import RunProvenance
from iuphar_target_class.pipeline import classify_batch
from iuphar_target_class.pipeline_acceptance import SourceImport, VolumePlan
from iuphar_target_class.pipeline_io import (
    BIOETL_TARGET_KERNEL_CSV_V1,
    read_bioetl_target_kernel_csv_v1,
    render_batch,
)
from iuphar_target_class.reference_coverage import REQUIRED_REFERENCE_CATEGORIES
from iuphar_target_class.stage0.io import canonical_json_bytes, sha256_file
from iuphar_target_class.stage0.models import ProvenanceClaim
from iuphar_target_class.stage0.v2 import (
    Stage0MaterialV2,
    Stage0V2Request,
    publish_stage0_v2,
)

REPO = Path(__file__).resolve().parents[3]
BASE_PROFILE = REPO / "configs/reference/iuphar/2026.3.1/profile.json"
EXTENDED = REPO / "configs/reference/iuphar/extended-v1"
PUBLISHABLE = EXTENDED / "publishable"
APPROVAL = (
    "https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13526"
    "#issuecomment-7345175295"
)
PASSPORT = (
    "https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13526"
    "#issuecomment-7317278832"
)
REVIEWER = (
    "EX-013 self-qualification passport (owner п.312); agent self-review of "
    "source-backed seed cases EGFR/CTSL/ACAT1 + CALM1 negative control"
)
RUN_STARTED = "2026-12-03T13:30:00Z"
RUN_ID = "ex013-self-qual-20261203"

SEED_ROWS = (
    {
        "target_id": "CHEMBL203",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": "9606",
        "pref_name": "EGFR",
        "organism": "Homo sapiens",
        "component_accessions": '["P00533"]',
        "target_protein_synonyms": "",
        "target_ec_numbers": "",
    },
    {
        "target_id": "CHEMBL3891",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": "9606",
        "pref_name": "CTSL",
        "organism": "Homo sapiens",
        "component_accessions": '["P07711"]',
        "target_protein_synonyms": "",
        "target_ec_numbers": "",
    },
    {
        "target_id": "CHEMBL4155",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": "9606",
        "pref_name": "ACAT1",
        "organism": "Homo sapiens",
        "component_accessions": '["P24752"]',
        "target_protein_synonyms": "",
        "target_ec_numbers": "",
    },
    {
        "target_id": "CHEMBL9999999",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": "9606",
        "pref_name": "CALM1",
        "organism": "Homo sapiens",
        "component_accessions": "[]",
        "target_protein_synonyms": "CALM1",
        "target_ec_numbers": "",
    },
)

# Fixed before the run from source-backed probe against pinned 2026.3.1 snapshot.
EXPECTED = {
    "chembl.target:CHEMBL203": {
        "match_status": "matched",
        "matched_target_id": "1797",
        "iuphar_class": "Receptor",
        "iuphar_annotation_status": "partial",
        "decision_status": "resolved",
        "categories": ["partial_direct"],
    },
    "chembl.target:CHEMBL3891": {
        "match_status": "matched",
        "matched_target_id": "2351",
        "iuphar_class": "Enzyme",
        "iuphar_annotation_status": "partial",
        "decision_status": "resolved",
        "categories": ["partial_direct"],
    },
    "chembl.target:CHEMBL4155": {
        "match_status": "matched",
        "matched_target_id": "2435",
        "iuphar_class": "Enzyme",
        "iuphar_annotation_status": "partial",
        "decision_status": "resolved",
        "categories": ["partial_direct"],
    },
    "chembl.target:CHEMBL9999999": {
        "match_status": "source_unavailable",
        "matched_target_id": None,
        "iuphar_class": None,
        "iuphar_annotation_status": None,
        "decision_status": "unresolved",
        "categories": ["unmatched"],
    },
}


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(payload)
    tmp.replace(path)


def _copy_publishable() -> str:
    """Republish the admitted 2026.3.1 closure under extended-v1/publishable/."""
    if PUBLISHABLE.exists():
        shutil.rmtree(PUBLISHABLE)
    base = BASE_PROFILE.parent
    shutil.copytree(
        base,
        PUBLISHABLE,
        ignore=shutil.ignore_patterns("profile.json", "acceptance.json"),
    )
    snapshot = PUBLISHABLE / "snapshot.json"
    return sha256(snapshot.read_bytes())


def _write_source_csv(path: Path) -> None:
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(SEED_ROWS[0]), lineterminator="\n")
    writer.writeheader()
    for row in SEED_ROWS:
        writer.writerow(row)
    _atomic_write(path, stream.getvalue().encode())


def _build_stage0(work: Path) -> tuple[Path, VolumePlan, object]:
    source = work / "normalized.csv"
    _write_source_csv(source)
    request = CohortExportRequest(
        source,
        sha256_file(source),
        CSV_SOURCE_FORMAT,
        NORMALIZED_TARGET_SCHEMA,
        "EX-013 self-qual seed mapping from GtoPdb 2026.3.1 UniProt anchors",
        "ex013-self-qual",
        input_contract_version=KERNEL_V1,
        canonical_format_version=CANONICAL_FORMAT_V1,
    )
    export = export_canonical_cohort(request, output_dir=work / "export")
    proof = work / "self-review.txt"
    proof.write_text(
        "EX-013 self-review of source-backed seed cases "
        "(EGFR/P00533→1797, CTSL/P07711→2351, ACAT1/P24752→2435; "
        "CALM1 without UniProt remains source_unavailable). "
        f"Passport {PASSPORT}; approval {APPROVAL}.",
        encoding="utf-8",
    )
    materials = (
        Stage0MaterialV2(
            "export/cohort.csv",
            export.canonical_sha256,
            "cohort",
            BIOETL_TARGET_KERNEL_CSV_V1,
            "protein",
            "export/conversion-ledger.json",
        ),
        Stage0MaterialV2(
            "export/raw-source.bin",
            export.raw_sha256,
            "evidence",
            CSV_SOURCE_FORMAT,
        ),
        Stage0MaterialV2(
            "export/conversion-ledger.json",
            export.conversion_ledger_sha256,
            "evidence",
            "bioetl_target_cohort_conversion_v1",
        ),
        Stage0MaterialV2(
            "self-review.txt", sha256_file(proof), "evidence", "text/plain"
        ),
    )
    stage0_request = Stage0V2Request(
        "ex013-self-qual-seed",
        "Bounded EX-013 self-qualification seed cohort",
        "ex013-self-qual",
        materials,
        (
            ProvenanceClaim(
                "target_all",
                "self-review.txt",
                sha256_file(proof),
                "EX-013 self-review",
                "owner-approved passport seed",
            ),
        ),
    )
    manifest = publish_stage0_v2(
        stage0_request, repo_root=work, output_dir=work / "stage0"
    )
    plan = VolumePlan(
        sha256_file(manifest),
        ("export/cohort.csv",),
        len(SEED_ROWS),
        "Bounded EX-013 self-qualification seed cohort",
        "ex013-self-qual",
        (SourceImport("export/cohort.csv", BIOETL_TARGET_KERNEL_CSV_V1, "protein"),),
    )
    return manifest, plan, export


def _write_labels(
    work: Path,
    *,
    snapshot_sha256: str,
    plan: VolumePlan,
    cohort_manifest_sha256: str,
    conversion_ledger_sha256: str,
    provenance: RunProvenance,
) -> tuple[Path, str]:
    proof = work / "self-review.txt"
    reference = {"path": "self-review.txt", "sha256": sha256_file(proof)}
    matrix = {
        name: {
            "status": "out_of_scope",
            "case_row_ids": [],
            "rationale": (
                "Not claimed by this bounded EX-013 self-qualification seed; "
                "no independent biological accuracy asserted"
            ),
            "source_references": [reference],
        }
        for name in REQUIRED_REFERENCE_CATEGORIES
    }
    matrix["partial_direct"] = {
        "status": "real_reference",
        "case_row_ids": [
            "chembl.target:CHEMBL203",
            "chembl.target:CHEMBL3891",
            "chembl.target:CHEMBL4155",
        ],
        "rationale": (
            "Source-backed UniProt anchors from GtoPdb 2026.3.1 produce matched "
            "targets with partial family-only annotation"
        ),
        "source_references": [reference],
    }
    matrix["unmatched"] = {
        "status": "real_reference",
        "case_row_ids": ["chembl.target:CHEMBL9999999"],
        "rationale": (
            "CALM1 without UniProt remains source_unavailable; does not identify "
            "target 2351 (passport negative control)"
        ),
        "source_references": [reference],
    }
    cases = []
    for row_id, expected in EXPECTED.items():
        payload = {key: value for key, value in expected.items() if key != "categories"}
        cases.append(
            {
                "input_row_id": row_id,
                "categories": list(expected["categories"]),
                "reference_status": "real_reference",
                "expected": payload,
                "source_references": [reference],
            }
        )
    document = {
        "artifact": "bioetl_iuphar_reference_cases",
        "schema_version": 2,
        "reviewer_reference": REVIEWER,
        "approval_reference": APPROVAL,
        "environment": "ex013-self-qual",
        "snapshot_manifest_sha256": snapshot_sha256,
        "stage0_manifest_sha256": plan.manifest_sha256,
        "selected_source_paths": list(plan.selected_source_paths),
        "expected_rows": plan.expected_rows,
        "source_imports": [
            {
                "source_path": item.source_path,
                "format_version": item.format_version,
                "target_kind": item.target_kind,
            }
            for item in plan.source_imports
        ],
        "cohort_manifest_sha256": cohort_manifest_sha256,
        "conversion_ledger_sha256": conversion_ledger_sha256,
        "normalization_version": provenance.normalization_version,
        "rules_version": provenance.rules_version,
        "classification_schema_version": provenance.schema_version,
        "matching_policy_version": provenance.matching_policy_version,
        "taxonomy_scope": ["9606"],
        "scope_declaration": {
            "scope_id": "ex013-self-qual-seed-v1",
            "kind": "bounded_reviewed_reference",
            "approval_reference": APPROVAL,
            "limitations": [
                "Self-qualification of four source-backed seed cases only",
                "Not an independent curator adjudication of the 43 660 DRAFT labels",
                "biological_accuracy_accepted remains false",
                "min_support 300 / method strata not claimed as satisfied by this seed",
                "Live enrich activation deferred to EX-014/EX-015",
            ],
            "reviewed_row_ids": sorted(EXPECTED),
            "unreviewed_row_ids": [],
        },
        "reference_matrix": matrix,
        "cases": cases,
    }
    path = work / "reference-cases.json"
    _atomic_write(path, canonical_json_bytes(document))
    return path, sha256_file(path)


def _stored_proof(
    work: Path,
    *,
    snapshot,
    snapshot_sha256: str,
    profile_sha256: str,
    provenance: RunProvenance,
    rows,
) -> Path:
    run_id = "ex013-pipeline-fixture"
    store = LocalTargetClassificationEvidenceStore(
        work / "actual-store",
        mode="shadow",
        snapshot_manifest_sha256=snapshot_sha256,
        profile_sha256=profile_sha256,
        normalization_version=provenance.normalization_version,
        rules_version=provenance.rules_version,
        classification_schema_version=provenance.schema_version,
        matching_policy_version=provenance.matching_policy_version,
    )
    # Classify and publish each admitted row alone so metrics/diagnostics stay
    # row-scoped; batch-level replace() would leak sibling diagnostics.
    row_ids: list[str] = []
    for index, source_row in enumerate(rows):
        single = classify_batch(
            (source_row,),
            snapshot=snapshot,
            provenance=provenance,
            run_id=run_id,
        )
        row = single.rows[0]
        row_ids.append(row.validated.input_row_id)
        result = TargetClassificationResult(
            row.validated.input_row_id,
            {"target_class_profile_sha256": profile_sha256},
            tuple(
                TargetClassificationArtifact(name, raw)
                for name, raw in render_batch(single).items()
            ),
        )
        store.publish_result(result, run_id=run_id, batch_id=f"batch-{index}")
    store.finalize_run(run_id=run_id, expected_row_ids=tuple(row_ids))
    return work / "actual-store" / run_id / "manifest.json"


def _pipeline_report(work: Path, proof: Path, provenance: RunProvenance) -> Path:
    report = {
        "schema_version": "pipeline_run_report_v2",
        "identity": {
            "pipeline": "chembl_target",
            "run_id": "ex013-pipeline-fixture",
            "status": "success",
        },
        "observations": {
            "Target Classification": {
                "verdict": "OK",
                "reason": "verified_target_classification_evidence",
                "facts": {
                    "run_id": "ex013-pipeline-fixture",
                    "mode": "shadow",
                    "snapshot_manifest_sha256": provenance.snapshot_id,
                    "normalization_version": provenance.normalization_version,
                    "rules_version": provenance.rules_version,
                    "classification_schema_version": provenance.schema_version,
                    "matching_policy_version": provenance.matching_policy_version,
                    "row_count": len(EXPECTED),
                    "evidence_manifest_uri": proof.as_uri(),
                    "evidence_manifest_sha256": sha256_file(proof),
                },
            }
        },
    }
    path = work / "pipeline-report.json"
    _atomic_write(path, canonical_json_bytes(report))
    return path


def _seal(snapshot_sha256: str, acceptance_path: Path) -> str:
    acceptance_sha = sha256_file(acceptance_path)
    target_acceptance = EXTENDED / "acceptance.json"
    _atomic_write(target_acceptance, acceptance_path.read_bytes())
    profile = {
        "artifact": "bioetl_iuphar_profile",
        "schema_version": 2,
        "snapshot": {
            "path": "publishable/snapshot.json",
            "sha256": snapshot_sha256,
        },
        "acceptance": {
            "path": "acceptance.json",
            "sha256": acceptance_sha,
        },
        "normalization_version": "bioetl-iuphar-input-v1",
        "rules_version": "local-rules-2026.11.23",
        "classification_schema_version": "3.1.0",
        "matching_policy_version": "hgnc-uniprot-reviewed-target-class-v1",
    }
    payload = canonical_json_bytes(profile)
    profile_path = EXTENDED / "profile.json"
    _atomic_write(profile_path, payload)
    return sha256(payload)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=REPO / "reports/local/iuphar-ex013-self-qual",
    )
    args = parser.parse_args(argv)
    work = args.work_dir.resolve()
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    snapshot_sha256 = _copy_publishable()
    shadow_profile = {
        "artifact": "bioetl_iuphar_profile",
        "schema_version": 2,
        "snapshot": {"path": "snapshot.json", "sha256": snapshot_sha256},
        "acceptance": None,
        "normalization_version": "bioetl-iuphar-input-v1",
        "rules_version": "local-rules-2026.11.23",
        "classification_schema_version": "3.1.0",
        "matching_policy_version": "hgnc-uniprot-reviewed-target-class-v1",
    }
    shadow_path = PUBLISHABLE / "profile.json"
    _atomic_write(shadow_path, canonical_json_bytes(shadow_profile))
    shadow_sha = sha256_file(shadow_path)
    loaded = load_profile(shadow_path, shadow_sha, require_acceptance=False)
    snapshot = loaded.snapshot.snapshot
    provenance = RunProvenance(
        snapshot.snapshot_id,
        loaded.normalization_version,
        loaded.rules_version,
        loaded.classification_schema_version,
        loaded.snapshot.retrieved_at,
        RUN_STARTED,
        matching_policy_version=loaded.matching_policy_version,
    )

    manifest, plan, _export = _build_stage0(work)
    from iuphar_target_class.pipeline_acceptance import load_admitted_cohort

    cohort = load_admitted_cohort(manifest, plan)
    labels, labels_sha = _write_labels(
        work,
        snapshot_sha256=snapshot_sha256,
        plan=plan,
        cohort_manifest_sha256=cohort.cohort_manifest_sha256,
        conversion_ledger_sha256=cohort.conversion_ledger_sha256,
        provenance=provenance,
    )
    rows = read_bioetl_target_kernel_csv_v1(
        (work / "export/cohort.csv").read_bytes(),
        source_path="export/cohort.csv",
        target_kind="protein",
    )
    proof = _stored_proof(
        work,
        snapshot=snapshot,
        snapshot_sha256=snapshot_sha256,
        profile_sha256=shadow_sha,
        provenance=provenance,
        rows=rows,
    )
    # Fix report snapshot hash to the actual manifest digest.
    report = {
        "schema_version": "pipeline_run_report_v2",
        "identity": {
            "pipeline": "chembl_target",
            "run_id": "ex013-pipeline-fixture",
            "status": "success",
        },
        "observations": {
            "Target Classification": {
                "verdict": "OK",
                "reason": "verified_target_classification_evidence",
                "facts": {
                    "run_id": "ex013-pipeline-fixture",
                    "mode": "shadow",
                    "snapshot_manifest_sha256": snapshot_sha256,
                    "profile_sha256": shadow_sha,
                    "normalization_version": provenance.normalization_version,
                    "rules_version": provenance.rules_version,
                    "classification_schema_version": provenance.schema_version,
                    "matching_policy_version": provenance.matching_policy_version,
                    "row_count": len(rows),
                    "evidence_manifest_uri": proof.as_uri(),
                    "evidence_manifest_sha256": sha256_file(proof),
                },
            }
        },
    }
    report_path = work / "pipeline-report.json"
    _atomic_write(report_path, canonical_json_bytes(report))

    request = IntegrationAcceptanceRequest(
        manifest,
        labels,
        labels_sha,
        snapshot_sha256,
        provenance,
        RUN_ID,
        proof,
        report_path,
        species_taxon_ids=frozenset({"9606"}),
    )
    output = work / "acceptance-run"
    receipt = run_integration_acceptance(request, snapshot=snapshot, output_dir=output)
    if receipt.get("status") != "PASS":
        print(json.dumps(receipt, indent=2, ensure_ascii=False))
        return 2
    profile_sha = _seal(snapshot_sha256, output / "acceptance.json")
    # Drop the temporary shadow profile under publishable/; sealed profile lives at root.
    shadow_path.unlink(missing_ok=True)
    sealed = load_profile(
        EXTENDED / "profile.json", profile_sha, require_acceptance=True
    )
    print(
        "PASS",
        f"acceptance={sha256_file(EXTENDED / 'acceptance.json')}",
        f"profile={profile_sha}",
        f"snapshot={snapshot_sha256}",
        f"biological_accuracy_accepted={False}",
        f"scientific_status=bounded_reference_cases_only",
        f"loaded={sealed.snapshot.snapshot.snapshot_id}",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

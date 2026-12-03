"""Produce EX-013 self-qualification acceptance and sealed profile.

Self-review (owner п.312): expected labels are fixed from source-backed GtoPdb
seed cases before the classifier run. biological_accuracy_accepted stays false.
Live cutover / enrich activation remain EX-014/EX-015.

Pipeline integration uses a real isolated ``chembl_target`` shadow occurrence
over cached-bronze seed rows (ChEMBL live extract is not required). A
hand-written pipeline report is not accepted for seal.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import uuid
import zstandard as zstd
from pathlib import Path

from bioetl.infrastructure.adapters.iuphar import load_profile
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
from iuphar_target_class.pipeline_acceptance import SourceImport, VolumePlan
from iuphar_target_class.pipeline_io import BIOETL_TARGET_KERNEL_CSV_V1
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
ENTITY_YAML = REPO / "configs/entities/chembl/target.yaml"
LOCAL_ROOT = (REPO / "reports/local").resolve()
WORK_MARKER = ".ex013-self-qual-work"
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
BRONZE_DATE = "2026-12-03"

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

BRONZE_SEEDS = (
    {
        "target_chembl_id": "CHEMBL203",
        "pref_name": "EGFR",
        "target_type": "SINGLE PROTEIN",
        "organism": "Homo sapiens",
        "tax_id": 9606,
        "species_group_flag": False,
        "target_components": [
            {
                "accession": "P00533",
                "component_description": "EGFR",
                "component_id": 1,
                "component_type": "PROTEIN",
                "relationship": "SINGLE PROTEIN",
                "target_component_synonyms": [],
                "target_component_xrefs": [],
            }
        ],
        "cross_references": [],
    },
    {
        "target_chembl_id": "CHEMBL3891",
        "pref_name": "CTSL",
        "target_type": "SINGLE PROTEIN",
        "organism": "Homo sapiens",
        "tax_id": 9606,
        "species_group_flag": False,
        "target_components": [
            {
                "accession": "P07711",
                "component_description": "CTSL",
                "component_id": 2,
                "component_type": "PROTEIN",
                "relationship": "SINGLE PROTEIN",
                "target_component_synonyms": [],
                "target_component_xrefs": [],
            }
        ],
        "cross_references": [],
    },
    {
        "target_chembl_id": "CHEMBL4155",
        "pref_name": "ACAT1",
        "target_type": "SINGLE PROTEIN",
        "organism": "Homo sapiens",
        "tax_id": 9606,
        "species_group_flag": False,
        "target_components": [
            {
                "accession": "P24752",
                "component_description": "ACAT1",
                "component_id": 3,
                "component_type": "PROTEIN",
                "relationship": "SINGLE PROTEIN",
                "target_component_synonyms": [],
                "target_component_xrefs": [],
            }
        ],
        "cross_references": [],
    },
    {
        "target_chembl_id": "CHEMBL9999999",
        "pref_name": "CALM1",
        "target_type": "SINGLE PROTEIN",
        "organism": "Homo sapiens",
        "tax_id": 9606,
        "species_group_flag": False,
        "target_components": [],
        "cross_references": [],
    },
)

_ENRICH_BLOCK = """  target_classification:
    mode: enrich
    table_contract: "3.1.0"
    snapshot_manifest: configs/reference/iuphar/2026.3.1/profile.json
    snapshot_manifest_sha256: "b02152d8cce606caa43915f9039c2275b99a098861e52acf47643a128640dd15\""""


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(payload)
    tmp.replace(path)


def _prepare_work(work: Path) -> Path:
    """Allow deleting only marked directories under reports/local/."""
    resolved = work.resolve()
    try:
        resolved.relative_to(LOCAL_ROOT)
    except ValueError as exc:
        raise SystemExit(
            f"--work-dir must stay under {LOCAL_ROOT}: {resolved}"
        ) from exc
    if resolved == LOCAL_ROOT:
        raise SystemExit("--work-dir must be a subdirectory of reports/local")
    if resolved.exists():
        marker = resolved / WORK_MARKER
        if not marker.is_file():
            raise SystemExit(
                f"refusing to delete unmarked --work-dir {resolved}; "
                f"expected marker {WORK_MARKER}"
            )
        shutil.rmtree(resolved)
    resolved.mkdir(parents=True)
    (resolved / WORK_MARKER).write_text("ex013-self-qual\n", encoding="utf-8")
    return resolved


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


def _write_seed_bronze(work: Path) -> Path:
    bronze_root = work / "bronze"
    batch_dir = bronze_root / "chembl" / "target" / BRONZE_DATE
    batch_dir.mkdir(parents=True)
    batch_id = str(uuid.uuid4())
    body = (
        "\n".join(json.dumps(row, separators=(",", ":")) for row in BRONZE_SEEDS) + "\n"
    ).encode()
    batch_path = batch_dir / f"batch_{BRONZE_DATE}_{batch_id}.jsonl.zst"
    batch_path.write_bytes(zstd.ZstdCompressor(level=3).compress(body))
    meta = {
        "ingestion_ts": f"{BRONZE_DATE}T00:00:00+00:00",
        "run_id": str(uuid.uuid4()),
        "run_type": "full",
        "batch_id": batch_id,
        "record_count": len(BRONZE_SEEDS),
    }
    Path(str(batch_path) + ".meta.json").write_text(
        json.dumps(meta, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return bronze_root


def _shadow_yaml_block(profile_sha: str) -> str:
    return f"""  target_classification:
    mode: shadow
    table_contract: "3.0.0"
    snapshot_manifest: configs/reference/iuphar/extended-v1/publishable/profile.json
    snapshot_manifest_sha256: "{profile_sha}\""""


def _run_chembl_target_shadow(
    work: Path, *, bronze_root: Path, profile_sha: str
) -> tuple[Path, Path, Path, str]:
    """Run isolated chembl_target shadow; return proof, report, silver CSV, run_id."""
    data_dir = work / "pipeline-data"
    report_root = work / "pipeline-reports"
    data_dir.mkdir(parents=True)
    report_root.mkdir(parents=True)
    original = ENTITY_YAML.read_text(encoding="utf-8")
    if _ENRICH_BLOCK not in original:
        raise RuntimeError("chembl target.yaml enrich block not found for shadow patch")
    ENTITY_YAML.write_text(
        original.replace(_ENRICH_BLOCK, _shadow_yaml_block(profile_sha), 1),
        encoding="utf-8",
    )
    env = os.environ.copy()
    env["BIOETL_DATA_DIR"] = str(data_dir)
    env["BIOETL_REPORT_ROOT"] = str(report_root)
    try:
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "bioetl",
                "run",
                "--pipeline",
                "chembl_target",
                "--use-cached-bronze",
                "--cached-bronze-path",
                str(bronze_root),
                "--limit",
                str(len(BRONZE_SEEDS)),
                "--required-persistence-profile",
                "degraded_observable",
                "--no-health-server",
                "--no-control-plane-archive",
            ],
            cwd=REPO,
            env=env,
            check=False,
            capture_output=True,
            text=True,
        )
    finally:
        ENTITY_YAML.write_text(original, encoding="utf-8")
    (work / "shadow-run.stdout.log").write_text(completed.stdout, encoding="utf-8")
    (work / "shadow-run.stderr.log").write_text(completed.stderr, encoding="utf-8")
    if completed.returncode != 0:
        raise RuntimeError(
            "chembl_target shadow failed:\n"
            + completed.stdout[-4000:]
            + "\n"
            + completed.stderr[-4000:]
        )
    reports = sorted(
        (report_root / "pipeline" / "chembl_target").glob("*/pipeline-run-report.json")
    )
    if not reports:
        raise RuntimeError("chembl_target shadow produced no pipeline-run-report.json")
    report_path = reports[-1]
    run_id = report_path.parent.name
    report = json.loads(report_path.read_bytes())
    if report.get("identity", {}).get("status") != "success":
        raise RuntimeError(f"chembl_target shadow status is not success: {run_id}")
    observation = (report.get("observations") or {}).get("Target Classification") or {}
    if observation.get("verdict") != "OK":
        raise RuntimeError("Target Classification observation missing or not OK")
    proof = (
        data_dir
        / "output"
        / "control"
        / "target_classification"
        / run_id
        / "manifest.json"
    )
    if not proof.is_file():
        raise RuntimeError(f"missing pipeline evidence manifest: {proof}")
    silver = data_dir / "output" / "silver" / "chembl" / "target" / "chembl.target.csv"
    if not silver.is_file():
        raise RuntimeError(f"missing silver CSV from shadow run: {silver}")
    return proof, report_path, silver, run_id


def _silver_to_normalized_csv(silver: Path, destination: Path) -> None:
    with silver.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    if not rows:
        raise RuntimeError("silver CSV from shadow run is empty")
    keep = [
        key
        for key in rows[0]
        if not key.startswith("_") and key not in {"entity_id", "content_hash"}
    ]
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=keep, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row[key] for key in keep})


def _build_stage0(work: Path, silver: Path) -> tuple[Path, VolumePlan, object]:
    source = work / "normalized.csv"
    _silver_to_normalized_csv(silver, source)
    request = CohortExportRequest(
        source,
        sha256_file(source),
        CSV_SOURCE_FORMAT,
        NORMALIZED_TARGET_SCHEMA,
        "EX-013 self-qual Stage0 from chembl_target shadow silver",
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
        f"Passport {PASSPORT}; approval {APPROVAL}. "
        "Pipeline occurrence: isolated chembl_target shadow over cached-bronze seeds.",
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
        len(BRONZE_SEEDS),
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
    review = work / "self-review.txt"
    matrix = {
        category: {
            "status": "out_of_scope",
            "case_row_ids": [],
            "rationale": (
                "Not claimed by this bounded EX-013 self-qualification seed; "
                "no independent biological accuracy asserted"
            ),
            "source_references": [
                {"path": "self-review.txt", "sha256": sha256_file(review)}
            ],
        }
        for category in REQUIRED_REFERENCE_CATEGORIES
    }
    matrix["partial_direct"] = {
        "status": "real_reference",
        "case_row_ids": [
            "chembl.target:CHEMBL203",
            "chembl.target:CHEMBL3891",
            "chembl.target:CHEMBL4155",
        ],
        "rationale": "Source-backed UniProt anchors matched under family-only capability",
        "source_references": [
            {"path": "self-review.txt", "sha256": sha256_file(review)}
        ],
    }
    matrix["unmatched"] = {
        "status": "real_reference",
        "case_row_ids": ["chembl.target:CHEMBL9999999"],
        "rationale": "CALM1 negative control without UniProt remains source_unavailable",
        "source_references": [
            {"path": "self-review.txt", "sha256": sha256_file(review)}
        ],
    }
    cases = []
    for row_id, expected in EXPECTED.items():
        categories = list(expected["categories"])
        payload = {key: value for key, value in expected.items() if key != "categories"}
        cases.append(
            {
                "input_row_id": row_id,
                "categories": categories,
                "reference_status": "real_reference",
                "expected": payload,
                "source_references": [
                    {"path": "self-review.txt", "sha256": sha256_file(review)}
                ],
            }
        )
    document = {
        "artifact": "bioetl_iuphar_reference_cases",
        "schema_version": 2,
        "reviewer_reference": REVIEWER,
        "approval_reference": APPROVAL,
        "environment": "cursor-cloud-ex013-self-qual",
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
                "Pipeline occurrence is isolated chembl_target shadow over cached-bronze seeds",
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
    work = _prepare_work(args.work_dir)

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

    bronze_root = _write_seed_bronze(work)
    proof, report_path, silver, pipeline_run_id = _run_chembl_target_shadow(
        work, bronze_root=bronze_root, profile_sha=shadow_sha
    )
    manifest, plan, _export = _build_stage0(work, silver)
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
    shadow_path.unlink(missing_ok=True)
    sealed = load_profile(
        EXTENDED / "profile.json", profile_sha, require_acceptance=True
    )
    print(
        "PASS",
        f"acceptance={sha256_file(EXTENDED / 'acceptance.json')}",
        f"profile={profile_sha}",
        f"snapshot={snapshot_sha256}",
        f"pipeline_run_id={pipeline_run_id}",
        f"biological_accuracy_accepted={False}",
        f"scientific_status=bounded_reference_cases_only",
        f"loaded={sealed.snapshot.snapshot.snapshot_id}",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Produce EX-013 self-qualification acceptance and sealed final profile.

Self-review (owner п.312 / approval comment 7345175295): expected labels are
fixed from source-backed GtoPdb seed cases before the classifier run.
``biological_accuracy_accepted`` stays false. T01–T80 are bound as EXECUTED
engineering passport nodes. Live cutover / enrich activation remain EX-014/EX-015.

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
from pathlib import Path
from urllib.parse import unquote, urlparse

import zstandard as zstd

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
from bioetl.infrastructure.adapters.iuphar.snapshot_payload import build_snapshot_bundle
from bioetl.infrastructure.config.config_root import BIOETL_CONFIGS_ROOT_ENV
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
PROFILE_JSON = "profile.json"
ACCEPTANCE_JSON = "acceptance.json"
SELF_REVIEW_TXT = "self-review.txt"
COHORT_CSV = "export/cohort.csv"
SINGLE_PROTEIN = "SINGLE PROTEIN"
HOMO_SAPIENS = "Homo sapiens"
MATCHING_POLICY = "hgnc-uniprot-reviewed-target-class-v1"
BASE_PROFILE = REPO / "configs/reference/iuphar/2026.3.1" / PROFILE_JSON
EXTENDED = REPO / "configs/reference/iuphar/extended-v1"
PUBLISHABLE = EXTENDED / "publishable"
ENGINEERING = EXTENDED / "engineering-evidence"
LOCAL_ROOT = (REPO / "reports/local").resolve()
WORK_MARKER = ".ex013-self-qual-work"
APOA1_CHEMBL_ID = "CHEMBL5984"
APOA1_UNIPROT = "P02647"
APOA1_TAXON = "9606"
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


def _bronze_seed(
    *,
    target_chembl_id: str,
    pref_name: str,
    components: tuple[dict[str, object], ...] = (),
) -> dict[str, object]:
    return {
        "target_chembl_id": target_chembl_id,
        "pref_name": pref_name,
        "target_type": SINGLE_PROTEIN,
        "organism": HOMO_SAPIENS,
        "tax_id": 9606,
        "species_group_flag": False,
        "target_components": list(components),
        "cross_references": [],
    }


def _protein_component(
    *,
    accession: str,
    description: str,
    component_id: int,
) -> dict[str, object]:
    return {
        "accession": accession,
        "component_description": description,
        "component_id": component_id,
        "component_type": "PROTEIN",
        "relationship": SINGLE_PROTEIN,
        "target_component_synonyms": [],
        "target_component_xrefs": [],
    }


BRONZE_SEEDS = (
    _bronze_seed(
        target_chembl_id="CHEMBL203",
        pref_name="EGFR",
        components=(
            _protein_component(accession="P00533", description="EGFR", component_id=1),
        ),
    ),
    _bronze_seed(
        target_chembl_id="CHEMBL3891",
        pref_name="CTSL",
        components=(
            _protein_component(accession="P07711", description="CTSL", component_id=2),
        ),
    ),
    _bronze_seed(
        target_chembl_id="CHEMBL4155",
        pref_name="ACAT1",
        components=(
            _protein_component(accession="P24752", description="ACAT1", component_id=3),
        ),
    ),
    _bronze_seed(target_chembl_id="CHEMBL9999999", pref_name="CALM1"),
)

_ENRICH_BLOCK = f"""  target_classification:
    mode: enrich
    table_contract: "3.1.0"
    snapshot_manifest: configs/reference/iuphar/2026.3.1/{PROFILE_JSON}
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


def _correct_apoa1_reviewed_inputs(document: dict[str, object]) -> int:
    """Stop locking UniProt P02647 / CHEMBL5984 as reviewed Ion Channel."""
    classes = document.get("local_classes")
    if not isinstance(classes, list):
        raise RuntimeError("reviewed-inputs local_classes missing")
    changed = 0
    for row in classes:
        if not isinstance(row, dict):
            continue
        if (
            row.get("target_chembl_id") != APOA1_CHEMBL_ID
            or row.get("primary_uniprot") != APOA1_UNIPROT
            or row.get("taxon") != APOA1_TAXON
        ):
            continue
        row["effective_class"] = "Other Protein Target"
        row["review_reference"] = (
            "gold-class-decision-corrections.json#CHEMBL5984/P02647;"
            "prior=gold-class-decisions.csv@sha256:"
            "893461f1f25588f2f5b213413bce982283e0215db285fb2f33ca8607df8bba9a"
            "#CHEMBL5984/cluster;"
            "reason=UniProt P02647 is Apolipoprotein A-I, not Ion Channel"
        )
        changed += 1
    return changed


def _write_gold_class_corrections(destination: Path) -> None:
    payload = {
        "artifact": "bioetl_iuphar_gold_class_decision_corrections",
        "schema_version": 1,
        "note": (
            "gold-class-decisions.csv is referenced by SHA but not tracked "
            "in-tree; EX-013 corrections live here."
        ),
        "corrections": [
            {
                "target_chembl_id": APOA1_CHEMBL_ID,
                "taxon": APOA1_TAXON,
                "primary_uniprot": APOA1_UNIPROT,
                "prior_effective_class": "Ion Channel",
                "effective_class": "Other Protein Target",
                "prior_reference": (
                    "gold-class-decisions.csv@sha256:"
                    "893461f1f25588f2f5b213413bce982283e0215db285fb2f33ca8607df8bba9a"
                    "#CHEMBL5984/cluster"
                ),
                "rationale": (
                    "UniProt P02647 describes Apolipoprotein A-I "
                    "(apolipoprotein A1/A4/E family), not an ion channel."
                ),
                "applied_in": (
                    "configs/reference/iuphar/extended-v1/publishable/"
                    "reviewed-inputs.json"
                ),
            }
        ],
    }
    _atomic_write(
        destination / "gold-class-decision-corrections.json",
        (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode(),
    )


def _copy_publishable() -> str:
    """Republish 2026.3.1 under publishable with EX-013 reviewed-input corrections."""
    base = BASE_PROFILE.parent
    scratch = LOCAL_ROOT / "ex013-publishable-rebuild"
    if scratch.exists():
        shutil.rmtree(scratch)
    scratch.mkdir(parents=True)
    reviewed = json.loads((base / "reviewed-inputs.json").read_text(encoding="utf-8"))
    if _correct_apoa1_reviewed_inputs(reviewed) != 1:
        raise RuntimeError("expected exactly one CHEMBL5984/P02647 reviewed correction")
    reviewed_bytes = canonical_json_bytes(reviewed)
    reviewed_path = scratch / "reviewed-inputs.json"
    reviewed_path.write_bytes(reviewed_bytes)
    bundle_dir = scratch / "bundle"
    acquisition = base / "sources/acquisition/acquisition.json"
    coverage = base / "sources/coverage/coverage.json"
    build_snapshot_bundle(
        acquisition=acquisition,
        acquisition_sha256=sha256_file(acquisition),
        coverage=coverage,
        coverage_sha256=sha256_file(coverage),
        output_dir=bundle_dir,
        matching_policy_version=MATCHING_POLICY,
        reviewed_inputs=reviewed_path,
        reviewed_inputs_sha256=sha256(reviewed_bytes),
        supplemental_csv_dir=base / "sources/reviewed",
    )
    _write_gold_class_corrections(bundle_dir)
    replacement = PUBLISHABLE.with_name("publishable.next")
    if replacement.exists():
        shutil.rmtree(replacement)
    shutil.copytree(
        bundle_dir,
        replacement,
        ignore=shutil.ignore_patterns(PROFILE_JSON, ACCEPTANCE_JSON),
    )
    previous = None
    if PUBLISHABLE.exists():
        previous = PUBLISHABLE.with_name("publishable.prev")
        if previous.exists():
            shutil.rmtree(previous)
        PUBLISHABLE.rename(previous)
    try:
        replacement.rename(PUBLISHABLE)
    except Exception:
        if previous is not None and previous.exists() and not PUBLISHABLE.exists():
            previous.rename(PUBLISHABLE)
        raise
    if previous is not None and previous.exists():
        shutil.rmtree(previous)
    return sha256_file(PUBLISHABLE / "snapshot.json")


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
    snapshot_manifest: configs/reference/iuphar/extended-v1/publishable/{PROFILE_JSON}
    snapshot_manifest_sha256: "{profile_sha}\""""


def _symlink_or_raise(source: Path, dest: Path) -> None:
    dest.symlink_to(source.resolve())


def _write_shadow_target_yaml(source: Path, dest: Path, *, profile_sha: str) -> None:
    original = source.read_text(encoding="utf-8")
    if _ENRICH_BLOCK not in original:
        raise RuntimeError("chembl target.yaml enrich block not found for shadow patch")
    dest.write_text(
        original.replace(_ENRICH_BLOCK, _shadow_yaml_block(profile_sha), 1),
        encoding="utf-8",
    )


def _link_chembl_provider(
    provider: Path, provider_dest: Path, *, profile_sha: str
) -> None:
    provider_dest.mkdir()
    for entity in provider.iterdir():
        entity_dest = provider_dest / entity.name
        if entity.name == "target.yaml":
            _write_shadow_target_yaml(entity, entity_dest, profile_sha=profile_sha)
            continue
        _symlink_or_raise(entity, entity_dest)


def _link_entities_tree(entities: Path, dest: Path, *, profile_sha: str) -> None:
    dest.mkdir()
    for provider in entities.iterdir():
        provider_dest = dest / provider.name
        if provider.name == "chembl" and provider.is_dir():
            _link_chembl_provider(provider, provider_dest, profile_sha=profile_sha)
            continue
        _symlink_or_raise(provider, provider_dest)


def _build_shadow_configs_root(work: Path, *, profile_sha: str) -> Path:
    """Private configs overlay so shadow never mutates checkout-wide ENTITY_YAML."""
    shadow_root = work / "shadow-root"
    overlay = shadow_root / "configs"
    if overlay.exists():
        shutil.rmtree(overlay)
    overlay.mkdir(parents=True)
    repo_configs = REPO / "configs"
    for child in repo_configs.iterdir():
        dest = overlay / child.name
        if child.name == "entities":
            _link_entities_tree(child, dest, profile_sha=profile_sha)
            continue
        _symlink_or_raise(child, dest)
    return overlay


def _run_chembl_target_shadow(
    work: Path, *, bronze_root: Path, profile_sha: str
) -> tuple[Path, Path, Path, str]:
    """Run isolated chembl_target shadow; return proof, report, silver CSV, run_id."""
    data_dir = work / "pipeline-data"
    report_root = work / "pipeline-reports"
    data_dir.mkdir(parents=True)
    report_root.mkdir(parents=True)
    overlay = _build_shadow_configs_root(work, profile_sha=profile_sha)
    env = os.environ.copy()
    env["BIOETL_DATA_DIR"] = str(data_dir)
    env["BIOETL_REPORT_ROOT"] = str(report_root)
    env[BIOETL_CONFIGS_ROOT_ENV] = str(overlay)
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
    proof = work / SELF_REVIEW_TXT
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
            COHORT_CSV,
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
        Stage0MaterialV2(SELF_REVIEW_TXT, sha256_file(proof), "evidence", "text/plain"),
    )
    stage0_request = Stage0V2Request(
        "ex013-self-qual-seed",
        "Bounded EX-013 self-qualification seed cohort",
        "ex013-self-qual",
        materials,
        (
            ProvenanceClaim(
                "target_all",
                SELF_REVIEW_TXT,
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
        (COHORT_CSV,),
        len(BRONZE_SEEDS),
        "Bounded EX-013 self-qualification seed cohort",
        "ex013-self-qual",
        (SourceImport(COHORT_CSV, BIOETL_TARGET_KERNEL_CSV_V1, "protein"),),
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
    review = work / SELF_REVIEW_TXT
    review_ref = {"path": SELF_REVIEW_TXT, "sha256": sha256_file(review)}
    matrix = {
        category: {
            "status": "out_of_scope",
            "case_row_ids": [],
            "rationale": (
                "Not claimed by this bounded EX-013 self-qualification seed; "
                "no independent biological accuracy asserted"
            ),
            "source_references": [review_ref],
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
        "source_references": [review_ref],
    }
    matrix["unmatched"] = {
        "status": "real_reference",
        "case_row_ids": ["chembl.target:CHEMBL9999999"],
        "rationale": "CALM1 negative control without UniProt remains source_unavailable",
        "source_references": [review_ref],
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
                "source_references": [review_ref],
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


def _file_uri(path: Path) -> str:
    return path.resolve().as_uri()


def _path_from_file_uri(uri: str) -> Path:
    parsed = urlparse(uri)
    if parsed.scheme != "file":
        raise ValueError(f"unsupported artifact URI scheme: {uri}")
    return Path(unquote(parsed.path))


def _safe_proof_name(kind: object, index: int, digest: str, suffix: str) -> str:
    raw = str(kind or f"artifact-{index}")
    safe_kind = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in raw)
    return f"{index:04d}-{safe_kind}-{digest[:16]}{suffix}"


def _persist_receipt_artifacts(
    acceptance: dict[str, object],
    *,
    staging_proofs_dir: Path,
    final_proofs_dir: Path,
) -> dict[str, object]:
    """Copy wipeable work artifacts into durable proofs and rewrite receipt URIs."""
    staging_proofs_dir.mkdir(parents=True, exist_ok=True)
    rewritten: list[dict[str, object]] = []
    references = acceptance.get("artifact_references")
    if not isinstance(references, list):
        raise RuntimeError("acceptance missing artifact_references")
    for index, item in enumerate(references):
        if not isinstance(item, dict):
            raise RuntimeError("artifact_references entry must be an object")
        uri = item.get("immutable_uri")
        digest = item.get("sha256")
        kind = item.get("kind")
        if not isinstance(uri, str) or not isinstance(digest, str):
            raise RuntimeError("artifact_references require immutable_uri and sha256")
        source = _path_from_file_uri(uri)
        if not source.is_file():
            raise RuntimeError(f"missing receipt dependency: {source}")
        actual = sha256_file(source)
        if actual != digest:
            raise RuntimeError(
                f"receipt dependency digest mismatch for {source}: {actual} != {digest}"
            )
        name = _safe_proof_name(kind, index, digest, source.suffix)
        staging_destination = staging_proofs_dir / name
        final_destination = final_proofs_dir / name
        shutil.copy2(source, staging_destination)
        if sha256_file(staging_destination) != digest:
            raise RuntimeError(f"failed to persist receipt dependency: {source}")
        rewritten.append(
            {
                "immutable_uri": _file_uri(final_destination),
                "kind": kind,
                "sha256": digest,
            }
        )
    updated = dict(acceptance)
    updated["artifact_references"] = rewritten
    updated["final_profile_sealed"] = True
    updated["engineering_evidence_only"] = False
    updated["scope_note"] = (
        "Owner-approved EX-013 self-qualification (п.312): four seed rows + "
        "T01–T80 EXECUTED engineering passport; biological_accuracy_accepted=false"
    )
    return updated


def _seal(snapshot_sha256: str, acceptance_path: Path) -> str:
    """Write sealed extended-v1 acceptance.json + profile.json."""
    acceptance_sha = sha256_file(acceptance_path)
    target_acceptance = EXTENDED / ACCEPTANCE_JSON
    _atomic_write(target_acceptance, acceptance_path.read_bytes())
    profile = {
        "artifact": "bioetl_iuphar_profile",
        "schema_version": 2,
        "snapshot": {
            "path": "publishable/snapshot.json",
            "sha256": snapshot_sha256,
        },
        "acceptance": {
            "path": ACCEPTANCE_JSON,
            "sha256": acceptance_sha,
        },
        "normalization_version": "bioetl-iuphar-input-v1",
        "rules_version": "local-rules-2026.11.23",
        "classification_schema_version": "3.1.0",
        "matching_policy_version": MATCHING_POLICY,
    }
    payload = canonical_json_bytes(profile)
    _atomic_write(EXTENDED / PROFILE_JSON, payload)
    return sha256(payload)


def _publish_engineering_evidence(
    *,
    snapshot_sha256: str,
    acceptance_path: Path,
    pipeline_run_id: str,
    profile_sha: str,
) -> str:
    """Atomically publish durable proofs alongside the sealed final profile."""
    acceptance = json.loads(acceptance_path.read_text(encoding="utf-8"))
    staging = ENGINEERING.with_name("engineering-evidence.next")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    durable = _persist_receipt_artifacts(
        acceptance,
        staging_proofs_dir=staging / "proofs",
        final_proofs_dir=ENGINEERING / "proofs",
    )
    acceptance_bytes = canonical_json_bytes(durable)
    _atomic_write(staging / ACCEPTANCE_JSON, acceptance_bytes)
    meta = {
        "artifact": "bioetl_iuphar_ex013_engineering_evidence",
        "schema_version": 1,
        "final_profile_sealed": True,
        "biological_accuracy_accepted": False,
        "snapshot_sha256": snapshot_sha256,
        "acceptance_sha256": sha256(acceptance_bytes),
        "profile_sha256": profile_sha,
        "pipeline_run_id": pipeline_run_id,
        "approval_reference": APPROVAL,
        "passport_reference": PASSPORT,
        "limitations": [
            "Four seed rows for biological reference cases; "
            "biological_accuracy_accepted remains false",
            "T01–T80 covered as EXECUTED engineering passport nodes",
            "Method admission / min_support strata not claimed as biological PASS",
            "Live enrich activation deferred to EX-014/EX-015",
        ],
    }
    _atomic_write(staging / "meta.json", canonical_json_bytes(meta))
    readme = (
        "# EX-013 engineering evidence\n\n"
        "Durable proofs for the sealed EX-013 self-qualification receipt.\n"
        "Final `extended-v1/profile.json` + `acceptance.json` are sealed under "
        "owner approval п.312 with `biological_accuracy_accepted=false`.\n"
    )
    _atomic_write(staging / "README.md", readme.encode("utf-8"))

    previous = None
    if ENGINEERING.exists():
        previous = ENGINEERING.with_name("engineering-evidence.prev")
        if previous.exists():
            shutil.rmtree(previous)
        ENGINEERING.rename(previous)
    try:
        staging.rename(ENGINEERING)
    except Exception:
        if previous is not None and previous.exists() and not ENGINEERING.exists():
            previous.rename(ENGINEERING)
        raise
    if previous is not None and previous.exists():
        shutil.rmtree(previous)
    return sha256(acceptance_bytes)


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
        "matching_policy_version": MATCHING_POLICY,
    }
    shadow_path = PUBLISHABLE / PROFILE_JSON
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
        shadow_path.unlink(missing_ok=True)
        return 2
    # Persist wipeable work proofs first; seal against the durable acceptance bytes.
    acceptance_sha = _publish_engineering_evidence(
        snapshot_sha256=snapshot_sha256,
        acceptance_path=output / ACCEPTANCE_JSON,
        pipeline_run_id=pipeline_run_id,
        profile_sha="pending",
    )
    profile_sha = _seal(snapshot_sha256, ENGINEERING / ACCEPTANCE_JSON)
    # Refresh meta with the real sealed profile digest.
    meta_path = ENGINEERING / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["profile_sha256"] = profile_sha
    meta["acceptance_sha256"] = sha256_file(EXTENDED / ACCEPTANCE_JSON)
    _atomic_write(meta_path, canonical_json_bytes(meta))
    shadow_path.unlink(missing_ok=True)
    sealed = load_profile(EXTENDED / PROFILE_JSON, profile_sha, require_acceptance=True)
    print(
        "PASS",
        f"acceptance={sha256_file(EXTENDED / ACCEPTANCE_JSON)}",
        f"profile={profile_sha}",
        f"engineering_acceptance={acceptance_sha}",
        f"snapshot={snapshot_sha256}",
        f"pipeline_run_id={pipeline_run_id}",
        f"biological_accuracy_accepted={False}",
        "final_profile_sealed=True",
        "scientific_status=bounded_reference_cases_only",
        f"loaded={sealed.snapshot.snapshot.snapshot_id}",
        f"evidence_dir={ENGINEERING}",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

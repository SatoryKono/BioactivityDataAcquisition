"""Reference acceptance must execute real logic and reject unbound receipts."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from iuphar_target_class.identifier_roles import (
    EXTENDED_POLICY_VERSION,
    MATCHING_POLICY_VERSION,
)
from iuphar_target_class.integration_acceptance import (
    CHECKS,
    IntegrationAcceptanceRequest,
    run_integration_acceptance,
    verify_pipeline_proof,
    _check_cases,
    _check_evidence,
    _check_reference_case,
    _require_canonical_imports,
    _verified_labels,
)
from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.models import ProviderAnnotation, RawTargetRow, RunProvenance
from iuphar_target_class.pipeline import IndexedSnapshot, classify_batch
from iuphar_target_class.pipeline_io import (
    read_bioetl_target_kernel_csv_v1,
    render_batch,
)
from iuphar_target_class.pipeline_proof import (
    PipelineExecutionBinding,
    _bind_executed_cohort,
    _bind_semantics,
    _classification_input_projection,
    execution_semantics,
)
from iuphar_target_class.policy import LOCAL_CATALOG_VERSION
from iuphar_target_class.stage0.io import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_file,
)
from tests.unit.infrastructure.adapters.iuphar.test_extended_snapshot_candidate import (
    candidate_inputs as candidate_inputs,
)

pytestmark = pytest.mark.unit


def _write(path, document):
    path.write_bytes(canonical_json_bytes(document))
    return sha256_file(path)


@pytest.mark.parametrize("defect", ["wrong_run", "wrong_table_run", "duplicate"])
def test_reference_acceptance_rejects_evidence_from_another_run_or_duplicate(
    acceptance_inputs, defect
):
    request, snapshot = acceptance_inputs
    batch = classify_batch(
        (RawTargetRow("r1", {"uniprot": "P12345", "organism": "9606"}, "protein"),),
        snapshot=snapshot,
        provenance=request.provenance,
        run_id="reference-fixture",
    )
    row = batch.rows[0]
    assert row.evidence.records
    _check_evidence(batch, "reference-fixture")
    records = row.evidence.records
    if defect == "wrong_run":
        records = (replace(records[0], run_id="other-run"), *records[1:])
    elif defect == "duplicate":
        records = (*records, records[0])
    table = replace(row.evidence, records=records)
    if defect == "wrong_table_run":
        table = replace(table, run_id="other-run")
    mutated = replace(batch, rows=(replace(row, evidence=table),))
    with pytest.raises(AssertionError, match="another run|duplicate"):
        _check_evidence(mutated, "reference-fixture")


@pytest.mark.parametrize("codes", [[], ["conflicting_sources"]])
def test_reference_conflict_codes_compare_json_collections(
    tmp_path, acceptance_inputs, codes
):
    request, snapshot = acceptance_inputs
    batch = classify_batch(
        (
            RawTargetRow(
                "r1",
                {"target_id": "1", "uniprot": "P12345", "organism": "9606"},
                "protein",
            ),
        ),
        snapshot=snapshot,
        provenance=request.provenance,
        run_id="reference-fixture",
    )
    source = tmp_path / "reviewed-source.json"
    source.write_bytes(b"reviewed source")
    case = {
        "input_row_id": "r1",
        "source_references": [{"path": source.name, "sha256": sha256_file(source)}],
        "expected": {"conflict_codes": codes},
    }
    actual = replace(batch.rows[0].result, conflict_codes=tuple(codes))
    assert actual.conflict_codes == tuple(codes)
    _check_reference_case(case, actual, tmp_path, frozenset({"conflict_codes"}))


def test_classification_input_projection_ignores_csv_transport_metadata():
    csv_side = {
        "target_id": "1",
        "uniprot": "",
        "organism": "9606",
        "import_profile": "bioetl_target_kernel_csv_v1",
        "source_path": "source.csv",
        "source_sha256": "a" * 64,
        "source_record": "1",
    }
    runtime_side = {"target_id": "1", "uniprot": None, "organism": "9606"}
    assert _classification_input_projection(
        csv_side
    ) == _classification_input_projection(runtime_side)
    assert "import_profile" not in _classification_input_projection(csv_side)


def test_classification_input_projection_equates_null_and_absent_business_fields():
    silver_side = {
        "target_id": "1",
        "organism": "9606",
        "source_business_data": json.dumps(
            {"target_id": "CHEMBL1", "protein_classifications": None},
            separators=(",", ":"),
            sort_keys=True,
        ),
    }
    runtime_side = {
        "target_id": "1",
        "organism": "9606",
        "source_business_data": json.dumps(
            {"target_id": "CHEMBL1"},
            separators=(",", ":"),
            sort_keys=True,
        ),
    }
    assert _classification_input_projection(
        silver_side
    ) == _classification_input_projection(runtime_side)
    projected = _classification_input_projection(silver_side)
    assert "protein_classifications" not in json.loads(
        projected["source_business_data"]
    )


def test_extended_pipeline_proof_rejects_wrong_match_method(acceptance_inputs):
    from iuphar_target_class.integration_acceptance import (
        _admit_acceptance_cohort,
        _execution_bindings,
    )

    request, snapshot = acceptance_inputs
    cohort = _admit_acceptance_cohort(request, snapshot, _verified_labels(request))
    batch = classify_batch(
        cohort.rows,
        snapshot=snapshot,
        provenance=request.provenance,
        run_id="fixture",
    )
    semantic = _execution_bindings(cohort, batch, extended=True)[0].semantic
    stored = dict(semantic)
    _bind_semantics(stored, semantic)
    stored["match_method"] = ["wrong_method"]
    with pytest.raises(ValueError, match="pipeline proof result differs"):
        _bind_semantics(stored, semantic)


def test_extended_pipeline_proof_accepts_not_applicable_without_extended_fields(
    acceptance_inputs,
):
    raw = {"target_type": "unsupported"}
    row = {"status": "not_applicable", "reason": "unsupported", "raw_fields": raw}
    request, snapshot = acceptance_inputs
    batch = classify_batch(
        (RawTargetRow("r1", {"uniprot": "P12345", "organism": "9606"}, "protein"),),
        snapshot=snapshot,
        provenance=request.provenance,
        run_id="fixture",
    )
    semantic = dict.fromkeys(execution_semantics(batch.rows[0].result, extended=True))
    semantic.update(status="not_applicable", reason="unsupported")
    found = {"r1": {"classification.json": canonical_json_bytes([row])}}
    _bind_executed_cohort(found, (PipelineExecutionBinding("r1", raw, semantic),))
    row["reason"] = "wrong"
    found["r1"]["classification.json"] = canonical_json_bytes([row])
    with pytest.raises(ValueError, match="eligibility differs"):
        _bind_executed_cohort(found, (PipelineExecutionBinding("r1", raw, semantic),))


def test_stale_pipeline_proof_rejects_changed_cohort_semantics(acceptance_inputs):
    request, snapshot = acceptance_inputs
    changed = RawTargetRow(
        "r1",
        {"target_id": "1", "uniprot": "P00000", "organism": "9606"},
        "protein",
    )
    batch = classify_batch(
        (changed,),
        snapshot=snapshot,
        provenance=request.provenance,
        run_id="reference-fixture",
    )
    assert batch.rows[0].result.iuphar_class is None
    with pytest.raises(ValueError, match="admitted"):
        verify_pipeline_proof(
            request.pipeline_proof,
            request.snapshot_manifest_sha256,
            request.pipeline_report,
            provenance=request.provenance,
            expected_execution=(
                PipelineExecutionBinding(
                    changed.input_row_id,
                    changed.fields,
                    execution_semantics(batch.rows[0].result),
                ),
            ),
        )


def test_pipeline_proof_for_another_cohort_is_rejected(acceptance_inputs):
    request, _ = acceptance_inputs
    with pytest.raises(ValueError, match="another admitted cohort"):
        verify_pipeline_proof(
            request.pipeline_proof,
            request.snapshot_manifest_sha256,
            request.pipeline_report,
            provenance=request.provenance,
            expected_row_ids=("another-row",),
        )


@pytest.fixture
def acceptance_inputs(tmp_path):
    """Explicitly synthetic contract inputs, never a biological reference set."""
    raw = canonical_json_bytes({"targetId": 1, "type": "gpcr"}).decode()
    snapshot = IndexedSnapshot.build(
        snapshot_id="synthetic-fixture",
        mapping_version="synthetic-mapping",
        complete=True,
        catalog=(
            CatalogTarget("1", ("P12345",), None, None, "9606", ("Fixture",), ()),
        ),
        annotations={
            "1": ProviderAnnotation(
                "1", "gpcr", (), sha256_bytes(raw.encode()), "9606", raw
            )
        },
        family_nodes=(),
        type_to_class={"gpcr": "Receptor"},
        family_to_class={},
    )
    content = b"input_row_id,target_kind,target_chembl_id,target_id,uniprot,organism,name\nr1,protein,CHEMBL1,1,P12345,9606,Fixture\n"
    (tmp_path / "frozen.csv").write_bytes(content)
    names = (
        "content_checks.csv",
        "m_code_versions.csv",
        "provenance_map.csv",
        "stage_report.json",
    )
    hashes = {}
    for name in names:
        (tmp_path / name).write_bytes(b"synthetic test artifact")
        hashes[name] = sha256_file(tmp_path / name)
    stage0 = tmp_path / "stage0.json"
    stage0_hash = _write(
        stage0,
        {
            "artifact": "stage0_manifest",
            "stage": "0",
            "artifact_sha256": hashes,
            "copies": [
                {
                    "source_path": "source.csv",
                    "copy_path": "frozen.csv",
                    "sha256": sha256_bytes(content),
                    "byte_count": len(content),
                }
            ],
        },
    )
    (tmp_path / "review.txt").write_text(
        "Synthetic test expected Receptor", encoding="utf-8"
    )
    labels = tmp_path / "labels.json"
    labels_hash = _write(
        labels,
        {
            "artifact": "bioetl_iuphar_reference_cases",
            "schema_version": 1,
            "reviewer_reference": "synthetic contract test only",
            "approval_reference": "synthetic contract test only",
            "environment": "unit-test",
            "snapshot_manifest_sha256": "a" * 64,
            "stage0_manifest_sha256": stage0_hash,
            "selected_source_paths": ["source.csv"],
            "expected_rows": 1,
            "source_imports": [
                {
                    "source_path": "source.csv",
                    "format_version": "bioetl_target_kernel_csv_v1",
                    "target_kind": "protein",
                }
            ],
            "cases": [
                {
                    "input_row_id": "r1",
                    "expected": {"iuphar_class": "Receptor", "matched_target_id": "1"},
                    "source_references": [
                        {
                            "path": "review.txt",
                            "sha256": sha256_file(tmp_path / "review.txt"),
                        }
                    ],
                }
            ],
        },
    )
    provenance = RunProvenance(
        "synthetic-fixture",
        "bioetl-iuphar-input-v1",
        LOCAL_CATALOG_VERSION,
        "3.1.0",
        "frozen",
        "frozen",
        matching_policy_version=MATCHING_POLICY_VERSION,
    )
    proof = _stored_proof(tmp_path, snapshot, provenance)
    report = tmp_path / "pipeline-report.json"
    proof_document = json.loads(proof.read_bytes())
    _write(
        report,
        {
            "schema_version": "pipeline_run_report_v2",
            "identity": {
                "pipeline": "chembl_target",
                "run_id": "pipeline-fixture",
                "status": "success",
            },
            "observations": {
                "Target Classification": {
                    "verdict": "OK",
                    "reason": "verified_target_classification_evidence",
                    "facts": {
                        **{
                            key: value
                            for key, value in proof_document.items()
                            if key
                            in {
                                "run_id",
                                "mode",
                                "snapshot_manifest_sha256",
                                "profile_sha256",
                                "normalization_version",
                                "rules_version",
                                "classification_schema_version",
                                "matching_policy_version",
                                "row_count",
                            }
                        },
                        "evidence_manifest_uri": proof.as_uri(),
                        "evidence_manifest_sha256": sha256_file(proof),
                    },
                }
            },
        },
    )
    request = IntegrationAcceptanceRequest(
        stage0,
        labels,
        labels_hash,
        "a" * 64,
        provenance,
        "reference-fixture",
        proof,
        report,
        species_taxon_ids=frozenset({"9606"}),
    )
    return request, snapshot


def _stored_proof(
    tmp_path,
    snapshot,
    provenance,
    row_id="r1",
    *,
    rows=None,
    snapshot_sha256="a" * 64,
    profile_sha256="b" * 64,
    extended_reference=None,
    mode="shadow",
):
    """Use actual kernel outputs and the actual persistence/finalization path."""
    from bioetl.domain.entities.target_classification_boundary import (
        TargetClassificationArtifact,
        TargetClassificationResult,
    )
    from bioetl.infrastructure.adapters.iuphar import (
        LocalTargetClassificationEvidenceStore,
    )

    run_id = "pipeline-fixture"
    if rows is None:
        rows = read_bioetl_target_kernel_csv_v1(
            (tmp_path / "frozen.csv").read_bytes(),
            source_path="source.csv",
            target_kind="protein",
        )
    assert tuple(row.input_row_id for row in rows) == (row_id,)
    batch = classify_batch(
        rows,
        snapshot=snapshot,
        provenance=provenance,
        run_id=run_id,
        extended_reference=extended_reference,
        require_extended_reference=extended_reference is not None,
    )
    store = LocalTargetClassificationEvidenceStore(
        tmp_path / "actual-store",
        mode=mode,
        snapshot_manifest_sha256=snapshot_sha256,
        profile_sha256=profile_sha256,
        normalization_version=provenance.normalization_version,
        rules_version=provenance.rules_version,
        classification_schema_version=provenance.schema_version,
        matching_policy_version=provenance.matching_policy_version,
    )
    result = TargetClassificationResult(
        row_id,
        {"target_class_profile_sha256": profile_sha256},
        tuple(
            TargetClassificationArtifact(name, raw)
            for name, raw in render_batch(
                batch,
                output_version="3.3.0" if extended_reference is not None else "3.1.0",
                extended_reference=extended_reference,
            ).items()
        ),
    )
    store.publish_result(result, run_id=run_id, batch_id="batch-0")
    store.finalize_run(run_id=run_id, expected_row_ids=(row_id,))
    return tmp_path / "actual-store" / run_id / "manifest.json"


def test_acceptance_executes_references_and_keeps_accuracy_unaccepted(
    tmp_path, acceptance_inputs
):
    request, snapshot = acceptance_inputs
    report = run_integration_acceptance(
        request, snapshot=snapshot, output_dir=tmp_path / "result"
    )
    assert report["status"] == "PASS"
    assert report["checks"] == dict.fromkeys(CHECKS, "PASS")
    assert report["biological_accuracy_accepted"] is False
    assert report["reference_cases_accepted"] is True
    assert "reference_bundle_sha256" not in report
    assert "qualification_mode" not in report
    assert len(report["output_sha256"]) == 6
    assert (tmp_path / "result/execution-config.json").exists()
    from bioetl.infrastructure.adapters.iuphar import validate_acceptance_receipt

    validate_acceptance_receipt(
        report, snapshot_manifest_sha256=request.snapshot_manifest_sha256
    )


def test_acceptance_keeps_external_inputs_and_output(
    tmp_path, acceptance_inputs, monkeypatch
):
    request, snapshot = acceptance_inputs
    cwd = tmp_path / "separate-working-directory"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    output = tmp_path / "external-result"
    assert not request.stage0_manifest.is_relative_to(cwd)
    assert not request.expected_labels.is_relative_to(cwd)
    assert not output.is_relative_to(cwd)

    report = run_integration_acceptance(request, snapshot=snapshot, output_dir=output)

    assert report["status"] == "PASS"
    assert report["checks"] == dict.fromkeys(CHECKS, "PASS")
    assert (output / "execution-config.json").is_file()
    from bioetl.infrastructure.adapters.iuphar import validate_acceptance_receipt

    validate_acceptance_receipt(
        report, snapshot_manifest_sha256=request.snapshot_manifest_sha256
    )


def test_unversioned_species_names_cannot_enter_reference_acceptance(
    tmp_path, acceptance_inputs
):
    request, snapshot = acceptance_inputs
    labels = json.loads(request.expected_labels.read_bytes())
    labels.pop("source_imports")
    request = replace(
        request, expected_labels_sha256=_write(request.expected_labels, labels)
    )
    report = run_integration_acceptance(
        request, snapshot=snapshot, output_dir=tmp_path / "result"
    )
    assert report["status"] == "BLOCKED_INPUT"
    assert "canonical TaxID" in report["reason"]


def test_extended_canonical_import_requires_versioned_reference_spec(acceptance_inputs):
    request, _ = acceptance_inputs
    spec = _verified_labels(request)
    spec["source_imports"][0]["format_version"] = "bioetl_target_kernel_csv_v2"
    with pytest.raises(ValueError, match="canonical TaxID"):
        _require_canonical_imports(spec)
    spec["schema_version"] = 2
    _require_canonical_imports(spec)
    spec["source_imports"][0]["target_kind"] = "complex"
    with pytest.raises(ValueError, match="canonical TaxID"):
        _require_canonical_imports(spec)


def test_extended_reference_checks_result_fields_and_row_methods(
    tmp_path, acceptance_inputs
):
    request, snapshot = acceptance_inputs
    batch = classify_batch(
        (RawTargetRow("r1", {"uniprot": "P12345", "organism": "9606"}, "protein"),),
        snapshot=snapshot,
        provenance=request.provenance,
        run_id="reference-fixture",
    )
    source = tmp_path / "source.json"
    source.write_bytes(b"independent synthetic source")
    row = batch.rows[0]
    result = replace(
        row.result,
        iuphar_family_id="320",
        iuphar_family_name="family",
        iuphar_type_name="type",
        iuphar_type_index="1-02",
        family_scope="target",
        type_scope="target",
    )
    batch = replace(
        batch, rows=(replace(row, result=result, match_methods=("ensembl_gene",)),)
    )
    spec = _verified_labels(request)
    spec["schema_version"] = 3
    spec["cases"] = [
        {
            "input_row_id": "r1",
            "source_references": [{"path": source.name, "sha256": sha256_file(source)}],
            "expected": {
                "iuphar_family_id": "320",
                "iuphar_family_name": "family",
                "iuphar_type_name": "type",
                "iuphar_type_index": "1-02",
                "family_scope": "target",
                "type_scope": "target",
                "match_methods": ["ensembl_gene"],
            },
        }
    ]
    _check_cases(batch, spec, tmp_path)
    for field in spec["cases"][0]["expected"]:
        expected = spec["cases"][0]["expected"]
        original = expected[field]
        expected[field] = ["wrong"] if field == "match_methods" else "wrong"
        with pytest.raises(AssertionError, match=field):
            _check_cases(batch, spec, tmp_path)
        expected[field] = original
    spec["schema_version"] = 2
    with pytest.raises(ValueError, match="reviewed source proof"):
        _check_cases(batch, spec, tmp_path)


def test_schema3_public_path_requires_extended_reference(tmp_path, acceptance_inputs):
    request, snapshot = acceptance_inputs
    labels = json.loads(request.expected_labels.read_bytes())
    labels["schema_version"] = 3
    request = replace(
        request, expected_labels_sha256=_write(request.expected_labels, labels)
    )
    report = run_integration_acceptance(
        request, snapshot=snapshot, output_dir=tmp_path / "schema3-missing-ref"
    )
    assert report["status"] == "BLOCKED_INPUT"
    assert "extended reference" in str(report.get("reason", "")).lower()


@pytest.fixture(params=["flag", "policy"])
def extended_request(request, acceptance_inputs):
    base, snapshot = acceptance_inputs
    if request.param == "flag":
        base = replace(base, require_extended_reference=True)
    else:
        base = replace(
            base,
            provenance=replace(
                base.provenance, matching_policy_version=EXTENDED_POLICY_VERSION
            ),
        )
    return base, snapshot


def test_extended_acceptance_rejects_legacy_reference_schema(
    tmp_path, extended_request
):
    request, snapshot = extended_request
    report = run_integration_acceptance(
        request, snapshot=snapshot, output_dir=tmp_path / "legacy-reference"
    )
    assert report["status"] == "BLOCKED_INPUT"
    assert "reference schema 3" in str(report.get("reason", ""))


def test_extended_producer_checks_match_adapter_contract():
    from bioetl.infrastructure.adapters.iuphar.snapshot_models import (
        EXTENDED_PROFILE_VERSIONS,
        acceptance_contract,
    )
    from iuphar_target_class.integration_acceptance import EXTENDED_CHECKS

    contract = acceptance_contract(2, EXTENDED_PROFILE_VERSIONS)
    assert set(CHECKS) | set(EXTENDED_CHECKS) == contract.required_checks


def test_extended_acceptance_cannot_report_pass_without_extended_checks(
    tmp_path, extended_request, monkeypatch
):
    from iuphar_target_class import integration_acceptance

    request, snapshot = extended_request

    def bounded_pass(_request, _snapshot, _output, _clock, receipt, checks):
        checks.update(dict.fromkeys(CHECKS, "PASS"))
        receipt.update(status="PASS", reference_cases_accepted=True)

    monkeypatch.setattr(integration_acceptance, "_execute_acceptance", bounded_pass)
    report = run_integration_acceptance(
        request,
        snapshot=snapshot,
        output_dir=tmp_path / "extended-incomplete",
    )
    assert report["status"] == "BLOCKED_INPUT"
    assert report["reference_cases_accepted"] is True
    assert report["biological_accuracy_accepted"] is False
    assert all(
        report["checks"][name] == "NOT_RUN"
        for name in (
            "coverage_exclusions",
            "method_specific_scope",
            "reference_semantic_schema",
            "extended_reference",
        )
    )
    assert "extended qualification" in report["reason"]
    assert "approved method/scope strata" in report["reason"]
    assert "exclusion and denominator rules" in report["reason"]
    assert "source-bound adjudications" in report["reason"]
    assert (
        json.loads((tmp_path / "extended-incomplete/acceptance.json").read_bytes())
        == report
    )


@pytest.mark.parametrize("defect", ["missing", "extra", "duplicate", "non_string"])
def test_extended_acceptance_rejects_incomplete_capabilities(
    tmp_path, acceptance_inputs, monkeypatch, defect
):
    from iuphar_target_class import integration_acceptance
    from iuphar_target_class.identifier_roles import EXTENDED_POLICY_CAPABILITIES

    request, snapshot = acceptance_inputs
    capabilities: list[object] = sorted(EXTENDED_POLICY_CAPABILITIES)
    if defect == "missing":
        capabilities.pop()
    elif defect == "extra":
        capabilities.append("unqualified")
    elif defect == "duplicate":
        capabilities.append(capabilities[0])
    else:
        capabilities.append(None)

    def bounded_pass(_request, _snapshot, _output, _clock, receipt, checks):
        checks.update(
            dict.fromkeys((*CHECKS, *integration_acceptance.EXTENDED_CHECKS), "PASS")
        )
        receipt.update(status="PASS", capabilities=capabilities)

    monkeypatch.setattr(integration_acceptance, "_execute_acceptance", bounded_pass)
    report = run_integration_acceptance(
        replace(request, require_extended_reference=True),
        snapshot=snapshot,
        output_dir=tmp_path / "bad-capabilities",
    )
    assert report["status"] == "BLOCKED_INPUT"
    assert "extended qualification" in report["reason"]


@pytest.mark.parametrize("mismatch", ["snapshot", "digest", "catalog"])
def test_extended_acceptance_rejects_unbound_reference(
    tmp_path, extended_request, mismatch
):
    from iuphar_target_class.reference_annotations import ExactScopeReference
    from iuphar_target_class.reference_catalog import Limits, ReferenceCatalog

    request, snapshot = extended_request
    labels = json.loads(request.expected_labels.read_bytes())
    labels["schema_version"] = 3
    catalog = ReferenceCatalog((), (), (), (), (), (), Limits(20, 20))
    reference = ExactScopeReference(
        "other" if mismatch == "snapshot" else snapshot.snapshot_id,
        "other" if mismatch == "digest" else request.snapshot_manifest_sha256,
        catalog,
        (),
    )
    snapshot = replace(
        snapshot, reference_catalog=None if mismatch == "catalog" else catalog
    )
    request = replace(
        request,
        expected_labels_sha256=_write(request.expected_labels, labels),
        extended_reference=reference,
    )
    report = run_integration_acceptance(
        request, snapshot=snapshot, output_dir=tmp_path / "unbound-reference"
    )
    assert report["status"] == "BLOCKED_INPUT"
    assert "not bound to the candidate snapshot" in str(report.get("reason", ""))
    assert report["checks"]["extended_reference"] == "NOT_RUN"


@pytest.fixture
def production_v33_profile(tmp_path, candidate_inputs):
    """Real candidate-backed profile graph using synthetic, non-approval inputs."""
    from bioetl.infrastructure.adapters.iuphar import (
        load_extended_candidate,
        load_profile,
    )
    from bioetl.infrastructure.adapters.iuphar.snapshot_models import (
        EXTENDED_PROFILE_VERSIONS,
    )
    from bioetl.infrastructure.adapters.iuphar.snapshot_payload import (
        compile_extended_snapshot_bundle,
        publish_extended_snapshot_bundle,
    )

    evidence, kwargs = candidate_inputs
    review = json.loads(kwargs["reviewed_inputs"])
    review.update(schema_version=3, family_definitions=[], type_pairs=[])
    kwargs["reviewed_inputs"] = canonical_json_bytes(review)
    policy = json.loads(kwargs["admission_policy"])
    policy["status"] = "APPROVED"
    kwargs["admission_policy"] = canonical_json_bytes(policy)
    bundle = compile_extended_snapshot_bundle(evidence, **kwargs)
    root = tmp_path / "production-shaped"
    publish_extended_snapshot_bundle(bundle, root)
    candidate = load_extended_candidate(root / "profile.json", bundle.profile_sha256)
    base_hash = candidate.base.snapshot_manifest_sha256
    reference_hash = _write(
        root / "reference.json",
        {
            "artifact": "bioetl_iuphar_exact_scope_reference",
            "schema_version": 2,
            "snapshot_id": candidate.base.snapshot.snapshot_id,
            "snapshot_manifest_sha256": base_hash,
            "candidate": {"path": "profile.json", "sha256": bundle.profile_sha256},
        },
    )
    keys = (
        "normalization_version",
        "rules_version",
        "classification_schema_version",
        "matching_policy_version",
    )
    profile_path = root / "v33-profile.json"
    profile_hash = _write(
        profile_path,
        {
            "artifact": "bioetl_iuphar_profile",
            "schema_version": 3,
            "snapshot": {"path": "base-snapshot.json", "sha256": base_hash},
            "reference_bundle": {"path": "reference.json", "sha256": reference_hash},
            "acceptance": None,
            **dict(zip(keys, EXTENDED_PROFILE_VERSIONS, strict=True)),
        },
    )
    profile = load_profile(profile_path, profile_hash, require_acceptance=False)
    assert profile.extended_reference is not None
    assert profile.extended_reference.dictionary_version == candidate.snapshot_sha256
    assert len({base_hash, candidate.snapshot_sha256, reference_hash}) == 3
    return profile_path, profile_hash, profile


@pytest.fixture
def production_v33_request(acceptance_inputs, production_v33_profile):
    from iuphar_target_class.integration_acceptance import ProfileReferenceBinding
    from scripts.engineering.qa.iuphar_target_acceptance import (
        _verify_profile_reference,
    )

    request, _ = acceptance_inputs
    path, digest, profile = production_v33_profile
    labels = json.loads(request.expected_labels.read_bytes())
    labels.update(
        schema_version=3,
        snapshot_manifest_sha256=profile.snapshot.snapshot_manifest_sha256,
    )
    request = replace(
        request,
        expected_labels_sha256=_write(request.expected_labels, labels),
        snapshot_manifest_sha256=profile.snapshot.snapshot_manifest_sha256,
        provenance=replace(
            request.provenance,
            snapshot_id=profile.snapshot.snapshot.snapshot_id,
            normalization_version=profile.normalization_version,
            rules_version=profile.rules_version,
            schema_version=profile.classification_schema_version,
            matching_policy_version=profile.matching_policy_version,
            retrieved_at=profile.snapshot.retrieved_at,
        ),
        species_taxon_ids=profile.snapshot.species_taxon_ids,
        extended_reference=profile.extended_reference,
        profile_reference=ProfileReferenceBinding(
            path, digest, _verify_profile_reference
        ),
    )
    return request, profile.snapshot.snapshot, profile


def test_production_profile_binds_verified_bundle_without_claiming_qualification(
    tmp_path, production_v33_request
):
    request, snapshot, profile = production_v33_request
    receipt = run_integration_acceptance(
        request, snapshot=snapshot, output_dir=tmp_path / "production-result"
    )
    assert (
        receipt["snapshot_manifest_sha256"] == profile.snapshot.snapshot_manifest_sha256
    )
    assert (
        receipt["reference_bundle_sha256"] == profile.reference_pins["reference_bundle"]
    )
    assert receipt["checks"]["extended_reference"] == "PASS"
    assert receipt["status"] == "BLOCKED_INPUT"
    assert receipt["checks"]["coverage_exclusions"] == "NOT_RUN"
    assert receipt["checks"]["method_specific_scope"] == "NOT_RUN"
    assert "capabilities" not in receipt
    assert receipt["biological_accuracy_accepted"] is False
    from bioetl.infrastructure.adapters.iuphar import validate_acceptance_receipt

    with pytest.raises(ValueError, match="has not passed"):
        validate_acceptance_receipt(
            receipt,
            snapshot_manifest_sha256=request.snapshot_manifest_sha256,
            reference_pins=profile.reference_pins,
        )


@pytest.mark.parametrize(
    "defect",
    [
        "profile_digest",
        "bundle_bytes",
        "missing_bundle_pin",
        "wrong_bundle_pin",
        "reference",
        "snapshot",
        "scope",
        "versions",
        "no_verifier",
        "string_verifier_output",
        "arbitrary_string",
        "string_profile_path",
    ],
)
def test_production_profile_rejects_unverified_reference_binding(
    tmp_path, production_v33_request, defect
):
    request, snapshot, _ = production_v33_request
    if defect == "profile_digest":
        request = replace(
            request,
            profile_reference=replace(
                request.profile_reference, profile_sha256="0" * 64
            ),
        )
    elif defect == "bundle_bytes":
        (request.profile_reference.profile_path.parent / "reference.json").write_bytes(
            b"tampered"
        )
    elif defect in {"missing_bundle_pin", "wrong_bundle_pin"}:
        path = request.profile_reference.profile_path
        document = json.loads(path.read_bytes())
        if defect == "missing_bundle_pin":
            document.pop("reference_bundle")
        else:
            document["reference_bundle"]["sha256"] = "0" * 64
        request = replace(
            request,
            profile_reference=replace(
                request.profile_reference, profile_sha256=_write(path, document)
            ),
        )
    elif defect == "reference":
        request = replace(
            request,
            extended_reference=replace(
                request.extended_reference, dictionary_version="other"
            ),
        )
    elif defect == "snapshot":
        snapshot = replace(snapshot, mapping_version="other")
    elif defect == "scope":
        request = replace(request, species_taxon_ids=frozenset({"10090"}))
    elif defect == "versions":
        request = replace(
            request,
            provenance=replace(request.provenance, rules_version="other"),
        )
    elif defect == "no_verifier":
        request = replace(
            request,
            profile_reference=replace(request.profile_reference, verifier=None),
        )
    elif defect == "string_verifier_output":
        request = replace(
            request,
            profile_reference=replace(
                request.profile_reference, verifier=lambda *_: "caller asserted hash"
            ),
        )
    elif defect == "string_profile_path":
        request = replace(
            request,
            profile_reference=replace(
                request.profile_reference, profile_path="profile.json"
            ),
        )
    else:
        request = replace(request, profile_reference="0" * 64)
    receipt = run_integration_acceptance(
        request, snapshot=snapshot, output_dir=tmp_path / "invalid-profile"
    )
    assert receipt["status"] == "BLOCKED_INPUT"
    assert receipt["checks"]["extended_reference"] == "NOT_RUN"
    assert "reference_bundle_sha256" not in receipt


@pytest.mark.parametrize(
    "relative_path",
    ["v33-profile.json", "reference.json", "base-snapshot.json", "profile.json"],
)
def test_profile_verifier_reloads_every_pinned_artifact_after_bytes_change(
    production_v33_request, relative_path
):
    from iuphar_target_class.integration_acceptance import _verified_profile_reference

    request, snapshot, profile = production_v33_request
    assert _verified_profile_reference(request, snapshot) == profile.reference_pins
    path = request.profile_reference.profile_path.parent / relative_path
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError):
        _verified_profile_reference(request, snapshot)


def test_acceptance_module_has_no_bioetl_imports():
    import ast
    from pathlib import Path

    import iuphar_target_class.integration_acceptance as acceptance

    tree = ast.parse(Path(acceptance.__file__).read_text(encoding="utf-8"))
    imports = [
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    ] + [
        node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    ]
    assert not any(name == "bioetl" or name.startswith("bioetl.") for name in imports)


def test_missing_production_profile_binding_does_not_claim_bundle(
    tmp_path, production_v33_request
):
    request, snapshot, _ = production_v33_request
    receipt = run_integration_acceptance(
        replace(request, profile_reference=None),
        snapshot=snapshot,
        output_dir=tmp_path / "missing-profile-binding",
    )
    assert receipt["status"] == "BLOCKED_INPUT"
    assert receipt["checks"]["extended_reference"] == "NOT_RUN"
    assert "reference_bundle_sha256" not in receipt


def test_policy_does_not_infer_candidate_mode_from_an_unverified_digest(
    tmp_path, production_v33_request
):
    request, snapshot, _ = production_v33_request
    reference = replace(
        request.extended_reference, dictionary_version=request.snapshot_manifest_sha256
    )
    receipt = run_integration_acceptance(
        replace(request, profile_reference=None, extended_reference=reference),
        snapshot=snapshot,
        output_dir=tmp_path / "not-an-explicit-candidate",
    )
    assert receipt["status"] == "BLOCKED_INPUT"
    assert receipt["checks"]["extended_reference"] == "NOT_RUN"
    assert "reference_bundle_sha256" not in receipt
    assert "qualification_mode" not in receipt


def test_candidate_identity_is_explicitly_offline_not_a_profile_admission(
    tmp_path, production_v33_request
):
    request, snapshot, _ = production_v33_request
    candidate_hash = request.extended_reference.dictionary_version
    labels = json.loads(request.expected_labels.read_bytes())
    labels["snapshot_manifest_sha256"] = candidate_hash
    request = replace(
        request,
        expected_labels_sha256=_write(request.expected_labels, labels),
        snapshot_manifest_sha256=candidate_hash,
        profile_reference=None,
        require_extended_reference=True,
    )
    receipt = run_integration_acceptance(
        request, snapshot=snapshot, output_dir=tmp_path / "offline-candidate"
    )
    assert receipt["checks"]["extended_reference"] == "PASS"
    assert receipt["qualification_mode"] == "offline_candidate_not_admission"
    assert "reference_bundle_sha256" not in receipt
    assert receipt["status"] == "BLOCKED_INPUT"
    assert receipt["checks"]["coverage_exclusions"] == "NOT_RUN"
    assert receipt["checks"]["method_specific_scope"] == "NOT_RUN"


def test_production_profile_forwards_other_verified_reference_pins(
    tmp_path, production_v33_request
):
    from bioetl.infrastructure.adapters.iuphar import load_profile

    request, _, _ = production_v33_request
    path = request.profile_reference.profile_path
    document = json.loads(path.read_bytes())
    pin = _write(path.parent / "reference-receipt.json", {"fixture": "synthetic"})
    document["reference_receipt"] = {"path": "reference-receipt.json", "sha256": pin}
    digest = _write(path, document)
    profile = load_profile(path, digest, require_acceptance=False)
    request = replace(
        request,
        extended_reference=profile.extended_reference,
        profile_reference=replace(request.profile_reference, profile_sha256=digest),
    )
    receipt = run_integration_acceptance(
        request,
        snapshot=profile.snapshot.snapshot,
        output_dir=tmp_path / "additional-reference-pin",
    )
    assert receipt["reference_pins"] == {"reference_receipt": pin}
    assert (
        receipt["reference_bundle_sha256"] == profile.reference_pins["reference_bundle"]
    )
    assert receipt["checks"]["extended_reference"] == "PASS"
    assert receipt["status"] == "BLOCKED_INPUT"


def test_profile_bound_pipeline_proof_must_use_the_same_profile(acceptance_inputs):
    from iuphar_target_class.integration_acceptance import (
        ProfileReferenceBinding,
        _admit_acceptance_cohort,
        _record_pipeline_acceptance,
    )
    from scripts.engineering.qa.iuphar_target_acceptance import (
        _verify_profile_reference,
    )

    request, snapshot = acceptance_inputs
    cohort = _admit_acceptance_cohort(request, snapshot, _verified_labels(request))
    batch = classify_batch(
        cohort.rows, snapshot=snapshot, provenance=request.provenance, run_id="fixture"
    )
    request = replace(
        request,
        profile_reference=ProfileReferenceBinding(
            request.stage0_manifest, "b" * 64, _verify_profile_reference
        ),
    )
    receipt = {}
    _record_pipeline_acceptance(request, receipt, cohort, batch)
    assert receipt["pipeline_proof_sha256"] == sha256_file(request.pipeline_proof)
    request = replace(
        request,
        profile_reference=replace(request.profile_reference, profile_sha256="c" * 64),
    )
    with pytest.raises(ValueError, match="another IUPHAR profile"):
        _record_pipeline_acceptance(request, {}, cohort, batch)


@pytest.mark.parametrize("mode", ["shadow", "enrich"])
def test_profile_bound_v33_proof_uses_shadow_profile_not_later_envelope(
    tmp_path, production_v33_request, mode
):
    """Exercise synthetic row-store evidence; this is not a qualification run."""
    from iuphar_target_class.integration_acceptance import (
        _admit_acceptance_cohort,
        _record_pipeline_acceptance,
        _verified_profile_reference,
    )

    request, snapshot, profile = production_v33_request
    binding = request.profile_reference
    shadow_document = json.loads(binding.profile_path.read_bytes())
    assert shadow_document["acceptance"] is None
    assert sha256_file(binding.profile_path) == binding.profile_sha256
    assert _verified_profile_reference(request, snapshot) == profile.reference_pins
    cohort = _admit_acceptance_cohort(request, snapshot, _verified_labels(request))
    batch = classify_batch(
        cohort.rows,
        snapshot=snapshot,
        provenance=request.provenance,
        run_id=request.run_id,
        extended_reference=request.extended_reference,
        require_extended_reference=True,
    )
    proof = _stored_proof(
        tmp_path / "v33-proof",
        snapshot,
        request.provenance,
        rows=cohort.rows,
        snapshot_sha256=request.snapshot_manifest_sha256,
        profile_sha256=binding.profile_sha256,
        extended_reference=request.extended_reference,
        mode=mode,
    )
    proof_document = json.loads(proof.read_bytes())
    assert proof_document["profile_sha256"] == binding.profile_sha256
    assert proof_document["mode"] == mode
    report = json.loads(request.pipeline_report.read_bytes())
    facts = report["observations"]["Target Classification"]["facts"]
    for name in (
        "run_id",
        "mode",
        "snapshot_manifest_sha256",
        "profile_sha256",
        "normalization_version",
        "rules_version",
        "classification_schema_version",
        "matching_policy_version",
        "row_count",
    ):
        facts[name] = proof_document[name]
    facts.update(
        evidence_manifest_uri=proof.as_uri(),
        evidence_manifest_sha256=sha256_file(proof),
    )
    report_path = tmp_path / "v33-report.json"
    _write(report_path, report)
    request = replace(request, pipeline_proof=proof, pipeline_report=report_path)
    if mode == "enrich":
        with pytest.raises(ValueError, match="requires shadow mode"):
            _record_pipeline_acceptance(request, {}, cohort, batch)
        return

    # This hypothetical later envelope points to a NOT_RUN placeholder, not an
    # accepted receipt. It exists only to exercise the non-circular hash boundary.
    placeholder = binding.profile_path.parent / "not-a-qualification.json"
    placeholder_hash = _write(placeholder, {"status": "NOT_RUN", "fixture": True})
    final_document = {
        **shadow_document,
        "acceptance": {"path": placeholder.name, "sha256": placeholder_hash},
    }
    final_path = binding.profile_path.parent / "later-envelope.json"
    final_digest = _write(final_path, final_document)
    assert final_digest != binding.profile_sha256
    receipt = {}
    _record_pipeline_acceptance(request, receipt, cohort, batch)
    assert receipt["pipeline_proof_sha256"] == sha256_file(proof)
    request = replace(
        request, profile_reference=replace(binding, profile_sha256=final_digest)
    )
    with pytest.raises(ValueError, match="another IUPHAR profile"):
        _record_pipeline_acceptance(request, {}, cohort, batch)


def test_execute_cohort_applies_extended_reference(acceptance_inputs):
    from time import perf_counter

    from iuphar_target_class.integration_acceptance import (
        _admit_acceptance_cohort,
        _execute_cohort,
        _record_pipeline_acceptance,
        _verify_batch_outputs,
    )
    from iuphar_target_class.reference_annotations import (
        ExactScopeReference,
        FamilyName,
    )
    from iuphar_target_class.reference_catalog import (
        Limits,
        Membership,
        Provenance,
        ReferenceCatalog,
        TypeAssertion,
    )

    request, snapshot = acceptance_inputs
    provenance = Provenance("fixture", "row", "hash", "decision")
    extended = ExactScopeReference(
        "synthetic-fixture",
        "test-dictionary-v1",
        ReferenceCatalog(
            (),
            (Membership("1", "0320", "9606", "protein", None, provenance),),
            (),
            (
                TypeAssertion(
                    "1", "Receptor", "1-02", "9606", "protein", None, provenance
                ),
            ),
            (),
            (),
            Limits(20, 20),
        ),
        (FamilyName("0320", "Family", provenance),),
    )
    request = replace(
        request,
        extended_reference=extended,
        require_extended_reference=True,
    )
    cohort = _admit_acceptance_cohort(request, snapshot, _verified_labels(request))
    batch, _elapsed = _execute_cohort(
        request, snapshot, cohort.rows, clock=perf_counter
    )
    result = batch.rows[0].result
    assert (result.iuphar_family_id, result.iuphar_family_name) == ("0320", "Family")
    assert (result.iuphar_type_name, result.iuphar_type_index) == ("Receptor", "1-02")
    assert result.family_scope == "9606:protein"
    outputs = _verify_batch_outputs(
        request, snapshot, cohort.rows, batch, _verified_labels(request), {}
    )
    assert json.loads(outputs["classification.json"])[0]["iuphar_family_id"] == "0320"
    with pytest.raises(ValueError, match="pipeline proof result differs"):
        _record_pipeline_acceptance(request, {}, cohort, batch)


def test_reference_mismatch_is_fail_not_an_invented_pass(tmp_path, acceptance_inputs):
    request, snapshot = acceptance_inputs
    labels = json.loads(request.expected_labels.read_bytes())
    labels["cases"][0]["expected"]["iuphar_class"] = "Enzyme"
    request = replace(
        request, expected_labels_sha256=_write(request.expected_labels, labels)
    )
    report = run_integration_acceptance(
        request, snapshot=snapshot, output_dir=tmp_path / "result"
    )
    assert report["status"] == "FAIL"
    assert report["reference_cases_accepted"] is False
    assert report["checks"]["reference_cases"] == "FAIL"
    assert report["checks"]["evidence_integrity"] == "NOT_RUN"
    assert report["checks"]["semantic_determinism"] == "NOT_RUN"


def test_missing_real_pipeline_proof_blocks_acceptance(tmp_path, acceptance_inputs):
    request, snapshot = acceptance_inputs
    report = run_integration_acceptance(
        replace(request, pipeline_proof=None),
        snapshot=snapshot,
        output_dir=tmp_path / "result",
    )
    assert report["status"] == "BLOCKED_INPUT"
    assert report["checks"]["pipeline_integration"] == "NOT_RUN"


def test_empty_canonical_stage0_is_not_replaced_by_fixture(tmp_path, acceptance_inputs):
    request, snapshot = acceptance_inputs
    document = json.loads(request.stage0_manifest.read_bytes())
    document["copies"] = []
    stage0_hash = _write(request.stage0_manifest, document)
    labels = json.loads(request.expected_labels.read_bytes())
    labels["stage0_manifest_sha256"] = stage0_hash
    request = replace(
        request, expected_labels_sha256=_write(request.expected_labels, labels)
    )
    report = run_integration_acceptance(
        request, snapshot=snapshot, output_dir=tmp_path / "result"
    )
    assert report["status"] == "BLOCKED_INPUT"
    assert report["checks"]["stage0_admission"] == "NOT_RUN"


def test_changed_pipeline_bytes_cannot_qualify(tmp_path, acceptance_inputs):
    request, snapshot = acceptance_inputs
    proof = json.loads(request.pipeline_proof.read_bytes())
    evidence = next(
        name for name in proof["artifact_sha256"] if name.endswith("/evidence.json")
    )
    (request.pipeline_proof.parent / evidence).write_bytes(b"changed")
    report = run_integration_acceptance(
        request, snapshot=snapshot, output_dir=tmp_path / "result"
    )
    assert report["status"] == "BLOCKED_INPUT"
    assert "digest mismatch" in report["reason"]


def test_previous_acceptance_occurrence_is_immutable(tmp_path, acceptance_inputs):
    request, snapshot = acceptance_inputs
    output = tmp_path / "result"
    run_integration_acceptance(request, snapshot=snapshot, output_dir=output)
    before = (output / "acceptance.json").read_bytes()
    with pytest.raises(FileExistsError):
        run_integration_acceptance(request, snapshot=snapshot, output_dir=output)
    assert (output / "acceptance.json").read_bytes() == before


def _rewrite_stored_artifact(request, name, update):
    """Rehash the full bundle so tests exercise semantic binding, not stale hashes."""
    proof_path = request.pipeline_proof
    proof = json.loads(proof_path.read_bytes())
    relative = next(key for key in proof["artifact_sha256"] if key.endswith("/" + name))
    path = proof_path.parent / relative
    document = json.loads(path.read_bytes())
    update(document)
    proof["artifact_sha256"][relative] = _write(path, document)
    if name != "row-manifest.json":
        row_path = path.with_name("row-manifest.json")
        row = json.loads(row_path.read_bytes())
        row["artifact_sha256"][name] = sha256_file(path)
        proof["artifact_sha256"][row_path.relative_to(proof_path.parent).as_posix()] = (
            _write(row_path, row)
        )
    _write(proof_path, proof)
    report = json.loads(request.pipeline_report.read_bytes())
    report["observations"]["Target Classification"]["facts"][
        "evidence_manifest_sha256"
    ] = sha256_file(proof_path)
    _write(request.pipeline_report, report)


def test_actual_store_proof_requires_expected_execution_versions(acceptance_inputs):
    request, _ = acceptance_inputs
    with pytest.raises(ValueError, match="expected executed version identities"):
        verify_pipeline_proof(
            request.pipeline_proof,
            request.snapshot_manifest_sha256,
            request.pipeline_report,
        )


def test_arbitrary_empty_artifact_cannot_prove_a_pipeline_occurrence(
    tmp_path, acceptance_inputs
):
    request, _ = acceptance_inputs
    proof = json.loads(request.pipeline_proof.read_bytes())
    junk = request.pipeline_proof.parent / "junk.json"
    junk.write_bytes(b"[]\n")
    proof["artifact_sha256"] = {junk.name: sha256_file(junk)}
    _write(request.pipeline_proof, proof)
    with pytest.raises(ValueError, match="cover exactly"):
        verify_pipeline_proof(
            request.pipeline_proof,
            request.snapshot_manifest_sha256,
            request.pipeline_report,
            provenance=request.provenance,
        )


@pytest.mark.parametrize("count", [1000, True])
def test_claimed_row_count_must_equal_real_unique_store_rows(count, acceptance_inputs):
    request, _ = acceptance_inputs
    proof = json.loads(request.pipeline_proof.read_bytes())
    proof["row_count"] = count
    _write(request.pipeline_proof, proof)
    with pytest.raises(ValueError, match="row count"):
        verify_pipeline_proof(
            request.pipeline_proof,
            request.snapshot_manifest_sha256,
            request.pipeline_report,
            provenance=request.provenance,
        )


@pytest.mark.parametrize(
    "field,value", [("run_id", "another-run"), ("profile_sha256", "c" * 64)]
)
def test_rehashed_row_manifest_cannot_change_run_or_profile(
    field, value, acceptance_inputs
):
    request, _ = acceptance_inputs
    _rewrite_stored_artifact(
        request, "row-manifest.json", lambda row: row.update({field: value})
    )
    with pytest.raises(ValueError, match="identity or version mismatch"):
        verify_pipeline_proof(
            request.pipeline_proof,
            request.snapshot_manifest_sha256,
            request.pipeline_report,
            provenance=request.provenance,
        )


@pytest.mark.parametrize(
    "field,value", [("run_id", "another-run"), ("input_row_id", "another-row")]
)
def test_rehashed_evidence_cannot_change_run_or_row(field, value, acceptance_inputs):
    request, _ = acceptance_inputs
    _rewrite_stored_artifact(
        request, "evidence.json", lambda items: items[0].update({field: value})
    )
    with pytest.raises(ValueError, match="identity or version mismatch"):
        verify_pipeline_proof(
            request.pipeline_proof,
            request.snapshot_manifest_sha256,
            request.pipeline_report,
            provenance=request.provenance,
        )


def test_rehashed_classification_requires_resolvable_evidence(acceptance_inputs):
    request, _ = acceptance_inputs
    _rewrite_stored_artifact(
        request,
        "classification.json",
        lambda items: items[0].update(match_evidence_ids=["missing"]),
    )
    with pytest.raises(ValueError, match="unresolvable pipeline classification"):
        verify_pipeline_proof(
            request.pipeline_proof,
            request.snapshot_manifest_sha256,
            request.pipeline_report,
            provenance=request.provenance,
        )


def test_rehashed_classification_requires_same_executed_versions(acceptance_inputs):
    request, _ = acceptance_inputs
    _rewrite_stored_artifact(
        request,
        "classification.json",
        lambda items: items[0]["provenance"].update(rules_version="stale"),
    )
    with pytest.raises(ValueError, match="identity or version mismatch"):
        verify_pipeline_proof(
            request.pipeline_proof,
            request.snapshot_manifest_sha256,
            request.pipeline_report,
            provenance=request.provenance,
        )


def test_rehashed_classification_requires_the_complete_kernel_schema(acceptance_inputs):
    request, _ = acceptance_inputs
    _rewrite_stored_artifact(
        request, "classification.json", lambda items: items[0].pop("row_sha256")
    )
    with pytest.raises(ValueError, match="incomplete pipeline classification"):
        verify_pipeline_proof(
            request.pipeline_proof,
            request.snapshot_manifest_sha256,
            request.pipeline_report,
            provenance=request.provenance,
        )


def test_rehashed_direct_class_requires_actual_provider_payload(acceptance_inputs):
    request, _ = acceptance_inputs
    _rewrite_stored_artifact(
        request,
        "classification.json",
        lambda items: items[0].update(payload_sha256="0" * 64),
    )
    with pytest.raises(ValueError, match="direct pipeline class lacks"):
        verify_pipeline_proof(
            request.pipeline_proof,
            request.snapshot_manifest_sha256,
            request.pipeline_report,
            provenance=request.provenance,
        )


def test_store_proof_cannot_omit_one_of_six_outputs(acceptance_inputs):
    request, _ = acceptance_inputs
    proof = json.loads(request.pipeline_proof.read_bytes())
    relative = next(
        name for name in proof["artifact_sha256"] if name.endswith("/components.json")
    )
    proof["artifact_sha256"].pop(relative)
    _write(request.pipeline_proof, proof)
    with pytest.raises(ValueError, match="pipeline row output is missing"):
        verify_pipeline_proof(
            request.pipeline_proof,
            request.snapshot_manifest_sha256,
            request.pipeline_report,
            provenance=request.provenance,
        )


def test_successful_report_without_executed_classification_observation_is_insufficient(
    acceptance_inputs,
):
    request, _ = acceptance_inputs
    report = json.loads(request.pipeline_report.read_bytes())
    report.pop("observations")
    _write(request.pipeline_report, report)
    with pytest.raises(ValueError, match="proof JSON object required"):
        verify_pipeline_proof(
            request.pipeline_proof,
            request.snapshot_manifest_sha256,
            request.pipeline_report,
            provenance=request.provenance,
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("snapshot_manifest_sha256", "c" * 64),
        ("rules_version", "stale"),
        ("evidence_manifest_sha256", "c" * 64),
        ("row_count", 1000),
    ],
)
def test_report_must_bind_actual_snapshot_versions_rows_and_proof(
    field, value, acceptance_inputs
):
    request, _ = acceptance_inputs
    report = json.loads(request.pipeline_report.read_bytes())
    report["observations"]["Target Classification"]["facts"][field] = value
    _write(request.pipeline_report, report)
    with pytest.raises(ValueError, match="identity or version mismatch"):
        verify_pipeline_proof(
            request.pipeline_proof,
            request.snapshot_manifest_sha256,
            request.pipeline_report,
            provenance=request.provenance,
        )


def test_reference_specification_must_be_a_json_object(tmp_path):
    labels = tmp_path / "labels.json"
    raw = b"[]"
    labels.write_bytes(raw)
    request = IntegrationAcceptanceRequest(
        stage0_manifest=labels,
        expected_labels=labels,
        expected_labels_sha256=sha256_bytes(raw),
        snapshot_manifest_sha256="a" * 64,
        provenance=RunProvenance("snapshot", None, None, None, "t", "t"),
        run_id="blocked",
    )
    with pytest.raises(ValueError, match="JSON object"):
        _verified_labels(request)


@pytest.mark.parametrize("version", [True, 3.0, "3"])
def test_reference_specification_requires_integer_schema_version(tmp_path, version):
    labels = tmp_path / "labels.json"
    raw = json.dumps(
        {
            "artifact": "bioetl_iuphar_reference_cases",
            "schema_version": version,
            "reviewer_reference": "reviewer",
            "approval_reference": "approval",
            "environment": "test",
            "snapshot_manifest_sha256": "a" * 64,
        }
    ).encode()
    labels.write_bytes(raw)
    request = IntegrationAcceptanceRequest(
        stage0_manifest=labels,
        expected_labels=labels,
        expected_labels_sha256=sha256_bytes(raw),
        snapshot_manifest_sha256="a" * 64,
        provenance=RunProvenance("snapshot", None, None, None, "t", "t"),
        run_id="blocked",
    )
    with pytest.raises(ValueError, match="missing reviewed, versioned"):
        _verified_labels(request)

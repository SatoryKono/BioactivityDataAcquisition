"""Public evidence contracts with synthetic, source-verified provider fixtures."""

from __future__ import annotations

import json
import multiprocessing
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, UTC
from itertools import count
from threading import Barrier
from types import SimpleNamespace

import pytest

from bioetl.domain import ports
from bioetl.domain.control_plane.run_evidence_location import (
    EvidenceLocationInvalidError,
)
from bioetl.domain.types.merged_transaction import MergedTransactionTargets
from bioetl.domain.ports import (
    TargetClassificationEvidencePort,
    TargetClassificationPort,
)
from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationArtifact,
    TargetClassificationInput,
)
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    LocalTargetClassificationEvidenceStore,
    load_profile,
)
from bioetl.infrastructure.adapters.iuphar import _evidence_row_io
from iuphar_target_class.stage0.io import canonical_json_bytes
from tests.helpers.iuphar_snapshot import synthetic_snapshot_bundle

pytestmark = pytest.mark.unit
_attempt_ids = count()


@pytest.mark.parametrize("payload", [b"", b"verified evidence"])
def test_immutable_evidence_republishes_equal_bytes_without_exclusive_create(
    tmp_path, monkeypatch, payload
):
    target = tmp_path / "new-row" / "artifact.json"
    _evidence_row_io.write_same(target, payload)

    def unexpected_create(*_args, **_kwargs):
        pytest.fail("existing evidence reached exclusive publication")

    monkeypatch.setattr(_evidence_row_io, "publish_bytes_if_absent", unexpected_create)
    _evidence_row_io.write_same(target, payload)
    with pytest.raises(
        ValueError, match="conflicting immutable classification artifact"
    ):
        _evidence_row_io.write_same(target, b"different evidence")
    assert target.read_bytes() == payload
    assert list(target.parent.iterdir()) == [target]


@pytest.mark.parametrize(
    ("payloads", "successful_writers"),
    [((b"same", b"same"), 2), ((b"left", b"right"), 1)],
)
def test_immutable_evidence_handles_competing_exclusive_publications(
    tmp_path, monkeypatch, payloads, successful_writers
):
    target = tmp_path / "artifact.json"
    barrier = Barrier(2)
    original_read = _evidence_row_io.read_existing_bytes

    def synchronize_absent_read(path, *, trusted_base):
        existing = original_read(path, trusted_base=trusted_base)
        if existing is None:
            barrier.wait(timeout=15)
        return existing

    def publish(payload):
        try:
            _evidence_row_io.write_same(target, payload)
        except ValueError as error:
            assert str(error) == "conflicting immutable classification artifact"
            return False
        return True

    monkeypatch.setattr(
        _evidence_row_io, "read_existing_bytes", synchronize_absent_read
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(publish, payloads))
    assert sum(results) == successful_writers
    assert target.read_bytes() in payloads
    assert list(tmp_path.iterdir()) == [target]


def test_immutable_evidence_refuses_disappeared_race_winner(tmp_path, monkeypatch):
    target = tmp_path / "artifact.json"
    monkeypatch.setattr(
        _evidence_row_io, "publish_bytes_if_absent", lambda *_a, **_kw: False
    )
    with pytest.raises(FileNotFoundError):
        _evidence_row_io.write_same(target, b"verified evidence")
    assert not target.exists()


def test_equal_evidence_at_redirected_path_is_rejected(tmp_path):
    outside = tmp_path / "outside.json"
    outside.write_bytes(b"verified evidence")
    confined = tmp_path / "confined"
    confined.mkdir()
    target = confined / "artifact.json"
    try:
        target.symlink_to(outside)
    except OSError:
        pytest.skip("symlink privileges unavailable")
    with pytest.raises(EvidenceLocationInvalidError, match="symlink|escape"):
        _evidence_row_io.write_same(target, b"verified evidence")
    assert outside.read_bytes() == b"verified evidence"
    assert target.is_symlink()


def _attempt_id():
    return f"test-attempt-{next(_attempt_ids)}"


def _compete_for_attempt(root, barrier, results):
    store = LocalTargetClassificationEvidenceStore(
        root, snapshot_manifest_sha256="a" * 64, profile_sha256="b" * 64
    )
    barrier.wait(timeout=15)
    try:
        store.begin_attempt(run_id="run", attempt_id="same-attempt")
        store.begin_attempt(run_id="run", attempt_id="same-attempt")
        results.put("owned")
    except ValueError as exc:
        results.put(str(exc))


def test_attempt_ownership_is_atomic_across_processes(tmp_path):
    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(2)
    results = ctx.Queue()
    workers = [
        ctx.Process(target=_compete_for_attempt, args=(tmp_path, barrier, results))
        for _ in range(2)
    ]
    try:
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=30)
            assert worker.exitcode == 0
        assert sorted(results.get(timeout=5) for _ in workers) == [
            "classification write ownership is not established",
            "owned",
        ]
    finally:
        for worker in workers:
            if worker.pid is not None and worker.is_alive():
                worker.terminate()
                worker.join()
        results.close()
    store = LocalTargetClassificationEvidenceStore(
        tmp_path, snapshot_manifest_sha256="a" * 64, profile_sha256="b" * 64
    )
    assert store.list_attempt_ids(run_id="run") == ("same-attempt",)


def test_initial_attempt_publication_can_retry_after_io_error(tmp_path, monkeypatch):
    from bioetl.infrastructure.adapters.iuphar import _evidence_attempts

    def fail_before_publish(path, data, *, trusted_base):
        path.parent.mkdir(parents=True)
        raise OSError("begin temporarily unavailable")

    kwargs = {"snapshot_manifest_sha256": "a" * 64, "profile_sha256": "b" * 64}
    with monkeypatch.context() as context:
        context.setattr(
            _evidence_attempts, "publish_bytes_if_absent", fail_before_publish
        )
        store = LocalTargetClassificationEvidenceStore(tmp_path, **kwargs)
        with pytest.raises(OSError, match="begin temporarily unavailable"):
            store.begin_attempt(run_id="run", attempt_id="retry")

    reopened = LocalTargetClassificationEvidenceStore(tmp_path, **kwargs)
    reopened.begin_attempt(run_id="run", attempt_id="retry")
    assert reopened.list_attempt_ids(run_id="run") == ("retry",)


@pytest.fixture
def targets(tmp_path):
    return MergedTransactionTargets(
        str((tmp_path / "silver").resolve()),
        str((tmp_path / "gold").resolve()),
        "silver-table",
        "gold-table",
    )


@pytest.mark.parametrize(
    "taxon,organism,reason",
    [
        (9606, "Homo sapiens", None),
        (10116, "Rattus norvegicus", "unsupported_taxon"),
        (9606, "Mus musculus", "taxonomy_name_conflict"),
    ],
)
def test_canonical_cohort_roundtrip_uses_runtime_eligibility(
    tmp_path,
    classification_boundary,
    taxon,
    organism,
    reason,
):
    import pyarrow as pa
    from bioetl.infrastructure.adapters.iuphar.cohort_projection import (
        ARROW_SOURCE_FORMAT,
        NORMALIZED_TARGET_SCHEMA,
        CohortExportRequest,
        export_canonical_cohort,
    )
    from iuphar_target_class.integration_acceptance import _execution_bindings
    from iuphar_target_class.models import RunProvenance
    from iuphar_target_class.pipeline import classify_batch
    from iuphar_target_class.pipeline_acceptance import AdmittedCohort
    from iuphar_target_class.pipeline_io import read_bioetl_target_kernel_csv_v1
    from iuphar_target_class.pipeline_proof import verify_stored_pipeline_proof
    from iuphar_target_class.stage0.io import sha256_file

    classifier, store, _, business, root = classification_boundary
    business.update(taxonomy_id=taxon, organism=organism, pref_name="Fixture")
    source = tmp_path / "source.arrow"
    table = pa.Table.from_pylist([business])
    with pa.ipc.new_stream(source, table.schema) as writer:
        writer.write_table(table)
    exported = export_canonical_cohort(
        CohortExportRequest(
            source,
            sha256_file(source),
            ARROW_SOURCE_FORMAT,
            NORMALIZED_TARGET_SCHEMA,
            "synthetic-mapping",
            "test",
        ),
        output_dir=tmp_path / "cohort",
    )
    rows = read_bioetl_target_kernel_csv_v1(
        exported.canonical_path.read_bytes(),
        source_path="source.arrow",
        target_kind="protein",
    )
    profile = classifier._profile
    store = LocalTargetClassificationEvidenceStore(
        root,
        mode="shadow",
        snapshot_manifest_sha256=classifier.snapshot_manifest_sha256,
        profile_sha256=classifier.profile_sha256,
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
    )
    provenance = RunProvenance(
        classifier.snapshot_id,
        profile.normalization_version,
        profile.rules_version,
        profile.classification_schema_version,
        profile.snapshot.retrieved_at,
        "fixed",
        matching_policy_version=profile.matching_policy_version,
    )
    batch = classify_batch(
        rows,
        snapshot=profile.snapshot.snapshot,
        provenance=provenance,
        run_id="reference",
    )
    cohort = AdmittedCohort("a" * 64, (), rows)
    with pytest.raises(ValueError, match="profile species scope"):
        _execution_bindings(cohort, batch)
    bindings = _execution_bindings(cohort, batch, profile.snapshot.species_taxon_ids)
    result = classifier.classify_record(
        business,
        input_row_id=rows[0].input_row_id,
        run_id="run-a",
        run_started_at="fixed",
    )
    if reason:
        assert result.diagnostic_codes == (reason,)
    else:
        assert "unsupported_taxon" not in result.diagnostic_codes
    store.publish_result(result, run_id="run-a", batch_id="batch-1")
    store.finalize_run(run_id="run-a", expected_row_ids=(rows[0].input_row_id,))
    proof = root / "run-a/manifest.json"
    document = json.loads(proof.read_bytes())
    report = tmp_path / "report.json"
    facts = {
        key: document[key]
        for key in (
            "run_id",
            "mode",
            "snapshot_manifest_sha256",
            "profile_sha256",
            "normalization_version",
            "rules_version",
            "classification_schema_version",
            "matching_policy_version",
            "row_count",
        )
    }
    facts.update(
        evidence_manifest_uri=proof.as_uri(),
        evidence_manifest_sha256=sha256_file(proof),
    )
    report.write_bytes(
        canonical_json_bytes(
            {
                "schema_version": "pipeline_run_report_v2",
                "identity": {
                    "pipeline": "chembl_target",
                    "run_id": "run-a",
                    "status": "success",
                },
                "observations": {
                    "Target Classification": {
                        "verdict": "OK",
                        "reason": "verified_target_classification_evidence",
                        "facts": facts,
                    }
                },
            }
        )
    )
    assert verify_stored_pipeline_proof(
        proof,
        classifier.snapshot_manifest_sha256,
        report,
        provenance,
        expected_execution=bindings,
    ) == sha256_file(proof)
    altered_input = dict(bindings[0].raw_fields)
    altered_input["target_id"] = "another-target"
    with pytest.raises(ValueError, match="input differs"):
        verify_stored_pipeline_proof(
            proof,
            classifier.snapshot_manifest_sha256,
            report,
            provenance,
            expected_execution=(replace(bindings[0], raw_fields=altered_input),),
        )
    changed = dict(bindings[0].semantic)
    changed["reason"] = "wrong-policy-result"
    with pytest.raises(ValueError, match="eligibility differs"):
        verify_stored_pipeline_proof(
            proof,
            classifier.snapshot_manifest_sha256,
            report,
            provenance,
            expected_execution=(replace(bindings[0], semantic=changed),),
        )


@pytest.fixture
def classification_boundary(tmp_path):
    root, bundle = synthetic_snapshot_bundle(tmp_path / "synthetic-provider")
    profile = load_profile(
        root / "profile.json", bundle.profile_sha256, require_acceptance=False
    )
    classifier = IupharTargetClassificationAdapter(profile)
    evidence_root = tmp_path / "evidence"
    store = LocalTargetClassificationEvidenceStore(
        evidence_root,
        snapshot_manifest_sha256=classifier.snapshot_manifest_sha256,
        profile_sha256=classifier.profile_sha256,
    )
    business = {
        "target_id": "CHEMBL1",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9606,
        "organism": "Homo sapiens",
        "component_accessions": '["P12345"]',
    }
    result = classifier.classify_record(
        business,
        input_row_id="target:1",
        run_id="run-a",
        run_started_at="2026-11-16T00:01:00Z",
    )
    return classifier, store, result, business, evidence_root


def test_public_ports_support_real_classification_and_evidence_roundtrip(
    classification_boundary,
):
    classifier, store, single, business, root = classification_boundary
    assert ports.TargetClassificationPort is TargetClassificationPort
    assert ports.TargetClassificationEvidencePort is TargetClassificationEvidencePort
    assert {"TargetClassificationPort", "TargetClassificationEvidencePort"} <= set(
        dir(ports)
    )
    assert isinstance(classifier, TargetClassificationPort)
    assert isinstance(store, TargetClassificationEvidencePort)
    assert not isinstance(store, TargetClassificationPort)
    assert not isinstance(classifier, TargetClassificationEvidencePort)
    batch = classifier.classify_batch(
        (TargetClassificationInput("target:1", business),),
        run_id="run-a",
        run_started_at="2026-11-16T00:01:00Z",
    )
    assert batch.results[0].projection == single.projection
    reference = store.publish_result(single, run_id="run-a", batch_id="batch-1")
    assert reference.sha256
    completed = store.finalize_run(run_id="run-a", expected_row_ids=("target:1",))
    document = json.loads((root / "run-a/manifest.json").read_bytes())
    assert document["status"] == "complete"
    assert document["input_row_ids"] == ["target:1"]
    assert document["profile_sha256"] == classifier.profile_sha256
    assert document["snapshot_manifest_sha256"] == classifier.snapshot_manifest_sha256
    assert completed.uri == (root / "run-a/manifest.json").as_uri()


@pytest.mark.parametrize(
    ("artifact_name", "value", "message"),
    [
        ("classification.json", {}, "exactly one"),
        ("classification.json", [], "exactly one"),
        ("classification.json", [None], "exactly one"),
        (
            "classification.json",
            [{"input_row_id": "another-row"}],
            "another source row",
        ),
        ("evidence.json", {}, "JSON array"),
        ("evidence.json", [None], "invalid classification evidence record"),
        (
            "evidence.json",
            [{"run_id": "run-a", "input_row_id": "target:1"}],
            "evidence identity",
        ),
        (
            "evidence.json",
            [
                {"run_id": "run-a", "input_row_id": "target:1", "evidence_id": "e"},
                {"run_id": "run-a", "input_row_id": "target:1", "evidence_id": "e"},
            ],
            "evidence identity",
        ),
        (
            "classification.json",
            [{"input_row_id": "target:1", "match_evidence_ids": ["missing"]}],
            "unresolvable",
        ),
        (
            "classification.json",
            [{"input_row_id": "target:1", "local_evidence_ids": "not-a-list"}],
            "unresolvable",
        ),
    ],
)
def test_store_refuses_malformed_row_evidence_before_publishing(
    classification_boundary, artifact_name, value, message
):
    _, store, result, _, root = classification_boundary
    changed = replace(
        result,
        artifacts=tuple(
            TargetClassificationArtifact(item.name, canonical_json_bytes(value))
            if item.name == artifact_name
            else item
            for item in result.artifacts
        ),
    )
    with pytest.raises(ValueError, match=message):
        store.publish_result(changed, run_id="run-a", batch_id="batch-1")
    assert not root.exists()


def test_store_refuses_a_projection_from_another_profile_before_publishing(
    classification_boundary,
):
    _, store, result, _, root = classification_boundary
    changed = replace(
        result,
        projection={**result.projection, "target_class_profile_sha256": "0" * 64},
    )
    with pytest.raises(ValueError, match="another profile"):
        store.publish_result(changed, run_id="run-a", batch_id="batch-1")
    assert not root.exists()


def test_interrupted_artifact_publication_leaves_no_final_partial_file(
    classification_boundary, monkeypatch
):
    from bioetl.infrastructure.control_plane import evidence_location_publish as atomic

    _, store, result, _, root = classification_boundary
    publish = atomic._publish_new_file_exclusive
    seen = []

    def interrupted(source, target):
        seen.append(target)
        assert source.read_bytes()
        assert not target.exists()
        raise OSError("interrupted publication")

    with monkeypatch.context() as patch:
        patch.setattr(atomic, "_publish_new_file_exclusive", interrupted)
        with pytest.raises(OSError, match="interrupted publication"):
            store.publish_result(result, run_id="run-a", batch_id="batch-1")
    assert seen and all(not path.exists() for path in seen)
    monkeypatch.setattr(atomic, "_publish_new_file_exclusive", publish)
    store.publish_result(result, run_id="run-a", batch_id="batch-1")
    assert list(root.rglob("row-manifest.json"))


def test_partial_row_cannot_be_finalized_as_empty_after_restart(
    classification_boundary, monkeypatch
):
    from bioetl.infrastructure.adapters.iuphar import evidence_store

    classifier, store, result, _, root = classification_boundary
    write = evidence_store._write_same
    calls = 0

    def interrupted(path, payload):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("injected publication failure")
        write(path, payload)

    with monkeypatch.context() as patch:
        patch.setattr(evidence_store, "_write_same", interrupted)
        with pytest.raises(OSError, match="injected publication failure"):
            store.publish_result(result, run_id="run-a", batch_id="batch-1")

    restarted = LocalTargetClassificationEvidenceStore(
        root,
        snapshot_manifest_sha256=classifier.snapshot_manifest_sha256,
        profile_sha256=classifier.profile_sha256,
    )
    with pytest.raises(ValueError, match="incomplete classification row"):
        restarted.finalize_run(run_id="run-a", expected_row_ids=())
    assert not (root / "run-a/manifest.json").exists()
    restarted.publish_result(result, run_id="run-a", batch_id="batch-1")
    first = restarted.finalize_run(
        run_id="run-a", expected_row_ids=(result.input_row_id,)
    )
    assert (
        restarted.finalize_run(run_id="run-a", expected_row_ids=(result.input_row_id,))
        == first
    )


def test_detached_publication_failure_requires_repair_before_finalize(
    classification_boundary, monkeypatch, targets
):
    from bioetl.application.services.target_runtime.classification import (
        TargetClassificationRunState,
    )
    from bioetl.infrastructure.adapters.iuphar import evidence_store

    classifier, store, result, business, root = classification_boundary
    profile = classifier._profile
    session = TargetClassificationRunState(
        classifier=classifier,
        evidence=store,
        mode="shadow",
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
        occurrence_id_factory=_attempt_id,
    )
    session.classify_detached(
        run_id="run-a",
        batch_id="batch-1",
        row_id=result.input_row_id,
        business_data=business,
        run_started_at="fixed",
    )
    session.seal_detached("run-a", targets)
    write = evidence_store._write_same
    calls = 0

    def interrupted(path, payload):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("injected publication failure")
        write(path, payload)

    with monkeypatch.context() as patch:
        patch.setattr(evidence_store, "_write_same", interrupted)
        with pytest.raises(OSError, match="injected publication failure"):
            session.commit_detached("run-a")
    status = json.loads((root / "run-a/run-status.json").read_bytes())
    assert status["status"] == "recovery_required"
    assert status["stage"] == "publish"
    assert not (root / "run-a/manifest.json").exists()
    with pytest.raises(RuntimeError, match="repair before finalize"):
        session.finalize_run_id("run-a")
    first = session.commit_detached("run-a")
    assert session.commit_detached("run-a") == first
    assert len(list(root.rglob("row-manifest.json"))) == 1


def test_standalone_failed_publication_survives_cleanup_and_can_retry(
    classification_boundary, monkeypatch
):
    from bioetl.application.services.target_runtime.classification import (
        TargetClassificationRunState,
    )
    from bioetl.infrastructure.adapters.iuphar import evidence_store

    classifier, store, _, business, root = classification_boundary
    profile = classifier._profile
    session = TargetClassificationRunState(
        classifier,
        store,
        "shadow",
        profile.normalization_version,
        profile.rules_version,
        profile.classification_schema_version,
        profile.matching_policy_version,
    )
    context = SimpleNamespace(
        run_id="run-a",
        source_batch_id="batch-1",
        replay_timestamp_anchor=None,
        started_at=datetime(2026, 11, 16, tzinfo=UTC),
    )
    session.enrich(context, 0, business)
    with pytest.raises(RuntimeError, match="repair before finalize"):
        session.finalize(context)
    session.discard(context, 0)
    session.enrich(context, 0, business)
    write = evidence_store._write_same
    calls = 0

    def interrupted(path, payload):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("injected publication failure")
        write(path, payload)

    with monkeypatch.context() as patch:
        patch.setattr(evidence_store, "_write_same", interrupted)
        with pytest.raises(OSError, match="injected publication failure"):
            try:
                session.publish(context, 0)
            finally:
                session.discard(context, 0)
    with pytest.raises(RuntimeError, match="repair before finalize"):
        session.finalize(context)
    with pytest.raises(RuntimeError, match="repair before reclassification"):
        session.enrich(context, 0, business)
    session.publish(context, 0)
    session.publish(context, 0)
    reference = session.finalize(context)
    assert session.finalize(context) == reference
    assert len(list(root.rglob("row-manifest.json"))) == 1


@pytest.mark.parametrize("after_write", [False, True])
def test_finalize_retry_after_manifest_write_interruption(
    classification_boundary, monkeypatch, after_write, targets
):
    from bioetl.application.services.target_runtime.classification import (
        TargetClassificationRunState,
    )
    from bioetl.infrastructure.adapters.iuphar import evidence_store

    classifier, store, result, business, root = classification_boundary
    profile = classifier._profile
    session = TargetClassificationRunState(
        classifier,
        store,
        "shadow",
        profile.normalization_version,
        profile.rules_version,
        profile.classification_schema_version,
        profile.matching_policy_version,
        _attempt_id,
    )
    session.classify_detached(
        run_id="run-a",
        batch_id="batch-1",
        row_id=result.input_row_id,
        business_data=business,
        run_started_at="fixed",
    )
    session.seal_detached("run-a", targets)
    write = evidence_store._write_same

    def interrupted(path, payload):
        if path.name != "manifest.json":
            write(path, payload)
            return
        if after_write:
            write(path, payload)
        raise OSError("injected finalize failure")

    with monkeypatch.context() as patch:
        patch.setattr(evidence_store, "_write_same", interrupted)
        with pytest.raises(OSError, match="injected finalize failure"):
            session.commit_detached("run-a")
    assert (root / "run-a/manifest.json").exists() == after_write
    if not after_write:
        status = json.loads((root / "run-a/run-status.json").read_bytes())
        assert status["stage"] == "finalize"
    reference = session.commit_detached("run-a")
    assert session.commit_detached("run-a") == reference
    assert len(list(root.rglob("row-manifest.json"))) == 1


def test_finalize_allows_expected_growth_but_rejects_shrink_vs_recovery_marker(
    classification_boundary,
):
    """Codex P2: marker lag may omit later successful rows; growth is OK, shrink is not."""
    classifier, store, _fixture_result, business, root = classification_boundary
    first = classifier.classify_record(
        business,
        input_row_id="target:1",
        run_id="run-grow",
        run_started_at="2026-11-16T00:01:00Z",
    )
    second = classifier.classify_record(
        {**business, "target_id": "CHEMBL2"},
        input_row_id="target:2",
        run_id="run-grow",
        run_started_at="2026-11-16T00:01:00Z",
    )
    store.mark_run_incomplete(
        run_id="run-grow",
        stage="publish",
        reason="injected sibling failure",
        expected_row_ids=(first.input_row_id,),
        status="recovery_required",
    )
    store.publish_result(first, run_id="run-grow", batch_id="batch-1")
    store.publish_result(second, run_id="run-grow", batch_id="batch-1")
    # Growth A → A+B must not require a second mark_incomplete union pass.
    completed = store.finalize_run(
        run_id="run-grow",
        expected_row_ids=(first.input_row_id, second.input_row_id),
    )
    assert completed.sha256
    assert (root / "run-grow/manifest.json").is_file()
    assert not (root / "run-grow/run-status.json").exists()

    shrink_root = root / "run-shrink"
    shrink_store = LocalTargetClassificationEvidenceStore(
        root,
        snapshot_manifest_sha256=classifier.snapshot_manifest_sha256,
        profile_sha256=classifier.profile_sha256,
    )
    shrink_first = classifier.classify_record(
        business,
        input_row_id="target:1",
        run_id="run-shrink",
        run_started_at="2026-11-16T00:01:00Z",
    )
    shrink_second = classifier.classify_record(
        {**business, "target_id": "CHEMBL2"},
        input_row_id="target:2",
        run_id="run-shrink",
        run_started_at="2026-11-16T00:01:00Z",
    )
    shrink_store.mark_run_incomplete(
        run_id="run-shrink",
        stage="publish",
        reason="full expected set",
        expected_row_ids=(shrink_first.input_row_id, shrink_second.input_row_id),
        status="recovery_required",
    )
    shrink_store.publish_result(shrink_first, run_id="run-shrink", batch_id="batch-1")
    shrink_store.publish_result(shrink_second, run_id="run-shrink", batch_id="batch-1")
    with pytest.raises(ValueError, match="expected rows drifted"):
        shrink_store.finalize_run(
            run_id="run-shrink", expected_row_ids=(shrink_first.input_row_id,)
        )
    assert shrink_root.joinpath("run-status.json").is_file()


def test_finalize_failure_keeps_full_expected_set_in_recovery_marker(
    classification_boundary,
):
    """P1: failed finalize must not shrink durable expected rows to published-only."""
    from bioetl.application.services.target_runtime.classification import (
        TargetClassificationRunState,
    )

    classifier, store, result, business, root = classification_boundary
    profile = classifier._profile
    session = TargetClassificationRunState(
        classifier,
        store,
        "shadow",
        profile.normalization_version,
        profile.rules_version,
        profile.classification_schema_version,
        profile.matching_policy_version,
        _attempt_id,
    )
    session.classify_detached(
        run_id="run-ab",
        batch_id="batch-1",
        row_id="chembl.target:A",
        business_data={**business, "target_id": "A"},
        run_started_at="fixed",
    )
    session.classify_detached(
        run_id="run-ab",
        batch_id="batch-1",
        row_id="chembl.target:B",
        business_data={**business, "target_id": "B"},
        run_started_at="fixed",
    )
    first = session._detached[("run-ab", "batch-1", "chembl.target:A")]
    store.publish_result(first, run_id="run-ab", batch_id="batch-1")
    # Restart-shaped session: only A published on disk, expected still A+B.
    session._detached.clear()
    session._published.clear()
    session._expected.clear()
    session.hydrate_published_from_store("run-ab")
    session._expected["run-ab"] = {"chembl.target:A", "chembl.target:B"}
    with pytest.raises(ValueError, match="does not cover|incomplete"):
        session.finalize_run_id("run-ab")
    status = json.loads((root / "run-ab/run-status.json").read_bytes())
    assert status["status"] == "recovery_required"
    assert set(status["expected_row_ids"]) == {"chembl.target:A", "chembl.target:B"}


def test_data_success_evidence_failure_keeps_recovery_required_across_restart(
    classification_boundary, monkeypatch
):
    """T72: data commit succeeded; evidence failure stays incomplete until repair."""
    from bioetl.application.services.run_reports.observations import (
        bind_run_observations,
        reset_run_observations,
        run_observations,
    )
    from bioetl.application.services.target_runtime.classification import (
        TargetClassificationRunState,
    )
    from bioetl.infrastructure.adapters.iuphar import evidence_store

    classifier, store, result, business, root = classification_boundary
    profile = classifier._profile
    token = bind_run_observations()
    try:
        session = TargetClassificationRunState(
            classifier,
            store,
            "shadow",
            profile.normalization_version,
            profile.rules_version,
            profile.classification_schema_version,
            profile.matching_policy_version,
        )
        context = SimpleNamespace(
            run_id="run-repair",
            source_batch_id="batch-1",
            replay_timestamp_anchor=None,
            started_at=datetime(2026, 11, 16, tzinfo=UTC),
        )
        session.enrich(context, 0, business)
        write = evidence_store._write_same
        calls = 0

        def interrupted(path, payload):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("injected publication failure")
            write(path, payload)

        with monkeypatch.context() as patch:
            patch.setattr(evidence_store, "_write_same", interrupted)
            with pytest.raises(OSError, match="injected publication failure"):
                try:
                    session.publish(context, 0)
                finally:
                    session.discard(context, 0)

        status_path = root / "run-repair/run-status.json"
        assert status_path.is_file()
        assert not (root / "run-repair/manifest.json").exists()
        status = json.loads(status_path.read_bytes())
        assert status["status"] == "recovery_required"
        assert status["stage"] == "publish"
        assert status["profile_sha256"] == classifier.profile_sha256
        assert run_observations()["Target Classification"]["verdict"] == "INCOMPLETE"

        restarted = LocalTargetClassificationEvidenceStore(
            root,
            mode="shadow",
            snapshot_manifest_sha256=classifier.snapshot_manifest_sha256,
            profile_sha256=classifier.profile_sha256,
            normalization_version=profile.normalization_version,
            rules_version=profile.rules_version,
            classification_schema_version=profile.classification_schema_version,
            matching_policy_version=profile.matching_policy_version,
        )
        inspection = restarted.inspect_run(run_id="run-repair")
        assert inspection.status == "recovery_required"
        assert inspection.expected_row_ids == ("chembl.target:CHEMBL1",)
        assert inspection.missing_row_ids == inspection.expected_row_ids
        with pytest.raises(
            ValueError, match="incomplete classification row|does not cover"
        ):
            restarted.finalize_run(
                run_id="run-repair", expected_row_ids=inspection.expected_row_ids
            )
        assert not (root / "run-repair/manifest.json").exists()

        repair_session = TargetClassificationRunState(
            classifier,
            restarted,
            "shadow",
            profile.normalization_version,
            profile.rules_version,
            profile.classification_schema_version,
            profile.matching_policy_version,
        )
        repair_session.hydrate_published_from_store("run-repair")
        # Same pins and run anchors recreate the unpublished evidence bytes.
        repair_context = SimpleNamespace(
            run_id="run-repair",
            source_batch_id="batch-1",
            replay_timestamp_anchor=None,
            started_at=datetime(2026, 11, 16, tzinfo=UTC),
        )
        repair_session.enrich(repair_context, 0, business)
        repair_session.publish(repair_context, 0)
        first = repair_session.finalize(repair_context)
        assert repair_session.finalize(repair_context) == first
        assert (root / "run-repair/manifest.json").is_file()
        assert not status_path.exists()
        observation = run_observations()["Target Classification"]
        assert observation["verdict"] == "OK"
        assert observation["facts"]["evidence_manifest_sha256"] == first.sha256
        assert observation["facts"]["evidence_manifest_uri"] == first.uri
        completed = json.loads((root / "run-repair/manifest.json").read_bytes())
        assert completed["status"] == "complete"
        assert completed["input_row_ids"] == list(inspection.expected_row_ids)
        assert len(list(root.rglob("row-manifest.json"))) == 1
    finally:
        reset_run_observations(token)


def test_publish_rejects_foreign_recovery_marker_before_row_writes(
    classification_boundary,
):
    """A foreign recovery marker must block immutable row publication."""
    from bioetl.infrastructure.adapters.iuphar._evidence_status import (
        write_incomplete_status,
    )

    _classifier, store, result, _business, root = classification_boundary
    run_root = root / "run-a"
    write_incomplete_status(
        run_root=run_root,
        run_id="run-a",
        mode="shadow",
        profile_sha256="a" * 64,
        snapshot_manifest_sha256="b" * 64,
        stage="publish",
        reason="foreign profile marker",
        expected_row_ids=(result.input_row_id,),
        status="recovery_required",
        versions={},
    )
    with pytest.raises(ValueError, match="belongs to another profile"):
        store.publish_result(result, run_id="run-a", batch_id="batch-1")
    assert not any(run_root.rglob("row-manifest.json"))


def test_attempt_enumeration_rejects_incomplete_record(classification_boundary):
    _classifier, store, _result, _, root = classification_boundary
    (root / "run-a" / "attempts" / "attempt-1").mkdir(parents=True)
    with pytest.raises(ValueError, match="record is missing"):
        store.list_attempt_ids(run_id="run-a")


def test_durable_intent_restart_recovery_and_pin_mismatch(
    classification_boundary, targets, monkeypatch
):
    classifier, store, result, _, root = classification_boundary
    store.begin_attempt(run_id="run-a", attempt_id="attempt-1")
    store.prepare_result(
        result, run_id="run-a", batch_id="batch-1", attempt_id="attempt-1"
    )
    restarted = LocalTargetClassificationEvidenceStore(
        root,
        snapshot_manifest_sha256=classifier.snapshot_manifest_sha256,
        profile_sha256=classifier.profile_sha256,
    )
    assert restarted.list_attempt_ids(run_id="run-a") == ("attempt-1",)
    assert restarted.list_attempt_ids(run_id="other-run") == ()
    with pytest.raises(ValueError, match="not sealed"):
        restarted.finalize_run(run_id="run-a", expected_row_ids=())
    store.seal_attempt(
        run_id="run-a",
        attempt_id="attempt-1",
        rows=(("batch-1", result.input_row_id),),
        targets=targets,
    )
    with pytest.raises(ValueError, match="ownership"):
        restarted.commit_attempt(run_id="run-a", attempt_id="attempt-1")
    with pytest.raises(ValueError, match="commit is not established"):
        restarted.recover_run(run_id="run-a", attempt_id="attempt-1")
    wrong = LocalTargetClassificationEvidenceStore(
        root,
        snapshot_manifest_sha256="0" * 64,
        profile_sha256=classifier.profile_sha256,
    )
    with pytest.raises(ValueError, match="pins mismatch"):
        wrong.list_attempt_ids(run_id="run-a")
    with pytest.raises(ValueError, match="pins mismatch"):
        wrong.recover_run(run_id="run-a", attempt_id="attempt-1")
    store.commit_attempt(run_id="run-a", attempt_id="attempt-1")
    assert restarted.recover_run(run_id="run-a", attempt_id="attempt-1") == (
        result.input_row_id,
    )
    batches = root / "run-a" / "batches"
    published = {
        path.relative_to(batches): path.read_bytes()
        for path in batches.rglob("*")
        if path.is_file()
    }
    assert len(published) == 7  # Six outputs and the row manifest.

    def unexpected_create(*_args, **_kwargs):
        pytest.fail("idempotent recovery reached exclusive publication")

    with monkeypatch.context() as patch:
        patch.setattr(_evidence_row_io, "publish_bytes_if_absent", unexpected_create)
        assert restarted.recover_run(run_id="run-a", attempt_id="attempt-1") == (
            result.input_row_id,
        )
    assert {
        path.relative_to(batches): path.read_bytes()
        for path in batches.rglob("*")
        if path.is_file()
    } == published
    reference = restarted.finalize_run(
        run_id="run-a", expected_row_ids=(result.input_row_id,)
    )
    assert (
        restarted.finalize_run(run_id="run-a", expected_row_ids=(result.input_row_id,))
        == reference
    )


def test_detached_session_recovers_after_restart(classification_boundary, targets):
    from bioetl.application.services.target_runtime.classification import (
        TargetClassificationRunState,
    )

    classifier, store, result, business, _ = classification_boundary
    profile = classifier._profile

    def session():
        return TargetClassificationRunState(
            classifier,
            store,
            "shadow",
            profile.normalization_version,
            profile.rules_version,
            profile.classification_schema_version,
            profile.matching_policy_version,
            _attempt_id,
        )

    original = session()
    original.classify_detached(
        run_id="run-a",
        batch_id="batch-1",
        row_id=result.input_row_id,
        business_data=business,
        run_started_at="fixed",
    )
    original.seal_detached("run-a", targets)
    restarted = session()
    with pytest.raises(RuntimeError, match="not sealed in this process"):
        restarted.commit_detached("run-a")
    attempt = original._attempts["run-a"]
    store.commit_attempt(run_id="run-a", attempt_id=attempt)
    assert store.recover_run(run_id="run-a", attempt_id=attempt) == (
        result.input_row_id,
    )


@pytest.mark.asyncio
async def test_ambiguous_failed_write_is_not_replayed_or_retried(
    classification_boundary,
    targets,
):
    from bioetl.application.composite.helpers.target_classification_stage import (
        commit_joined_classification,
    )
    from bioetl.application.services.target_runtime.classification import (
        TargetClassificationRunState,
    )

    classifier, store, _, business, root = classification_boundary
    profile = classifier._profile
    session = TargetClassificationRunState(
        classifier,
        store,
        "shadow",
        profile.normalization_version,
        profile.rules_version,
        profile.classification_schema_version,
        profile.matching_policy_version,
        _attempt_id,
    )
    session.classify_detached(
        run_id="run-a",
        batch_id="batch-1",
        row_id="old",
        business_data=business,
        run_started_at="fixed",
    )
    abandoned = session._attempts["run-a"]
    stage = SimpleNamespace(
        seal=session.seal_detached,
        abandon=session.abandon_detached,
        commit=session.commit_detached,
        record_write_failure=session.record_detached_write_failure,
    )

    async def failed_write():
        raise OSError("write failed")

    with pytest.raises(OSError, match="write failed"):
        await commit_joined_classification(
            stage, "run-a", failed_write, targets=targets
        )
    with pytest.raises(ValueError, match="commit is not established"):
        store.recover_run(run_id="run-a", attempt_id=abandoned)
    with pytest.raises(ValueError, match="reconcile its sealed Silver/Gold commits"):
        session.classify_detached(
            run_id="run-a",
            batch_id="batch-1",
            row_id="new",
            business_data=business,
            run_started_at="fixed",
        )
    assert not (root / "run-a/manifest.json").exists()
    inspection = store.inspect_run(run_id="run-a")
    assert inspection.status == "recovery_required"
    assert inspection.reason == "OSError"


def test_interrupted_preparation_cannot_seal_or_finalize(
    classification_boundary, targets
):
    _, store, result, _, _ = classification_boundary
    store.begin_attempt(run_id="run-a", attempt_id="attempt-1")
    store.prepare_result(
        result, run_id="run-a", batch_id="batch-1", attempt_id="attempt-1"
    )
    with pytest.raises(ValueError, match="intent set is incomplete"):
        store.seal_attempt(
            run_id="run-a",
            attempt_id="attempt-1",
            rows=(("batch-1", result.input_row_id), ("batch-1", "missing")),
            targets=targets,
        )
    with pytest.raises(ValueError, match="not sealed"):
        store.recover_run(run_id="run-a", attempt_id="attempt-1")
    with pytest.raises(ValueError, match="not sealed"):
        store.finalize_run(run_id="run-a", expected_row_ids=())


def test_restart_reconciliation_requires_physical_verification(
    classification_boundary, targets
):
    _, store, result, _, root = classification_boundary
    store.begin_attempt(run_id="run-a", attempt_id="attempt-1")
    store.prepare_result(
        result, run_id="run-a", batch_id="batch-1", attempt_id="attempt-1"
    )
    digest = store.seal_attempt(
        run_id="run-a",
        attempt_id="attempt-1",
        rows=(("batch-1", result.input_row_id),),
        targets=targets,
    )
    args = {
        "run_id": "run-a",
        "attempt_id": "attempt-1",
        "silver_uri": targets.silver_uri,
        "gold_uri": targets.gold_uri,
        "silver_table": targets.silver_table,
        "gold_table": targets.gold_table,
    }
    with pytest.raises(ValueError, match="physical commits"):
        store.recover_verified_run(**args, verify=lambda *a, **kw: False)
    assert not (root / "run-a/attempts/attempt-1/outcome.json").exists()

    def verify(silver_uri, gold_uri, *, silver, gold):
        assert (silver_uri, gold_uri) == (targets.silver_uri, targets.gold_uri)
        assert (silver.seal_digest, gold.seal_digest) == (digest, digest)
        assert (silver.table, gold.table) == ("silver-table", "gold-table")
        assert (silver.layer, gold.layer) == ("silver", "gold")
        return True

    assert store.recover_verified_run(**args, verify=verify) == (result.input_row_id,)
    assert store.recover_verified_run(**args, verify=verify) == (result.input_row_id,)
    store.finalize_run(run_id="run-a", expected_row_ids=(result.input_row_id,))


def test_restart_reconciles_only_after_both_real_delta_commits(
    classification_boundary, targets
):
    import pyarrow as pa
    from deltalake import write_deltalake

    from bioetl.domain.types.merged_transaction import MergedTransactionMetadata
    from bioetl.infrastructure.storage.delta.merged_transaction import (
        merged_commit_properties,
        verify_merged_commits,
    )

    classifier, store, result, _, root = classification_boundary
    store.begin_attempt(run_id="run-a", attempt_id="attempt-1")
    store.prepare_result(
        result, run_id="run-a", batch_id="batch-1", attempt_id="attempt-1"
    )
    digest = store.seal_attempt(
        run_id="run-a",
        attempt_id="attempt-1",
        rows=(("batch-1", result.input_row_id),),
        targets=targets,
    )
    restarted = LocalTargetClassificationEvidenceStore(
        root,
        snapshot_manifest_sha256=classifier.snapshot_manifest_sha256,
        profile_sha256=classifier.profile_sha256,
    )
    silver, gold = targets.silver_uri, targets.gold_uri
    args = {
        "run_id": "run-a",
        "attempt_id": "attempt-1",
        "silver_uri": silver,
        "gold_uri": gold,
        "silver_table": targets.silver_table,
        "gold_table": targets.gold_table,
        "verify": verify_merged_commits,
    }
    data = pa.table({"id": [1]})
    for path, layer, name in (
        (silver, "silver", targets.silver_table),
        (gold, "gold", targets.gold_table),
    ):
        metadata = MergedTransactionMetadata("run-a", "attempt-1", digest, layer, name)
        write_deltalake(
            path,
            data,
            commit_properties=merged_commit_properties(
                metadata, layer=layer, table=name
            ),
        )
        if layer == "silver":
            with pytest.raises(ValueError, match="physical commits"):
                restarted.recover_verified_run(**args)
            assert not (root / "run-a/manifest.json").exists()
    assert restarted.recover_verified_run(**args) == (result.input_row_id,)
    assert restarted.recover_verified_run(**args) == (result.input_row_id,)
    restarted.finalize_run(run_id="run-a", expected_row_ids=(result.input_row_id,))


@pytest.mark.parametrize(
    "damage",
    [
        "truncated",
        "wrong_profile",
        "wrong_snapshot",
        "missing_row",
        "missing_digest",
        "unreadable_artifact",
        "changed_artifact",
    ],
)
@pytest.mark.parametrize("stale_marker", [False, True])
def test_corrupt_manifest_cannot_report_complete(
    classification_boundary, damage, stale_marker
):
    _, store, result, _, root = classification_boundary
    store.publish_result(result, run_id="run-a", batch_id="batch-1")
    rows = (result.input_row_id,)
    run_root = root / "run-a"
    if stale_marker:
        store.mark_run_incomplete(
            run_id="run-a",
            stage="publish",
            reason="sequence interrupted",
            expected_row_ids=rows,
            status="FAILED",
        )
    marker_path = run_root / "run-status.json"
    old_marker = marker_path.read_bytes() if stale_marker else None
    store.finalize_run(run_id="run-a", expected_row_ids=rows)
    if old_marker is not None:
        marker_path.write_bytes(old_marker)

    manifest_path = run_root / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    artifact = next(
        name
        for name in manifest["artifact_sha256"]
        if not name.endswith("row-manifest.json")
    )
    if damage == "truncated":
        manifest_path.write_bytes(b"{")
    elif damage == "unreadable_artifact":
        (run_root / artifact).unlink()
    elif damage == "changed_artifact":
        (run_root / artifact).write_bytes(b"changed")
    else:
        if damage == "wrong_profile":
            manifest["profile_sha256"] = "0" * 64
        elif damage == "wrong_snapshot":
            manifest["snapshot_manifest_sha256"] = "0" * 64
        elif damage == "missing_row":
            manifest["input_row_ids"] = []
            manifest["row_count"] = 0
        else:
            del manifest["artifact_sha256"][artifact]
        manifest_path.write_bytes(canonical_json_bytes(manifest))
    before = manifest_path.read_bytes()

    inspection = store.inspect_run(run_id="run-a")
    assert inspection.status == ("FAILED" if stale_marker else "recovery_required")
    assert inspection.expected_row_ids == (rows if stale_marker else ())
    reference = store.mark_run_incomplete(
        run_id="run-a",
        stage="finalize",
        reason="manifest validation failed",
        expected_row_ids=rows,
        status="incomplete",
    )
    assert reference.uri == marker_path.as_uri()
    with pytest.raises((OSError, ValueError)):
        store.finalize_run(run_id="run-a", expected_row_ids=rows)
    assert store.inspect_run(run_id="run-a").expected_row_ids == rows
    assert manifest_path.read_bytes() == before


def test_complete_evidence_wins_after_marker_cleanup_interruption(
    classification_boundary, monkeypatch
):
    from bioetl.infrastructure.adapters.iuphar import _evidence_publication

    _, store, result, _, root = classification_boundary
    store.publish_result(result, run_id="run-a", batch_id="batch-1")
    marker = {
        "run_id": "run-a",
        "stage": "publish",
        "reason": "already-published row",
        "expected_row_ids": (result.input_row_id,),
        "status": "FAILED",
    }
    store.mark_run_incomplete(**marker)
    marker_path = root / "run-a/run-status.json"

    def interrupt_cleanup(_run_root):
        raise OSError("marker cleanup interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(_evidence_publication, "clear_status", interrupt_cleanup)
        with pytest.raises(OSError, match="cleanup interrupted"):
            store.finalize_run(
                run_id="run-a", expected_row_ids=marker["expected_row_ids"]
            )

    assert marker_path.is_file()
    inspection = store.inspect_run(run_id="run-a")
    assert inspection.status == "complete"
    assert (
        inspection.published_row_ids
        == inspection.expected_row_ids
        == (result.input_row_id,)
    )
    known = store.mark_run_incomplete(**marker)
    assert known.uri == (root / "run-a/manifest.json").as_uri()
    assert store.inspect_run(run_id="run-a", reference=known).status == "complete"
    invalid_reference = replace(known, sha256="0" * 64)
    assert (
        store.inspect_run(run_id="run-a", reference=invalid_reference).status
        == "FAILED"
    )
    assert (
        store.finalize_run(run_id="run-a", expected_row_ids=marker["expected_row_ids"])
        == known
    )
    assert not marker_path.exists()


def test_completed_manifest_cannot_override_a_wider_marker(classification_boundary):
    _, store, result, _, root = classification_boundary
    store.publish_result(result, run_id="run-a", batch_id="batch-1")
    published = (result.input_row_id,)
    store.finalize_run(run_id="run-a", expected_row_ids=published)

    expected = (*published, "target:missing")
    pending = store.mark_run_incomplete(
        run_id="run-a",
        stage="finalize",
        reason="expected second row",
        expected_row_ids=expected,
        status="incomplete",
    )

    assert pending.uri == (root / "run-a/run-status.json").as_uri()
    inspection = store.inspect_run(run_id="run-a")
    assert inspection.status == "recovery_required"
    assert inspection.expected_row_ids == expected
    assert inspection.missing_row_ids == ("target:missing",)
    with pytest.raises(ValueError, match="expected rows drifted"):
        store.finalize_run(run_id="run-a", expected_row_ids=published)


@pytest.mark.parametrize("key, other", [("run_id", "foreign"), ("mode", "enrich")])
def test_foreign_marker_blocks_inspection_and_row_publication(
    classification_boundary, key, other
):
    _, store, result, _, root = classification_boundary
    store.mark_run_incomplete(
        run_id="run-a",
        stage="publish",
        reason="row needs publication",
        expected_row_ids=(result.input_row_id,),
    )
    marker_path = root / "run-a/run-status.json"
    marker = json.loads(marker_path.read_bytes())
    marker[key] = other
    marker_path.write_bytes(canonical_json_bytes(marker))

    with pytest.raises(ValueError, match="belongs to another run or mode"):
        store.inspect_run(run_id="run-a")
    with pytest.raises(ValueError, match="belongs to another run or mode"):
        store.publish_result(result, run_id="run-a", batch_id="batch-1")
    assert not (root / "run-a/batches").exists()


@pytest.mark.parametrize("committed", [False, True])
def test_recovery_refuses_a_corrupt_publication_before_changes(
    classification_boundary, targets, committed
):
    _, store, result, _, root = classification_boundary
    run_id, attempt_id, batch_id = "run-a", "attempt-1", "batch-1"
    store.begin_attempt(run_id=run_id, attempt_id=attempt_id)
    store.prepare_result(
        result, run_id=run_id, batch_id=batch_id, attempt_id=attempt_id
    )
    store.seal_attempt(
        run_id=run_id,
        attempt_id=attempt_id,
        rows=((batch_id, result.input_row_id),),
        targets=targets,
    )
    if committed:
        store.commit_attempt(run_id=run_id, attempt_id=attempt_id)
    run_root = root / run_id
    (run_root / "manifest.json").write_bytes(b"{}")
    outcome = run_root / "attempts" / attempt_id / "outcome.json"
    before = outcome.read_bytes() if committed else None

    def unexpected_verification(*_args, **_kwargs):
        pytest.fail("physical verification reached after invalid publication")

    with pytest.raises(ValueError, match="manifest identity or pins mismatch"):
        if committed:
            store.recover_run(run_id=run_id, attempt_id=attempt_id)
        else:
            store.recover_verified_run(
                run_id=run_id,
                attempt_id=attempt_id,
                silver_uri=targets.silver_uri,
                gold_uri=targets.gold_uri,
                silver_table=targets.silver_table,
                gold_table=targets.gold_table,
                verify=unexpected_verification,
            )
    assert (outcome.read_bytes() if outcome.exists() else None) == before
    assert not (run_root / "batches").exists()


def test_row_replay_does_not_verify_whole_manifest(
    classification_boundary, monkeypatch
):
    _, store, result, _, _ = classification_boundary
    row_ref = store.publish_result(result, run_id="run-a", batch_id="batch-1")
    store.finalize_run(run_id="run-a", expected_row_ids=(result.input_row_id,))

    def unexpected_scan(*_args, **_kwargs):
        pytest.fail("row-level retry attempted to verify every published row")

    monkeypatch.setattr(store, "_collect_rows", unexpected_scan)
    assert store.publish_result(result, run_id="run-a", batch_id="batch-1") == row_ref


def test_only_owner_can_abandon_an_attempt(classification_boundary):
    classifier, owner, _, _, root = classification_boundary
    params = {"run_id": "run-a", "attempt_id": "attempt-1"}
    owner.begin_attempt(**params)
    restarted = LocalTargetClassificationEvidenceStore(
        root,
        snapshot_manifest_sha256=classifier.snapshot_manifest_sha256,
        profile_sha256=classifier.profile_sha256,
    )
    outcome = root / "run-a/attempts/attempt-1/outcome.json"
    with pytest.raises(ValueError, match="ownership"):
        restarted.abandon_attempt(**params)
    assert not outcome.exists()

    owner.abandon_attempt(**params)
    payload = outcome.read_bytes()
    assert json.loads(payload) == {"status": "abandoned"}
    owner.abandon_attempt(**params)
    assert outcome.read_bytes() == payload


def test_abandon_refuses_a_mismatched_durable_attempt_record(classification_boundary):
    _, owner, _, _, root = classification_boundary
    params = {"run_id": "run-a", "attempt_id": "attempt-1"}
    owner.begin_attempt(**params)
    attempt = root / "run-a/attempts/attempt-1"
    begin = attempt / "begin.json"
    metadata = json.loads(begin.read_bytes())
    metadata["pins"]["profile_sha256"] = "0" * 64
    begin.write_bytes(canonical_json_bytes(metadata))

    with pytest.raises(ValueError, match="pins mismatch"):
        owner.abandon_attempt(**params)
    assert not (attempt / "outcome.json").exists()

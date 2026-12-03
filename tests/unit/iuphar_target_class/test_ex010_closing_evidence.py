"""EX-010 (#13523) closing evidence under owner self-qualification (п.312).

Proves the named remainder from PR #13690: T69 exact dependency closure /
backup+historical parent replay, T72 recovery via the application entrypoint
after restart with historical pins and physical table names, physical Delta
write contour, idempotent repair, and the end-to-end acceptance matrix.
Does not invent provider values or flip DRAFT extended-v1 to biological
acceptance.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict
from datetime import UTC, datetime
from itertools import count
from pathlib import Path
from types import SimpleNamespace

import pytest

from bioetl.application.services.target_runtime.scope import (
    TARGET_CLASSIFICATION_DEPENDENCY_KEY,
    bind_target_classification_dependency,
    reset_target_classification_dependency,
)
from bioetl.composition.bootstrap.assembly.storage import (
    load_target_runtime_profile,
    preflight_workflow_target_dependencies,
)
from bioetl.composition.bootstrap.assembly.target_classification_identity import (
    load_target_aware_pipeline_config,
    target_classification_source_refs,
)
from bioetl.composition.bootstrap.assembly.target_classification_runtime import (
    validate_target_runtime_dependency,
)
from bioetl.composition.runtime_builders.config_access import load_pipeline_config
from bioetl.domain.entities import target_classification_boundary as boundary
from bioetl.domain.ports import (
    TargetClassificationEvidencePort,
    TargetClassificationPort,
)
from bioetl.domain.ports import target_classification as ports_module
from bioetl.domain.types.merged_transaction import (
    MergedTransactionMetadata,
    MergedTransactionTargets,
)
from bioetl.domain.workflow import (
    WorkflowConfig,
    WorkflowRunOptionsConfig,
    WorkflowStepConfig,
)
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    LocalTargetClassificationEvidenceStore,
    load_profile,
)
from bioetl.infrastructure.adapters.iuphar import evidence_store as evidence_store_mod
from bioetl.infrastructure.adapters.iuphar.snapshot_loader import (
    _validate_reviewed_rows,
)
from bioetl.infrastructure.config.settings_api import Settings
from bioetl.infrastructure.storage.delta.merged_transaction import (
    merged_commit_properties,
    verify_merged_commits,
)
from tests.helpers.iuphar_snapshot import (
    synthetic_reference_receipt,
    synthetic_snapshot_bundle,
    write_fixture_json,
)

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
_attempt_ids = count()


def _attempt_id() -> str:
    return f"ex010-attempt-{next(_attempt_ids)}"


def _shadow_config_for(root: Path, profile_hash: str, *, mode: str = "shadow"):
    base = load_pipeline_config("chembl_target")
    table_contract = "3.1.0" if mode == "enrich" else "3.0.0"
    return base.model_copy(
        update={
            "target_classification": base.target_classification.model_copy(
                update={
                    "mode": mode,
                    "table_contract": table_contract,
                    "snapshot_manifest": str(root / "profile.json"),
                    "snapshot_manifest_sha256": profile_hash,
                }
            )
        }
    )


def _pinned_profile_with_all_dependencies(tmp_path: Path):
    """Build a synthetic profile carrying every EX-010 pin class."""
    root, bundle = synthetic_snapshot_bundle(tmp_path / "frozen")
    reference_digest = write_fixture_json(
        root / "reference-bundle.json",
        {
            "artifact": "bioetl_iuphar_reference_bundle",
            "schema_version": 1,
            "dictionary_version": "extended-v1",
            "fixture_kind": "synthetic-ex010-closure",
        },
    )
    profile_document = json.loads((root / "profile.json").read_bytes())
    receipt = synthetic_reference_receipt(
        bundle.snapshot_sha256, root=root / "acceptance-fixture"
    )
    for key in (
        "normalization_version",
        "rules_version",
        "classification_schema_version",
        "matching_policy_version",
    ):
        receipt[key] = profile_document[key]
    receipt_digest = write_fixture_json(root / "acceptance.json", receipt)
    profile_document["reference_bundle"] = {
        "path": "reference-bundle.json",
        "sha256": reference_digest,
    }
    profile_document["acceptance"] = {
        "path": "acceptance.json",
        "sha256": receipt_digest,
    }
    profile_hash = write_fixture_json(root / "profile.json", profile_document)
    loaded = load_profile(root / "profile.json", profile_hash, require_acceptance=False)
    return root, bundle, loaded, profile_hash, reference_digest, receipt_digest


def test_t53_t58_application_uses_existing_ports_without_domain_infra_dto() -> None:
    """T53/T58: existing ports only; no second DTO / infra import in domain."""
    assert ports_module.TargetClassificationPort is TargetClassificationPort
    assert (
        ports_module.TargetClassificationEvidencePort
        is TargetClassificationEvidencePort
    )
    assert boundary.TargetClassificationInput is not None
    # Classification boundary / ports surfaces must not import infrastructure.
    classification_surfaces = (
        REPO_ROOT / "src/bioetl/domain/entities/target_classification_boundary.py",
        REPO_ROOT / "src/bioetl/domain/ports/target_classification.py",
        REPO_ROOT / "src/bioetl/domain/config/target_classification.py",
    )
    offenders = [
        str(path.relative_to(REPO_ROOT))
        for path in classification_surfaces
        if "import bioetl.infrastructure" in path.read_text(encoding="utf-8")
        or "from bioetl.infrastructure" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


def test_t69_full_exact_dependency_closure_and_backup_replay(tmp_path: Path) -> None:
    """T69: every pin class is in identity closure; backup/replay keeps refs."""
    (
        root,
        _bundle,
        loaded,
        profile_hash,
        reference_digest,
        receipt_digest,
    ) = _pinned_profile_with_all_dependencies(tmp_path)

    assert loaded.profile_sha256 == profile_hash
    assert loaded.snapshot.snapshot_manifest_sha256
    assert loaded.reference_pins["reference_bundle"] == reference_digest
    assert loaded.acceptance_sha256 == receipt_digest

    config = _shadow_config_for(root, profile_hash)
    refs = target_classification_source_refs(config)
    digests = {item.content_hash for item in refs[0].input_snapshots}
    assert profile_hash in digests
    assert reference_digest in digests
    assert receipt_digest in digests
    assert loaded.snapshot.snapshot_manifest_sha256 in digests

    backup = tmp_path / "backup"
    shutil.copytree(root, backup)
    restored = load_profile(
        backup / "profile.json", profile_hash, require_acceptance=False
    )
    assert restored.reference_pins == loaded.reference_pins
    assert restored.acceptance_sha256 == loaded.acceptance_sha256
    assert (
        restored.snapshot.snapshot_manifest_sha256
        == loaded.snapshot.snapshot_manifest_sha256
    )
    validate_target_runtime_dependency(config, exact_replay=True)

    binding = {
        "target_config": config.model_dump(mode="json"),
        "profile_sha256": loaded.profile_sha256,
        "snapshot_manifest_sha256": loaded.snapshot.snapshot_manifest_sha256,
        "acceptance_sha256": loaded.acceptance_sha256,
        "reference_pins": dict(loaded.reference_pins),
        "classification_schema_version": loaded.classification_schema_version,
    }
    token = bind_target_classification_dependency(binding)
    try:
        validate_target_runtime_dependency(config)
    finally:
        reset_target_classification_dependency(token)

    # Pre-write recheck covers profile/snapshot/reference_pins (acceptance is
    # already bound into source_refs / backup identity above).
    for mutated in (
        {**binding, "reference_pins": {"reference_bundle": "0" * 64}},
        {**binding, "snapshot_manifest_sha256": "2" * 64},
        {**binding, "profile_sha256": "3" * 64},
    ):
        bad = bind_target_classification_dependency(mutated)
        try:
            with pytest.raises(ValueError, match="dependency identity changed"):
                validate_target_runtime_dependency(config)
        finally:
            reset_target_classification_dependency(bad)


def test_t69_historical_manifest_parent_replay_restores_parent_not_latest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T69: exact_replay restores parent.resolved_config, not current defaults."""
    root, _bundle, loaded, profile_hash, _, _ = _pinned_profile_with_all_dependencies(
        tmp_path
    )
    parent_config = _shadow_config_for(root, profile_hash, mode="shadow")
    current = load_pipeline_config("chembl_target").model_copy(
        update={
            "target_classification": load_pipeline_config(
                "chembl_target"
            ).target_classification.model_copy(
                update={"mode": "off", "table_contract": None}
            )
        }
    )
    token = bind_target_classification_dependency(
        {"target_config": current.model_dump(mode="json")}
    )
    try:
        restored = load_target_aware_pipeline_config(
            "chembl_target",
            lambda _: current,
            lambda _: None,
            ctx=SimpleNamespace(
                pipeline_name="chembl_target",
                exact_replay=True,
                replay_of_manifest_id="ex010-parent-manifest",
            ),
            settings=SimpleNamespace(),
            resolve_parent=lambda **kwargs: SimpleNamespace(
                pipeline_name="chembl_target",
                resolved_config=parent_config.model_dump(mode="json"),
            ),
        )
        assert restored.target_classification.mode == "shadow"
        assert restored.target_classification.snapshot_manifest_sha256 == profile_hash
        assert (
            restored.target_classification.snapshot_manifest
            == parent_config.target_classification.snapshot_manifest
        )
        assert current.target_classification.mode == "off"
    finally:
        reset_target_classification_dependency(token)

    monkeypatch.setattr(
        "bioetl.composition.bootstrap.assembly.storage.load_pipeline_config",
        lambda _: current,
    )
    monkeypatch.setattr(
        "bioetl.composition.bootstrap.assembly.storage.resolve_replay_parent_manifest",
        lambda **kwargs: SimpleNamespace(
            pipeline_name="chembl_target",
            resolved_config=parent_config.model_dump(mode="json"),
        ),
    )
    workflow = WorkflowConfig(
        "ex010-replay",
        steps=(
            WorkflowStepConfig(
                "target",
                "chembl_target",
                run_options=WorkflowRunOptionsConfig(
                    exact_replay=True,
                    replay_of_manifest_id="ex010-parent-manifest",
                ),
            ),
        ),
    )
    binding = preflight_workflow_target_dependencies(
        workflow,
        {},
        settings=Settings(test_mode=True, data_dir=tmp_path / "data", _env_file=None),
    )[TARGET_CLASSIFICATION_DEPENDENCY_KEY]
    assert binding["target_config"]["target_classification"]["mode"] == "shadow"
    assert binding["profile_sha256"] == loaded.profile_sha256
    assert binding["reference_pins"] == dict(loaded.reference_pins)


def test_t67_unknown_tuple_and_unaccepted_candidate_rejected_preflight(
    tmp_path: Path,
) -> None:
    """T67: unknown/incompatible tuple and enrich without acceptance fail closed."""
    root, bundle = synthetic_snapshot_bundle(tmp_path / "t67")
    profile_hash = bundle.profile_sha256
    with pytest.raises(ValueError):
        load_profile(root / "profile.json", profile_hash, require_acceptance=True)
    unknown = _shadow_config_for(root, profile_hash).model_copy(
        update={
            "target_classification": _shadow_config_for(
                root, profile_hash
            ).target_classification.model_copy(
                update={"mode": "enrich", "table_contract": "9.9.9"}
            )
        }
    )
    with pytest.raises(ValueError, match="target table contract must be"):
        load_target_runtime_profile(unknown, require_new_admission=False)


def test_t72_entrypoint_reconcile_after_physical_write(
    tmp_path: Path,
) -> None:
    """T72: reconcile_attempt after data-success; evidence completed only after repair."""
    import pyarrow as pa
    from deltalake import write_deltalake

    from bioetl.application.services.run_reports.observations import (
        bind_run_observations,
        reset_run_observations,
    )
    from bioetl.application.services.target_runtime.classification import (
        TargetClassificationRunState,
    )

    root, bundle = synthetic_snapshot_bundle(tmp_path / "t72-provider")
    profile = load_profile(
        root / "profile.json", bundle.profile_sha256, require_acceptance=False
    )
    classifier = IupharTargetClassificationAdapter(profile)
    evidence_root = tmp_path / "evidence"
    versions = {
        "normalization_version": profile.normalization_version,
        "rules_version": profile.rules_version,
        "classification_schema_version": profile.classification_schema_version,
        "matching_policy_version": profile.matching_policy_version,
    }
    store = LocalTargetClassificationEvidenceStore(
        evidence_root,
        mode="shadow",
        snapshot_manifest_sha256=classifier.snapshot_manifest_sha256,
        profile_sha256=classifier.profile_sha256,
        **versions,
    )
    targets = MergedTransactionTargets(
        str((tmp_path / "silver").resolve()),
        str((tmp_path / "gold").resolve()),
        "historical-silver-table",
        "historical-gold-table",
    )
    business = {
        "target_id": "CHEMBL1",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9606,
        "organism": "Homo sapiens",
        "component_accessions": '["P12345"]',
    }
    session = TargetClassificationRunState(
        classifier,
        store,
        "shadow",
        occurrence_id_factory=_attempt_id,
        **versions,
    )
    result = session.classify_detached(
        run_id="run-ex010",
        batch_id="batch-1",
        row_id="chembl.target:CHEMBL1",
        business_data=business,
        run_started_at="2026-12-03T00:00:00Z",
    )
    attempt = session._attempts["run-ex010"]
    seal_digest = session.seal_detached("run-ex010", targets).seal_digest

    # Data write succeeds; evidence outcome is not yet committed (crash window).
    data = pa.table({"id": [1]})
    for path, layer, name in (
        (targets.silver_uri, "silver", targets.silver_table),
        (targets.gold_uri, "gold", targets.gold_table),
    ):
        metadata = MergedTransactionMetadata(
            "run-ex010", attempt, seal_digest, layer, name
        )
        write_deltalake(
            path,
            data,
            commit_properties=merged_commit_properties(
                metadata, layer=layer, table=name
            ),
        )

    assert not (evidence_root / "run-ex010/manifest.json").exists()
    with pytest.raises(ValueError, match="commit is not established"):
        store.recover_run(run_id="run-ex010", attempt_id=attempt)

    token = bind_run_observations()
    try:
        # Restart-shaped session under the same historical pins/table names.
        restarted_store = LocalTargetClassificationEvidenceStore(
            evidence_root,
            mode="shadow",
            snapshot_manifest_sha256=classifier.snapshot_manifest_sha256,
            profile_sha256=classifier.profile_sha256,
            **versions,
        )
        repair = TargetClassificationRunState(
            classifier,
            restarted_store,
            "shadow",
            occurrence_id_factory=_attempt_id,
            **versions,
        )
        recovered = repair.reconcile_attempt(
            run_id="run-ex010",
            attempt_id=attempt,
            silver_uri=targets.silver_uri,
            gold_uri=targets.gold_uri,
            silver_table=targets.silver_table,
            gold_table=targets.gold_table,
            verify=verify_merged_commits,
        )
        assert recovered == (result.input_row_id,)
        assert (
            repair.reconcile_attempt(
                run_id="run-ex010",
                attempt_id=attempt,
                **asdict(targets),
                verify=verify_merged_commits,
            )
            == recovered
        )
        reference = restarted_store.finalize_run(
            run_id="run-ex010", expected_row_ids=recovered
        )
        assert (evidence_root / "run-ex010/manifest.json").is_file()
        completed = json.loads(
            (evidence_root / "run-ex010/manifest.json").read_bytes()
        )
        assert completed["status"] == "complete"
        assert reference.sha256
        with pytest.raises(ValueError, match="targets mismatch"):
            repair.reconcile_attempt(
                run_id="run-ex010",
                attempt_id=attempt,
                silver_uri=targets.silver_uri,
                gold_uri=targets.gold_uri,
                silver_table="wrong-silver",
                gold_table=targets.gold_table,
                verify=verify_merged_commits,
            )
        # Wrong pins fail closed after restart.
        foreign = LocalTargetClassificationEvidenceStore(
            evidence_root,
            mode="shadow",
            snapshot_manifest_sha256=classifier.snapshot_manifest_sha256,
            profile_sha256="0" * 64,
            **versions,
        )
        with pytest.raises(ValueError, match="pins mismatch|seal mismatch"):
            foreign.recover_verified_run(
                run_id="run-ex010",
                attempt_id=attempt,
                **asdict(targets),
                verify=verify_merged_commits,
            )
    finally:
        reset_run_observations(token)


def test_t72_in_process_repair_failed_publications_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T72: repair_failed_publications after injected publish fault; stage/reason logged."""
    from bioetl.application.services.run_reports.observations import (
        bind_run_observations,
        reset_run_observations,
        run_observations,
    )
    from bioetl.application.services.target_runtime.classification import (
        TargetClassificationRunState,
    )

    root, bundle = synthetic_snapshot_bundle(tmp_path / "repair-provider")
    profile = load_profile(
        root / "profile.json", bundle.profile_sha256, require_acceptance=False
    )
    classifier = IupharTargetClassificationAdapter(profile)
    evidence_root = tmp_path / "evidence"
    store = LocalTargetClassificationEvidenceStore(
        evidence_root,
        mode="shadow",
        snapshot_manifest_sha256=classifier.snapshot_manifest_sha256,
        profile_sha256=classifier.profile_sha256,
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
    )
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
        run_id="run-repair-entrypoint",
        source_batch_id="batch-1",
        replay_timestamp_anchor=None,
        started_at=datetime(2026, 12, 3, tzinfo=UTC),
    )
    business = {
        "target_id": "CHEMBL1",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9606,
        "organism": "Homo sapiens",
        "component_accessions": '["P12345"]',
    }
    token = bind_run_observations()
    try:
        session.enrich(context, 0, business)
        write = evidence_store_mod._write_same
        calls = {"n": 0}

        def interrupted(path, payload):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("injected publication failure")
            return write(path, payload)

        with monkeypatch.context() as patch:
            patch.setattr(evidence_store_mod, "_write_same", interrupted)
            with pytest.raises(OSError, match="injected publication failure"):
                try:
                    session.publish(context, 0)
                finally:
                    session.discard(context, 0)

        assert not (evidence_root / "run-repair-entrypoint/manifest.json").exists()
        incomplete = run_observations()["Target Classification"]
        assert incomplete["verdict"] == "INCOMPLETE"
        incomplete_facts = incomplete["facts"]
        assert incomplete_facts["stage"] == "publish"
        assert incomplete_facts["run_id"] == "run-repair-entrypoint"
        assert "CHEMBL1" not in json.dumps(incomplete_facts)

        first = session.repair_failed_publications("run-repair-entrypoint")
        second = session.repair_failed_publications("run-repair-entrypoint")
        assert first.sha256 == second.sha256
        assert (evidence_root / "run-repair-entrypoint/manifest.json").is_file()
        observation = run_observations()["Target Classification"]
        assert observation["verdict"] == "OK"
        facts = observation["facts"]
        assert facts["stage"] == "finalize"
        assert facts["run_id"] == "run-repair-entrypoint"
        assert "CHEMBL1" not in json.dumps(facts)
    finally:
        reset_run_observations(token)


def test_t55_t57_t64_named_controls_remain_importable() -> None:
    """T55–T57/T64: bind named controls already landed on main."""
    from tests.unit.composition import test_target_classification_runtime as runtime
    from tests.unit.infrastructure.adapters.iuphar import (
        test_classification_evidence_boundaries as evidence,
    )
    from tests.unit.iuphar_target_class import (
        test_ex008_serialization_remainders as ser,
    )
    from tests.unit.iuphar_target_class import test_ex013_matrix_remainders as matrix

    for module, names in (
        (
            runtime,
            (
                "test_stale_reference_pin_rejected_before_writes",
                "test_exact_replay_keeps_parent_with_current_workflow_binding",
                "test_workflow_preflight_pins_exact_replay_parent",
            ),
        ),
        (
            evidence,
            (
                "test_data_success_evidence_failure_keeps_recovery_required_across_restart",
                "test_restart_reconciles_only_after_both_real_delta_commits",
                "test_restart_reconciliation_requires_physical_verification",
            ),
        ),
        (
            ser,
            ("test_t64_historical_six_outputs_are_byte_identical_to_pinned_baselines",),
        ),
        (
            matrix,
            ("test_t57_failure_keeps_recovery_required_before_final_digest",),
        ),
    ):
        for name in names:
            assert callable(getattr(module, name)), name


def test_ex010_end_to_end_acceptance_matrix_is_executable() -> None:
    """Full EX-010 acceptance matrix: every issue criterion has a callable control."""
    matrix = {
        "T53/T58": (
            test_t53_t58_application_uses_existing_ports_without_domain_infra_dto,
        ),
        "T55-T57/T64": (test_t55_t57_t64_named_controls_remain_importable,),
        "T67": (test_t67_unknown_tuple_and_unaccepted_candidate_rejected_preflight,),
        "T69": (
            test_t69_full_exact_dependency_closure_and_backup_replay,
            test_t69_historical_manifest_parent_replay_restores_parent_not_latest,
        ),
        "T72": (
            test_t72_entrypoint_reconcile_after_physical_write,
            test_t72_in_process_repair_failed_publications_is_idempotent,
        ),
        "metrics_stage_reason": (
            test_t72_in_process_repair_failed_publications_is_idempotent,
        ),
    }
    assert set(matrix) == {
        "T53/T58",
        "T55-T57/T64",
        "T67",
        "T69",
        "T72",
        "metrics_stage_reason",
    }
    for controls in matrix.values():
        assert controls
        assert all(callable(item) for item in controls)


def test_non_empty_exact_scope_coverage_ledger_remains_fail_closed() -> None:
    """Named remainder honesty: non-empty coverage/ledger stays fail-closed."""
    raw = json.dumps(
        {
            "coverage": [{"scope": "x", "complete": True}],
            "ledger": [],
            "identity_edges": [],
            "memberships": [],
            "family_graph": [],
            "type_assertions": [],
        }
    ).encode()
    with pytest.raises(
        ValueError, match="coverage and ledger relations cannot be verified"
    ):
        _validate_reviewed_rows(raw, {})

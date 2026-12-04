"""Real Delta and real post-join/evidence controls for isolated candidates."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import polars as pl
import pyarrow as pa
import pytest
from deltalake import DeltaTable, write_deltalake

from bioetl.application.composite.helpers.target_classification_bundle import (
    feature_bundle,
)
from bioetl.application.composite.helpers.target_classification_features import (
    SOURCE_HASH_FIELD,
)
from bioetl.application.composite.helpers.target_classification_values import (
    source_hashes,
)
from bioetl.application.services.target_runtime.classification import (
    TargetClassificationRunState,
)
from bioetl.composition.bootstrap.assembly.target_classification_runtime import (
    build_composite_candidates,
)
from bioetl.domain.composite.enriched_target_features import (
    composite_classification_row_id,
    composite_classification_run_id,
)
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    LocalTargetClassificationEvidenceStore,
    load_profile,
)
from bioetl.infrastructure.storage.delta.merged_transaction import verify_merged_commits
from bioetl.infrastructure.storage.delta.schema_ops import delta_schema_to_pyarrow
from bioetl.infrastructure.storage.delta.table_ops import read_delta_records
from bioetl.infrastructure.storage.target_composite_candidates import (
    CompositeCandidateRequest,
    freeze_composite_inputs,
)
from tests.helpers.iuphar_snapshot import write_fixture_json
from tests.unit.infrastructure.storage.test_target_migration_composite import (
    OLD_PIN,
    SOURCE_ANCHORS,
    _rehash,
    _scenario,
)
from tests.unit.iuphar_target_class.test_v33_producer_loader import (
    _synthetic_shadow_profile,
)

pytestmark = pytest.mark.unit
_STARTED = datetime(2026, 11, 23, tzinfo=UTC)
_EXTRA_RESOURCE_NAMES = (
    "silver",
    "gold",
    "assay",
    "backup",
    "config",
    "candidate_silver",
    "candidate_gold",
    "candidate_config",
    "evidence",
    "future_resource",
)


def _tree_snapshot(root: Path) -> dict[Path, bytes | None]:
    return {
        path.relative_to(root): path.read_bytes() if path.is_file() else None
        for path in root.rglob("*")
    }


def _request(
    tmp_path: Path, source: str, *, gold_subset: bool = False
) -> CompositeCandidateRequest:
    scenario = _scenario(
        tmp_path / "seed", source=source, gold_subset=gold_subset, checkpoint=True
    )
    source_path = scenario.paths["composite_silver"]
    original = DeltaTable(source_path)
    rows = read_delta_records(original)
    for index, row in enumerate(rows):
        row["chembl.target.taxonomy_id"] = "9606"
        row["uniprot.protein.accession"] = "P12345" if index == 0 else f"P9999{index}"
        row["chembl.target.target_type"] = "SINGLE PROTEIN"
        features = feature_bundle(row, {})
        row["target_classification_completeness"] = features["completeness"]
        row["target_classification_absent_features"] = json.dumps(
            list(features["absent"]), separators=(",", ":")
        )
    _rehash(rows)
    schema = pa.schema(
        [
            *delta_schema_to_pyarrow(original.schema()),
            pa.field("chembl.target.taxonomy_id", pa.string()),
            pa.field("uniprot.protein.accession", pa.string()),
            pa.field("chembl.target.target_type", pa.string()),
        ]
    )
    write_deltalake(
        source_path,
        pa.Table.from_pylist(rows, schema=schema),
        mode="overwrite",
        schema_mode="merge",
    )

    profile_root, document = _synthetic_shadow_profile(tmp_path / "profile")
    profile_path = profile_root / "shadow.json"
    profile_hash = write_fixture_json(profile_path, document)
    profile = load_profile(profile_path, profile_hash, require_acceptance=False)
    adapter = IupharTargetClassificationAdapter(profile, table_contract="3.3.0")
    run_id = "composite-candidate"
    dependencies = {
        "chembl_target": pl.DataFrame(
            {"target_id": ["CHEMBL1"], "content_hash": ["b" * 64]}
        )
    }
    dependency_hashes = source_hashes(dependencies)
    oracle = {}
    for row in rows:
        target = str(row["chembl.target.target_id"])
        business = feature_bundle(row, dependency_hashes)["business"]
        result = adapter.classify_record(
            business,
            input_row_id=composite_classification_row_id(target),
            run_id=composite_classification_run_id(run_id),
            run_started_at=_STARTED.isoformat(),
        )
        oracle[str(row["entity_id"])] = dict(result.projection)

    root = tmp_path / "reports/local/rehearsal"
    root.mkdir(parents=True)
    paths = {
        "composite_silver": source_path,
        "composite_gold": scenario.paths["composite_gold"],
        "candidate_composite_silver": root / "silver",
        "candidate_composite_gold": root / "gold",
    }
    return CompositeCandidateRequest(
        paths=paths,
        workspace=tmp_path,
        rehearsal_root=root,
        evidence_dir=root / "evidence",
        frozen_inputs=freeze_composite_inputs(paths),
        source_profile=source,
        source_profile_sha256=OLD_PIN,
        profile=profile,
        classification_oracle=oracle,
        source_anchor_oracle=SOURCE_ANCHORS,
        run_id=run_id,
        attempt_id="attempt-1",
        started_at=_STARTED,
        dependency_frames=dependencies,
        frozen_dependency_hashes=dependency_hashes,
    )


@pytest.mark.parametrize(("source", "gold_subset"), [("V31", False), ("V32", True)])
def test_builds_real_delta_from_frozen_complete_cohorts(
    tmp_path: Path, source: str, gold_subset: bool
) -> None:
    request = _request(tmp_path, source, gold_subset=gold_subset)
    result = asyncio.run(build_composite_candidates(request))
    assert result["status"] == "complete"
    assert freeze_composite_inputs(request.paths) == request.frozen_inputs
    assert all(
        result["validation"]["history"][layer]["all_available_files_preserved"]
        for layer in ("silver", "gold")
    )
    for layer in ("silver", "gold"):
        before = DeltaTable(request.paths[f"composite_{layer}"])
        after = DeltaTable(request.paths[f"candidate_composite_{layer}"])
        assert after.metadata().id == before.metadata().id
        assert after.version() == before.version() + 1
        assert len(read_delta_records(after)) == (
            2 if layer == "gold" and gold_subset else 3
        )
    candidates = read_delta_records(
        DeltaTable(request.paths["candidate_composite_silver"])
    )
    original_rows = {
        row["entity_id"]: row
        for row in read_delta_records(DeltaTable(request.paths["composite_silver"]))
    }
    assert all(
        row["description"] == original_rows[row["entity_id"]]["description"]
        and row["content_hash"] != original_rows[row["entity_id"]]["content_hash"]
        for row in candidates
    )
    assert all(
        row[SOURCE_HASH_FIELD] == SOURCE_ANCHORS[row["entity_id"]] for row in candidates
    )
    assert all(
        row["target_class_profile_sha256"] == request.profile.profile_sha256
        for row in candidates
    )
    matched = next(row for row in candidates if row["entity_id"] == "entity:1")
    assert matched["iuphar_match_status"] == "matched"
    assert matched["iuphar_target_id"] == "1"
    assert (matched["iuphar_family_name"], matched["iuphar_family_id"]) == (
        "synthetic family",
        "1",
    )
    assert any(row["iuphar_match_status"] == "not_found" for row in candidates)
    evidence = (
        request.evidence_dir
        / composite_classification_run_id(request.run_id)
        / "manifest.json"
    )
    manifest = json.loads(evidence.read_text())
    assert manifest["status"] == "complete"
    assert manifest["row_count"] == 3
    assert manifest["input_row_ids"] == [
        f"composite.target:CHEMBL{i}" for i in (1, 2, 3)
    ]
    artifacts = list(evidence.parent.glob("batches/*/rows/*/classification.json"))
    classifications = [json.loads(path.read_text())[0] for path in artifacts]
    matched_evidence = next(
        item
        for item in classifications
        if item["input_row_id"] == "composite.target:CHEMBL1"
    )
    business = json.loads(matched_evidence["raw_fields"]["source_business_data"])
    taxon = next(
        item for item in business["feature_origins"] if item["feature_id"] == "taxon"
    )
    assert taxon["source_content_hash"] == "b" * 64


def test_build_accepts_disjoint_requested_resources(tmp_path: Path) -> None:
    request = _request(tmp_path, "V31")
    root = request.rehearsal_root / "other-resources"
    write_deltalake(root / "silver", pa.table({"target_id": ["EX014"]}))
    for name in ("gold", "assay", "backup"):
        (root / name).mkdir()
        (root / name / "sentinel").write_bytes(name.encode())
    (root / "config").write_bytes(b"original config")
    before = _tree_snapshot(root)
    paths = {
        **request.paths,
        **{name: root / name for name in _EXTRA_RESOURCE_NAMES},
    }

    result = asyncio.run(build_composite_candidates(replace(request, paths=paths)))

    assert result["status"] == "complete"
    assert _tree_snapshot(root) == before
    assert freeze_composite_inputs(request.paths) == request.frozen_inputs


def test_oracle_mismatch_preserves_sources_and_abandons_prepared_evidence(
    tmp_path: Path,
) -> None:
    request = _request(tmp_path, "V32")
    oracle = {key: dict(value) for key, value in request.classification_oracle.items()}
    oracle["entity:1"]["effective_class"] = "forged"
    with pytest.raises(ValueError, match="differs from oracle"):
        asyncio.run(
            build_composite_candidates(replace(request, classification_oracle=oracle))
        )
    assert freeze_composite_inputs(request.paths) == request.frozen_inputs
    occurrence = request.evidence_dir / composite_classification_run_id(request.run_id)
    assert not (occurrence / "manifest.json").exists()
    outcome = occurrence / "attempts" / request.attempt_id / "outcome.json"
    assert json.loads(outcome.read_text())["status"] == "abandoned"
    assert not request.paths["candidate_composite_silver"].exists()


def test_partial_write_requires_recovery_and_never_completes_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = _request(tmp_path, "V32")
    from bioetl.infrastructure.storage import (
        target_composite_candidate_io as candidate_io,
    )

    write = candidate_io._write_candidate

    def fail_gold(path, source, rows, fields, metadata):
        if metadata.layer == "gold":
            raise OSError("simulated Gold commit failure")
        return write(path, source, rows, fields, metadata)

    monkeypatch.setattr(candidate_io, "_write_candidate", fail_gold)
    monkeypatch.setattr(
        "bioetl.infrastructure.storage.target_composite_candidates._write_candidate",
        fail_gold,
    )
    with pytest.raises(OSError, match="simulated Gold commit failure"):
        asyncio.run(build_composite_candidates(request))
    assert freeze_composite_inputs(request.paths) == request.frozen_inputs
    occurrence = request.evidence_dir / composite_classification_run_id(request.run_id)
    assert not (occurrence / "manifest.json").exists()
    assert any(
        "recovery_required" in path.read_text() for path in occurrence.glob("*.json")
    )
    for layer, increment in (("silver", 1), ("gold", 0)):
        before = DeltaTable(request.paths[f"composite_{layer}"])
        after = DeltaTable(request.paths[f"candidate_composite_{layer}"])
        assert after.version() == before.version() + increment


def test_committed_data_and_failed_evidence_can_be_reconciled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed evidence commit is not reported as a data rollback."""
    request = _request(tmp_path, "V32")

    def fail_commit(*args, **kwargs):
        raise OSError("simulated evidence commit failure")

    with monkeypatch.context() as patch:
        patch.setattr(
            LocalTargetClassificationEvidenceStore, "commit_attempt", fail_commit
        )
        with pytest.raises(OSError, match="simulated evidence commit failure"):
            asyncio.run(build_composite_candidates(request))

    run_id = composite_classification_run_id(request.run_id)
    occurrence = request.evidence_dir / run_id
    assert not (occurrence / "manifest.json").exists()
    assert any(
        "recovery_required" in path.read_text() for path in occurrence.glob("*.json")
    )
    assert freeze_composite_inputs(request.paths) == request.frozen_inputs
    for layer in ("silver", "gold"):
        before = DeltaTable(request.paths[f"composite_{layer}"])
        after = DeltaTable(request.paths[f"candidate_composite_{layer}"])
        assert after.version() == before.version() + 1

    profile = request.profile
    store = LocalTargetClassificationEvidenceStore(
        request.evidence_dir,
        mode="enrich",
        snapshot_manifest_sha256=profile.snapshot.snapshot_manifest_sha256,
        profile_sha256=profile.profile_sha256,
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
    )
    state = TargetClassificationRunState(
        classifier=IupharTargetClassificationAdapter(profile, table_contract="3.3.0"),
        evidence=store,
        mode="enrich",
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
    )
    silver = request.paths["candidate_composite_silver"].resolve()
    gold = request.paths["candidate_composite_gold"].resolve()
    recovered = state.reconcile_attempt(
        run_id=run_id,
        attempt_id=request.attempt_id,
        silver_uri=str(silver),
        gold_uri=str(gold),
        silver_table=silver.name,
        gold_table=gold.name,
        verify=verify_merged_commits,
    )
    assert recovered == tuple(f"composite.target:CHEMBL{i}" for i in (1, 2, 3))
    state.repair_failed_publications(run_id)
    manifest = json.loads((occurrence / "manifest.json").read_text())
    assert manifest["status"] == "complete"
    assert manifest["input_row_ids"] == list(recovered)
    assert freeze_composite_inputs(request.paths) == request.frozen_inputs


def test_frozen_source_change_fails_before_writes(tmp_path: Path) -> None:
    request = _request(tmp_path, "V31")
    path = request.paths["composite_silver"]
    table = DeltaTable(path)
    write_deltalake(
        path,
        pa.Table.from_pylist(
            read_delta_records(table), schema=delta_schema_to_pyarrow(table.schema())
        ),
        mode="overwrite",
    )
    with pytest.raises(ValueError, match="sources differ from the frozen"):
        asyncio.run(build_composite_candidates(request))
    assert not request.evidence_dir.exists()
    assert not request.paths["candidate_composite_silver"].exists()


def test_dependency_hash_drift_fails_before_evidence(tmp_path: Path) -> None:
    request = _request(tmp_path, "V31")
    changed = {
        "chembl_target": pl.DataFrame(
            {"target_id": ["CHEMBL1"], "content_hash": ["c" * 64]}
        )
    }
    with pytest.raises(ValueError, match="dependency hashes differ from the frozen"):
        asyncio.run(
            build_composite_candidates(replace(request, dependency_frames=changed))
        )
    assert freeze_composite_inputs(request.paths) == request.frozen_inputs
    assert not request.evidence_dir.exists()


@pytest.mark.parametrize("outside", [False, True])
def test_candidate_destinations_are_fenced_from_sources_and_rehearsal(
    tmp_path: Path, outside: bool
) -> None:
    request = _request(tmp_path, "V31")
    paths = dict(request.paths)
    paths["candidate_composite_silver"] = (
        tmp_path / "outside" if outside else paths["composite_silver"]
    )
    with pytest.raises(ValueError, match="rehearsal root|disjoint"):
        asyncio.run(build_composite_candidates(replace(request, paths=paths)))
    assert freeze_composite_inputs(request.paths) == request.frozen_inputs
    assert not request.evidence_dir.exists()


def test_candidate_lock_cannot_overlap_an_output(tmp_path: Path) -> None:
    request = _request(tmp_path, "V31")
    paths = dict(request.paths)
    paths["candidate_composite_gold"] = request.rehearsal_root / "silver.write.lock"
    with pytest.raises(ValueError, match="lock overlaps another resource"):
        asyncio.run(build_composite_candidates(replace(request, paths=paths)))
    assert freeze_composite_inputs(request.paths) == request.frozen_inputs
    assert not request.evidence_dir.exists()


@pytest.mark.parametrize("resource_name", _EXTRA_RESOURCE_NAMES)
def test_outputs_cannot_overlap_any_requested_resource(
    tmp_path: Path, resource_name: str
) -> None:
    request = _request(tmp_path, "V31")
    source = request.rehearsal_root / "preserved" / "source"
    write_deltalake(source, pa.table({"target_id": ["EX014"]}))
    before = _tree_snapshot(source)

    for output_name in (
        "evidence",
        "candidate_composite_silver",
        "candidate_composite_gold",
    ):
        reserved = request.rehearsal_root / "reserved"
        for resource, destination in (
            (source, source / "nested"),
            (reserved / "nested", reserved),
            (reserved, reserved),
        ):
            paths = {**request.paths, resource_name: resource}
            if output_name == "evidence":
                conflicting = replace(request, paths=paths, evidence_dir=destination)
            else:
                paths[output_name] = destination
                conflicting = replace(request, paths=paths)

            with pytest.raises(ValueError, match="output paths must be disjoint"):
                asyncio.run(build_composite_candidates(conflicting))

            assert _tree_snapshot(source) == before
            assert freeze_composite_inputs(request.paths) == request.frozen_inputs
            assert not conflicting.evidence_dir.exists()
            for layer in ("silver", "gold"):
                candidate = paths[f"candidate_composite_{layer}"]
                assert not candidate.exists()
                assert not candidate.with_name(candidate.name + ".write.lock").exists()


@pytest.mark.parametrize("resource_name", _EXTRA_RESOURCE_NAMES)
@pytest.mark.parametrize("layer", ["silver", "gold"])
def test_candidate_locks_cannot_overlap_any_requested_resource(
    tmp_path: Path, resource_name: str, layer: str
) -> None:
    request = _request(tmp_path, "V31")
    source = request.rehearsal_root / "preserved" / "source"
    write_deltalake(source, pa.table({"target_id": ["EX014"]}))
    before = _tree_snapshot(source)
    candidate = request.paths[f"candidate_composite_{layer}"]
    lock = candidate.with_name(candidate.name + ".write.lock")

    for resource in (lock, lock / "nested"):
        paths = {**request.paths, "source_table": source, resource_name: resource}
        with pytest.raises(ValueError, match="lock overlaps another resource"):
            asyncio.run(build_composite_candidates(replace(request, paths=paths)))

        assert _tree_snapshot(source) == before
        assert freeze_composite_inputs(request.paths) == request.frozen_inputs
        assert not request.evidence_dir.exists()
        assert not lock.exists()
        assert not any(
            paths[f"candidate_composite_{item}"].exists() for item in ("silver", "gold")
        )

    lock.write_bytes(b"reserved lock path")
    paths = {**request.paths, "source_table": source, resource_name: lock}
    with pytest.raises(ValueError, match="lock overlaps another resource"):
        asyncio.run(build_composite_candidates(replace(request, paths=paths)))
    assert lock.read_bytes() == b"reserved lock path"
    assert _tree_snapshot(source) == before
    assert not request.evidence_dir.exists()


def test_source_version_mismatch_fails_before_evidence(tmp_path: Path) -> None:
    request = _request(tmp_path, "V31")
    with pytest.raises(ValueError, match="source classification profile mismatch"):
        asyncio.run(build_composite_candidates(replace(request, source_profile="V32")))
    assert not request.evidence_dir.exists()

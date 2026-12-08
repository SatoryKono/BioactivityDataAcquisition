"""Verify independently pinned inputs for a four-table synthetic rehearsal."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import orjson
import yaml
from deltalake import DeltaTable

from bioetl.domain.config.composite_classification_features import (
    composite_target_scope,
)
from bioetl.domain.types.merged_transaction import (
    MergedTransactionMetadata,
    MergedTransactionTargets,
)
from bioetl.infrastructure.adapters.iuphar import LocalTargetClassificationEvidenceStore
from bioetl.infrastructure.adapters.iuphar.snapshot_loader import LoadedIupharProfile
from bioetl.infrastructure.storage.delta.merged_transaction import verify_merged_commits
from bioetl.infrastructure.storage.delta.table_ops import read_delta_records
from bioetl.infrastructure.storage.target_candidate_output import _input_facts
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_classification_migration_state import (
    TargetMigrationJournal,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    is_synthetic_rehearsal,
    validate_deployment_binding,
    validate_rehearsal_dependencies,
)
from bioetl.infrastructure.storage.target_migration_classification_checks import (
    verify_v33_reference_projections,
)
from bioetl.infrastructure.storage.target_migration_composite import (
    CompositeRuntimePolicy,
    _target_id,
    validate_composite_target_candidate,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    _DependencyCollector,
    _local_path,
    isolate_synthetic_old_dependencies,
)
from bioetl.infrastructure.storage.target_migration_synthetic import (
    load_synthetic_rehearsal_profile,
)
from iuphar_target_class.stage0.io import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_file,
)


@dataclass(frozen=True, slots=True)
class StandaloneRehearsalEvidence:
    """Pins supplied independently of the candidate tables and journal."""

    input_manifest: Path
    input_manifest_sha256: str
    standalone_manifest: Path
    standalone_manifest_sha256: str


@dataclass(frozen=True, slots=True)
class CompositeRehearsalEvidence(StandaloneRehearsalEvidence):
    """Pins for the four-table rehearsal, including its replay and oracles."""

    composite_manifest: Path
    composite_manifest_sha256: str
    composite_attempt_id: str
    classification_oracle: Mapping[str, Mapping[str, str | None]]
    source_anchor_oracle: Mapping[str, str]


def assert_composite_rehearsal_context(
    paths: dict[str, Path],
    deployment: TargetDeploymentBinding | None,
    evidence: CompositeRehearsalEvidence | None,
    *,
    synthetic: bool,
    destination_profile: str,
) -> None:
    """Require all independent pins and paths only for isolated V33 rehearsal."""
    if synthetic and (
        destination_profile != "V33"
        or deployment is None
        or evidence is None
        or "composite_silver" not in paths
    ):
        raise ValueError("V33 rehearsal requires four tables and pinned evidence")
    if not synthetic and evidence is not None:
        raise ValueError("composite rehearsal evidence is restricted to V33 rehearsal")


def assert_rehearsal_or_live_cutover(
    checked: dict[str, Path],
    workspace: Path,
    state: TargetMigrationJournal,
    source_profile: str,
    deployment: TargetDeploymentBinding | None,
    rehearsal_evidence: CompositeRehearsalEvidence | None,
    *,
    synthetic: bool,
    runtime_policy: CompositeRuntimePolicy | None = None,
) -> None:
    """Replay synthetic evidence or apply the normal live-promotion gate."""
    from bioetl.infrastructure.storage.target_contract_transition import (
        assert_live_promotion_allowed,
    )
    from bioetl.infrastructure.storage.target_migration_validation import (
        _candidate_table_contract,
    )

    plan = dict(state)
    plan["table_contract"] = _candidate_table_contract(checked)
    if synthetic and deployment is not None and rehearsal_evidence is not None:
        if plan["table_contract"] != "3.3.0":
            raise ValueError("synthetic rehearsal requires contract 3.3.0")
        if runtime_policy is None:
            raise ValueError("synthetic rehearsal requires a CompositeRuntimePolicy")
        replay = validate_composite_rehearsal(
            checked,
            workspace,
            deployment,
            source_profile,
            tuple(state["legacy_include_fields"]),
            rehearsal_evidence,
            runtime_policy,
        )
        if replay != state["validation"].get("composite"):
            raise ValueError("composite rehearsal evidence changed since preparation")
    else:
        assert_live_promotion_allowed(plan)


def _read_document(path: Path, expected: str) -> dict[str, object]:
    payload = path.read_bytes()
    if sha256_bytes(payload) != expected:
        raise ValueError("synthetic rehearsal evidence digest mismatch")
    document = orjson.loads(payload)
    if not isinstance(document, dict):
        raise ValueError("synthetic rehearsal evidence must be an object")
    return document


def _verify_composite_evidence(
    paths: dict[str, Path],
    profile: LoadedIupharProfile,
    evidence: CompositeRehearsalEvidence,
    rows: list[dict[str, object]],
    policy: CompositeRuntimePolicy,
) -> None:
    manifest = _read_document(
        evidence.composite_manifest, evidence.composite_manifest_sha256
    )
    expected_ids = sorted(
        policy.classification_row_id(_target_id(row, policy.target_id_columns))
        for row in rows
    )
    run_id = manifest.get("run_id")
    if (
        manifest.get("artifact") != "bioetl_iuphar_pipeline_evidence"
        or manifest.get("status") != "complete"
        or manifest.get("profile_sha256") != profile.profile_sha256
        or manifest.get("row_count") != len(rows)
        or manifest.get("input_row_ids") != expected_ids
        or not isinstance(run_id, str)
    ):
        raise ValueError("composite classification evidence is incomplete")
    store = LocalTargetClassificationEvidenceStore(
        evidence.composite_manifest.parent.parent,
        mode="enrich",
        snapshot_manifest_sha256=profile.snapshot.snapshot_manifest_sha256,
        profile_sha256=profile.profile_sha256,
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
    )
    targets = MergedTransactionTargets(
        str(paths["candidate_composite_silver"]),
        str(paths["candidate_composite_gold"]),
        paths["candidate_composite_silver"].name,
        paths["candidate_composite_gold"].name,
    )
    if (
        store.sealed_targets(run_id=run_id, attempt_id=evidence.composite_attempt_id)
        != targets
    ):
        raise ValueError("composite evidence seal targets differ from candidates")
    attempt = (
        evidence.composite_manifest.parent / "attempts" / evidence.composite_attempt_id
    )
    digest = sha256_file(attempt / "seal.json")
    if orjson.loads((attempt / "outcome.json").read_bytes()) != {
        "status": "committed",
        "seal_sha256": digest,
    }:
        raise ValueError("composite classification evidence was not committed")
    if not verify_merged_commits(
        targets.silver_uri,
        targets.gold_uri,
        silver=MergedTransactionMetadata(
            run_id,
            evidence.composite_attempt_id,
            digest,
            "silver",
            targets.silver_table,
        ),
        gold=MergedTransactionMetadata(
            run_id, evidence.composite_attempt_id, digest, "gold", targets.gold_table
        ),
    ):
        raise ValueError("composite candidates do not bind the completed evidence")


def _verify_cross_table_cohorts(
    paths: dict[str, Path], policy: CompositeRuntimePolicy
) -> None:
    for layer in ("silver", "gold"):
        standalone = read_delta_records(DeltaTable(str(paths[f"candidate_{layer}"])))
        composite = read_delta_records(
            DeltaTable(str(paths[f"candidate_composite_{layer}"]))
        )
        target_ids = {
            row["target_id"]
            for row in standalone
            if row.get("_is_current") is not False
        }
        if (
            not {_target_id(row, policy.target_id_columns) for row in composite}
            <= target_ids
        ):
            raise ValueError(f"Composite {layer} target cohort lacks standalone FK")


def _verify_standalone_build(
    paths: dict[str, Path],
    binding: TargetDeploymentBinding,
    source_profile: str,
    legacy_include_fields: tuple[str, ...],
    evidence: StandaloneRehearsalEvidence,
) -> None:
    """Verify the source freeze and completed standalone build against live bytes."""
    frozen = _read_document(evidence.input_manifest, evidence.input_manifest_sha256)
    if (
        frozen.get("artifact") != "bioetl_target_candidate_inputs"
        or frozen.get("schema_version") != 1
        or frozen.get("source_profile") != source_profile
        or frozen.get("legacy_include_fields") != list(legacy_include_fields)
        or frozen.get("inputs") != _input_facts(paths)
    ):
        raise ValueError("synthetic rehearsal source freeze differs")
    standalone = _read_document(
        evidence.standalone_manifest, evidence.standalone_manifest_sha256
    )
    if (
        standalone.get("artifact") != "bioetl_target_candidate_build"
        or standalone.get("status") != "complete"
        or standalone.get("input_manifest_sha256") != evidence.input_manifest_sha256
        or standalone.get("deployment") != binding.document()
        or standalone.get("candidate_files")
        != {
            name: _tree_hashes(paths[name])
            for name in ("candidate_silver", "candidate_gold")
        }
    ):
        raise ValueError("standalone candidate build evidence differs")


def validate_composite_rehearsal(
    paths: dict[str, Path],
    workspace: Path,
    binding: TargetDeploymentBinding,
    source_profile: str,
    legacy_include_fields: tuple[str, ...],
    evidence: CompositeRehearsalEvidence,
    runtime_policy: CompositeRuntimePolicy,
) -> dict[str, object]:
    """Revalidate source freeze, candidates, profile bindings and pure projection."""
    workspace = workspace.resolve(strict=True)
    names = {
        path.relative_to(workspace).as_posix(): digest
        for path, digest in (
            (evidence.input_manifest, evidence.input_manifest_sha256),
            (evidence.standalone_manifest, evidence.standalone_manifest_sha256),
            (evidence.composite_manifest, evidence.composite_manifest_sha256),
        )
    }
    validate_rehearsal_dependencies(
        paths, names, workspace=workspace, binding=binding.document()
    )
    _verify_standalone_build(
        paths, binding, source_profile, legacy_include_fields, evidence
    )
    profile = load_synthetic_rehearsal_profile(paths, workspace, binding)
    source = yaml.safe_load(paths["config"].read_bytes())
    source_pin = source["pipeline"]["target_classification"]["snapshot_manifest_sha256"]
    result = validate_composite_target_candidate(
        paths,
        source_profile=source_profile,
        source_profile_sha256=source_pin,
        candidate_profile_sha256=profile.profile_sha256,
        classification_oracle=evidence.classification_oracle,
        source_anchor_oracle=evidence.source_anchor_oracle,
        runtime_policy=runtime_policy,
    )
    _verify_cross_table_cohorts(paths, runtime_policy)
    rows = read_delta_records(DeltaTable(str(paths["candidate_composite_silver"])))
    projections = [
        {
            **row,
            "target_id": _target_id(row, runtime_policy.target_id_columns),
            **dict.fromkeys(("target_type", "taxonomy_id", "organism")),
            **composite_target_scope(row),
        }
        for row in rows
    ]
    gold = read_delta_records(DeltaTable(str(paths["candidate_composite_gold"])))
    verify_v33_reference_projections({"silver": projections, "gold": gold}, profile)
    _verify_composite_evidence(paths, profile, evidence, rows, runtime_policy)
    result["frozen_sha256"] = evidence.input_manifest_sha256
    result["standalone_manifest_sha256"] = evidence.standalone_manifest_sha256
    result["composite_manifest_sha256"] = evidence.composite_manifest_sha256
    result["oracle_sha256"] = sha256_bytes(
        canonical_json_bytes(
            {
                "classification": evidence.classification_oracle,
                "source_anchors": evidence.source_anchor_oracle,
            }
        )
    )
    return result


def collect_synthetic_rehearsal_dependencies(
    paths: dict[str, Path],
    workspace: Path,
    binding: TargetDeploymentBinding,
    evidence: CompositeRehearsalEvidence,
) -> dict[str, str]:
    """Preserve old and new typed profile closures and completed evidence."""
    if not is_synthetic_rehearsal(binding):
        raise ValueError("old profile copies are restricted to synthetic rehearsal")
    validate_deployment_binding(paths, binding)
    workspace = workspace.resolve(strict=True)
    dependencies = isolate_synthetic_old_dependencies(
        workspace=workspace,
        config=paths["config"],
        config_sha256=binding.original_config_sha256,
        rehearsal_root=Path(binding.rehearsal_root),
        create=False,
    )
    dependencies[paths["config"].relative_to(workspace).as_posix()] = (
        binding.original_config_sha256
    )
    candidate = yaml.safe_load(paths["candidate_config"].read_bytes())
    classification = candidate["pipeline"]["target_classification"]
    profile = _local_path(
        workspace, classification["snapshot_manifest"], base=workspace
    )
    collector = _DependencyCollector(workspace)
    collector.add(paths["candidate_config"])
    collector.document(profile, "profile", binding.profile_sha256)
    for path in (evidence.input_manifest, evidence.standalone_manifest):
        collector.add(path)
    collector.document(
        evidence.composite_manifest,
        "pipeline_proof",
        evidence.composite_manifest_sha256,
    )
    attempt = (
        evidence.composite_manifest.parent / "attempts" / evidence.composite_attempt_id
    )
    for path in sorted(attempt.rglob("*")):
        if path.is_file():
            collector.add(path)
    standalone = _read_document(
        evidence.standalone_manifest, evidence.standalone_manifest_sha256
    )
    standalone_evidence = standalone["evidence_manifest"]
    if not isinstance(standalone_evidence, dict):
        raise ValueError("standalone evidence manifest reference is invalid")
    uri = standalone_evidence.get("immutable_uri")
    digest = standalone_evidence.get("sha256")
    if not isinstance(uri, str) or not isinstance(digest, str):
        raise ValueError("standalone evidence manifest reference is invalid")
    location = _local_path(workspace, uri, base=evidence.standalone_manifest.parent)
    collector.document(location, "pipeline_proof", digest)
    copy_root = (
        Path(binding.rehearsal_root) / ".synthetic-old-profile-closure"
    ).relative_to(workspace)
    old_sources = {
        Path(name).relative_to(copy_root).as_posix()
        for name in dependencies
        if Path(name).is_relative_to(copy_root)
    }
    if old_sources.intersection(collector.dependencies):
        raise ValueError(
            "synthetic rehearsal evidence overlaps active old dependencies"
        )
    for relative, digest in collector.dependencies.items():
        if relative in dependencies and dependencies[relative] != digest:
            raise ValueError("synthetic rehearsal dependency changed during collection")
        dependencies[relative] = digest
    validate_rehearsal_dependencies(
        paths, dependencies, workspace=workspace, binding=binding.document()
    )
    return dict(sorted(dependencies.items()))


def collect_v34_rehearsal_dependencies(
    paths: dict[str, Path],
    workspace: Path,
    binding: TargetDeploymentBinding,
    fields: tuple[str, ...],
    evidence: StandaloneRehearsalEvidence,
) -> dict[str, str]:
    """Bind a standalone candidate to the pinned source and build manifests."""
    from bioetl.infrastructure.storage.target_deployment_binding import (
        validate_rehearsal_paths,
    )
    from bioetl.infrastructure.storage.target_migration_dependencies import (
        collect_target_dependencies,
    )
    from bioetl.infrastructure.storage.target_migration_validation import (
        _candidate_table_contract,
    )

    if (
        binding.role != "rehearsal"
        or is_synthetic_rehearsal(binding)
        or "composite_config" in paths
        or _candidate_table_contract(paths) != "3.4.0"
        or _candidate_table_contract({"candidate_config": paths["config"]}) != "3.1.0"
    ):
        raise ValueError("V34 requires an isolated standalone V31 to V34 rehearsal")
    root = Path(binding.rehearsal_root)
    validate_rehearsal_paths(
        {
            **paths,
            "input_manifest": evidence.input_manifest,
            "standalone_manifest": evidence.standalone_manifest,
        },
        workspace=workspace,
        rehearsal_root=root,
    )
    _verify_standalone_build(paths, binding, "V31", fields, evidence)
    collector = _DependencyCollector(workspace.resolve(strict=True))
    collector.add(evidence.input_manifest, evidence.input_manifest_sha256)
    build = _read_document(
        evidence.standalone_manifest, evidence.standalone_manifest_sha256
    )
    collector.add(evidence.standalone_manifest, evidence.standalone_manifest_sha256)
    if build.get("schema_version") != 1:
        raise ValueError("unsupported V34 candidate build manifest schema")
    reference = build.get("evidence_manifest")
    if not isinstance(reference, dict):
        raise ValueError("V34 build needs its pinned classification evidence")
    uri, digest = reference.get("immutable_uri"), reference.get("sha256")
    if not isinstance(uri, str) or not isinstance(digest, str):
        raise ValueError("V34 build needs its pinned classification evidence")
    location = _local_path(workspace, uri, base=evidence.standalone_manifest.parent)
    collector.document(location, "pipeline_proof", digest)
    # This copies the runtime closure, including the accepted receipt bytes.
    # Historical acceptance archives are outside this engineering occurrence.
    dependencies = collect_target_dependencies(
        workspace=workspace,
        configs=(paths["candidate_config"],),
        include_acceptance_proofs=False,
    )
    validate_rehearsal_dependencies(
        paths,
        dependencies | collector.dependencies,
        workspace=workspace,
        binding=binding.document(),
    )
    old = isolate_synthetic_old_dependencies(
        workspace=workspace,
        config=paths["config"],
        config_sha256=binding.original_config_sha256,
        rehearsal_root=root,
        create=True,
        include_acceptance_proofs=False,
    )
    original_config = paths["config"].relative_to(workspace.resolve()).as_posix()
    old[original_config] = binding.original_config_sha256
    return dict(sorted((old | dependencies | collector.dependencies).items()))

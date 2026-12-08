"""Build additive target candidates from frozen persisted rows, never refetch."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import cast

import orjson

from bioetl.domain.normalization.profiles.base import NormalizationProfile
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v31_normalization_profile,
    target_v32_normalization_profile,
    target_v33_normalization_profile,
    target_v34_normalization_profile,
)
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    LocalTargetClassificationEvidenceStore,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_models import LoadedIupharProfile
from bioetl.infrastructure.storage.target_candidate_output import (
    _input_facts,
    _safe_output,
)
from bioetl.infrastructure.storage.target_candidate_source_validation import (
    _active_candidate_rows,
    _validate_frozen_v32_rows,
    _verify_layer_source,
)
from bioetl.infrastructure.storage.target_classification_migration import (
    TargetMigrationPaths,
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    is_synthetic_rehearsal,
    migration_lock_root,
    validate_deployment_binding,
    validate_rehearsal_paths,
)
from bioetl.infrastructure.storage.target_migration_candidate_restoration import (
    _append_frozen_restoration,
    _cohort_keys,
    _frozen_restoration,
)
from bioetl.infrastructure.storage.target_migration_classification_checks import (
    _classify_candidate_rows,
    classification_fields,
)
from bioetl.infrastructure.storage.target_migration_classification_checks import (
    assert_candidate_cohort_closure as _assert_candidate_cohort_closure,
)
from bioetl.infrastructure.storage.target_migration_classification_checks import (
    verify_candidate_hashes as _verify_candidate_hashes,
)
from bioetl.infrastructure.storage.target_migration_classification_checks import (
    verify_source_classifications as _verify_source_classifications,
)
from bioetl.infrastructure.storage.target_migration_classification_checks import (
    verify_v33_reference_projections as _verify_v33_reference_projections,
)
from bioetl.infrastructure.storage.target_migration_physical import (
    _candidate_layer_schema as _candidate_layer_schema,
)
from bioetl.infrastructure.storage.target_migration_physical import (
    _check_candidate_destinations,
    _write_layer,
)
from bioetl.infrastructure.storage.target_migration_profile_validation import (
    _candidate_source_policy,
    _frozen_v31_hash_fields,
)
from bioetl.infrastructure.storage.target_migration_row_ops import (
    by_id as _by_id,
)
from bioetl.infrastructure.storage.target_migration_row_ops import (
    read_delta as _read_delta,
)
from bioetl.infrastructure.storage.target_migration_synthetic import (
    load_synthetic_rehearsal_profile,
)
from bioetl.infrastructure.storage.target_migration_validation import (
    _candidate_table_contract,
    _load_candidate_profile,
    compare_target_rows,
    validate_target_candidate,
)
from iuphar_target_class.stage0.io import canonical_json_bytes, sha256_file

_Rows = list[dict[str, object]]


@dataclass(frozen=True, slots=True)
class TargetCandidateBuildRequest:
    paths: TargetMigrationPaths
    input_manifest: Path
    input_manifest_sha256: str
    output_dir: Path
    legacy_include_fields: tuple[str, ...]
    run_id: str
    run_started_at: str
    deployment: TargetDeploymentBinding
    source_profile: str = "V30"


def freeze_target_inputs(
    paths: TargetMigrationPaths,
    *,
    legacy_include_fields: tuple[str, ...],
    output: Path,
    restoration_manifest: Path | None = None,
    source_profile: str = "V30",
    deployment: TargetDeploymentBinding | None = None,
) -> dict[str, object]:
    """Record stable table versions/files/cohorts without writing a source table."""
    checked = paths.checked(allow_composite=is_synthetic_rehearsal(deployment))
    migration_lock_root(checked, workspace=paths.workspace, binding=deployment)
    if deployment is not None:
        validate_deployment_binding(checked, deployment)
        artifacts = {"input_manifest": output}
        if restoration_manifest is not None:
            artifacts["restoration_manifest"] = restoration_manifest
        _validate_rehearsal_artifacts(paths, checked, deployment, artifacts)
    _safe_output(output, paths, directory=False)
    workspace = paths.workspace.resolve()
    relative_output = output.resolve().relative_to(workspace)
    safe_output = workspace.joinpath(*relative_output.parts)
    before = _input_facts(checked)
    silver, gold = _read_delta(checked["silver"]), _read_delta(checked["gold"])
    if source_profile not in {"V30", "V31", "V32"}:
        raise ValueError("unsupported target source profile")
    existing = source_profile in {"V31", "V32"}
    if existing and restoration_manifest is not None:
        raise ValueError("existing classification source requires unchanged cohorts")
    if source_profile == "V32":
        _validate_frozen_v32_rows(silver, gold, legacy_include_fields)
    else:
        compare_target_rows(silver, silver, legacy_include_fields, refresh_v31=existing)
        compare_target_rows(gold, gold, legacy_include_fields, refresh_v31=existing)
    if not {identity for (identity, _), _row in _by_id(gold).items()}.issubset(
        identity for (identity, _), _row in _by_id(silver).items()
    ):
        raise ValueError("original Gold targets have no persisted Silver source")
    closure_gold, restoration_record = _frozen_restoration(
        paths.workspace, checked, restoration_manifest
    )
    _assert_candidate_cohort_closure(checked, [*gold, *closure_gold])
    if _input_facts(checked) != before:
        raise ValueError("source changed during target input freeze")
    document: dict[str, object] = {
        "artifact": "bioetl_target_candidate_inputs",
        "schema_version": 1,
        "inputs": before,
        "cohorts": _cohort_keys(silver, gold),
        "legacy_include_fields": list(legacy_include_fields),
        "fk_restoration": restoration_record,
    }
    if existing:
        document["source_profile"] = source_profile
    safe_output.parent.mkdir(parents=True, exist_ok=True)
    with safe_output.open("xb") as handle:
        handle.write(canonical_json_bytes(document))
    return document


def _verified_inputs(
    request: TargetCandidateBuildRequest, checked: dict[str, Path]
) -> dict[str, object]:
    """Verify the frozen manifest and unchanged source facts before building."""
    if sha256_file(request.input_manifest) != request.input_manifest_sha256:
        raise ValueError("target input manifest digest mismatch")
    document = orjson.loads(request.input_manifest.read_bytes())
    if (
        document.get("artifact") != "bioetl_target_candidate_inputs"
        or document.get("schema_version") != 1
    ):
        raise ValueError("unsupported target input freeze")
    if document.get("source_profile", "V30") != request.source_profile:
        raise ValueError("target frozen source profile differs")
    if document.get("legacy_include_fields") != list(request.legacy_include_fields):
        raise ValueError("target frozen hash policy differs")
    if document.get("inputs") != _input_facts(checked):
        raise ValueError("target sources differ from the frozen occurrence")
    return cast("dict[str, object]", document)


def _validate_rehearsal_artifacts(
    paths: TargetMigrationPaths,
    checked: dict[str, Path],
    deployment: TargetDeploymentBinding,
    artifacts: dict[str, Path],
) -> None:
    if deployment.role != "rehearsal":
        return
    workspace = paths.workspace.resolve(strict=True)
    if str(workspace) != deployment.approved_workspace:
        raise ValueError("rehearsal workspace differs from the binding")
    validate_rehearsal_paths(
        {**checked, **artifacts},
        workspace=workspace,
        rehearsal_root=Path(deployment.rehearsal_root),
    )


def _verify_built_cohorts(
    request: TargetCandidateBuildRequest,
    checked: dict[str, Path],
    layers: tuple[tuple[str, _Rows, _Rows, _Rows], ...],
    profile: LoadedIupharProfile,
    contract: str,
    fields: tuple[str, ...],
    normalization: NormalizationProfile,
    *,
    migrate_v33: bool,
    refresh_v31: bool,
) -> None:
    """Validate source equivalence, admitted projections and hashes before writing."""
    for name, source, old, new in layers:
        _verify_layer_source(
            name,
            source,
            old,
            new,
            request.legacy_include_fields,
            request.source_profile,
            contract,
            migrate_v33=migrate_v33,
            refresh_v31=refresh_v31,
        )
    candidates = {name: new for name, _, _, new in layers}
    if contract == "3.3.0":
        _verify_v33_reference_projections(
            dict(candidates), profile, preserve_closed_gold=refresh_v31 or migrate_v33
        )
    _verify_source_classifications(
        dict(candidates),
        profile,
        contract,
        preserve_closed_gold=refresh_v31 or migrate_v33,
    )
    for name, new in candidates.items():
        _verify_candidate_hashes(
            _active_candidate_rows(name, new, migrate_v33=migrate_v33),
            fields,
            normalization,
        )
    _assert_candidate_cohort_closure(checked, candidates["gold"])


def _write_and_validate_candidates(
    request: TargetCandidateBuildRequest,
    checked: dict[str, Path],
    contract: str,
    silver: list[dict[str, object]],
    gold: list[dict[str, object]],
    restoration_manifest: Path | None,
    *,
    refresh_v31: bool,
) -> dict[str, object]:
    """Write Silver and Gold, then validate the persisted candidates."""
    for name, rows in (("silver", silver), ("gold", gold)):
        _write_layer(
            checked["candidate_" + name],
            checked[name],
            rows,
            classification_fields(contract),
            widen_gold_taxonomy=contract == "3.4.0" and name == "gold",
            refresh_v31=refresh_v31,
            source_profile=request.source_profile,
        )
    return validate_target_candidate(
        checked,
        request.legacy_include_fields,
        workspace=request.paths.workspace,
        restoration_manifest=restoration_manifest,
        source_profile=request.source_profile,
        synthetic_binding=(
            request.deployment if is_synthetic_rehearsal(request.deployment) else None
        ),
    )


def _finalize_candidate_build(
    request: TargetCandidateBuildRequest,
    checked: dict[str, Path],
    validation: dict[str, object],
    store: LocalTargetClassificationEvidenceStore,
    row_ids: list[str],
) -> dict[str, object]:
    """Publish the completed evidence and immutable candidate build manifest."""
    evidence = store.finalize_run(
        run_id=request.run_id, expected_row_ids=tuple(sorted(row_ids))
    )
    manifest: dict[str, object] = {
        "artifact": "bioetl_target_candidate_build",
        "schema_version": 1,
        "status": "complete",
        "run_id": request.run_id,
        "input_manifest_sha256": request.input_manifest_sha256,
        "deployment": request.deployment.document(),
        "validation": validation,
        "evidence_manifest": {"immutable_uri": evidence.uri, "sha256": evidence.sha256},
        "candidate_files": {
            name: _tree_hashes(checked[name])
            for name in ("candidate_silver", "candidate_gold")
        },
    }
    with (request.output_dir / "build-manifest.json").open("xb") as handle:
        handle.write(canonical_json_bytes(manifest))
    return manifest


def _classification_store(
    output_dir: Path, profile: LoadedIupharProfile
) -> LocalTargetClassificationEvidenceStore:
    """Bind candidate evidence to the exact selected classification profile."""
    return LocalTargetClassificationEvidenceStore(
        output_dir / "classification",
        mode="enrich",
        snapshot_manifest_sha256=profile.snapshot.snapshot_manifest_sha256,
        profile_sha256=profile.profile_sha256,
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
    )


def _normalization_for_contract(contract: str) -> NormalizationProfile:
    if contract == "3.4.0":
        return target_v34_normalization_profile()
    if contract == "3.3.0":
        return target_v33_normalization_profile()
    if contract == "3.2.0":
        return target_v32_normalization_profile()
    return target_v31_normalization_profile()


def _load_build_profile(
    request: TargetCandidateBuildRequest, checked: dict[str, Path]
) -> LoadedIupharProfile:
    if is_synthetic_rehearsal(request.deployment):
        return load_synthetic_rehearsal_profile(
            checked, request.paths.workspace, request.deployment
        )
    return _load_candidate_profile(checked, workspace=request.paths.workspace)


def _validation_gold_rows(
    new_gold: _Rows, columns: tuple[str, ...], *, migrate_v33: bool
) -> _Rows:
    # Arrow materializes newly introduced columns as null for closed history.
    if migrate_v33:
        return [{**dict.fromkeys(columns), **row} for row in new_gold]
    return new_gold


def build_target_candidates(request: TargetCandidateBuildRequest) -> dict[str, object]:
    """Publish only new destinations; a failed occurrence is retained for review."""
    checked = request.paths.checked(
        allow_composite=is_synthetic_rehearsal(request.deployment)
    )
    validate_deployment_binding(checked, request.deployment)
    _validate_rehearsal_artifacts(
        request.paths,
        checked,
        request.deployment,
        {"input_manifest": request.input_manifest, "output": request.output_dir},
    )
    if _candidate_table_contract(checked) == "3.4.0":
        if request.deployment.role != "rehearsal" or is_synthetic_rehearsal(
            request.deployment
        ):
            raise ValueError("V34 candidate build requires a standalone rehearsal")
        migration_lock_root(
            checked, workspace=request.paths.workspace, binding=request.deployment
        )
    _check_candidate_destinations(checked)
    _safe_output(request.output_dir, request.paths, directory=True)
    frozen = _verified_inputs(request, checked)
    profile = _load_build_profile(request, checked)
    contract = _candidate_table_contract(checked)
    migrate_v33, refresh_v31 = _candidate_source_policy(
        request.source_profile, contract, None
    )
    columns = classification_fields(contract)
    fields = _frozen_v31_hash_fields(checked, request.legacy_include_fields, contract)
    normalization = _normalization_for_contract(contract)
    source_silver, source_gold = (
        _read_delta(checked["silver"]),
        _read_delta(checked["gold"]),
    )
    restoration_manifest, old_silver, old_gold = _append_frozen_restoration(
        request.paths, frozen, source_silver, source_gold
    )
    request.output_dir.mkdir(parents=True, exist_ok=True)
    adapter = IupharTargetClassificationAdapter(profile, table_contract=contract)
    store = _classification_store(request.output_dir, profile)
    _, new_silver, new_gold, row_ids = _classify_candidate_rows(
        adapter,
        store,
        old_silver,
        old_gold,
        columns,
        fields,
        normalization,
        run_id=request.run_id,
        run_started_at=request.run_started_at,
        refresh_v31=refresh_v31 or migrate_v33,
    )
    _verified_inputs(request, checked)
    validation_gold = _validation_gold_rows(new_gold, columns, migrate_v33=migrate_v33)
    _verify_built_cohorts(
        request,
        checked,
        (
            ("silver", source_silver, old_silver, new_silver),
            ("gold", source_gold, old_gold, validation_gold),
        ),
        profile,
        contract,
        fields,
        normalization,
        migrate_v33=migrate_v33,
        refresh_v31=refresh_v31,
    )
    validation = _write_and_validate_candidates(
        request,
        checked,
        contract,
        new_silver,
        new_gold,
        restoration_manifest,
        refresh_v31=refresh_v31,
    )
    _verified_inputs(request, checked)
    return _finalize_candidate_build(request, checked, validation, store, row_ids)


__all__ = [
    "TargetCandidateBuildRequest",
    "build_target_candidates",
    "freeze_target_inputs",
]

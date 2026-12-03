"""Build additive target candidates from frozen persisted rows, never refetch."""

from __future__ import annotations

import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import orjson
import pyarrow as pa
from deltalake import DeltaTable, PostCommitHookProperties, write_deltalake

from bioetl.domain.config.target_classification import TARGET_CLASSIFICATION_FIELDS
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v31_normalization_profile,
    target_v32_normalization_profile,
    target_v33_normalization_profile,
)
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    LocalTargetClassificationEvidenceStore,
)
from bioetl.infrastructure.storage.delta.schema_ops import delta_schema_to_pyarrow
from bioetl.infrastructure.storage.target_candidate_output import (
    _input_facts,
    _safe_output,
)
from bioetl.infrastructure.storage.target_classification_migration import (
    TargetMigrationPaths,
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    validate_deployment_binding,
)
from bioetl.infrastructure.storage.target_migration_classification_checks import (
    _assert_restored_values,
    _classify_candidate_rows,
    _compare_single_row,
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
from bioetl.infrastructure.storage.target_migration_profile_validation import (
    _frozen_v31_hash_fields,
)
from bioetl.infrastructure.storage.target_migration_row_ops import (
    by_id as _by_id,
)
from bioetl.infrastructure.storage.target_migration_row_ops import (
    read_delta as _read_delta,
)
from bioetl.infrastructure.storage.target_migration_v33_validation import (
    _validate_v33_source_rows,
)
from bioetl.infrastructure.storage.target_migration_validation import (
    _load_candidate_profile,
    compare_target_rows,
    validate_target_candidate,
)
from iuphar_target_class.stage0.io import canonical_json_bytes, sha256_file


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
) -> dict[str, object]:
    """Record stable table versions/files/cohorts without writing a source table."""
    checked = paths.checked()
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
        paths, checked, restoration_manifest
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


def _validate_frozen_v32_rows(
    silver: list[dict[str, object]],
    gold: list[dict[str, object]],
    legacy_include_fields: tuple[str, ...],
) -> None:
    """Validate the frozen V32 classification schema and row hashes."""
    if not legacy_include_fields:
        raise ValueError("explicit frozen legacy hash include-policy required")
    columns = classification_fields("3.2.0")
    fields = tuple(dict.fromkeys((*legacy_include_fields, *columns)))
    for rows in (silver, gold):
        for key, row in _by_id(rows).items():
            if set(row).intersection(classification_fields("3.3.0")) != set(columns):
                raise ValueError(
                    "source classification schema does not match source profile"
                )
            _compare_single_row(
                key,
                row,
                row,
                legacy_include_fields=legacy_include_fields,
                source_fields=fields,
                source_profile=target_v32_normalization_profile(),
                classification=frozenset(columns),
                refresh_v31=True,
            )


def _frozen_restoration(
    paths: TargetMigrationPaths,
    checked: dict[str, Path],
    manifest: Path | None,
) -> tuple[list[dict[str, object]], dict[str, str] | None]:
    """Read a validated additive cohort without copying it into canonical Gold."""
    if manifest is None:
        return [], None
    from bioetl.infrastructure.storage.target_fk_restoration import (
        load_published_restoration,
    )

    published = load_published_restoration(
        manifest,
        workspace=paths.workspace,
        silver=checked["silver"],
        gold=checked["gold"],
        assay=checked["assay"],
        config=checked["config"],
    )
    relative = manifest.resolve().relative_to(paths.workspace.resolve()).as_posix()
    return list(published.additions["gold"]), {
        "manifest": relative,
        "sha256": sha256_file(manifest),
    }


def _append_frozen_restoration(
    request: TargetCandidateBuildRequest,
    frozen: Mapping[str, object],
    silver: list[dict[str, object]],
    gold: list[dict[str, object]],
) -> tuple[Path | None, list[dict[str, object]], list[dict[str, object]]]:
    """Add the frozen restored rows after the original cohort identity check."""
    if frozen["cohorts"] != _cohort_keys(silver, gold):
        raise ValueError("target frozen cohort identity differs")
    record = frozen.get("fk_restoration")
    if not isinstance(record, dict):
        return None, silver, gold
    manifest = request.paths.workspace / str(record["manifest"])
    if sha256_file(manifest) != record["sha256"]:
        raise ValueError("target FK restoration digest mismatch")
    from bioetl.infrastructure.storage.target_fk_restoration import (
        load_published_restoration,
    )

    published = load_published_restoration(
        manifest,
        workspace=request.paths.workspace,
        silver=request.paths.silver,
        gold=request.paths.gold,
        assay=request.paths.assay,
        config=request.paths.config,
    )
    return (
        manifest,
        [*silver, *published.additions["silver"]],
        [*gold, *published.additions["gold"]],
    )


def _cohort_keys(
    silver: list[dict[str, object]], gold: list[dict[str, object]]
) -> dict[str, list[list[object]]]:
    """Retain per-layer versions in the JSON representation used by the freeze."""
    return {
        name: [list(key) for key in sorted(_by_id(rows))]
        for name, rows in (("silver", silver), ("gold", gold))
    }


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


def _write_layer(
    destination: Path,
    original: Path,
    rows: list[dict[str, object]],
    columns: tuple[str, ...] = TARGET_CLASSIFICATION_FIELDS,
    *,
    refresh_v31: bool = False,
    source_profile: str = "V30",
) -> None:
    """Write additive classification fields while retaining the original Delta schema."""
    table = DeltaTable(str(original))
    old_schema = delta_schema_to_pyarrow(table.schema())
    migrate_v33 = source_profile in {"V31", "V32"} and not refresh_v31
    preserve_history = refresh_v31 or migrate_v33
    schema = _candidate_layer_schema(
        old_schema, destination, original, columns, refresh_v31, source_profile
    )
    output = pa.Table.from_pylist(rows, schema=schema)
    write_deltalake(
        str(destination),
        output,
        mode="overwrite" if preserve_history else "error",
        schema_mode="merge" if migrate_v33 else None,
        partition_by=table.metadata().partition_columns or None,
        post_commithook_properties=(
            PostCommitHookProperties(
                create_checkpoint=False, cleanup_expired_logs=False
            )
            if preserve_history
            else None
        ),
    )


def _candidate_layer_schema(
    old_schema: pa.Schema,
    destination: Path,
    original: Path,
    columns: tuple[str, ...],
    refresh_v31: bool,
    source_profile: str,
) -> pa.Schema:
    """Validate the source schema and prepare the candidate schema."""
    names = set(old_schema.names)
    migrate_v33 = source_profile in {"V31", "V32"} and not refresh_v31
    if migrate_v33:
        source_contract = "3.1.0" if source_profile == "V31" else "3.2.0"
        source_columns = set(classification_fields(source_contract))
        if names.intersection(columns) != source_columns:
            raise ValueError(
                "source classification schema does not match source profile"
            )
        schema = pa.schema(
            [
                *old_schema,
                *(pa.field(name, pa.string()) for name in columns if name not in names),
            ]
        )
    elif refresh_v31:
        if not set(columns).issubset(names):
            raise ValueError("V31 refresh requires all existing classification columns")
        schema = old_schema
    else:
        if names.intersection(columns):
            raise ValueError("candidate builder requires a legacy V30 source")
        schema = pa.schema(
            [*old_schema, *(pa.field(name, pa.string()) for name in columns)]
        )
    if migrate_v33 or refresh_v31:
        if destination.exists() and any(destination.iterdir()):
            raise ValueError("target refresh destination is not empty")
        shutil.copytree(original, destination, dirs_exist_ok=True)
    return schema


def _check_candidate_destinations(checked: dict[str, Path]) -> None:
    """Require fresh candidate table destinations before creating evidence."""
    for name in ("candidate_silver", "candidate_gold"):
        if checked[name].exists() and any(checked[name].iterdir()):
            raise ValueError("target candidate destination is not empty")


def build_target_candidates(request: TargetCandidateBuildRequest) -> dict[str, object]:
    """Publish only new destinations; a failed occurrence is retained for review."""
    checked = request.paths.checked()
    validate_deployment_binding(checked, request.deployment)
    _check_candidate_destinations(checked)
    _safe_output(request.output_dir, request.paths, directory=True)
    frozen = _verified_inputs(request, checked)
    profile = _load_candidate_profile(checked, workspace=request.paths.workspace)
    from bioetl.infrastructure.storage.target_migration_validation import (
        _candidate_table_contract,
    )

    contract = _candidate_table_contract(checked)
    migrate_v33 = contract == "3.3.0" and request.source_profile in {"V31", "V32"}
    refresh_v31 = request.source_profile == "V31" and not migrate_v33
    if refresh_v31 and contract != "3.1.0":
        raise ValueError("V31 refresh requires contract 3.1.0")
    if request.source_profile == "V32" and not migrate_v33:
        raise ValueError("V32 source requires contract 3.3.0")
    columns = classification_fields(contract)
    fields = _frozen_v31_hash_fields(checked, request.legacy_include_fields, contract)
    if contract == "3.3.0":
        normalization = target_v33_normalization_profile()
    elif contract == "3.2.0":
        normalization = target_v32_normalization_profile()
    else:
        normalization = target_v31_normalization_profile()
    source_silver, source_gold = (
        _read_delta(checked["silver"]),
        _read_delta(checked["gold"]),
    )
    restoration_manifest, old_silver, old_gold = _append_frozen_restoration(
        request, frozen, source_silver, source_gold
    )
    request.output_dir.mkdir(parents=True, exist_ok=True)
    adapter = IupharTargetClassificationAdapter(profile, table_contract=contract)
    store = LocalTargetClassificationEvidenceStore(
        request.output_dir / "classification",
        mode="enrich",
        snapshot_manifest_sha256=profile.snapshot.snapshot_manifest_sha256,
        profile_sha256=profile.profile_sha256,
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
    )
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
    # Arrow materializes newly introduced columns as null for closed history.
    validation_gold = (
        [{**dict.fromkeys(columns), **row} for row in new_gold]
        if migrate_v33
        else new_gold
    )
    for name, source, old, new in (
        ("silver", source_silver, old_silver, new_silver),
        ("gold", source_gold, old_gold, validation_gold),
    ):
        if migrate_v33:
            _validate_v33_source_rows(
                name, old, new, request.legacy_include_fields, request.source_profile
            )
        else:
            restored = _by_id(old).keys() - _by_id(source).keys()
            compare_target_rows(
                source,
                new,
                request.legacy_include_fields,
                allowed_additions=frozenset(restored),
                refresh_v31=refresh_v31,
            )
            if restored:
                old_by_id, new_by_id = _by_id(old), _by_id(new)
                for key in restored:
                    _assert_restored_values(
                        str(key), old_by_id[key], new_by_id[key], contract=contract
                    )
    if contract == "3.3.0":
        _verify_v33_reference_projections(
            {"silver": new_silver, "gold": validation_gold},
            profile,
            preserve_closed_gold=refresh_v31 or migrate_v33,
        )
    _verify_source_classifications(
        {"silver": new_silver, "gold": validation_gold},
        profile,
        contract,
        preserve_closed_gold=refresh_v31 or migrate_v33,
    )
    for name, new in (("silver", new_silver), ("gold", validation_gold)):
        current = (
            [row for row in new if row.get("_is_current") is not False]
            if migrate_v33 and name == "gold"
            else new
        )
        _verify_candidate_hashes(current, fields, normalization)
    _assert_candidate_cohort_closure(checked, validation_gold)
    _write_layer(
        checked["candidate_silver"],
        checked["silver"],
        new_silver,
        columns,
        refresh_v31=refresh_v31,
        source_profile=request.source_profile,
    )
    _write_layer(
        checked["candidate_gold"],
        checked["gold"],
        new_gold,
        columns,
        refresh_v31=refresh_v31,
        source_profile=request.source_profile,
    )
    validation = validate_target_candidate(
        checked,
        request.legacy_include_fields,
        workspace=request.paths.workspace,
        restoration_manifest=restoration_manifest,
        source_profile=request.source_profile,
    )
    _verified_inputs(request, checked)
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


__all__ = [
    "TargetCandidateBuildRequest",
    "build_target_candidates",
    "freeze_target_inputs",
]

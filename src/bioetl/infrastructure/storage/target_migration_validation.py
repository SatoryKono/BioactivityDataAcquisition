"""Full-cohort checks and managed-writer quiescence for target promotion."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

import yaml
from pandera.pandas import DataFrameModel

from bioetl.domain.config.target_classification import (
    resolve_physical_table_contract,
)
from bioetl.domain.normalization.profiles.chembl_target import CHEMBL_TARGET_PROFILE
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v31_normalization_profile,
    target_v32_normalization_profile,
    target_v33_normalization_profile,
    target_v34_normalization_profile,
)
from bioetl.infrastructure.adapters.iuphar.acceptance_receipt import load_profile
from bioetl.infrastructure.adapters.iuphar.snapshot_loader import LoadedIupharProfile
from bioetl.infrastructure.storage.target_contract_transition import (
    assert_live_promotion_allowed,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
)
from bioetl.infrastructure.storage.target_migration_classification_checks import (
    _assert_restored_values,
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
from bioetl.infrastructure.storage.target_migration_delta_history import (
    _validate_refresh_history,
    _validate_v33_delta_history,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    _local_path,
)
from bioetl.infrastructure.storage.target_migration_physical import (
    validate_physical_projection,
)
from bioetl.infrastructure.storage.target_migration_profile_validation import (
    _candidate_source_policy,
    _frozen_v31_hash_fields,
    verify_candidate_profile_rows,
)
from bioetl.infrastructure.storage.target_migration_row_ops import (
    by_id as _by_id,
)
from bioetl.infrastructure.storage.target_migration_row_ops import (
    read_delta as _read_delta,
)
from bioetl.infrastructure.storage.target_migration_v33_validation import (
    _require_v33_layer_policy,
    _validate_v33_source_rows,
)
from bioetl.infrastructure.storage.target_migration_v33_validation import (
    _verify_closed_gold_row as _verify_closed_gold_row,
)
from bioetl.infrastructure.storage.target_migration_v33_validation import (
    _verify_v33_closed_gold_history as _verify_v33_closed_gold_history,
)
from bioetl.infrastructure.storage.target_migration_writer_commands import (
    _WRITER_VALUE_OPTIONS as _WRITER_VALUE_OPTIONS,
)
from bioetl.infrastructure.storage.target_migration_writer_commands import (
    _bioetl_arguments as _bioetl_arguments,
)
from bioetl.infrastructure.storage.target_migration_writer_commands import (
    _managed_batch_writer as _managed_batch_writer,
)
from bioetl.infrastructure.storage.target_migration_writer_commands import (
    _managed_writer_command as _managed_writer_command,
)
from bioetl.infrastructure.storage.target_migration_writer_commands import (
    _writer_options as _writer_options,
)
from bioetl.infrastructure.storage.target_migration_writer_commands import (
    assert_no_managed_writers as assert_no_managed_writers,
)


def compare_target_rows(
    original: Sequence[Mapping[str, object]],
    candidate: Sequence[Mapping[str, object]],
    legacy_include_fields: tuple[str, ...],
    *,
    allowed_additions: frozenset[tuple[str, int | None]] = frozenset(),
    refresh_v31: bool = False,
) -> dict[str, int]:
    """Reject subsets, changed old fields, duplicates or legacy-hash drift.

    ``allowed_additions`` is the exact set of verified FK restorations. Any
    other extra or missing identity still fails the cohort check.
    """
    if not legacy_include_fields:
        raise ValueError("explicit frozen legacy hash include-policy required")
    if refresh_v31 and allowed_additions:
        raise ValueError("V31 refresh requires unchanged cohorts")
    old, new = _by_id(original), _by_id(candidate)
    if set(old) - set(new) or set(new) - set(old) != set(allowed_additions):
        raise ValueError("candidate target IDs differ from the full canonical cohort")
    classification = frozenset(classification_fields("3.1.0"))
    source_fields = (
        (*legacy_include_fields, *sorted(classification))
        if refresh_v31
        else legacy_include_fields
    )
    source_profile = (
        target_v31_normalization_profile() if refresh_v31 else CHEMBL_TARGET_PROFILE
    )
    for key, previous in old.items():
        _compare_single_row(
            key,
            previous,
            new[key],
            legacy_include_fields=legacy_include_fields,
            source_fields=source_fields,
            source_profile=source_profile,
            classification=classification,
            refresh_v31=refresh_v31,
        )
    return {
        "rows": len(new),
        "legacy_hashes_verified": len(old),
        "restored_rows": len(new) - len(old),
    }


def _candidate_classification(paths: dict[str, Path]) -> dict[str, object]:
    config = yaml.safe_load(paths["candidate_config"].read_text(encoding="utf-8"))
    classification = config["pipeline"]["target_classification"]
    if not isinstance(classification, dict):
        raise ValueError("candidate target classification must be a mapping")
    return classification


def _candidate_table_contract(paths: dict[str, Path]) -> str:
    """Missing candidate YAML keeps the admitted 3.1.0 checker."""
    if "candidate_config" not in paths:
        return "3.1.0"
    selected = _candidate_classification(paths).get("table_contract")
    if selected is not None and not isinstance(selected, str):
        raise ValueError("candidate table_contract must be a string")
    return resolve_physical_table_contract("enrich", selected)


def _candidate_schemas(
    contract: str,
) -> tuple[type[DataFrameModel], type[DataFrameModel]]:
    """Select the physical Silver and Gold schemas for the candidate contract."""
    from bioetl.domain.schemas.chembl.target import (
        TargetSchemaV31,
        TargetSchemaV32,
        TargetSchemaV33,
        TargetSchemaV34,
    )
    from bioetl.infrastructure.config.target_classification_profile import (
        ChEMBLTargetGoldSchemaV31,
        ChEMBLTargetGoldSchemaV32,
        ChEMBLTargetGoldSchemaV33,
        ChEMBLTargetGoldSchemaV34,
    )

    if contract == "3.2.0":
        return TargetSchemaV32, ChEMBLTargetGoldSchemaV32
    if contract == "3.4.0":
        return TargetSchemaV34, ChEMBLTargetGoldSchemaV34
    if contract == "3.3.0":
        return TargetSchemaV33, ChEMBLTargetGoldSchemaV33
    return TargetSchemaV31, ChEMBLTargetGoldSchemaV31


def _assert_promotion_contract(
    checked: dict[str, Path],
    state: Mapping[str, object],
    *,
    isolated_rehearsal: bool,
) -> None:
    """Apply the candidate's physical contract before any promotion."""
    plan = dict(state)
    plan["table_contract"] = _candidate_table_contract(checked)
    if isolated_rehearsal:
        if plan["table_contract"] != "3.3.0":
            raise ValueError("V33 rehearsal requires contract 3.3.0")
    else:
        assert_live_promotion_allowed(plan)


def _validate_admitted_history(paths: dict[str, Path]) -> None:
    from bioetl.infrastructure.storage.target_migration_delta_history import (
        _validate_v33_delta_history,
    )

    for layer in ("silver", "gold", "composite_silver", "composite_gold"):
        if layer in paths:
            _validate_v33_delta_history(paths[layer], paths["candidate_" + layer])


def _validation_profile(
    paths: dict[str, Path],
    workspace: Path | None,
    synthetic_binding: TargetDeploymentBinding | None,
) -> LoadedIupharProfile:
    if synthetic_binding is None:
        return _load_candidate_profile(paths, workspace=workspace)
    if workspace is None:
        raise ValueError("synthetic validation requires a workspace")
    from bioetl.infrastructure.storage.target_migration_synthetic import (
        load_synthetic_rehearsal_profile,
    )

    return load_synthetic_rehearsal_profile(paths, workspace, synthetic_binding)


def validate_target_candidate(
    paths: dict[str, Path],
    legacy_include_fields: tuple[str, ...],
    *,
    workspace: Path | None = None,
    restoration_manifest: Path | None = None,
    source_profile: str = "V30",
    synthetic_binding: TargetDeploymentBinding | None = None,
) -> dict[str, object]:
    """Validate strict schemas and cohorts, with explicit rehearsal isolation."""
    profile = _validation_profile(paths, workspace, synthetic_binding)
    contract = _candidate_table_contract(paths)
    migrate_v33, refresh_v31 = _candidate_source_policy(
        source_profile, contract, restoration_manifest
    )
    if contract == "3.3.0" and migrate_v33 and synthetic_binding is None:
        _validate_admitted_history(paths)
    include_fields = _frozen_v31_hash_fields(paths, legacy_include_fields, contract)
    silver_schema, gold_schema = _candidate_schemas(contract)
    additions = _restoration_additions(
        paths, workspace=workspace, manifest=restoration_manifest
    )
    result: dict[str, object] = {}
    layers = {}
    for name, schema in (
        ("silver", silver_schema),
        ("gold", gold_schema),
    ):
        result[name], layers[name] = _validate_candidate_layer(
            name,
            schema,
            paths,
            profile.profile_sha256,
            legacy_include_fields,
            contract,
            additions[name],
            refresh_v31=refresh_v31,
            source_profile=source_profile if migrate_v33 else None,
        )
    if contract == "3.3.0":
        _verify_v33_reference_projections(
            layers, profile, preserve_closed_gold=refresh_v31 or migrate_v33
        )
    _verify_source_classifications(
        layers, profile, contract, preserve_closed_gold=refresh_v31 or migrate_v33
    )
    hash_profile = {
        "3.1.0": target_v31_normalization_profile,
        "3.2.0": target_v32_normalization_profile,
        "3.3.0": target_v33_normalization_profile,
        "3.4.0": target_v34_normalization_profile,
    }[contract]()
    for name in ("silver", "gold"):
        rows = layers[name]
        if migrate_v33 and name == "gold":
            rows = [row for row in rows if row.get("_is_current") is not False]
        _verify_candidate_hashes(rows, include_fields, hash_profile)
    _assert_candidate_cohort_closure(paths, layers["gold"])
    result["fk_closure"] = "PASS"
    result["profile_sha256"] = profile.profile_sha256
    if synthetic_binding is not None:
        result["qualification"] = "synthetic_not_admitted"
    return result


def _load_candidate_profile(
    paths: dict[str, Path], workspace: Path | None = None
) -> LoadedIupharProfile:
    """Require the exact admitted enrich profile selected by candidate YAML."""
    classification = _candidate_classification(paths)
    if classification["mode"] != "enrich":
        raise ValueError("candidate configuration must select admitted enrich")
    manifest = classification["snapshot_manifest"]
    digest = classification["snapshot_manifest_sha256"]
    if not isinstance(manifest, str) or not isinstance(digest, str):
        raise ValueError("candidate classification requires a profile path and digest")
    if workspace is not None:
        profile_path = _local_path(workspace, str(manifest), base=workspace)
    else:
        profile_path = Path(manifest)
        if not profile_path.is_absolute():
            # Entity configuration lives at configs/entities/chembl/target.yaml.
            profile_path = paths["config"].resolve().parents[3] / profile_path
    return load_profile(
        profile_path,
        digest,
        require_acceptance=True,
    )


def _restoration_additions(
    paths: dict[str, Path], *, workspace: Path | None, manifest: Path | None
) -> dict[str, dict[tuple[str, int | None], Mapping[str, object]]]:
    """Load verified additive rows; an absent manifest adds nothing."""
    empty: dict[str, dict[tuple[str, int | None], Mapping[str, object]]] = {
        "silver": {},
        "gold": {},
    }
    if manifest is None:
        return empty
    if workspace is None:
        raise ValueError("target FK restoration requires the approved workspace")
    from bioetl.infrastructure.storage.target_fk_restoration import (
        load_published_restoration,
    )

    published = load_published_restoration(
        manifest,
        workspace=workspace,
        silver=paths["silver"],
        gold=paths["gold"],
        assay=paths["assay"],
        config=paths["config"],
    )
    return {
        layer: dict(_by_id(rows)) if rows else {}
        for layer, rows in published.additions.items()
    }


def _validate_candidate_layer(
    name: str,
    schema: type[DataFrameModel],
    paths: dict[str, Path],
    profile_sha256: str,
    legacy_include_fields: tuple[str, ...],
    contract: str,
    additions: Mapping[tuple[str, int | None], Mapping[str, object]],
    *,
    refresh_v31: bool = False,
    source_profile: str | None = None,
) -> tuple[dict[str, object], list[dict[str, object]]]:
    """Validate one full layer and its unchanged legacy/hash projection."""
    old = _read_delta(paths[name])
    new = _read_delta(paths["candidate_" + name])
    source_contract: str | None = None
    if source_profile is not None:
        _require_v33_layer_policy(contract, source_profile, additions, refresh_v31)
        source_contract = {"V31": "3.1.0", "V32": "3.2.0"}[source_profile]
        result: dict[str, object] = _validate_v33_source_rows(
            name, old, new, legacy_include_fields, source_profile, contract
        )
    else:
        result = dict(
            compare_target_rows(
                old,
                new,
                legacy_include_fields,
                allowed_additions=frozenset(additions),
                refresh_v31=refresh_v31,
            )
        )
    if additions:
        current = _by_id(new)
        for key, published in additions.items():
            _assert_restored_values(
                str(key), published, current[key], contract=contract
            )
    result["physical_projection"] = validate_physical_projection(
        name,
        schema,
        old,
        new,
        contract,
        refresh_v31=refresh_v31,
        source_contract=source_contract,
    )
    if refresh_v31:
        _validate_refresh_history(paths[name], paths["candidate_" + name])
    elif source_profile is not None:
        _validate_v33_delta_history(
            paths[name],
            paths["candidate_" + name],
            widen_gold_taxonomy=contract == "3.4.0" and name == "gold",
        )
    verify_candidate_profile_rows(
        new,
        profile_sha256,
        preserve_closed=refresh_v31 or (source_profile is not None and name == "gold"),
    )
    return result, new

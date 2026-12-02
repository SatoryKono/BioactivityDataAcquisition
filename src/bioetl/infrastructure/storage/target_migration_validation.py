"""Full-cohort checks and managed-writer quiescence for target promotion."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import psutil
import yaml
from deltalake import DeltaTable
from pandera.pandas import DataFrameModel

from bioetl.domain.config.target_classification import (
    resolve_physical_table_contract,
)
from bioetl.domain.normalization.profiles.base import NormalizationProfile
from bioetl.domain.normalization.profiles.chembl_target import CHEMBL_TARGET_PROFILE
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v31_normalization_profile,
    target_v32_normalization_profile,
    target_v33_normalization_profile,
)
from bioetl.infrastructure.adapters.iuphar.acceptance_receipt import load_profile
from bioetl.infrastructure.adapters.iuphar.snapshot_loader import LoadedIupharProfile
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
from bioetl.infrastructure.storage.target_migration_dependencies import (
    _local_path,
)
from bioetl.infrastructure.storage.target_migration_physical import (
    validate_physical_projection,
)
from bioetl.infrastructure.storage.target_migration_row_ops import (
    by_id as _by_id,
)
from bioetl.infrastructure.storage.target_migration_row_ops import (
    read_delta as _read_delta,
)
from bioetl.infrastructure.storage.target_migration_row_ops import (
    scoped_target_hash as _scoped_target_hash,
)


def assert_no_managed_writers() -> None:
    """Refuse migration while known pipeline or orchestrated writers live."""
    for process in psutil.process_iter(["pid", "name", "cmdline"]):
        if process.info["pid"] == os.getpid():
            continue
        if _managed_writer_command(process.info.get("cmdline") or ()):
            raise RuntimeError(
                f"managed writer is still active: PID {process.info['pid']}"
            )


def _bioetl_arguments(argv: Sequence[str]) -> list[str]:
    for index, arg in enumerate(argv):
        is_cli_module = (
            arg == "bioetl.interfaces.cli" and index > 0 and argv[index - 1] == "-m"
        )
        if is_cli_module or Path(arg).name.lower() in {
            "bioetl",
            "bioetl.exe",
            "bioetl-script.py",
        }:
            args = list(argv[index + 1 :])
            return args[1:] if args[:1] == ["--"] else args
    return []


_WRITER_VALUE_OPTIONS = frozenset(
    [
        "--pipeline",
        "--source",
        "--composite",
        "--run-type",
        "--limit",
        "--start-offset",
        "--input-csv",
        "--filter-column",
        "--filter-field",
        "--vacuum-retention-days",
        "--resume-run-id",
        "--resume-manifest-id",
        "--debug-export-dir",
        "--debug-export-format",
        "--cached-bronze-path",
        "--cached-bronze-date",
        "--required-persistence-profile",
        "--replay-of-run-id",
        "--replay-of-manifest-id",
        "--health-port",
        "--observability-backend-port",
        "--breakpoints",
        "--mode",
        "--seed-limit",
        "--enrich-only",
        "--force-enricher",
        "--only-steps",
        "--reconciliation-mode",
        "--log-level",
        "--execution-context",
        "--force-steps",
        "--repair-steps",
    ]
)


def _writer_options(args: list[str]) -> list[str]:
    """Keep option values from masquerading as read-only flags or commands."""
    options, remaining = [], iter(args)
    for argument in remaining:
        if argument == "--":
            break
        if argument in _WRITER_VALUE_OPTIONS:
            argument = f"{argument}={next(remaining, '')}"
        options.append(argument)
    return options


def _managed_batch_writer(command: str, options: list[str]) -> bool:
    """Classify composite writers and last-source ChEMBL batches."""
    if command == "run-composite":
        return True
    if "--list-only" in options:
        return False
    for index in range(len(options) - 1, -1, -1):
        option = options[index]
        if option.startswith("--source="):
            return option == "--source=chembl"
    return False


def _managed_writer_command(argv: Sequence[str]) -> bool:
    """Recognize maintained pipeline and orchestrator writer commands."""
    if any("workflow-campaigns" in arg.replace("\\", "/").split("/") for arg in argv):
        return True
    args = _writer_options(_bioetl_arguments(argv))
    if any(flag in args for flag in ("--dry-run", "--help", "-h")):
        return False
    if any(
        args[index : index + 2] == ["workflow", "run"] for index in range(len(args) - 1)
    ):
        return True
    if args[:1] in (["run-all"], ["run-composite"]):
        return _managed_batch_writer(args[0], args[1:])
    return bool({"run", "debug"}.intersection(args)) and (
        "chembl_target" in args or "--pipeline=chembl_target" in args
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


def _frozen_v31_hash_fields(
    paths: dict[str, Path],
    legacy_include_fields: tuple[str, ...],
    contract: str = "3.1.0",
) -> tuple[str, ...]:
    """Extend the exact canonical V30 scope; candidate YAML cannot weaken it."""
    config = yaml.safe_load(paths["config"].read_text(encoding="utf-8"))
    configured = tuple(config["hash_policy"]["hash_policy"]["include_fields"])
    if not configured or configured != legacy_include_fields:
        raise ValueError(
            "migration hash scope differs from the frozen canonical V30 policy"
        )
    return tuple(
        dict.fromkeys((*legacy_include_fields, *classification_fields(contract)))
    )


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


def _verify_v33_closed_gold_history(
    original: Sequence[Mapping[str, object]],
    candidate: Sequence[Mapping[str, object]],
    legacy_include_fields: tuple[str, ...],
    source_profile: str,
) -> None:
    """Verify old Gold versions against their own frozen hash policy.

    Newly introduced columns are permitted only as nulls: historical
    classifications and provenance cannot be reconstructed from a new snapshot.
    """
    policies = {
        "V31": ("3.1.0", target_v31_normalization_profile),
        "V32": ("3.2.0", target_v32_normalization_profile),
    }
    if source_profile not in policies or not legacy_include_fields:
        raise ValueError("closed Gold history requires a frozen V31 or V32 policy")
    contract, profile_factory = policies[source_profile]
    source_columns = set(classification_fields(contract))
    added = set(classification_fields("3.3.0")) - source_columns
    fields = tuple(
        dict.fromkeys((*legacy_include_fields, *classification_fields(contract)))
    )
    old, new = _by_id(original), _by_id(candidate)
    if set(old) != set(new):
        raise ValueError("closed Gold history requires unchanged cohorts")
    for key, previous in old.items():
        if previous.get("_is_current") is not False:
            continue
        _verify_closed_gold_row(
            previous, new[key], source_columns, added, fields, profile_factory
        )


def _verify_closed_gold_row(
    previous: Mapping[str, object],
    current: Mapping[str, object],
    source_columns: set[str],
    added: set[str],
    fields: tuple[str, ...],
    profile_factory: Callable[[], NormalizationProfile],
) -> None:
    """Verify a closed row before accepting its expanded projection."""
    if not source_columns.issubset(previous) or set(current) != set(previous) | added:
        raise ValueError("closed Gold history has an incomplete physical projection")
    if any(
        type(current[field]) is not type(value) or current[field] != value
        for field, value in previous.items()
    ):
        raise ValueError("closed Gold history changed an original value")
    if any(current[field] is not None for field in added):
        raise ValueError("closed Gold history gained classification provenance")
    if previous.get("content_hash") != _scoped_target_hash(
        previous, fields, profile_factory()
    ):
        raise ValueError("closed Gold history source hash verification failed")


def validate_target_candidate(
    paths: dict[str, Path],
    legacy_include_fields: tuple[str, ...],
    *,
    workspace: Path | None = None,
    restoration_manifest: Path | None = None,
    source_profile: str = "V30",
) -> dict[str, object]:
    """Validate admission, strict candidate schemas and both entire cohorts."""
    from bioetl.domain.schemas.chembl.target import (
        TargetSchemaV31,
        TargetSchemaV32,
        TargetSchemaV33,
    )
    from bioetl.infrastructure.config.target_classification_profile import (
        ChEMBLTargetGoldSchemaV31,
        ChEMBLTargetGoldSchemaV32,
        ChEMBLTargetGoldSchemaV33,
    )

    profile = _load_candidate_profile(paths, workspace=workspace)
    contract = _candidate_table_contract(paths)
    migrate_v33, refresh_v31 = _candidate_source_policy(
        source_profile, contract, restoration_manifest
    )
    include_fields = _frozen_v31_hash_fields(paths, legacy_include_fields, contract)
    silver_schema: type[DataFrameModel] = TargetSchemaV31
    gold_schema: type[DataFrameModel] = ChEMBLTargetGoldSchemaV31
    if contract == "3.2.0":
        silver_schema = TargetSchemaV32
        gold_schema = ChEMBLTargetGoldSchemaV32
    elif contract == "3.3.0":
        silver_schema = TargetSchemaV33
        gold_schema = ChEMBLTargetGoldSchemaV33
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
            include_fields,
            contract,
            additions[name],
            refresh_v31=refresh_v31,
            source_profile=source_profile if migrate_v33 else None,
        )
    _verify_source_classifications(
        layers, profile, contract, preserve_closed_gold=refresh_v31 or migrate_v33
    )
    _assert_candidate_cohort_closure(paths, layers["gold"])
    result["fk_closure"] = "PASS"
    result["profile_sha256"] = profile.profile_sha256
    return result


def _candidate_source_policy(
    source_profile: str, contract: str, restoration_manifest: Path | None
) -> tuple[bool, bool]:
    if source_profile not in {"V30", "V31", "V32"}:
        raise ValueError("unsupported source profile")
    migrate_v33 = contract == "3.3.0" and source_profile in {"V31", "V32"}
    if source_profile == "V32" and not migrate_v33:
        raise ValueError("V32 source requires contract 3.3.0")
    if migrate_v33 and restoration_manifest is not None:
        raise ValueError("V33 source validation requires unchanged cohorts")
    refresh_v31 = source_profile == "V31" and not migrate_v33
    if refresh_v31 and (contract != "3.1.0" or restoration_manifest is not None):
        raise ValueError("V31 refresh requires contract 3.1.0 and unchanged cohorts")
    return migrate_v33, refresh_v31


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
    include_fields: tuple[str, ...],
    contract: str,
    additions: Mapping[tuple[str, int | None], Mapping[str, object]],
    *,
    refresh_v31: bool = False,
    source_profile: str | None = None,
) -> tuple[dict[str, object], list[dict[str, object]]]:
    """Validate one full layer and its unchanged legacy/hash projection."""
    old = _read_delta(paths[name])
    new = _read_delta(paths["candidate_" + name])
    if source_profile is not None:
        _require_v33_layer_policy(contract, source_profile, additions, refresh_v31)
        result: dict[str, object] = _validate_v33_source_rows(
            name, old, new, legacy_include_fields, source_profile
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
        name, schema, old, new, contract, refresh_v31=refresh_v31
    )
    if refresh_v31:
        _validate_refresh_history(paths[name], paths["candidate_" + name])
    if any(
        row.get("target_class_profile_sha256") != profile_sha256
        for row in new
        if not (refresh_v31 or (source_profile is not None and name == "gold"))
        or row.get("_is_current") is not False
    ):
        raise ValueError("candidate rows belong to another IUPHAR profile")
    if contract == "3.3.0":
        hash_profile = target_v33_normalization_profile()
    elif contract == "3.2.0":
        hash_profile = target_v32_normalization_profile()
    else:
        hash_profile = target_v31_normalization_profile()
    hash_rows = (
        [row for row in new if row.get("_is_current") is not False]
        if source_profile is not None and name == "gold"
        else new
    )
    _verify_candidate_hashes(hash_rows, include_fields, hash_profile)
    return result, new


def _require_v33_layer_policy(
    contract: str,
    source_profile: str,
    additions: Mapping[tuple[str, int | None], Mapping[str, object]],
    refresh_v31: bool,
) -> None:
    if (
        contract != "3.3.0"
        or source_profile not in {"V31", "V32"}
        or additions
        or refresh_v31
    ):
        raise ValueError("invalid V33 source validation policy")


def _validate_v33_source_rows(
    name: str,
    old: Sequence[Mapping[str, object]],
    new: Sequence[Mapping[str, object]],
    legacy_include_fields: tuple[str, ...],
    source_profile: str,
) -> dict[str, object]:
    """Verify the original cohort and frozen source hashes for V33 migration."""
    source_contract = "3.1.0" if source_profile == "V31" else "3.2.0"
    source_classification = frozenset(classification_fields(source_contract))
    all_classification = frozenset(classification_fields("3.3.0"))
    if any(
        set(row).intersection(all_classification) != source_classification
        for row in old
    ):
        raise ValueError("source classification schema does not match source profile")
    old_by_id, new_by_id = _by_id(old), _by_id(new)
    if set(old_by_id) != set(new_by_id):
        raise ValueError("candidate target IDs differ from the full canonical cohort")
    source_fields = tuple(
        dict.fromkeys((*legacy_include_fields, *classification_fields(source_contract)))
    )
    if not legacy_include_fields:
        raise ValueError("explicit frozen legacy hash include-policy required")
    source_hash_profile = (
        target_v31_normalization_profile()
        if source_profile == "V31"
        else target_v32_normalization_profile()
    )
    for key, previous in old_by_id.items():
        _compare_single_row(
            key,
            previous,
            new_by_id[key],
            legacy_include_fields=legacy_include_fields,
            source_fields=source_fields,
            source_profile=source_hash_profile,
            classification=source_classification,
            refresh_v31=True,
        )
    if name == "gold":
        _verify_v33_closed_gold_history(old, new, legacy_include_fields, source_profile)
    return {"rows": len(new), "legacy_hashes_verified": len(old), "restored_rows": 0}


def _validate_refresh_history(source: Path, candidate: Path) -> None:
    """A refresh appends one Delta version and retains all original files."""
    from bioetl.infrastructure.storage.target_classification_migration_bundle import (
        _tree_hashes,
    )

    previous, refreshed = DeltaTable(str(source)), DeltaTable(str(candidate))
    if (
        previous.metadata().id != refreshed.metadata().id
        or refreshed.version() != previous.version() + 1
    ):
        raise ValueError(
            "V31 refresh must append one version to the existing Delta table"
        )
    if previous.schema() != refreshed.schema():
        raise ValueError("V31 refresh changed the Delta schema")
    before, after = _tree_hashes(source), _tree_hashes(candidate)
    if any(after.get(path) != digest for path, digest in before.items()):
        raise ValueError("V31 refresh changed an original Delta file")

"""Read-only four-destination baseline for Target V37 fresh-root (#14011)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from functools import partial
from hashlib import file_digest, sha256
from pathlib import Path
from typing import cast

from deltalake import DeltaTable

from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_MARKER,
)
from bioetl.infrastructure.config.composite_config_api import (
    load_composite_config,
    merge_external_dq_overrides,
    merge_external_shared_policy,
)
from bioetl.infrastructure.config.config_root import resolve_repo_relative_path
from bioetl.infrastructure.config.pipeline_config_api import (
    load_pipeline_config_uncached,
)
from bioetl.infrastructure.storage.target_v37_fresh_root_types import (
    ARTIFACT,
    COMPOSITE_GOLD_CONTRACT,
    INSTRUCTION_VERSION,
    LEGACY_MARKER,
    REQUIRED_MARKER,
    SCHEMA_VERSION,
    STANDALONE_CONTRACT,
    DestinationPair,
    FreshRootBaseline,
    LayerName,
    ReleasePins,
    TableBaseline,
    TableOwner,
)


def destination_pairs(data_root: Path) -> tuple[DestinationPair, DestinationPair]:
    """Resolve the four Target destinations under a data root."""
    output = data_root / "output"
    return (
        DestinationPair(
            "chembl",
            output / "silver" / "chembl" / "target",
            output / "gold" / "chembl" / "target",
        ),
        DestinationPair(
            "composite",
            output / "silver" / "composite" / "target",
            output / "gold" / "composite" / "target",
        ),
    )


def _path_digest(path: Path) -> str:
    """Hash file names relative to the table root so absolute/relative roots match."""
    root = path.resolve()
    if not root.exists():
        return sha256(b"").hexdigest()
    payload = b"\n".join(
        sorted(
            child.relative_to(root).as_posix().encode()
            for child in root.rglob("*")
            if child.is_file()
        )
    )
    return sha256(payload).hexdigest()


def _read_marker(table: DeltaTable) -> str | None:
    """Return the V37 marker when present; legacy schemas without it yield None."""
    names = frozenset(field.name for field in table.schema().fields)
    if EFFECTIVE_SUBCLASS_MARKER not in names:
        return None
    frame = table.to_pyarrow_table(columns=[EFFECTIVE_SUBCLASS_MARKER])
    if frame.num_rows == 0:
        return None
    values = {
        None if value is None else str(value)
        for value in frame.column(EFFECTIVE_SUBCLASS_MARKER).to_pylist()
    }
    if len(values) != 1:
        return None
    return next(iter(values))


def _key_set_digest(table: DeltaTable) -> str | None:
    """Hash the sorted business key set used for RF-113 readback compare."""
    names = frozenset(field.name for field in table.schema().fields)
    if "target_id" not in names:
        return None
    keys = {
        None if value is None else str(value)
        for value in table.to_pyarrow_table(columns=["target_id"])
        .column("target_id")
        .to_pylist()
    }
    if None in keys:
        raise ValueError("target_id key set must not contain nulls")
    payload = "\n".join(sorted(cast(set[str], keys))).encode()
    return sha256(payload).hexdigest()


def inspect_table(
    path: Path,
    *,
    owner: TableOwner,
    layer: LayerName,
    include_identity: bool = True,
) -> TableBaseline:
    """Read Delta identity for one destination without mutating it."""
    resolved = path.resolve()
    baseline: TableBaseline = {
        "owner": owner,
        "layer": layer,
        "path": str(resolved),
        "exists": resolved.exists(),
        "delta_version": None,
        "delta_table_id": None,
        "delta_schema_sha256": None,
        "row_count": None,
        "marker": None,
        "path_sha256": _path_digest(resolved),
        "key_set_sha256": None,
    }
    if not resolved.exists():
        return baseline
    table = DeltaTable(str(resolved))
    baseline["delta_version"] = int(table.version())
    if include_identity:
        baseline["delta_table_id"] = str(table.metadata().id)
        baseline["delta_schema_sha256"] = sha256(
            table.schema().to_json().encode()
        ).hexdigest()
        baseline["key_set_sha256"] = _key_set_digest(table)
    baseline["row_count"] = table.to_pyarrow_dataset().count_rows()
    baseline["marker"] = _read_marker(table)
    return baseline


def _file_sha256(path: Path) -> bytes:
    with path.open("rb") as source:
        return file_digest(source, "sha256").digest()


def _config_digest(root: Path) -> str:
    if not root.is_dir():
        raise ValueError(f"configuration root is missing: {root}")
    digest = sha256()
    for path in sorted(root.rglob("*")):
        if path.name.startswith(".env"):
            continue
        if path.is_symlink() or path.is_junction():
            raise ValueError(f"configuration baseline cannot use linked paths: {path}")
        if path.is_file():
            digest.update(path.relative_to(root).as_posix().encode() + b"\x00")
            digest.update(_file_sha256(path))
    return digest.hexdigest()


def _referenced_sha256(document: Mapping[str, object], field: str) -> str:
    reference = document.get(field)
    if not isinstance(reference, Mapping):
        raise ValueError(f"candidate IUPHAR profile missing {field}")
    digest = reference.get("sha256")
    if not isinstance(digest, str) or not digest.strip():
        raise ValueError(f"candidate IUPHAR profile missing {field}.sha256")
    return digest


def _text_field(document: Mapping[str, object], field: str) -> str:
    value = document.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"candidate IUPHAR profile missing {field}")
    return value


def _candidate_profile(config_root: Path) -> tuple[str, ReleasePins]:
    classification = load_pipeline_config_uncached(
        "chembl_target", configs_root=config_root
    ).target_classification
    composite = load_composite_config(
        "target",
        configs_root=config_root,
        dq_override_merger=partial(
            merge_external_dq_overrides, dependency_root=config_root
        ),
        shared_policy_merger=partial(
            merge_external_shared_policy, dependency_root=config_root
        ),
    )
    if (
        classification.mode != "enrich"
        or classification.table_contract != STANDALONE_CONTRACT
        or composite.gold_contract_version != COMPOSITE_GOLD_CONTRACT
    ):
        raise ValueError(
            "candidate configuration must select enrich and contracts 3.7.0 / 1.7.0"
        )
    profile = resolve_repo_relative_path(
        classification.snapshot_manifest or "", dependency_root=config_root.parent
    )
    if not profile.is_relative_to(config_root) or not profile.is_file():
        raise ValueError(
            "candidate IUPHAR profile must be inside its configuration root"
        )
    digest = _file_sha256(profile).hex()
    if digest != classification.snapshot_manifest_sha256:
        raise ValueError("candidate IUPHAR profile digest does not match configuration")
    try:
        document: object = json.loads(profile.read_bytes())
    except (OSError, ValueError) as exc:
        raise ValueError("cannot read candidate IUPHAR profile") from exc
    if not isinstance(document, dict):
        raise ValueError("candidate IUPHAR profile must be a JSON object")
    pins: ReleasePins = {
        "profile_sha256": digest,
        "acceptance_sha256": _referenced_sha256(document, "acceptance"),
        "snapshot_manifest_sha256": _referenced_sha256(document, "snapshot"),
        "rules_version": _text_field(document, "rules_version"),
        "matching_policy_version": _text_field(document, "matching_policy_version"),
        "classification_schema_version": _text_field(
            document, "classification_schema_version"
        ),
        "normalization_version": _text_field(document, "normalization_version"),
        "gold_family_approvals_sha256": _referenced_sha256(
            document, "gold_family_approvals"
        ),
        "table_contract": STANDALONE_CONTRACT,
        "composite_contract": COMPOSITE_GOLD_CONTRACT,
    }
    return digest, pins


def _inspect_destinations(
    data_root: Path, *, include_identity: bool = True
) -> list[TableBaseline]:
    tables: list[TableBaseline] = []
    for pair in destination_pairs(data_root):
        tables.append(
            inspect_table(
                pair.silver,
                owner=pair.owner,
                layer="silver",
                include_identity=include_identity,
            )
        )
        tables.append(
            inspect_table(
                pair.gold,
                owner=pair.owner,
                layer="gold",
                include_identity=include_identity,
            )
        )
    return tables


def capture_baseline(
    *,
    release_id: str,
    config_root: Path,
    data_root: Path,
    candidate: bool = False,
) -> FreshRootBaseline:
    """Capture a read-only baseline of the four Target destinations."""
    if not release_id.strip():
        raise ValueError("release_id is required")
    config_root = config_root.resolve()
    data_root = data_root.resolve()
    config_sha256 = _config_digest(config_root)
    profile_sha256: str | None = None
    release_pins: ReleasePins | None = None
    if candidate:
        profile_sha256, release_pins = _candidate_profile(config_root)
    baseline: FreshRootBaseline = {
        "artifact": ARTIFACT,
        "schema_version": SCHEMA_VERSION,
        "instruction_version": INSTRUCTION_VERSION,
        "release_id": release_id,
        "config_root": str(config_root),
        "data_root": str(data_root),
        "standalone_contract": STANDALONE_CONTRACT if candidate else None,
        "composite_gold_contract": COMPOSITE_GOLD_CONTRACT if candidate else None,
        "config_sha256": config_sha256,
        "required_marker": REQUIRED_MARKER,
        "legacy_marker": LEGACY_MARKER,
        "tables": _inspect_destinations(data_root),
    }
    if profile_sha256 is not None:
        baseline["profile_sha256"] = profile_sha256
    if release_pins is not None:
        baseline["release_pins"] = release_pins
    return baseline


def require_release_pins(baseline: FreshRootBaseline) -> ReleasePins:
    """Fail closed unless the candidate baseline carries RF-113 release pins."""
    pins = baseline.get("release_pins")
    if pins is None:
        raise ValueError("candidate baseline is missing RF-113 release pins")
    required = (
        "profile_sha256",
        "acceptance_sha256",
        "snapshot_manifest_sha256",
        "rules_version",
        "matching_policy_version",
        "classification_schema_version",
        "normalization_version",
        "gold_family_approvals_sha256",
        "table_contract",
        "composite_contract",
    )
    for field in required:
        value = pins.get(field)  # type: ignore[literal-required]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"candidate release pin missing: {field}")
    return pins


def require_candidate_ready(baseline: FreshRootBaseline) -> None:
    """Fail closed unless all four destinations carry marker 1.1.0 and Delta ≥ 0."""
    if len(baseline["tables"]) != 4:
        raise ValueError("candidate baseline must cover four destinations")
    require_release_pins(baseline)
    for table in baseline["tables"]:
        if not table["exists"]:
            raise ValueError(f"candidate table missing: {table['path']}")
        if (
            not table.get("delta_table_id")
            or table["delta_version"] is None
            or table["delta_version"] < 0
        ):
            raise ValueError(f"candidate Delta identity missing: {table['path']}")
        if table.get("key_set_sha256") is None:
            raise ValueError(f"candidate key set missing: {table['path']}")
        if table["marker"] != REQUIRED_MARKER:
            raise ValueError(
                "candidate requires "
                f"{EFFECTIVE_SUBCLASS_MARKER}={REQUIRED_MARKER}; "
                f"got {table['marker']!r} at {table['path']}"
            )
        if table["row_count"] is None or table["row_count"] < 1:
            raise ValueError(f"candidate table is empty: {table['path']}")


def require_candidate_matches_qualified_baseline(
    qualified: Mapping[str, object],
    current: FreshRootBaseline,
) -> None:
    """Bind candidate publication to the separately captured qualification."""
    if current != qualified:
        raise ValueError(
            "candidate configuration or tables differ from the qualified baseline"
        )


def require_legacy_rollback_ready(baseline: FreshRootBaseline) -> None:
    """Require the legacy root to keep both complete Silver/Gold pairs."""
    _require_legacy_tables_ready(baseline["tables"])


def _require_legacy_tables_ready(tables: list[TableBaseline]) -> None:
    if len(tables) != 4:
        raise ValueError("legacy baseline must cover four destinations")
    missing = [table["path"] for table in tables if not table["exists"]]
    if missing:
        raise ValueError(
            "legacy root must keep all four Target destinations for rollback: "
            + ", ".join(missing)
        )


def require_disjoint_destinations(
    legacy: FreshRootBaseline, candidate: FreshRootBaseline
) -> None:
    """Require independent physical destinations, including Delta identities."""
    tables = legacy["tables"] + candidate["tables"]
    if (
        len({table["path"] for table in tables}) != 8
        or len({table["delta_table_id"] for table in tables}) != 8
    ):
        raise ValueError(
            "legacy and candidate must use eight distinct Delta destinations"
        )


def require_rollback_matches_baseline(
    expected: FreshRootBaseline, current: FreshRootBaseline
) -> None:
    require_legacy_rollback_ready(current)
    if current != expected:
        raise ValueError(
            "legacy configuration or tables differ from the rollback baseline"
        )


def readback_matches_baseline(
    expected: FreshRootBaseline, current: FreshRootBaseline
) -> None:
    """Require full four-table identity equality after interrupt or rollback."""
    if len(expected["tables"]) != 4 or len(current["tables"]) != 4:
        raise ValueError("readback must cover all four Target destinations")
    for before, after in zip(expected["tables"], current["tables"], strict=True):
        for field in (
            "owner",
            "layer",
            "delta_version",
            "delta_table_id",
            "delta_schema_sha256",
            "row_count",
            "marker",
            "path_sha256",
            "key_set_sha256",
        ):
            if before.get(field) != after.get(field):  # type: ignore[literal-required]
                raise ValueError(
                    "four-table readback differs from the recovery baseline: "
                    f"{before['owner']}/{before['layer']}.{field}"
                )
    if expected.get("config_sha256") != current.get("config_sha256"):
        raise ValueError("configuration digest differs from the recovery baseline")
    if expected.get("release_pins") != current.get("release_pins"):
        raise ValueError("release pins differ from the recovery baseline")


def require_historical_rollback_matches_baseline(
    expected: FreshRootBaseline, *, data_root: Path
) -> None:
    """Verify only table properties recorded by the version-1 journal."""
    current_tables = _inspect_destinations(data_root.resolve(), include_identity=False)
    _require_legacy_tables_ready(current_tables)
    if len(expected["tables"]) != len(current_tables) or any(
        not _matches_historical_table(actual, before)
        for actual, before in zip(current_tables, expected["tables"], strict=True)
    ):
        raise ValueError("legacy Delta tables differ from the rollback baseline")


def _matches_historical_table(current: TableBaseline, recorded: TableBaseline) -> bool:
    current_version = current["delta_version"]
    version = recorded["delta_version"]
    if version is None or current_version is None or current_version < version:
        return False
    if current_version == version:
        return all(current.get(key) == value for key, value in recorded.items())
    if any(
        current[key] != recorded[key] for key in ("owner", "layer", "path", "exists")
    ):
        return False

    # The v1 snapshot predates the writer stop. Verify its observations through
    # Delta history without restoring the table or comparing newer filenames.
    table = DeltaTable(current["path"])
    table_id = table.metadata().id
    table.load_as_version(version)
    return (
        table.version() == version
        and table.metadata().id == table_id
        and table.to_pyarrow_dataset().count_rows() == recorded["row_count"]
        and _read_marker(table) == recorded["marker"]
    )

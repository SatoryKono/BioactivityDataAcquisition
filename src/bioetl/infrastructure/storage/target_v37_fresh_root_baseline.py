"""Read-only four-destination baseline for Target V37 fresh-root (#14011)."""

from __future__ import annotations

from collections.abc import Mapping
from functools import partial
from hashlib import sha256
from pathlib import Path

import meteorjson as orjson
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
from bioetl.infrastructure.storage.target_v37_fresh_root_pins import (
    key_set_digest,
    release_pins_from_document,
)
from bioetl.infrastructure.storage.target_v37_fresh_root_pins import (
    readback_matches_baseline as readback_matches_baseline,
)
from bioetl.infrastructure.storage.target_v37_fresh_root_pins import (
    require_release_pins as require_release_pins,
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
        baseline["key_set_sha256"] = key_set_digest(table)
    baseline["row_count"] = table.to_pyarrow_dataset().count_rows()
    baseline["marker"] = _read_marker(table)
    return baseline


def _file_sha256(path: Path, *, payload_out: list[bytes] | None = None) -> bytes:
    with path.open("rb") as source:
        payload = source.read()
    if payload_out is not None:
        payload_out.append(payload)
    return sha256(payload).digest()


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


def _candidate_profile(
    config_root: Path,
    *,
    standalone_contract: str = STANDALONE_CONTRACT,
    composite_contract: str = COMPOSITE_GOLD_CONTRACT,
) -> tuple[str, ReleasePins]:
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
        or classification.table_contract != standalone_contract
        or composite.gold_contract_version != composite_contract
    ):
        raise ValueError(
            "candidate configuration must select enrich and contracts "
            f"{standalone_contract} / {composite_contract}"
        )
    profile = resolve_repo_relative_path(
        classification.snapshot_manifest or "", dependency_root=config_root.parent
    )
    if not profile.is_relative_to(config_root) or not profile.is_file():
        raise ValueError(
            "candidate IUPHAR profile must be inside its configuration root"
        )
    payload_out: list[bytes] = []
    digest = _file_sha256(profile, payload_out=payload_out).hex()
    if digest != classification.snapshot_manifest_sha256:
        raise ValueError("candidate IUPHAR profile digest does not match configuration")
    try:
        document: object = orjson.loads(payload_out[0])
    except orjson.JSONDecodeError as exc:
        raise ValueError("cannot parse candidate IUPHAR profile") from exc
    if not isinstance(document, dict):
        raise ValueError("candidate IUPHAR profile must be a JSON object")
    pins = release_pins_from_document(document, digest)
    pins["table_contract"] = standalone_contract
    pins["composite_contract"] = composite_contract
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
    pins: ReleasePins | None = None
    if candidate:
        profile_sha256, pins = _candidate_profile(config_root)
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
    if pins is not None:
        baseline["release_pins"] = pins
    return baseline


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

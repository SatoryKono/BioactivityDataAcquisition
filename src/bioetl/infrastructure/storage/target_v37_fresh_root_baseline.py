"""Read-only four-destination baseline for Target V37 fresh-root (#14011)."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

from deltalake import DeltaTable

from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_MARKER,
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


def inspect_table(path: Path, *, owner: TableOwner, layer: LayerName) -> TableBaseline:
    """Read Delta identity for one destination without mutating it."""
    resolved = path.resolve()
    baseline: TableBaseline = {
        "owner": owner,
        "layer": layer,
        "path": str(resolved),
        "exists": resolved.exists(),
        "delta_version": None,
        "row_count": None,
        "marker": None,
        "path_sha256": _path_digest(resolved),
    }
    if not resolved.exists():
        return baseline
    table = DeltaTable(str(resolved))
    baseline["delta_version"] = int(table.version())
    baseline["row_count"] = int(table.to_pyarrow_table().num_rows)
    baseline["marker"] = _read_marker(table)
    return baseline


def capture_baseline(
    *,
    release_id: str,
    config_root: Path,
    data_root: Path,
) -> FreshRootBaseline:
    """Capture a read-only baseline of the four Target destinations."""
    if not release_id.strip():
        raise ValueError("release_id is required")
    config_root = config_root.resolve()
    data_root = data_root.resolve()
    tables: list[TableBaseline] = []
    for pair in destination_pairs(data_root):
        tables.append(inspect_table(pair.silver, owner=pair.owner, layer="silver"))
        tables.append(inspect_table(pair.gold, owner=pair.owner, layer="gold"))
    return {
        "artifact": ARTIFACT,
        "schema_version": SCHEMA_VERSION,
        "instruction_version": INSTRUCTION_VERSION,
        "release_id": release_id,
        "config_root": str(config_root),
        "data_root": str(data_root),
        "standalone_contract": STANDALONE_CONTRACT,
        "composite_gold_contract": COMPOSITE_GOLD_CONTRACT,
        "required_marker": REQUIRED_MARKER,
        "legacy_marker": LEGACY_MARKER,
        "tables": tables,
    }


def require_candidate_ready(baseline: FreshRootBaseline) -> None:
    """Fail closed unless all four destinations carry marker 1.1.0 and Delta ≥ 0."""
    if len(baseline["tables"]) != 4:
        raise ValueError("candidate baseline must cover four destinations")
    for table in baseline["tables"]:
        if not table["exists"]:
            raise ValueError(f"candidate table missing: {table['path']}")
        if table["delta_version"] is None or table["delta_version"] < 0:
            raise ValueError(f"candidate Delta version missing: {table['path']}")
        if table["marker"] != REQUIRED_MARKER:
            raise ValueError(
                "candidate requires "
                f"{EFFECTIVE_SUBCLASS_MARKER}={REQUIRED_MARKER}; "
                f"got {table['marker']!r} at {table['path']}"
            )
        if table["row_count"] is None or table["row_count"] < 1:
            raise ValueError(f"candidate table is empty: {table['path']}")


def require_candidate_matches_qualified_baseline(
    qualified: FreshRootBaseline,
    current: FreshRootBaseline,
) -> None:
    """Reject cutover when candidate tables drifted after begin-cutover."""
    if qualified["data_root"] != current["data_root"]:
        raise ValueError("candidate data root drifted after begin-cutover")
    keyed = {(table["owner"], table["layer"]): table for table in qualified["tables"]}
    if len(keyed) != 4:
        raise ValueError("qualified candidate baseline must cover four destinations")
    for table in current["tables"]:
        expected = keyed.get((table["owner"], table["layer"]))
        if expected is None:
            raise ValueError(
                "candidate destination missing from qualified baseline: "
                f"{table['owner']}/{table['layer']}"
            )
        if (
            table["delta_version"] != expected["delta_version"]
            or table["marker"] != expected["marker"]
            or table["row_count"] != expected["row_count"]
            or table["path_sha256"] != expected["path_sha256"]
        ):
            raise ValueError(
                "candidate tables changed after begin-cutover; "
                f"refusing publish for {table['owner']}/{table['layer']} "
                f"(qualified delta={expected['delta_version']!r} "
                f"marker={expected['marker']!r}; "
                f"current delta={table['delta_version']!r} "
                f"marker={table['marker']!r})"
            )


def require_legacy_rollback_ready(baseline: FreshRootBaseline) -> None:
    """Require the legacy root to keep both complete Silver/Gold pairs."""
    if len(baseline["tables"]) != 4:
        raise ValueError("legacy baseline must cover four destinations")
    missing = [table["path"] for table in baseline["tables"] if not table["exists"]]
    if missing:
        raise ValueError(
            "legacy root must keep all four Target destinations for rollback: "
            + ", ".join(missing)
        )


__all__ = [
    "capture_baseline",
    "destination_pairs",
    "inspect_table",
    "require_candidate_matches_qualified_baseline",
    "require_candidate_ready",
    "require_legacy_rollback_ready",
]

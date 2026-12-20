"""Build, validate and read back the versioned taxonomy node registry."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from iuphar_target_class.taxonomy_audit import CONTROL_33
from iuphar_target_class.taxonomy_node_conflicts import (
    branch_863_conflict_rows,
    unlabeled_branch_rows,
)
from iuphar_target_class.taxonomy_node_graph import (
    all_full_paths,
    diamond_ids,
    format_path,
    parent_map_from_rows,
    validate_official_graph,
)
from iuphar_target_class.taxonomy_node_identity import (
    AUX_ONLY_IDS,
    CATALOG_VERSION,
    DIMENSION_FAMILY,
    GRAPH_VERSION,
    NS_AUX,
    NS_OFFICIAL,
    REGISTRY_SCHEMA,
    UNNAMED_OFFICIAL_IDS,
    TaxonomyIdentityError,
    aux_id,
    composite_id,
    official_id,
    reject_name_derived_id,
    require_supported_version,
)
from iuphar_target_class.taxonomy_node_serialize import attach_checksum, verify_snapshot
from iuphar_target_class.taxonomy_node_sources import (
    load_catalog_labels,
    load_composite_keys,
    load_source_names,
    official_rows,
)

PATH_592 = ("688->862->699->683->592", "690->698->683->592")
PATHS_953 = ("688->862->953", "864->954->953")


def build_registry(
    rows: Sequence[tuple[int, str, tuple[int, ...]]] | None = None,
    catalog: Mapping[str, str] | None = None,
    names: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Build a deterministic registry from one pinned snapshot."""
    family_rows = tuple(rows) if rows is not None else official_rows()
    labels = dict(catalog) if catalog is not None else load_catalog_labels()
    source_names = dict(names) if names is not None else load_source_names()
    parent_map = parent_map_from_rows(family_rows)
    validate_official_graph(parent_map)
    types = {str(family_id): node_type for family_id, node_type, _ in family_rows}
    paths = all_full_paths(parent_map)
    nodes = _official_nodes(parent_map, types, labels, source_names)
    nodes.extend(_aux_nodes(labels))
    nodes.extend(_composite_nodes())
    path_rows = _path_rows(paths)
    bindings = _catalog_bindings(labels, parent_map, paths)
    conflicts = branch_863_conflict_rows(parent_map)
    unlabeled = unlabeled_branch_rows(parent_map)
    payload = {
        "schema": REGISTRY_SCHEMA,
        "graph_version": GRAPH_VERSION,
        "catalog_version": CATALOG_VERSION,
        "release": GRAPH_VERSION,
        "namespaces": {
            "official": NS_OFFICIAL,
            "aux": NS_AUX,
            "composite": "iuphar.family.composite",
            "local": "bioetl.local",
        },
        "nodes": sorted(nodes, key=lambda item: item["stable_id"]),
        "paths": path_rows,
        "catalog_bindings": bindings,
        "branch_863_conflicts": conflicts,
        "branch_863_unlabeled": unlabeled,
        "handoff_14678": _handoff_rows(conflicts),
        "diamonds": list(diamond_ids(parent_map)),
        "counts": _counts(parent_map, labels, path_rows, bindings, paths),
        "readback_examples": _readback_examples(nodes, path_rows),
        "migration_journal": _baseline_journal(conflicts),
        "collisions": _collision_report(nodes, labels),
    }
    _assert_acceptance_counts(payload, parent_map, paths)
    return attach_checksum(payload)


def read_registry(
    payload: Mapping[str, Any], *, expected_hash: str | None = None
) -> dict[str, Any]:
    """Read one supported snapshot and reject a substituted version or hash."""
    require_supported_version(str(payload.get("graph_version", "")))
    verify_snapshot(payload, expected_hash=expected_hash)
    parent_map = {
        node["native_id"]: tuple(node["parents"])
        for node in payload["nodes"]
        if node["namespace"] == NS_OFFICIAL
    }
    validate_official_graph(parent_map)
    return dict(payload)


def detect_missing_path_592(path_rows: Iterable[Mapping[str, str]]) -> None:
    """Loss of one path of 592 must be visible while diamonds stay intact."""
    found = {row["full_path"] for row in path_rows if row["family_id"] == "592"}
    if found != set(PATH_592):
        raise TaxonomyIdentityError(f"path set for 592 drifted: {sorted(found)}")


def reject_aux_only_for_required(native_id: str, required_ids: frozenset[str]) -> None:
    """A previously required official vertex cannot become AUX_ONLY."""
    if native_id in required_ids:
        raise TaxonomyIdentityError(
            f"required official vertex cannot be AUX_ONLY: {native_id}"
        )


def _official_nodes(
    parent_map: Mapping[str, tuple[str, ...]],
    types: Mapping[str, str],
    labels: Mapping[str, str],
    names: Mapping[str, str],
) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    for native in sorted(parent_map, key=int):
        identity = official_id(native)
        display = names.get(native)
        if native in UNNAMED_OFFICIAL_IDS:
            display = None
        reject_name_derived_id(native, display)
        nodes.append(
            {
                "stable_id": identity.stable_id,
                "namespace": identity.namespace,
                "native_id": identity.native_id,
                "node_type": types[native],
                "dimension": DIMENSION_FAMILY,
                "graph_version": GRAPH_VERSION,
                "parents": list(parent_map[native]),
                "valid_from": GRAPH_VERSION,
                "valid_to": None,
                "source": "gtopdb",
                "display_name": display,
                "catalog_label": labels.get(native),
                "status": "active",
                "vote_eligible": False,
            }
        )
    return nodes


def _aux_nodes(labels: Mapping[str, str]) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    for native in sorted(AUX_ONLY_IDS, key=int):
        identity = aux_id(native)
        nodes.append(
            {
                "stable_id": identity.stable_id,
                "namespace": identity.namespace,
                "native_id": identity.native_id,
                "node_type": None,
                "dimension": DIMENSION_FAMILY,
                "graph_version": GRAPH_VERSION,
                "parents": [],
                "valid_from": GRAPH_VERSION,
                "valid_to": None,
                "source": "iuphar_family_csv",
                "display_name": None,
                "catalog_label": labels[native],
                "status": "AUX_ONLY",
                "vote_eligible": False,
                "reason": (
                    "record exists only in the auxiliary source; "
                    "official type, path and vote stay empty"
                ),
            }
        )
    return nodes


def _composite_nodes() -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    for native in load_composite_keys():
        identity = composite_id(native)
        nodes.append(
            {
                "stable_id": identity.stable_id,
                "namespace": identity.namespace,
                "native_id": identity.native_id,
                "node_type": None,
                "dimension": DIMENSION_FAMILY,
                "graph_version": GRAPH_VERSION,
                "parents": [],
                "valid_from": GRAPH_VERSION,
                "valid_to": None,
                "source": "iuphar_family_csv",
                "display_name": None,
                "catalog_label": None,
                "status": "COMPOSITE_AUX",
                "vote_eligible": False,
            }
        )
    return nodes


def _path_rows(
    paths: Mapping[str, tuple[tuple[str, ...], ...]],
) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for native in sorted(paths, key=int):
        identity = official_id(native)
        for index, path in enumerate(paths[native]):
            rows.append(
                {
                    "graph_version": GRAPH_VERSION,
                    "family_id": native,
                    "stable_id": identity.stable_id,
                    "path_index": str(index),
                    "full_path": format_path(path),
                }
            )
    return rows


def _catalog_bindings(
    labels: Mapping[str, str],
    parent_map: Mapping[str, tuple[str, ...]],
    paths: Mapping[str, tuple[tuple[str, ...], ...]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for native in sorted(labels, key=int):
        if native in AUX_ONLY_IDS:
            identity = aux_id(native)
            rows.append(
                {
                    "catalog_key": native,
                    "stable_id": identity.stable_id,
                    "catalog_label": labels[native],
                    "status": "AUX_ONLY",
                    "path_count": 0,
                    "vote_eligible": False,
                }
            )
            continue
        if native not in parent_map:
            raise TaxonomyIdentityError(f"catalog key has no official node: {native}")
        identity = official_id(native)
        rows.append(
            {
                "catalog_key": native,
                "stable_id": identity.stable_id,
                "catalog_label": labels[native],
                "status": "MAPPED",
                "path_count": len(paths[native]),
                "vote_eligible": False,
            }
        )
    return rows


def _handoff_rows(conflicts: Sequence[Mapping[str, str]]) -> list[dict[str, str]]:
    return [
        {
            "family_id": row["family_id"],
            "stable_id": row["stable_id"],
            "historical_label": row["historical_label"],
            "current_label": row["current_label"],
            "decision": row["decision"],
            "owner": "#14678",
        }
        for row in conflicts
        if row["family_id"] in CONTROL_33
    ]


def _counts(
    parent_map: Mapping[str, tuple[str, ...]],
    labels: Mapping[str, str],
    path_rows: Sequence[Mapping[str, str]],
    bindings: Sequence[Mapping[str, Any]],
    paths: Mapping[str, tuple[tuple[str, ...], ...]],
) -> dict[str, int]:
    mapped = [row for row in bindings if row["status"] == "MAPPED"]
    return {
        "official_nodes": len(parent_map),
        "catalog_keys": len(labels),
        "mapped": len(mapped),
        "aux_only": sum(1 for row in bindings if row["status"] == "AUX_ONLY"),
        "mapped_paths": sum(int(row["path_count"]) for row in mapped),
        "path_pairs": len(path_rows),
        "multipath_nodes": sum(1 for native in paths if len(paths[native]) > 1),
        "diamonds": len(diamond_ids(parent_map)),
        "branch_863_conflicts": 44,
    }


def _readback_examples(
    nodes: Sequence[Mapping[str, Any]],
    path_rows: Sequence[Mapping[str, str]],
) -> list[dict[str, Any]]:
    by_id = {node["stable_id"]: node for node in nodes}
    examples = []
    for stable in (
        "gtopdb.family:863",
        "gtopdb.family:953",
        "gtopdb.family:592",
        "iuphar.family.aux:971",
        "gtopdb.family:1132",
        "gtopdb.family:1134",
    ):
        node = by_id[stable]
        examples.append(
            {
                "stable_id": stable,
                "native_id": node["native_id"],
                "display_name": node["display_name"],
                "status": node["status"],
                "paths": [
                    row["full_path"] for row in path_rows if row["stable_id"] == stable
                ],
            }
        )
    return examples


def _baseline_journal(conflicts: Sequence[Mapping[str, str]]) -> list[dict[str, str]]:
    journal = [
        {
            "event": "baseline",
            "graph_version": GRAPH_VERSION,
            "stable_id": official_id("863").stable_id,
            "decision": "KEEP",
            "reason": "pinned snapshot 2026.3.1; no rename, merge or split applied",
        }
    ]
    for row in conflicts:
        journal.append(
            {
                "event": "catalog_path_review",
                "graph_version": GRAPH_VERSION,
                "stable_id": row["stable_id"],
                "decision": row["decision"],
                "reason": row["reason"],
            }
        )
    return journal


def _collision_report(
    nodes: Sequence[Mapping[str, Any]],
    labels: Mapping[str, str],
) -> dict[str, Any]:
    stable_ids = [node["stable_id"] for node in nodes]
    native_official = [
        node["native_id"] for node in nodes if node["namespace"] == NS_OFFICIAL
    ]
    return {
        "duplicate_stable_ids": len(stable_ids) - len(set(stable_ids)),
        "duplicate_official_native_ids": len(native_official)
        - len(set(native_official)),
        "aux_official_overlap": sorted(AUX_ONLY_IDS & set(native_official), key=int),
        "catalog_duplicate_keys": len(labels) - len(set(labels)),
        "name_derived_ids": 0,
        "silent_branch_863_conflicts": 0,
    }


def _assert_acceptance_counts(
    payload: Mapping[str, Any],
    parent_map: Mapping[str, tuple[str, ...]],
    paths: Mapping[str, tuple[tuple[str, ...], ...]],
) -> None:
    counts = payload["counts"]
    if counts["official_nodes"] != 870:
        raise TaxonomyIdentityError("official node count drifted")
    if (
        counts["catalog_keys"] != 626
        or counts["mapped"] != 622
        or counts["aux_only"] != 4
    ):
        raise TaxonomyIdentityError("catalog binding counts drifted")
    if counts["mapped_paths"] != 696 or counts["path_pairs"] != 969:
        raise TaxonomyIdentityError("path counts drifted")
    if counts["multipath_nodes"] != 96 or counts["diamonds"] != 11:
        raise TaxonomyIdentityError("multipath or diamond counts drifted")
    detect_missing_path_592(payload["paths"])
    paths_953 = {format_path(path) for path in paths["953"]}
    if paths_953 != set(PATHS_953):
        raise TaxonomyIdentityError("paths for 953 drifted")
    if len(payload["branch_863_conflicts"]) != 44:
        raise TaxonomyIdentityError("branch 863 conflict count drifted")
    if len(payload["handoff_14678"]) != 33:
        raise TaxonomyIdentityError("14678 handoff count drifted")
    unnamed = {
        node["native_id"]: node["display_name"]
        for node in payload["nodes"]
        if node["native_id"] in UNNAMED_OFFICIAL_IDS
    }
    if unnamed != {"1132": None, "1134": None}:
        raise TaxonomyIdentityError("invented names for 1132 or 1134")
    if set(parent_map) & AUX_ONLY_IDS:
        raise TaxonomyIdentityError("AUX_ONLY key entered the official graph")

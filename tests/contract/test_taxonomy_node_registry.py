"""Contract for #14660 stable taxonomy node identifiers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iuphar_target_class.taxonomy_node_graph import (
    parent_map_from_rows,
    validate_official_graph,
)
from iuphar_target_class.taxonomy_node_identity import (
    TaxonomyIdentityError,
    local_id,
    official_id,
)
from iuphar_target_class.taxonomy_node_lifecycle import (
    NodeRecord,
    RegistrySnapshot,
    apply_split_successor,
    lookup_historical,
    reject_cross_dimension_link,
    reject_reused_id,
    rename_node,
    split_node,
    withdraw_node,
)
from iuphar_target_class.taxonomy_node_registry import (
    build_registry,
    detect_missing_path_592,
    read_registry,
    reject_aux_only_for_required,
)
from iuphar_target_class.taxonomy_node_serialize import payload_sha256, verify_snapshot
from iuphar_target_class.taxonomy_node_sources import official_rows

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]

ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = ROOT / "reports/quality/taxonomy_node_registry.json"
PATHS_PATH = ROOT / "reports/quality/taxonomy_node_paths.csv"
BINDINGS_PATH = ROOT / "reports/quality/taxonomy_catalog_bindings.csv"
JOURNAL_PATH = ROOT / "reports/quality/taxonomy_migration_journal.json"
COLLISIONS_PATH = ROOT / "reports/quality/taxonomy_collision_report.json"


def _snapshot_from_registry(payload: dict) -> RegistrySnapshot:
    nodes = tuple(
        NodeRecord(
            stable_id=row["stable_id"],
            namespace=row["namespace"],
            native_id=row["native_id"],
            node_type=row["node_type"] or "",
            dimension=row["dimension"],
            graph_version=row["graph_version"],
            parents=tuple(row["parents"]),
            valid_from=row["valid_from"],
            valid_to=row["valid_to"],
            source=row["source"],
            display_name=row["display_name"],
            catalog_label=row["catalog_label"],
            status=row["status"],
        )
        for row in payload["nodes"]
        if row["namespace"] == "gtopdb.family"
    )
    return RegistrySnapshot(
        graph_version=payload["graph_version"],
        nodes=nodes,
        relations=(),
        retired_ids=frozenset(),
    )


def test_committed_registry_matches_rebuild() -> None:
    rebuilt = build_registry()
    committed = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    assert committed["graph_sha256"] == rebuilt["graph_sha256"]
    read_registry(committed, expected_hash=rebuilt["graph_sha256"])
    assert PATHS_PATH.exists()
    assert BINDINGS_PATH.exists()
    assert JOURNAL_PATH.exists()
    assert COLLISIONS_PATH.exists()


def test_counts_paths_and_aux_only() -> None:
    registry = build_registry()
    counts = registry["counts"]
    assert counts["official_nodes"] == 870
    assert counts["catalog_keys"] == 626
    assert counts["mapped"] == 622
    assert counts["aux_only"] == 4
    assert counts["mapped_paths"] == 696
    assert counts["path_pairs"] == 969
    assert counts["multipath_nodes"] == 96
    assert counts["diamonds"] == 11
    aux = [row for row in registry["catalog_bindings"] if row["status"] == "AUX_ONLY"]
    assert {row["catalog_key"] for row in aux} == {"971", "1032", "1058", "1084"}
    for row in aux:
        assert row["catalog_label"] == "Other Protein"
        assert row["path_count"] == 0
        assert row["vote_eligible"] is False
        node = next(
            item for item in registry["nodes"] if item["stable_id"] == row["stable_id"]
        )
        assert node["node_type"] is None
        assert node["reason"].startswith("record exists only in the auxiliary source")
    paths_953 = {
        row["full_path"] for row in registry["paths"] if row["family_id"] == "953"
    }
    assert paths_953 == {"688->862->953", "864->954->953"}
    detect_missing_path_592(registry["paths"])


def test_order_independence_and_historical_readback() -> None:
    rows = official_rows()
    forward = build_registry(rows=rows)
    backward = build_registry(rows=tuple(reversed(rows)))
    assert forward["graph_sha256"] == backward["graph_sha256"]
    reread = read_registry(forward)
    snapshot = _snapshot_from_registry(reread)
    node = lookup_historical({"2026.3.1": snapshot}, "2026.3.1", "gtopdb.family:863")
    assert node.native_id == "863"
    assert node.catalog_label == "Transferase"


def test_rename_keeps_id_and_old_snapshot() -> None:
    registry = build_registry()
    original = _snapshot_from_registry(registry)
    renamed = rename_node(
        original,
        "gtopdb.family:863",
        display_name="SLC transporters renamed",
        catalog_label="SLC",
        graph_version="2026.3.1",
    )
    old = lookup_historical({"2026.3.1": original}, "2026.3.1", "gtopdb.family:863")
    new = lookup_historical({"2026.3.1": renamed}, "2026.3.1", "gtopdb.family:863")
    assert old.stable_id == new.stable_id == "gtopdb.family:863"
    assert old.catalog_label == "Transferase"
    assert new.catalog_label == "SLC"
    assert old.native_id == "863"


def test_branch_863_conflicts_and_unlabeled_nodes() -> None:
    registry = build_registry()
    conflicts = registry["branch_863_conflicts"]
    assert len(conflicts) == 44
    decisions = {row["family_id"]: row["decision"] for row in conflicts}
    assert decisions["163"] == "RESOLVED"
    assert decisions["145"] == "HOLD"
    assert decisions["863"] == "BLOCK"
    assert all(row["decision"] in {"RESOLVED", "HOLD", "BLOCK"} for row in conflicts)
    unlabeled = {row["family_id"] for row in registry["branch_863_unlabeled"]}
    assert unlabeled == {"1118", "1119"}
    assert all(
        row["decision"] == "NO_MEMBERSHIP" for row in registry["branch_863_unlabeled"]
    )
    assert len(registry["handoff_14678"]) == 33
    names = {
        row["native_id"]: row["display_name"]
        for row in registry["nodes"]
        if row["native_id"] in {"1132", "1134"}
    }
    assert names == {"1132": None, "1134": None}


def test_negative_cycle_duplicate_split_and_required_vertex() -> None:
    cyclic = (("1", ("2",)), ("2", ("1",)))
    parent_map = dict(cyclic)
    with pytest.raises(TaxonomyIdentityError, match="cycle"):
        validate_official_graph(parent_map)
    with pytest.raises(TaxonomyIdentityError, match="duplicate official id"):
        parent_map_from_rows(((1, "gpcr", ()), (1, "gpcr", ())))
    registry = build_registry()
    snapshot = _snapshot_from_registry(registry)
    split = split_node(
        snapshot,
        "gtopdb.family:863",
        ("gtopdb.family:139", "gtopdb.family:144"),
        evidence=None,
        graph_version="2026.3.1",
    )
    with pytest.raises(TaxonomyIdentityError, match="ambiguous split"):
        apply_split_successor(split, "gtopdb.family:863", "gtopdb.family:139")
    required = frozenset(parent_map_from_rows(official_rows()))
    with pytest.raises(TaxonomyIdentityError, match="cannot be AUX_ONLY"):
        reject_aux_only_for_required("863", required)
    withdrawn = withdraw_node(snapshot, "gtopdb.family:863", graph_version="2026.3.1")
    with pytest.raises(TaxonomyIdentityError, match="retired id reused"):
        reject_reused_id(withdrawn, "gtopdb.family:863")


def test_hash_version_and_path_loss_are_rejected() -> None:
    registry = build_registry()
    tampered = dict(registry)
    tampered["graph_sha256"] = "0" * 64
    with pytest.raises(TaxonomyIdentityError, match="substituted graph hash"):
        verify_snapshot(tampered)
    bad_version = dict(registry)
    bad_version["graph_version"] = "1999.1"
    bad_version["graph_sha256"] = payload_sha256(bad_version)
    with pytest.raises(TaxonomyIdentityError, match="unsupported graph version"):
        read_registry(bad_version)
    reduced = [
        row for row in registry["paths"] if row["full_path"] != "690->698->683->592"
    ]
    with pytest.raises(TaxonomyIdentityError, match="path set for 592"):
        detect_missing_path_592(reduced)
    assert len(registry["diamonds"]) == 11


def test_namespaces_do_not_collide_and_cross_dimension_is_rejected() -> None:
    official = official_id("863")
    local = local_id("local:fixture-node")
    assert official.stable_id != local.stable_id
    with pytest.raises(TaxonomyIdentityError):
        local_id("863")
    left = NodeRecord(
        stable_id=official.stable_id,
        namespace=official.namespace,
        native_id=official.native_id,
        node_type="grouping",
        dimension="family",
        graph_version="2026.3.1",
        parents=(),
        valid_from="2026.3.1",
        valid_to=None,
        source="gtopdb",
        display_name=None,
        catalog_label="Transferase",
        status="active",
    )
    right = NodeRecord(
        stable_id=local.stable_id,
        namespace=local.namespace,
        native_id=local.native_id,
        node_type="local",
        dimension="local_label",
        graph_version="2026.3.1",
        parents=(),
        valid_from="2026.3.1",
        valid_to=None,
        source="bioetl",
        display_name="Transferase",
        catalog_label="Transferase",
        status="active",
    )
    with pytest.raises(TaxonomyIdentityError, match="cross-dimension"):
        reject_cross_dimension_link(right, left)

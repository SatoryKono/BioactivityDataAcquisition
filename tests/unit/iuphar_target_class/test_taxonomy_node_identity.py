"""Unit checks for namespaced taxonomy identifiers."""

from __future__ import annotations

import pytest

from iuphar_target_class.taxonomy_node_identity import (
    TaxonomyIdentityError,
    aux_id,
    composite_id,
    local_id,
    official_id,
    parse_stable_id,
    reject_name_derived_id,
)
from iuphar_target_class.taxonomy_node_lifecycle import (
    NodeRecord,
    RegistrySnapshot,
    merge_nodes,
)

pytestmark = pytest.mark.unit


def test_official_id_stays_literal() -> None:
    identity = official_id(863)
    assert identity.native_id == "863"
    assert identity.stable_id == "gtopdb.family:863"
    assert parse_stable_id(identity.stable_id) == identity


def test_local_and_aux_namespaces_are_separate() -> None:
    assert aux_id("971").stable_id == "iuphar.family.aux:971"
    assert composite_id("0690-1").stable_id == "iuphar.family.composite:0690-1"
    assert local_id("local:alpha").namespace == "bioetl.local"
    with pytest.raises(TaxonomyIdentityError):
        official_id("0863")
    with pytest.raises(TaxonomyIdentityError):
        local_id("local:863")


def test_name_derived_identifier_is_rejected() -> None:
    with pytest.raises(TaxonomyIdentityError, match="display name"):
        reject_name_derived_id("transferase", "Transferase")


def test_merge_retires_source_ids() -> None:
    def node(stable: str, native: str) -> NodeRecord:
        return NodeRecord(
            stable_id=stable,
            namespace="gtopdb.family",
            native_id=native,
            node_type="enzyme",
            dimension="family",
            graph_version="2026.3.1",
            parents=(),
            valid_from="2026.3.1",
            valid_to=None,
            source="gtopdb",
            display_name=None,
            catalog_label=None,
            status="active",
        )

    snapshot = RegistrySnapshot(
        graph_version="2026.3.1",
        nodes=(
            node("gtopdb.family:1", "1"),
            node("gtopdb.family:2", "2"),
        ),
        relations=(),
        retired_ids=frozenset(),
    )
    merged = merge_nodes(
        snapshot,
        ("gtopdb.family:1", "gtopdb.family:2"),
        "gtopdb.family:1",
        evidence="explicit-merge",
        graph_version="2026.3.1",
    )
    assert "gtopdb.family:2" in merged.retired_ids
    withdrawn = next(item for item in merged.nodes if item.native_id == "2")
    assert withdrawn.status == "withdrawn"

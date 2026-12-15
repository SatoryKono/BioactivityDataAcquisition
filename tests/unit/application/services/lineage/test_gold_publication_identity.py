"""Unversioned Gold datasets keep their identity across attested writes."""

from __future__ import annotations

from dataclasses import replace
from uuid import UUID

import pytest

from bioetl.application.observability.control_plane_evidence.lineage_identity import (
    identity_gaps,
)
from bioetl.domain.control_plane import RunLedgerEntry, RunManifest
from bioetl.domain.lineage import (
    DatasetRef,
    LineageEdge,
    LineageEdgeType,
    LineageGraphFragment,
)
from bioetl.domain.types import RunID


pytestmark = pytest.mark.unit
_HEAD = RunManifest(manifest_id="head", predecessor_manifest_id="previous")
_FOREIGN = RunID(UUID("00000000-0000-0000-0000-000000000099"))
_TABLE = "gold:chembl.cell_line"
_CONFLICT = f"node_definition_conflict:{_TABLE}"


def _write(mid: str) -> tuple[LineageGraphFragment, RunLedgerEntry]:
    dataset = DatasetRef(
        "gold",
        "chembl.cell_line",
        path="gold/cell_line",
        run_id=str(_HEAD.run_id),
        manifest_id=mid,
    )
    fragment = LineageGraphFragment(
        fragment_id=f"fragment-{mid}",
        stored_fragment_id=f"stored-{mid}",
        run_id=dataset.run_id,
        manifest_id=mid,
        nodes=(dataset.to_node_ref(),),
    )
    entry = RunLedgerEntry(
        entry_id=f"entry-{mid}",
        run_id=_HEAD.run_id,
        manifest_id=mid,
        occurred_at=_HEAD.created_at,
        event_type="artifact_published",
        stage="gold",
        status="published",
        dataset_ref=dataset.node_id,
        lineage_fragment_id=fragment.fragment_id,
    )
    return fragment, entry


@pytest.mark.parametrize("reverse_fragments", [False, True])
def test_published_successor_accepts_logical_and_stored_fragment_ids(
    reverse_fragments: bool,
) -> None:
    first, first_event = _write("previous")
    last, last_event = _write("head")
    fragments = (last, first) if reverse_fragments else (first, last)
    assert (
        identity_gaps(
            manifest=_HEAD,
            fragments=fragments,
            ledger_entries=(
                first_event,
                replace(last_event, lineage_fragment_id=last.stored_fragment_id),
            ),
        )
        == []
    )


def test_attested_gold_writes_preserve_silver_path_conflicts() -> None:
    first, first_event = _write("previous")
    last, last_event = _write("head")
    silver = DatasetRef("silver", "chembl.cell_line", path="silver/cell_line")
    conflicting_silver = replace(silver, path="silver/alternate")
    fragments = (
        replace(first, nodes=(*first.nodes, silver.to_node_ref())),
        replace(last, nodes=(*last.nodes, conflicting_silver.to_node_ref())),
    )

    assert identity_gaps(
        manifest=_HEAD, fragments=fragments, ledger_entries=(first_event, last_event)
    ) == ["node_definition_conflict:silver:chembl.cell_line"]


@pytest.mark.parametrize(
    "change",
    [
        {"status": "rolled_back"},
        {"event_type": "run_finished"},
        {"stage": "silver"},
        {"lineage_fragment_id": "other-fragment"},
        {"dataset_ref": "gold:other"},
        {"run_id": _FOREIGN},
        {"manifest_id": "off-chain"},
    ],
)
def test_each_write_needs_its_own_publication(change: dict[str, object]) -> None:
    first, first_event = _write("previous")
    last, last_event = _write("head")
    assert _CONFLICT in identity_gaps(
        manifest=_HEAD,
        fragments=(first, last),
        ledger_entries=(replace(first_event, **change), last_event),
    )


def test_predecessor_or_unbound_selection_keeps_strict_comparison() -> None:
    first, first_event = _write("previous")
    last, last_event = _write("head")
    for manifest, ledger in [
        (_HEAD, ()),
        (replace(_HEAD, manifest_id="previous"), (first_event, last_event)),
        (replace(_HEAD, predecessor_manifest_id=None), (first_event, last_event)),
    ]:
        assert _CONFLICT in identity_gaps(
            manifest=manifest, fragments=(first, last), ledger_entries=ledger
        )


@pytest.mark.parametrize(
    "change",
    [
        {"path": "other/path"},
        {"logical_name": "other"},
        {"version": 2},
        {"layer": "silver"},
        {"run_id": str(_FOREIGN)},
        {"manifest_id": "previous"},
    ],
)
def test_successor_contradiction_in_edge_endpoint_is_rejected(
    change: dict[str, object],
) -> None:
    first, first_event = _write("previous")
    last, last_event = _write("head")
    node = last.nodes[0]
    inconsistent = replace(node, attributes={**node.attributes, **change})
    edge = LineageEdge(LineageEdgeType.DERIVED_FROM, inconsistent, node)
    assert _CONFLICT in identity_gaps(
        manifest=_HEAD,
        fragments=(first, replace(last, edges=(edge,))),
        ledger_entries=(first_event, last_event),
    )

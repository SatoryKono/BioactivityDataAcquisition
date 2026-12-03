"""HGNC_NAME search keys match parse_approved_symbol uppercasing."""

from __future__ import annotations

from dataclasses import replace

import pytest

from iuphar_target_class.bioetl_input import KERNEL_EXTENDED_V1, project_target_fields
from iuphar_target_class.identifier_roles import EXTENDED_POLICY_VERSION
from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.models import RawTargetRow, RunProvenance
from iuphar_target_class.pipeline import IndexedSnapshot, classify_batch
from iuphar_target_class.reference_catalog import (
    Coverage,
    IdentityEdge,
    Limits,
    Provenance,
    ReferenceCatalog,
    Scope,
)

pytestmark = pytest.mark.unit


def _hgnc_snapshot() -> IndexedSnapshot:
    scope = Scope("hgnc", "name", "9606", "target")
    source = Provenance("fixture", "row", "hash", "accepted")
    catalog = (
        CatalogTarget(
            "1",
            (),
            None,
            None,
            "9606",
            (),
            (),
            hgnc_names=("C12orf57",),
            approved_hgnc_symbols=("C12orf57",),
        ),
    )
    reference = ReferenceCatalog(
        (IdentityEdge("1", scope, "C12orf57", source),),
        (),
        (),
        (),
        (
            Coverage(scope, True, source),
            Coverage(Scope("text", "full_name", "9606", "target"), True, source),
            Coverage(Scope("text", "synonym", "9606", "target"), True, source),
        ),
        (),
        Limits(10, 10),
    )
    snapshot = IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture",
        complete=True,
        catalog=catalog,
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    return replace(snapshot, reference_catalog=reference)


def test_plain_and_extended_hgnc_name_share_search_key() -> None:
    """Extended projection uppercases symbols; catalog/evidence keep mixed case."""
    snapshot = _hgnc_snapshot()
    provenance = RunProvenance(
        "fixture",
        "base",
        "rules",
        "schema",
        "t",
        "t",
        matching_policy_version=EXTENDED_POLICY_VERSION,
    )
    plain = classify_batch(
        (
            RawTargetRow(
                "plain",
                {"organism": "9606", "hgnc_name": "C12orf57"},
                "protein",
            ),
        ),
        snapshot=snapshot,
        provenance=provenance,
        run_id="fixture",
    ).rows[0]
    projected = project_target_fields(
        {
            "target_id": "CHEMBL1",
            "pref_name": "Fixture",
            "hgnc_name": "C12orf57",
            "target_type": "SINGLE PROTEIN",
            "organism": "Homo sapiens",
            "component_accessions": "P12345",
        },
        "9606",
        input_contract_version=KERNEL_EXTENDED_V1,
        source_record="1",
        source_hash="a" * 64,
    )
    assert projected["hgnc_name"] == "C12ORF57"
    fields = {key: value for key, value in projected.items() if value is not None}
    fields["organism"] = "9606"
    extended = classify_batch(
        (RawTargetRow("extended", fields, "protein"),),
        snapshot=snapshot,
        provenance=provenance,
        run_id="fixture",
    ).rows[0]
    assert plain.result.matched_target_id == "1"
    assert plain.result.match_status == "matched"
    assert extended.result.matched_target_id == "1"
    assert extended.result.match_status == "matched"
    assert extended.validated.approved_hgnc_symbols == ("C12ORF57",)


@pytest.mark.parametrize("separator", [";", ",", "|"])
def test_legacy_hgnc_name_delimiters_match(separator: str) -> None:
    provenance = RunProvenance(
        "fixture",
        "base",
        "rules",
        "schema",
        "t",
        "t",
        matching_policy_version=EXTENDED_POLICY_VERSION,
    )
    row = RawTargetRow(
        "legacy",
        {"organism": "9606", "hgnc_name": separator.join(["C12orf57"] * 2)},
        "protein",
    )
    result = classify_batch(
        (row,), snapshot=_hgnc_snapshot(), provenance=provenance, run_id="fixture"
    ).rows[0]
    assert result.result.match_status == "matched"
    assert result.result.matched_target_id == "1"

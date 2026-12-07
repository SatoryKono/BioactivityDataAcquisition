"""Exercise the source-bound EC policy at the public target-matching entry point."""

from __future__ import annotations

import json

import pytest

from iuphar_target_class import pipeline
from iuphar_target_class.bioetl_input import (
    input_contract_for_policy,
    project_target_fields,
)
from iuphar_target_class.identifier_roles import EXTENDED_POLICY_VERSION
from iuphar_target_class.models import RawTargetRow, RunProvenance
from iuphar_target_class.normalization import validate_input
from tests.unit.iuphar_target_class.test_extended_text_matching import (
    _target,
    _text_snapshot,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("uniprot", "chembl", "status", "allow_synonym"),
    [
        ("2.-.-.-", "3.4.21.5", "conflicting_sources", False),
        (None, "3.4.21.5|2.-.-.-", "multiple_reported", False),
        (None, None, "unassigned", True),
    ],
)
def test_bound_ec_disagreement_blocks_reserve_synonym(
    uniprot, chembl, status, allow_synonym
):
    snapshot = _text_snapshot((_target("1", synonyms=("her1",)),), complete=True)
    provenance = RunProvenance(
        snapshot.snapshot_id,
        None,
        None,
        None,
        "retrieved",
        "started",
        EXTENDED_POLICY_VERSION,
    )
    fields = project_target_fields(
        {
            "component_accessions": ["P00734"],
            "target_protein_synonyms": "HER1",
            "target_ec_sources_v1": {
                "chembl": {"raw": chembl, "bound": True},
                "uniprot": {"raw": uniprot, "accession": "P00734", "bound": True},
            },
        },
        "9606",
    )
    assert fields["ec"] is None
    assert (
        json.loads(fields["source_business_data"])["target_ec_reconciliation_v1"][
            "status"
        ]
        == status
    )
    row = RawTargetRow("row", fields, "protein")
    query = pipeline._match_query(validate_input(row, provenance=provenance), snapshot)
    assert query.use_synonyms is allow_synonym
    assert query.ec_state == ("absent" if allow_synonym else "present")
    result = (
        pipeline.classify_batch(
            (row,), snapshot=snapshot, provenance=provenance, run_id="ec-synonym"
        )
        .rows[0]
        .result
    )
    assert result.candidate_target_ids == (("1",) if allow_synonym else ())


@pytest.mark.parametrize(
    ("allowed", "selected", "depth"), [(False, None, None), (True, "2.7.11.n1", 3)]
)
def test_reconciled_preliminary_ec_respects_the_computational_policy(
    allowed, selected, depth
):
    row = project_target_fields(
        {
            "component_accessions": ["P00734"],
            "target_ec_sources_v1": {"chembl": {"raw": "2.7.11.n1", "bound": True}},
        },
        "9606",
        matching_policy_version=EXTENDED_POLICY_VERSION if allowed else None,
        input_contract_version=input_contract_for_policy(
            EXTENDED_POLICY_VERSION if allowed else None
        ),
    )
    assert row["ec"] == selected
    evidence = json.loads(row["source_business_data"])["target_ec_reconciliation_v1"]
    parsed = evidence["sources"][0]["parsed"][0]
    assert parsed["raw"] == "2.7.11.n1"
    assert parsed["valid"] is allowed
    assert parsed.get("depth") == depth
    assert parsed.get("confirmed_levels", []) == (
        ["2", "2.7", "2.7.11"] if allowed else []
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("unavailable", "unavailable"),
        ("#unavailable", "#unavailable"),
        ("2.3.1.199", None),
        ("invalid", None),
    ],
)
def test_opt_in_ec_projection_preserves_only_explicit_unavailable_marker(raw, expected):
    data = {
        "component_accessions": ["P00734"],
        "target_protein_synonyms": "HER1",
        "target_ec_numbers": raw,
        "target_ec_sources_v1": {"chembl": {"raw": raw, "bound": False}},
    }
    historical = project_target_fields(data, "9606")
    validated = project_target_fields(
        {**data, "target_ec_policy": "validated_activity_v1"},
        "9606",
    )
    assert historical["ec"] is None
    assert validated["ec"] == expected
    assert (
        json.loads(validated["source_business_data"])["target_ec_reconciliation_v1"][
            "status"
        ]
        == "unassigned"
    )


def test_opt_in_unavailable_marker_blocks_ranked_synonym():
    snapshot = _text_snapshot((_target("1", synonyms=("her1",)),), complete=True)
    provenance = RunProvenance(
        snapshot.snapshot_id,
        None,
        None,
        None,
        "retrieved",
        "started",
        EXTENDED_POLICY_VERSION,
    )
    fields = project_target_fields(
        {
            "component_accessions": ["P00734"],
            "target_protein_synonyms": "HER1",
            "target_ec_numbers": "unavailable",
            "target_ec_sources_v1": {"chembl": {"raw": "unavailable", "bound": False}},
            "target_ec_policy": "validated_activity_v1",
        },
        "9606",
    )
    row = validate_input(RawTargetRow("row", fields, "protein"), provenance=provenance)
    assert row.ec_input_state == "unavailable"
    query = pipeline._match_query(row, snapshot)
    assert query.ec_state == "unknown"
    assert not query.use_synonyms

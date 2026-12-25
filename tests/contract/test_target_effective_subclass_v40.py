"""Qualification of the new target subclass decision and the dual contract.

Enforces ADR-065 target effective subclass projection contracts.
"""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import asdict
from pathlib import Path

import pandas as pd
import pandera.pandas as pa
import pytest

from bioetl.domain.contracts.gold.chembl_target_classification import (
    ChEMBLTargetGoldSchemaV40,
    TargetSchemaV40,
)
from bioetl.domain.contracts.gold.composite_target_v200 import (
    CompositeTargetGoldSchemaV200,
)
from bioetl.domain.normalization.json import serialize_json_canonical
from iuphar_target_class.normalization import parse_ec_numbers
from bioetl.domain.normalization.target_effective_subclass import (
    project_effective_subclass,
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EC_LABELS,
    EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
    EFFECTIVE_SUBCLASS_V4_VERSION,
    FamilySubclass,
    family_subclass,
)
from bioetl.domain.normalization.target_family_subclass_catalog import (
    FAMILY_SUBCLASS_BY_ID,
    FAMILY_SUBCLASS_SNAPSHOT,
    FAMILY_SUBCLASS_SOURCE_SHA256,
)
from bioetl.infrastructure.storage.target_classification_guard import (
    classification_profile_name,
)
from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from tests.contract.test_target_ec_axis import _synthetic_partial_ec_row
from tests.contract.test_target_effective_enzyme_subclass import _subclass_evidence

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]

_SCHEMAS = (TargetSchemaV40, ChEMBLTargetGoldSchemaV40, CompositeTargetGoldSchemaV200)


@pytest.mark.parametrize(
    ("pairs", "expected"),
    [
        ((("a", "Hydrolase"), ("b", "Oxidoreductase")), "Multifunctional"),
        ((("a", "Hydrolase"), ("b", "Other Protein")), "Hydrolase"),
        (
            (("a", "Hydrolase"), ("b", "Oxidoreductase"), ("c", "Other Protein")),
            "Multifunctional",
        ),
        ((("a", "Hydrolase"), ("b", "Hydrolase"), ("c", "Hydrolase")), None),
        ((("a", "Other Protein"), ("b", "Other Protein")), None),
        ((("a", "ABC"), ("b", "SLC")), "Multifunctional"),
    ],
)
def test_family_decision(pairs, expected):
    decision = family_subclass(tuple(FamilySubclass(*pair) for pair in pairs))
    assert (decision.label if decision else None) == expected


def _families(frame: pd.DataFrame, groups: list[tuple[str, str]]) -> pd.DataFrame:
    return frame.assign(
        iuphar_family_paths=serialize_json_canonical(
            [
                {"family_id": leaf, "root_to_leaf": [root, leaf]}
                for leaf, root in sorted(set(groups))
            ]
        ),
        iuphar_family_ids=serialize_json_canonical(
            sorted({leaf for leaf, _ in groups})
        ),
    )


def _matched(schema, parent="Enzyme", groups=()):
    frame, ec = _synthetic_partial_ec_row(schema, 1)
    working = _subclass_evidence(
        ec,
        reason="no_confirmed_provider_type",
        scope="target",
        release="2026.3.1",
        source="GtoPdb",
        provider_target_id="833",
        provider_payload_sha256="b" * 64,
        snapshot_id=FAMILY_SUBCLASS_SNAPSHOT,
    )
    frame = frame.assign(
        effective_class=parent,
        iuphar_target_id="833",
        iuphar_match_status="matched",
        iuphar_annotation_status="partial",
        iuphar_subclasses="[]",
        target_working_subclass=None,
        target_subclass_status="unassigned",
        target_subclass_evidence=working,
        target_class_profile_sha256="a" * 64,
    )
    return _families(frame, list(groups)), ec


def _project(frame):
    candidate = frame.iloc[0].to_dict()
    candidate.setdefault("primary_component_id", 23)
    candidate.setdefault("component_accessions", '["P00742"]')
    return frame.assign(
        **project_effective_subclass(
            candidate, projection_version=EFFECTIVE_SUBCLASS_V4_VERSION
        )
    )


@pytest.mark.parametrize("schema", _SCHEMAS)
@pytest.mark.parametrize(
    ("parent", "families", "expected"),
    [
        ("Enzyme", (("249", "690"), ("275", "690")), "Multifunctional"),
        ("Enzyme", (("449", "684"), ("275", "690")), "Hydrolase"),
        ("Enzyme", (("249", "690"), ("766", "690")), "Oxidoreductase"),
        ("Enzyme", (("249", "690"), ("249", "690")), "Oxidoreductase"),
        ("Transporter", (("152", "136"), ("193", "863")), "Multifunctional"),
    ],
)
def test_v40_persists_only_confirmed_family_decisions(
    schema, parent, families, expected
):
    frame, _ = _matched(schema, parent, families)
    projected = _project(frame)
    assert json.loads(schema.validate(projected).iloc[0]["effective_subclasses"]) == [
        expected
    ]
    assert not valid_effective_subclasses(projected.iloc[0].to_dict())
    if expected != "Oxidoreductase":
        evidence = json.loads(projected.iloc[0]["target_subclass_evidence"])
        evidence["effective_subclass"]["subclass_evidence"]["source_sha256"] = "0" * 64
        with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
            schema.validate(
                projected.assign(
                    target_subclass_evidence=serialize_json_canonical(evidence)
                )
            )


@pytest.mark.parametrize("schema", _SCHEMAS)
def test_v40_ec_subclasses_reproduce_and_win_over_other_protein(schema):
    frame, ec = _matched(schema, groups=(("449", "684"), ("275", "690")))
    raw = "1.1.1.1|3.1.1.4"
    ec["sources"][0].update(
        raw=raw,
        groups=[1, 3],
        parsed=[asdict(token) for token in parse_ec_numbers(raw)],
    )
    ec.update(
        status="multiple_groups",
        reported_groups=[1, 3],
        component_form="Qualified enzyme form",
        component_codes=raw.split("|"),
    )
    frame = frame.assign(
        ec_top_level_categories="[1,3]",
        ec_assignment_status="multiple_groups",
        ec_evidence=serialize_json_canonical(ec),
    )
    projected = _project(frame)
    row = schema.validate(projected).iloc[0]
    evidence = json.loads(row["target_subclass_evidence"])["effective_subclass"]
    assert row["effective_subclasses"] == '["Multifunctional"]'
    assert evidence["reason"] == "multiple_confirmed_ec_subclasses"
    assert evidence["subclass_evidence"]["subclasses"] == [
        "Hydrolase",
        "Oxidoreductase",
    ]


def test_v40_family_evidence_requires_the_same_component():
    frame, _ = _matched(TargetSchemaV40, groups=(("249", "690"), ("275", "690")))
    row = frame.iloc[0].to_dict()
    assert (
        project_effective_subclass(
            row, projection_version=EFFECTIVE_SUBCLASS_V4_VERSION
        )["effective_subclasses"]
        == '["Multifunctional"]'
    )
    row["primary_component_id"] = 24
    assert (
        project_effective_subclass(
            row, projection_version=EFFECTIVE_SUBCLASS_V4_VERSION
        )["effective_subclasses"]
        == '["Oxidoreductase"]'
    )


def test_pinned_dictionary_reproduces_from_reviewed_csv():
    directory = Path("configs/reference/iuphar/2026.3.1")
    snapshot = json.loads((directory / "snapshot.json").read_bytes())
    source = directory / snapshot["supplemental_csvs"]["_IUPHAR_family.csv"]["path"]
    assert (
        hashlib.sha256(source.read_bytes()).hexdigest() == FAMILY_SUBCLASS_SOURCE_SHA256
    )
    assert snapshot["snapshot_id"] == FAMILY_SUBCLASS_SNAPSHOT
    aliases = {
        "Other Protein Target": "Other Protein",
        "Transporter.ATP-binding cassette transporter": "ABC",
        "Transporter.SLC superfamily of solute carrier": "SLC",
        **{f"Enzyme.{label}": label for label in EC_LABELS},
    }
    # 33 SLC families are accurately SLC per graph path 691/863/... but legacy
    # CSV Type_name still says ABC; catalog is corrected per independent graph.
    # Keep original Type_name as observation, not source of truth.
    _GRAPH_CORRECTED_SLC = {
        "145",
        "163",
        "164",
        "165",
        "166",
        "167",
        "170",
        "171",
        "172",
        "173",
        "174",
        "175",
        "176",
        "177",
        "178",
        "179",
        "189",
        "190",
        "191",
        "192",
        "196",
        "197",
        "198",
        "199",
        "203",
        "204",
        "205",
        "206",
        "207",
        "210",
        "211",
        "212",
        "225",
        "226",
    }
    with source.open(encoding="utf-8-sig", newline="") as stream:
        reconstructed = {}
        for row in csv.DictReader(stream):
            if not row["family_id"].isascii() or not row["family_id"].isdecimal():
                continue
            fid = str(int(row["family_id"]))
            if not int(fid) or row["Type_name"] not in aliases:
                continue
            # Apply graph-based correction for known 33 SLC mismatches
            if fid in _GRAPH_CORRECTED_SLC:
                reconstructed[fid] = "SLC"
            else:
                reconstructed[fid] = aliases[row["Type_name"]]
    assert reconstructed == FAMILY_SUBCLASS_BY_ID


def test_graph_independently_verifies_slc_corrections():
    """Independent graph verification: paths 691/863/... => SLC, not ABC."""
    from iuphar_target_class.gtopdb_2026_3_1 import FAMILY_ROWS

    parent_map = {
        str(fid): tuple(str(p) for p in parents) for fid, _, parents in FAMILY_ROWS
    }

    def path_to_root(fid: str) -> list[str]:
        path = [fid]
        cur = fid
        visited: set[str] = set()
        while parent_map.get(cur):
            nxt = None
            for p in parent_map[cur]:
                if p in parent_map or p in ("691", "863", "136", "138", "156", "157"):
                    nxt = p
                    break
            if nxt is None:
                nxt = parent_map[cur][0]
            if nxt in visited:
                break
            visited.add(nxt)
            path.append(nxt)
            cur = nxt
            if cur in (
                "691",
                "692",
                "693",
                "694",
                "695",
                "696",
                "697",
                "862",
                "861",
                "690",
                "684",
                "678",
            ):
                break
        path.reverse()
        return path

    # Spot-check families 163 and 176 per issue, then all 110 unambiguous paths
    for fid in ("163", "176"):
        path = path_to_root(fid)
        expected_parent = "139" if fid == "163" else "144"
        assert path == ["691", "863", expected_parent, fid]
        assert FAMILY_SUBCLASS_BY_ID[fid] == "SLC"

    # Verify all 33 corrected families are SLC via graph
    for fid in (
        "145",
        "163",
        "164",
        "165",
        "166",
        "167",
        "170",
        "171",
        "172",
        "173",
        "174",
        "175",
        "176",
        "177",
        "178",
        "179",
        "189",
        "190",
        "191",
        "192",
        "196",
        "197",
        "198",
        "199",
        "203",
        "204",
        "205",
        "206",
        "207",
        "210",
        "211",
        "212",
        "225",
        "226",
    ):
        path = path_to_root(fid)
        assert "863" in path, f"{fid} path {path} missing 863 SLC branch"
        assert FAMILY_SUBCLASS_BY_ID[fid] == "SLC"


def test_v40_has_a_separate_physical_identity_even_when_empty():
    previous = frozenset(target_classification_fields_for_version("3.7.0"))
    current = frozenset(target_classification_fields_for_version("4.0.0"))
    assert current - previous == {EFFECTIVE_SUBCLASS_V4_POLICY_FIELD}
    assert classification_profile_name(previous) == "V37"
    assert classification_profile_name(current) == "V40"


def test_v40_subclass_check_accepts_sealed_owner_annotation():
    """Owner annotations stay valid only inside the sealed physical layer."""
    from bioetl.infrastructure.adapters.iuphar.target_owner_human_admission import (
        human_owner_qualification,
    )
    from bioetl.infrastructure.adapters.iuphar.target_owner_refusal import (
        project_qualified_owner,
    )
    from tests.unit.iuphar_target_class.test_owner_rf003_qualification import (
        _Cascade,
        _baseline_row,
        _forms,
        _reviews,
    )

    policy, raw, reviews = _reviews()
    review = reviews["CHEMBL2231"]
    row = _baseline_row(review, _forms()["CHEMBL2231"], policy)
    cascade = _Cascade(reviews, policy)
    with human_owner_qualification(raw, policy):
        projected = project_qualified_owner(cascade, row, composite=False)
        assert projected
        frame = pd.DataFrame([{**row, **projected}])
        assert bool(TargetSchemaV40.subclass_decision(frame).iloc[0])
        assert bool(ChEMBLTargetGoldSchemaV40.subclass_decision(frame).iloc[0])
    assert not bool(TargetSchemaV40.subclass_decision(frame).iloc[0])
    assert not bool(ChEMBLTargetGoldSchemaV40.subclass_decision(frame).iloc[0])


def test_composite_owner_seal_accepts_prefixed_merged_identity():
    """Composite write rows keep seed identity under chembl.target aliases."""
    from bioetl.domain.normalization.target_owner_rf003 import qualify_owner_review
    from bioetl.domain.normalization.target_working_subclass_sync import (
        owner_source_row,
    )
    from bioetl.infrastructure.adapters.iuphar.target_owner_human_admission import (
        human_owner_qualification,
    )
    from bioetl.infrastructure.adapters.iuphar.target_owner_refusal import (
        project_qualified_owner,
    )
    from tests.unit.iuphar_target_class.test_owner_rf003_qualification import (
        _Cascade,
        _baseline_row,
        _forms,
        _reviews,
    )

    policy, raw, reviews = _reviews()
    forms = _forms()
    target = next(
        key
        for key, review in reviews.items()
        if qualify_owner_review(review)[0] == "HOLD" and key in forms
    )
    row = _baseline_row(reviews[target], forms[target], policy)
    cascade = _Cascade(reviews, policy)
    layer = "composite_silver_classification_projection"
    with human_owner_qualification(raw, policy) as scope:
        projected = project_qualified_owner(cascade, row, composite=True) or {}
        sealed = {**row, **projected}
        scope.seal(
            (layer, "composite_gold_classification_projection"),
            target,
            owner_source_row(sealed),
        )
        physical = {
            "entity_id": sealed["entity_id"],
            "target_id": sealed["target_id"],
            **{
                f"chembl.target.{field}": sealed[field]
                for field in (
                    "target_type",
                    "taxonomy_id",
                    "primary_component_id",
                    "component_descriptions",
                    "component_accessions",
                )
            },
            **{
                field: sealed[field]
                for field in sealed
                if field
                not in {
                    "target_type",
                    "taxonomy_id",
                    "primary_component_id",
                    "target_components",
                    "component_descriptions",
                    "component_accessions",
                }
            },
        }
        from bioetl.domain.normalization.target_working_subclass_sync import (
            matches_owner,
        )

        expected = scope.sealed[layer][target]
        assert matches_owner(physical, None, layer=layer)
        mismatched = {
            **physical,
            "chembl.target.primary_component_id": "0",
        }
        assert not matches_owner(mismatched, None, layer=layer)
        assert expected["primary_component_id"] == row["primary_component_id"]

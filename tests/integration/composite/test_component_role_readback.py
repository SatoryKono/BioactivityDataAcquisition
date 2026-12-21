"""Synthetic controls for independently reviewed components and complexes."""

from __future__ import annotations

import json
from dataclasses import replace

import polars as pl
import pytest
from deltalake import DeltaTable

from bioetl.application.composite.helpers.target_classification_features import (
    project_gold_classification_frame,
)
from bioetl.application.pipelines.chembl.target_protein_classification_summary import (
    summarize_target_protein_classification_dependency,
)
from bioetl.domain.mapping.protein_class_target_type import (
    ProteinClassTargetTypeMappingData,
    ProteinClassTopLevelMappingEntry,
)
from bioetl.infrastructure.config._composite_gold_schema_registry import (
    resolve_composite_target_gold_schema,
)
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage.gold_writer import GoldWriter
from iuphar_target_class.component_role_profile import (
    ComponentRoleProfile,
    Decision,
    RoleReview,
    _component_forms,
)
from iuphar_target_class.component_role_readback import (
    Assertion,
    ComplexReview,
    Member,
    role_links,
    restore_links,
    IDENTITY,
)
from tests.integration.composite.test_component_role_history import _silver, PARTIAL
from tests.integration.composite.test_target_candidate_post_join import _candidate
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile

pytestmark = [pytest.mark.integration, pytest.mark.no_api]
TARGET = "CHEMBL9876543"
VERSION = "control-v1"


def _control(forms, roles):
    chains = [
        {
            "component_id": i,
            "accession": "P00001",
            "component_description": f"chain-{i}",
            "component_form": form,
        }
        for i, form in enumerate(forms, 1)
    ]
    row = {
        "target_id": TARGET,
        "taxonomy_id": 9606,
        "target_type": "PROTEIN COMPLEX" if len(chains) > 1 else "SINGLE PROTEIN",
        "target_components": json.dumps(chains),
        "component_accessions": json.dumps(["P00001"] * len(chains)),
        "target_class_profile_sha256": "control",
        "entity_id": "chembl:" + TARGET,
        "effective_class": None,
        "effective_subclasses": None,
        "target_subgroup": None,
    }
    if len(chains) > 1:
        row["complex_id"] = "assembly-A"
    members = tuple(Member(c, f) for c, f in _component_forms(chains).items())
    reviews = tuple(
        RoleReview(
            TARGET,
            "9606",
            m.component,
            m.form,
            VERSION,
            "review-" + m.component.component_id,
            claims,
        )
        for m, claims in zip(members, roles, strict=True)
    )
    decision = Decision(
        "9606",
        tuple(m.component for m in members),
        "gold",
        "control",
        "ACCEPT_ROLE",
        reviews,
    )
    profile = ComponentRoleProfile(VERSION, "control", {TARGET: decision})
    assembly = ComplexReview(
        TARGET,
        "9606",
        VERSION,
        "assembly-A",
        frozenset(members),
        "review-C",
        (("binding", "complex-only"),),
    )
    return row, profile, assembly


def _pair(second="fragment"):
    return _control(
        ["isoform-A", second],
        [
            (("catalytic", "E1"), ("regulatory", "E2"), ("catalytic", "E1")),
            (("auxiliary", "E3"),),
        ],
    )


async def check_four_links(tmp_path, second):
    row, profile, assembly = _pair(second)
    raw = {
        k: row[k]
        for k in (
            "target_id",
            "taxonomy_id",
            "target_type",
            "target_components",
            "component_accessions",
        )
    }
    stage, frame = _candidate(load_review_profile(), [raw])
    frame = stage.refresh_content_hash(stage.seal_decision(frame)).with_columns(
        *(
            pl.lit(value).alias(k)
            for k, value in {**PARTIAL, "taxonomy_id": 9606}.items()
        )
    )
    schema = resolve_composite_target_gold_schema("1.7.0").to_schema()
    projected = project_gold_classification_frame(frame, schema).to_dicts()[0]
    row.update({k: projected[k] for k in (*IDENTITY, "content_hash")})
    profile = replace(profile, base_profile_sha256=row["target_class_profile_sha256"])
    first, last = sorted(assembly.members, key=lambda m: m.component.component_id)
    expected = {
        Assertion(TARGET, "9606", VERSION, first, "catalytic"): {("review-1", "E1")},
        Assertion(TARGET, "9606", VERSION, first, "regulatory"): {("review-1", "E2")},
        Assertion(TARGET, "9606", VERSION, last, "auxiliary"): {("review-2", "E3")},
        Assertion(TARGET, "9606", VERSION, "assembly-A", "binding"): {
            ("review-C", "complex-only")
        },
    }
    assert role_links(profile, row, assembly) == expected
    mapping = ProteinClassTargetTypeMappingData(
        mapping_version="control",
        entries=(ProteinClassTopLevelMappingEntry("Enzyme", "enzyme", True),),
    )
    hierarchy = pl.DataFrame(
        [
            {
                "target_id": TARGET,
                "component_id": i,
                "leaf_id": 7,
                "l1_name": "Enzyme",
                "l1_id": 7,
            }
            for i in (2, 1)
        ]
    )
    summary = summarize_target_protein_classification_dependency(hierarchy, mapping)
    assert len(json.loads(summary["protein_classifications"][0])) == 1
    assert summary.equals(
        summarize_target_protein_classification_dependency(hierarchy.reverse(), mapping)
    )
    merged = {
        **row,
        **summary.row(0, named=True),
        "target_components": json.dumps(json.loads(row["target_components"])[::-1]),
    }
    assert role_links(profile, merged, assembly) == expected
    joined = (await _silver(tmp_path, [merged]))[TARGET]
    writer = GoldWriter(base_path=tmp_path / "gold", logger=NoOpLogger())
    await writer.write_gold_merged("composite/target", [projected], schema=schema)
    (gold,) = (
        DeltaTable(tmp_path / "gold/composite/target")
        .to_pyarrow_dataset()
        .to_table()
        .to_pylist()
    )
    assert restore_links(profile, row, joined, gold, assembly) == expected
    decision = profile.decisions[TARGET]
    one, two = decision.reviews
    extra = replace(one, roles=(*one.roles, ("catalytic", "E4")))
    amended = replace(
        profile, decisions={TARGET: replace(decision, reviews=(extra, two))}
    )
    expected[Assertion(TARGET, "9606", VERSION, first, "catalytic")].add(
        ("review-1", "E4")
    )
    assert restore_links(amended, row, joined, gold, assembly) == expected


@pytest.mark.parametrize(
    ("case", "roles"),
    [
        ("SEC61A/B/G", ["pore_forming", "auxiliary", "scaffold"]),
        ("kinase", ["catalytic", "regulatory"]),
        ("channel", ["pore_forming", "auxiliary"]),
        ("single", ["unknown"]),
        ("adaptor", ["adaptor", "binding"]),
    ],
)
def test_role_boundaries(case, roles):
    row, profile, _ = _control(
        ["chain"] * len(roles), [((name, case),) for name in roles]
    )
    before = dict(row)
    expected = role_links(profile, row)
    assert [(key.subject.component.component_id, key.role) for key in expected] == [
        (str(i), role) for i, role in enumerate(roles, 1)
    ]
    assert row == before
    assert (
        role_links(
            profile,
            {**row, "target_components": json.loads(row["target_components"])[::-1]},
        )
        == expected
    )


@pytest.mark.parametrize(
    "change",
    [
        "lost",
        "foreign",
        "wrong-form",
        "ambiguous",
        "taxon",
        "role",
        "version",
        "complex",
        "unknown",
        "empty",
        "profile",
    ],
)
def test_incomplete_or_foreign_subject_is_rejected(change):
    row, profile, assembly = _pair()
    chains = json.loads(row["target_components"])
    if change == "lost":
        chains.pop()
    elif change == "foreign":
        chains[1]["component_id"] = 99
    elif change == "wrong-form":
        chains[1]["component_form"] = "processed chain"
    elif change == "ambiguous":
        chains[1]["component_form"] = None
    elif change == "taxon":
        row["taxonomy_id"] = 10090
    elif change == "version":
        assembly = replace(assembly, version="old")
    elif change == "complex":
        row.pop("complex_id")
    elif change == "unknown":
        assembly = replace(assembly, roles=(("unknown", "uncertain"), ("binding", "E")))
    elif change == "empty":
        assembly = replace(assembly, roles=(("unknown", ""),))
    elif change == "role":
        assembly = replace(assembly, roles=(("enzyme", "inferred"),))
    else:
        row["target_class_profile_sha256"] = "stale"
    with pytest.raises(
        ValueError,
        match=r"subject mismatch|inapplicable|incompatible|missing role|foreign profile",
    ):
        role_links(profile, {**row, "target_components": chains}, assembly)


@pytest.mark.parametrize(
    "field",
    [
        "entity_id",
        "taxonomy_id",
        "target_subgroup",
        "target_id",
        "component_role_ref",
        "target_class_profile_sha256",
    ],
)
def test_mismatched_gold_cannot_borrow_a_role(field):
    row, profile, assembly = _pair()
    silver = {"chembl.target." + k: v for k, v in row.items()}
    with pytest.raises(ValueError):
        restore_links(profile, row, silver, {**row, field: "foreign"}, assembly)
    silver.pop("chembl.target.target_components")
    with pytest.raises(ValueError, match="missing component list"):
        restore_links(profile, row, silver, row, assembly)

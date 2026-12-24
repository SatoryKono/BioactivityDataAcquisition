"""#15155: ChEMBL protein_class mapping, cascade order, and 1694-ID registry."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

import polars as pl
import pytest
import yaml

from bioetl.application.composite.helpers.candidate_cascade_features import (
    materialize_protein_class_projection,
)
from bioetl.application.composite.helpers.target_classification_values import (
    hierarchy_levels,
)
from bioetl.domain.normalization.target_cascade_contract import (
    CASCADE_EVIDENCE_FIELD,
    CASCADE_PARENTS,
    PROTEIN_CLASS_SHA256,
)
from bioetl.domain.normalization.target_cascade_validation import (
    valid_cascade_projection,
)
from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
    EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.infrastructure.adapters.iuphar.candidate_cascade import (
    CandidateCascade,
    load_candidate_cascade,
)
from iuphar_target_class.candidate_protein_class import (
    PROTEIN_CLASS_L1_L5_SHA256,
    ProteinClassCatalog,
    load_l1_l5_mapping_table,
)
from iuphar_target_class.cascade_catalog import Hit
from iuphar_target_class.cascade_fallback import Resolver
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile

pytestmark = pytest.mark.unit

_CATALOG = Path("configs/reference/iuphar/candidate-v4/chembl-protein-class-v1.json")
_MAPPING = Path(
    "configs/reference/iuphar/candidate-v4/chembl-protein-class-l1-l5-v1.json"
)
_COMPOSITE = Path("configs/composites/target.yaml")
_STEP7 = Path("reports/evidence/15051/assignments.csv")
_AUDIT = Path("reports/evidence/15155/step7-1694.csv")
_LEDGER = Path("reports/evidence/15158/qualification-ledger.jsonl")
_POST = Path("reports/evidence/15155/step7-1694-post-15158.csv")
_COHORT_140 = Path("reports/evidence/15154/cohort-140.csv")
_GUARDED = Path("reports/evidence/15153/step7-standalone-guarded.csv")


@pytest.fixture(scope="module")
def candidate() -> CandidateCascade:
    return load_candidate_cascade(
        Path("configs/reference/iuphar"), load_review_profile()
    )


@pytest.fixture(scope="module")
def catalog_doc() -> dict[str, object]:
    raw = _CATALOG.read_bytes()
    assert (
        hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest() == PROTEIN_CLASS_SHA256
    )
    return json.loads(raw)


def _input(candidate: CandidateCascade, **extra: object) -> dict[str, object]:
    profile = candidate.resolver.policy.profile_sha256
    prior = {
        "source": None,
        "release": "2026.3.1",
        "provider_target_id": None,
        "entity": "SINGLE PROTEIN",
        "scope": "target",
        "target_id": "CHEMBL99999",
        "component_id": "1005",
        "taxon": "9031",
        "accession": "Q8AWE3",
        "snapshot_id": "fixture",
        "profile_sha256": profile,
        "rule_version": "fixture",
        "reason": "source_unavailable",
    }
    row = {
        "target_id": "CHEMBL99999",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9031,
        "primary_component_id": 1005,
        "component_accessions": ["Q8AWE3"],
        "target_class_profile_sha256": profile,
        "effective_class": "Enzyme",
        "target_working_subclass": None,
        "target_subclass_status": "unassigned",
        "target_subgroup": None,
        "effective_subclasses": "[]",
        "decision_status": "unresolved",
        "iuphar_class": None,
        "iuphar_target_id": None,
        "effective_subclass_projection_version": EFFECTIVE_SUBCLASS_V4_VERSION,
        EFFECTIVE_SUBCLASS_V4_POLICY_FIELD: EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
        "target_subclass_evidence": json.dumps(prior),
    }
    row.update(extra)
    return row


def _lineage(
    nodes: dict[str, dict[str, object]], leaf_id: int
) -> list[dict[str, object]]:
    chain: list[dict[str, object]] = []
    key: object = leaf_id
    while key not in (None, 0, "0"):
        node = nodes[str(key)]
        chain.append(node)
        key = node["parent_id"]
    chain.reverse()
    return chain


def _relation(nodes: dict[str, dict[str, object]], leaf_id: int) -> dict[str, object]:
    chain = _lineage(nodes, leaf_id)
    record: dict[str, object] = {
        "classification_status": "resolved",
        "component_id": 1005,
        "leaf_id": leaf_id,
    }
    for node in chain:
        level = int(str(node["level"]))
        record[f"l{level}_id"] = int(str(node["id"]))
        record[f"l{level}_name"] = node["name"]
    return {
        "release": "ChEMBL_37",
        "target_id": "CHEMBL99999",
        "source_hash": "a" * 64,
        "classifications": [record],
    }


def _regulatory() -> dict[str, object]:
    return {
        "release": "ChEMBL_37",
        "target_id": "CHEMBL99999",
        "source_hash": "a" * 64,
        "classifications": [
            {
                "classification_status": "resolved",
                "component_id": 1005,
                "leaf_id": 154,
                "l1_id": 1,
                "l1_name": "Enzyme",
                "l2_id": 1030,
                "l2_name": "Phosphatase",
                "l3_id": 1103,
                "l3_name": "Protein Phosphatase",
                "l4_id": 154,
                "l4_name": "Protein phosphatase regulatory subunit",
            }
        ],
    }


def _detail(projection: dict[str, str | None]) -> dict[str, object]:
    evidence = json.loads(str(projection["target_subclass_evidence"]))
    detail = evidence[CASCADE_EVIDENCE_FIELD]
    assert isinstance(detail, dict)
    return detail


def test_composite_projects_l1_l5_before_uniprot_joins() -> None:
    text = _COMPOSITE.read_text(encoding="utf8")
    pipelines = [
        line.split(":", 1)[1].strip()
        for line in text.splitlines()
        if line.startswith("  - pipeline: ")
    ]
    assert pipelines[:3] == [
        "chembl_target_component",
        "chembl_protein_class",
        "chembl_target_protein_classification",
    ]
    assert "levels: [1, 2, 3, 4, 5]" in text
    protein_class = text.index("pipeline: chembl_protein_class")
    classification = text.index("pipeline: chembl_target_protein_classification")
    uniprot = text.index("pipeline: uniprot_idmapping")
    projection = text.index("target_protein_classification_projection:")
    assert protein_class < classification < uniprot
    assert projection > classification


def test_mapping_table_labels_are_valid_effective_subclasses(
    candidate: CandidateCascade, catalog_doc: dict[str, object]
) -> None:
    catalog = ProteinClassCatalog.load(_CATALOG.read_bytes())
    nodes = catalog_doc["nodes"]
    assert isinstance(nodes, dict)
    mapped = {
        int(node["id"]): tuple(node["assignment"])
        for node in nodes.values()
        if node.get("assignment")
    }
    assert len(nodes) == 905
    assert len(mapped) == 733
    seen: dict[tuple[str, str], int] = {}
    for leaf_id, assignment in mapped.items():
        parent, label = assignment
        assert CASCADE_PARENTS[label] == parent
        seen.setdefault((parent, label), leaf_id)
    assert len(seen) == 18
    for (parent, label), leaf_id in sorted(seen.items()):
        row = _input(
            candidate,
            effective_class=parent,
            candidate_protein_classifications=_relation(nodes, leaf_id),
        )
        projected = {**row, **candidate.project(row, composite=True)}
        assert projected["target_working_subclass"] == label
        evidence = json.loads(str(projected["target_subclass_evidence"]))
        assert valid_cascade_projection(projected, evidence)
        assert valid_effective_subclasses(projected, projection_version="1.2.0")
        detail = evidence[CASCADE_EVIDENCE_FIELD]
        assert detail["protein_class_id"]
        assert detail["protein_class_level"] in {1, 2, 3, 4, 5}
        hit = catalog.resolve(
            row,
            {
                "target_id": "CHEMBL99999",
                "component_id": "1005",
                "taxon": "9031",
                "accession": "Q8AWE3",
            },
        )
        assert hit is not None and hit.label == label


def test_l1_l5_mapping_table_matches_catalog_and_vocabulary() -> None:
    catalog = ProteinClassCatalog.load(_CATALOG.read_bytes())
    raw = _MAPPING.read_bytes()
    assert (
        hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()
        == PROTEIN_CLASS_L1_L5_SHA256
    )
    table = load_l1_l5_mapping_table(raw)
    assert table["rows"] == catalog.mapping_rows()
    mapped = [
        row for row in table["rows"] if row["target_working_subclass"] is not None
    ]
    assert len(table["rows"]) == 905 and len(mapped) == 733
    pairs = {(row["effective_class"], row["target_working_subclass"]) for row in mapped}
    assert pairs and all(
        CASCADE_PARENTS.get(label) == parent for parent, label in pairs
    )
    merge = yaml.safe_load(_COMPOSITE.read_text(encoding="utf8"))["composite"]["merge"]
    assert merge["target_protein_classification_projection"]["levels"] == [
        1,
        2,
        3,
        4,
        5,
    ]


def _text_relation(record: dict[str, object]) -> dict[str, object]:
    converted: dict[str, object] = {}
    for key, value in record.items():
        if value is None:
            converted[key] = None
        elif key.endswith("_id") or key in {"component_id", "leaf_id"}:
            converted[key] = str(value)
        else:
            converted[key] = value
    converted["classification_status"] = "resolved"
    return converted


def test_silver_text_ids_and_l6_leaves_resolve(candidate: CandidateCascade) -> None:
    catalog = ProteinClassCatalog.load(_CATALOG.read_bytes())
    scope = {
        "target_id": "CHEMBL99999",
        "component_id": "1005",
        "taxon": "9031",
        "accession": "Q8AWE3",
    }
    regulatory = _regulatory()
    classifications = regulatory["classifications"]
    assert isinstance(classifications, list)
    first = classifications[0]
    assert isinstance(first, dict)
    text_row = _input(
        candidate,
        candidate_protein_classifications={
            **regulatory,
            "classifications": [_text_relation(first)],
        },
    )
    text_hit = catalog.resolve(text_row, scope)
    assert text_hit is not None
    assert text_hit.label == "Regulatory enzyme subunit"
    projected = candidate.project(text_row, composite=True)
    assert projected["target_working_subclass"] == "Regulatory enzyme subunit"
    detail = _detail(projected)
    assert detail["protein_class_id"] == 154
    assert detail["protein_class_level"] == 4

    node = catalog.nodes["219"]
    assert node["level"] == 6
    levels = catalog.projected_levels(node)
    l6_record: dict[str, object] = {
        "classification_status": "resolved",
        "component_id": "1005",
        "leaf_id": "219",
        **{
            key: None if value is None else str(value) if key.endswith("_id") else value
            for key, value in levels.items()
        },
    }
    l6_row = _input(
        candidate,
        candidate_protein_classifications={
            "release": "ChEMBL_37",
            "target_id": "CHEMBL99999",
            "source_hash": "a" * 64,
            "classifications": [l6_record],
        },
    )
    l6_hit = catalog.resolve(l6_row, scope)
    assert l6_hit is not None and l6_hit.label == "Kinase"
    l6_projected = candidate.project(l6_row, composite=True)
    assert l6_projected["target_working_subclass"] == "Kinase"
    l6_detail = _detail(l6_projected)
    assert l6_detail["protein_class_level"] in {1, 2, 3, 4, 5}


def test_projection_aliases_are_available_before_classification() -> None:
    frame = pl.DataFrame(
        {
            "target_id": ["CHEMBL1"],
            "chembl.target_protein_classification.target_protein_class_id_l1": ["1"],
            "chembl.target_protein_classification.target_protein_class_name_L1": [
                "Enzyme"
            ],
            "chembl.target_protein_classification.protein_classifications": ["[]"],
        }
    )
    projected = materialize_protein_class_projection(frame)
    assert projected["target_protein_class_id_L1"].to_list() == ["1"]
    assert projected["target_protein_class_name_L1"].to_list() == ["Enzyme"]
    assert projected["protein_classifications"].to_list() == ["[]"]
    alias_only = {
        "target_id": "CHEMBL1",
        "target_protein_class_id_L1": "1",
        "target_protein_class_name_L1": "Enzyme",
    }
    levels, columns = hierarchy_levels(alias_only)
    assert levels[0]["name"] == "Enzyme"
    assert "target_protein_class_name_L1" in columns


def test_protein_class_runs_after_ec_and_before_go(candidate: CandidateCascade) -> None:
    relation = _regulatory()
    with_ec = _input(
        candidate,
        target_ec_numbers="3.1.3.16",
        candidate_protein_classifications=relation,
    )
    after_ec = candidate.project(with_ec, composite=True)
    assert after_ec["target_working_subclass"] == "Hydrolase"
    assert _detail(after_ec)["step"] == 2

    with_go = _input(
        candidate,
        target_xref_go_function="GO:0016791",
        candidate_protein_classifications=relation,
    )
    after_go = candidate.project(with_go, composite=True)
    assert after_go["target_working_subclass"] == "Regulatory enzyme subunit"
    detail = _detail(after_go)
    assert detail["step"] == 0
    assert detail["protein_class_id"] == 154
    assert detail["protein_class_level"] == 4

    standalone = candidate.project(
        _input(
            candidate,
            target_ec_numbers="3.1.3.16",
            candidate_protein_classifications=relation,
        ),
        composite=False,
    )
    assert standalone["target_working_subclass"] == "Hydrolase"
    assert _detail(standalone)["step"] == 2


def _remaining_mode_rows(
    remaining: list[dict[str, str]],
) -> tuple[list[dict[str, object]], dict[str, Hit]]:
    rows = [
        {
            "target_id": row["target_id"],
            "primary_component_id": 1,
            "taxonomy_id": 9606,
            "target_type": "SINGLE PROTEIN",
            "component_accessions": ["fixture"],
            "effective_class": row["parent"],
            "target_subclass_status": "unassigned",
            "target_working_subclass": None,
        }
        for row in remaining
    ]
    expected = {
        row["target_id"]: Hit(row["old_mode"], 7, "frozen_parent_mode")
        for row in remaining
    }
    return rows, expected


def _assert_batch_invariant(
    resolver: Resolver,
    rows: list[dict[str, object]],
    expected: dict[str, Hit],
) -> None:
    for batch_size in (1, 100, 1000, len(rows)):
        for ordered in (rows, rows[::-1]):
            actual: dict[str, Hit | None] = {}
            for offset in range(0, len(ordered), batch_size):
                actual.update(
                    {
                        str(row["target_id"]): resolver.resolve(row, composite=True)
                        for row in ordered[offset : offset + batch_size]
                    }
                )
            assert actual == expected


def test_historical_step7_registry_and_post_15158_remainder(
    candidate: CandidateCascade,
) -> None:
    with _STEP7.open(encoding="utf8") as stream:
        historical = [row for row in csv.DictReader(stream) if row["step"] == "7"]
    audit = list(csv.DictReader(_AUDIT.open(encoding="utf8")))
    ledger = {
        json.loads(line)["target_id"]: json.loads(line)
        for line in _LEDGER.read_text(encoding="utf8").splitlines()
        if line.strip()
    }
    post = list(csv.DictReader(_POST.open(encoding="utf8")))
    cohort = {
        row["target_id"]: row
        for row in csv.DictReader(_COHORT_140.open(encoding="utf8"))
    }
    guarded = list(csv.DictReader(_GUARDED.open(encoding="utf8")))
    ids = [row["target_id"] for row in historical]
    assert len(historical) == len(audit) == len(post) == len(guarded) == 1694
    assert (
        ids
        == [row["target_id"] for row in audit]
        == [row["target_id"] for row in post]
        == [row["target_id"] for row in guarded]
    )
    assert hashlib.sha256(_POST.read_bytes()).hexdigest() == (
        "d733bcaadaa5a11421ab08f73152c22f9a28c05db4e9b8f753118c7f6e43e22f"
    )
    assert all(CASCADE_PARENTS[row["subclass"]] == row["parent"] for row in historical)
    overlap = [key for key in ids if key in ledger]
    assert len(overlap) == 97
    verdicts = Counter(ledger[key]["verdict"] for key in overlap)
    assert verdicts == Counter({"APPLY": 95, "REJECT": 2})
    shared_15154 = [key for key in ids if key in cohort]
    assert len(shared_15154) == 50
    assert Counter(cohort[key]["route"] for key in shared_15154) == Counter(
        {"remainder_15156": 42, "owner_15158": 8}
    )
    assert all(not cohort[key]["candidate_working"] for key in shared_15154)
    assert all(
        ledger[key]["verdict"] == "APPLY" for key in shared_15154 if key in ledger
    )
    assert Counter(row["candidate_step"] for row in guarded) == Counter(
        {"7": 1582, "": 97, "3": 15}
    )
    remaining = [
        row for row in post if row["post_15158_status"] == "REMAINS_FOR_CASCADE"
    ]
    held = [row for row in post if row["post_15158_status"] == "OWNER_REJECT"]
    applied = [row for row in post if row["post_15158_status"] == "OWNER_APPLY"]
    mapped = [row for row in post if row["post_15158_status"] == "MAPPED_CANDIDATE"]
    assert len(applied) == 95
    assert len(held) == 2
    assert len(mapped) == 3
    assert len(remaining) == 1594
    assert 1694 - 95 - 2 - 3 == 1594
    rows, expected = _remaining_mode_rows(remaining)
    _assert_batch_invariant(candidate.resolver, rows, expected)
    assert all(CASCADE_PARENTS[row["old_mode"]] == row["parent"] for row in remaining)

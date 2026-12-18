"""RF-117 (#14636): contract-pair command matrix, field gaps, and rollback gates."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd
import polars as pl
import pytest
import yaml

from bioetl.application.composite.helpers.target_classification_features import (
    project_gold_classification_frame,
)
from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_DETAIL_FIELDS,
)
from bioetl.domain.contracts.gold.composite_target_v160 import (
    CompositeTargetGoldSchemaV160,
)
from bioetl.domain.contracts.gold.composite_target_v170 import (
    CompositeTargetGoldSchemaV170,
)
from bioetl.domain.contracts.gold.composite_target_v200 import (
    CompositeTargetGoldSchemaV200,
)
from bioetl.domain.normalization import target_effective_subclass_v4 as v4
from bioetl.domain.normalization.target_composite_gold_validation import (
    valid_projected_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import _family_scope
from bioetl.domain.schemas.chembl.target import TargetSchemaV37, TargetSchemaV40
from bioetl.infrastructure.config.composite_config_api import load_composite_config
from bioetl.infrastructure.storage.target_v37_fresh_root_types import (
    COMPOSITE_GOLD_CONTRACT,
    STANDALONE_CONTRACT,
)
from scripts.ops import target_classification_migration as runner

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[4]
_EVIDENCE = _ROOT / "reports" / "evidence" / "target-gold-v13"
_REPORT = json.loads((_EVIDENCE / "rf117-contract-compatibility.json").read_bytes())
_RF004C = json.loads((_EVIDENCE / "rf004c-regression.json").read_bytes())

_MISSING_DETAIL = (
    "classification_evidence_refs",
    "conflict_codes",
    "iuphar_source_completeness",
    "iuphar_type_raw",
    "local_rule_ids",
    "local_status",
    "local_subclasses",
)
_FORM_COMPONENT = (
    "component_accessions",
    "component_descriptions",
    "component_ids",
    "component_relationships",
    "component_types",
    "primary_component_id",
    "target_components",
)
_L2C_IDS = (
    "CHEMBL1250349",
    "CHEMBL2311237",
    "CHEMBL4105913",
    "CHEMBL4630804",
    "CHEMBL4680035",
    "CHEMBL5045",
)
_CHANNEL_IDS = (
    "CHEMBL1250412",
    "CHEMBL1628470",
    "CHEMBL3714706",
    "CHEMBL3721309",
)
_COMPOSITE_SCHEMAS = (
    ("1.6.0", CompositeTargetGoldSchemaV160),
    ("1.7.0", CompositeTargetGoldSchemaV170),
    ("2.0.0", CompositeTargetGoldSchemaV200),
)


def _columns(schema: object) -> frozenset[str]:
    return frozenset(schema.to_schema().columns)


def test_rf117_report_locks_blocked_decision_for_l2d() -> None:
    assert _REPORT["issue"] == 14636
    assert _REPORT["rf"] == "RF-117"
    assert _REPORT["decision"] == "BLOCKED"
    assert _REPORT["l2d_issue"] == 14624
    assert _REPORT["selected_pair"] == {
        "target_physical": "3.7.0",
        "composite_gold": "1.7.0",
    }
    assert _REPORT["migration_required"] is False
    assert _REPORT["production_admission"] is False
    assert tuple(_REPORT["missing_accepted_detail_fields"]) == _MISSING_DETAIL
    assert tuple(_REPORT["missing_form_component_fields"]) == _FORM_COMPONENT
    assert tuple(_REPORT["l2c_probe_ids"]) == _L2C_IDS
    assert tuple(_REPORT["channel_priority_ids"]) == _CHANNEL_IDS


def test_rf117_active_config_versions() -> None:
    configs = _ROOT / "configs"
    standalone = yaml.safe_load(
        (configs / "entities/chembl/target.yaml").read_text(encoding="utf-8")
    )
    classification = standalone["pipeline"]["target_classification"]
    assert classification["mode"] == "enrich"
    assert classification["table_contract"] == "3.7.0"
    composite_yaml = yaml.safe_load(
        (configs / "composites/target.yaml").read_text(encoding="utf-8")
    )
    assert composite_yaml["composite"]["version"] == "1.3.0"
    assert (
        load_composite_config("target", configs_root=configs).gold_contract_version
        == "1.7.0"
    )
    assert STANDALONE_CONTRACT == "3.7.0"
    assert COMPOSITE_GOLD_CONTRACT == "1.7.0"
    assert _REPORT["active_config"]["target_table_contract"] == "3.7.0"
    assert _REPORT["active_config"]["composite_yaml_version"] == "1.3.0"
    assert _REPORT["active_config"]["composite_gold_contract"] == "1.7.0"


@pytest.mark.parametrize(
    ("physical", "kind", "limited"),
    [
        ("3.6.0", "workflow", True),
        ("3.6.0", "composite", True),
        ("3.7.0", "workflow", False),
        ("3.7.0", "composite", False),
        ("4.0.0", "workflow", True),
        ("4.0.0", "composite", True),
    ],
)
def test_rf117_command_matrix_matches_report(
    physical: str, kind: str, limited: bool
) -> None:
    args = runner._qualification_command(kind, physical, date(2026, 12, 18))
    row = next(
        item
        for item in _REPORT["command_matrix"]
        if item["target_physical"] == physical and item["kind"] == kind
    )
    assert row["limit"] == (1000 if limited else None)
    assert row["full_qualification"] is False
    assert row["gold_contract"] == runner._GOLD_VERSIONS[physical]
    assert ("--limit" in args) is limited
    if limited:
        assert args[args.index("--limit") + 1] == "1000"
    purpose = "historical_limited" if limited else "full_selected_cache"
    assert row["purpose"] == purpose


def test_rf117_matrix_counts_four_limited_and_two_unlimited() -> None:
    limited = [row for row in _REPORT["command_matrix"] if row["limit"] == 1000]
    unlimited = [row for row in _REPORT["command_matrix"] if row["limit"] is None]
    assert len(limited) == 4
    assert len(unlimited) == 2
    assert {row["target_physical"] for row in unlimited} == {"3.7.0"}
    assert {row["kind"] for row in unlimited} == {"workflow", "composite"}


@pytest.mark.parametrize(("gold", "schema"), _COMPOSITE_SCHEMAS)
def test_rf117_composite_gold_missing_seven_detail_and_form_fields(
    gold: str, schema: object
) -> None:
    columns = _columns(schema)
    missing_detail = sorted(
        set(TARGET_CLASSIFICATION_DETAIL_FIELDS) - set(columns)
    )
    assert missing_detail == sorted(_MISSING_DETAIL)
    assert sorted(set(_FORM_COMPONENT) - set(columns)) == sorted(_FORM_COMPONENT)
    assert gold in {"1.6.0", "1.7.0", "2.0.0"}


def test_rf117_target_schemas_retain_detail_and_form_fields() -> None:
    for schema in (TargetSchemaV37, TargetSchemaV40):
        columns = _columns(schema)
        assert set(_MISSING_DETAIL).issubset(columns)
        assert set(_FORM_COMPONENT).issubset(columns)


def test_rf117_projection_drops_detail_fields_from_composite_shape() -> None:
    payload = {
        "target_id": ["CHEMBL2311237"],
        "effective_class": ["Other Protein Target"],
        "effective_source": ["local_rule"],
        "effective_subclasses": ['["High mobility group protein B1"]'],
        "conflict_codes": ['["direct_local_conflict"]'],
        "local_subclasses": ['["High mobility group protein B1"]'],
        "local_status": ["assigned"],
        "local_rule_ids": ['["reviewed_other_protein_family_v1"]'],
        "iuphar_type_raw": ["other_protein"],
        "iuphar_source_completeness": ["complete"],
        "classification_evidence_refs": ['["rf001b-review.csv"]'],
        "primary_component_id": [7223],
        "component_accessions": ['["P09429"]'],
        "component_ids": ["[7223]"],
        "component_descriptions": ['["High mobility group protein B1"]'],
        "component_types": ['["PROTEIN"]'],
        "component_relationships": ['["SINGLE PROTEIN"]'],
        "target_components": ["{}"],
    }
    frame = pl.DataFrame(payload)
    projected = project_gold_classification_frame(frame, CompositeTargetGoldSchemaV170)
    dropped = set(payload) - set(projected.columns)
    # Classification DETAIL fields are stripped by the Gold projector.
    assert set(_MISSING_DETAIL).issubset(dropped)
    # Form/component inputs are absent from the Composite Gold schema itself;
    # keep only schema-declared columns to model the shortened accepted row.
    composite_columns = _columns(CompositeTargetGoldSchemaV170)
    assert set(_FORM_COMPONENT).isdisjoint(composite_columns)
    shortened = projected.select(
        [column for column in projected.columns if column in composite_columns]
    )
    assert set(_FORM_COMPONENT).isdisjoint(shortened.columns)
    assert not valid_projected_effective_subclasses(shortened.to_dicts()[0])


def test_rf117_l2c_six_ids_locked_as_composite_non_reproducible() -> None:
    joint = _RF004C["profiles"]["joint1"]
    assert tuple(joint["new_specific"]) == _L2C_IDS
    assert tuple(joint["new_rows_not_reproducible_from_composite_columns"]) == _L2C_IDS
    assert set(_REPORT["l2c_probe_ids"]) == set(joint["new_specific"])


@pytest.mark.parametrize("target_id", _CHANNEL_IDS)
def test_rf117_channel_priority_accepted_by_target_rejected_by_composite(
    target_id: str,
) -> None:
    assert target_id.startswith("CHEMBL")
    assert TargetSchemaV37.to_schema().columns["effective_source"].checks == []
    composite = CompositeTargetGoldSchemaV170.to_schema().columns["effective_source"]
    series = pd.Series(["channel_priority"], name="effective_source")
    result = composite.checks[0](series)
    assert not bool(result.check_passed)
    assert "channel_priority" in set(result.failure_cases)


@pytest.mark.parametrize(
    "status",
    ["complete", "partial", "available", "conflicting", "not_available"],
)
def test_rf117_family_scope_v4_accepts_only_complete_and_partial(status: str) -> None:
    row = {
        "iuphar_match_status": "matched",
        "iuphar_annotation_status": status,
        "iuphar_target_id": "1",
        "target_class_profile_sha256": "a" * 64,
    }
    working = {
        "provider_target_id": "1",
        "profile_sha256": "a" * 64,
        "snapshot_id": v4.FAMILY_SUBCLASS_SNAPSHOT,
        "release": v4.FAMILY_SUBCLASS_RELEASE,
        "entity": "SINGLE PROTEIN",
        "scope": "target",
        "provider_payload_sha256": "c" * 64,
        "taxon": "9606",
        "component_id": "1",
        "accession": "P12345",
    }
    assert _family_scope(row, working) is (status in {"complete", "partial"})


def test_rf117_v37_rollback_owner_is_fresh_root_only() -> None:
    rollback = _REPORT["rollback"]
    assert rollback["pair"] == {"target_physical": "3.7.0", "composite_gold": "1.7.0"}
    assert rollback["tool"] == "python -m scripts.ops target-v37-fresh-root"
    assert "matrix" in rollback["commands"]
    assert "baseline" in rollback["commands"]
    assert rollback["covers_pairs"] == ["3.7.0/1.7.0"]
    assert "4.0.0/2.0.0" not in rollback["covers_pairs"]
    assert rollback["isolated_qualification_is_not_production_admission"] is True


def test_rf117_limited_pairs_are_not_full_qualification() -> None:
    for row in _REPORT["command_matrix"]:
        if row["limit"] == 1000:
            assert row["full_qualification"] is False
            assert row["purpose"] == "historical_limited"
        else:
            assert row["target_physical"] == "3.7.0"
            assert row["full_qualification"] is False
            assert row["purpose"] == "full_selected_cache"
            assert row["cache_completeness_owner"] == 14633

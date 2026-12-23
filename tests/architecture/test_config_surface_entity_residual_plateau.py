# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""Architecture guardrails for Stream B entity config-surface residual plateau."""

from __future__ import annotations

import pytest

import json
from pathlib import Path
from typing import Any

import yaml

from scripts.engineering.qa.config_surface_governance import INTENTIONAL_PREFIXES
from scripts.engineering.qa import report_config_surface_backlog as backlog_report
from scripts.engineering.qa.report_config_surface_backlog import (
    BACKLOG_PATH,
    build_backlog,
)
from scripts.schema.analysis.generate_config_matrix import (
    _collect_family_configs,
    _family_metrics,
)

pytestmark = pytest.mark.architecture

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = PROJECT_ROOT / "reports/quality/config-discrepancy-baseline.json"
SCORECARD_PATH = PROJECT_ROOT / "configs/quality/debt_scorecard.yaml"

RESIDUAL_CATEGORIES = frozenset(
    {
        "extraction_params_entity_specific",
        "filter_metadata_entity_specific",
        "gold_filter_entity_specific",
        "pipeline_overrides",
        "quality_metadata_entity_specific",
        "schema_field_aliases_entity_specific",
        "silver_filter_entity_specific",
        "quality_thresholds",
    }
)


def _load_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


def _load_scorecard() -> dict[str, Any]:
    payload = yaml.safe_load(SCORECARD_PATH.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


def test_hash_policy_is_common_across_entity_effective_family() -> None:
    """All governed entity configs must expose root hash_policy after Stream B."""
    family = _collect_family_configs()["entity_effective"]
    all_keys = {key for values in family.values() for key in values}
    common = set.intersection(*(set(values.keys()) for values in family.values()))
    required = {
        "hash_policy",
        "hash_policy.provider",
        "hash_policy.entity",
        "hash_policy.hash_policy.algorithm",
        "hash_policy.hash_policy.include_fields",
    }
    missing = sorted(required - common)
    assert not missing, f"hash_policy keys must be common across entities: {missing}"
    assert "hash_policy" in all_keys


@pytest.mark.generated_artifact
def test_entity_residual_backlog_matches_live_metrics_and_scorecard() -> None:
    """Committed backlog artifact must mirror live residual metrics and scorecard."""
    backlog = build_backlog()
    baseline = _load_json(BASELINE_PATH)
    scorecard = _load_scorecard()

    live_entity = _family_metrics(_collect_family_configs()["entity_effective"])
    baseline_entity = baseline["families"]["entity_effective"]
    scorecard_entity = scorecard["config_surface_ratchet"]["families"][
        "entity_effective"
    ]["metrics"]

    assert (
        backlog["entity_effective"]["partial_key_count"]
        == live_entity["raw_inconsistent_parameter_count"]
    )
    assert baseline_entity == live_entity
    assert live_entity["inconsistent_parameter_count"] == 0
    assert (
        scorecard_entity["inconsistent_parameter_count"]["current_count"]
        == live_entity["inconsistent_parameter_count"]
    )
    assert backlog["entity_effective"]["actionable_partial_key_count"] == 0


@pytest.mark.generated_artifact
def test_config_surface_duplication_audit_matches_live_backlog() -> None:
    """Structured config duplication audit must stay committed and CI-visible."""
    committed = _load_json(BACKLOG_PATH)
    live = build_backlog()

    assert committed["duplication_audit"] == live["duplication_audit"]

    audit = committed["duplication_audit"]
    scope = audit["scope"]
    summary = audit["summary"]

    assert scope["root"] == "configs"
    assert "**/configs/**" in scope["ignored_by_jscpd_patterns"]
    assert "**/*.yaml" in scope["ignored_by_jscpd_patterns"]
    assert "**/*.json" in scope["ignored_by_jscpd_patterns"]
    assert scope["excluded_generated_roots"] == ["configs/_schema"]
    assert scope["excluded_generated_files"] == [
        "configs/quality/test_telemetry_baseline.yaml",
    ]
    reference = PROJECT_ROOT / "configs" / "reference" / "iuphar" / "2026.3.1"
    scanned = backlog_report._iter_duplication_surface_files()
    assert reference / "projection-audit.json" in scanned
    assert reference / "sources" / "coverage" / "coverage.json" in scanned
    assert scope["excluded_review_evidence_patterns"] == [
        "configs/quality/external_resource_inventory_security_aud003_review.json",
        "configs/quality/external_resource_inventory_security_aud004_review.json",
        "configs/quality/external_resource_inventory_pr*_review.json",
        "configs/quality/external_resource_inventory_security_aud005_main_merge_review.json",
        "configs/quality/external_resource_inventory_security_aud006_review.json",
        "configs/quality/external-resource-requalification-pr15162.json",
        "configs/quality/external_resource_inventory_run_explorer_15137_review.json",
        "configs/quality/external_resource_inventory_15174_catalog_review.json",
        "configs/quality/external_resource_inventory_15174_main_review.json",
        "configs/quality/external_resource_inventory_15174_browser_freshness_review.json",
        "configs/quality/external-resource-requalification-15153-15156.json",
    ]
    assert scope["excluded_shared_contract_blocks"] == [
        {
            "block_paths": [
                "properties.observations",
                "properties.observations.additionalProperties",
            ],
            "files": [
                "configs/contracts/reports/pipeline_run_report.v2.json",
                "configs/contracts/reports/workflow_run_report.v1.json",
            ],
            "reason": "shared_report_observations_wire_contract",
        }
    ]
    assert scope["files_scanned"] > 0
    assert summary["duplicate_cluster_count"] == 6
    assert summary["duplicate_cluster_count"] >= summary["reported_cluster_count"] >= 0

    for cluster in audit["clusters"]:
        assert cluster["occurrence_count"] >= 2
        assert len(cluster["occurrences"]) == cluster["occurrence_count"]
        assert cluster["serialized_bytes"] >= scope["structured_block_min_bytes"]
        governance = cluster.get("governance")
        assert isinstance(governance, dict)
        assert str(governance.get("owner", "")).startswith("@bioetl-")
        assert str(governance.get("linked_issue", "")).startswith("#")
        assert str(governance.get("decision", "")).strip()
        assert str(governance.get("rationale", "")).strip()

    composite_clusters = [
        cluster
        for cluster in audit["clusters"]
        if str(cluster["block_path"]).startswith("composite.")
    ]
    assert composite_clusters
    for cluster in composite_clusters:
        assert "composite_config" in cluster["surface_kind_counts"]


def test_security_review_evidence_does_not_hide_authored_config_duplicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exclude known receipts while retaining similarly named authored config debt."""
    quality = tmp_path / "configs" / "quality"
    quality.mkdir(parents=True)
    evidence_names = {
        "external_resource_inventory_security_aud003_review.json",
        "external_resource_inventory_security_aud004_review.json",
        "external_resource_inventory_security_aud005_main_merge_review.json",
        "external_resource_inventory_security_aud006_review.json",
        "external-resource-requalification-pr15162.json",
        "external_resource_inventory_run_explorer_15137_review.json",
        "external_resource_inventory_15174_catalog_review.json",
        "external_resource_inventory_15174_main_review.json",
        "external_resource_inventory_15174_browser_freshness_review.json",
        "external-resource-requalification-15153-15156.json",
    }
    authored_names = {
        "external_resource_inventory_security_aud003_runtime_review.json",
        "external_resource_inventory_security_aud004_runtime_review.json",
        "external_resource_inventory_security_aud099_review.json",
        "external_resource_inventory_security_aud005_runtime_review.json",
        "external_resource_inventory_security_aud007_review.json",
        "external-resource-requalification-pr15162-runtime.json",
        "external_resource_inventory_run_explorer_15137_runtime_review.json",
        "external_resource_inventory_15174_catalog_runtime_review.json",
        "external_resource_inventory_15174_main_runtime_review.json",
        "external_resource_inventory_15174_browser_freshness_runtime_review.json",
        "external-resource-requalification-15153-15156-runtime.json",
    }
    payload = json.dumps({"source_reviews": {"setting": "retained-config-" * 30}})
    for name in evidence_names | authored_names:
        (quality / name).write_text(payload, encoding="utf-8")
    monkeypatch.setattr(backlog_report, "ROOT", tmp_path)
    monkeypatch.setattr(
        backlog_report, "DUPLICATION_SURFACE_ROOT", tmp_path / "configs"
    )
    monkeypatch.setattr(backlog_report, "GENERATED_DUPLICATION_SURFACE_DIRS", ())
    monkeypatch.setattr(backlog_report, "GENERATED_DUPLICATION_SURFACE_FILES", ())

    audit = backlog_report._build_duplication_audit()

    assert audit["scope"]["files_scanned"] == 11
    assert audit["summary"]["duplicate_cluster_count"] == 1
    assert {
        Path(occurrence["path"]).name
        for cluster in audit["clusters"]
        for occurrence in cluster["occurrences"]
    } == authored_names


def test_reference_matches_retain_authored_blocks_in_duplication_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reference = tmp_path / "configs/reference/iuphar"
    reference.mkdir(parents=True)
    source = {"sha256": "reference-data-" * 20}
    policy = {"configuration": "independent-policy-" * 20}
    for name in ("original", "sealed"):
        (reference / f"{name}.json").write_text(
            json.dumps(
                {
                    "artifact": "bioetl_iuphar_snapshot",
                    "supplemental_csvs": source,
                    "policy": policy,
                }
            ),
            encoding="utf-8",
        )
    monkeypatch.setattr(backlog_report, "ROOT", tmp_path)
    monkeypatch.setattr(
        backlog_report, "DUPLICATION_SURFACE_ROOT", tmp_path / "configs"
    )
    monkeypatch.setattr(backlog_report, "GENERATED_DUPLICATION_SURFACE_DIRS", ())
    monkeypatch.setattr(backlog_report, "GENERATED_DUPLICATION_SURFACE_FILES", ())
    audit = backlog_report._build_duplication_audit()
    assert [row["block_path"] for row in audit["reference_evidence_overlaps"]] == [
        "supplemental_csvs"
    ]
    assert [row["block_path"] for row in audit["clusters"]] == ["policy"]

    # The same bytes in an independently authored runtime setting are actionable.
    (tmp_path / "configs/settings.json").write_text(
        json.dumps({"binding": source}), encoding="utf-8"
    )
    mixed = backlog_report._build_duplication_audit()
    assert mixed["reference_evidence_overlaps"] == []
    assert mixed["summary"]["duplicate_cluster_count"] == 2


def test_entity_residual_partial_keys_are_intentional_only() -> None:
    """Residual entity drift must fall into documented intentional categories."""
    backlog = _load_json(BACKLOG_PATH)
    entity = backlog["entity_effective"]
    categories = entity["categories"]

    assert set(categories) <= RESIDUAL_CATEGORIES
    assert entity["partial_key_count"] == sum(
        block["key_count"] for block in categories.values()
    )

    for category, block in categories.items():
        assert isinstance(block.get("owner"), str) and block["owner"].startswith("@"), (
            f"Residual config category must declare an owner: {category}"
        )
        assert block.get("decision") in {
            "retain_contract_specific",
            "retain_entity_specific",
            "retain_pipeline_specific",
        }, f"Residual config category must declare a bounded decision: {category}"
        assert isinstance(block.get("rationale"), str) and block["rationale"].strip(), (
            f"Residual config category must declare rationale: {category}"
        )
        for entry in block["keys"]:
            key = entry["key"]
            assert any(
                key == prefix or key.startswith(f"{prefix}.") or key.startswith(prefix)
                for prefix in INTENTIONAL_PREFIXES
            ), f"Unexpected residual key outside intentional prefixes: {key}"


def test_composite_runtime_config_surface_is_fully_aligned() -> None:
    """Composite runtime family must remain at zero inconsistent keys."""
    metrics = _family_metrics(_collect_family_configs()["composite_runtime"])
    assert metrics["inconsistent_parameter_count"] == 0

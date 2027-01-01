"""Map coordinator job results onto the pr-gate catalog.

One class-lane job owns several gates. A failed required step fails that job,
and every required gate owned by the job stays red. A not-applicable gate never
inherits a sibling job result.
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, cast

import yaml

from scripts.engineering.ci._python_dependency_changes import (
    changed_dependencies,
    dependency_consumers,
    pytest_configuration_changed,
    pytest_framework_affected,
    removed_dependencies,
    repository_cli_affected,
)

_TARGET_EC_INTEGRATION_TEST = (
    "tests/integration/composite/test_target_ec_axis_readback.py"
)
_TARGET_CLASSIFICATION_RUNTIME_TEST = (
    "tests/unit/composition/test_target_classification_runtime.py"
)
_TARGET_EFFECTIVE_SUBCLASS_TEST = "tests/contract/test_target_effective_subclass.py"
_TARGET_EC_CONTRACT_TEST = "tests/contract/test_target_ec_axis.py"
_RF211_TAXONOMY_INVENTORY_TEST = (
    "tests/unit/iuphar_target_class/test_rf211_taxonomy_inventory.py"
)
_RF117_COMPOSITE_CHANNEL_PRIORITY_TEST = (
    "tests/unit/iuphar_target_class/test_rf117_composite_channel_priority.py"
)

SUCCESS = "success"
FAILURE = "failure"
SKIPPED = "skipped"
REQUIRED = "required"
NOT_APPLICABLE = "not_applicable"
TESTS_PREFIX = "tests/"
SRC_BIOETL_PREFIX = "src/bioetl/"
SCRIPTS_PREFIX = "scripts/"
PYPROJECT_TOML = "pyproject.toml"
UV_LOCK = "uv.lock"
PYTHON_DEPENDENCY_FILES = frozenset({PYPROJECT_TOML, UV_LOCK})

_ReadImportNodes = Callable[[Path], tuple[ast.Import | ast.ImportFrom, ...]]
TEST_FILE_GLOB = "test_*.py"
DASHBOARD_UX_REPORT_FRESHNESS_TEST = (
    "tests/integration/test_dashboard_ux_report_freshness.py"
)
MODULE_COVERAGE_INVENTORY_FRESHNESS_TESTS = (
    "tests/architecture/test_module_coverage_inventory_freshness.py",
    "tests/unit/scripts/qa/test_report_module_coverage_inventory.py",
)
DASHBOARD_OPERATOR_READABILITY_TEST = (
    "tests/integration/test_dashboard_operator_readability.py"
)
DASHBOARD_VARIABLE_DEPENDENCIES_TEST = (
    "tests/integration/test_dashboard_variable_dependencies.py"
)
GRAFANA_DASHBOARD_PROVISIONING_TEST = (
    "tests/integration/test_grafana_dashboard_provisioning.py"
)
GRAFANA_DATASOURCE_PROVISIONING_TEST = (
    "tests/integration/test_grafana_datasource_provisioning.py"
)
CONFTEST_FILENAME = "conftest.py"
GENERATED_ARTIFACT_TESTS = Path("configs/quality/generated_artifact_tests.json")
GENERATED_ARTIFACT_ROUTING = Path("configs/quality/generated_artifact_routing.yaml")

from scripts.engineering.dev.run_tests import TESTS_ROOT as PYTEST_ALL_ROOT

JUNIE_RUNTIME_CI_TEST = "tests/architecture/test_junie_runtime_ci_contract.py"
NPM_RUNTIME_TEST = "tests/unit/repo_backed/scripts/ai/test_npm_runtime_contract.py"
GITHUB_ACTIONS_RUNTIME_POLICY_TEST = (
    "tests/architecture/test_github_actions_runtime_policy.py"
)
CODEX_NATIVE_RUNTIME_TEST = "tests/architecture/test_codex_native_runtime.py"
CODEX_SKILL_AGENT_LINKS_TEST = "tests/architecture/test_codex_skill_agent_links.py"
AI_RUNTIME_GOVERNANCE_LINKS_TEST = (
    "tests/architecture/test_ai_runtime_governance_links.py"
)
DOCKER_RUNTIME_CONTRACT_TEST = "tests/architecture/test_docker_runtime_contracts.py"
MEMORY_RAG_INDEXING_TEST = "tests/unit/memory/test_rag_indexing.py"
MEMORY_MCP_SCOPE_TEST = "tests/unit/memory/test_mcp_scope.py"
TECH_DEBT_5847_5852_CLOSEOUT_TEST = (
    "tests/architecture/test_tech_debt_issues_5847_5852_closeout.py"
)
CONFIG_SCHEMA_MIGRATION_STATUS_TEST = (
    "tests/architecture/test_config_schema_migration_status.py"
)
RESIDUAL_OSV_TEST = "tests/architecture/test_residual_osv_9853.py"
BRACES_BACKPORT_TEST = "tests/architecture/test_braces_backport.py"
PICOMATCH_BACKPORT_TEST = "tests/architecture/test_picomatch_backport.py"
MYPY_TARGET_CONTRACT_TEST = "tests/architecture/test_mypy_target_contract.py"
DOCUMENTATION_SYNC_TEST = "tests/architecture/test_documentation_sync.py"
PROOF_OR_STOP_TEST = "tests/unit/scripts/engineering/qa/test_proof_or_stop.py"
RUNTIME_AGENT_DOCS_DRIFT_TEST = "tests/architecture/test_runtime_agent_docs_drift.py"
OBSERVABILITY_DOCS_DRIFT_TEST = "tests/architecture/test_observability_docs_drift.py"
CODEX_NATIVE_RUNTIME_TEST = "tests/architecture/test_codex_native_runtime.py"
REQUIRED_CHECKS_PROSE_TEST = (
    "tests/architecture/test_required_checks_prose_consistency.py"
)
DASHBOARD_SCENES_CONTRACT_TEST = "tests/architecture/test_dashboard_scenes_contract.py"
DASHBOARD_SCENES_PARITY_REPORT_TEST = (
    "tests/unit/scripts/qa/test_report_dashboard_scenes_parity.py"
)
ADAPTIVE_DASHBOARD_PROFILE_TEST = (
    "tests/unit/scripts/test_adaptive_dashboard_profile.py"
)
DASHBOARD_FIRST_WINDOW_NOSCROLL_TEST = (
    "tests/integration/test_dashboard_first_window_noscroll.py"
)
DASHBOARD_AUDIT_ROSTER_TEST = (
    "tests/integration/test_dashboard_audit_fragment_roster.py"
)
DASHBOARD_LAYOUT_CONTRACT_TESTS = (
    DASHBOARD_FIRST_WINDOW_NOSCROLL_TEST,
    "tests/integration/test_dashboard_geometry_and_purpose_contracts.py",
    "tests/integration/test_dashboard_static_fill_gates.py",
    "tests/integration/test_grafana_dashboard_first_screen_contract.py",
    "tests/integration/test_dashboard_design_consistency.py",
)
OBSERVABILITY_METRIC_GOVERNANCE_TEST = (
    "tests/architecture/test_observability_metric_governance.py"
)
GRAFANA_METRIC_SEMANTICS_TEST = (
    "tests/integration/test_grafana_dashboard_metric_semantics.py"
)
DOCKER_RUNTIME_IDENTITY_TEST = "tests/unit/scripts/ops/docker/test_runtime_identity.py"
PROMETHEUS_RULES_CONFIG_TEST = "tests/integration/test_prometheus_rules_config.py"
PROMETHEUS_RETENTION_TEST = "tests/integration/test_prometheus_rules_config_status.py"
STAGE0_EVIDENCE_TEST = "tests/unit/scripts/engineering/ci/test_stage0_evidence.py"
MANIFEST_VALIDATION_CATALOG_TEST = (
    "tests/unit/interfaces/http/test_manifest_validation_catalog.py"
)
GRAFANA_SELECTOR_CONTRACT_TEST = "tests/integration/test_grafana_selector_contract.py"
GRAFANA_VARIABLE_REFERENCE_TEST = "tests/integration/test_grafana_variable_reference.py"
RUN_REPORT_CONTRACTS_TEST = "tests/unit/domain/run_reports/test_contracts.py"
SCRIPTS_INVENTORY_MANIFEST_TEST = (
    "tests/architecture/test_scripts_inventory_manifest.py"
)
SCRIPTS_LIFECYCLE_REGISTRY_TEST = (
    "tests/architecture/test_scripts_lifecycle_registry.py"
)
INCIDENT_RUNBOOK_ALERT_SEMANTICS_TEST = (
    "tests/unit/grafana/test_incident_runbook_alert_semantics.py"
)
DOCUMENTATION_CLEANUP_INVENTORY_TEST = (
    "tests/architecture/test_documentation_cleanup_inventory.py"
)
REQUIREMENTS_TRACEABILITY_CATALOG_TEST = (
    "tests/architecture/test_requirements_traceability_catalog.py"
)
TECH_DEBT_ISSUE_6038_GOVERNANCE_TAXONOMY_TEST = (
    "tests/architecture/test_tech_debt_issue_6038_governance_taxonomy.py"
)
NIGHTLY_SHADOW_ARCHIVE_TEST = (
    "tests/unit/scripts/engineering/ci/test_nightly_shadow_archive.py"
)
NIGHTLY_SHADOW_INVENTORY_TEST = (
    "tests/unit/scripts/engineering/ci/test_nightly_shadow_inventory.py"
)
NIGHTLY_SHADOW_TESTS = (NIGHTLY_SHADOW_ARCHIVE_TEST, NIGHTLY_SHADOW_INVENTORY_TEST)
ISSUE_12475_PHYSICAL_PARITY_TESTS = (
    "tests/integration/infrastructure/storage/test_issue_12475_physical_parity.py",
    "tests/integration/infrastructure/storage/test_gold_writer_versioning.py",
    DOCUMENTATION_CLEANUP_INVENTORY_TEST,
)
EXTERNAL_TOOLKIT_CONTEXT_TEST = (
    "tests/unit/scripts/engineering/test_external_toolkit_context.py"
)
TOOLCHAIN_IDENTITY_TEST = "tests/unit/scripts/engineering/test_toolchain_identity.py"
TYPE_CHECKING_WORKFLOW = ".github/workflows/type-checking.yml"
TYPE_CHECKING_COLD_WORKFLOW = ".github/workflows/type-checking-cold.yml"

TELEMETRY_BASELINE_TESTS: tuple[str, ...] = (
    "tests/architecture/test_test_telemetry_baseline.py",
    "tests/architecture/test_test_telemetry_governance.py",
)
BENCHMARK_EVIDENCE_TESTS: tuple[str, ...] = (
    "tests/unit/repo_backed/scripts/qa/test_validate_benchmark_evidence_repo.py",
)
GRAFANA_CONTEXT_LINKS_TEST = (
    "tests/unit/scripts/ops/observability/test_dashboard_context_links.py"
)

GOLD_SCHEMA_CONTRACTS_TEST = "tests/architecture/test_gold_schema_contracts.py"
GOLD_SCHEMA_SNAPSHOT_TEST = "tests/contract/test_gold_schema_snapshot_registry.py"
IUPHAR_EXTENDED_CONTRACT_TEST = "tests/contract/test_iuphar_extended_contracts.py"
IUPHAR_EXTENDED_REFERENCE_RESOLUTION_TEST = (
    "tests/unit/iuphar_target_class/test_extended_reference_resolution.py"
)
IUPHAR_REFERENCE_CATALOG_CONTRACT_TEST = (
    "tests/unit/iuphar_target_class/test_reference_catalog_contract.py"
)
COMPOSITE_TARGET_POST_JOIN_TEST = (
    "tests/integration/composite/test_target_classification_post_join.py"
)
COMPOSITE_TARGET_VERSIONED_BOOTSTRAP_TEST = (
    "tests/integration/composite/test_target_versioned_gold_bootstrap.py"
)
CONTRACT_REGISTRY_ACTIVE_SURFACE_TEST = (
    "tests/integration/config/test_contract_registry_active_surface_coverage.py"
)
DOC_CROSSREF_INTEGRITY_TEST = "tests/architecture/test_doc_crossref_integrity.py"
DOCUMENTATION_CLEANUP_INVENTORY_TESTS: tuple[str, ...] = (
    DOCUMENTATION_CLEANUP_INVENTORY_TEST,
)
ROOT_GOVERNANCE_DOCS_TEST = "tests/unit/scripts/repo/test_check_root_governance_docs.py"
GOLD_REVIEW_PLAN_TESTS = (
    ROOT_GOVERNANCE_DOCS_TEST,
    "tests/unit/infrastructure/audit/test_gold_v13_audit.py",
    DOCUMENTATION_CLEANUP_INVENTORY_TEST,
)
FLAKY_BURNDOWN_REVIEW_TESTS: tuple[str, ...] = (
    "tests/architecture/test_tech_debt_issues_5514_5515_governance.py",
)
TEST_GOVERNANCE_ARTIFACT_TESTS: tuple[str, ...] = (
    "tests/architecture/test_test_governance_audit.py",
    *FLAKY_BURNDOWN_REVIEW_TESTS,
)
TEST_SKIP_INVENTORY_TESTS: tuple[str, ...] = (
    "tests/architecture/test_test_skip_inventory.py",
    "tests/architecture/test_tech_debt_issues_5559_5563_closeout.py",
)
QUALITY_GOVERNANCE_TESTS: tuple[str, ...] = (
    "tests/architecture/test_architecture_quality_scorecard.py",
    "tests/architecture/test_quality_debt_scorecard.py",
    "tests/architecture/test_quality_exemptions_registry.py",
)
EXTERNAL_RESOURCE_INVENTORY_TEST = (
    "tests/unit/scripts/engineering/qa/test_external_resource_inventory.py"
)
EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST = (
    "tests/unit/scripts/engineering/qa/test_requalify_external_resource_inventory.py"
)
EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST = (
    "tests/architecture/test_external_resource_inventory_catalog.py"
)

CHECK_DOC_LINKS_GUARDRAILS_TEST = (
    "tests/architecture/test_check_doc_links_guardrails.py"
)
MCP_AGENT_AUDIT_REGRESSIONS_TEST = (
    "tests/unit/repo_backed/scripts/ai/mcp/test_agent_audit_regressions.py"
)
MCP_REPO_ENV_LOADERS_TEST = (
    "tests/unit/repo_backed/scripts/ai/mcp/test_repo_env_loaders.py"
)
MCP_SETUP_COPILOT_CODEX_TEST = "tests/unit/scripts/test_setup_copilot_codex_mcp.py"
MCP_GITHUB_PROJECT_TRANSPORT_TEST = "tests/integration/test_github_project_transport.py"
MCP_HOST_TRANSPORT_DISPATCH_TEST = (
    "tests/unit/repo_backed/scripts/ai/mcp/test_host_transport_dispatch.py"
)
FETCH_REGISTERED_WINDOWS_TEST = (
    "tests/unit/scripts/ai/mcp/test_fetch_registered_windows.py"
)
MCP_WRAPPER_CONTRACTS_TEST = (
    "tests/unit/repo_backed/scripts/ai/mcp/test_mcp_wrapper_contracts.py"
)
AMP_ORB_SETUP_TEST = "tests/unit/repo_backed/scripts/ai/mcp/test_amp_orb_setup.py"
PUBLIC_FETCH_TEST = "tests/unit/repo_backed/scripts/ai/mcp/test_public_fetch.py"
CURSOR_SKILL_SYNC_TEST = "tests/architecture/test_cursor_skill_sync_safety.py"
GITIGNORE_SECRET_AND_AGENTS_POLICY_TEST = (
    "tests/architecture/test_gitignore_secret_and_agents_policy.py"
)
SYNC_CURSOR_RULES_TEST = "tests/unit/scripts/test_sync_cursor_rules.py"
ROOT_HYGIENE_REVIEW_REGISTRY_TEST = (
    "tests/architecture/test_root_hygiene_review_registry.py"
)

RUNTIME_ACCEPTANCE_12553_TEST = (
    "tests/unit/scripts/engineering/qa/test_runtime_acceptance_12553.py"
)
GHA_DISABLED_MAP_TEST = "tests/architecture/test_gha_disabled_map_10263.py"


# Opt-in only: these modules have reviewed non-unit owners because their native
# discovery uses dynamic imports. Other scripts retain the conservative fallback.
EXPLICIT_SCRIPT_FALLBACK_PATHS = frozenset(
    {
        "scripts/ai/codex/native_runtime_contract.py",
        "scripts/ai/mcp/support/public_fetch_stdio.py",
        "scripts/ai/mcp/support/public_fetch_transport.py",
        "scripts/ai/mcp/support/public_fetch_runtime.py",
        "scripts/engineering/repo/process_supervisor.py",
        "scripts/iuphar/generate_taxonomy_audit.py",
    }
)

NO_PARTIAL_TREE_TEST = "tests/unit/scripts/repo/test_check_no_partial_tree.py"
HOOK_INSTALLATION_TEST = "tests/unit/scripts/test_hook_installation.py"
CONFIG_VALIDATION_SURFACE_TEST = "tests/architecture/test_config_validation_surface.py"
ARCH_S4_S9_GATES_TEST = "tests/architecture/test_arch_s4_s9_gates.py"

ZED_WORKSPACE_CONFIG_TEST = (
    "tests/unit/repo_backed/scripts/test_zed_workspace_config.py"
)

SCOPED_CHECKS_TEST = "tests/unit/scripts/repo/test_scoped_checks.py"
HOOK_RECEIPTS_TEST = "tests/unit/scripts/repo/test_hook_receipts.py"
IUPHAR_DECISION_TESTS = (
    "tests/contract/test_target_candidate_decision.py",
    "tests/contract/test_target_candidate_reference.py",
    "tests/integration/composite/test_target_candidate_post_join.py",
)
IUPHAR_CLASS_REVIEW_TESTS = (
    "tests/unit/iuphar_target_class/test_candidate_class_review.py",
    "tests/unit/iuphar_target_class/test_class_review_cohort.py",
)
IUPHAR_STAGE0_TEST = "tests/unit/iuphar_target_class/test_stage0_manifest.py"
IUPHAR_GOLD_COHORT_TESTS = (
    "tests/unit/iuphar_target_class/test_gold_cohort.py",
    "tests/unit/iuphar_target_class/test_gold_cohort_rules.py",
)
IUPHAR_SEMANTICS_RF001_TEST = "tests/unit/iuphar_target_class/test_semantics_rf001.py"
IUPHAR_IDENTIFIER_ROLES_RF002_TEST = (
    "tests/unit/iuphar_target_class/test_identifier_roles_rf002.py"
)
IUPHAR_POLICY_TEST = "tests/unit/iuphar_target_class/test_policy.py"
PROTEIN_FAMILY_AXIS_TEST = "tests/contract/test_protein_family_axis.py"
ENZYME_ACTIVITY_READBACK_TEST = (
    "tests/integration/composite/test_enzyme_activity_readback.py"
)
PROTEIN_ACTIVITY_TEST = "tests/contract/test_protein_activity_axis.py"
MOLECULAR_FUNCTION_TEST = "tests/contract/test_molecular_function_axis.py"
TAXONOMY_FAMILY_AUDIT_TEST = "tests/contract/test_taxonomy_family_audit.py"
RECEPTOR_DECISION_PROFILE_TEST = (
    "tests/unit/iuphar_target_class/test_receptor_decision_profile.py"
)
TAXONOMY_COMPONENT_ROLE_REVIEW_TEST = (
    "tests/contract/test_taxonomy_component_role_review.py"
)
PROTEIN_AXES_TEST = "tests/contract/test_protein_axes.py"
TAXONOMY_COMPONENT_ROLE_PROFILE_TESTS = (
    TAXONOMY_COMPONENT_ROLE_REVIEW_TEST,
    "tests/unit/iuphar_target_class/test_component_role_profile.py",
)
OTHER_PROTEIN_GROUP_READBACK_TEST = (
    "tests/integration/composite/test_other_protein_group_readback.py"
)
TAXONOMY_COMPONENT_ROLE_READBACK_TESTS = (
    *TAXONOMY_COMPONENT_ROLE_PROFILE_TESTS,
    ENZYME_ACTIVITY_READBACK_TEST,
    "tests/integration/composite/test_component_role_history.py",
    "tests/integration/composite/test_component_role_readback.py",
    OTHER_PROTEIN_GROUP_READBACK_TEST,
)
IUPHAR_PIPELINE_TEST = "tests/unit/iuphar_target_class/test_pipeline.py"
IUPHAR_L2D_CANDIDATE_TEST = "tests/unit/iuphar_target_class/test_l2d_candidate.py"
IUPHAR_L2D_RESEARCH_TEST = "tests/unit/iuphar_target_class/test_l2d_research.py"
IUPHAR_EC_SOURCE_REPLAY_TEST = (
    "tests/unit/infrastructure/adapters/iuphar/test_ec_source_replay.py"
)
IUPHAR_V37_L2A_TEST = "tests/unit/infrastructure/adapters/iuphar/test_v37_l2a.py"
IUPHAR_V37_L2B_TEST = "tests/unit/infrastructure/adapters/iuphar/test_v37_l2b.py"
IUPHAR_INTEGRATION_ACCEPTANCE_TEST = (
    "tests/unit/iuphar_target_class/test_integration_acceptance.py"
)
IUPHAR_ADAPTER_CLASSIFICATION_TEST = (
    "tests/unit/infrastructure/adapters/iuphar/test_target_classification.py"
)
IUPHAR_EXTENDED_IDENTITY_INPUTS_TEST = (
    "tests/unit/iuphar_target_class/test_extended_identity_inputs.py"
)
IUPHAR_EX004_CLOSING_EVIDENCE_TEST = (
    "tests/unit/iuphar_target_class/test_ex004_closing_evidence.py"
)
IUPHAR_EX004_CLOSING_PASSPORT_TEST = (
    "tests/unit/iuphar_target_class/test_ex004_closing_passport.py"
)
IUPHAR_EX002_CLOSING_EVIDENCE_TEST = (
    "tests/unit/iuphar_target_class/test_ex002_closing_evidence.py"
)
IUPHAR_EX002_CLOSING_PASSPORT_TEST = (
    "tests/unit/iuphar_target_class/test_ex002_closing_passport.py"
)
IUPHAR_EX013_CLOSING_EVIDENCE_TEST = (
    "tests/unit/iuphar_target_class/test_ex013_closing_evidence.py"
)
IUPHAR_EX013_CLOSING_PASSPORT_TEST = (
    "tests/unit/iuphar_target_class/test_ex013_closing_passport.py"
)
IUPHAR_EX010_CLOSING_EVIDENCE_TEST = (
    "tests/unit/iuphar_target_class/test_ex010_closing_evidence.py"
)
IUPHAR_EX010_CLOSING_PASSPORT_TEST = (
    "tests/unit/iuphar_target_class/test_ex010_closing_passport.py"
)
IUPHAR_EX011_CLOSING_PASSPORT_TEST = (
    "tests/unit/iuphar_target_class/test_ex011_closing_passport.py"
)
IUPHAR_EXTENDED_INPUT_ISOLATION_TEST = (
    "tests/unit/iuphar_target_class/test_extended_input_isolation.py"
)
IUPHAR_GENE_NAME_CASEFOLD_TEST = (
    "tests/unit/iuphar_target_class/test_gene_name_casefold.py"
)
IUPHAR_HGNC_NAME_CASEFOLD_TEST = (
    "tests/unit/iuphar_target_class/test_hgnc_name_casefold.py"
)
IUPHAR_BATCH_PIPELINE_TESTS = (
    IUPHAR_PIPELINE_TEST,
    IUPHAR_ADAPTER_CLASSIFICATION_TEST,
    IUPHAR_EXTENDED_INPUT_ISOLATION_TEST,
    IUPHAR_GENE_NAME_CASEFOLD_TEST,
    IUPHAR_HGNC_NAME_CASEFOLD_TEST,
)
IUPHAR_CLASSIFICATION_EVIDENCE_BOUNDARIES_TEST = "tests/unit/infrastructure/adapters/iuphar/test_classification_evidence_boundaries.py"
IUPHAR_HIERARCHY_TEST = "tests/unit/iuphar_target_class/test_hierarchy.py"
IUPHAR_RF005A_SUBCLASS_LOSSES_TEST = (
    "tests/unit/iuphar_target_class/test_rf005a_subclass_losses.py"
)
IUPHAR_REVIEWED_PROFILE_TEST = "tests/unit/iuphar_target_class/test_reviewed_profile.py"
IUPHAR_RF100_READINESS_TEST = "tests/unit/iuphar_target_class/test_rf100_readiness.py"
IUPHAR_V40_CASCADE_RUNTIME_TEST = (
    "tests/unit/iuphar_target_class/test_candidate_cascade_runtime.py"
)
IUPHAR_PROTEIN_CLASS_15155_TEST = (
    "tests/unit/iuphar_target_class/test_chembl_protein_class_15155.py"
)
AI_MEMORY_PROGRAM_TEST = "tests/architecture/test_ai_memory_program_contracts.py"
CODEX_TASK_ROUTING_TEST = "tests/architecture/test_codex_task_routing.py"
MEMORY_BASELINE_TEST_TARGETS: tuple[str, ...] = (
    AI_MEMORY_PROGRAM_TEST,
    "tests/integration/memory/test_workflow_partial_retrieval.py",
    "tests/integration/memory/test_workflow_tooling.py",
    "tests/unit/memory/graph/importers/test_expanded_json.py",
    "tests/unit/memory/graph/test_build_expanded.py",
    "tests/unit/memory/test_artifact_readiness.py",
    "tests/unit/memory/test_atomic_storage.py",
    "tests/unit/memory/test_backup_recovery.py",
    "tests/unit/memory/test_branch_worktree_isolation.py",
    "tests/unit/memory/test_check_freshness.py",
    "tests/unit/memory/test_dedup.py",
    "tests/unit/memory/test_evidence_store.py",
    "tests/unit/memory/test_freshness.py",
    "tests/unit/memory/test_gate_evidence_ingestion.py",
    "tests/unit/memory/test_graph_entrypoints.py",
    "tests/unit/memory/test_graph_relation_importer.py",
    "tests/unit/memory/test_handoff.py",
    "tests/unit/memory/test_issue_10526_add_adapter_impl_surface_slice.py",
    "tests/unit/memory/test_issue_10526_add_adr_decision_node_slice.py",
    "tests/unit/memory/test_issue_10526_add_alert_rule_group_surfaces_slice.py",
    "tests/unit/memory/test_issue_10526_add_ci_workflow_graph_slice.py",
    "tests/unit/memory/test_issue_10526_add_claim_target_relation_slice.py",
    "tests/unit/memory/test_issue_10526_add_claim_token_targets_slice.py",
    "tests/unit/memory/test_issue_10526_add_cli_command_surface_slice.py",
    "tests/unit/memory/test_issue_10526_add_contract_doc_dependency_slice.py",
    "tests/unit/memory/test_issue_10526_add_control_plane_run_instance_surfaces_slice.py",
    "tests/unit/memory/test_issue_10526_add_control_plane_runtime_evidence_slice.py",
    "tests/unit/memory/test_issue_10526_add_curated_cluster_readme_slice.py",
    "tests/unit/memory/test_issue_10526_add_curated_doc_source_slice.py",
    "tests/unit/memory/test_issue_10526_add_curated_docs_slice.py",
    "tests/unit/memory/test_issue_10526_add_dashboard_surface_slice.py",
    "tests/unit/memory/test_issue_10526_add_doc_claim_edges_slice.py",
    "tests/unit/memory/test_issue_10526_add_doc_describes_relation_slice.py",
    "tests/unit/memory/test_issue_10526_add_docs_to_code_drift_edges_slice.py",
    "tests/unit/memory/test_issue_10526_add_duplication_callable_surface_slice.py",
    "tests/unit/memory/test_issue_10526_add_entity_pipeline_surfaces_slice.py",
    "tests/unit/memory/test_issue_10526_add_entity_regular_field_node_slice.py",
    "tests/unit/memory/test_issue_10526_add_entity_storage_data_surfaces_slice.py",
    "tests/unit/memory/test_issue_10526_add_entity_storage_layer_slice.py",
    "tests/unit/memory/test_issue_10526_add_entity_storage_layers_slice.py",
    "tests/unit/memory/test_issue_10526_add_file_structure_surfaces_slice.py",
    "tests/unit/memory/test_issue_10526_add_file_structure_zone_slice.py",
    "tests/unit/memory/test_issue_10526_add_impact_analysis_surfaces_slice.py",
    "tests/unit/memory/test_issue_10526_add_package_topology_decisions_and_risks_slice.py",
    "tests/unit/memory/test_issue_10526_add_pipeline_doc_edges_slice.py",
    "tests/unit/memory/test_issue_10526_add_pipeline_test_edges_slice.py",
    "tests/unit/memory/test_issue_10526_add_policy_surface_slice.py",
    "tests/unit/memory/test_issue_10526_add_port_facade_surface_slice.py",
    "tests/unit/memory/test_issue_10526_add_port_surfaces_slice.py",
    "tests/unit/memory/test_issue_10526_add_provider_surfaces_slice.py",
    "tests/unit/memory/test_issue_10526_add_repo_zone_directory_file_slice.py",
    "tests/unit/memory/test_issue_10526_add_repo_zone_directory_files_slice.py",
    "tests/unit/memory/test_issue_10526_add_repo_zone_file_surface_slice.py",
    "tests/unit/memory/test_issue_10526_add_run_instance_spec_surfaces_slice.py",
    "tests/unit/memory/test_issue_10526_add_runtime_evidence_surface_slice.py",
    "tests/unit/memory/test_issue_10526_add_runtime_state_spec_surfaces_slice.py",
    "tests/unit/memory/test_issue_10526_add_secret_requirements_slice.py",
    "tests/unit/memory/test_issue_10526_add_single_adr_constraint_edges_slice.py",
    "tests/unit/memory/test_issue_10526_add_single_alert_surface_slice.py",
    "tests/unit/memory/test_issue_10526_add_storage_data_surfaces_slice.py",
    "tests/unit/memory/test_issue_10526_add_test_suite_surface_slice.py",
    "tests/unit/memory/test_issue_10526_add_workflow_file_surface_slice.py",
    "tests/unit/memory/test_issue_10526_add_workflow_jobs_slice.py",
    "tests/unit/memory/test_issue_10526_adr_constraint_candidates_slice.py",
    "tests/unit/memory/test_issue_10526_adr_title_slice.py",
    "tests/unit/memory/test_issue_10526_alert_annotations_slice.py",
    "tests/unit/memory/test_issue_10526_alert_group_name_slice.py",
    "tests/unit/memory/test_issue_10526_alert_rule_context_slice.py",
    "tests/unit/memory/test_issue_10526_alert_rule_file_payload_slice.py",
    "tests/unit/memory/test_issue_10526_alert_rules_paths_slice.py",
    "tests/unit/memory/test_issue_10526_alert_runbook_context_slice.py",
    "tests/unit/memory/test_issue_10526_alert_runbook_path_slice.py",
    "tests/unit/memory/test_issue_10526_alert_target_context_slice.py",
    "tests/unit/memory/test_issue_10526_alert_target_inputs_slice.py",
    "tests/unit/memory/test_issue_10526_alert_targets_slice.py",
    "tests/unit/memory/test_issue_10526_alertrulefilecontext_slice.py",
    "tests/unit/memory/test_issue_10526_alerttargetselection_slice.py",
    "tests/unit/memory/test_issue_10526_analysis_source_slice.py",
    "tests/unit/memory/test_issue_10526_apply_anchors_slice.py",
    "tests/unit/memory/test_issue_10526_apply_groups_slice.py",
    "tests/unit/memory/test_issue_10526_apply_verify_slice.py",
    "tests/unit/memory/test_issue_10526_ast_probes_slice.py",
    "tests/unit/memory/test_issue_10526_batch_pipeline_names_slice.py",
    "tests/unit/memory/test_issue_10526_build_snapshot_slice.py",
    "tests/unit/memory/test_issue_10526_claim_line_context_slice.py",
    "tests/unit/memory/test_issue_10526_claim_target_tokens_slice.py",
    "tests/unit/memory/test_issue_10526_classify_silver_storage_fields_slice.py",
    "tests/unit/memory/test_issue_10526_cli_apply_slice.py",
    "tests/unit/memory/test_issue_10526_collect_duplication_class_descriptors_slice.py",
    "tests/unit/memory/test_issue_10526_collect_duplication_descriptors_for_modu_slice.py",
    "tests/unit/memory/test_issue_10526_complexity_analysis_context_slice.py",
    "tests/unit/memory/test_issue_10526_complexity_analysis_label_sets_slice.py",
    "tests/unit/memory/test_issue_10526_complexity_blocker_context_slice.py",
    "tests/unit/memory/test_issue_10526_complexity_candidate_anchor_slices_slice.py",
    "tests/unit/memory/test_issue_10526_complexity_candidate_context_slice.py",
    "tests/unit/memory/test_issue_10526_complexity_marker_buckets_slice.py",
    "tests/unit/memory/test_issue_10526_complexity_score_inputs_slice.py",
    "tests/unit/memory/test_issue_10526_complexity_surface_scores_slice.py",
    "tests/unit/memory/test_issue_10526_composite_config_dependency_entries_slice.py",
    "tests/unit/memory/test_issue_10526_composite_config_paths_slice.py",
    "tests/unit/memory/test_issue_10526_composite_dependency_storage_ref_slice.py",
    "tests/unit/memory/test_issue_10526_composite_dependency_target_slice.py",
    "tests/unit/memory/test_issue_10526_composite_group_field_entries_slice.py",
    "tests/unit/memory/test_issue_10526_composite_output_storage_ref_slice.py",
    "tests/unit/memory/test_issue_10526_composite_pipeline_dependency_keys_slice.py",
    "tests/unit/memory/test_issue_10526_composite_pipeline_name_slice.py",
    "tests/unit/memory/test_issue_10526_composite_seed_pipeline_name_slice.py",
    "tests/unit/memory/test_issue_10526_composite_seed_storage_ref_slice.py",
    "tests/unit/memory/test_issue_10526_contains_any_slice.py",
    "tests/unit/memory/test_issue_10526_contract_dependency_module_key_slice.py",
    "tests/unit/memory/test_issue_10526_contract_dependency_module_specs_slice.py",
    "tests/unit/memory/test_issue_10526_contract_mapping_config_slice.py",
    "tests/unit/memory/test_issue_10526_contract_mapping_values_slice.py",
    "tests/unit/memory/test_issue_10526_contract_policy_config_path_slice.py",
    "tests/unit/memory/test_issue_10526_contract_ref_identity_slice.py",
    "tests/unit/memory/test_issue_10526_contract_registry_entries_slice.py",
    "tests/unit/memory/test_issue_10526_contract_registry_payload_slice.py",
    "tests/unit/memory/test_issue_10526_contract_source_prefixes_slice.py",
    "tests/unit/memory/test_issue_10526_contract_source_resolved_path_slice.py",
    "tests/unit/memory/test_issue_10526_core_loc_closeout.py",
    "tests/unit/memory/test_issue_10526_create_workflow_job_surface_slice.py",
    "tests/unit/memory/test_issue_10526_critical_diff_issues_slice.py",
    "tests/unit/memory/test_issue_10526_curated_policy_surfaces_2_slice.py",
    "tests/unit/memory/test_issue_10526_curated_policy_surfaces_slice.py",
    "tests/unit/memory/test_issue_10526_curated_quality_gates_slice.py",
    "tests/unit/memory/test_issue_10526_curated_script_clusters_slice.py",
    "tests/unit/memory/test_issue_10526_cypher_statements_slice.py",
    "tests/unit/memory/test_issue_10526_dashboard_metrics_slice.py",
    "tests/unit/memory/test_issue_10526_default_batch_size_slice.py",
    "tests/unit/memory/test_issue_10526_docs_reference_allowed_prefixes_slice.py",
    "tests/unit/memory/test_issue_10526_docs_reference_exact_candidates_slice.py",
    "tests/unit/memory/test_issue_10526_duplication_analysis_config_slice.py",
    "tests/unit/memory/test_issue_10526_duplication_cluster_groups_slice.py",
    "tests/unit/memory/test_issue_10526_duplication_cluster_thresholds_slice.py",
    "tests/unit/memory/test_issue_10526_emit_normalization_batch_progress_slice.py",
    "tests/unit/memory/test_issue_10526_empty_normalization_evidence_payload_slice.py",
    "tests/unit/memory/test_issue_10526_entity_config_identity_slice.py",
    "tests/unit/memory/test_issue_10526_entity_config_paths_slice.py",
    "tests/unit/memory/test_issue_10526_entity_pipeline_contract_target_slice.py",
    "tests/unit/memory/test_issue_10526_entity_pipeline_contract_tests_slice.py",
    "tests/unit/memory/test_issue_10526_entity_pipeline_identity_slice.py",
    "tests/unit/memory/test_issue_10526_entity_pipeline_node_identity_slice.py",
    "tests/unit/memory/test_issue_10526_entity_pipeline_test_index_slice.py",
    "tests/unit/memory/test_issue_10526_entity_storage_context_slice.py",
    "tests/unit/memory/test_issue_10526_entity_storage_promotion_pairs_slice.py",
    "tests/unit/memory/test_issue_10526_evaluate_complexity_surface_slice.py",
    "tests/unit/memory/test_issue_10526_existing_snapshot_nodes_slice.py",
    "tests/unit/memory/test_issue_10526_extract_code_duplication_surfaces_slice.py",
    "tests/unit/memory/test_issue_10526_fast_analysis_scope_slice.py",
    "tests/unit/memory/test_issue_10526_fast_analysis_snapshot_counts_slice.py",
    "tests/unit/memory/test_issue_10526_file_structure_slice.py",
    "tests/unit/memory/test_issue_10526_file_structure_zone_roots_slice.py",
    "tests/unit/memory/test_issue_10526_git_history_slice.py",
    "tests/unit/memory/test_issue_10526_governance_policy_definitions_slice.py",
    "tests/unit/memory/test_issue_10526_governance_policy_targets_slice.py",
    "tests/unit/memory/test_issue_10526_governance_summary_table_specs_slice.py",
    "tests/unit/memory/test_issue_10526_governance_target_groups_slice.py",
    "tests/unit/memory/test_issue_10526_graph_contexts_slice.py",
    "tests/unit/memory/test_issue_10526_graph_snapshot_slice.py",
    "tests/unit/memory/test_issue_10526_http_transport_slice.py",
    "tests/unit/memory/test_issue_10526_impact_analysis_context_slice.py",
    "tests/unit/memory/test_issue_10526_included_file_structure_dirs_slice.py",
    "tests/unit/memory/test_issue_10526_index_storage_layer_fields_slice.py",
    "tests/unit/memory/test_issue_10526_int_node_property_slice.py",
    "tests/unit/memory/test_issue_10526_is_describes_doc_to_module_slice.py",
    "tests/unit/memory/test_issue_10526_iter_normalization_evidence_updates_slice.py",
    "tests/unit/memory/test_issue_10526_link_alert_target_group_slice.py",
    "tests/unit/memory/test_issue_10526_link_alert_targets_slice.py",
    "tests/unit/memory/test_issue_10526_link_composite_config_dependencies_slice.py",
    "tests/unit/memory/test_issue_10526_link_composite_layer_promotions_slice.py",
    "tests/unit/memory/test_issue_10526_link_composite_pipeline_dependencies_slice.py",
    "tests/unit/memory/test_issue_10526_link_contract_dependency_modules_slice.py",
    "tests/unit/memory/test_issue_10526_link_contract_provider_slice.py",
    "tests/unit/memory/test_issue_10526_link_curated_doc_artifact_slice.py",
    "tests/unit/memory/test_issue_10526_link_curated_execution_script_slice.py",
    "tests/unit/memory/test_issue_10526_link_duplication_override_relations_slice.py",
    "tests/unit/memory/test_issue_10526_link_entity_storage_promotions_slice.py",
    "tests/unit/memory/test_issue_10526_link_pipeline_test_paths_slice.py",
    "tests/unit/memory/test_issue_10526_link_pipeline_test_suite_slice.py",
    "tests/unit/memory/test_issue_10526_link_pipeline_test_targets_slice.py",
    "tests/unit/memory/test_issue_10526_link_provider_suite_targets_slice.py",
    "tests/unit/memory/test_issue_10526_link_relation_backed_structure_for_relat_slice.py",
    "tests/unit/memory/test_issue_10526_link_run_instance_dependencies_slice.py",
    "tests/unit/memory/test_issue_10526_link_runtime_evidence_support_slice.py",
    "tests/unit/memory/test_issue_10526_link_runtime_state_evidence_materials_slice.py",
    "tests/unit/memory/test_issue_10526_link_runtime_state_run_and_pipeline_slice.py",
    "tests/unit/memory/test_issue_10526_link_runtime_state_surface_slice.py",
    "tests/unit/memory/test_issue_10526_link_schema_field_definition_slice.py",
    "tests/unit/memory/test_issue_10526_link_source_backed_file_node_slice.py",
    "tests/unit/memory/test_issue_10526_link_source_backed_file_structure_slice.py",
    "tests/unit/memory/test_issue_10526_link_source_backed_node_structure_slice.py",
    "tests/unit/memory/test_issue_10526_link_workflow_job_dependencies_slice.py",
    "tests/unit/memory/test_issue_10526_link_workflow_run_targets_slice.py",
    "tests/unit/memory/test_issue_10526_live_queries_slice.py",
    "tests/unit/memory/test_issue_10526_mapping_io_slice.py",
    "tests/unit/memory/test_issue_10526_markdown_headings_slice.py",
    "tests/unit/memory/test_issue_10526_materialize_file_structure_slice.py",
    "tests/unit/memory/test_issue_10526_merge_field_validation_item_slice.py",
    "tests/unit/memory/test_issue_10526_merge_storage_layer_config_slice.py",
    "tests/unit/memory/test_issue_10526_method_surface_promotion_target_slice.py",
    "tests/unit/memory/test_issue_10526_normalization_evidence_batches_slice.py",
    "tests/unit/memory/test_issue_10526_normalization_evidence_statement_slice.py",
    "tests/unit/memory/test_issue_10526_normalization_evidence_update_payload_slice.py",
    "tests/unit/memory/test_issue_10526_normalization_statement_slice.py",
    "tests/unit/memory/test_issue_10526_normalize_docs_repo_reference_slice.py",
    "tests/unit/memory/test_issue_10526_override_target_classes_slice.py",
    "tests/unit/memory/test_issue_10526_package_topology_summary_specs_slice.py",
    "tests/unit/memory/test_issue_10526_pipeline_dashboard_config_slice.py",
    "tests/unit/memory/test_issue_10526_pipeline_normalization_targets_slice.py",
    "tests/unit/memory/test_issue_10526_pipeline_operational_context_slice.py",
    "tests/unit/memory/test_issue_10526_pipeline_operational_targets_config_slice.py",
    "tests/unit/memory/test_issue_10526_pipeline_source_config_artifact_slice.py",
    "tests/unit/memory/test_issue_10526_pipeline_test_context_slice.py",
    "tests/unit/memory/test_issue_10526_pipeline_test_indexes_slice.py",
    "tests/unit/memory/test_issue_10526_pipeline_test_ownership_path_slice.py",
    "tests/unit/memory/test_issue_10526_pipeline_test_payload_slice.py",
    "tests/unit/memory/test_issue_10526_pipeline_test_suite_name_slice.py",
    "tests/unit/memory/test_issue_10526_pipelinetestcontext_slice.py",
    "tests/unit/memory/test_issue_10526_policy_governance_targets_slice.py",
    "tests/unit/memory/test_issue_10526_policysurfacecontext_slice.py",
    "tests/unit/memory/test_issue_10526_populate_workflow_job_surface_slice.py",
    "tests/unit/memory/test_issue_10526_port_surfaces_slice.py",
    "tests/unit/memory/test_issue_10526_process_adapter_module_slice.py",
    "tests/unit/memory/test_issue_10526_process_adapter_package_slice.py",
    "tests/unit/memory/test_issue_10526_process_adapter_root_child_slice.py",
    "tests/unit/memory/test_issue_10526_process_workflow_job_slice.py",
    "tests/unit/memory/test_issue_10526_process_workflow_uses_step_slice.py",
    "tests/unit/memory/test_issue_10526_promotion_targets_from_payload_slice.py",
    "tests/unit/memory/test_issue_10526_provider_config_paths_slice.py",
    "tests/unit/memory/test_issue_10526_provider_config_properties_slice.py",
    "tests/unit/memory/test_issue_10526_provider_pipeline_index_entries_slice.py",
    "tests/unit/memory/test_issue_10526_provider_pipeline_index_key_slice.py",
    "tests/unit/memory/test_issue_10526_provider_regression_provider_target_slice.py",
    "tests/unit/memory/test_issue_10526_provider_regression_provider_targets_slice.py",
    "tests/unit/memory/test_issue_10526_provider_regression_suite_target_slice.py",
    "tests/unit/memory/test_issue_10526_provider_suite_provenance_slice.py",
    "tests/unit/memory/test_issue_10526_published_contract_artifact_paths_slice.py",
    "tests/unit/memory/test_issue_10526_python_paths_slice.py",
    "tests/unit/memory/test_issue_10526_register_contract_entry_slice.py",
    "tests/unit/memory/test_issue_10526_register_duplication_class_surface_slice.py",
    "tests/unit/memory/test_issue_10526_register_protocol_port_surface_slice.py",
    "tests/unit/memory/test_issue_10526_register_workflow_job_slice.py",
    "tests/unit/memory/test_issue_10526_relation_backed_file_structure_types_slice.py",
    "tests/unit/memory/test_issue_10526_relation_requirement_keys_slice.py",
    "tests/unit/memory/test_issue_10526_repo_zone_for_path_slice.py",
    "tests/unit/memory/test_issue_10526_resolved_base_classes_slice.py",
    "tests/unit/memory/test_issue_10526_retirement_analysis_context_slice.py",
    "tests/unit/memory/test_issue_10526_retirement_analysis_label_sets_slice.py",
    "tests/unit/memory/test_issue_10526_retirement_candidate_metrics_slice.py",
    "tests/unit/memory/test_issue_10526_retirement_marker_sets_slice.py",
    "tests/unit/memory/test_issue_10526_reusable_target_workflow_key_slice.py",
    "tests/unit/memory/test_issue_10526_run_impact_analysis_passes_slice.py",
    "tests/unit/memory/test_issue_10526_run_instance_doc_targets_slice.py",
    "tests/unit/memory/test_issue_10526_run_instance_properties_slice.py",
    "tests/unit/memory/test_issue_10526_runtime_evidence_definitions_slice.py",
    "tests/unit/memory/test_issue_10526_runtime_evidence_storage_refs_slice.py",
    "tests/unit/memory/test_issue_10526_runtime_state_artifact_targets_slice.py",
    "tests/unit/memory/test_issue_10526_runtime_state_properties_slice.py",
    "tests/unit/memory/test_issue_10526_score_family_slice.py",
    "tests/unit/memory/test_issue_10526_selected_alert_target_groups_slice.py",
    "tests/unit/memory/test_issue_10526_shard_filters_slice.py",
    "tests/unit/memory/test_issue_10526_should_emit_complexity_candidate_slice.py",
    "tests/unit/memory/test_issue_10526_skip_entity_storage_layer_slice.py",
    "tests/unit/memory/test_issue_10526_snapshot_filters_slice.py",
    "tests/unit/memory/test_issue_10526_snapshot_relation_requirements_slice.py",
    "tests/unit/memory/test_issue_10526_snapshot_required_labels_slice.py",
    "tests/unit/memory/test_issue_10526_snapshot_support_specs_slice.py",
    "tests/unit/memory/test_issue_10526_snapshotrelationindex_slice.py",
    "tests/unit/memory/test_issue_10526_sorted_governance_targets_slice.py",
    "tests/unit/memory/test_issue_10526_sorted_provider_surface_nodes_slice.py",
    "tests/unit/memory/test_issue_10526_source_backed_path_kind_slice.py",
    "tests/unit/memory/test_issue_10526_storage_surface_format_slice.py",
    "tests/unit/memory/test_issue_10526_storage_surface_state_slice.py",
    "tests/unit/memory/test_issue_10526_support_storage_surface_slice.py",
    "tests/unit/memory/test_issue_10526_sync_run_id_slice.py",
    "tests/unit/memory/test_issue_10526_t_slice.py",
    "tests/unit/memory/test_issue_10526_test_artifact_key_slice.py",
    "tests/unit/memory/test_issue_10526_test_suite_name_slice.py",
    "tests/unit/memory/test_issue_10526_walk_repo_zone_file_structure_slice.py",
    "tests/unit/memory/test_issue_10526_walk_repo_zone_root_slice.py",
    "tests/unit/memory/test_issue_10526_workflow_environment_mapping_name_slice.py",
    "tests/unit/memory/test_issue_10526_workflow_family_rules_slice.py",
    "tests/unit/memory/test_issue_10526_workflow_graph_files_slice.py",
    "tests/unit/memory/test_issue_10526_workflow_job_dependency_ids_slice.py",
    "tests/unit/memory/test_issue_10526_workflow_matrix_axis_values_slice.py",
    "tests/unit/memory/test_issue_10526_workflow_matrix_payload_slice.py",
    "tests/unit/memory/test_issue_10526_workflow_module_script_targets_slice.py",
    "tests/unit/memory/test_issue_10526_workflow_output_expression_slice.py",
    "tests/unit/memory/test_lifecycle.py",
    MEMORY_MCP_SCOPE_TEST,
    "tests/unit/memory/test_mcp_server.py",
    "tests/unit/memory/test_memory_acl.py",
    "tests/unit/memory/test_migrations.py",
    "tests/unit/memory/test_mutation_ledger.py",
    "tests/unit/memory/test_namespace.py",
    "tests/unit/memory/test_navigation_seed.py",
    "tests/unit/memory/test_neo4j_connection_credentials.py",
    "tests/unit/memory/test_notes_workflow.py",
    "tests/unit/memory/test_persistence_mode.py",
    "tests/unit/memory/test_precedence.py",
    "tests/unit/memory/test_proof_gate.py",
    "tests/unit/memory/test_query_facade.py",
    "tests/unit/memory/test_query_layer_ownership.py",
    "tests/unit/memory/test_query_partial_retrieval.py",
    "tests/unit/memory/test_rag_filters.py",
    "tests/unit/memory/test_rag_generated_exclusions.py",
    MEMORY_RAG_INDEXING_TEST,
    "tests/unit/memory/test_rag_validation.py",
    "tests/unit/memory/test_record_envelope.py",
    "tests/unit/memory/test_registry.py",
    "tests/unit/memory/test_retention_enforcement.py",
    "tests/unit/memory/test_review_curated.py",
    "tests/unit/memory/test_secret_fingerprint_helpers.py",
    "tests/unit/memory/test_security.py",
    "tests/unit/memory/test_sync_pkg_explicit_reexports.py",
    "tests/unit/memory/test_tooling.py",
    "tests/unit/memory/test_user_memory.py",
    "tests/unit/memory/test_validate.py",
    "tests/unit/memory/test_vendor_memory_registry.py",
)


_RF217_TESTS = (
    "tests/contract/test_taxonomy_profile_binding.py",
    "tests/unit/iuphar_target_class/test_taxonomy_profile.py",
)

_RF220_READBACK = "tests/contract/test_taxonomy_cohort_readback.py"
_RF220_TESTS = (
    _RF220_READBACK,
    "tests/unit/iuphar_target_class/test_taxonomy_cohort_profile.py",
)

AFFECTED_TESTS_BY_PATH: dict[str, tuple[str, ...]] = {
    ".agents/setup": (AMP_ORB_SETUP_TEST, PUBLIC_FETCH_TEST),
    **dict.fromkeys(
        (
            ".agents/skills/source-command-post-change/SKILL.md",
            ".agents/skills/source-command-pre-commit/SKILL.md",
            ".agents/skills/source-command-qodo-sync/SKILL.md",
            ".agents/skills/source-command-review/SKILL.md",
        ),
        (
            CURSOR_SKILL_SYNC_TEST,
            GITIGNORE_SECRET_AND_AGENTS_POLICY_TEST,
            TECH_DEBT_5847_5852_CLOSEOUT_TEST,
        ),
    ),
    ".amp/settings.json": (
        AMP_ORB_SETUP_TEST,
        PUBLIC_FETCH_TEST,
        "tests/unit/repo_backed/scripts/ai/mcp/test_memory_persistence_mode.py",
    ),
    ".agents/resume": (AMP_ORB_SETUP_TEST,),
    "scripts/ai/mcp/amp_memory_wrapper.sh": (
        "tests/unit/repo_backed/scripts/ai/mcp/test_memory_persistence_mode.py",
        MEMORY_MCP_SCOPE_TEST,
    ),
    **dict.fromkeys(
        (
            "scripts/ai/mcp/public_fetch_wrapper.sh",
            "scripts/ai/mcp/setup_public_fetch.sh",
            "scripts/ai/mcp/support/public_fetch_stdio.py",
            "scripts/ai/mcp/support/public_fetch_transport.py",
            "scripts/ai/mcp/support/public_fetch_runtime.py",
            "scripts/ai/mcp/support/public-fetch-runtime-profiles.json",
            "scripts/ai/mcp/support/public-fetch-requirements.in",
            "scripts/ai/mcp/support/public-fetch-requirements.txt",
            "tests/fixtures/mcp/public-fetch-catalogue.json",
            "tests/fixtures/mcp/FETCH_LICENSE",
        ),
        (PUBLIC_FETCH_TEST,),
    ),
    "docs/05-operations/runbooks/amp-orbs.md": (
        AMP_ORB_SETUP_TEST,
        PUBLIC_FETCH_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/05-operations/runbooks/dashboard-adaptive-profile-duplicate-runs.md": (
        "tests/unit/scripts/engineering/ci/test_duplicate_run_coverage.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "configs/quality/root_hygiene_review_registry.yaml": (
        ROOT_HYGIENE_REVIEW_REGISTRY_TEST,
        "tests/unit/scripts/repo/test_check_root_hygiene_review_registry.py",
    ),
    "docs/01-requirements/DASHBOARD_REQUIREMENTS.md": (
        DASHBOARD_OPERATOR_READABILITY_TEST,
        DASHBOARD_FIRST_WINDOW_NOSCROLL_TEST,
        "tests/integration/test_dashboard_design_consistency.py",
    ),
    "docs/01-requirements/REQUIREMENTS.md": (
        REQUIREMENTS_TRACEABILITY_CATALOG_TEST,
        "tests/architecture/test_docs_version_sync.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/01-requirements/traceability/requirements-traceability-crosswalk.md": (
        REQUIREMENTS_TRACEABILITY_CATALOG_TEST,
        "tests/architecture/test_documentation_audit_remediation.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/00-project/ai/prompts/fragments/project-requirements-audit.md": (
        REQUIREMENTS_TRACEABILITY_CATALOG_TEST,
        "tests/unit/scripts/ai/test_prompt_library.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/01-requirements/traceability/requirements-traceability-crosswalk.csv": (
        REQUIREMENTS_TRACEABILITY_CATALOG_TEST,
        "tests/architecture/test_documentation_audit_remediation.py",
    ),
    "docs/01-requirements/traceability/iuphar-ex012-execution-evidence.md": (
        IUPHAR_EXTENDED_CONTRACT_TEST,
        GOLD_SCHEMA_SNAPSHOT_TEST,
        "tests/integration/config/test_contract_registry_active_surface_coverage.py",
        "tests/integration/composite/test_target_versioned_gold_bootstrap.py",
        "tests/architecture/test_gold_strict_validation_policy.py",
        IUPHAR_EXTENDED_REFERENCE_RESOLUTION_TEST,
        IUPHAR_REFERENCE_CATALOG_CONTRACT_TEST,
        "tests/unit/iuphar_target_class/test_ex012_self_review_qualification.py",
    ),
    "docs/03-guides/dq-configuration.md": (
        "tests/architecture/test_documentation_residual_keyword_guards.py",
        "tests/architecture/test_tech_debt_issue_6038_governance_taxonomy.py",
        "tests/unit/infrastructure/config/test_dq_config_loader.py",
        "tests/unit/infrastructure/config/test_pipeline_config_loader_extended.py",
    ),
    "docs/03-guides/metrics-monitoring.md": (
        OBSERVABILITY_DOCS_DRIFT_TEST,
        "tests/unit/infrastructure/observability/test_prometheus_metadata_contract.py",
    ),
    "docs/04-reference/contracts/observability.md": (
        OBSERVABILITY_DOCS_DRIFT_TEST,
        "tests/architecture/test_observability_docs_sync.py",
    ),
    "docs/03-guides/workflows.md": (
        "tests/architecture/test_workflow_cli_running_boundaries.py",
    ),
    **dict.fromkeys(
        (
            "docs/04-reference/pipelines/chembl/03-molecule-spec.md",
            "tests/snapshots/pipeline_configs.json",
        ),
        (
            "tests/architecture/test_config_golden_master.py",
            "tests/unit/infrastructure/config/test_filter_config_loader.py",
        ),
    ),
    "docs/04-reference/observability/metrics-catalog.md": (
        OBSERVABILITY_DOCS_DRIFT_TEST,
        "tests/unit/infrastructure/observability/test_prometheus_metric_registries.py",
    ),
    **dict.fromkeys(
        (
            "tests/fixtures/golden/observability/prometheus_counter_registry.json",
            "tests/fixtures/golden/observability/prometheus_histogram_registry.json",
            "tests/fixtures/golden/observability/prometheus_metric_inventory.json",
        ),
        (
            "tests/unit/infrastructure/observability/test_metrics_golden.py",
            "tests/unit/infrastructure/observability/test_prometheus_metric_registries.py",
        ),
    ),
    ".gitattributes": (
        HOOK_RECEIPTS_TEST,
        "tests/architecture/test_config_discrepancy_report_drift.py",
        TECH_DEBT_5847_5852_CLOSEOUT_TEST,
    ),
    **dict.fromkeys(
        (
            "docs/03-guides/dashboards/contracts/design-consistency.yaml",
            "docs/03-guides/dashboards/contracts/layout-budgets.yaml",
            "docs/03-guides/dashboards/contracts/navigation-links.yaml",
            "tests/integration/_dashboard_design_consistency.py",
            "tests/integration/_dashboard_layout_budgets.py",
            "scripts/ops/observability/grafana/_audit_presentation.py",
            "scripts/ops/observability/grafana/_incident_explanations.py",
            "scripts/ops/observability/grafana/_overview_global_alerts.py",
            "scripts/ops/observability/grafana/_overview_identity.py",
        ),
        DASHBOARD_LAYOUT_CONTRACT_TESTS,
    ),
    "docs/03-guides/dashboards/contracts/run-explorer-http-catalog.yaml": (
        DOCUMENTATION_SYNC_TEST,
        GRAFANA_SELECTOR_CONTRACT_TEST,
        GRAFANA_VARIABLE_REFERENCE_TEST,
        "tests/integration/test_run_explorer_request_fixtures.py",
    ),
    "grafana/service-dashboards/prometheus-stats.json": (
        "tests/unit/scripts/test_generate_dashboard_content_contract.py",
        GRAFANA_DASHBOARD_PROVISIONING_TEST,
    ),
    **dict.fromkeys(
        (
            "grafana/plugins/bioetl-compactchrome-app/module.js",
            "grafana/plugins/bioetl-compactchrome-app/plugin.json",
            "grafana/provisioning/plugins/bioetl-compactchrome.yaml",
        ),
        (
            "tests/integration/test_grafana_compact_chrome.py",
            GRAFANA_DATASOURCE_PROVISIONING_TEST,
        ),
    ),
    "scripts/engineering/repo/scoped_checks.py": (
        SCOPED_CHECKS_TEST,
        "tests/unit/scripts/repo/test_scoped_checks_cache.py",
        HOOK_RECEIPTS_TEST,
    ),
    "scripts/engineering/dev/pretest_guardrails.ps1": (SCOPED_CHECKS_TEST,),
    "scripts/engineering/dev/run_pytest.sh": (
        "tests/architecture/test_pytest_wrapper_policy.py",
        "tests/architecture/test_test_capabilities_contract.py",
    ),
    "scripts/engineering/dev/setup_bioetl_wsl.ps1": (
        "tests/unit/scripts/test_wsl_uv_install_integrity.py",
    ),
    "scripts/engineering/dev/setup_env_windows.ps1": (
        "tests/unit/scripts/test_zed_env_doctor.py",
        "tests/unit/repo_backed/scripts/engineering/dev/test_environment_reproducibility.py",
    ),
    "scripts/engineering/dev/setup_env_wsl.sh": (
        "tests/unit/repo_backed/scripts/engineering/dev/test_setup_env_wsl_branches.py",
    ),
    "configs/README.md": (
        CONFIG_VALIDATION_SURFACE_TEST,
        DOCUMENTATION_SYNC_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "scripts/engineering/dev/README.md": (
        "tests/integration/ide/test_zed_portability.py",
        ZED_WORKSPACE_CONFIG_TEST,
        SCRIPTS_INVENTORY_MANIFEST_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/05-operations/runbooks/scoped-post-change-checks.md": (
        SCOPED_CHECKS_TEST,
        HOOK_RECEIPTS_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/05-operations/runbooks/mcp-scoped-recovery.md": (
        "tests/unit/scripts/test_converter_snapshot.py",
        "tests/unit/scripts/test_mcp_native_session.py",
        "tests/unit/scripts/test_native_mcp_local_routes.py",
        "tests/unit/scripts/test_memory_versions.py",
        "tests/unit/scripts/test_memory_reconciliation.py",
        "tests/unit/scripts/test_safe_markdownify_client.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/05-operations/runbooks/ai-closeout-wrapper.md": (
        "tests/unit/scripts/repo/test_closeout_runtime.py",
        "tests/unit/scripts/repo/test_closeout_git_safety.py",
        PROOF_OR_STOP_TEST,
        "tests/architecture/test_proof_or_stop_contract.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    **dict.fromkeys(
        (
            "docs/04-reference/contracts/proof-or-stop-evidence.md",
            "reports/quality/proof-or-stop/ai-runtime-46427947647-1/bundle.json",
            "reports/quality/proof-or-stop/ai-runtime-46427947647-1/plan.json",
            "reports/quality/proof-or-stop/ai-runtime-46427947647-1/verification.json",
            "reports/quality/proof-or-stop/rf005-13498/acceptance.json",
        ),
        (
            PROOF_OR_STOP_TEST,
            "tests/architecture/test_proof_or_stop_contract.py",
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    **dict.fromkeys(
        (
            "src/memory/artifact_readiness.py",
            "src/memory/graph/importers/expanded_json.py",
            "src/memory/graph/query.py",
            "src/memory/graph/sync_pkg/complexity_marker_buckets.py",
            "src/memory/graph/sync_pkg/git_history.py",
            "src/memory/graph/sync_pkg/int_node_property.py",
            "src/memory/graph/sync_pkg/merge_field_validation_item.py",
            "src/memory/graph/sync_pkg/neo4j_statements.py",
            "src/memory/graph/sync_pkg/python_paths.py",
            "src/memory/graph/sync_pkg/relation_requirement_keys.py",
            "src/memory/graph/sync_pkg/storage_surface_state.py",
            "src/memory/graph/sync_pkg/transport.py",
            "src/memory/graph/sync_pkg/workflow_output_expression.py",
            "src/memory/handoff.py",
            "src/memory/proof_ci.py",
            "src/memory/proof_cli.py",
            "src/memory/query.py",
            "src/memory/rag/_validation_checks.py",
            "src/memory/rag/_validation_model.py",
            "src/memory/rag/filters.py",
            "src/memory/rag/retrieval.py",
            "src/memory/rag/validation.py",
            "src/memory/tooling/promote_note.py",
            "src/memory/tooling/prune.py",
            "src/memory/tooling/workflow.py",
            "src/memory/validation.py",
            "src/memory/README.md",
            "src/memory/catalog/memory_registry.yaml",
            "src/memory/catalog/placement_rules.yaml",
            "src/memory/curated/archive/lessons/docker-desktop-wsl-stability-32gib.md",
            "src/memory/curated/archive/lessons/run-reports-and-governance-hash-refresh.md",
            "src/memory/curated/domain_knowledge/task-aware-retrieval-profiles.md",
            "src/memory/curated/incidents/sonar-nosonar.md",
            "src/memory/curated/lessons/docker-desktop-wsl-stability-32gib.md",
            "src/memory/curated/lessons/promote-only-repeatable-knowledge.md",
            "src/memory/curated/lessons/run-reports-and-governance-hash-refresh.md",
            "src/memory/policy/exclusions.yaml",
            "src/memory/tooling/navigation_seed.py",
        ),
        MEMORY_BASELINE_TEST_TARGETS,
    ),
    **dict.fromkeys(
        (
            ".github/workflows/rf002-toolkit-pilot.yml",
            ".github/tooling/rf002/build.txt",
            ".github/tooling/rf002/test.txt",
            ".github/tooling/rf002/evidence.txt",
        ),
        (
            EXTERNAL_TOOLKIT_CONTEXT_TEST,
            GITHUB_ACTIONS_RUNTIME_POLICY_TEST,
            "tests/architecture/test_workflow_yaml_syntax.py",
        ),
    ),
    "src/bioetl_engineering/context.py": (
        EXTERNAL_TOOLKIT_CONTEXT_TEST,
        "tests/unit/scripts/engineering/common/test_repo_paths.py",
    ),
    "src/bioetl_engineering/toolchain_identity.py": (TOOLCHAIN_IDENTITY_TEST,),
    "configs/quality/engineering_release_set.json": (TOOLCHAIN_IDENTITY_TEST,),
    "src/memory/graph/build_expanded.py": (
        "tests/unit/memory/graph/test_build_expanded.py",
        "tests/unit/memory/graph/importers/test_expanded_json.py",
        "tests/unit/memory/test_graph_relation_importer.py",
    ),
    "src/memory/fs_confine.py": (
        "tests/security/test_memory_path_confinement.py",
        EXTERNAL_TOOLKIT_CONTEXT_TEST,
    ),
    "src/memory/proof.py": (
        PROOF_OR_STOP_TEST,
        TOOLCHAIN_IDENTITY_TEST,
        "tests/unit/scripts/repo/test_closeout_git_safety.py",
        "tests/unit/scripts/repo/test_closeout_runtime.py",
    ),
    "docs/00-project/ai/agents/README.md": (
        "tests/architecture/test_ai_runtime_governance_links.py",
        "tests/architecture/test_runtime_agent_docs_drift.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "scripts/engineering/repo/process_supervisor.py": (
        "tests/unit/scripts/repo/test_process_deadline.py",
        HOOK_INSTALLATION_TEST,
        "tests/unit/scripts/test_offline_precommit.py",
    ),
    "README.md": (
        "tests/architecture/test_documentation_sync.py",
        "tests/architecture/test_docs_root_surface_governance_alignment.py",
        HOOK_INSTALLATION_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/05-operations/runbooks/owned-git-hooks.md": (
        HOOK_INSTALLATION_TEST,
        "tests/unit/scripts/test_offline_precommit.py",
        "tests/unit/scripts/repo/test_process_deadline.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "scripts/ops/launchers/codex/setup_plugins.sh": (
        "tests/architecture/test_ops_ai_setup_scripts.py",
        HOOK_INSTALLATION_TEST,
    ),
    ".devin/config.json": (
        CODEX_NATIVE_RUNTIME_TEST,
        "tests/architecture/test_dev_setup_copilot_codex_mcp_consolidation.py",
        "tests/architecture/test_runtime_orchestration_surfaces.py",
    ),
    "scripts/engineering/repo/check_no_partial_tree.py": (
        NO_PARTIAL_TREE_TEST,
        "tests/unit/repo_backed/scripts/engineering/ci/test_presubmit_gate.py",
    ),
    "docs/05-operations/runbooks/full-tree-guard.md": (NO_PARTIAL_TREE_TEST,),
    ".github/workflows/no-partial-tree-commits.yml": (
        NO_PARTIAL_TREE_TEST,
        GITHUB_ACTIONS_RUNTIME_POLICY_TEST,
    ),
    **dict.fromkeys(
        (
            "src/iuphar_target_class/other_protein_review.py",
            "src/iuphar_target_class/other_protein_groups.py",
            "tests/integration/composite/other_protein_group_controls.json",
        ),
        (OTHER_PROTEIN_GROUP_READBACK_TEST,),
    ),
    **dict.fromkeys(
        (
            "src/iuphar_target_class/subclass_review.py",
            "src/iuphar_target_class/subclass_replay.py",
            "configs/reference/iuphar/v37-subclasses-offline/enzymes.csv",
            "configs/reference/iuphar/v37-subclasses-offline/other-proteins.csv",
            "configs/reference/iuphar/v37-subclasses-offline/proteins.json",
        ),
        (
            "tests/unit/iuphar_target_class/test_subclass_review.py",
            _TARGET_EC_INTEGRATION_TEST,
            OTHER_PROTEIN_GROUP_READBACK_TEST,
        ),
    ),
    "src/iuphar_target_class/receptor_groups.py": (
        "tests/unit/iuphar_target_class/test_receptor_groups.py",
        COMPOSITE_TARGET_POST_JOIN_TEST,
    ),
    "src/iuphar_target_class/transporter_groups.py": (
        "tests/unit/iuphar_target_class/test_transporter_groups.py",
        COMPOSITE_TARGET_POST_JOIN_TEST,
    ),
    "src/iuphar_target_class/subclass_locals.py": (
        "tests/unit/infrastructure/adapters/iuphar/test_subclass_locals_phases_2_5.py",
        COMPOSITE_TARGET_POST_JOIN_TEST,
    ),
    "src/iuphar_target_class/__init__.py": (IUPHAR_STAGE0_TEST,),
    "src/iuphar_target_class/enzyme_subclasses.py": (
        "tests/unit/iuphar_target_class/test_enzyme_subclasses.py",
        _TARGET_EC_INTEGRATION_TEST,
    ),
    "src/iuphar_target_class/reviewed_enzyme_evidence.py": (
        "tests/unit/iuphar_target_class/test_reviewed_enzyme_evidence.py",
        _TARGET_EC_INTEGRATION_TEST,
    ),
    "src/bioetl/infrastructure/adapters/iuphar/reviewed_enzyme_sources.py": (
        "tests/unit/iuphar_target_class/test_reviewed_enzyme_evidence.py",
        _TARGET_EC_INTEGRATION_TEST,
    ),
    "configs/contracts/chembl/target.yaml": (
        CONTRACT_REGISTRY_ACTIVE_SURFACE_TEST,
        _TARGET_EC_CONTRACT_TEST,
        _TARGET_CLASSIFICATION_RUNTIME_TEST,
    ),
    "src/iuphar_target_class/ec_reconciliation.py": (
        _TARGET_EC_INTEGRATION_TEST,
        "tests/unit/infrastructure/adapters/iuphar/test_target_classification.py",
        COMPOSITE_TARGET_POST_JOIN_TEST,
    ),
    "src/iuphar_target_class/ec_carryover_audit.py": (
        "tests/unit/iuphar_target_class/test_ec_carryover_audit.py",
    ),
    "src/iuphar_target_class/enzyme_activity_audit.py": (
        PROTEIN_ACTIVITY_TEST,
        "tests/contract/test_enzyme_activity_cohort.py",
        "tests/unit/iuphar_target_class/test_enzyme_activity_audit.py",
    ),
    "src/iuphar_target_class/enzyme_activity_cases.py": (
        "tests/unit/iuphar_target_class/test_enzyme_activity_audit.py",
    ),
    "src/bioetl/domain/schemas/chembl/_target_model_factories.py": (
        GOLD_SCHEMA_SNAPSHOT_TEST,
        _TARGET_EC_CONTRACT_TEST,
    ),
    "src/bioetl/domain/contracts/gold/_chembl_target_contract_versions.py": (
        GOLD_SCHEMA_SNAPSHOT_TEST,
        _TARGET_EC_CONTRACT_TEST,
    ),
    "src/bioetl/application/composite/helpers/target_ec_sources.py": (
        COMPOSITE_TARGET_POST_JOIN_TEST,
        _TARGET_EC_INTEGRATION_TEST,
    ),
    "src/bioetl/application/composite/helpers/target_composite_lineage.py": (
        "tests/unit/composition/test_target_silver_materialization.py",
    ),
    "src/bioetl/infrastructure/adapters/iuphar/_ec_source.py": (
        _TARGET_EC_INTEGRATION_TEST,
        _TARGET_EC_CONTRACT_TEST,
        IUPHAR_EC_SOURCE_REPLAY_TEST,
    ),
    "src/bioetl/domain/normalization/target_ec_tokens.py": (
        _TARGET_EC_INTEGRATION_TEST,
        _TARGET_EC_CONTRACT_TEST,
    ),
    "src/bioetl/domain/normalization/target_ec_decision.py": (
        _TARGET_EC_INTEGRATION_TEST,
        _TARGET_EC_CONTRACT_TEST,
        IUPHAR_EC_SOURCE_REPLAY_TEST,
    ),
    "src/bioetl/infrastructure/adapters/iuphar/ec_projection.py": (
        _TARGET_EC_INTEGRATION_TEST,
        _TARGET_EC_CONTRACT_TEST,
        IUPHAR_EC_SOURCE_REPLAY_TEST,
    ),
    "src/bioetl/infrastructure/adapters/iuphar/ec_source_replay.py": (
        IUPHAR_EC_SOURCE_REPLAY_TEST,
        "tests/contract/test_target_effective_enzyme_subclass.py",
    ),
    "src/bioetl/domain/contracts/gold/composite_target_v150.py": (
        _TARGET_EC_INTEGRATION_TEST,
        _TARGET_EC_CONTRACT_TEST,
    ),
    "docs/04-reference/contracts/gold/composite_target_v1.5.json": (
        _TARGET_EC_INTEGRATION_TEST,
        _TARGET_EC_CONTRACT_TEST,
    ),
    "docs/04-reference/contracts/gold/chembl_target_v3.5.json": (
        _TARGET_EC_INTEGRATION_TEST,
        _TARGET_EC_CONTRACT_TEST,
    ),
    **dict.fromkeys(
        (
            "docs/04-reference/contracts/gold/chembl_target_v3.6.json",
            "docs/04-reference/contracts/gold/composite_target_v1.6.json",
        ),
        (
            GOLD_SCHEMA_CONTRACTS_TEST,
            "tests/contract/test_target_effective_enzyme_subclass.py",
            _TARGET_EC_INTEGRATION_TEST,
        ),
    ),
    **dict.fromkeys(
        (
            "docs/04-reference/contracts/gold/chembl_target_v3.7.json",
            "docs/04-reference/contracts/gold/composite_target_v1.7.json",
        ),
        (
            GOLD_SCHEMA_CONTRACTS_TEST,
            _TARGET_EFFECTIVE_SUBCLASS_TEST,
            _TARGET_EC_INTEGRATION_TEST,
        ),
    ),
    **dict.fromkeys(
        (
            "docs/04-reference/contracts/gold/chembl_target_v4.0.json",
            "docs/04-reference/contracts/gold/composite_target_v2.0.json",
        ),
        (
            GOLD_SCHEMA_CONTRACTS_TEST,
            "tests/contract/test_target_effective_subclass_v40.py",
            _TARGET_EC_INTEGRATION_TEST,
        ),
    ),
    **dict.fromkeys(
        (
            "src/bioetl/application/composite/helpers/candidate_cascade_features.py",
            "src/bioetl/domain/contracts/gold/composite_target_v200.py",
            "src/bioetl/domain/normalization/target_channel_priority.py",
            "src/bioetl/infrastructure/adapters/iuphar/adapter_subclass_fields.py",
            "src/bioetl/infrastructure/adapters/iuphar/channel_priority_projection.py",
            "tests/fixtures/iuphar/target-classification-rf117/channel-priority-four.json",
        ),
        (_RF117_COMPOSITE_CHANNEL_PRIORITY_TEST,),
    ),
    "src/bioetl/domain/normalization/target_reviewed_accession_alias.py": (
        _RF117_COMPOSITE_CHANNEL_PRIORITY_TEST,
        "tests/unit/application/composite/test_target_classification_bundle_13524.py",
    ),
    "src/bioetl/domain/normalization/target_cascade_validation.py": (
        "tests/unit/domain/normalization/test_target_cascade_qualified_scope.py",
        "tests/unit/iuphar_target_class/test_candidate_cascade_runtime.py",
    ),
    "tests/fixtures/iuphar/target-classification-rf117/cascade-qualified-two.json": (
        "tests/unit/domain/normalization/test_target_cascade_qualified_scope.py",
    ),
    "src/bioetl/domain/normalization/target_subclass_decision.py": (
        COMPOSITE_TARGET_POST_JOIN_TEST,
    ),
    "src/bioetl/infrastructure/adapters/iuphar/subclass_projection.py": (
        COMPOSITE_TARGET_POST_JOIN_TEST,
    ),
    "src/bioetl/domain/contracts/gold/composite_target_v140.py": (
        COMPOSITE_TARGET_POST_JOIN_TEST,
    ),
    "docs/04-reference/contracts/gold/composite_target_v1.4.json": (
        COMPOSITE_TARGET_POST_JOIN_TEST,
    ),
    "docs/04-reference/contracts/gold/chembl_target_v3.4.json": (
        COMPOSITE_TARGET_POST_JOIN_TEST,
    ),
    "src/iuphar_target_class/protein_family_axis.py": (PROTEIN_FAMILY_AXIS_TEST,),
    "src/iuphar_target_class/protein_activity.py": (PROTEIN_ACTIVITY_TEST,),
    "src/iuphar_target_class/molecular_function.py": (MOLECULAR_FUNCTION_TEST,),
    "src/iuphar_target_class/family_candidates.py": (
        "tests/unit/iuphar_target_class/test_family_candidates.py",
    ),
    **dict.fromkeys(
        (
            "src/iuphar_target_class/gold_cohort.py",
            "src/iuphar_target_class/gold_cohort_catalog.py",
            "src/iuphar_target_class/gold_cohort_rules.py",
            "src/iuphar_target_class/gold_cohort_source.py",
        ),
        IUPHAR_GOLD_COHORT_TESTS,
    ),
    "src/iuphar_target_class/semantics.py": (
        IUPHAR_SEMANTICS_RF001_TEST,
        IUPHAR_POLICY_TEST,
        "tests/unit/iuphar_target_class/test_rf000_target_classification.py",
    ),
    "src/iuphar_target_class/rf211_taxonomy_inventory.py": (
        _RF211_TAXONOMY_INVENTORY_TEST,
    ),
    _RF211_TAXONOMY_INVENTORY_TEST: (_RF211_TAXONOMY_INVENTORY_TEST,),
    "src/iuphar_target_class/identifier_roles.py": (
        IUPHAR_IDENTIFIER_ROLES_RF002_TEST,
        IUPHAR_POLICY_TEST,
        IUPHAR_ADAPTER_CLASSIFICATION_TEST,
        "tests/unit/iuphar_target_class/test_identifier_roles_extended.py",
    ),
    **dict.fromkeys(
        (
            "docs/04-reference/pipelines/chembl/04-target-spec.md",
            "docs/04-reference/pipelines/chembl/16-iuphar-target-classification-semantics.md",
        ),
        (
            IUPHAR_SEMANTICS_RF001_TEST,
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    "docs/04-reference/pipelines/chembl/17-iuphar-uniprot-identifier-roles.md": (
        IUPHAR_IDENTIFIER_ROLES_RF002_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/04-reference/pipelines/chembl/11-target-protein-classification-spec.md": (
        "tests/unit/composition/providers/test_chembl_target_protein_classification_data_source.py",
        "tests/unit/composition/providers/test_registration_data_sources.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    **dict.fromkeys(
        (
            "src/iuphar_target_class/policy.py",
            "data/iuphar_target_class/policy/policy.json",
        ),
        (IUPHAR_POLICY_TEST, IUPHAR_IDENTIFIER_ROLES_RF002_TEST),
    ),
    **dict.fromkeys(
        (
            "docs/00-project/ai/agents/guides/SKILL_EFFICIENCY_PROTOCOL.md",
            "docs/reports/generated/skill-efficiency-source-comparison.json",
        ),
        (
            "tests/unit/scripts/test_codex_efficiency_baseline.py",
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    "configs/quality/agent_guard_budget_surfaces.json": (
        "tests/unit/scripts/repo/test_budget_guard.py",
    ),
    **dict.fromkeys(
        (
            "scripts/ai/codex/README.md",
            "scripts/ai/codex/run-codex.ps1",
            "scripts/ai/codex/run-codex.sh",
        ),
        (
            CODEX_NATIVE_RUNTIME_TEST,
            "tests/architecture/test_codex_launcher_bootstrap.py",
            "tests/unit/scripts/test_mcp_routes.py",
            "tests/unit/scripts/test_mcp_readiness.py",
            "tests/unit/scripts/ops/test_codex_exec_env_filter.py",
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    **dict.fromkeys(
        (
            "AGENTS.md",
            "docs/00-project/ai/agents/policy/POST_CHANGE_VALIDATION.md",
            "docs/00-project/ai/agents/guides/grok-operator-runbook.md",
            "docs/00-project/ai/prompts/library/session/bootstrap.md",
            "docs/03-guides/development/pycharm-setup.md",
            "docs/03-guides/github-workflow-diagrams.md",
            "docs/05-operations/runbooks/ai-rules-loading.md",
        ),
        (
            CODEX_TASK_ROUTING_TEST,
            RUNTIME_AGENT_DOCS_DRIFT_TEST,
            CODEX_NATIVE_RUNTIME_TEST,
            JUNIE_RUNTIME_CI_TEST,
            GITIGNORE_SECRET_AND_AGENTS_POLICY_TEST,
            TECH_DEBT_ISSUE_6038_GOVERNANCE_TAXONOMY_TEST,
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    "docs/00-project/ai/agents/guides/CODEX_TASK_ROUTING.md": (
        CODEX_TASK_ROUTING_TEST,
        AI_RUNTIME_GOVERNANCE_LINKS_TEST,
        RUNTIME_AGENT_DOCS_DRIFT_TEST,
    ),
    "docs/00-project/ai/memory/agent-memory.md": (
        AI_MEMORY_PROGRAM_TEST,
        CODEX_TASK_ROUTING_TEST,
        RUNTIME_AGENT_DOCS_DRIFT_TEST,
    ),
    "scripts/memory/run_workflow.sh": (
        AI_MEMORY_PROGRAM_TEST,
        "tests/integration/memory/test_workflow_tooling.py",
    ),
    "src/iuphar_target_class/models.py": (
        "tests/unit/iuphar_target_class/test_normalization.py",
        IUPHAR_EXTENDED_IDENTITY_INPUTS_TEST,
        "tests/unit/iuphar_target_class/test_extended_model_contract.py",
    ),
    "src/iuphar_target_class/normalization.py": (
        "tests/unit/iuphar_target_class/test_normalization.py",
        IUPHAR_EXTENDED_IDENTITY_INPUTS_TEST,
        IUPHAR_EXTENDED_INPUT_ISOLATION_TEST,
    ),
    "src/iuphar_target_class/identifier_normalization.py": (
        "tests/unit/iuphar_target_class/test_extended_identifier_normalization.py",
        IUPHAR_EXTENDED_IDENTITY_INPUTS_TEST,
        IUPHAR_GENE_NAME_CASEFOLD_TEST,
        IUPHAR_HGNC_NAME_CASEFOLD_TEST,
    ),
    "src/iuphar_target_class/identity_channels.py": (
        IUPHAR_EXTENDED_IDENTITY_INPUTS_TEST,
        IUPHAR_EXTENDED_INPUT_ISOLATION_TEST,
        IUPHAR_HGNC_NAME_CASEFOLD_TEST,
        IUPHAR_EX004_CLOSING_EVIDENCE_TEST,
        IUPHAR_EX004_CLOSING_PASSPORT_TEST,
    ),
    "tests/unit/iuphar_target_class/test_ex004_closing_evidence.py": (
        IUPHAR_EX004_CLOSING_EVIDENCE_TEST,
        IUPHAR_EX004_CLOSING_PASSPORT_TEST,
    ),
    "tests/unit/iuphar_target_class/test_ex004_closing_passport.py": (
        IUPHAR_EX004_CLOSING_PASSPORT_TEST,
    ),
    "tests/unit/iuphar_target_class/test_ex002_closing_evidence.py": (
        IUPHAR_EX002_CLOSING_EVIDENCE_TEST,
        IUPHAR_EX002_CLOSING_PASSPORT_TEST,
    ),
    "tests/unit/iuphar_target_class/test_ex002_closing_passport.py": (
        IUPHAR_EX002_CLOSING_PASSPORT_TEST,
    ),
    "tests/unit/iuphar_target_class/test_ex013_closing_evidence.py": (
        IUPHAR_EX013_CLOSING_EVIDENCE_TEST,
        IUPHAR_EX013_CLOSING_PASSPORT_TEST,
    ),
    "tests/unit/iuphar_target_class/test_ex013_closing_passport.py": (
        IUPHAR_EX013_CLOSING_PASSPORT_TEST,
    ),
    "tests/unit/iuphar_target_class/test_ex010_closing_evidence.py": (
        IUPHAR_EX010_CLOSING_EVIDENCE_TEST,
        IUPHAR_EX010_CLOSING_PASSPORT_TEST,
    ),
    "tests/unit/iuphar_target_class/test_ex010_closing_passport.py": (
        IUPHAR_EX010_CLOSING_PASSPORT_TEST,
    ),
    "tests/unit/iuphar_target_class/test_ex011_closing_passport.py": (
        IUPHAR_EX011_CLOSING_PASSPORT_TEST,
    ),
    **dict.fromkeys(
        (
            "tests/fixtures/iuphar/ex004/chembl204_p00734_normalized_silver.json",
            "tests/fixtures/iuphar/ex004/iuphar_target_2362_p00734.csv",
        ),
        (IUPHAR_EX004_CLOSING_EVIDENCE_TEST, IUPHAR_EX004_CLOSING_PASSPORT_TEST),
    ),
    "src/iuphar_target_class/snapshot.py": (
        "tests/unit/iuphar_target_class/test_snapshot.py",
    ),
    **dict.fromkeys(
        (
            "src/bioetl/infrastructure/adapters/iuphar/gold_family_approvals.py",
            "src/bioetl/infrastructure/adapters/iuphar/_receipt_validation.py",
            "src/bioetl/infrastructure/adapters/iuphar/acceptance_receipt.py",
            "src/bioetl/infrastructure/control_plane/replay_object_verifier.py",
            "src/bioetl/infrastructure/control_plane/evidence_location_path_safety.py",
            "scripts/engineering/qa/iuphar_target_acceptance.py",
            "configs/reference/iuphar/2026.3.1/profile-gold-family-v3.json",
            "configs/reference/iuphar/2026.3.1/gold-family-approvals-v3.json",
            "configs/reference/iuphar/2026.3.1/acceptance-gold-family-v3.json",
            "configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json",
            "configs/reference/iuphar/2026.3.1/gold-family-approvals-v3.1.json",
            "configs/reference/iuphar/2026.3.1/acceptance-gold-family-v3.1.json",
            "data/iuphar_target_class/gold-qualification/rf008/README.md",
            "data/iuphar_target_class/gold-qualification/rf008/replay.json",
            "data/iuphar_target_class/gold-qualification/rf008/rf008-replay.zip",
            "data/iuphar_target_class/gold-qualification/trpa1/rf008/replay.json",
            "data/iuphar_target_class/gold-qualification/trpa1/rf008/rf008-replay.zip",
        ),
        ("tests/unit/infrastructure/adapters/iuphar/test_gold_family_approvals.py",),
    ),
    **dict.fromkeys(
        (
            "scripts/ops/iuphar_gold_rehearsal.py",
            "data/iuphar_target_class/gold-qualification/rehearsal/review-exceptions.json",
            "data/iuphar_target_class/gold-qualification/rehearsal/result.json",
            "data/iuphar_target_class/gold-qualification/rehearsal/README.md",
            "data/iuphar_target_class/gold-qualification/trpa1/rehearsal/result.json",
            "data/iuphar_target_class/gold-qualification/trpa1/rehearsal/v3-comparison.json",
            "data/iuphar_target_class/gold-qualification/trpa1/rehearsal/v3-baseline.json",
        ),
        ("tests/unit/scripts/ops/test_iuphar_gold_rehearsal.py",),
    ),
    **dict.fromkeys(
        (
            "scripts/ops/_dry_create_v37_data.py",
            "scripts/ops/run_v37_dry_rehearsal.ps1",
        ),
        ("tests/unit/scripts/ops/test_v37_dry_rehearsal.py",),
    ),
    "scripts/ops/target_qualification_tooling.py": (
        "tests/unit/scripts/ops/test_target_qualification_tooling.py",
    ),
    "src/iuphar_target_class/http_provider.py": (
        "tests/unit/iuphar_target_class/test_http_provider.py",
    ),
    "src/iuphar_target_class/matching.py": (
        "tests/unit/iuphar_target_class/test_matching.py",
        IUPHAR_GENE_NAME_CASEFOLD_TEST,
        IUPHAR_HGNC_NAME_CASEFOLD_TEST,
        IUPHAR_EXTENDED_INPUT_ISOLATION_TEST,
        "tests/unit/iuphar_target_class/test_identifier_roles_extended.py",
    ),
    "src/iuphar_target_class/local_layer.py": (
        "tests/unit/iuphar_target_class/test_local_layer.py",
    ),
    **dict.fromkeys(
        (
            "src/iuphar_target_class/gold_blind_evidence.py",
            "src/iuphar_target_class/gold_qualification_export.py",
            "src/iuphar_target_class/gold_qualification_reconciliation.py",
        ),
        ("tests/unit/iuphar_target_class/test_gold_qualification_reconciliation.py",),
    ),
    **dict.fromkeys(
        (
            "src/iuphar_target_class/gold_trpa1_qualification.py",
            "data/iuphar_target_class/gold-qualification/trpa1/class-evidence.json",
            "data/iuphar_target_class/gold-qualification/trpa1/source-records.zip",
        ),
        ("tests/unit/iuphar_target_class/test_gold_trpa1_qualification.py",),
    ),
    "src/iuphar_target_class/gold_subject_qualification.py": (
        "tests/unit/iuphar_target_class/test_gold_subject_qualification.py",
    ),
    "configs/reference/iuphar/v37-offline-l2d/profile-offline.template.json": (
        IUPHAR_L2D_CANDIDATE_TEST,
        IUPHAR_L2D_RESEARCH_TEST,
        IUPHAR_V37_L2A_TEST,
        IUPHAR_V37_L2B_TEST,
    ),
    **dict.fromkeys(
        (
            "configs/reference/iuphar/v37-offline-l2c/profile-offline.template.json",
            "reports/evidence/target-gold-v13/rf004c-regression.json",
        ),
        (
            IUPHAR_V37_L2A_TEST,
            IUPHAR_V37_L2B_TEST,
            "tests/contract/test_target_candidate_decision.py",
            _TARGET_EFFECTIVE_SUBCLASS_TEST,
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    **dict.fromkeys(
        (
            "configs/reference/iuphar/v37-offline-l2a/profile-offline.template.json",
            "reports/evidence/target-gold-v13/rf004a-replay.json",
        ),
        (
            IUPHAR_V37_L2A_TEST,
            _TARGET_EFFECTIVE_SUBCLASS_TEST,
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    **dict.fromkeys(
        (
            "configs/reference/iuphar/v37-offline-l2b/profile-offline.template.json",
            "reports/evidence/target-gold-v13/rf004b-replay.json",
        ),
        (
            IUPHAR_V37_L2B_TEST,
            "tests/contract/test_target_other_protein_vocabulary.py",
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    **dict.fromkeys(
        (
            "src/iuphar_target_class/proteasome_candidates.py",
            "configs/reference/iuphar/v37-offline/evidence.json",
            "configs/reference/iuphar/v37-offline/gold-family-approvals-v3.1.json",
            "configs/reference/iuphar/v37-offline/profile-offline.template.json",
            "configs/reference/iuphar/v37-offline/reviewed-inputs.json",
            "configs/reference/iuphar/v37-offline-005/evidence-005.json",
            "configs/reference/iuphar/v37-offline-005/profile-offline.template.json",
            "configs/reference/iuphar/v37-offline-005/reviewed-inputs.json",
        ),
        (
            "tests/unit/infrastructure/adapters/iuphar/test_proteasome_candidates.py",
            "tests/unit/infrastructure/adapters/iuphar/test_v37_offline_profile.py",
        ),
    ),
    **dict.fromkeys(
        (
            "src/iuphar_target_class/gold_family_policy.py",
            "src/iuphar_target_class/primary_component.py",
        ),
        ("tests/unit/infrastructure/adapters/iuphar/test_gold_family_policy.py",),
    ),
    **dict.fromkeys(
        (
            "tests/contract/target_candidate_mutations.py",
            "src/bioetl/domain/normalization/target_subclass_candidate.py",
            "src/bioetl/domain/normalization/target_effective_subclass.py",
            "src/bioetl/domain/schemas/chembl/_target_classification_detail_fields.py",
            "src/bioetl/application/composite/helpers/target_classification_decisions.py",
            "src/bioetl/application/composite/helpers/target_classification_stage.py",
            "src/bioetl/application/services/target_runtime/classification.py",
        ),
        IUPHAR_DECISION_TESTS,
    ),
    "tests/unit/iuphar_target_class/class_review_helpers.py": IUPHAR_CLASS_REVIEW_TESTS,
    "src/iuphar_target_class/effective_policy.py": (
        *IUPHAR_CLASS_REVIEW_TESTS,
        IUPHAR_ADAPTER_CLASSIFICATION_TEST,
        IUPHAR_PIPELINE_TEST,
        IUPHAR_EXTENDED_INPUT_ISOLATION_TEST,
        IUPHAR_L2D_CANDIDATE_TEST,
    ),
    "src/iuphar_target_class/l2d_candidate.py": (
        IUPHAR_L2D_CANDIDATE_TEST,
        IUPHAR_L2D_RESEARCH_TEST,
    ),
    "src/iuphar_target_class/resolution.py": (
        "tests/unit/iuphar_target_class/test_resolution.py",
    ),
    "src/iuphar_target_class/evidence.py": (
        "tests/unit/iuphar_target_class/test_evidence.py",
    ),
    "src/iuphar_target_class/comparison.py": (
        "tests/unit/iuphar_target_class/test_comparison.py",
    ),
    "src/iuphar_target_class/delivery.py": (
        "tests/unit/iuphar_target_class/test_delivery.py",
    ),
    "src/iuphar_target_class/delivery_verification.py": (
        "tests/unit/iuphar_target_class/test_delivery_verification.py",
    ),
    "src/iuphar_target_class/w153.py": ("tests/unit/iuphar_target_class/test_w153.py",),
    "src/iuphar_target_class/acceptance.py": (
        "tests/unit/iuphar_target_class/test_acceptance.py",
    ),
    "src/iuphar_target_class/hierarchy.py": (IUPHAR_HIERARCHY_TEST,),
    "src/iuphar_target_class/rf008_qualification.py": (
        "tests/unit/iuphar_target_class/test_rf008_qualification.py",
    ),
    "src/iuphar_target_class/candidate_projection_validation.py": (
        "tests/unit/infrastructure/storage/test_target_classification_migration.py",
        IUPHAR_EXTENDED_REFERENCE_RESOLUTION_TEST,
    ),
    **dict.fromkeys(
        (
            "src/iuphar_target_class/enablement.py",
            "src/iuphar_target_class/qualification.py",
        ),
        ("tests/unit/iuphar_target_class/test_rf000_target_classification.py",),
    ),
    "src/iuphar_target_class/pipeline.py": (
        *IUPHAR_BATCH_PIPELINE_TESTS,
        *IUPHAR_CLASS_REVIEW_TESTS,
    ),
    "src/iuphar_target_class/pipeline_io.py": IUPHAR_BATCH_PIPELINE_TESTS,
    "src/iuphar_target_class/pipeline_acceptance.py": IUPHAR_BATCH_PIPELINE_TESTS,
    "src/iuphar_target_class/reference_annotations.py": (
        IUPHAR_EXTENDED_REFERENCE_RESOLUTION_TEST,
        "tests/unit/iuphar_target_class/test_exact_scope_reference_resolution.py",
        "tests/unit/iuphar_target_class/test_target_classification_v33_contract.py",
        IUPHAR_PIPELINE_TEST,
        IUPHAR_EXTENDED_CONTRACT_TEST,
    ),
    "src/iuphar_target_class/csv_io.py": (
        "tests/unit/iuphar_target_class/test_csv_io.py",
    ),
    "src/iuphar_target_class/reference_catalog.py": (
        IUPHAR_REFERENCE_CATALOG_CONTRACT_TEST,
        "tests/unit/iuphar_target_class/test_reviewed_catalog_extended.py",
        IUPHAR_GENE_NAME_CASEFOLD_TEST,
        IUPHAR_HGNC_NAME_CASEFOLD_TEST,
        IUPHAR_EXTENDED_CONTRACT_TEST,
    ),
    **dict.fromkeys(
        (
            "tests/fixtures/golden/gold/iuphar_self_reviewed_membership_v1.json",
            "tests/fixtures/golden/gold/iuphar_self_reviewed_lanosterol_v1.json",
            "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_family.csv",
            "configs/reference/iuphar/extended-v1/ex012-uniprot-2026-04.tsv",
        ),
        (IUPHAR_EXTENDED_CONTRACT_TEST,),
    ),
    **dict.fromkeys(
        (
            "configs/reference/iuphar/extended-v1/ex012-self-review/reviewed-claims.json",
            "configs/reference/iuphar/extended-v1/ex012-self-review/admission.json",
        ),
        ("tests/unit/iuphar_target_class/test_ex012_self_review_qualification.py",),
    ),
    **dict.fromkeys(
        (
            "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_target.csv",
            "configs/reference/iuphar/2026.3.1/sources/acquisition/raw/targets_and_families.csv",
            "configs/reference/iuphar/extended-v1/reviewed-inputs.json",
            "src/bioetl/infrastructure/adapters/iuphar/supplemental_csv.py",
        ),
        (
            IUPHAR_EXTENDED_CONTRACT_TEST,
            IUPHAR_REFERENCE_CATALOG_CONTRACT_TEST,
        ),
    ),
    **dict.fromkeys(
        (
            "src/iuphar_target_class/reviewed_catalog.py",
            "src/iuphar_target_class/reviewed_classes.py",
        ),
        (
            "tests/unit/infrastructure/adapters/iuphar/test_snapshot_builder.py",
            IUPHAR_PIPELINE_TEST,
        ),
    ),
    "src/iuphar_target_class/bioetl_input.py": (
        "tests/unit/iuphar_target_class/test_stage0_v2.py",
        IUPHAR_INTEGRATION_ACCEPTANCE_TEST,
        IUPHAR_EXTENDED_IDENTITY_INPUTS_TEST,
        IUPHAR_ADAPTER_CLASSIFICATION_TEST,
        IUPHAR_CLASSIFICATION_EVIDENCE_BOUNDARIES_TEST,
    ),
    "src/bioetl/infrastructure/adapters/iuphar/cohort_contract.py": (
        IUPHAR_EXTENDED_IDENTITY_INPUTS_TEST,
        IUPHAR_CLASSIFICATION_EVIDENCE_BOUNDARIES_TEST,
    ),
    "src/bioetl/infrastructure/adapters/iuphar/canonical_target_rows.py": (
        IUPHAR_EXTENDED_IDENTITY_INPUTS_TEST,
        IUPHAR_CLASSIFICATION_EVIDENCE_BOUNDARIES_TEST,
    ),
    **dict.fromkeys(
        (
            "src/iuphar_target_class/_pipeline_proof_rows.py",
            "src/iuphar_target_class/pipeline_proof.py",
            "src/iuphar_target_class/integration_acceptance.py",
        ),
        (IUPHAR_INTEGRATION_ACCEPTANCE_TEST,),
    ),
    "src/iuphar_target_class/addressed_profile.py": (
        "tests/unit/iuphar_target_class/test_addressed_profile.py",
    ),
    "src/iuphar_target_class/receptor_decision_profile.py": (
        RECEPTOR_DECISION_PROFILE_TEST,
    ),
    "src/iuphar_target_class/rf115_inputs.py": (
        "tests/unit/iuphar_target_class/test_rf115_inputs.py",
    ),
    "src/iuphar_target_class/component_role_profile.py": TAXONOMY_COMPONENT_ROLE_PROFILE_TESTS,
    "src/bioetl/infrastructure/observability/live_counter_forward.py": (
        "tests/unit/infrastructure/observability/test_live_counter_forward.py",
    ),
    "src/bioetl/infrastructure/observability/live_counter_ingest.py": (
        "tests/unit/infrastructure/observability/test_live_counter_ingest.py",
        "tests/unit/interfaces/http/test_health_server_live_counter_ingest.py",
    ),
    "src/iuphar_target_class/review_sources.py": (
        *TAXONOMY_COMPONENT_ROLE_PROFILE_TESTS,
        "tests/contract/test_subclass_dictionary_v1.py",
        PROTEIN_AXES_TEST,
        _RF220_READBACK,
    ),
    "src/iuphar_target_class/component_role_readback.py": TAXONOMY_COMPONENT_ROLE_READBACK_TESTS,
    "src/iuphar_target_class/taxonomy_profile.py": _RF217_TESTS,
    "src/iuphar_target_class/enzyme_activity_profile.py": (
        "tests/unit/iuphar_target_class/test_enzyme_activity_profile.py",
        ENZYME_ACTIVITY_READBACK_TEST,
    ),
    "src/iuphar_target_class/protein_axes.py": (PROTEIN_AXES_TEST,),
    "src/iuphar_target_class/taxonomy_cohort_profile.py": _RF220_TESTS,
    "src/iuphar_target_class/reviewed_profile.py": (IUPHAR_REVIEWED_PROFILE_TEST,),
    "src/iuphar_target_class/reference_coverage.py": (
        "tests/unit/iuphar_target_class/test_reference_coverage_v2.py",
    ),
    **dict.fromkeys(
        (
            "docs/00-project/ai/skills/SKILLS-CATALOG.md",
            "docs/00-project/ai/skills/SKILLS-PRACTICAL-INDEX.md",
        ),
        ("tests/architecture/test_codex_skill_agent_links.py",),
    ),
    **dict.fromkeys(
        (
            "docs/00-project/ai/skills/COMBINED-CATALOG.md",
            "docs/00-project/ai/skills/README.md",
        ),
        DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/04-reference/contracts/README.md": (
        CONTRACT_REGISTRY_ACTIVE_SURFACE_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/04-reference/contracts/gold/errata/chembl_target_v3.1.json": (
        CONTRACT_REGISTRY_ACTIVE_SURFACE_TEST,
        "tests/unit/repo_backed/contracts/test_generate_schema_artifacts.py",
        "tests/unit/scripts/test_generate_contracts.py",
    ),
    "docs/04-reference/contracts/gold-schemas.md": (
        "tests/architecture/test_gold_strict_validation_policy.py",
        "tests/architecture/test_issue_12029_remaining_parity_gates.py",
        TECH_DEBT_ISSUE_6038_GOVERNANCE_TAXONOMY_TEST,
        "tests/integration/config/test_semantic_field_unification_contract.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/04-reference/contracts/gold/chembl_target_v3.1.json": (
        GOLD_SCHEMA_CONTRACTS_TEST,
    ),
    "docs/04-reference/contracts/gold/chembl_target_v3.2.json": (
        GOLD_SCHEMA_CONTRACTS_TEST,
    ),
    **dict.fromkeys(
        (
            "docs/04-reference/contracts/gold/chembl_target_v3.3.json",
            "docs/04-reference/contracts/gold/composite_target_v1.2.json",
            "docs/04-reference/contracts/gold/composite_target_v1.3.json",
            "tests/fixtures/golden/gold/iuphar_extended_contracts_v1.json",
            "tests/contract/_gold_schema_snapshot_registry.py",
            "src/bioetl/domain/contracts/gold/composite_bioassay.py",
            "src/bioetl/domain/contracts/gold/composite_target_v130.py",
            "src/bioetl/domain/contracts/gold/_chembl_target_lookup_schemas.py",
            "src/bioetl/domain/contracts/gold/chembl_target_classification.py",
            "src/bioetl/domain/config/target_classification.py",
        ),
        (
            GOLD_SCHEMA_SNAPSHOT_TEST,
            IUPHAR_EXTENDED_CONTRACT_TEST,
            CONTRACT_REGISTRY_ACTIVE_SURFACE_TEST,
            COMPOSITE_TARGET_VERSIONED_BOOTSTRAP_TEST,
        ),
    ),
    "src/bioetl/domain/contracts/gold/composite_target_v120.py": (
        GOLD_SCHEMA_SNAPSHOT_TEST,
        IUPHAR_EXTENDED_CONTRACT_TEST,
        CONTRACT_REGISTRY_ACTIVE_SURFACE_TEST,
        COMPOSITE_TARGET_VERSIONED_BOOTSTRAP_TEST,
        _RF117_COMPOSITE_CHANNEL_PRIORITY_TEST,
    ),
    "configs/contracts/composite/target.yaml": (
        CONTRACT_REGISTRY_ACTIVE_SURFACE_TEST,
        COMPOSITE_TARGET_POST_JOIN_TEST,
        "tests/unit/iuphar_target_class/test_target_classification_v33_contract.py",
    ),
    "configs/composites/target.yaml": (COMPOSITE_TARGET_VERSIONED_BOOTSTRAP_TEST,),
    "docs/04-reference/contracts/gold/composite_target_v1.1.json": (
        GOLD_SCHEMA_CONTRACTS_TEST,
        GOLD_SCHEMA_SNAPSHOT_TEST,
    ),
    "docs/04-reference/pipelines/composite/03-target-spec.md": (
        DOC_CROSSREF_INTEGRITY_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "tests/fixtures/golden/gold/schema_registry.v1.json": (GOLD_SCHEMA_SNAPSHOT_TEST,),
    "configs/base/contract_registry.yaml": (
        "tests/unit/infrastructure/config/test_contract_registry_loader.py",
        "tests/integration/config/test_non_chembl_contract_registry_coverage.py",
        CONTRACT_REGISTRY_ACTIVE_SURFACE_TEST,
        COMPOSITE_TARGET_VERSIONED_BOOTSTRAP_TEST,
    ),
    "configs/field_registry/semantic_governance_authority_registry.yaml": (
        "tests/integration/config/test_semantic_governance_policy.py",
    ),
    "configs/field_registry/generic_field_ownership.yaml": (
        "tests/integration/config/test_generic_field_ownership.py",
    ),
    "docs/05-operations/runbooks/index.md": (
        DOC_CROSSREF_INTEGRITY_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/05-operations/runbooks/actions-quota.md": (
        DOC_CROSSREF_INTEGRITY_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        "tests/unit/scripts/test_actions_health.py",
    ),
    "docs/05-operations/runbooks/iuphar-target-classification.md": (
        DOC_CROSSREF_INTEGRITY_TEST,
        IUPHAR_IDENTIFIER_ROLES_RF002_TEST,
        _RF211_TAXONOMY_INVENTORY_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/05-operations/runbooks/schema-evolution.md": (
        DOC_CROSSREF_INTEGRITY_TEST,
        "tests/integration/infrastructure/storage/test_gold_nullable_column_types.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    **dict.fromkeys(
        (
            "src/iuphar_target_class/gtopdb_2026_3_1.py",
            "src/iuphar_target_class/iuphar_mapping.py",
        ),
        (
            IUPHAR_HIERARCHY_TEST,
            IUPHAR_POLICY_TEST,
        ),
    ),
    **dict.fromkeys(
        (
            "src/iuphar_target_class/taxonomy_audit.py",
            "scripts/iuphar/generate_taxonomy_audit.py",
            "reports/quality/taxonomy_family_audit.csv",
            "reports/quality/taxonomy_family_audit_summary.json",
            "reports/quality/taxonomy_family_exposure.csv",
        ),
        (TAXONOMY_FAMILY_AUDIT_TEST,),
    ),
    "data/iuphar_target_class/delivery/example-input.csv": (
        "tests/unit/iuphar_target_class/test_delivery.py",
    ),
    "scripts/ai/codex/native_runtime_contract.py": (
        CODEX_NATIVE_RUNTIME_TEST,
        "tests/architecture/test_codex_agent_catalog_inventory.py",
        CODEX_SKILL_AGENT_LINKS_TEST,
        "tests/architecture/test_grok_subagent_least_privilege.py",
    ),
    **dict.fromkeys(
        (
            "docs/00-project/ai/grok/README.md",
            "docs/00-project/ai/grok/agents/obs-dashboard.md",
        ),
        (
            "tests/architecture/test_grok_subagent_least_privilege.py",
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    "docs/00-project/ai/mcp-token-configuration.md": (
        "tests/architecture/test_mcp_token_configuration.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/00-project/NORMATIVE_SOURCES.md": (
        TECH_DEBT_ISSUE_6038_GOVERNANCE_TAXONOMY_TEST,
        AI_RUNTIME_GOVERNANCE_LINKS_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    **dict.fromkeys(
        (
            ".codex/agents/CODEX-RUNTIME.md",
            ".devin/agents/DEVIN-RUNTIME.md",
            "docs/05-operations/runbooks/ai-hook-compatibility.md",
        ),
        (
            "tests/unit/scripts/test_hook_inventory.py",
            CODEX_NATIVE_RUNTIME_TEST,
            AI_RUNTIME_GOVERNANCE_LINKS_TEST,
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    ".github/workflows/runtime-acceptance-12553.yml": (
        "tests/architecture/test_github_actions_runtime_policy.py",
        GHA_DISABLED_MAP_TEST,
        "tests/architecture/test_actions_artifact_storage_policy.py",
        RUNTIME_ACCEPTANCE_12553_TEST,
    ),
    **dict.fromkeys(
        (
            "scripts/engineering/qa/runtime_acceptance_12553.py",
            "scripts/engineering/qa/runtime_acceptance_12553_coverage.py",
            "tests/helpers/runtime_acceptance_12553.py",
        ),
        (RUNTIME_ACCEPTANCE_12553_TEST,),
    ),
    **dict.fromkeys(
        (
            "configs/quality/promql_max_over_time_counter_policy.yaml",
            "configs/quality/observability_coverage_classes.yaml",
            "configs/quality/observability_metric_declarations.yaml",
            "configs/quality/observability_slo_alert_contract.yaml",
            "grafana/prometheus.yml",
            "grafana/prometheus-rules/tests/grafana_runtime_acceptance.test.yml",
            "docs/05-operations/runbooks/pipeline-failure-dq.md",
            "docs/03-guides/dashboards/panel-contract-inventory.json",
            "grafana/prometheus-rules/bioetl.yml",
            "grafana/prometheus-rules/bioetl_observability.yml",
            "docs/04-reference/observability/alerting-guide.md",
            "grafana/prometheus-rules/bioetl_control_plane_current_status.yml",
            "grafana/prometheus-rules/bioetl_workflow_scope.yml",
            "grafana/prometheus-rules/tests/bioetl_observability.test.yml",
            "grafana/prometheus-rules/tests/dashboard_improvements.test.yml",
            "grafana/prometheus-rules/tests/dashboard_state_followup.test.yml",
            "grafana/prometheus-rules/tests/telemetry_coverage_panel.test.yml",
            "grafana/prometheus-rules/tests/publication_freshness.test.yml",
            "grafana/prometheus-rules/tests/replay_counter_history.test.yml",
            "grafana/prometheus-rules/tests/inc04_stage_lag_or_preserve.test.yml",
            "grafana/prometheus-rules/tests/inc05_partial_telemetry.test.yml",
            "grafana/prometheus-rules/tests/workflow_selector_isolation.test.yml",
        ),
        (
            PROMETHEUS_RULES_CONFIG_TEST,
            GRAFANA_METRIC_SEMANTICS_TEST,
            OBSERVABILITY_METRIC_GOVERNANCE_TEST,
            INCIDENT_RUNBOOK_ALERT_SEMANTICS_TEST,
            "tests/integration/test_prometheus_rules_inc05_partial_telemetry.py",
            "tests/integration/test_incident_panel_130_counter_reset.py",
            "tests/integration/test_incident_panel_130_counting_scope.py",
        ),
    ),
    # Exact/near PromQL duplicate inventory allowlist (RF-008 retain rationale).
    "configs/quality/dashboard_query_duplicate_allowlist.yaml": (
        "tests/unit/scripts/qa/test_report_dashboard_query_duplicates.py",
        "tests/integration/test_dashboard_qa_check_gates.py",
        "tests/integration/test_grafana_dashboard_promql_reuse.py",
        "tests/integration/test_grafana_dashboard_query_governance.py",
    ),
    "configs/quality/ci_coverage_surface_matrix.yaml": (
        "tests/architecture/test_ci_coverage_surface_matrix.py",
    ),
    "configs/quality/test_matrix.yaml": (
        "tests/architecture/test_ci_test_strategy.py",
        "tests/architecture/test_pytest_sharded_inventory.py",
    ),
    "scripts/ops/observability/grafana/audit_live_grafana_panels.py": (
        "tests/unit/scripts/ops/observability/test_grafana_live_audit_http_semantics.py",
    ),
    "scripts/ops/observability/grafana/dashboard_context_links.py": (
        GRAFANA_CONTEXT_LINKS_TEST,
    ),
    **dict.fromkeys(
        ("docs/05-operations/runbooks/observability-checklist.md", "grafana/README.md"),
        (
            GRAFANA_CONTEXT_LINKS_TEST,
            "tests/unit/scripts/ops/observability/test_grafana_nav_bus.py",
            PROMETHEUS_RETENTION_TEST,
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    "docs/05-operations/monitoring-architecture.md": (
        PROMETHEUS_RETENTION_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/03-guides/dashboard-guide.md": (
        OBSERVABILITY_DOCS_DRIFT_TEST,
        "tests/unit/scripts/ops/observability/test_grafana_dashboard_audit_preflight.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    # R1-12 / #14107 audit baseline + selector decision for boards 2/5.
    "docs/03-guides/grafana-dashboard-configuration.md": (
        DOCUMENTATION_SYNC_TEST,
        GRAFANA_SELECTOR_CONTRACT_TEST,
        GRAFANA_VARIABLE_REFERENCE_TEST,
    ),
    "scripts/ops/observability/grafana/render_all_grafana_screenshots.ps1": (
        "tests/unit/scripts/ops/observability/test_grafana_dashboard_audit_preflight.py",
        "tests/unit/scripts/ops/observability/test_grafana_render_contract.py",
    ),
    "docs/05-operations/01-monitoring-guide.md": (
        "tests/integration/test_grafana_dashboard_links.py",
        "tests/unit/scripts/ops/observability/test_check_published_observability_endpoints.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/03-guides/running-pipelines.md": (
        "tests/architecture/test_workflow_cli_running_boundaries.py",
        "tests/unit/scripts/ops/observability/test_run_report_campaign.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/05-operations/runbooks/bounded-pipeline-smoke.md": (
        "tests/unit/scripts/ops/observability/test_run_report_campaign.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    **dict.fromkeys(
        (
            "reports/review/ai-rules-epic-13056-acceptance.md",
            "reports/review/ai-rules-epic-13056-evidence.json",
        ),
        (
            HOOK_INSTALLATION_TEST,
            "tests/unit/scripts/test_coalesced_precommit.py",
            "tests/unit/scripts/test_parallel_precommit.py",
            "tests/unit/scripts/test_partitioned_diff.py",
            "tests/unit/scripts/test_readonly_message.py",
            "tests/unit/scripts/test_owned_guard_execution.py",
            "tests/unit/scripts/repo/test_hook_receipts.py",
            "tests/unit/scripts/repo/test_check_no_partial_tree.py",
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    **dict.fromkeys(
        (
            "reports/review/grafana-full-tables-20261110/audit.json",
            "reports/review/grafana-full-tables-20261110/chembl_protein_class-overview.png",
            "reports/review/grafana-full-tables-20261110/uniprot_protein-overview.png",
            "scripts/ops/observability/grafana/capture_canvas_evidence.cjs",
            "scripts/ops/observability/grafana/capture_table_pages.cjs",
            "scripts/ops/observability/grafana/capture_tall_panel.cjs",
            "scripts/ops/observability/grafana/measure_grafana_render.cjs",
            "scripts/ops/observability/grafana/native_browser_zoom.cjs",
            "scripts/ops/observability/grafana/probe_ellipsis.cjs",
            "scripts/ops/observability/grafana/rerender_grafana_screenshots.cjs",
        ),
        (
            "tests/unit/scripts/ops/observability/test_grafana_browser_model_observer.py",
            "tests/unit/scripts/ops/observability/test_grafana_capture_acceptance.py",
            "tests/unit/scripts/ops/observability/test_grafana_immutable_capture.py",
            "tests/unit/scripts/ops/observability/test_table_capture_coverage.py",
            DASHBOARD_FIRST_WINDOW_NOSCROLL_TEST,
        ),
    ),
    "scripts/ops/observability/grafana/capture_scroll_surface.cjs": (
        "tests/unit/scripts/ops/observability/test_grafana_browser_model_observer.py",
        "tests/unit/scripts/ops/observability/test_grafana_capture_acceptance.py",
        "tests/unit/scripts/ops/observability/test_grafana_immutable_capture.py",
        "tests/unit/scripts/ops/observability/test_grafana_scroll_composition.py",
        "tests/unit/scripts/ops/observability/test_table_capture_coverage.py",
        "tests/integration/test_dashboard_first_window_noscroll.py",
    ),
    "reports/observability/live-fixes-r6/LF1-17/report.md": (
        GRAFANA_CONTEXT_LINKS_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    **dict.fromkeys(
        (
            "reports/observability/live-fixes-r6/LF1-13/checksums.txt",
            "reports/observability/live-fixes-r6/LF1-13/machine_readable_receipt.json",
            "reports/observability/live-fixes-r6/LF1-13/report.md",
        ),
        (
            GRAFANA_SELECTOR_CONTRACT_TEST,
            "tests/unit/interfaces/http/test_health_server_control_plane_scope_helpers.py",
            "tests/unit/interfaces/http/test_run_id_resolver.py",
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    **dict.fromkeys(
        (
            ".codex/skills/py-audit-bot/references/wrapper-contract.md",
            ".devin/agent-metrics.json",
            ".devin/scripts/collect_agent_metrics.py",
            ".devin/skills/py-audit-bot/references/wrapper-contract.md",
            ".mcp.json",
            ".opencode/agent/review.md",
            "docs/00-project/ai/agents/guides/MEMORY_USAGE.md",
            "docs/00-project/ai/agents/guides/MUSE.md",
            "docs/00-project/ai/agents/policy/MCP_SHARED_RUNTIME.md",
            "docs/00-project/ai/skills/local/py-audit-bot/references/wrapper-contract.md",
            "scripts/ai/.mcp.json",
            "scripts/ai/codex/helper/ensure-mcp.sh",
            "scripts/ai/mcp/check_neo4j_memory.sh",
            "scripts/ai/mcp/mcp_adr_analysis_wrapper.sh",
            "scripts/ai/mcp/mcp_code_analyzer_wrapper.sh",
            "scripts/ai/mcp/mcp_deja_wrapper.sh",
            "scripts/ai/mcp/mcp_github_actions_wrapper.sh",
            "scripts/ai/mcp/support/token_validation.sh",
            "scripts/ai/mcp/test_env_loading.sh",
            "scripts/ai/mcp/mcp_memory_wrapper.ps1",
            "scripts/ai/mcp/mcp_memory_wrapper.sh",
            "scripts/ai/mcp/mcp_neo4j_cypher_wrapper.ps1",
            "scripts/ai/mcp/mcp_neo4j_cypher_wrapper.sh",
            "scripts/ai/mcp/mcp_neo4j_memory_wrapper.ps1",
            "scripts/ai/mcp/mcp_neo4j_memory_wrapper.sh",
            "scripts/ai/mcp/support/load_repo_env.ps1",
            "scripts/ops/support/load_repo_env.sh",
            "src/memory/DAILY_WORKFLOW.md",
        ),
        (
            MCP_AGENT_AUDIT_REGRESSIONS_TEST,
            MCP_REPO_ENV_LOADERS_TEST,
            MCP_SETUP_COPILOT_CODEX_TEST,
        ),
    ),
    **dict.fromkeys(
        (
            "scripts/ai/mcp/github-mcp-wrapper.ps1",
            "scripts/ai/mcp/github-mcp-wrapper.sh",
            "scripts/ai/mcp/support/github_project_transport.mjs",
            "tests/integration/test_github_project_transport.mjs",
            MCP_GITHUB_PROJECT_TRANSPORT_TEST,
        ),
        (
            MCP_AGENT_AUDIT_REGRESSIONS_TEST,
            MCP_GITHUB_PROJECT_TRANSPORT_TEST,
            MCP_REPO_ENV_LOADERS_TEST,
            MCP_SETUP_COPILOT_CODEX_TEST,
        ),
    ),
    **dict.fromkeys(
        (
            "scripts/ai/cursor/README.md",
            "scripts/ai/cursor/setup_skills.sh",
            CURSOR_SKILL_SYNC_TEST,
        ),
        (CURSOR_SKILL_SYNC_TEST,),
    ),
    **dict.fromkeys(
        (
            "scripts/ai/mcp/mcp_ast_grep_wrapper.ps1",
            "scripts/ai/mcp/mcp_brave_search_wrapper.ps1",
            "scripts/ai/mcp/mcp_brave_search_wrapper.sh",
            "scripts/ai/mcp/mcp_context7_wrapper.ps1",
            "scripts/ai/mcp/support/host_transport.mjs",
            "scripts/ai/mcp/support/invoke_host_transport.ps1",
            "scripts/ai/mcp/support/invoke_host_transport.sh",
            "tests/unit/repo_backed/scripts/ai/mcp/test_host_transport.mjs",
        ),
        (MCP_HOST_TRANSPORT_DISPATCH_TEST,),
    ),
    **dict.fromkeys(
        (
            ".devin/mcp_config.json",
            "docs/00-project/ai/agents/policy/MCP_LOCAL_RUNTIME_CONFIG.md",
            "scripts/ops/runtime/mcp/apply-shared-to-devin.py",
        ),
        ("tests/architecture/test_dev_setup_copilot_codex_mcp_consolidation.py",),
    ),
    **dict.fromkeys(
        (
            "scripts/ai/mcp/mcp_ast_grep_wrapper.sh",
            "scripts/ai/mcp/mcp_context7_wrapper.sh",
        ),
        (
            MCP_AGENT_AUDIT_REGRESSIONS_TEST,
            MCP_HOST_TRANSPORT_DISPATCH_TEST,
            MCP_REPO_ENV_LOADERS_TEST,
            MCP_SETUP_COPILOT_CODEX_TEST,
        ),
    ),
    "scripts/ops/docker-setup.ps1": (
        "tests/unit/repo_backed/scripts/ops/docker/test_runtime_manager.py",
        DOCKER_RUNTIME_IDENTITY_TEST,
    ),
    "src/memory/mcp_server.py": (
        "tests/unit/memory/test_mcp_server.py",
        "tests/integration/memory/test_mcp_server_isolation.py",
    ),
    "src/memory/mcp_scope.py": (
        MEMORY_MCP_SCOPE_TEST,
        "tests/integration/memory/test_mcp_server_isolation.py",
    ),
    "src/memory/storage.py": ("tests/unit/memory/test_atomic_storage.py",),
    **dict.fromkeys(
        (
            ".vscode/extensions.json",
            ".vscode/launch.json",
            ".vscode/settings.json",
        ),
        (
            ROOT_HYGIENE_REVIEW_REGISTRY_TEST,
            "tests/architecture/test_root_hygiene_workflow.py",
        ),
    ),
    "configs/quality/config_validation_surface.yaml": (CONFIG_VALIDATION_SURFACE_TEST,),
    ".gitleaks.toml": (
        "tests/architecture/test_secret_shape_and_operator_guide_contracts.py",
        RUNTIME_ACCEPTANCE_12553_TEST,
    ),
    ".dockerignore": (DOCKER_RUNTIME_CONTRACT_TEST,),
    "mkdocs.yml": (DOCUMENTATION_SYNC_TEST,),
    "docs/05-operations/runbooks/quality-tooling-artifact-refresh.md": (
        "tests/unit/scripts/qa/test_refresh_governance_artifacts.py",
    ),
    "configs/quality/layered_suffix_policy.yaml": (
        "tests/architecture/test_layer_aware_suffix_policy.py",
    ),
    "configs/quality/source_test_owner_inventory.yaml": (
        "tests/architecture/test_curated_source_test_ownership.py",
        "tests/architecture/test_source_test_facade_ownership.py",
    ),
    "configs/quality/architecture_acceptance_baseline.yaml": (
        "tests/architecture/test_architecture_acceptance_baseline.py",
    ),
    **dict.fromkeys(
        (
            "configs/quality/repo_structure_catalog.yaml",
            "docs/00-project/governance/03-file-policy.md",
            "docs/plans/memory-recovery-2026-11-17.md",
        ),
        (
            "tests/unit/scripts/repo/test_audit_root_cleanliness.py",
            ROOT_GOVERNANCE_DOCS_TEST,
            "tests/unit/scripts/repo/test_audit_structure.py",
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    "docs/plans/ci1-07-negative-merge-protection-plan.md": (
        DOCUMENTATION_CLEANUP_INVENTORY_TEST,
    ),
    "docs/plans/dashboard-design-audit-2026-12-14.md": (
        ROOT_GOVERNANCE_DOCS_TEST,
        DOCUMENTATION_CLEANUP_INVENTORY_TEST,
    ),
    "docs/plans/14626-RF111-independent-review-plan.md": GOLD_REVIEW_PLAN_TESTS,
    "docs/plans/14634-protocol-A-verification-BLOCKED.md": GOLD_REVIEW_PLAN_TESTS,
    "docs/plans/14657-L3A-fixation-BLOCKED.md": GOLD_REVIEW_PLAN_TESTS,
    "docs/plans/coordination-registry-stream-A-2026-12-20.md": GOLD_REVIEW_PLAN_TESTS,
    "docs/plans/README.md": (
        ROOT_GOVERNANCE_DOCS_TEST,
        DOCUMENTATION_CLEANUP_INVENTORY_TEST,
    ),
    **dict.fromkeys(
        (
            "configs/quality/external_resource_inventory_chembl_rf002_review.json",
            "configs/quality/external_resource_inventory_chembl_target_13737_13740_review.json",
            "configs/quality/external_resource_inventory_security_aud003_review.json",
            "configs/quality/external_resource_inventory_pr13730_recovery_review.json",
            "configs/quality/external_resource_inventory_pr13730_typecheck_review.json",
            "configs/quality/external_resource_inventory_pr13730_architecture_review.json",
            "configs/quality/external_resource_inventory_pr13821_review.json",
            "configs/quality/external_resource_inventory_pr13864_review.json",
            "configs/quality/external_resource_inventory_pr13869_review.json",
            "configs/quality/external_resource_inventory_pr13869_main_review.json",
            "configs/quality/external_resource_inventory_pr13882_main_review.json",
            "configs/quality/external_resource_inventory_pr13902_review.json",
            "configs/quality/external_resource_inventory_pr13902_capture_activity_review.json",
            "configs/quality/external_resource_inventory_issue13867_review.json",
            "configs/quality/external_resource_inventory_pr13897_review.json",
            "configs/quality/external_resource_inventory_pr13897_13902_merge_review.json",
            "configs/quality/external_resource_inventory_13886_terminal_review.json",
            "configs/quality/external_resource_inventory_13886_ci_review.json",
            "configs/quality/external_resource_inventory_13886_architecture_review.json",
            "configs/quality/external_resource_inventory_pr13902_main_merge_review.json",
            "configs/quality/external_resource_inventory_pr13944_review.json",
            "configs/quality/external_resource_inventory_pr14004_review.json",
            "configs/quality/external_resource_inventory_pr13987_review.json",
            "configs/quality/external_resource_inventory_pr13972_review.json",
            "configs/quality/external_resource_inventory_pr13972_main_sync_review.json",
            "configs/quality/external_resource_inventory_pr13937_review.json",
            "configs/quality/external_resource_inventory_13846_review.json",
            "configs/quality/external_resource_inventory_security_aud003_extraction_review.json",
            "configs/quality/external_resource_inventory_security_aud004_review.json",
            "configs/quality/external_resource_inventory_security_aud004_tip_review.json",
            "configs/quality/external_resource_inventory_security_aud005_review.json",
            "configs/quality/external_resource_inventory_security_aud005_main_merge_review.json",
            "configs/quality/external_resource_inventory_security_aud006_review.json",
            "configs/quality/external_resource_inventory_security_aud007_review.json",
            "configs/quality/external_resource_inventory_security_aud007_main_merge_review.json",
            "configs/quality/external_resource_inventory_security_aud007_class_lane_review.json",
            "configs/quality/external_resource_inventory_security_aud007_coderabbit_sidecar_review.json",
            "configs/quality/external_resource_inventory_security_aud007_s3776_review.json",
            "configs/quality/external_resource_inventory_security_aud007_path_seed_review.json",
            "configs/quality/external_resource_inventory_security_aud007_ruff_table_ops_review.json",
            "configs/quality/external_resource_inventory_security_aud007_codex_p2_pair_review.json",
            "configs/quality/external_resource_inventory_pr14036_review.json",
            "configs/quality/external_resource_inventory_pr14062_review.json",
            "configs/quality/external_resource_inventory_pr13951_review.json",
            "configs/quality/external_resource_inventory_pr13952_review.json",
            "configs/quality/external_resource_inventory_pr13953_review.json",
            "configs/quality/external_resource_inventory_pr13954_review.json",
            "configs/quality/external_resource_inventory_pr14101_review.json",
            "configs/quality/external_resource_inventory_pr14101_meteorjson_review.json",
            "configs/quality/external_resource_inventory_pr14101_rematch_14137_review.json",
            "configs/quality/external_resource_inventory_pr13955_review.json",
            "configs/quality/external_resource_inventory_pr14060_review.json",
            "configs/quality/external_resource_inventory_issue14025_rehearsal_review.json",
            "configs/quality/external_resource_inventory_pr14091_review.json",
            "configs/quality/external_resource_inventory_pr14137_review.json",
            "configs/quality/external_resource_inventory_pr14137_main_sync_review.json",
            "configs/quality/external_resource_inventory_pr14137_v40_guards_review.json",
            "configs/quality/external_resource_inventory_pr14137_tip_sync_review.json",
            "configs/quality/external_resource_inventory_pr14149_review.json",
            "configs/quality/external_resource_inventory_pr14149_cp_scope_review.json",
            "configs/quality/external_resource_inventory_pr14149_encoder_msg_review.json",
            "configs/quality/external_resource_inventory_pr13957_review.json",
            "configs/quality/external_resource_inventory_pr13958_review.json",
            "configs/quality/external_resource_inventory_pr13959_review.json",
            "configs/quality/external_resource_inventory_pr13960_review.json",
            "configs/quality/external_resource_inventory_pr13961_review.json",
            "configs/quality/external_resource_inventory_pr14173_arch_tip_review.json",
            "configs/quality/external_resource_inventory_pr14173_main_14192_review.json",
            "configs/quality/external_resource_inventory_pr14173_any_pd6_review.json",
            "configs/quality/external_resource_inventory_pr14173_mypy_typearg_review.json",
            "configs/quality/external_resource_inventory_merged_silver_int64_review.json",
            "configs/quality/external_resource_inventory_issue14201_review.json",
            "configs/quality/external_resource_inventory_iuphar_rf002_review.json",
            "configs/quality/external_resource_inventory_iuphar_rf003_review.json",
            "configs/quality/external_resource_inventory_pr14235_review.json",
            "configs/quality/external_resource_inventory_pr14227_review.json",
            "configs/quality/external_resource_inventory_pr14226_review.json",
            "configs/quality/external_resource_inventory_issue14315_review.json",
            "configs/quality/external_resource_inventory_issue14336_review.json",
            "configs/quality/external_resource_inventory_rf006_shadow_review.json",
            "configs/quality/external_resource_inventory_rf006_stage0_ec_review.json",
            "configs/quality/external_resource_inventory_rf116_15057_review.json",
            "configs/quality/external_resource_inventory_15065_review.json",
            "configs/quality/external_resource_inventory_15080_review.json",
            "configs/quality/external_resource_inventory_rf006_release_review.json",
            "configs/quality/external_resource_inventory_iuphar_v37_offline_review.json",
            "configs/quality/external_resource_inventory_crossref_planner_review.json",
            "configs/quality/external_resource_inventory_issue14417_review.json",
            "configs/quality/external_resource_inventory_issue14416_review.json",
            "configs/quality/external_resource_inventory_issue14414_review.json",
            "configs/quality/external_resource_inventory_issue14413_review.json",
            "configs/quality/external_resource_inventory_pr14509_review.json",
            "configs/quality/external_resource_inventory_pr14513_review.json",
            "configs/quality/external_resource_inventory_pr14567_review.json",
            "configs/quality/external_resource_inventory_issue14535_review.json",
            "configs/quality/external_resource_inventory_issue14584_review.json",
            "configs/quality/external_resource_inventory_issue14584_sync14610_review.json",
            "configs/quality/external_resource_inventory_issue14584_sync14642_review.json",
            "configs/quality/external_resource_inventory_issue14585_review.json",
            "configs/quality/external_resource_inventory_issue15128_review.json",
            "configs/quality/external_resource_inventory_15174_catalog_review.json",
            "configs/quality/external_resource_inventory_15174_main_review.json",
            "configs/quality/external_resource_inventory_pr15181_singleflight_review.json",
            "configs/quality/external_resource_inventory_pr15196_core_followup_review.json",
            "configs/quality/external_resource_inventory_pr15228_architecture_review.json",
            "configs/quality/external_resource_inventory_15239_review.json",
            "configs/quality/external_resource_inventory_15242_review.json",
            "configs/quality/external_resource_inventory_15251_review.json",
            "configs/quality/external_resource_inventory_15252_review.json",
            "configs/quality/external_resource_inventory_15159_prep_review.json",
            "configs/quality/external_resource_inventory_15174_browser_freshness_review.json",
            "configs/quality/external_resource_inventory_pr14628_rf113_review.json",
            "configs/quality/external_resource_inventory_pr14729_review.json",
            "configs/quality/external_resource_inventory_pr14732_review.json",
        ),
        (
            EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
            EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
        ),
    ),
    # Parent-structure port mirrors. The port inventory, the runtime-checkable
    # completeness gate, and the public export surface own these documents.
    "docs/04-reference/domain/ports.md": (
        "tests/architecture/test_domain_ports_inventory_gate.py",
        "tests/architecture/test_domain_ports_stub_parity.py",
        "tests/architecture/test_runtime_checkable_completeness.py",
        "tests/architecture/test_port_contracts.py",
        "tests/architecture/test_domain_public_api.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "src/bioetl/domain/README.md": (
        "tests/architecture/test_domain_public_api.py",
        "tests/architecture/test_lazy_export_public_api_inventory.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "configs/quality/external_resource_inventory_pr13387_composite_gold_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13398_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13485_iuphar_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_issue13518_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13649_final_boundary_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_issue13520_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13835_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_issue13770_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13608_ex008_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13608_ex008_mypy_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13609_ex014_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13625_ex011_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13629_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13690_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13690_arch_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13690_baseexception_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13690_loccap_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13634_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13693_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13714_ex002_rematch_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13724_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13724_sonar_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13724_review_followup.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13764_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13724_ci_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "tests/unit/scripts/ai/mcp/support/test_uv_resolver.sh": (
        "tests/unit/scripts/ai/mcp/support/test_uv_resolver.py",
    ),
    "configs/quality/external_resource_inventory_pr13722_gate_red_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13656_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13624_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13644_ex010_arch_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13644_ex010_mainsync_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13644_ex010_mainsync2_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13644_ex010_mainsync3_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13644_ex010_mypy_status_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13644_ex010_mainsync4_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13644_ex010_mainsync5_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13644_ex010_rematch_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13644_ex010_recovery_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13644_ex010_status_isort_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13644_ex010_private_import_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13644_ex010_mainsync6_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13644_ex010_mainsync7_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13644_ex010_fingerprint_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13644_ex010_codex_p2_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13644_ex010_codex_p2_rows_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13591_coderabbit_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13591_ex010_rematch_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13606_ex004_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    # EX-004 (#13517) cursor inventory receipt; keep owners identical to sibling reviews.
    "configs/quality/external_resource_inventory_pr13517_ex004_cursor_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13642_ex004_rematch_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13713_ex014_rematch_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13517_remainder_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13687_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13702_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13606_ex008_merge_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13615_ex002_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13659_ex002_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_issue13547_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13414_iuphar_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13475_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13590_t04_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13438_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external-resource-requalification-pr13402.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external-resource-requalification-pr13402-main-merge.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13401_replay_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13355_rematch_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13342_sync_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13348_rematch_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr12751_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
    ),
    "docs/00-project/governance/05-github-policy.md": (
        GITHUB_ACTIONS_RUNTIME_POLICY_TEST,
        "tests/architecture/test_root_hygiene_workflow.py",
    ),
    **dict.fromkeys(
        (
            "docs/reports/evidence/project-test-health/SUMMARY.md",
            "docs/reports/evidence/project-test-health/metadata.yaml",
            "docs/reports/evidence/project-test-health/shard_registry.yaml",
        ),
        ("tests/architecture/test_governance_freshness_protocol.py",),
    ),
    "reports/quality/pytest-nodeid-inventory.json": (
        "tests/unit/scripts/qa/test_build_pytest_nodeid_inventory.py",
    ),
    "reports/quality/quality-move-qm08/reference_decisions.json": (
        "tests/unit/scripts/engineering/qa/test_verify_quality_move.py",
    ),
    "configs/quality/quality_move_qm09_reference_decisions.json": (
        "tests/unit/scripts/engineering/qa/test_verify_quality_move.py",
    ),
    "configs/quality/external_resource_inventory_pr12728_hotspot_move_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr12748_status_cache_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr12751_main_merge_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr12755_main_merge_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr12755_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13266_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13281_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13329_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13324_gold_writer_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13328_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13328_workflow_resume_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13346_dq_alias_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13344_fk_restoration_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13360_rf002_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13400_iuphar_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13400_cache_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_pr13400_main_merge_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/external_resource_inventory_issue13285_decisions.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "configs/quality/composite_ownership.yaml": (
        "tests/architecture/test_composite_ownership.py",
    ),
    "scripts/engineering/README.md": (
        SCRIPTS_INVENTORY_MANIFEST_TEST,
        "tests/architecture/test_scripts_inventory_discovery.py",
    ),
    ".gitleaksignore": (
        "tests/architecture/test_secret_shape_and_operator_guide_contracts.py",
    ),
    "reports/architecture/f-09-conformance-matrix-report.md": (
        "tests/architecture/test_adapter_port_conformance.py",
    ),
    "reports/engineering/qm_07_report.md": (
        "tests/architecture/qm_07/test_qm07_cold_imports_isolated.py",
        "tests/architecture/qm_07/test_gate_evaluators.py",
        "tests/architecture/qm_07/test_distribution_isolation.py",
        "tests/architecture/qm_07/test_qm07_cold_imports.py",
    ),
    **dict.fromkeys(
        (
            "reports/qm07/acceptance.md",
            "reports/qm07/passport.md",
        ),
        ("tests/architecture/test_qm07_cold_imports.py",),
    ),
    "reports/engineering/app-002-port-map/report.md": (
        "tests/architecture/test_port_contracts.py",
        "tests/architecture/test_application_services_cross_subdomain_imports.py",
        "tests/unit/application/ports/test_application_ports_no_factory_aliases.py",
    ),
    "reports/engineering/SEC-002_audit_report.md": (
        "tests/security/test_pubmed_xxe_mitigation.py",
        "tests/unit/application/pipelines/pubmed/test_xml_parser.py",
    ),
    "reports/engineering/cache_preflight_experiment_report.md": (
        "tests/architecture/test_setup_python_uv_cache_policy.py",
        "tests/architecture/test_conftest_session_caches.py",
        "tests/architecture/test_pr_gate_complete.py",
    ),
    ".github/workflows/docs.yml": (
        "tests/architecture/test_docs_governance_workflow.py",
        "tests/architecture/test_diagram_nightly_workflow.py",
        GITHUB_ACTIONS_RUNTIME_POLICY_TEST,
    ),
    "reports/audit-runs/20261025-p17-002/P17-002-reusable-workflows-audit.md": (
        "tests/unit/scripts/ci/test_check_reusable_workflow_pins.py",
        GITHUB_ACTIONS_RUNTIME_POLICY_TEST,
    ),
    **dict.fromkeys(
        (
            "reports/audit-runs/20261026-p17-003-external-callers.md",
            "reports/audit-runs/20261026-p17-003-external-callers/evidence.json",
        ),
        (
            "tests/unit/scripts/ci/test_check_reusable_workflow_pins.py",
            GITHUB_ACTIONS_RUNTIME_POLICY_TEST,
        ),
    ),
    **dict.fromkeys(
        (
            "reports/evidence/12485/criterion_to_evidence.md",
            "reports/ledger12457_handoff.json",
        ),
        (
            "tests/architecture/test_config_topology_docs_drift.py",
            "tests/unit/application/composite/checkpoint/test_checkpoint_runtime.py",
            "tests/unit/domain/control_plane/test_run_ledger_replay.py",
        ),
    ),
    "reports/quality/low-coverage-6045-revalidation.xml": (
        "tests/unit/scripts/qa/test_refresh_governance_artifacts.py",
    ),
    **dict.fromkeys(
        (
            "reports/coverage/pr12323-missing-modules-coverage.xml",
            "reports/coverage/pr13625-ex011-missing-modules.xml",
            "reports/coverage/pr13624-reviewed-candidate-modules.xml",
            "reports/coverage/pr13591-iuphar-candidate-modules.xml",
            "reports/coverage/pr13690-c78413e6-missing-modules.xml",
            "reports/coverage/pr13690-5879f9ca-architecture-module-coverage.xml",
            "reports/coverage/rf13862-iuphar-archive-coverage.xml",
            "reports/coverage/iuphar-ec-13865-scope.xml",
            "reports/coverage/pr13902-merge-missing-modules.xml",
            "reports/coverage/grafana-followup-11-modules.xml",
            "reports/coverage/pr13972-postmerge-coverage.xml",
            "reports/coverage/runtime-basics-targeted-5795.xml",
            "reports/quality/ex007-candidate-coverage.xml",
            "reports/quality/target-classification-coverage-20261222.xml",
            "reports/quality/target-classification-coverage-20261222.json",
            "reports/quality/target-v40-rollback-coverage-20261222.xml",
            "reports/quality/target-v40-rollback-coverage-20261222.json",
            "configs/quality/pr14173-parent-modules-coverage.xml",
        ),
        MODULE_COVERAGE_INVENTORY_FRESHNESS_TESTS,
    ),
    "reports/observability/runtime_cardinality_review_deac-20261222_receipt.json": (
        OBSERVABILITY_METRIC_GOVERNANCE_TEST,
        "tests/unit/repo_backed/scripts/test_report_observability_metric_inventory_cli.py",
    ),
    "reports/quality/response-body-13160-coverage.xml": (
        "tests/architecture/test_module_coverage_inventory_freshness.py",
        "tests/unit/infrastructure/adapters/http/test_response_budgets.py",
        "tests/unit/infrastructure/export/test_csv_exporter.py",
    ),
    "reports/quality/issue-12474-api-owner-brief.md": (
        DOCUMENTATION_CLEANUP_INVENTORY_TEST,
        CHECK_DOC_LINKS_GUARDRAILS_TEST,
    ),
    "reports/quality/issue-12474-ci-parity-evidence.md": (
        *ISSUE_12475_PHYSICAL_PARITY_TESTS,
        "tests/unit/scripts/engineering/ci/test_physical_schema_parity.py",
    ),
    "reports/quality/issue-12475-physical-parity-evidence.md": (
        *ISSUE_12475_PHYSICAL_PARITY_TESTS,
    ),
    **dict.fromkeys(
        (
            "reports/quality/12478-evidence/test_pipeline_graceful_shutdown_e2e_exit_code.txt",
            "reports/quality/12478-evidence/test_pipeline_graceful_shutdown_e2e_stderr.log",
            "reports/quality/12478-evidence/test_pipeline_graceful_shutdown_e2e_stdout.log",
        ),
        ("tests/e2e/test_pipeline_graceful_shutdown_e2e.py",),
    ),
    "docs/05-operations/runbooks/incident-response.md": (
        PROMETHEUS_RULES_CONFIG_TEST,
        INCIDENT_RUNBOOK_ALERT_SEMANTICS_TEST,
    ),
    "docs/05-operations/runbooks/pipeline-failure-critical.md": (
        INCIDENT_RUNBOOK_ALERT_SEMANTICS_TEST,
        PROMETHEUS_RULES_CONFIG_TEST,
    ),
    "docs/05-operations/runbooks/branch-hygiene-wave.md": (
        "tests/unit/scripts/repo/test_branch_hygiene.py",
    ),
    "docs/05-operations/runbooks/stale-lock.md": (
        INCIDENT_RUNBOOK_ALERT_SEMANTICS_TEST,
    ),
    "docs/05-operations/runbooks/workflow-control-plane.md": (
        "tests/unit/application/services/test_selected_snapshot_resume_contracts.py",
        "tests/unit/application/services/test_workflow_child_archive_contract.py",
    ),
    "docs/05-operations/runbooks/checkpoint-debugging.md": (
        "tests/unit/application/services/test_observability_workflow_service.py",
    ),
    # RF-008: run-id preflight + deployed replay readiness own this runbook.
    "docs/04-reference/domain/workflow-state-machine.md": (
        "tests/unit/application/services/control_plane/workflow/test_execution_resume_support.py",
    ),
    "docs/05-operations/runbooks/run-manifest-inspection.md": (
        "tests/unit/scripts/ops/docker/test_verify_report_bind.py",
        "tests/integration/test_deployed_replay_readiness.py",
    ),
    "docs/04-reference/contracts/run-manifest-ledger.md": (
        "tests/unit/infrastructure/control_plane/test_live_root_manifest_record.py",
        MANIFEST_VALIDATION_CATALOG_TEST,
    ),
    "docs/00-project/RULES.md": (
        INCIDENT_RUNBOOK_ALERT_SEMANTICS_TEST,
        PROMETHEUS_RETENTION_TEST,
    ),
    "reports/engineering/SCHEMA-001_execution_evidence.md": (
        "tests/unit/scripts/test_verify_schema_parity.py",
        "tests/unit/scripts/ops/data/test_check_delta_integrity.py",
    ),
    **dict.fromkeys(
        (
            ".github/workflows/architecture-docs-nightly.yml",
            ".github/workflows/branch-hygiene.yml",
            ".github/workflows/chembl-baseline-smoke.yml",
            ".github/workflows/codeql.yml",
            ".github/workflows/coderabbit.yml",
            ".github/workflows/commit-lint.yml",
            ".github/workflows/consolidation-gates.yml",
            ".github/workflows/contract-governance-fast-check.yml",
            ".github/workflows/contract-tests.yml",
            ".github/workflows/dashboard-render-host.yml",
            ".github/workflows/dependency-review.yml",
            ".github/workflows/diagram-nightly.yml",
            ".github/workflows/docs-kpi-weekly.yml",
            ".github/workflows/e2e-matrix-health.yml",
            ".github/workflows/github-settings-quarterly-review.yml",
            ".github/workflows/import-linter.yml",
            ".github/workflows/mutation-testing.yml",
            ".github/workflows/nightly-replay-parity.yml",
            ".github/workflows/nightly.yml",
            ".github/workflows/performance-nightly.yml",
            ".github/workflows/port-contracts.yml",
            ".github/workflows/pr-hygiene.yml",
            ".github/workflows/provider-contract-drift.yml",
            ".github/workflows/quality-debt-weekly.yml",
            ".github/workflows/release.yml",
            # Retired paths still need owning checks when removed in a PR.
            ".github/workflows/reusable-mermaid-setup.yml",
            ".github/workflows/reusable-setup.yml",
            ".github/workflows/root-hygiene.yml",
            ".github/workflows/router-v7-bridge.yml",
            ".github/workflows/schema-governance.yml",
            ".github/workflows/scorecard.yml",
            ".github/workflows/security.yml",
            ".github/workflows/skills-consistency.yml",
            ".github/workflows/stage0-cache-pair.yml",
            ".github/workflows/stage0-evidence-capture.yml",
            ".github/workflows/stage0-phase-profile.yml",
            ".github/workflows/stale.yml",
            ".github/workflows/tests.yml",
            TYPE_CHECKING_COLD_WORKFLOW,
            TYPE_CHECKING_WORKFLOW,
            ".github/workflows/zizmor.yml",
        ),
        (GITHUB_ACTIONS_RUNTIME_POLICY_TEST,),
    ),
    ".github/workflows/architecture-timing-pilot.yml": (
        GITHUB_ACTIONS_RUNTIME_POLICY_TEST,
        "tests/unit/scripts/ci/test_architecture_pilot.py",
    ),
    "scripts/engineering/ci/architecture_pilot_weights.json": (
        "tests/unit/scripts/ci/test_architecture_pilot.py",
    ),
    **dict.fromkeys(
        (
            "reports/observability/scenes-parity-ledger.json",
            "reports/observability/scenes-parity-ledger.md",
        ),
        (
            DASHBOARD_SCENES_PARITY_REPORT_TEST,
            DASHBOARD_SCENES_CONTRACT_TEST,
        ),
    ),
    "reports/observability/scenes-parity-ledger.md": (
        DASHBOARD_SCENES_PARITY_REPORT_TEST,
        DASHBOARD_SCENES_CONTRACT_TEST,
    ),
    ".github/workflows/dashboard-adaptive-profile.yml": (
        *DASHBOARD_LAYOUT_CONTRACT_TESTS,
        ADAPTIVE_DASHBOARD_PROFILE_TEST,
        DASHBOARD_SCENES_PARITY_REPORT_TEST,
        DASHBOARD_SCENES_CONTRACT_TEST,
        GITHUB_ACTIONS_RUNTIME_POLICY_TEST,
    ),
    ".github/workflows/dashboard-first-window-noscroll.yml": (
        *DASHBOARD_LAYOUT_CONTRACT_TESTS,
        GITHUB_ACTIONS_RUNTIME_POLICY_TEST,
    ),
    ".github/workflows/skills-consistency.yml": (
        GITHUB_ACTIONS_RUNTIME_POLICY_TEST,
        PUBLIC_FETCH_TEST,
    ),
    **dict.fromkeys(
        (
            "docs/00-project/ai/prompts/fragments/dashboard-requirements-audit.md",
            "docs/00-project/ai/prompts/library/audit/dashboard.md",
            "docs/00-project/ai/prompts/library/audit/grafana-layout.md",
            "scripts/engineering/qa/generate_dashboard_audit_roster.py",
        ),
        (
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
            DASHBOARD_FIRST_WINDOW_NOSCROLL_TEST,
            DASHBOARD_AUDIT_ROSTER_TEST,
        ),
    ),
    "docs/00-project/ai/prompts/REGISTRY.yaml": (
        "tests/unit/scripts/ai/test_prompt_library.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    **dict.fromkeys(
        (
            "docs/00-project/ai/prompts/library/audit/grafana-data.md",
            "docs/00-project/ai/prompts/library/audit/grafana-master.md",
        ),
        (
            GRAFANA_DASHBOARD_PROVISIONING_TEST,
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    **dict.fromkeys(
        (
            TYPE_CHECKING_WORKFLOW,
            TYPE_CHECKING_COLD_WORKFLOW,
            "scripts/engineering/dev/run_mypy.sh",
            "scripts/engineering/dev/run_mypy.ps1",
            "scripts/engineering/dev/zed_mypy.py",
            "configs/quality/github_required_checks.yaml",
        ),
        (MYPY_TARGET_CONTRACT_TEST,),
    ),
    **dict.fromkeys(
        (
            TYPE_CHECKING_WORKFLOW,
            TYPE_CHECKING_COLD_WORKFLOW,
        ),
        (GITHUB_ACTIONS_RUNTIME_POLICY_TEST, MYPY_TARGET_CONTRACT_TEST),
    ),
    **dict.fromkeys(
        (
            "reports/app-001-audit.md",
            "reports/audit/AUDIT-20261022-APP-001-Cancellation.md",
        ),
        (
            "tests/unit/application/core/test_batch_execution_lifecycle.py",
            "tests/unit/application/core/test_derived_scan_budget.py",
            "tests/unit/application/core/test_pipeline_services.py",
            "tests/unit/application/core/test_health_aggregator.py",
            "tests/unit/application/core/test_heartbeat.py",
            "tests/unit/application/core/test_lock_release_callback_contract.py",
            "tests/unit/application/core/test_runner.py",
            "tests/unit/application/services/test_pipeline_runner_service.py",
            "tests/unit/application/services/run_reports/test_composite_report.py",
        ),
    ),
    # pack-v2.1 stage handoffs and their evidence logs are inventory surfaces
    # (not runtime code). Unmapped logs fail shadow-compare closed.
    **dict.fromkeys(
        (
            "reports/audit/pack-v2.1/P02-ddd-domain.md",
            "reports/audit/pack-v2.1/P02-invariant-runs.log",
            "reports/audit/pack-v2.1/domain-pylint-duplicate-code-scan.log",
            "reports/audit/pack-v2.1/domain-vulture-dead-code-scan.log",
            "reports/audit/pack-v2.1/P05-interfaces-contracts.md",
            "reports/audit/pack-v2.1/P13-test-system.md",
        ),
        DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "reports/audit/pack-v2.1/evidence_p12_parity.md": (
        DOCUMENTATION_CLEANUP_INVENTORY_TEST,
    ),
    "reports/audit/hygiene-passport.md": DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    "docs/reports/dashboard-ux-checks/2026-11-07.md": (
        DASHBOARD_UX_REPORT_FRESHNESS_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/reports/dashboard-ux-checks/2026-11-09.md": (
        DASHBOARD_UX_REPORT_FRESHNESS_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/reports/dashboard-ux-checks/2026-11-11.md": (
        DASHBOARD_UX_REPORT_FRESHNESS_TEST,
        DASHBOARD_OPERATOR_READABILITY_TEST,
        DASHBOARD_FIRST_WINDOW_NOSCROLL_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/reports/audit/N1_SHADOW_STATUS.md": NIGHTLY_SHADOW_TESTS,
    "src/bioetl/infrastructure/adapters/decorators/README.md": (
        DOCUMENTATION_CLEANUP_INVENTORY_TEST,
    ),
    "reports/engineering/SEC-003_audit_report.md": (
        "tests/unit/domain/services/test_composite_metadata_helpers.py",
    ),
    # N1 coordinator status note (sibling of reports/governance/n1-shadow-window/).
    "reports/governance/n1-shadow-window-status.md": NIGHTLY_SHADOW_TESTS,
    "docs/04-reference/environment-variables.md": (
        DOCKER_RUNTIME_CONTRACT_TEST,
        DOCUMENTATION_CLEANUP_INVENTORY_TEST,
    ),
    "reports/quality/total-tech-debt-audit-main-current.md": (
        "tests/unit/scripts/engineering/qa/test_technical_debt_audit_registry.py",
    ),
    "reports/quality/external-resource-inventory.md": (
        EXTERNAL_RESOURCE_INVENTORY_TEST,
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "scripts/engineering/qa/README.md": (
        EXTERNAL_RESOURCE_INVENTORY_TEST,
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        SCRIPTS_INVENTORY_MANIFEST_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    **dict.fromkeys(
        (
            "configs/quality/external_resource_inventory.json",
            "configs/quality/external_resource_inventory/part-01.json",
            "configs/quality/external_resource_inventory/part-02.json",
            "configs/quality/external_resource_inventory/part-03.json",
            "configs/quality/external_resource_inventory/part-04.json",
            "configs/quality/external_resource_inventory/part-05.json",
            "configs/quality/external_resource_inventory/part-06.json",
        ),
        (EXTERNAL_RESOURCE_INVENTORY_TEST, EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST),
    ),
    **dict.fromkeys(
        (
            "configs/quality/external_resource_inventory_pr13506_review.json",
            "configs/quality/external_resource_inventory_pr13571_review.json",
            "configs/quality/external_resource_inventory_pr13587_review.json",
            "configs/quality/external_resource_inventory_pr13585_t03_review.json",
            "configs/quality/external_resource_inventory_pr13585_t03_mypy_review.json",
            "configs/quality/external_resource_inventory_pr13554_review.json",
            "configs/quality/external_resource_inventory_pr13555_review.json",
            "configs/quality/external_resource_inventory_pr13502_review.json",
            "configs/quality/external_resource_inventory_pr13507_sync_review.json",
            "configs/quality/external_resource_inventory_cc52_source_review.json",
            "configs/quality/external_resource_inventory_qm08_review.json",
            "configs/quality/external_resource_inventory_qm09_review.json",
            "configs/quality/external_resource_inventory_pr12688_rf002_review.json",
            "configs/quality/external_resource_inventory_pr12728_review.json",
            "configs/quality/external_resource_inventory_pr12728_sonar_review.json",
            "configs/quality/external_resource_inventory_pr12728_main_merge_12737_review.json",
            "configs/quality/external_resource_inventory_pr12728_mypy_types_review.json",
            "configs/quality/external_resource_inventory_pr12730_rf001_004_review.json",
            "configs/quality/external_resource_inventory_pr12756_review.json",
            "configs/quality/external_resource_inventory_pr12756_main_12748_review.json",
            "configs/quality/external_resource_inventory_pr12756_main_12751_review.json",
            "configs/quality/external_resource_inventory_pr12756_main_12755_review.json",
            "configs/quality/external_resource_inventory_pr12756_main_12766_review.json",
            "configs/quality/external_resource_inventory_pr12763_report_root_review.json",
            "configs/quality/external_resource_inventory_pr12763_opener_protocol_review.json",
            "configs/quality/external_resource_inventory_pr12783_lf06_review.json",
            "configs/quality/external_resource_inventory_pr12786_composite_review.json",
            "configs/quality/external_resource_inventory_pr12782_lf07_review.json",
            "configs/quality/external_resource_inventory_pr12838_hygiene_review.json",
            "configs/quality/external_resource_inventory_pr12848_http_proxy_review.json",
            "configs/quality/external_resource_inventory_pr12889_chembl_review.json",
            "configs/quality/external_resource_inventory_pr12892_replay_review.json",
            "configs/quality/external_resource_inventory_pr12916_runtime_review.json",
            "configs/quality/external_resource_inventory_pr12957_organism_review.json",
            "configs/quality/external_resource_inventory_pr12959_chembl_types_review.json",
            "configs/quality/external_resource_inventory_pr12965_rehydrate_review.json",
            "configs/quality/external_resource_inventory_pr12977_review.json",
            "configs/quality/external_resource_inventory_pr12966_aggregate_events_review.json",
            "configs/quality/external_resource_inventory_pr12929_class_lane_review.json",
            "configs/quality/external_resource_inventory_pr12929_domain_accounting_review.json",
            "configs/quality/external_resource_inventory_pr12929_valueerror_review.json",
            "configs/quality/external_resource_inventory_pr13061_review.json",
            "configs/quality/external_resource_inventory_pr13166_review.json",
            "configs/quality/external_resource_inventory_pr13166_silver_review.json",
            "configs/quality/external_resource_inventory_pr13166_packaged_root_review.json",
            "configs/quality/external_resource_inventory_pr13166_dq_data_dir_review.json",
            "configs/quality/external_resource_inventory_pr13166_metrics_fold_review.json",
            "configs/quality/external_resource_inventory_pr13166_pagination_abort_review.json",
            "configs/quality/external_resource_inventory_pr13166_import_owners_review.json",
            "configs/quality/external_resource_inventory_pr13166_delta_evolution_review.json",
            "configs/quality/external_resource_inventory_pr13166_review_findings_review.json",
            "configs/quality/external_resource_inventory_pr13166_schema_selection_review.json",
            "configs/quality/external_resource_inventory_pr13166_assembly_ownership_review.json",
            "configs/quality/external_resource_inventory_pr13166_legacy_receipt_review.json",
            "configs/quality/external_resource_inventory_pr13166_row_lifecycle_review.json",
            "configs/quality/external_resource_inventory_pr13166_replay_preflight_review.json",
            "configs/quality/external_resource_inventory_pr13166_eager_reader_review.json",
            "configs/quality/external_resource_inventory_pr13166_template_lifecycle_review.json",
            "configs/quality/external_resource_inventory_pr13166_workflow_replay_review.json",
            "configs/quality/external_resource_inventory_pr13166_batch_writer_review.json",
            "configs/quality/external_resource_inventory_pr13166_deferred_evidence_scope_review.json",
            "configs/quality/external_resource_inventory_pr13166_runtime_dq_review.json",
            "configs/quality/external_resource_inventory_pr13166_writer_boundaries_review.json",
            "configs/quality/external_resource_inventory_pr13092_review.json",
            "configs/quality/external_resource_inventory_pr13090_lineage_lock_review.json",
            "configs/quality/external_resource_inventory_pr13113_review.json",
            "configs/quality/external_resource_inventory_pr13113_refactor_review.json",
            "configs/quality/external_resource_inventory_pr13113_main_f2f4_merge_review.json",
            "configs/quality/external_resource_inventory_pr13113_main_13118_review.json",
            "configs/quality/external_resource_inventory_pr13113_s5886_tip_review.json",
            "configs/quality/external_resource_inventory_pr13133_platform_narrowing_review.json",
            "configs/quality/external_resource_inventory_pr13133_main_66ef9357_review.json",
            "configs/quality/external_resource_inventory_pr13133_main_c41cd6_review.json",
            "configs/quality/external_resource_inventory_pr13133_accepted_main_review.json",
            "configs/quality/external_resource_inventory_pr13168_review.json",
            "configs/quality/external_resource_inventory_ci_complexity_baseline_20261118_review.json",
            "configs/quality/external-resource-requalification-pr13626.json",
            "configs/quality/external-resource-requalification-pr13643.json",
            "configs/quality/external-resource-requalification-pr14222.json",
            "configs/quality/external-resource-requalification-pr14568.json",
            "configs/quality/external-resource-requalification-pr14695.json",
            "configs/quality/external-resource-requalification-pr14721.json",
            "configs/quality/external-resource-requalification-pr14706.json",
            "configs/quality/external-resource-requalification-pr14716.json",
            "configs/quality/external-resource-requalification-pr14718.json",
            "configs/quality/external-resource-requalification-pr14718-parent-matrix.json",
            "configs/quality/external-resource-requalification-pr14718-sim114.json",
            "configs/quality/external-resource-requalification-pr14718-typed-review.json",
            "configs/quality/external-resource-requalification-pr14718-main-14693.json",
            "configs/quality/external-resource-requalification-pr14724.json",
            "configs/quality/external_resource_inventory_pr14728_review.json",
            "configs/quality/external_resource_inventory_grafana_audit_15127_review.json",
            "configs/quality/external_resource_inventory_grafana_audit_15127_followup_review.json",
            "configs/quality/external_resource_inventory_grafana_audit_15127_merge_review.json",
            "configs/quality/external_resource_inventory_grafana_audit_15127_publication_review.json",
            "configs/quality/external_resource_inventory_run_explorer_15137_review.json",
            "configs/quality/external-resource-requalification-pr14730.json",
            "configs/quality/external-resource-requalification-pr14753.json",
            "configs/quality/external-resource-requalification-pr15058.json",
            "configs/quality/external-resource-requalification-pr15107.json",
            "configs/quality/external-resource-requalification-pr15162.json",
            "configs/quality/external-resource-requalification-pr15171.json",
            "configs/quality/external-resource-requalification-15154.json",
            "configs/quality/external-resource-requalification-15159-regression-prep.json",
            "configs/quality/external-resource-requalification-15159-complexity.json",
            "configs/quality/external-resource-requalification-15158.json",
            "configs/quality/external-resource-requalification-15158-owner-admission.json",
            "configs/quality/external-resource-requalification-15158-populated-hold-audit.json",
            "configs/quality/external-resource-requalification-15159-rollback.json",
            "configs/quality/external-resource-requalification-15159-v40-operational.json",
            "configs/quality/external-resource-requalification-15159-v37-joined-identity.json",
            "configs/quality/external-resource-requalification-15199-main-sync.json",
            "configs/quality/external-resource-requalification-15159-v40-silver-identity.json",
            "configs/quality/external-resource-requalification-15159-v40-silver-canonical-identity.json",
            "configs/quality/external-resource-requalification-15159-v40-silver-rf117.json",
            "configs/quality/external-resource-requalification-15159-v40-silver-main-sync.json",
            "configs/quality/external-resource-requalification-15210-xenon.json",
            "configs/quality/external-resource-requalification-15158-ai-v1.json",
            "configs/quality/external-resource-requalification-15158-rf113-scope-v1.json",
            "configs/quality/external-resource-requalification-15158-rf113-reserve-v1.json",
            "configs/quality/external-resource-requalification-15158-rf113-reserve-main-sync.json",
            "configs/quality/external-resource-requalification-15158-rf113-reserve-format.json",
            "configs/quality/external-resource-requalification-15158-ai-scope-main-rebind.json",
            "configs/quality/external-resource-requalification-15158-ai-scope-main-sync.json",
            "configs/quality/external-resource-requalification-15158-rf003-owner-qualification.json",
            "configs/quality/external-resource-requalification-15199-rf117-final.json",
            "configs/quality/external-resource-requalification-15153-15156.json",
            "configs/quality/external-resource-requalification-15155.json",
            "configs/quality/external-resource-requalification-15156.json",
            "configs/quality/external_resource_inventory_issue14566_review.json",
            "configs/quality/external_resource_inventory_issue14387_review.json",
            "configs/quality/external_resource_inventory_issue14479_review.json",
            "configs/quality/external_resource_inventory_issue14476_review.json",
            "configs/quality/external_resource_review_15317.json",
            "configs/quality/external_resource_review_15322.json",
            "configs/quality/external_resource_review_15390.json",
            "configs/quality/external_resource_review_15412.json",
            "configs/quality/external_resource_inventory_15443_review.json",
            "configs/quality/external_resource_inventory_15489_review.json",
            "configs/quality/external_resource_inventory_15494_review.json",
            "configs/quality/external_resource_inventory_15503_review.json",
            "configs/quality/external_resource_inventory_15443_browse_review.json",
            "configs/quality/external_resource_inventory_15444_chain_review.json",
            "configs/quality/external_resource_inventory_15449_selected_review.json",
        ),
        (
            EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
            EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
        ),
    ),
    "configs/quality/external_resource_inventory_pr12651_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_TEST,
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
    ),
    "configs/quality/external_resource_inventory_pr12651_main_merge_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_TEST,
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
    ),
    **dict.fromkeys(
        (
            "reports/epoch2208/b/12371_b_handoff.md",
            "reports/epoch2208/b/architecture_collection.txt",
            "reports/epoch2208/b/benchmark.md",
        ),
        DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/security/export-policy.md": (
        "tests/integration/test_version_pinned_export.py",
        "tests/unit/application/services/test_export_execution.py",
        "tests/unit/application/services/test_export_manifests.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "reports/evidence/14018/coverage.md": (
        "tests/unit/infrastructure/storage/test_target_migration_journal_io.py",
        "tests/unit/infrastructure/storage/test_composite_target_pair_recovery.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "reports/test_failure_analysis.md": DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    "reports/12375_b_repeat_blocker.md": DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    "reports/12375_restart_c_no_change_report.md": DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    **dict.fromkeys(
        (
            "reports/audit-runs/12553-runtime-acceptance/README.md",
            "reports/audit-runs/12553-runtime-acceptance/glob-walk-normal-junit.xml",
            "reports/audit-runs/12553-runtime-acceptance/glob-walk-normal-stdout.txt",
            "reports/audit-runs/12553-runtime-acceptance/negative-control-junit.xml",
            "reports/audit-runs/12553-runtime-acceptance/negative-control-stdout.txt",
            "reports/audit-runs/12553-runtime-acceptance/reentrant-lock-normal-junit.xml",
            "reports/audit-runs/12553-runtime-acceptance/review-controls-junit.xml",
            "reports/audit-runs/12553-runtime-acceptance/review-controls-stdout.txt",
        ),
        (
            "tests/unit/infrastructure/observability/metric_inventory/test_lifecycle_glob_walk.py",
            "tests/unit/infrastructure/observability/metric_inventory/test_lifecycle_reentrant_lock.py",
            "tests/unit/infrastructure/observability/metric_inventory/test_lifecycle_reentrant_lock_negative.py",
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    "reports/12553_runtime_acceptance_report.md": (
        DOCUMENTATION_CLEANUP_INVENTORY_TESTS
    ),
    **dict.fromkeys(
        (
            "docs/ci/gate-platform-matrix-full.md",
            "reports/audit/ci1-03-pr-description.txt",
        ),
        DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    **dict.fromkeys(
        (
            "reports/audit/nightly-checkout-summary.md",
            "reports/audit/nightly-checkout-table.json",
        ),
        DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    **dict.fromkeys(
        (
            "reports/observability/live-fixes-r6/LF1-11/contract-evidence.json",
            "reports/observability/live-fixes-r6/LF1-11/manifest-show.txt",
            "reports/observability/live-fixes-r6/LF1-11/manifest-validation.json",
            "reports/observability/live-fixes-r6/LF1-11/manifest.json",
            "reports/observability/live-fixes-r6/LF1-11/report.md",
        ),
        (
            MANIFEST_VALIDATION_CATALOG_TEST,
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    "reports/observability/live-fixes-r6/LF1-02/report.md": DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    "reports/observability/live-fixes-r6/LF1-20/report.md": (
        "tests/integration/test_dux6_residual_contracts.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    **dict.fromkeys(
        (
            "reports/observability/live-fixes-r6/LF1-28/machine-readable-receipt.json",
            "reports/observability/live-fixes-r6/LF1-28/report.md",
        ),
        (*DOCUMENTATION_CLEANUP_INVENTORY_TESTS,),
    ),
    "reports/observability/live-fixes-r6/LF1-23/report.md": (
        "tests/unit/repo_backed/scripts/ops/observability/test_grafana_live_audit_tooling.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    **dict.fromkeys(
        (
            "reports/observability/live-fixes-r6/LF1-22/checksums.txt",
            "reports/observability/live-fixes-r6/LF1-22/machine_readable_receipt.json",
            "reports/observability/live-fixes-r6/LF1-22/report.md",
        ),
        (
            "tests/unit/repo_backed/scripts/ops/observability/test_lint_dashboard_phase2.py",
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    **dict.fromkeys(
        (
            "reports/observability/live-fixes-r6/LF1-24/checksums.txt",
            "reports/observability/live-fixes-r6/LF1-24/machine_readable_receipt.json",
            "reports/observability/live-fixes-r6/LF1-24/report.md",
        ),
        (
            "tests/unit/scripts/ops/observability/test_workflow_scope.py",
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    **dict.fromkeys(
        (
            "reports/observability/live-fixes-r6/LF1-25/checksums.txt",
            "reports/observability/live-fixes-r6/LF1-25/machine_readable_receipt.json",
            "reports/observability/live-fixes-r6/LF1-25/report.md",
        ),
        (
            "tests/unit/interfaces/http/test_selector_options_cache.py",
            GRAFANA_SELECTOR_CONTRACT_TEST,
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    **dict.fromkeys(
        (
            "reports/observability/live-fixes-r6/LF1-26/checksums.txt",
            "reports/observability/live-fixes-r6/LF1-26/machine_readable_receipt.json",
            "reports/observability/live-fixes-r6/LF1-26/report.md",
        ),
        (
            "tests/integration/test_grafana_empty_state_contracts.py",
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    **dict.fromkeys(
        (
            "reports/observability/live-fixes-r6/LF1-30/checksums.txt",
            "reports/observability/live-fixes-r6/LF1-30/machine_readable_receipt.json",
            "reports/observability/live-fixes-r6/LF1-30/report.md",
        ),
        (
            "tests/unit/interfaces/http/test_run_explorer_selected_state.py",
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    **dict.fromkeys(
        (
            "reports/observability/live-fixes-r6/LF1-31/checksums.txt",
            "reports/observability/live-fixes-r6/LF1-31/machine_readable_receipt.json",
            "reports/observability/live-fixes-r6/LF1-31/report.md",
        ),
        (
            MANIFEST_VALIDATION_CATALOG_TEST,
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    "reports/observability/live-fixes-r6/LF1-14/report.md": DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    "reports/observability/live-fixes-r6/LF1-03/report.md": DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    **dict.fromkeys(
        (
            "reports/observability/live-fixes-r6/LF1-16/bioetl-incident-v1.json",
            "reports/observability/live-fixes-r6/LF1-16/report.json",
            "reports/observability/live-fixes-r6/LF1-16/report.md",
        ),
        (
            DASHBOARD_OPERATOR_READABILITY_TEST,
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    **dict.fromkeys(
        (
            "reports/observability/live-fixes-r6/LF1-06/checksums.txt",
            "reports/observability/live-fixes-r6/LF1-06/machine_readable_receipt.json",
            "reports/observability/live-fixes-r6/LF1-06/report.md",
        ),
        (GRAFANA_SELECTOR_CONTRACT_TEST, *DOCUMENTATION_CLEANUP_INVENTORY_TESTS),
    ),
    "reports/observability/live-fixes-r6/LF1-15/report.md": DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    "reports/observability/live-fixes-r6/LF1-04/checksums.txt": (
        GRAFANA_SELECTOR_CONTRACT_TEST,
        GRAFANA_VARIABLE_REFERENCE_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "reports/observability/live-fixes-r6/LF1-04/machine-readable-receipt.json": (
        GRAFANA_SELECTOR_CONTRACT_TEST,
        GRAFANA_VARIABLE_REFERENCE_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "reports/observability/live-fixes-r6/LF1-04/panel-9701.json": (
        GRAFANA_SELECTOR_CONTRACT_TEST,
        GRAFANA_VARIABLE_REFERENCE_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "reports/observability/live-fixes-r6/LF1-04/queries.json": (
        GRAFANA_SELECTOR_CONTRACT_TEST,
        GRAFANA_VARIABLE_REFERENCE_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    **dict.fromkeys(
        (
            "reports/observability/live-fixes-r6/LF1-21/live-panel-audit.json",
            "reports/observability/live-fixes-r6/LF1-21/report.md",
        ),
        (
            "tests/unit/repo_backed/scripts/ops/observability/test_grafana_live_audit_tooling.py",
            "tests/unit/repo_backed/scripts/ops/observability/test_grafana_live_audit_http_backend.py",
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    "reports/observability/live-fixes-r6/LF1-18/report.md": (
        GRAFANA_VARIABLE_REFERENCE_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "reports/observability/live-fixes-r6/LF1-04/report.md": (
        GRAFANA_SELECTOR_CONTRACT_TEST,
        GRAFANA_VARIABLE_REFERENCE_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "reports/audit/comp-004-runtime/verification_report.md": (
        DOCUMENTATION_CLEANUP_INVENTORY_TESTS
    ),
    **dict.fromkeys(
        (
            "reports/engineering/12375-a/consumers.md",
            "reports/engineering/12375-a/handoff.md",
            "reports/engineering/12375-a/profile_summary.md",
        ),
        DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "reports/engineering/blocker-12364.md": DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    "reports/engineering/12380_acceptance_report.md": (
        DOCUMENTATION_CLEANUP_INVENTORY_TESTS
    ),
    "reports/12371-restart-c/handoff_report.md": (
        DOCUMENTATION_CLEANUP_INVENTORY_TESTS
    ),
    "reports/12371-restart-c/separated_diffs.diff": (
        DOCUMENTATION_CLEANUP_INVENTORY_TESTS
    ),
    "reports/engineering/benchmarks/jules/restart-2208-12377-a/BLOCKER.md": (
        DOCUMENTATION_CLEANUP_INVENTORY_TESTS
    ),
    "reports/quality/12475_a_debt_gate_blocker_raw.txt": (
        DOCUMENTATION_CLEANUP_INVENTORY_TESTS
    ),
    "reports/quality/AUDIT-20261022-3.1-epoch2208-A-report.md": (
        DOCUMENTATION_CLEANUP_INVENTORY_TESTS
    ),
    "reports/quality/AUDIT-20261022-3.1-epoch2208-A.json": (
        DOCUMENTATION_CLEANUP_INVENTORY_TESTS
    ),
    **dict.fromkeys(
        (
            "CHANGELOG.md",
            "docs/00-project/00-map.md",
            "docs/00-project/rules-summary.md",
            "docs/02-architecture/00-overview.md",
            "docs/02-architecture/system-context.md",
        ),
        ("tests/architecture/test_docs_version_sync.py",),
    ),
    "docs/00-project/index.md": (
        "tests/unit/scripts/engineering/repo/test_check_version_consistency.py",
    ),
    ".coderabbit.yaml": ("tests/architecture/test_coderabbit_config.py",),
    ".secrets.baseline": ("tests/architecture/test_antipatterns.py",),
    ".github/workflows/duplication-complexity.yml": (
        GITHUB_ACTIONS_RUNTIME_POLICY_TEST,
        "tests/architecture/test_tech_debt_issues_5811_5816_closeout.py",
    ),
    ".pre-commit-config.yaml": (
        "tests/architecture/test_scripts_inventory_discovery.py",
        MYPY_TARGET_CONTRACT_TEST,
    ),
    "scripts/engineering/ci/presubmit_gate.py": (
        "tests/unit/repo_backed/scripts/engineering/ci/test_presubmit_gate.py",
        MYPY_TARGET_CONTRACT_TEST,
    ),
    "configs/quality/observability_metric_inventory_allowlist.yaml": (
        OBSERVABILITY_METRIC_GOVERNANCE_TEST,
        "tests/unit/repo_backed/scripts/test_report_observability_metric_inventory_cli.py",
        "tests/architecture/test_tech_debt_issues_5811_5816_closeout.py",
    ),
    "configs/quality/debt_scorecard.yaml": (
        "tests/architecture/test_quality_debt_scorecard.py",
    ),
    "configs/quality/duplication_complexity_exemptions.yaml": (
        "tests/architecture/test_duplication_complexity_expiry_governance.py",
    ),
    "configs/quality/source_test_mapping_exceptions.yaml": (
        "tests/architecture/test_source_test_mapping_policy.py",
        "tests/architecture/test_source_test_facade_ownership.py",
    ),
    "configs/quality/package_cohesion_budget.yaml": (
        "tests/architecture/test_architecture_quality_scorecard.py",
    ),
    "configs/quality/time_seam_classification.yaml": (
        "tests/architecture/test_time_seam_classification.py",
    ),
    "docs/00-project/architecture-index.md": (
        "tests/architecture/test_documentation.py",
    ),
    "docs/00-project/governance/08-debt-ownership-playbook.md": (
        "tests/architecture/test_tech_debt_roadmap_7461_7465.py",
    ),
    "docs/02-architecture/01-domain-layer.md": (
        DOCUMENTATION_SYNC_TEST,
        "tests/architecture/test_domain_io_taint_inventory.py",
    ),
    "docs/02-architecture/current-state-inventory.md": (
        ARCH_S4_S9_GATES_TEST,
        "tests/unit/scripts/qa/test_topology_source_binding.py",
    ),
    "docs/03-guides/testing.md": (
        "tests/architecture/test_test_telemetry_governance.py",
    ),
    "docs/reports/evidence/project-package-topology/SUMMARY.md": (
        "tests/unit/scripts/qa/test_topology_source_binding.py",
    ),
    "docs/reports/evidence/project-test-health/SUMMARY.md": (
        "tests/architecture/test_governance_freshness_protocol.py",
        RUNTIME_AGENT_DOCS_DRIFT_TEST,
        "tests/unit/scripts/docs/test_check_drift_evidence_age.py",
    ),
    "Makefile": (
        "tests/unit/repo_backed/scripts/engineering/ci/test_makefile_benchmark_target.py",
    ),
    "Dockerfile.bioetl": (DOCKER_RUNTIME_CONTRACT_TEST,),
    "grafana/plugins/eslint-shared-config.mjs": (
        BRACES_BACKPORT_TEST,
        DASHBOARD_SCENES_CONTRACT_TEST,
        RESIDUAL_OSV_TEST,
    ),
    "docker-compose.yml": (
        DOCKER_RUNTIME_CONTRACT_TEST,
        "tests/unit/repo_backed/scripts/ops/docker/test_runtime_manager.py",
        DOCKER_RUNTIME_IDENTITY_TEST,
    ),
    "scripts/ops/runtime/docker/compose/alertmanager.yml": (
        DOCKER_RUNTIME_CONTRACT_TEST,
        PROMETHEUS_RULES_CONFIG_TEST,
    ),
    "scripts/ops/runtime/docker/docker_runtime_preflight.py": (
        DOCKER_RUNTIME_CONTRACT_TEST,
        "tests/unit/scripts/ops/docker/test_observability_release.py",
        DOCKER_RUNTIME_IDENTITY_TEST,
    ),
    "scripts/ops/runtime/docker/_observability_release.py": (
        DOCKER_RUNTIME_CONTRACT_TEST,
        "tests/unit/scripts/ops/docker/test_observability_release.py",
        DOCKER_RUNTIME_IDENTITY_TEST,
    ),
    "scripts/ops/runtime/docker/compose.ghcr.yml": (
        DOCKER_RUNTIME_CONTRACT_TEST,
        "tests/unit/repo_backed/scripts/ops/docker/test_runtime_manager_recovery_networks.py",
    ),
    "docs/DOCKER_QUICKSTART.md": (
        DOCKER_RUNTIME_CONTRACT_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "scripts/ops/observability/docker-compose.monitoring.audit.yml": (
        DOCKER_RUNTIME_CONTRACT_TEST,
        GRAFANA_DATASOURCE_PROVISIONING_TEST,
        "tests/unit/scripts/ops/observability/test_start_read_only_audit_stack.py",
    ),
    "scripts/ops/observability/start_read_only_audit_stack.py": (
        DOCKER_RUNTIME_CONTRACT_TEST,
        GRAFANA_DATASOURCE_PROVISIONING_TEST,
        "tests/unit/scripts/ops/observability/test_start_read_only_audit_stack.py",
    ),
    "docker-compose.monitoring.yml": (
        DOCKER_RUNTIME_CONTRACT_TEST,
        GRAFANA_DATASOURCE_PROVISIONING_TEST,
        DASHBOARD_OPERATOR_READABILITY_TEST,
        PROMETHEUS_RETENTION_TEST,
    ),
    "docker-compose.monitoring.render-hairpin.yml": (
        DOCKER_RUNTIME_CONTRACT_TEST,
        GRAFANA_DATASOURCE_PROVISIONING_TEST,
    ),
    "grafana/scripts/bootstrap-datasources.sh": (GRAFANA_DATASOURCE_PROVISIONING_TEST,),
    "grafana/provisioning/dashboards/bioetl.yaml": (
        ADAPTIVE_DASHBOARD_PROFILE_TEST,
        GRAFANA_DASHBOARD_PROVISIONING_TEST,
        GRAFANA_DATASOURCE_PROVISIONING_TEST,
    ),
    "docs/00-project/ai/skills/README.md": (AI_RUNTIME_GOVERNANCE_LINKS_TEST,),
    "docs/00-project/ai/skills/COMBINED-CATALOG.md": (
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/00-project/ai/skills/SKILLS-CATALOG.md": (CODEX_SKILL_AGENT_LINKS_TEST,),
    "docs/00-project/ai/skills/SKILLS-PRACTICAL-INDEX.md": (
        CODEX_SKILL_AGENT_LINKS_TEST,
    ),
    "docs/05-operations/runbooks/docker-security-baseline.md": (
        DOCKER_RUNTIME_CONTRACT_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "docs/04-reference/cli.md": (
        "tests/architecture/test_cli_doc_parity.py",
        DOCUMENTATION_SYNC_TEST,
    ),
    "docs/04-reference/reports/run-reports.md": (
        DOCUMENTATION_SYNC_TEST,
        RUN_REPORT_CONTRACTS_TEST,
    ),
    "docs/04-reference/selected-run-status.md": (
        DOCUMENTATION_SYNC_TEST,
        "tests/unit/interfaces/http/test_selected_run_status.py",
        "tests/unit/interfaces/http/test_selected_run_status_cache.py",
    ),
    ".github/workflows/docker.yml": (DOCKER_RUNTIME_CONTRACT_TEST,),
    ".github/workflows/docker-publish.yml": (
        DOCKER_RUNTIME_CONTRACT_TEST,
        GITHUB_ACTIONS_RUNTIME_POLICY_TEST,
        GHA_DISABLED_MAP_TEST,
    ),
    ".github/workflows/main-ghcr-publish.yml": (
        DOCKER_RUNTIME_CONTRACT_TEST,
        GITHUB_ACTIONS_RUNTIME_POLICY_TEST,
        GHA_DISABLED_MAP_TEST,
    ),
    ".github/workflows/main-integrity.yml": (
        DOCKER_RUNTIME_CONTRACT_TEST,
        GITHUB_ACTIONS_RUNTIME_POLICY_TEST,
    ),
    "reports/quality/architecture-debt-remote-main-baseline.md": (
        "tests/unit/scripts/qa/test_report_architecture_debt_remote_main_baseline.py",
    ),
    "configs/quality/generated_artifact_routing.yaml": (
        "tests/architecture/test_generated_artifact_routing.py",
    ),
    "configs/quality/generated_artifact_tests.json": (
        "tests/unit/scripts/engineering/ci/test_pr_lane_results.py",
        "tests/unit/scripts/engineering/ci/test_pr_lane_results_affected.py",
    ),
    "tests/fixtures/reports/run_evidence_location_golden.json": (
        "tests/unit/domain/control_plane/test_run_evidence_location.py",
        RUN_REPORT_CONTRACTS_TEST,
    ),
    "tests/fixtures/contracts/coderabbit-schema.v2.json": (
        "tests/architecture/test_coderabbit_config.py",
    ),
    "tests/unit/scripts/engineering/ci/fixtures/n1_historical_baseline.json": (
        NIGHTLY_SHADOW_ARCHIVE_TEST,
    ),
    "scripts/engineering/ci/nightly_shadow_archive.py": NIGHTLY_SHADOW_TESTS,
    "package.json": (
        "tests/architecture/test_observability_dashboard_tooling.py",
        NPM_RUNTIME_TEST,
    ),
    "package-lock.json": (
        "tests/architecture/test_observability_dashboard_tooling.py",
        NPM_RUNTIME_TEST,
    ),
    "scripts/ai/npm_runtime_contract.cjs": (NPM_RUNTIME_TEST,),
    "scripts/ai/mcp/mcp_filesystem_wrapper.sh": (NPM_RUNTIME_TEST,),
    "scripts/ai/mcp/mcp_filesystem_wrapper.ps1": (NPM_RUNTIME_TEST,),
    "scripts/ai/mcp/mcp_deja_wrapper.ps1": (
        "tests/unit/scripts/test_shared_deja_owner.py",
    ),
    "scripts/ai/mcp/mcp_fetch_wrapper.sh": (MCP_WRAPPER_CONTRACTS_TEST,),
    **dict.fromkeys(
        (
            "scripts/ai/mcp/mcp_fetch_wrapper.ps1",
            "scripts/ai/mcp/support/protected_mcp_python.ps1",
        ),
        (MCP_WRAPPER_CONTRACTS_TEST, FETCH_REGISTERED_WINDOWS_TEST),
    ),
    "reports/acceptance/receipt-13776.md": (
        "tests/unit/scripts/test_shared_deja_owner.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "reports/acceptance/receipt-13777.md": (
        "tests/unit/scripts/test_memory_versions.py",
        "tests/unit/scripts/test_memory_reconciliation.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "reports/acceptance/receipt-13834.md": (
        MCP_WRAPPER_CONTRACTS_TEST,
        FETCH_REGISTERED_WINDOWS_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    # Keep exact routes so deleting the retired launchers still selects their
    # replacement catalog and projection contracts in the same diff.
    **dict.fromkeys(
        (
            "scripts/ai/mcp/mcp_grafana_wrapper.ps1",
            "scripts/ai/mcp/mcp_grafana_wrapper.sh",
            "scripts/ai/mcp/mcp_prometheus_wrapper.ps1",
            "scripts/ai/mcp/mcp_prometheus_wrapper.sh",
        ),
        (
            "tests/unit/repo_backed/scripts/ai/mcp/test_wrappers.py",
            MCP_SETUP_COPILOT_CODEX_TEST,
        ),
    ),
    "scripts/ai/mcp/support/uv_resolver.ps1": (MCP_WRAPPER_CONTRACTS_TEST,),
    "scripts/ai/mcp/support/run_owned_stdio.ps1": (
        NPM_RUNTIME_TEST,
        MCP_WRAPPER_CONTRACTS_TEST,
    ),
    "scripts/ai/mcp/support/exec_windows_ps1_wrapper.sh": (
        NPM_RUNTIME_TEST,
        MCP_WRAPPER_CONTRACTS_TEST,
    ),
    "scripts/ai/mcp/check.sh": (
        NPM_RUNTIME_TEST,
        MCP_WRAPPER_CONTRACTS_TEST,
    ),
    "docs/03-guides/development/codex-wsl2-setup.md": (
        NPM_RUNTIME_TEST,
        MCP_WRAPPER_CONTRACTS_TEST,
        DOCUMENTATION_CLEANUP_INVENTORY_TEST,
    ),
    ".circleci/config.yml": ("tests/architecture/test_circleci_migration_contract.py",),
    "src/memory/dedup.py": ("tests/unit/memory/test_dedup.py",),
    "src/memory/rag/chunking.py": (MEMORY_RAG_INDEXING_TEST,),
    "src/memory/rag/indexing.py": (MEMORY_RAG_INDEXING_TEST,),
    "configs/quality/mypy_diagnostic_baseline.json": (
        "tests/unit/scripts/engineering/ci/test_mypy_diagnostic_ratchet.py",
    ),
    "scripts/engineering/ci/__init__.py": (
        "tests/unit/scripts/engineering/ci/test_mypy_diagnostic_ratchet.py",
    ),
    "scripts/engineering/ci/publish_docker_image.sh": (
        "tests/unit/scripts/ci/test_docker_publication_guards.py",
    ),
    "scripts/engineering/ci/pr_lane_results.py": (
        "tests/unit/scripts/engineering/ci/test_pr_lane_results.py",
        "tests/unit/scripts/engineering/ci/test_pr_lane_results_affected.py",
        "tests/unit/scripts/engineering/ci/test_pr_lane_results_baseline_memory_routes.py",
    ),
    PYPROJECT_TOML: ("tests/architecture/qm_07/test_distribution_isolation.py",),
    "configs/quality/integration_vcr_policy.yaml": (
        "tests/architecture/test_integration_vcr_policy.py",
    ),
    "configs/_schema/composite.json": (
        CONFIG_SCHEMA_MIGRATION_STATUS_TEST,
        "tests/integration/config/test_validate_pipeline_configs.py",
        "tests/unit/repo_backed/infrastructure/config/test_composite_sort_by_closure.py",
    ),
    "configs/_schema/pipeline.json": (
        CONFIG_SCHEMA_MIGRATION_STATUS_TEST,
        "tests/integration/config/test_validate_pipeline_configs.py",
    ),
    "configs/_schema/dq.json": (
        CONFIG_SCHEMA_MIGRATION_STATUS_TEST,
        "tests/unit/infrastructure/schemas/test_dq_config.py",
    ),
    "configs/quality/test_skip_inventory.yaml": TEST_SKIP_INVENTORY_TESTS,
    "configs/quality/assertless_ratchet.yaml": (
        ARCH_S4_S9_GATES_TEST,
        *TEST_GOVERNANCE_ARTIFACT_TESTS,
    ),
    "configs/quality/domain_dataframe_zoning.yaml": (ARCH_S4_S9_GATES_TEST,),
    "configs/quality/test_governance_audit.yaml": TEST_GOVERNANCE_ARTIFACT_TESTS,
    "configs/quality/test_telemetry_baseline.yaml": TELEMETRY_BASELINE_TESTS,
    **dict.fromkeys(
        (
            "docs/04-reference/config_comparison_matrix.csv",
            "docs/reports/generated/config-discrepancies-report.md",
            "reports/quality/config-discrepancy-baseline.json",
        ),
        ("tests/architecture/test_config_discrepancy_metrics_ratchets.py",),
    ),
    "reports/quality/quality-move-qm08/publication-provenance.json": (
        "tests/unit/scripts/ci/test_test_telemetry_provenance.py",
        "tests/architecture/test_external_resource_inventory_catalog.py",
    ),
    "reports/12592_report.md": (
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        CHECK_DOC_LINKS_GUARDRAILS_TEST,
    ),
    "reports/12592_scoped_patch.diff": (
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        CHECK_DOC_LINKS_GUARDRAILS_TEST,
    ),
    "configs/quality/scripts_inventory_manifest.json": (
        SCRIPTS_INVENTORY_MANIFEST_TEST,
    ),
    "scripts/engineering/repo/catalog.yaml": (
        "tests/architecture/test_scripts_catalog_governance.py",
        SCRIPTS_INVENTORY_MANIFEST_TEST,
    ),
    "configs/quality/domain_aggregate_classification.yaml": (
        "tests/architecture/test_domain_aggregate_classification.py",
    ),
    "configs/quality/composition_protocol_inventory.yaml": (
        "tests/architecture/test_composition_protocol_inventory.py",
    ),
    "configs/quality/scripts_lifecycle_registry.json": (
        SCRIPTS_LIFECYCLE_REGISTRY_TEST,
    ),
    "reports/quality/scripts-lifecycle-static-review-20261222.json": (
        SCRIPTS_LIFECYCLE_REGISTRY_TEST,
        "tests/architecture/test_scripts_lifecycle_fast_guard.py",
        "tests/unit/scripts/repo/test_check_scripts_inventory_lifecycle.py",
    ),
    "configs/quality/technical_debt_audit_registry.yaml": (
        "tests/unit/scripts/engineering/qa/test_technical_debt_audit_registry.py",
    ),
    "configs/quality/security_suppression_registry.yaml": (
        "tests/architecture/test_security_suppression_registry.py",
    ),
    "configs/quality/retirement_candidate_triage.yaml": (
        "tests/architecture/test_retirement_candidate_triage.py",
    ),
    "docs/04-reference/api/infrastructure.md": (
        "tests/architecture/test_api_reference_public_facades.py",
    ),
    "docs/02-architecture/finances-github-billing.md": (DOCUMENTATION_SYNC_TEST,),
    "docs/05-engineering/test-telemetry-baseline.md": TELEMETRY_BASELINE_TESTS,
    **dict.fromkeys(
        (
            "docs/04-reference/providers/chembl/molecule.md",
            "docs/05-operations/runbooks/molecule-phase-recovery.md",
        ),
        (
            DOCUMENTATION_SYNC_TEST,
            DOCUMENTATION_CLEANUP_INVENTORY_TEST,
            "tests/e2e/test_chembl_molecule_e2e.py",
            "tests/e2e/test_chembl_molecule_cached_e2e.py",
        ),
    ),
    ".gitignore": (
        GITIGNORE_SECRET_AND_AGENTS_POLICY_TEST,
        *BENCHMARK_EVIDENCE_TESTS,
    ),
    "docs/reports/ci/stage0_closure.json": (STAGE0_EVIDENCE_TEST,),
    "docs/reports/ci/stage0_closure_report.md": (STAGE0_EVIDENCE_TEST,),
    "reports/mypy_eval.json": (STAGE0_EVIDENCE_TEST,),
    "tests/unit/interfaces/cli/__snapshots__/test_registry_consistency.ambr": (
        "tests/unit/interfaces/cli/test_registry_consistency.py",
    ),
    "tests/snapshots/composite_config_real_yaml_golden_master.json": (
        "tests/unit/infrastructure/schemas/test_composite_config_invariants_source_of_truth.py",
    ),
    "tests/snapshots/pipeline_configs.json": (
        "tests/architecture/test_config_golden_master.py",
    ),
    "docs/reports/generated/documentation-cleanup-inventory.json": (
        DOCUMENTATION_CLEANUP_INVENTORY_TESTS
    ),
    "docs/reports/generated/documentation-cleanup-inventory.md": (
        DOCUMENTATION_CLEANUP_INVENTORY_TESTS
    ),
    "docs/reports/generated/pipeline_normalization_field_matrix/pipeline_normalization_field_matrix.csv": (
        "tests/unit/repo_backed/scripts/test_generate_pipeline_normalization_field_matrix.py",
        "tests/architecture/test_reproducibility_docs_contract_drift.py",
    ),
    "docs/reports/generated/pipeline_normalization_field_matrix/pipeline_normalization_field_matrix.md": (
        "tests/unit/repo_backed/scripts/test_generate_pipeline_normalization_field_matrix.py",
        "tests/architecture/test_reproducibility_docs_contract_drift.py",
    ),
    "docs/02-architecture/generated/module-dependency-map.json": (
        "tests/architecture/test_architecture_dependency_docs_drift.py",
    ),
    "docs/02-architecture/generated/module-dependency-map.md": (
        "tests/architecture/test_architecture_dependency_docs_drift.py",
    ),
    "reports/quality/flaky-test-burndown-review.json": FLAKY_BURNDOWN_REVIEW_TESTS,
    "reports/quality/test-governance-current.json": TEST_GOVERNANCE_ARTIFACT_TESTS,
    "scripts/ai/agent_tools/README.md": (
        "tests/unit/repo_backed/scripts/ai/agent_tools/test_install_contracts.py",
    ),
    "reports/engineering/finances/billing_manifest.json": (
        "tests/unit/scripts/test_github_billing.py",
    ),
    "reports/security/blocker-CVE-out-of-scope.md": (DOCKER_RUNTIME_CONTRACT_TEST,),
    **dict.fromkeys(
        (
            ".github/actions/setup-mermaid/package.json",
            ".github/actions/setup-mermaid/package-lock.json",
        ),
        (GITHUB_ACTIONS_RUNTIME_POLICY_TEST, RESIDUAL_OSV_TEST),
    ),
    ".github/actions/setup-mermaid/action.yml": (
        "tests/architecture/test_diagram_regression_workflow.py",
        GITHUB_ACTIONS_RUNTIME_POLICY_TEST,
        RESIDUAL_OSV_TEST,
    ),
    ".github/workflows/labeler.yml": (GITHUB_ACTIONS_RUNTIME_POLICY_TEST,),
    ".github/workflows/pr-required.yml": (GITHUB_ACTIONS_RUNTIME_POLICY_TEST,),
    ".github/workflows/stereochemistry-matrix.yml": (
        GITHUB_ACTIONS_RUNTIME_POLICY_TEST,
        "tests/architecture/test_stereochemistry_acceptance_workflow.py",
    ),
    "docs/05-operations/runbooks/stereochemistry-release.md": (
        DOCUMENTATION_SYNC_TEST,
        "tests/architecture/test_stereochemistry_acceptance_workflow.py",
    ),
    **dict.fromkeys(
        (
            "tests/benchmarks/fixtures/README.md",
            "tests/benchmarks/fixtures/stereochemistry_benchmark_1000.json",
        ),
        ("tests/benchmarks/test_stereochemistry_benchmark.py",),
    ),
    ".github/labeler.yml": (GITHUB_ACTIONS_RUNTIME_POLICY_TEST,),
    **dict.fromkeys(
        (
            ".github/ISSUE_TEMPLATE/bug_report.yml",
            ".github/ISSUE_TEMPLATE/feature_request.yml",
            ".github/ISSUE_TEMPLATE/retention_sensitive_cleanup.yml",
            ".github/ISSUE_TEMPLATE/config.yml",
            "configs/quality/github_governance_policy.json",
            "reports/governance/github-labels-20261216.csv",
            "reports/governance/github-settings-readback-20261216.json",
        ),
        ("tests/architecture/test_github_governance_review.py",),
    ),
    "docs/00-project/governance/github-label-taxonomy.md": (
        DOCUMENTATION_SYNC_TEST,
        "tests/architecture/test_github_governance_review.py",
    ),
    "configs/quality/reusable_action_pins.yaml": (GITHUB_ACTIONS_RUNTIME_POLICY_TEST,),
    "scripts/engineering/repo/check_github_actions_runtime_policy.py": (
        GITHUB_ACTIONS_RUNTIME_POLICY_TEST,
    ),
    ".github/workflows/nightly.yml": (
        GITHUB_ACTIONS_RUNTIME_POLICY_TEST,
        "tests/architecture/test_actions_artifact_storage_policy.py",
        "tests/unit/scripts/engineering/ci/test_generated_artifact_selection.py",
    ),
    "docs/04-reference/github-actions-workflows.md": (
        GHA_DISABLED_MAP_TEST,
        REQUIRED_CHECKS_PROSE_TEST,
    ),
    "docs/05-operations/ci-workflow-map.md": (REQUIRED_CHECKS_PROSE_TEST,),
    "docs/05-operations/runbooks/generated-artifact-drift-workflow.md": (
        "tests/architecture/test_generated_artifact_drift_workflow.py",
    ),
    **dict.fromkeys(
        (
            "configs/quality/silver_filter_boundary_inventory.yaml",
            "docs/filters/inventory-baseline.csv",
            "docs/filters/inventory-baseline.json",
            "docs/filters/inventory-baseline.md",
        ),
        ("tests/architecture/test_silver_filter_boundary_inventory.py",),
    ),
    ".github/root-allowlist.txt": (
        ROOT_HYGIENE_REVIEW_REGISTRY_TEST,
        TECH_DEBT_5847_5852_CLOSEOUT_TEST,
    ),
    "docs/00-project/governance/root-local-clutter-cleanup.md": (
        TECH_DEBT_5847_5852_CLOSEOUT_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "reports/quality/issue-5376-coverage-tail-closeout.json": (
        "tests/architecture/test_module_coverage_inventory.py",
    ),
    "reports/quality/tech-debt-issues-5847-5852-closeout.json": (
        TECH_DEBT_5847_5852_CLOSEOUT_TEST,
    ),
    ".vulture_whitelist.py": (
        "tests/architecture/test_layer_dependencies.py",
        ROOT_HYGIENE_REVIEW_REGISTRY_TEST,
    ),
    **dict.fromkeys(
        (
            ".github/CONTRIBUTING.md",
            ".github/pull_request_template.md",
            ".github/SECURITY.md",
            "docs/03-guides/github-local-workflow.md",
            "docs/03-guides/github-quick-reference.md",
            "docs/05-operations/ci-cd-integration.md",
            "docs/05-operations/release-checklist.md",
            "docs/05-operations/runbooks/github-settings-quarterly-review.md",
            "reports/governance/github-settings-A1-post-change-20261106.json",
            "reports/governance/github-settings-A1-readback-20261106.json",
            "reports/governance/github-settings-B2-preflight-20261106.json",
            "reports/governance/github-settings-B2-preflight-20261106.md",
        ),
        (REQUIRED_CHECKS_PROSE_TEST,),
    ),
    "reports/codex/review_py-audit-bot_20261118_1200_review.md": (
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        SCRIPTS_LIFECYCLE_REGISTRY_TEST,
        "tests/unit/scripts/qa/test_lifecycle_review_output_destinations.py",
    ),
    **dict.fromkeys(
        (
            "grafana/dashboards/bioetl-incident-v1.json",
            "grafana/dashboards-adaptive/bioetl-incident-v1.json",
        ),
        ("tests/integration/test_trust_telemetry_coverage.py",),
    ),
}

TAXONOMY_IDENTITY_TESTS = (
    "tests/contract/test_taxonomy_node_identity_schema.py",
    TAXONOMY_FAMILY_AUDIT_TEST,
)
TAXONOMY_STABILITY_TESTS = (
    "tests/contract/test_taxonomy_node_stability.py",
    *TAXONOMY_IDENTITY_TESTS,
)
_RF216_GATING_TEST = "tests/contract/test_channel_gating_evidence.py"
_RF212_MIGRATION_TEST = "tests/contract/test_subclass_dictionary_migration.py"

# Directory-level edges for generated artifacts and diagrams where an exact
# file mapping would need hundreds of entries. Each prefix still maps to real
# governing tests; fail-closed semantics are unchanged for unmapped paths.
AFFECTED_TESTS_BY_PREFIX: dict[str, tuple[str, ...]] = {
    ".junie/": (JUNIE_RUNTIME_CI_TEST,),
    "scripts/ai/junie/": (JUNIE_RUNTIME_CI_TEST,),
    ".devin/prompts/": (JUNIE_RUNTIME_CI_TEST,),
    "tests/fixtures/iuphar/target-classification-rf001/": IUPHAR_CLASS_REVIEW_TESTS,
    "tests/fixtures/iuphar/target-classification-rf002/": IUPHAR_DECISION_TESTS,
    "tests/fixtures/iuphar/target-classification-rf003/": (
        "tests/unit/infrastructure/adapters/iuphar/test_species_candidate_build.py",
        "tests/unit/infrastructure/adapters/iuphar/test_species_identity_evidence.py",
        "tests/unit/infrastructure/adapters/iuphar/test_official_species_projection.py",
        "tests/unit/infrastructure/adapters/iuphar/test_gold_family_snapshot_build.py",
    ),
    "tests/fixtures/agent-tools/": (
        "tests/unit/repo_backed/scripts/ai/agent_tools/test_install_contracts.py",
    ),
    "configs/reference/iuphar/": (
        CONFIG_VALIDATION_SURFACE_TEST,
        "tests/unit/composition/test_target_classification_admission.py",
        _TARGET_CLASSIFICATION_RUNTIME_TEST,
    ),
    "configs/reference/parent_fragments/": (
        "tests/architecture/test_config_validation_surface.py",
        "tests/unit/domain/normalization/test_parent_fragments.py",
        "tests/unit/infrastructure/config/test_parent_fragment_loader.py",
    ),
    "configs/reference/iuphar/extended-v1/": (
        IUPHAR_PIPELINE_TEST,
        IUPHAR_INTEGRATION_ACCEPTANCE_TEST,
        "tests/unit/iuphar_target_class/test_reference_coverage_v2.py",
        "tests/unit/iuphar_target_class/test_ex013_matrix_remainders.py",
        "tests/unit/iuphar_target_class/test_ex013_qualification_passport.py",
        "tests/unit/iuphar_target_class/test_extended_candidate_generator.py",
        "tests/unit/iuphar_target_class/test_extended_text_matching.py",
        "tests/unit/iuphar_target_class/test_extended_identity_inputs.py",
        "tests/unit/iuphar_target_class/test_ex008_serialization_remainders.py",
        IUPHAR_EXTENDED_CONTRACT_TEST,
        GOLD_SCHEMA_SNAPSHOT_TEST,
        _TARGET_CLASSIFICATION_RUNTIME_TEST,
        IUPHAR_CLASSIFICATION_EVIDENCE_BOUNDARIES_TEST,
        IUPHAR_EX002_CLOSING_EVIDENCE_TEST,
        IUPHAR_EX002_CLOSING_PASSPORT_TEST,
        IUPHAR_EX010_CLOSING_EVIDENCE_TEST,
        IUPHAR_EX010_CLOSING_PASSPORT_TEST,
        IUPHAR_EX013_CLOSING_EVIDENCE_TEST,
        IUPHAR_EX013_CLOSING_PASSPORT_TEST,
        COMPOSITE_TARGET_POST_JOIN_TEST,
    ),
    "configs/ide/zed/": (
        "tests/integration/ide/test_zed_portability.py",
        ZED_WORKSPACE_CONFIG_TEST,
    ),
    **dict.fromkeys(
        (
            "docs/00-project/ai/README.md",
            "docs/00-project/ai/agents/guides/AGENT.md",
            "docs/00-project/ai/agents/guides/CLAUDE.md",
            "docs/00-project/ai/agents/guides/CODEX.md",
            "docs/00-project/ai/agents/guides/GEMINI.md",
            "docs/00-project/ai/agents/guides/KIMI.md",
            "docs/00-project/ai/agents/guides/grok-tui-config-checklist.md",
            "docs/00-project/ai/agents/policy/AGENT_GOVERNANCE.md",
            "docs/00-project/ai/memory/README.md",
            "docs/00-project/ai/prompts/library/audit/agents-runtime.md",
            "docs/00-project/ai/prompts/library/audit/sequential-run.md",
        ),
        (
            JUNIE_RUNTIME_CI_TEST,
            *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
        ),
    ),
    ".github/copilot-instructions.md": (
        JUNIE_RUNTIME_CI_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "configs/quality/proof_or_stop_policy.yaml": (JUNIE_RUNTIME_CI_TEST,),
    "docs/00-project/governance/script-naming-conventions.md": (
        JUNIE_RUNTIME_CI_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "scripts/engineering/repo/README.md": (JUNIE_RUNTIME_CI_TEST,),
    ".github/tooling/picomatch-backport/": (PICOMATCH_BACKPORT_TEST, RESIDUAL_OSV_TEST),
    ".github/tooling/jscpd/": (
        BRACES_BACKPORT_TEST,
        PICOMATCH_BACKPORT_TEST,
        RESIDUAL_OSV_TEST,
    ),
    "grafana/rev04/": ("tests/unit/grafana/test_rev04_workspace.py",),
    "tests/fixtures/grafana/rev04/": ("tests/unit/grafana/test_rev04_references.py",),
    "tests/fixtures/grafana/dashboard_states/": (
        "tests/unit/grafana/test_rev04_v06_control_data.py",
        "tests/integration/test_dashboard_state_fixture_contract.py",
    ),
    "tests/fixtures/grafana/run_explorer/": (
        "tests/integration/test_run_explorer_request_fixtures.py",
        "tests/integration/test_run_explorer_http_catalog.py",
    ),
    "docs/reports/dashboard-ux-checks/": (
        DASHBOARD_UX_REPORT_FRESHNESS_TEST,
        DASHBOARD_OPERATOR_READABILITY_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "src/iuphar_target_class/stage0/": (IUPHAR_STAGE0_TEST,),
    "data/iuphar_target_class/stage0/": (IUPHAR_STAGE0_TEST,),
    "data/iuphar_target_class/gold-cohort-v21/": IUPHAR_GOLD_COHORT_TESTS,
    "data/iuphar_target_class/gold-qualification/independent/": (
        "tests/unit/iuphar_target_class/test_gold_qualification_reconciliation.py",
    ),
    "data/iuphar_target_class/gold-qualification/": (
        "tests/unit/iuphar_target_class/test_gold_subject_qualification.py",
    ),
    "tests/unit/iuphar_target_class/baselines/": (
        "tests/unit/iuphar_target_class/test_ex008_serialization_remainders.py",
    ),
    "data/iuphar_target_class/acceptance/": (
        "tests/unit/iuphar_target_class/test_acceptance.py",
    ),
    "data/iuphar_target_class/acceptance/rf008/": (
        "tests/unit/iuphar_target_class/test_rf008_qualification.py",
    ),
    "data/iuphar_target_class/rf001/": (IUPHAR_SEMANTICS_RF001_TEST,),
    "data/iuphar_target_class/rf002/": (IUPHAR_IDENTIFIER_ROLES_RF002_TEST,),
    "data/iuphar_target_class/rf005/": (IUPHAR_HIERARCHY_TEST,),
    **dict.fromkeys(
        (
            ".codex/agents/",
            ".junie/",
            "scripts/ai/junie/",
            ".devin/agents/",
            ".devin/prompts/",
            "docs/00-project/ai/agents/agents/",
        ),
        (
            CODEX_NATIVE_RUNTIME_TEST,
            "tests/architecture/test_codex_agent_catalog_inventory.py",
            RUNTIME_AGENT_DOCS_DRIFT_TEST,
            "tests/architecture/test_runtime_orchestration_surfaces.py",
            AI_RUNTIME_GOVERNANCE_LINKS_TEST,
            JUNIE_RUNTIME_CI_TEST,
            "tests/architecture/test_devin_runtime_no_dead_script_refs.py",
            "tests/architecture/test_devin_setup_guide_codex_models.py",
        ),
    ),
    "reports/audit-runs/12553-runtime-acceptance/": (
        RUNTIME_ACCEPTANCE_12553_TEST,
        "tests/unit/infrastructure/observability/metric_inventory/test_lifecycle_glob_walk.py",
        "tests/unit/infrastructure/observability/metric_inventory/test_lifecycle_reentrant_lock.py",
        "tests/unit/infrastructure/observability/metric_inventory/test_lifecycle_reentrant_lock_negative.py",
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    **dict.fromkeys(
        (
            ".codex/skills/",
            ".devin/skills/",
            "docs/00-project/ai/grok/skills/",
            "docs/00-project/ai/skills/local/",
        ),
        (
            CURSOR_SKILL_SYNC_TEST,
            "tests/unit/repo_backed/scripts/test_check_skills_mirror.py",
        ),
    ),
    ".devin/workflows/deepwiki-regeneration.md": (
        "tests/unit/scripts/ai/test_update_deepwiki.py",
    ),
    # Canonical Cursor/Windsurf rule docs â†’ sync contract (alwaysApply / globs).
    "docs/00-project/ai/rules/": (SYNC_CURSOR_RULES_TEST,),
    ".devin/workflows/qodo-sync.md": (SYNC_CURSOR_RULES_TEST,),
    "docs/00-project/ai/agents/policy/AI_RUNTIME_MIRROR_OWNERSHIP.md": (
        JUNIE_RUNTIME_CI_TEST,
        SYNC_CURSOR_RULES_TEST,
        "tests/architecture/test_documentation_cleanup_inventory.py",
    ),
    ".vscode/": (TECH_DEBT_5847_5852_CLOSEOUT_TEST,),
    ".cursor/": (
        TECH_DEBT_5847_5852_CLOSEOUT_TEST,
        "tests/unit/repo_backed/cursor/test_hook_gate.py",
    ),
    "docs/03-guides/dashboards/": (
        DOCUMENTATION_SYNC_TEST,
        GRAFANA_SELECTOR_CONTRACT_TEST,
        GRAFANA_VARIABLE_REFERENCE_TEST,
    ),
    "grafana/dashboards/": (
        *DASHBOARD_LAYOUT_CONTRACT_TESTS,
        DASHBOARD_SCENES_CONTRACT_TEST,
        DASHBOARD_VARIABLE_DEPENDENCIES_TEST,
        "tests/integration/test_grafana_config.py",
        "tests/integration/test_grafana_dashboard_cta_links.py",
        GRAFANA_METRIC_SEMANTICS_TEST,
        "tests/integration/test_grafana_evidence_readability.py",
        GRAFANA_SELECTOR_CONTRACT_TEST,
        GRAFANA_VARIABLE_REFERENCE_TEST,
        DASHBOARD_AUDIT_ROSTER_TEST,
    ),
    # Optional adaptive projection keeps the native dashboard contracts and its profile checks.
    "grafana/dashboards-adaptive/": (
        *DASHBOARD_LAYOUT_CONTRACT_TESTS,
        ADAPTIVE_DASHBOARD_PROFILE_TEST,
        DASHBOARD_VARIABLE_DEPENDENCIES_TEST,
        GRAFANA_DASHBOARD_PROVISIONING_TEST,
        GRAFANA_SELECTOR_CONTRACT_TEST,
        GRAFANA_VARIABLE_REFERENCE_TEST,
    ),
    "grafana/provisioning/dashboards-adaptive/": (
        ADAPTIVE_DASHBOARD_PROFILE_TEST,
        GRAFANA_DASHBOARD_PROVISIONING_TEST,
    ),
    # Prometheus-only mirror: shipped dashboard owners plus its provisioning contract.
    "grafana/dashboards-prometheus-only/": (
        *DASHBOARD_LAYOUT_CONTRACT_TESTS,
        DASHBOARD_SCENES_CONTRACT_TEST,
        DASHBOARD_VARIABLE_DEPENDENCIES_TEST,
        "tests/integration/test_grafana_config.py",
        "tests/integration/test_grafana_dashboard_cta_links.py",
        GRAFANA_METRIC_SEMANTICS_TEST,
        GRAFANA_DASHBOARD_PROVISIONING_TEST,
        "tests/integration/test_grafana_evidence_readability.py",
        GRAFANA_SELECTOR_CONTRACT_TEST,
        GRAFANA_VARIABLE_REFERENCE_TEST,
        DASHBOARD_AUDIT_ROSTER_TEST,
    ),
    "docs/02-architecture/decisions/": (
        "tests/architecture/test_adr_enforcement_matrix.py",
        "tests/architecture/test_adr_registry_governance_sync.py",
    ),
    # Run-report JSON contracts + golden fixtures â†’ schema/golden contract suite.
    "configs/contracts/reports/": (RUN_REPORT_CONTRACTS_TEST,),
    "tests/fixtures/reports/": (RUN_REPORT_CONTRACTS_TEST,),
    "configs/composites/": (
        "tests/unit/infrastructure/schemas/test_composite_config_schema.py",
    ),
    # Composite MANY_TO_ONE / enricher fixtures â†’ schema contract suite.
    "tests/fixtures/composite/": (
        "tests/integration/composite/test_composite_config_schema_contract.py",
    ),
    # Entity YAML family: fail-closed pipeline load + FilterConfigFile boundary.
    "configs/entities/": (
        "tests/architecture/test_config_strict_keys.py",
        "tests/unit/infrastructure/schemas/test_filter_config.py",
    ),
    "configs/quality/entities/composite/": (
        "tests/unit/composition/bootstrap/runtime/test_composite_config_loader.py",
        "tests/unit/infrastructure/schemas/test_composite_gold_dq.py",
    ),
    "reports/evidence/13858/": (
        "tests/architecture/test_iuphar_family_qualification_evidence.py",
    ),
    "reports/evidence/13923/": (
        "tests/unit/iuphar_target_class/test_receptor_groups.py",
    ),
    "reports/evidence/14628/": (
        "tests/unit/infrastructure/storage/test_target_rf113_admission_rehearsal.py",
        "tests/unit/infrastructure/storage/test_target_v37_fresh_root.py",
    ),
    "reports/evidence/14798/": (
        "tests/unit/iuphar_target_class/test_rf111_protocol_run_14798.py",
    ),
    "reports/evidence/14801/": (
        "tests/unit/iuphar_target_class/test_rf110_technical_run_14801.py",
    ),
    "reports/evidence/14818/": (
        "tests/unit/iuphar_target_class/test_receptor_cohort_14818.py",
    ),
    "reports/evidence/14819/": (RECEPTOR_DECISION_PROFILE_TEST,),
    "reports/evidence/14820/": (
        "tests/integration/composite/test_receptor_gold_readback.py",
        RECEPTOR_DECISION_PROFILE_TEST,
    ),
    "reports/evidence/14813/": (
        "tests/unit/iuphar_target_class/test_addressed_profile.py",
    ),
    "reports/evidence/14804/": (
        IUPHAR_L2D_CANDIDATE_TEST,
        "tests/unit/iuphar_target_class/test_rf109_reconciliation_14805.py",
        "tests/unit/iuphar_target_class/test_rf110_independent_14802.py",
    ),
    "reports/evidence/14805/": (
        IUPHAR_L2D_CANDIDATE_TEST,
        "tests/unit/iuphar_target_class/test_rf109_reconciliation_14805.py",
    ),
    "reports/evidence/14803/": (
        IUPHAR_L2D_CANDIDATE_TEST,
        IUPHAR_L2D_RESEARCH_TEST,
        "tests/contract/test_taxonomy_profile_binding.py",
    ),
    "reports/evidence/14812/": (
        "tests/unit/iuphar_target_class/test_rf103_eligibility.py",
    ),
    "reports/evidence/14856/": (_RF216_GATING_TEST,),
    "reports/evidence/14857/": (_RF216_GATING_TEST,),
    "reports/evidence/14858/": (_RF216_GATING_TEST,),
    "reports/evidence/14859/": _RF217_TESTS,
    "reports/evidence/14860/": _RF217_TESTS,
    "reports/evidence/14829/": (ENZYME_ACTIVITY_READBACK_TEST,),
    "reports/evidence/14828/": (
        "tests/unit/iuphar_target_class/test_enzyme_activity_profile.py",
        ENZYME_ACTIVITY_READBACK_TEST,
    ),
    "reports/evidence/14855/": (PROTEIN_AXES_TEST,),
    "reports/evidence/14821/": (
        "tests/unit/iuphar_target_class/test_taxonomy_eligibility.py",
    ),
    "reports/evidence/14822/": _RF220_TESTS,
    "reports/evidence/14823/": _RF220_TESTS,
    "reports/evidence/14833/": (
        "tests/unit/iuphar_target_class/test_gpcr_review_14833.py",
    ),
    "reports/evidence/14834/": (IUPHAR_REVIEWED_PROFILE_TEST,),
    "reports/evidence/14816/": (IUPHAR_REVIEWED_PROFILE_TEST,),
    "reports/evidence/14835/": ("tests/integration/composite/test_gpcr_history.py",),
    "reports/evidence/target-gold-v13/": (
        IUPHAR_RF005A_SUBCLASS_LOSSES_TEST,
        IUPHAR_RF100_READINESS_TEST,
        _RF211_TAXONOMY_INVENTORY_TEST,
        *DOCUMENTATION_CLEANUP_INVENTORY_TESTS,
    ),
    "reports/evidence/12461/": (
        "tests/architecture/test_provider_contract_interoperability_governance.py",
        "tests/contract/test_provider_contract_snapshot_registry.py",
    ),
    "scripts/ai/gemini/npm-tooling/": (
        "tests/architecture/test_gemini_cli_bootstrap.py",
    ),
    "scripts/engineering/quality/": QUALITY_GOVERNANCE_TESTS,
    "src/bioetl/infrastructure/quality/": QUALITY_GOVERNANCE_TESTS,
    "grafana/tooling/router-v7-bridge/": (
        "tests/architecture/test_circleci_migration_contract.py",
        RESIDUAL_OSV_TEST,
    ),
    "grafana/plugins/bioetl-scenes-app/": (
        PICOMATCH_BACKPORT_TEST,
        BRACES_BACKPORT_TEST,
        DASHBOARD_SCENES_CONTRACT_TEST,
        RESIDUAL_OSV_TEST,
    ),
    "grafana/plugins/bioetl-selectorshell-panel/": (
        PICOMATCH_BACKPORT_TEST,
        BRACES_BACKPORT_TEST,
        RESIDUAL_OSV_TEST,
    ),
    "reports/audit-runs/12106-s6/": (
        "tests/integration/infrastructure/durability/test_crash_lineage.py",
    ),
    "reports/test-telemetry/": TELEMETRY_BASELINE_TESTS,
    "reports/performance/": BENCHMARK_EVIDENCE_TESTS,
    "reports/governance/n1-shadow-window/": NIGHTLY_SHADOW_TESTS,
    "scripts/ops/observability/grafana/setup_grafana_screenshot_runtime.": (
        NPM_RUNTIME_TEST,
    ),
    "scripts/ops/observability/grafana/capture_grafana_screenshots_docker.sh": (
        NPM_RUNTIME_TEST,
    ),
    "scripts/diagrams/": (
        "tests/architecture/test_diagram_quality_budget_security.py",
        "tests/architecture/test_run_diagram_checks_script.py",
        "tests/architecture/test_diagram_issues_6205_6211_closeout.py",
    ),
    "docs/02-architecture/diagrams/": (
        "tests/architecture/test_diagram_corpus_regression_guards.py",
        "tests/architecture/test_diagram_drift_and_embed_guards.py",
        "tests/architecture/test_diagram_lint_policy_rules.py",
    ),
    "docs/02-architecture/generated/pipeline-dataflows/": (
        "tests/unit/repo_backed/scripts/diagrams/test_generate_pipeline_dataflows.py",
    ),
    "docs/04-reference/passports/": (
        "tests/unit/scripts/docs/passports/test_passport_projector.py",
    ),
    "src/memory/episodic/": (
        "tests/architecture/test_ai_session_memory_placement.py",
        "tests/architecture/test_pretest_guardrails_memory_phase.py",
    ),
    "scripts/ops/runtime/mcp/": (
        MCP_SETUP_COPILOT_CODEX_TEST,
        "tests/unit/scripts/test_ensure_mcp.py",
    ),
    "scripts/ops/runtime/docker/apply-docker-stable-mcp.ps1": (
        MCP_SETUP_COPILOT_CODEX_TEST,
        "tests/unit/scripts/test_ensure_mcp.py",
    ),
    "configs/quality/external_resource_inventory_pr13838_review.json": (
        EXTERNAL_RESOURCE_INVENTORY_CATALOG_TEST,
        EXTERNAL_RESOURCE_INVENTORY_REQUALIFY_TEST,
    ),
    "tests/contract/_rf103_": (
        "tests/contract/test_rf103_readback.py",
        _RF220_READBACK,
    ),
    "reports/evidence/14796/": (
        "tests/unit/iuphar_target_class/test_rf116_reconciliation_14796.py",
    ),
    "reports/evidence/14807/": (
        "tests/unit/iuphar_target_class/test_rf112_admission_14807.py",
    ),
    "reports/evidence/14808/": (
        "tests/unit/iuphar_target_class/test_rf112_reconciliation_14808.py",
    ),
    "reports/evidence/14802/": (
        "tests/unit/iuphar_target_class/test_rf110_independent_14802.py",
    ),
    "reports/evidence/14814/": (
        "tests/contract/test_rf103_readback.py",
        _RF220_READBACK,
    ),
    "reports/evidence/14852/": (PROTEIN_FAMILY_AXIS_TEST,),
    "reports/evidence/14854/": (PROTEIN_ACTIVITY_TEST, ENZYME_ACTIVITY_READBACK_TEST),
    "reports/evidence/14853/": (MOLECULAR_FUNCTION_TEST,),
    "reports/evidence/14846/": (
        "tests/contract/test_subclass_dictionary_v1.py",
        _RF212_MIGRATION_TEST,
    ),
    "reports/evidence/14847/": (_RF212_MIGRATION_TEST,),
    "reports/evidence/14848/": (_RF212_MIGRATION_TEST,),
    "reports/evidence/14795/": (
        "tests/unit/iuphar_target_class/test_rf116_run_14795.py",
    ),
    "reports/evidence/14849/": TAXONOMY_IDENTITY_TESTS,
    "reports/evidence/14850/": TAXONOMY_STABILITY_TESTS,
    "reports/evidence/14793/": (
        "tests/unit/iuphar_target_class/test_rf108_reconciliation_14793.py",
    ),
    "reports/evidence/14792/": (
        "tests/unit/iuphar_target_class/test_rf108_technical_14792.py",
    ),
    "reports/evidence/14851/": TAXONOMY_STABILITY_TESTS,
    "reports/evidence/14831/": TAXONOMY_COMPONENT_ROLE_PROFILE_TESTS,
    "reports/evidence/14832/": TAXONOMY_COMPONENT_ROLE_READBACK_TESTS,
    "reports/evidence/14830/": (
        TAXONOMY_COMPONENT_ROLE_REVIEW_TEST,
        *TAXONOMY_STABILITY_TESTS,
    ),
    "reports/evidence/14826/": (
        "tests/integration/composite/test_reviewed_other_protein_readback.py",
        IUPHAR_REVIEWED_PROFILE_TEST,
    ),
    "reports/evidence/14827/": (
        "tests/contract/test_enzyme_activity_cohort.py",
        ENZYME_ACTIVITY_READBACK_TEST,
    ),
    "reports/evidence/14825/": (IUPHAR_REVIEWED_PROFILE_TEST,),
    "reports/evidence/14900/": (
        "tests/integration/composite/test_target_composite_readback_14900.py",
        "tests/unit/iuphar_target_class/test_classification_readback_14900.py",
    ),
    "reports/evidence/15051/": (
        "tests/unit/iuphar_target_class/test_subclass_cascade_15051.py",
    ),
    "tests/unit/iuphar_target_class/_subclass_cascade_15051.py": (
        "tests/unit/iuphar_target_class/test_subclass_cascade_15051.py",
    ),
    "reports/evidence/15061/": (
        "tests/unit/iuphar_target_class/test_subclass_class_15061.py",
    ),
    "reports/evidence/15156/replacement-criterion-v1/": (
        "tests/unit/iuphar_target_class/test_rf005_criterion_15156.py",
    ),
    "reports/evidence/15153/": (
        "tests/unit/iuphar_target_class/test_cascade_candidate.py",
        IUPHAR_V40_CASCADE_RUNTIME_TEST,
    ),
    "reports/evidence/15154/": (
        "tests/unit/iuphar_target_class/test_curated_candidate.py",
    ),
    "reports/evidence/15155/": (
        IUPHAR_V40_CASCADE_RUNTIME_TEST,
        IUPHAR_PROTEIN_CLASS_15155_TEST,
    ),
    "reports/evidence/15265/": (
        IUPHAR_V40_CASCADE_RUNTIME_TEST,
        IUPHAR_PROTEIN_CLASS_15155_TEST,
    ),
    "reports/evidence/15156/": (IUPHAR_V40_CASCADE_RUNTIME_TEST,),
    "src/iuphar_target_class/cascade_catalog.py": (
        "tests/unit/iuphar_target_class/test_cascade_candidate.py",
        IUPHAR_V40_CASCADE_RUNTIME_TEST,
    ),
    "src/iuphar_target_class/cascade_fallback.py": (
        "tests/unit/iuphar_target_class/test_cascade_candidate.py",
        IUPHAR_V40_CASCADE_RUNTIME_TEST,
        IUPHAR_PROTEIN_CLASS_15155_TEST,
    ),
    "src/iuphar_target_class/rf005_admitted_rules.py": (
        "tests/unit/iuphar_target_class/test_cascade_candidate.py",
        IUPHAR_V40_CASCADE_RUNTIME_TEST,
        "tests/unit/iuphar_target_class/test_rf005_terminal_15156.py",
    ),
    "src/bioetl/infrastructure/adapters/iuphar/candidate_cascade_step8.py": (
        IUPHAR_V40_CASCADE_RUNTIME_TEST,
        "tests/unit/iuphar_target_class/test_rf005_terminal_15156.py",
    ),
    "src/bioetl/infrastructure/adapters/iuphar/candidate_cascade.py": (
        IUPHAR_V40_CASCADE_RUNTIME_TEST,
        IUPHAR_PROTEIN_CLASS_15155_TEST,
    ),
    "src/iuphar_target_class/candidate_protein_class.py": (
        IUPHAR_V40_CASCADE_RUNTIME_TEST,
        IUPHAR_PROTEIN_CLASS_15155_TEST,
    ),
    "reports/evidence/15157/nuclear-review.csv": (
        "tests/unit/iuphar_target_class/test_nuclear_candidate.py",
    ),
    "reports/evidence/15158/": (
        "tests/unit/iuphar_target_class/test_owner_rf003_qualification.py",
    ),
    "tests/unit/iuphar_target_class/_nuclear_replay_15157.py": (
        "tests/unit/iuphar_target_class/test_nuclear_candidate.py",
    ),
    "reports/evidence/15101/": (
        "tests/unit/iuphar_target_class/test_materialize_target_cascade_15101.py",
    ),
    "tests/unit/iuphar_target_class/_materialize_target_cascade_15101.py": (
        "tests/unit/iuphar_target_class/test_materialize_target_cascade_15101.py",
    ),
    "reports/evidence/14902/": (IUPHAR_REVIEWED_PROFILE_TEST,),
    "reports/evidence/14903/": (IUPHAR_REVIEWED_PROFILE_TEST,),
    "reports/evidence/14904/": (IUPHAR_REVIEWED_PROFILE_TEST,),
    "reports/evidence/14905/": (IUPHAR_REVIEWED_PROFILE_TEST,),
    "reports/evidence/14840/": ("tests/contract/test_l3a_qualification.py",),
    "reports/evidence/14841/": ("tests/contract/test_l3a_rollback.py",),
    "reports/evidence/14842/": (
        "tests/contract/test_l3a_passport.py",
        "tests/contract/test_l3a_qualification.py",
        "tests/contract/test_l3a_rollback.py",
    ),
    "reports/evidence/14811/": (
        "tests/unit/iuphar_target_class/test_rf115_reconciliation_14811.py",
    ),
    "reports/evidence/14810/": (
        "tests/unit/iuphar_target_class/test_rf115_technical_14810.py",
    ),
    "reports/evidence/14664/": (*_RF217_TESTS, *IUPHAR_DECISION_TESTS),
    "reports/evidence/14864/": (
        "tests/contract/test_rule_retention.py",
        "tests/unit/iuphar_target_class/test_tc_rf_218_duplicate_registry.py",
    ),
}

FAST_GOVERNANCE = "fast-governance"
CLASS_LANE = "class-lane"
DOCS_LANE = "docs-lane"
DOCKER_LANE = "docker-lane"

GATE_OWNERS: dict[str, str] = {
    "root-hygiene": FAST_GOVERNANCE,
    "compiled-artifacts": FAST_GOVERNANCE,
    "commit-governance": FAST_GOVERNANCE,
    "docs-governance": DOCS_LANE,
    "lint-arch": CLASS_LANE,
    "tests": CLASS_LANE,
    "type-checking": CLASS_LANE,
    "security": CLASS_LANE,
    "docker": DOCKER_LANE,
    "generated-artifacts": CLASS_LANE,
    "duplication": CLASS_LANE,
}

OWNER_STEPS: dict[str, dict[str, tuple[str, ...]]] = {
    FAST_GOVERNANCE: {
        "root-hygiene": (
            "cleanliness",
            "cleanup-governance",
            "root-docs",
            "root-registry",
            "structure-audit",
            "hygiene-pytest",
        ),
        "compiled-artifacts": ("compiled-artifacts", "cleanliness"),
        "commit-governance": ("commitlint",),
    },
    DOCS_LANE: {
        "docs-governance": (
            "docs-governance",
            "validate-mkdocs",
            "check-diagram-drift",
        ),
    },
    DOCKER_LANE: {
        "docker": (
            "docker-build",
            "docker-compose-validate",
            "docker-lint",
            "docker-runtime-contracts",
            "docker-complete",
        ),
    },
    CLASS_LANE: {
        "lint-arch": (
            "ruff",
            "ruff-format",
            "ruff-isort",
            "c901",
            "lint-imports",
        ),
        "tests": ("affected-pytest", "impact-shadow-compare"),
        "type-checking": ("mypy", "newtype-protocol", "any-usage"),
        "security": (
            "detect-secrets",
            "pip-audit",
            "bandit",
            "gitleaks",
            "osv-gate",
        ),
        "generated-artifacts": ("schema-artifacts", "schema-parity"),
        "duplication": (
            "duplication-exemptions",
            "constructor-args",
            "jscpd",
            "duplication-hotspots",
        ),
    },
}


_CLASS_SECURITY_GATES = frozenset({"security", "duplication"})
_CLASS_SHARDS = ("combined", "core", "security-duplication")


def _normalize_job_result(raw: str) -> str:
    """Map a job conclusion to success, skipped, or failure."""
    value = raw.strip().lower()
    if value == SUCCESS:
        return SUCCESS
    if value == SKIPPED:
        return SKIPPED
    return FAILURE


def build_results(
    decisions: dict[str, Any],
    job_results: dict[str, str],
    *,
    head_sha: str,
    gate_owners: dict[str, str] | None = None,
) -> dict[str, dict[str, str]]:
    """Return the result map ``evaluate_results`` expects."""
    owners = GATE_OWNERS if gate_owners is None else gate_owners
    results: dict[str, dict[str, str]] = {}
    for gate_id, raw_decision in decisions.items():
        if not isinstance(raw_decision, dict):
            raise ValueError(f"{gate_id}: decision must be a mapping")
        kind = raw_decision.get("decision")
        if kind == NOT_APPLICABLE:
            reason = raw_decision.get("reason")
            if not isinstance(reason, str) or not reason:
                raise ValueError(f"{gate_id}: N/A reason is missing")
            results[gate_id] = {
                "required": SKIPPED,
                "not_applicable": SUCCESS,
                "na_head_sha": head_sha,
                "na_reason": reason,
            }
            continue
        if kind != REQUIRED:
            raise ValueError(f"{gate_id}: unknown decision={kind!r}")
        owner = owners.get(gate_id)
        if owner is None:
            raise ValueError(f"{gate_id}: no coordinator owner")
        job_result = _normalize_job_result(job_results.get(owner, SKIPPED))
        results[gate_id] = {
            "required": job_result,
            "not_applicable": SKIPPED,
        }
    return results


def assert_step_outcomes(
    decisions: dict[str, Any],
    outcomes: dict[str, str],
    *,
    owner: str,
    class_shard: str = "combined",
) -> list[str]:
    """Check required steps and reject execution outside a Class pilot shard."""
    steps_for_owner = OWNER_STEPS.get(owner)
    if steps_for_owner is None:
        raise ValueError(f"unknown owner {owner!r}")
    if class_shard not in _CLASS_SHARDS or (
        class_shard != "combined" and owner != CLASS_LANE
    ):
        raise ValueError(f"invalid Class shard {class_shard!r} for {owner!r}")
    failures: list[str] = []
    for gate_id, step_names in steps_for_owner.items():
        if class_shard != "combined" and (
            (gate_id in _CLASS_SECURITY_GATES)
            != (class_shard == "security-duplication")
        ):
            failures.extend(
                f"unexpected:{step}={outcomes[step]}"
                for step in step_names
                if outcomes.get(step) not in {None, "", SKIPPED}
            )
            continue
        raw_decision = decisions.get(gate_id)
        if not isinstance(raw_decision, dict):
            continue
        if raw_decision.get("decision") != REQUIRED:
            continue
        for step_name in step_names:
            outcome = str(outcomes.get(step_name, "")).strip().lower()
            if outcome != SUCCESS:
                failures.append(f"{gate_id}:{step_name}={outcome or 'missing'}")
    for key, raw_outcome in outcomes.items():
        outcome = str(raw_outcome).strip().lower()
        if outcome not in {FAILURE, "cancelled"}:
            continue
        token = f"{key}={outcome}"
        if any(token in failure for failure in failures):
            continue
        failures.append(f"step:{token}")
    return failures


def affected_pytest_targets(
    changed_files: list[str],
    *,
    repo_root: Path,
    changed_python_dependencies: set[str] | None = None,
    require_all_python_tests: bool = False,
) -> list[str]:
    """Map a diff to tests; validate all declared targets before selection.

    An empty diff has no path mapping. Classification still requires the tests
    gate (``fail_closed_empty_diff``), so the full Python suite is the target.
    """
    return _affected_pytest_targets(
        changed_files,
        repo_root=repo_root,
        changed_python_dependencies=changed_python_dependencies,
        require_all_python_tests=require_all_python_tests,
        read_script_imports=cache(_read_import_nodes),
    )


def _affected_pytest_targets(
    changed_files: list[str],
    *,
    repo_root: Path,
    changed_python_dependencies: set[str] | None,
    require_all_python_tests: bool,
    read_script_imports: _ReadImportNodes,
) -> list[str]:
    paths = _changed_paths(changed_files)
    if not paths:
        return [_python_suite_root(repo_root)]
    mapped = {path: _mapped_targets(path, repo_root) for path in paths}
    _require_targets(
        [target for values in mapped.values() for target in values], repo_root
    )
    targets: list[str] = []
    if PYTHON_DEPENDENCY_FILES & set(paths):
        if changed_python_dependencies is None:
            raise ValueError(
                "Python dependency route requires verified dependency diff"
            )
        if require_all_python_tests or _global_dependency_lane(
            repo_root, changed_python_dependencies
        ):
            targets.append(_python_suite_root(repo_root))
        else:
            targets.extend(_dependency_targets(repo_root, changed_python_dependencies))
    for path in paths:
        targets.extend(mapped[path])
        targets.extend(_path_targets(path, repo_root, read_script_imports))
    return _deduplicate_targets(targets, repo_root)


def _python_suite_root(repo_root: Path) -> str:
    """Return the full Python suite, or fail closed when that tree is absent."""
    if not (repo_root / PYTEST_ALL_ROOT).is_dir():
        raise ValueError("Missing mandatory mapped test targets: " + PYTEST_ALL_ROOT)
    return PYTEST_ALL_ROOT.rstrip("/")


def _deduplicate_targets(targets: list[str], root: Path) -> list[str]:
    """Drop a test path when a selected parent directory already covers it."""
    unique = list(dict.fromkeys(targets))
    suites = {target.rstrip("/") for target in unique if (root / target).is_dir()}
    return [
        target
        for target in unique
        if not any(parent.as_posix() in suites for parent in Path(target).parents)
    ]


def _global_dependency_lane(root: Path, dependencies: set[str]) -> bool:
    """Return whether a dependency diff selects the full Python test lane."""
    return pytest_framework_affected(root, dependencies) or repository_cli_affected(
        root, dependencies
    )


def _generated_artifact_test_records(root: Path) -> list[object]:
    """Load and validate the generated-artifact test records."""
    registry_path = root / GENERATED_ARTIFACT_TESTS
    if not registry_path.is_file():
        return []
    try:
        payload = json.loads(registry_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid generated artifact test registry: {exc}") from exc
    records = payload.get("tests") if isinstance(payload, dict) else None
    if not isinstance(records, list):
        raise ValueError(
            "Invalid generated artifact test registry: tests must be a list"
        )
    return records


def _tests_by_generated_artifact(records: list[object]) -> dict[str, set[str]]:
    """Build the artifact-to-test index from validated registry records."""
    tests_by_artifact: dict[str, set[str]] = {}
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Invalid generated artifact test registry: test entry")
        node = record.get("node")
        artifacts = record.get("artifacts")
        if not isinstance(node, str) or not isinstance(artifacts, list):
            raise ValueError("Invalid generated artifact test registry: test fields")
        test_path = node.partition("::")[0]
        for artifact in artifacts:
            if not isinstance(artifact, str):
                raise ValueError(
                    "Invalid generated artifact test registry: artifact path"
                )
            tests_by_artifact.setdefault(artifact, set()).add(test_path)
    return tests_by_artifact


def _generated_artifact_routes(root: Path) -> list[object]:
    """Load and validate generated-artifact sibling routes."""
    routing_path = root / GENERATED_ARTIFACT_ROUTING
    if not routing_path.is_file():
        return []
    try:
        routing = yaml.safe_load(routing_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"Invalid generated artifact routing registry: {exc}") from exc
    routes = routing.get("routes") if isinstance(routing, dict) else None
    if not isinstance(routes, list):
        raise ValueError(
            "Invalid generated artifact routing registry: routes must be a list"
        )
    return routes


def _route_outputs(route: object) -> list[str]:
    """Return one validated generated-artifact route output list."""
    if not isinstance(route, dict):
        raise ValueError("Invalid generated artifact routing registry: route entry")
    outputs = route.get("outputs")
    if not isinstance(outputs, list) or not all(
        isinstance(output, str) for output in outputs
    ):
        raise ValueError("Invalid generated artifact routing registry: outputs")
    return outputs


def _output_matches_path(output: str, path: str) -> bool:
    """Return whether an output file or directory owns ``path``."""
    return path == output or (output.endswith("/") and path.startswith(output))


def _tests_for_route(
    outputs: list[str], tests_by_artifact: dict[str, set[str]]
) -> set[str]:
    """Return tests registered for every file below the route outputs."""
    return {
        target
        for output in outputs
        for artifact, artifact_tests in tests_by_artifact.items()
        if _output_matches_path(output, artifact)
        for target in artifact_tests
    }


def _generated_artifact_targets(path: str, root: Path) -> list[str]:
    """Return tests declared for a generated artifact or one of its siblings."""
    records = _generated_artifact_test_records(root)
    tests_by_artifact = _tests_by_generated_artifact(records)
    targets = set(tests_by_artifact.get(path, set()))

    routes = _generated_artifact_routes(root)
    for route in routes:
        outputs = _route_outputs(route)
        if not any(_output_matches_path(output, path) for output in outputs):
            continue
        targets.update(_tests_for_route(outputs, tests_by_artifact))
    return sorted(targets)


def _mapped_targets(path: str, root: Path) -> list[str]:
    """Return catalog-mapped tests for one changed path."""
    targets = list(AFFECTED_TESTS_BY_PATH.get(path, ()))
    if (
        path.startswith(".agents/skills/")
        and path.endswith("/SKILL.md")
        and path.count("/") == 3
    ):
        targets.extend(
            (
                CURSOR_SKILL_SYNC_TEST,
                "tests/architecture/test_gitignore_secret_and_agents_policy.py",
                TECH_DEBT_5847_5852_CLOSEOUT_TEST,
            )
        )
    for prefix, values in AFFECTED_TESTS_BY_PREFIX.items():
        if path.startswith(prefix):
            targets.extend(values)
    targets.extend(_generated_artifact_targets(path, root))
    return targets


def _require_targets(targets: list[str], root: Path) -> None:
    """Reject mapped targets that are not files in the repository."""
    missing = sorted({target for target in targets if not (root / target).is_file()})
    if missing:
        raise ValueError("Missing mandatory mapped test targets: " + ", ".join(missing))


def _path_targets(
    path: str, root: Path, read_script_imports: _ReadImportNodes
) -> list[str]:
    """Return the test path or unit directory implied by one changed path."""
    if path.startswith("tests/helpers/") and path.endswith(".py"):
        return _helper_path_targets(path, root)
    if path.startswith(TESTS_PREFIX) and path.endswith(".py"):
        return [path] if (root / path).is_file() else []
    if path.startswith(SRC_BIOETL_PREFIX) and (
        path.endswith(".py") or path.endswith(".pyi")
    ):
        first = path.removeprefix(SRC_BIOETL_PREFIX).split("/", 1)[0]
        candidate = root / "tests" / "unit" / first
        return [candidate.relative_to(root).as_posix()] if candidate.is_dir() else []
    if path.startswith(SCRIPTS_PREFIX) and path.endswith(".py"):
        return _script_targets(path, root, read_script_imports)
    return []


def _helper_path_targets(path: str, root: Path) -> list[str]:
    """Map a changed tests/helpers module to importing tests or its suite."""
    module = ".".join(Path(path).with_suffix("").parts)
    test_roots = (root / "tests",)
    importing_tests = _importing_script_tests(test_roots, module, root)
    helpers_init = root / "tests" / "helpers" / "__init__.py"
    # Package re-exports (from tests.helpers import â€¦) must count as consumers.
    if helpers_init.is_file() and _imports_module(helpers_init, module, root):
        importing_tests |= _importing_script_tests(test_roots, "tests.helpers", root)
    # One-hop: support modules (helpers or other non-test modules under tests/)
    # that import this module expose it to their consumers.
    importing_tests |= _helper_consumer_tests(path, module, root, test_roots)
    if importing_tests:
        targets = {
            test.parent if test.name == CONFTEST_FILENAME else test
            for test in importing_tests
        }
        return sorted(test.relative_to(root).as_posix() for test in targets)
    return _helper_suite(path, root)


def _test_support_modules(root: Path) -> list[Path]:
    """Return non-test Python modules under tests/ (helpers, suite support, â€¦)."""
    tests_root = root / "tests"
    if not tests_root.is_dir():
        return []
    return sorted(
        path
        for path in tests_root.rglob("*.py")
        if path.name != CONFTEST_FILENAME
        and not path.name.startswith("test_")
        and path.name != "__init__.py"
    )


def _helper_consumer_tests(
    path: str,
    module: str,
    root: Path,
    test_roots: tuple[Path, ...],
) -> set[Path]:
    """Return tests that import support modules which themselves import ``module``."""
    changed = (root / path).resolve()
    consumers: set[Path] = set()
    for support in _test_support_modules(root):
        if support.resolve() == changed:
            continue
        if not _imports_module(support, module, root):
            continue
        support_module = ".".join(support.relative_to(root).with_suffix("").parts)
        consumers |= _importing_script_tests(test_roots, support_module, root)
    return consumers


def _script_targets(
    path: str, root: Path, read_script_imports: _ReadImportNodes
) -> list[str]:
    """Return direct or importing tests for one scripts path."""
    relative = Path(path.removeprefix(SCRIPTS_PREFIX))
    test_roots = (root / "tests/unit/scripts", root / "tests/unit/repo_backed/scripts")
    direct_dirs = [test_root / relative.parent for test_root in test_roots]
    if relative.parts[0] == "engineering":
        direct_dirs.append(test_roots[0] / Path(*relative.parts[1:-1]))
    direct_name = f"test_{relative.name.lstrip('_')}"
    direct = {
        candidate
        for directory in direct_dirs
        if (candidate := directory / direct_name).is_file()
    }
    module = ".".join(("scripts", *relative.with_suffix("").parts))
    importing_tests = _importing_script_tests(
        test_roots, module, root, read_import_nodes=read_script_imports
    )
    selected = direct | {
        test.parent if test.name == CONFTEST_FILENAME else test
        for test in importing_tests
    }
    if selected:
        return [test.relative_to(root).as_posix() for test in selected]
    reviewed = (
        AFFECTED_TESTS_BY_PATH.get(path)
        if path in EXPLICIT_SCRIPT_FALLBACK_PATHS
        else ()
    )
    if reviewed:
        return list(reviewed)
    return [
        test_root.relative_to(root).as_posix()
        for test_root in test_roots
        if test_root.is_dir()
    ]


def _importing_script_tests(
    roots: tuple[Path, ...],
    module: str,
    repo_root: Path,
    *,
    read_import_nodes: _ReadImportNodes | None = None,
) -> set[Path]:
    """Return tests and conftest files that statically import a module."""
    return {
        test
        for root in roots
        if root.is_dir()
        for pattern in (TEST_FILE_GLOB, CONFTEST_FILENAME)
        for test in root.rglob(pattern)
        if _imports_module(test, module, repo_root, read_import_nodes=read_import_nodes)
    }


def _dependency_targets(repo_root: Path, dependencies: set[str]) -> list[str]:
    """Reuse source routing and canonical owners for actual dependency consumers."""
    if not dependencies:
        return []
    inventory = repo_root / "configs/quality/source_test_owner_inventory.yaml"
    owners: dict[str, list[str]] = {}
    if inventory.is_file():
        document = yaml.safe_load(inventory.read_text(encoding="utf-8"))
        owners = {row["source"]: row["owner_tests"] for row in document["modules"]}
    targets: list[str] = []
    for consumer in dependency_consumers(repo_root, dependencies):
        selected = _consumer_targets(consumer, repo_root, owners)
        if not selected:
            raise ValueError(
                f"Unconfirmed Python dependency consumer route: {consumer}"
            )
        targets.extend(selected)
    return targets


def _consumer_targets(
    consumer: str, root: Path, owners: dict[str, list[str]]
) -> list[str]:
    """Return the confirmed test route for one dependency consumer."""
    if consumer in owners:
        selected = owners[consumer]
        _require_targets(selected, root)
        return selected
    if consumer.startswith(TESTS_PREFIX):
        if Path(consumer).name == CONFTEST_FILENAME:
            return [Path(consumer).parent.as_posix()]
        if not Path(consumer).name.startswith("test_"):
            return _helper_suite(consumer, root)
    if consumer.startswith("src/memory/"):
        return ["tests/unit/memory"] if (root / "tests/unit/memory").is_dir() else []
    return affected_pytest_targets([consumer], repo_root=root)


def _helper_suite(consumer: str, root: Path) -> list[str]:
    """Shared helpers require their complete owning suite, never a helper file alone."""
    suite = Path(consumer).parent
    while suite.as_posix().startswith(TESTS_PREFIX) and not any(
        (root / suite).rglob(TEST_FILE_GLOB)
    ):
        suite = suite.parent
    if not (root / suite).is_dir() or not any((root / suite).rglob(TEST_FILE_GLOB)):
        raise ValueError(
            f"Unconfirmed Python dependency test-helper owner route: {consumer}"
        )
    return [suite.as_posix()]


def _iter_import_nodes(tree: ast.Module) -> Iterator[ast.Import | ast.ImportFrom]:
    """Find imports without walking subtrees that cannot hold statements."""
    pending: list[ast.AST] = [tree]
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            yield node
        elif isinstance(
            node, (ast.Module, ast.stmt, ast.ExceptHandler, ast.match_case)
        ):
            # Except handlers and match cases are the non-statement wrappers
            # that can contain bodies. Expressions cannot contain imports.
            pending.extend(reversed(tuple(ast.iter_child_nodes(node))))


def _read_import_nodes(test_path: Path) -> tuple[ast.Import | ast.ImportFrom, ...]:
    """Parse a test file and keep only its import statements."""
    tree = ast.parse(test_path.read_text(encoding="utf-8"), filename=str(test_path))
    return tuple(_iter_import_nodes(tree))


def _imports_module(
    test_path: Path,
    module_name: str,
    repo_root: Path,
    *,
    read_import_nodes: _ReadImportNodes | None = None,
) -> bool:
    """Return whether a test statically imports the selected script module."""
    nodes = (read_import_nodes or _read_import_nodes)(test_path)
    parent_module, _, leaf_name = module_name.rpartition(".")
    return any(
        _matches_module_import(
            node,
            module_name=module_name,
            parent_module=parent_module,
            leaf_name=leaf_name,
            test_path=test_path,
            repo_root=repo_root,
        )
        for node in nodes
    )


def _containing_package_parts(path: Path, repo_root: Path) -> tuple[str, ...] | None:
    """Return package parts under tests/scripts/src relative to the checkout."""
    try:
        parts = path.relative_to(repo_root).with_suffix("").parts
    except ValueError:
        return None
    for anchor in ("tests", "scripts", "src"):
        if anchor not in parts:
            continue
        idx = parts.index(anchor)
        # Drop the module/__init__ leaf â€” remaining is the containing package.
        return tuple(parts[idx:-1])
    return None


def _matches_module_import(
    node: ast.AST,
    *,
    module_name: str,
    parent_module: str,
    leaf_name: str,
    test_path: Path,
    repo_root: Path,
) -> bool:
    """Return whether one AST node imports the selected module."""
    if isinstance(node, ast.Import):
        return any(
            alias.name == module_name or alias.name.startswith(f"{module_name}.")
            for alias in node.names
        )
    if not isinstance(node, ast.ImportFrom):
        return False
    imported_module = node.module or ""
    if node.level:
        package_parts = _containing_package_parts(test_path, repo_root)
        if package_parts is None:
            return False
        ascend = node.level - 1
        if ascend > len(package_parts):
            return False
        if ascend:
            package_parts = package_parts[:-ascend]
        suffix = imported_module.split(".") if imported_module else []
        imported_module = ".".join((*package_parts, *suffix))
    return imported_module == module_name or (
        imported_module == parent_module
        and any(alias.name == leaf_name for alias in node.names)
    )


def _load_json_object(raw: str, *, label: str) -> dict[str, Any]:
    """Parse a JSON object and reject every other JSON type."""
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError(f"{label} must be a JSON object")
    return cast(dict[str, Any], payload)


def _decision_map(matrix: dict[str, Any]) -> dict[str, Any]:
    """Return the decisions mapping from a classifier matrix."""
    decisions = matrix.get("decisions", matrix)
    if not isinstance(decisions, dict):
        raise ValueError("decision matrix decisions must be a mapping")
    return cast(dict[str, Any], decisions)


def _env_or_text(value: str, *, from_env: bool) -> str:
    """Return the value itself or the named environment variable."""
    if from_env:
        if value not in os.environ:
            raise ValueError(f"environment variable {value} is missing")
        return os.environ[value]
    return value


def _build_command(args: argparse.Namespace) -> int:
    """Write the gate result map for one decision matrix."""
    matrix = _load_json_object(
        _env_or_text(args.decision_matrix, from_env=args.decision_matrix_env),
        label="decision matrix",
    )
    job_results = dict(args.job_result or [])
    results = build_results(
        _decision_map(matrix),
        job_results,
        head_sha=args.head_sha,
    )
    rendered = json.dumps(results, sort_keys=True, separators=(",", ":"))
    if args.output is not None:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


def _assert_command(args: argparse.Namespace) -> int:
    """Fail when a required owner step did not succeed."""
    matrix = _load_json_object(
        _env_or_text(args.decision_matrix, from_env=args.decision_matrix_env),
        label="decision matrix",
    )
    outcomes = _load_json_object(
        _env_or_text(args.outcomes, from_env=args.outcomes_env),
        label="step outcomes",
    )
    failures = assert_step_outcomes(
        _decision_map(matrix),
        {str(key): str(value) for key, value in outcomes.items()},
        owner=args.owner,
        class_shard=args.class_shard,
    )
    if failures:
        for failure in failures:
            print(f"::error::{failure}", file=sys.stderr)
        return 1
    print(f"{args.owner} required steps succeeded")
    return 0


def _changed_paths(changed_files: list[str]) -> list[str]:
    """Return normalized non-empty paths from a diff."""
    return [path for raw in changed_files if (path := raw.strip().replace("\\", "/"))]


def _has_selection_route(
    path: str, root: Path, read_script_imports: _ReadImportNodes
) -> bool:
    """Return whether one path has an explicit impact-selection route."""
    if path in PYTHON_DEPENDENCY_FILES or _mapped_targets(path, root):
        return True
    if path.startswith(TESTS_PREFIX) and path.endswith(".py"):
        return True
    return bool(_path_targets(path, root, read_script_imports))


def build_shadow_compare(
    changed_files: list[str],
    *,
    repo_root: Path,
    changed_python_dependencies: set[str] | None = None,
    require_all_python_tests: bool = False,
) -> dict[str, Any]:
    """Record the impact selection without changing the executed suite.

    ``affected-pytest`` remains the tests that run. Rollback is to stop
    calling ``shadow-compare``. An empty selection or any path without a
    route fails closed.
    """
    # Reuse parsed imports for this checkout only, across both route passes.
    read_script_imports = cache(_read_import_nodes)
    unmapped = sorted(
        path
        for path in _changed_paths(changed_files)
        if not _has_selection_route(path, repo_root, read_script_imports)
    )
    if unmapped:
        raise ValueError(
            "shadow compare refused unmapped paths: " + ", ".join(unmapped)
        )
    selected = _affected_pytest_targets(
        changed_files,
        repo_root=repo_root,
        changed_python_dependencies=changed_python_dependencies,
        require_all_python_tests=require_all_python_tests,
        read_script_imports=read_script_imports,
    )
    if not selected:
        raise ValueError("shadow compare refused an empty selection")
    full_suite = _python_suite_root(repo_root)
    normalized = [target.rstrip("/") for target in selected]
    return {
        "activation": "not_applied",
        "covers_full_suite": full_suite in normalized,
        "full_suite_root": full_suite,
        "mode": "shadow",
        "selected": normalized,
        "selected_count": len(normalized),
    }


def _write_json(path: Path, payload: str) -> None:
    """Atomically replace one JSON artifact."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(payload, encoding="utf-8")
    os.replace(temporary, path)


def _changed_files(args: argparse.Namespace) -> list[str]:
    """Return explicit paths or the git diff between the two SHAs."""
    if args.changed_file:
        return list(args.changed_file)
    completed = subprocess.run(
        [
            "git",
            "diff",
            "--name-only",
            f"{args.base_sha}...{args.head_sha}",
        ],
        check=True,
        capture_output=True,
        text=True,
        cwd=args.repo_root,
    )
    return [line for line in completed.stdout.splitlines() if line.strip()]


def _dependency_selection(
    args: argparse.Namespace,
    changed: list[str],
) -> tuple[set[str] | None, bool]:
    """Return dependency consumers and the full-suite flag for a diff."""
    if not PYTHON_DEPENDENCY_FILES & set(changed):
        return None, False
    all_tests = pytest_configuration_changed(
        args.repo_root, args.base_sha, args.head_sha
    )
    dependencies = changed_dependencies(
        args.repo_root,
        args.base_sha,
        args.head_sha,
        allow_configuration=True,
    )
    all_tests = all_tests or removed_dependencies(
        args.repo_root, args.base_sha, args.head_sha
    )
    return dependencies, all_tests


def _affected_command(args: argparse.Namespace) -> int:
    """Print pytest targets for the changed files."""
    changed = _changed_files(args)
    try:
        dependencies, all_tests = _dependency_selection(args, changed)
        targets = affected_pytest_targets(
            changed,
            repo_root=args.repo_root,
            changed_python_dependencies=dependencies,
            require_all_python_tests=all_tests,
        )
    except (ValueError, OSError) as error:
        print(f"tests gate selection failed: {error}", file=sys.stderr)
        return 1
    if not targets:
        print("tests gate has no affected pytest target", file=sys.stderr)
        return 1
    print("\n".join(targets))
    return 0


def _shadow_command(args: argparse.Namespace) -> int:
    """Write the observational impact report and fail closed when empty."""
    changed = _changed_files(args)
    try:
        dependencies, all_tests = _dependency_selection(args, changed)
        report = build_shadow_compare(
            changed,
            repo_root=args.repo_root,
            changed_python_dependencies=dependencies,
            require_all_python_tests=all_tests,
        )
    except (ValueError, OSError) as error:
        print(f"shadow compare failed: {error}", file=sys.stderr)
        return 1
    payload = json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n"
    if args.output is None:
        sys.stdout.write(payload)
        return 0
    _write_json(args.output, payload)
    return 0


# The fixed architecture lane skips these markers. See pr-required.yml.
_FIXED_LANE_MARKER = "not slow and not benchmark and not memory"


def _selector_path(target: str) -> str:
    """Return the filesystem path of a pytest path or nodeid."""
    normalized = target.strip().replace("\\", "/").split("::", 1)[0]
    return normalized.rstrip("/")


def _is_parent_of(path: str, root: str) -> bool:
    """Return whether ``path`` is a directory that contains ``root``."""
    return bool(path) and root.startswith(f"{path}/")


def _is_under(path: str, root: str) -> bool:
    """Return whether ``path`` is ``root`` or a path inside it."""
    return path == root or path.startswith(f"{root}/")


@dataclass(frozen=True)
class AffectedSubtraction:
    """Targets to run after the fixed lane has covered its nodeids."""

    execution_targets: tuple[str, ...]
    ignore_paths: tuple[str, ...]
    intersection: tuple[str, ...]


def _is_pytest_nodeid(line: str) -> bool:
    """Return True for one quiet-collection nodeid without regex backtracking."""
    if not line or any(character.isspace() for character in line):
        return False
    head, separator, tail = line.partition("::")
    return bool(head and separator and tail)


def _collect_nodeids(
    repo_root: Path,
    targets: Sequence[str],
    *,
    marker: str | None = None,
) -> set[str]:
    """Collect pytest nodeids. A broken selector fails closed.

    ``marker`` matches the fixed lane so tests it skips stay in the remainder.
    """
    if not targets:
        return set()
    command = [
        sys.executable,
        "-m",
        "pytest",
        "--rootdir",
        str(repo_root.resolve()),
        "--collect-only",
        "-q",
        "-p",
        "no:benchmark",
        "-p",
        "no:xdist",
        "-p",
        "no:cov",
        "--override-ini",
        "addopts=",
        "--import-mode=importlib",
        "--disable-warnings",
    ]
    if marker:
        command.extend(["-m", marker])
    command.extend(targets)
    completed = subprocess.run(
        command,
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode not in (0, 5):
        detail = completed.stderr.strip() or completed.stdout.strip()
        message = (
            "pytest collection failed for "
            f"{', '.join(targets)} ({completed.returncode}): {detail}"
        )
        raise ValueError(message)
    return {
        line.strip()
        for line in completed.stdout.splitlines()
        if _is_pytest_nodeid(line.strip())
    }


def _partition_affected(
    affected_targets: Sequence[str],
    fixed_roots: Sequence[str],
) -> tuple[list[str], list[str], list[str]]:
    """Split affected selectors into kept paths, overlaps, and ignore roots."""
    kept: list[str] = []
    overlapping: list[str] = []
    for target in affected_targets:
        path = _selector_path(target)
        if any(_is_parent_of(path, root) for root in fixed_roots):
            kept.append(target)
            continue
        if any(_is_under(path, root) for root in fixed_roots):
            overlapping.append(target)
            continue
        kept.append(target)
    ignore = [
        root
        for root in fixed_roots
        if any(
            _is_parent_of(_selector_path(target), root) for target in affected_targets
        )
    ]
    return kept, overlapping, ignore


def plan_affected_subtraction(
    affected_targets: Sequence[str],
    fixed_targets: Sequence[str],
    *,
    collect_nodeids: Callable[..., set[str]],
) -> AffectedSubtraction:
    """Remove fixed-lane coverage without expanding disjoint targets.

    A selector outside the fixed roots stays a path. A selector inside a fixed
    root contributes only the nodeids that lane does not run (``slow``,
    ``benchmark``, and ``memory``). A parent such as ``tests`` stays one path,
    ignores the fixed root, and adds those same skipped nodeids explicitly.
    Collection failure is fail-closed and must not fall back to the broad path.
    """
    if not affected_targets:
        raise ValueError("tests gate has no affected pytest target")
    fixed_roots = [path for target in fixed_targets if (path := _selector_path(target))]
    if not fixed_roots:
        raise ValueError("fixed lane has no selector")
    kept, overlapping, ignore = _partition_affected(affected_targets, fixed_roots)
    covered: set[str] = set()
    remainder: list[str] = []

    def _split(targets: Sequence[str]) -> None:
        executed = set(collect_nodeids(targets, marker=_FIXED_LANE_MARKER))
        present = set(collect_nodeids(targets))
        covered.update(executed)
        remainder.extend(sorted(present - executed))

    if ignore:
        _split(ignore)
    if overlapping:
        _split(overlapping)
    execution = list(kept)
    execution.extend(nodeid for nodeid in remainder if nodeid not in execution)
    return AffectedSubtraction(
        execution_targets=tuple(execution),
        ignore_paths=tuple(dict.fromkeys(ignore)),
        intersection=tuple(sorted(covered)),
    )


def _read_target_lines(path: Path) -> list[str]:
    """Return non-empty selectors from one target file."""
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _write_lines(path: Path, lines: Sequence[str]) -> None:
    """Atomically replace one selector file."""
    payload = ("\n".join(lines) + "\n") if lines else ""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f"{path.suffix}.tmp")
    temporary.write_text(payload, encoding="utf-8")
    os.replace(temporary, path)


def _report_intersection(
    intersection: Sequence[str], ignore_paths: Sequence[str]
) -> None:
    """Print covered nodeids. An empty intersection is explicit."""
    print("## Affected nodeids already covered by the fixed lane", file=sys.stderr)
    if intersection:
        for nodeid in intersection:
            print(nodeid, file=sys.stderr)
    else:
        print("None", file=sys.stderr)
    if ignore_paths:
        print("fixed-lane ignores: " + ", ".join(ignore_paths), file=sys.stderr)


def _subtract_affected_command(args: argparse.Namespace) -> int:
    """Write the affected targets that the fixed lane does not already run."""
    try:
        affected = _read_target_lines(args.affected_file)

        def collect(targets: Sequence[str], *, marker: str | None = None) -> set[str]:
            return _collect_nodeids(args.repo_root, targets, marker=marker)

        plan = plan_affected_subtraction(
            affected,
            list(args.fixed_targets),
            collect_nodeids=collect,
        )
    except (OSError, ValueError) as error:
        print(f"tests gate selection failed: {error}", file=sys.stderr)
        return 1
    _report_intersection(plan.intersection, plan.ignore_paths)
    _write_lines(args.output, plan.execution_targets)
    _write_lines(args.ignore_file, plan.ignore_paths)
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the lane-results command parser."""
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    build = subparsers.add_parser("build")
    build.add_argument("--decision-matrix", required=True)
    build.add_argument("--decision-matrix-env", action="store_true")
    build.add_argument("--head-sha", required=True)
    build.add_argument(
        "--job-result",
        action="append",
        type=_job_result_pair,
        default=[],
    )
    build.add_argument("--output", type=Path)
    build.set_defaults(handler=_build_command)

    assert_steps = subparsers.add_parser("assert-steps")
    assert_steps.add_argument("--decision-matrix", required=True)
    assert_steps.add_argument("--decision-matrix-env", action="store_true")
    assert_steps.add_argument("--outcomes", required=True)
    assert_steps.add_argument("--outcomes-env", action="store_true")
    assert_steps.add_argument("--owner", required=True, choices=sorted(OWNER_STEPS))
    assert_steps.add_argument(
        "--class-shard", choices=_CLASS_SHARDS, default="combined"
    )
    assert_steps.set_defaults(handler=_assert_command)

    affected = subparsers.add_parser("affected-tests")
    affected.add_argument("--repo-root", type=Path, default=Path("."))
    affected.add_argument("--base-sha", default="")
    affected.add_argument("--head-sha", default="HEAD")
    affected.add_argument("--changed-file", action="append", default=[])
    affected.set_defaults(handler=_affected_command)

    shadow = subparsers.add_parser("shadow-compare")
    shadow.add_argument("--repo-root", type=Path, default=Path("."))
    shadow.add_argument("--base-sha", default="")
    shadow.add_argument("--head-sha", default="HEAD")
    shadow.add_argument("--changed-file", action="append", default=[])
    shadow.add_argument("--output", type=Path)
    shadow.set_defaults(handler=_shadow_command)

    subtract = subparsers.add_parser("subtract-affected")
    subtract.add_argument("--repo-root", type=Path, default=Path("."))
    subtract.add_argument("--fixed-targets", nargs="+", required=True)
    subtract.add_argument("--affected-file", type=Path, required=True)
    subtract.add_argument("--output", type=Path, required=True)
    subtract.add_argument("--ignore-file", type=Path, required=True)
    subtract.set_defaults(handler=_subtract_affected_command)
    physical = subparsers.add_parser("physical-parity")
    physical.add_argument("--junit", type=Path, required=True)
    physical.add_argument("--negative-control", action="store_true")
    physical.set_defaults(handler=_physical_parity_command)
    return parser


REPO_ROOT = Path(__file__).resolve().parents[3]
NEGATIVE_CONTROL_ENV = "BIOETL_PHYSICAL_PARITY_NEGATIVE_CONTROL"
TARGETS = (
    "tests/integration/infrastructure/storage/test_issue_12475_physical_parity.py",
    "tests/integration/infrastructure/storage/test_gold_writer_versioning.py",
    "tests/unit/domain/exceptions/test_storage.py",
    "tests/unit/infrastructure/storage/test_silver_writer_validation.py",
    "tests/unit/infrastructure/storage/silver_writer/test_silver_writer_schema.py",
    "tests/e2e/test_pipeline_with_schema_drift_e2e.py",
    "tests/integration/infrastructure/storage/test_issue_12474_parity_control.py",
)


def _unsuccessful_parity_cases(cases: Sequence[ET.Element]) -> list[str]:
    """Keep every failed, errored or skipped testcase diagnostic in order."""
    errors = []
    for case in cases:
        for tag in ("failure", "error", "skipped"):
            if case.find(tag) is not None:
                errors.append(f"{case.get('classname')}.{case.get('name')}: {tag}")
    return errors


def validate_junit(path: Path, targets: tuple[str, ...] = TARGETS) -> list[str]:
    """Require passing, nonempty, unskipped evidence for every selected module."""
    if not targets:
        return ["empty parity selection"]
    if not path.is_file():
        return ["missing parity JUnit"]
    try:
        cases = list(ET.parse(path).getroot().iter("testcase"))
    except (ET.ParseError, OSError) as exc:
        return [f"unreadable parity JUnit: {exc}"]
    errors = []
    if not cases:
        errors.append("empty parity JUnit")
    errors.extend(_unsuccessful_parity_cases(cases))
    for target in targets:
        module = target.removesuffix(".py").replace("/", ".")
        if not any(
            (case.get("classname") or "") == module
            or (case.get("classname") or "").startswith(module + ".")
            for case in cases
        ):
            errors.append(f"missing parity module: {target}")
    return errors


def _physical_parity_command(args: argparse.Namespace) -> int:
    """Run one canonical matrix with real Delta/Arrow and preserve its JUnit."""
    missing = [target for target in TARGETS if not (REPO_ROOT / target).is_file()]
    if not TARGETS or missing:
        print(f"Missing/empty mandatory parity selection: {missing}", file=sys.stderr)
        return 2
    for backend in ("deltalake", "pyarrow", "zstandard"):
        if importlib.util.find_spec(backend) is None:
            print(f"Missing mandatory parity backend: {backend}", file=sys.stderr)
            return 2
    junit = args.junit.resolve()
    junit.parent.mkdir(parents=True, exist_ok=True)
    if junit.exists():
        print(f"Refusing stale parity evidence: {junit}", file=sys.stderr)
        return 2
    env = dict(os.environ)
    env.pop("PYTEST_ADDOPTS", None)
    # Ambient values cannot accidentally enable or mask the controlled run.
    env[NEGATIVE_CONTROL_ENV] = "1" if args.negative_control else "0"
    command = [
        sys.executable,
        "-m",
        "pytest",
        *TARGETS,
        "-q",
        "-o",
        "addopts=",
        "--strict-markers",
        "--strict-config",
        "-o",
        "xfail_strict=true",
        "--import-mode=importlib",
        "-p",
        "no:benchmark",
        "--junitxml",
        str(junit),
    ]
    print(f"physical parity argv={command!r}; cwd={REPO_ROOT}", flush=True)
    result = subprocess.run(command, cwd=REPO_ROOT, env=env, check=False)
    errors = validate_junit(junit)
    for error in errors:
        print(error, file=sys.stderr)
    return result.returncode or int(bool(errors))


def _job_result_pair(raw: str) -> tuple[str, str]:
    """Parse one owner=result argument into a pair."""
    job_name, separator, result = raw.partition("=")
    if not separator or not job_name or not result:
        raise argparse.ArgumentTypeError("expected name=result")
    return job_name, result


def main(argv: list[str] | None = None) -> int:
    """Run the selected lane-results command."""
    args = build_parser().parse_args(argv)
    return cast(int, args.handler(args))


if __name__ == "__main__":
    raise SystemExit(main())

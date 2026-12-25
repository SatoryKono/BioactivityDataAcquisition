#!/usr/bin/env python3
"""Unified entry point for scripts/ops commands.

Usage:
    python -m scripts.ops <command> [args...]
    python -m scripts.ops --help

Stable commands:
    target-fk-repair    Build additive V30 candidates for missing target FKs
    iuphar-target-cohort Export canonical targets and assemble Stage 0 evidence
    iuphar-gold-rehearsal  Reclassify Gold v21 twice and verify the physical readback
    target-classification-migration
                       Prepare, promote, restore, or report target classification acceptance
    target-qualification-tooling
                       Run local D1-A rebind, D2-B diagnostic export, or D3-A readback validation
    recover-composite-target-pair
                       Restore a sealed Composite Target 1.7 partial write
    rf100-cache-readiness
                       Verify RF-100 ChEMBL manifest and Composite cache readiness
    salt-rotate        Rotate PII hashing salt
    check-observability-ports
                       Compare published observability endpoints with container health
    rerender-grafana   Rerender Grafana dashboard screenshots
    render-grafana-matrix
                       Render the standard, full-page, kiosk, and repeat matrix
    assess-grafana-captures
                       Assess explicit immutable provenance/layout/accessibility packs
    audit-live-grafana Run reviewed live Grafana datasource/frame audit
    check-dashboard-panel-fill
                       Fail if any shipped panel fill returns gateway/query error
    check-grafana-audit-preflight
                       Check local stack readiness for a full Grafana dashboard audit
    check-bioetl-prometheus-scrape
                       Fail-closed smoke: BioETL Prometheus scrape target must be UP
    archive-control-plane
                       Create or verify a local control-plane archive copy
    run-report-campaign
                       Publish by default; confirm isolated mode in an interactive terminal
    ensure-quarantine-explorer
                       REMOVED stub (exit 2): Quarantine Explorer UI no longer shipped
    run-grafana-audit-cycle
                       Run preflight, screenshot refresh, and live Grafana audit
    fingerprint-router-rootfs  Hash trusted host Docker exports
    verify-router-managed-image  Verify managed image delivery against pinned host
    promote-router-host-release  Materialize a verified immutable host release
    refresh-router-host-provenance  Bind declared delivery to original CI evidence
    refresh-router-delivery  Check/update pins from physically verified rebuilt images
    apply-grafana-phase25-srs-prr-budget
                       Apply the Grafana selected-run-status donor changes
    apply-grafana-phase2-remainder
                       Apply remaining Grafana Phase 2 dashboard edits
    apply-grafana-phase4-dead-vars
                       Remove retired Grafana dashboard variables
    apply-grafana-phase4-reflow
                       Apply Grafana Phase 4 panel layout changes
    lint-grafana-phase2
                       Lint the provisioned Grafana Phase 2 profile
    seed-dc6-pipeline-run-report
                       Seed the local DC-6 pipeline run report
    wsl-proxy          Start WSL proxy helper
    codex              Launch Codex via repo-local bootstrap adapter (shell)
    codex-exec         Launch Codex full-auto via repo-local bootstrap adapter (shell)
    codex-headless     Launch Codex without MCP servers (canonical shell)
    diagnose-codex-wsl Run Codex WSL diagnostics (canonical shell)
    setup-agents       Sync Codex agents (canonical shell)
    setup-plugins      Setup plugins via ops bootstrap helper (shell)
    setup-skills       Sync Codex skills (canonical shell)
    check-skills       Check AI skills layout (shell)
    check-mirror       Check skills mirror sync (shell)
    deploy             Deploy BioETL (shell)
"""

from __future__ import annotations

from pathlib import Path

from scripts.engineering.common.cli_dispatch import (
    dispatch_cli,
    python_command,
    module_command,
    shell_command,
)

_TARGET_CLASSIFICATION_MIGRATION_MODULE = "scripts.ops.target_classification_migration"

_PYTHON_COMMAND_PATHS = {
    "salt-rotate": "maintenance/security/salt_rotate.py",
    "check-observability-ports": "observability/check_published_observability_endpoints.py",
    "rerender-grafana": "observability/grafana/rerender_grafana_screenshots.py",
    "render-grafana-matrix": ("observability/grafana/run_grafana_render_matrix.py"),
    "assess-grafana-captures": "observability/grafana/capture_acceptance.py",
    "audit-live-grafana": "observability/grafana/audit_live_grafana_panels.py",
    "check-dashboard-panel-fill": (
        "observability/grafana/check_dashboard_panel_fill.py"
    ),
    "check-grafana-audit-preflight": (
        "observability/grafana/check_grafana_dashboard_audit_preflight.py"
    ),
    "check-bioetl-prometheus-scrape": (
        "observability/check_bioetl_prometheus_scrape.py"
    ),
    "archive-control-plane": "observability/archive_control_plane.py",
    "ensure-quarantine-explorer": (
        "observability/grafana/ensure_quarantine_explorer.py"
    ),
    "run-grafana-audit-cycle": (
        "observability/grafana/run_grafana_dashboard_audit_cycle.py"
    ),
    "wsl-proxy": "runtime/wsl/wsl_proxy.py",
}
COMMAND_SPECS = {
    name: python_command(script) for name, script in _PYTHON_COMMAND_PATHS.items()
}

COMMAND_SPECS.update(
    {
        "run-report-campaign": module_command(
            "scripts.ops.observability.run_report_campaign"
        ),
        "target-fk-repair": module_command("scripts.ops.target_fk_repair"),
        "iuphar-target-cohort": module_command("scripts.ops.iuphar_target_cohort"),
        "iuphar-gold-rehearsal": module_command("scripts.ops.iuphar_gold_rehearsal"),
        "qualify-target-subclasses": module_command(
            _TARGET_CLASSIFICATION_MIGRATION_MODULE, "qualify-subclasses"
        ),
        "target-v37-fresh-root": module_command("scripts.ops.target_v37_fresh_root"),
        "target-qualification-tooling": module_command(
            "scripts.ops.target_qualification_tooling"
        ),
        "target-classification-migration": module_command(
            _TARGET_CLASSIFICATION_MIGRATION_MODULE
        ),
        "recover-composite-target-pair": module_command(
            _TARGET_CLASSIFICATION_MIGRATION_MODULE, "recover-composite-pair"
        ),
        "target-classification-rehearsal-receipt": module_command(
            "scripts.ops.target_classification_rehearsal_receipt"
        ),
        "rf100-cache-readiness": module_command("scripts.ops.rf100_cache_readiness"),
        "promote-router-host-release": module_command(
            "scripts.ops.observability.promote_router_host_release"
        ),
        "refresh-router-host-provenance": module_command(
            "scripts.ops.observability.refresh_router_host_provenance"
        ),
        "fingerprint-router-rootfs": module_command(
            "scripts.ops.observability.grafana.router_rootfs"
        ),
        "verify-router-managed-image": module_command(
            "scripts.ops.observability.grafana.router_managed_image"
        ),
        "refresh-router-delivery": module_command(
            "scripts.ops.observability.grafana.refresh_router_delivery"
        ),
        "apply-grafana-phase25-srs-prr-budget": module_command(
            "scripts.ops.observability.grafana.apply_phase25_srs_prr_budget"
        ),
        "apply-grafana-phase2-remainder": module_command(
            "scripts.ops.observability.grafana.apply_phase2_remainder"
        ),
        "apply-grafana-phase4-dead-vars": module_command(
            "scripts.ops.observability.grafana.apply_phase4_dead_vars"
        ),
        "apply-grafana-phase4-reflow": module_command(
            "scripts.ops.observability.grafana.apply_phase4_reflow"
        ),
        "lint-grafana-phase2": module_command(
            "scripts.ops.observability.grafana.lint_dashboard_phase2"
        ),
        "seed-dc6-pipeline-run-report": module_command(
            "scripts.ops.observability.seed_dc6_pipeline_run_report"
        ),
    }
)

_SHELL_COMMAND_PATHS = {
    "codex": "launchers/codex/codex.sh",
    "codex-exec": "launchers/codex/codex-exec.sh",
    "codex-headless": "../ai/codex/headless.sh",
    "diagnose-codex-wsl": "../ai/codex/diagnose_wsl.sh",
    "setup-agents": "../ai/codex/setup_agents.sh",
    "setup-plugins": "launchers/codex/setup_plugins.sh",
    "setup-skills": "../ai/codex/setup_skills.sh",
    "check-skills": "support/skills/check_ai_skills_layout.sh",
    "check-mirror": "support/skills/check_skills_mirror.sh",
    "deploy": "runtime/deploy/deploy-bioetl.sh",
}
SHELL_COMMAND_SPECS = {
    name: shell_command(script) for name, script in _SHELL_COMMAND_PATHS.items()
}

_DIR = Path(__file__).parent


def main(argv: list[str] | None = None) -> int:
    return dispatch_cli(
        argv,
        help_text=__doc__ or "",
        commands={**COMMAND_SPECS, **SHELL_COMMAND_SPECS},
        base_dir=_DIR,
        sort_available=True,
    )


if __name__ == "__main__":
    raise SystemExit(main())

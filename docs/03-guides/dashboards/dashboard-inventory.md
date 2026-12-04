______________________________________________________________________

Version: 1.0.0
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team
  Last verified: '2026-11-17'

______________________________________________________________________

# Dashboard Inventory And Versioning Policy

## Purpose

This page is the canonical human-readable inventory for shipped Grafana
dashboards.

Current sources of truth:

- dashboard JSON: `grafana/dashboards/*.json`
- machine-readable mapping:
  `docs/03-guides/dashboards/contracts/dashboard-inventory.yaml`

Use this page when you need one authoritative mapping between dashboard JSON,
published docs, primary panel references, data sources, and naming/versioning
policy.

## Shipped Dashboard Mapping

| Dashboard | JSON file | Family | Primary docs | Panel docs | Datasources | Versioning form |
| --- | --- | --- | --- | --- | --- | --- |
| `2. Replay Readiness` | `grafana/dashboards/bioetl-control-plane-v1.json` | primary | [dashboard-v2-usage.md](dashboard-v2-usage.md), [Monitoring Guide](../../05-operations/01-monitoring-guide.md) | [bioetl-control-plane-v1-panels.md](panels/bioetl-control-plane-v1-panels.md) | Prometheus, Grafana, BioETL Ops HTTP | versioned (`v1`) |
| `3. Run Overview` | `grafana/dashboards/bioetl-overview-v2.json` | primary | [dashboard-v2-usage.md](dashboard-v2-usage.md), [monitoring-index.md](monitoring-index.md) | [bioetl-overview-v2-panels.md](panels/bioetl-overview-v2-panels.md) | Prometheus, Grafana, BioETL Ops HTTP | versioned (`v2`) |
| `4. Data Quality` | `grafana/dashboards/bioetl-dq-v2.json` | primary | [dashboard-v2-usage.md](dashboard-v2-usage.md), [Monitoring Guide](../../05-operations/01-monitoring-guide.md) | [bioetl-dq-v2-panels.md](panels/bioetl-dq-v2-panels.md) | Prometheus, Grafana, BioETL Ops HTTP | versioned (`v2`) |
| `5. Incident Workspace` | `grafana/dashboards/bioetl-incident-v1.json` | adjunct | [dashboard-system-2.0-phase2-residual.md](dashboard-system-2.0-phase2-residual.md) | [bioetl-incident-v1-panels.md](panels/bioetl-incident-v1-panels.md) | Prometheus, Grafana, BioETL Ops HTTP | versioned (`v1`) |
| `1. Run Explorer` | `grafana/dashboards/bioetl-run-explorer-v1.json` | adjunct | [dashboard-system-2.0-phase2-residual.md](dashboard-system-2.0-phase2-residual.md) | [bioetl-run-explorer-v1-panels.md](panels/bioetl-run-explorer-v1-panels.md) | Grafana, BioETL Ops HTTP | versioned (`v1`) |

> **Shipped surface = 5 dashboards** (portfolio cap; Phase-2 residual #6828). Machine inventory:
> `docs/03-guides/dashboards/contracts/dashboard-inventory.yaml`.

> **Retired (not shipped JSON):**
>
> - `bioetl-runtime` (Pipeline Diagnostics, JSON deleted)
> - `bioetl-provider-health-v2` (Provider Health, JSON deleted)
> - `bioetl-workflow-overview` — merged into Pipeline Diagnostics workflow band
> - `bioetl-alerts-slo` — folded into Overview Alert/SLO triage
> - `bioetl-silver-reject-explorer` — removed 2026-07-23; use `bioetl quarantine inspect`
>
> See [monitoring-surface-reduction](../../05-operations/runbooks/monitoring-surface-reduction-2026-07-23.md).

## Versioning And Naming Policy

### Versioned dashboards

Use an explicit version suffix such as `-v1` or `-v2` when a dashboard
represents a maintained major revision line of an existing conceptual family.

Current examples:

- `bioetl-control-plane-v1`
- `bioetl-overview-v2`
- `bioetl-dq-v2`

### Stable unversioned dashboards

Use a stable unversioned name when the dashboard is an adjunct, explorer, or
currently single-line operational surface without parallel major revisions.

Current examples:

- _(none left; `bioetl-runtime` was the last unversioned example, retired)_

### Governance rule

- If a future dashboard replaces an existing conceptual family while the old
  family still matters for traceability or operator cognition, the new shipped
  JSON SHOULD use an explicit version suffix.
- Do not introduce mixed aliases where docs, JSON, and panel guides use
  different family names for the same shipped surface.

## Datasource Boundary

Current shipped datasource families:

- Prometheus
- BioETL Ops HTTP (Infinity → main `bioetl health server` `:8000`)
- Grafana (built-in)

Removed 2026-07-23: Loki, Tempo, Quarantine Explorer (Infinity `:8081`),
Silver Reject Explorer dashboard. Domain Medallion quarantine write/storage and
CLI inspect/replay/purge remain.

## Validation

Preferred validation surfaces:

Load the required Grafana settings from the repository `.env` into the command
process environment. Use `--skip-screenshot-check` for a readiness check before
rendering. Run the full preflight after the renderer writes its evidence.
When rendering adaptive dashboard models, use `--dashboard-profile adaptive`
for both the renderer and preflight. The default is `native`.

```bash
python -m scripts.ops audit-live-grafana
python -m scripts.ops rerender-grafana --fallback playwright
python -m scripts.ops check-grafana-audit-preflight
python -m scripts.engineering.qa report-dashboard-inventory --check --json --all-profiles
python -m pytest tests/integration/ci/test_dashboard_docs_yaml_consistency.py -q
python -m pytest tests/integration/ci/test_dashboard_active_docs_sync.py -q
```

## Related References

- [Dashboards Docs Index](./README.md)
- [Monitoring Docs Index](monitoring-index.md)
- [Dashboard Guide](../dashboard-guide.md)
- `docs/03-guides/dashboards/contracts/dashboard-inventory.yaml`

______________________________________________________________________

Version: 1.1.0
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team

Last verified: '2026-08-05'

______________________________________________________________________

# Variables Guide (Grafana Dashboards)

Дата сверки: **2026-08-05**
Источник истины: `grafana/dashboards/*.json`

## Нормативный источник

Нормативные источники:

- переменные, selector taxonomy, hidden-hand-off classes:
  `docs/03-guides/dashboards/contracts/selector-contracts.yaml`
- dashboard-link vars и time handoff:
  `docs/03-guides/dashboards/contracts/navigation-links.yaml`

Используйте YAML-секции из `navigation-links.yaml`:
- `required_link_vars_by_target_uid`
- `allowed_dashboard_link_vars`
- `forbidden_dashboard_link_vars_by_target_uid`
- `time_handoff_requirements`
- `default_time_refresh_policy` / `default_time_refresh_policy_exceptions`

Используйте YAML-секции из `selector-contracts.yaml`:
- `selector_taxonomy`
- `dashboard_families`
- `shipped_selector_registry`
- `ship_now_selector_contract_by_uid`
- `hidden_handoff_contract`

Этот guide оставлен как explanatory reference (контекст и примеры), без повторного нормирования MUST/SHOULD правил.

## Test coverage expectations

- Links contract: `tests/integration/test_grafana_dashboard_links.py`
- Variable contract checks: `tests/integration/test_grafana_config.py` + `tests/integration/_grafana_test_support.py`
- Selector taxonomy / registry checks: `tests/integration/test_grafana_selector_contract.py`
- Variable reference mirror checks: `tests/integration/test_grafana_variable_reference.py`
- Exact-id isolation checks: primary `run_id` is preserved only between
  primary dashboards as HTTP identity context; Silver `quarantine_run_id` and
  `payload_hash` запрещены в Prometheus label filtering and generic
  cross-dashboard links. `bioetl-overview-v2` exposes control-plane-backed
  `run_id=-` for its local `ID` panel.
- Provider Health is provider-first even though it exposes the shared
  `$workflow/$pipeline/$run_type/$run_id` shell. `$run_id` remains HTTP identity
  context for shared `ID`/`Processed Records` surfaces only; Provider Health
  PromQL must not add a `run_id` label. The 12h UNKNOWN-vs-OK contract uses
  provider telemetry: `bioetl_provider_current_status` plus
  `bioetl_provider_range_operational_ok` in the active Grafana range.
- `$stage` defaults to **All** on Pipeline Diagnostics (`bioetl-runtime`). The
  shipped Data Quality dashboard no longer defines a stage selector.
- `$provider` on Provider Health and Incident Workspace is **derived**: first
  name segment of `$pipeline` when pipeline is set (same heuristic as runtime
  `$provider_hint`); else first segment of `$workflow` when workflow is set;
  else fail-closed `unknown` when neither is set.
- Workflow and Run ID stay above the working dashboard. Open **Dashboard
  controls** for Pipeline, Run Type, and the available dashboard-specific
  controls. Their selected values stay in the dashboard URL.

## UID → Variables (inventory parity reference)

| Dashboard UID | Variables |
|---|---|
| `bioetl-control-plane-v1` | `$pipeline`, `$pipeline_catalog_snapshot`, `$run_catalog_status`, `$run_id`, `$run_type`, `$run_type_catalog_snapshot`, `$selector_catalog_availability`, `$workflow`, `$workflow_catalog_snapshot` |
| `bioetl-dq-v2` | `$pipeline`, `$pipeline_catalog_snapshot`, `$run_catalog_status`, `$run_id`, `$run_type`, `$run_type_catalog_snapshot`, `$selected_context_snapshot`, `$selected_pipeline`, `$selected_run_id`, `$selector_catalog_availability`, `$workflow`, `$workflow_catalog_snapshot` |
| `bioetl-incident-v1` | `$alert_history`, `$alert_history_caption`, `$pipeline`, `$pipeline_catalog_snapshot`, `$provider`, `$read_latency_quantile`, `$run_catalog_status`, `$run_id`, `$run_type`, `$run_type_catalog_snapshot`, `$selector_catalog_availability`, `$trb_pipe`, `$workflow`, `$workflow_evidence_freshness` |
| `bioetl-overview-v2` | `$pipeline`, `$pipeline_catalog_snapshot`, `$run_catalog_status`, `$run_id`, `$run_type`, `$run_type_catalog_snapshot`, `$selected_context_snapshot`, `$selected_pipeline`, `$selected_run_id`, `$selector_catalog_availability`, `$workflow`, `$workflow_catalog_snapshot` |
| `bioetl-run-explorer-v1` | `$lookup_run_id`, `$pipeline`, `$pipeline_catalog_snapshot`, `$run_catalog_status`, `$run_id`, `$run_type`, `$run_type_catalog_snapshot`, `$selector_catalog_availability`, `$workflow`, `$workflow_catalog_snapshot` |
| `bioetl-silver-reject-explorer` (retired) | `$field`, `$payload_hash`, `$pipeline`, `$quarantine_run_id`, `$reason_code`, `$run_type` |
| `bioetl-workflow-overview` (retired) | `$pipeline`, `$pipeline_context`, `$pipeline_context_exact`, `$provider_context`, `$provider_context_exact`, `$run_id`, `$run_type`, `$run_type_context`, `$run_type_context_exact`, `$status`, `$step_kind`, `$step_status`, `$workflow`, `$workflow_context` |
| `bioetl-alerts-slo` (retired) | `$pipeline`, `$run_type`, `$workflow` |

Runtime and Provider Health are retired. Their legacy URLs redirect to Run Overview; saved Provider Evidence uses the selected Run ID and panel 9480.

### Explicit Run ID context (LA-12)

Overview shows Review Run Context and Data Quality shows Review Selected Run
Context on the first screen.
SELECT RUN prompts for an exact Run ID. Choosing an ID changes the context
to EXPLICIT and keeps that exact request. Execution and Verdict remain distinct.
`context_checked_at` records the Grafana query evaluation. The navigation badge
summarizes the HTTP-backed selector snapshots. Run ID options and their status
come from the same scoped response. Retry catalog preserves the selected Run ID
and time range.

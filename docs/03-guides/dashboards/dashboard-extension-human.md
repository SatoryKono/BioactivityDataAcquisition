______________________________________________________________________

Version: 1.1.0
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team

Last verified: '2026-12-16'

______________________________________________________________________

# Dashboard Extension Guide (Human)

## 1. Shipped dashboards

Use the [dashboard inventory](contracts/dashboard-inventory.yaml) for panel IDs
and [navigation contract](navigation-contract.md) for handoffs. The operator
bus has five destinations in this order.

| Dashboard | UID | Operator task |
| --- | --- | --- |
| 1. Run Explorer | `bioetl-run-explorer-v1` | Select a Run ID from the recent catalog (3010). Workflow, Pipeline and Run Type filter the catalog independently of the time range. |
| 2. Replay Readiness | `bioetl-control-plane-v1` | Read the replay verdict (9422) and inspect its saved checks (9423). |
| 3. Run Overview | `bioetl-overview-v2` | Review saved status (9603), domains (9002), identity (9300) and provider evidence (9480). Fleet alerts have separate scope. |
| 4. Data Quality | `bioetl-dq-v2` | Review Selected Run Quality (9406) and inspect processed records (9403). |
| 5. Incident Workspace | `bioetl-incident-v1` | Triage alerts, suspects and pipeline diagnostics. Distinguish fleet signals from the selected run. |

Pipeline Diagnostics and Provider Health are retired as standalone dashboards.
See the [operator checklist](operator-ux-v2.md) before extending a workflow.

## 2. Optional Scenes routes

The [Scenes registry](../../../grafana/plugins/bioetl-scenes-app/src/routes/routes.json)
lists primary evidence by panel ID. An **Open JSON** link opens the corresponding
dashboard with the route context. It does not execute a check or select a
particular panel. Inspect the named panels on the destination.

| Route | Destination and primary evidence |
| --- | --- |
| Operations Home | Run Overview actions, domains and identity (9604, 9002, 9300) |
| Pipeline Flow | Incident Workspace pipeline diagnostics (9101, 9102, 9105, 9991) |
| Dependency Health | Run Overview saved provider evidence (9480, 9481) |
| Incident Console | Incident Workspace suspects and alerts (2001, 2005, 2006, 2010) |
| Data Trust & Recovery | Replay Readiness verdict and checks (9422, 9423) and Data Quality processed records (9403) |
| Run Explorer | Recent run catalog (3010). Read the current limit on the panel. |

The optional Scenes app needs its own build and deployment. JSON parity checks
validate the references only. In the `prometheus_only` profile each of the five
UIDs opens a static notice. These pages perform no queries. Verify runtime
identity, Ops HTTP readiness and Infinity before selecting the full profile.

## 3. Edit a dashboard

Start with the canonical JSON in `grafana/dashboards/` and its generator.
Preserve the UID, variables, refresh policy and time range unless the migration
explicitly changes them. Regenerate Adaptive and verify both models.

The shared navigation panel (1000) keeps the current board as a non-interactive
item with `aria-current="page"`. Keep one same-tab link per other destination.
Check keyboard focus, contrast in both themes and wrapping at 1024 px.

Keep the answer and scope in the first window, followed by current context,
selected-range evidence and collapsed diagnostic rows. Expand those rows when
auditing. Use action-first titles and visible links to the next step.

## 4. Evidence and visual checks

- Follow the [design system](design-system.md) for thresholds, labels and colors.
  Use OK, WARN, CRIT and UNKNOWN for top-level status. Explain any diagnostic aliases.
- Check stat and gauge threshold colors, including green at the base, orange at
  1 and red at 2 for the standard status scale. Map missing status to gray UNKNOWN.
- Show units and precision explicitly for counts and timestamps. Avoid
  high-cardinality labels on summary panels.
- Distinguish a measured zero from missing telemetry. A zero fallback requires
  evidence of source coverage. Never fill current status or cause gaps with zero.
- Distinguish an empty response from invalid filters and backend failure.
  Use Ops HTTP on port 8000 and Prometheus for evidence.
- Keep retired Loki, Tempo, Explore Logs, Explore Traces and Silver Reject Explorer
  links out of navigation. Use `bioetl quarantine inspect` for record details.
  See [monitoring surface reduction](../../05-operations/runbooks/monitoring-surface-reduction-2026-07-23.md).

## 5. Validation

```bash
uv run python -m scripts.ops.observability.grafana.render_nav_bus --check
uv run python -m scripts.ops.observability.grafana.render_nav_bus --adaptive-profile --check
uv run python -m scripts.engineering.qa check-dashboard-visual-semantics
uv run python -m pytest -q tests/integration/test_grafana_dashboard_provisioning.py tests/architecture/test_dashboard_scenes_contract.py
uv run python -m pytest -q tests/integration/test_dashboard_operator_readability.py tests/integration/test_dashboard_first_window_noscroll.py
```

Check the rendered workflow with a selected run and without one. Keep the
[dashboard index](README.md), [usage guide](dashboard-v2-usage.md), monitoring
guide and Grafana README aligned with any operator-visible change.

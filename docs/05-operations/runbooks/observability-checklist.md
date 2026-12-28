______________________________________________________________________

Version: 1.2.2
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team
  Priority: P2
  Runtime profile: Local-Only single-instance (ADR-010), local filesystem storage, MemoryLock.
Last verified: '2026-12-07'

______________________________________________________________________

# Observability Checklist

**Note**: Поколение v2 дашбордов является каноничным. Isolated 100000 помечается legacy / «не использовать».


## Trigger

- Run this checklist to verify logs, metrics, alerts, and dashboards for the local BioETL runtime.
- Escalate according to the priority declared in metadata when operator ownership is unclear.
- Use this page for operator-side validation and incident triage readiness, not for adapter implementation design.

## Impact

- Priority: P2.
- Delayed handling can extend service disruption, data correctness risk, or operator response time.

## Preconditions

- Runtime profile: Local-Only single-instance (ADR-010), local filesystem storage, MemoryLock.
- Required access: repository checkout, local shell, logs, configuration, and relevant data/control-plane artifacts.

## Procedure

### Check and use the existing monitoring services

Use Grafana on `http://127.0.0.1:3000` and Prometheus on
`http://127.0.0.1:9090` with the credentials required by the deployment.
BioETL serves Run Explorer data through Ops HTTP on port `8000`.
After a fresh run with bronze ≥ 20, check live samples:

```text
curl -sS http://127.0.0.1:8000/metrics | grep -E '^bioetl_(records_processed_total|errors_total)'
```

Expect sample lines without `exposure_source`. Prometheus query `bioetl_records_processed_total{job="bioetl",exposure_source="live"}` must be non-empty.
Grafana and Prometheus HTTP queries and the validators below create no
containers. Use the current report mount and the configured Grafana account
for publication checks. A successful base health request leaves Ops HTTP
readiness and panel query access to be confirmed separately.

To recover the existing monitoring containers, run from their canonical checkout:

```bash
python scripts/ops/runtime/docker/runtime_manager.py recover --stack monitoring --existing-only
```

The manager pins the Docker context and checks the Compose labels, source
paths, image and full ID of every required service before acting. `start`
starts stopped required services. `recover` can also restart an unhealthy
required service. An absent service or an identity mismatch stops recovery.
Treat the report as evidence of container readiness. Check Ops HTTP and the
Grafana data plane separately. Image upgrades and renderer recreation require
their own maintenance step.

For a manual start, verify the same identity before using
`docker start <verified-container-id>` or `docker compose start <service>`.
`docker compose up --no-recreate` can still create an absent service.
The Docker-based screenshot runner creates helper containers and renderer
recreation is a separate maintenance operation. An existing renderer or a
host-side capture can render from the active monitoring stack.

### Verify the dashboard sources before restarting

Record UTC, the release commit, image digests, mounted configuration sources
and served plugin hashes. Compare each fetched model with its selected source
after removing only root `id` and `version`. Verify the two service UIDs
(`isFoa0z7k`, `UDdpyzz7z`) separately from the five operator UIDs. A healthy
bootstrap in full mode can serve either Native or Adaptive. Repeat the comparison
after a controlled restart. Preserve dashboards managed outside provisioning.

Follow each signal to its owner when a check fails.

- Run report writers persist run evidence. Ops HTTP reads that report root.
  Infinity serves the selected run to Grafana. Compare the latest run ID and
  report source identity, allowing for pagination in the catalog.
- The BioETL process exposes live counters. Pushgateway holds terminal evidence.
  Prometheus scrapes both, evaluates recording rules for Grafana and sends
  firing alerts to Alertmanager. Check receiver delivery separately.
- Grafana, Renderer and Prometheus also expose their own scrape endpoints.
  Container health, scrape success and a complete panel result are separate checks.

To qualify a release after a restart, wait for two uninterrupted hours plus
two minutes for the boundary samples. Run the usual eight checks twice and
retain both reports. Then check the full window from the same release.

```bash
python -m scripts.ops.observability.validate_live_observability --dashboard-profile adaptive --stability-2h
```

This adds an independent ninth result. The window ends 45 seconds before
collection. The check reads raw samples for every configured job and group,
including a baseline sample before the window. Missing samples, counter
resets, configuration reloads and process restarts invalidate the window.
Compare actual and expected iterations, increases in failures, missed
iterations, notification errors and drops. Inspect the maximum duration
and nearest-rank p95 across distinct evaluation timestamps. Investigate
p95 at or above 30% of the interval. A duration reaching the interval fails
the check. The current topology has one target per job and one Alertmanager.
Multiple or missing series require a topology review.

A quiet notifier cannot confirm delivery. Compare firing alert labels with
Alertmanager separately, and record whether the window included peak load.
When a startup probe returns HTTP 503, wait within the existing startup
deadline for both `/-/ready` and `/api/v1/rules` to return HTTP 200 before
checking rules and historical samples. A persistent error requires the
rehearsed recovery procedure.

Run these commands from the release checkout. Check Native and Adaptive
separately. Both Scenes pairs are versioned. To audit the checkout without
writing files, skip the generation command and run both checks directly.
For regeneration, the first Scenes command writes the reporting copy under
`reports/observability/`. Inspect that diff. The next two commands check
that copy and the plugin reference respectively, in the order used by
`dashboard-adaptive-profile.yml`.

```bash
python -m scripts.ops.observability.grafana.render_nav_bus --check
python -m scripts.ops.observability.grafana.render_nav_bus --adaptive-profile --check
python -m scripts.engineering.qa report-dashboard-scenes-parity
python -m scripts.engineering.qa report-dashboard-scenes-parity --check
python -m scripts.engineering.qa report-dashboard-scenes-parity --check --json-out grafana/plugins/bioetl-scenes-app/docs/scenes-parity-ledger.json --md-out grafana/plugins/bioetl-scenes-app/docs/scenes-parity-ledger.md
```

For a release, run the same four static checks below from the same commit.
The last command requires the repository-compatible promtool on PATH.
The Docker runner uses the pinned image in CI. Both modes check the core
alert and recording fixtures first, then check all top-level rule files
and run every test vector. Review the printed paths and the exit status.

```bash
python -m scripts.engineering.qa report-dashboard-inventory --check --json --all-profiles
python -m scripts.engineering.qa check-dashboard-performance-budgets --strict --compare-profiles
python -m pytest tests/unit/scripts/qa/test_check_prometheus_rules.py tests/unit/scripts/qa/test_observability_regression.py tests/unit/scripts/test_adaptive_dashboard_profile.py tests/unit/scripts/qa/test_report_dashboard_scenes_parity.py tests/unit/scripts/qa/test_check_dashboard_performance_budgets.py
python -m scripts.engineering.qa check-prometheus-rules --runner local --all-vectors
```

The integration lane loads `-p tests.integration._observability_regression`
in the existing serial integration process. The plugin collects the union
of `test_*dashboard*.py`, `test_grafana*.py`, `test_prometheus_*.py` and
`test_incident_panel_130_*.py` under `tests/integration`. It checks node IDs
before deselection against actual results. A missing file from the run,
deselected test, duplicate node or mandatory skip fails the lane. Compare
the terminal summary with that commit's JUnit artifact. Load this plugin
only for the entire union or integration suite. Keep Selector Shell
`npm run typecheck`, `npm run test:ci` and distribution provenance in the
adaptive profile job.

Report two conditional cases separately. The UX change note can be
inapplicable when Native JSON did not change. The live panel-fill test is
opt-in. Run it separately against the approved Grafana with
`BIOETL_GRAFANA_PANEL_FILL=true` and `GRAFANA_BASE_URL` set explicitly.
A skipped runtime test or missing browser manifest leaves that evidence
outstanding. Record the release SHA, loaded profiles, capture identifiers,
and the result of each step independently.

Check the path in any missing or stale ledger error. Regenerate the reporting
copy independently. Investigate the dashboard and route diff before
regenerating a committed reference. These checks work with Scenes disabled.

### Grafana remains in the Prometheus-only fallback after startup

Healthy containers alone do not establish dashboard readiness. Inspect
`/var/lib/grafana/bioetl-bootstrap-status.json` inside `bioetl-grafana`.
The full profile requires `ops_http=ready`, `reason=identity_matched`,
`source_id_matched=1`, `catalog_prepared=1` and `dashboard_profile=full` when
the backend advertises catalog preparation. Five dashboard UIDs can
still be static notices saying `Full dashboard profile unavailable`.

After a soft startup timeout, Grafana checks readiness in the background for
up to 45 minutes. HTTP probes time out after three seconds. Checks run five
seconds apart in the first minute and whenever both probes pass, otherwise
30 seconds apart. Matching source identity, a prepared catalog (when advertised)
and ten seconds of continuous
Grafana health trigger one restart. A foreign identity blocks recovery.
An unavailable backend keeps the fallback and an explicit recovery state.
Strict audit and render modes still fail closed.

For a cold data root, collect `catalog_preparation_state` and
`catalog_preparation_seconds` from `/ops/control-plane/ready` separately from
the Grafana startup measurement. A valid response can report a pending catalog
while the control plane is reachable. The catalog preparation budget is 600 s;
strict-profile acceptance can set the existing ready polling attempts and sleep
interval to cover this startup phase. Start live panel acceptance only after
the full profile and catalog gate are ready. Record both cold and repeated
filter-options latency against the unchanged 20-second endpoint deadline.

The ten-second interval starts at the first healthy observation and resets
when health or matching identity is lost. Runtime full-profile waiting also
requires a live `/api/health` response with `database=ok`; a saved status file
alone cannot confirm successful cutover.

The runtime manager credits at most one Grafana restart above its initial
baseline, and only for a full recovery receipt bound to the current source,
process start time and boot ID. Unrelated or repeated restarts, OOM and image
drift still fail readiness. Monitoring remains optional for a healthy main:
deferred or failed cutover is recorded without changing main's successful exit
status. An explicitly requested monitoring start still requires full recovery.

The recovery directory is `/var/lib/grafana/bioetl-late-cutover`. Its
`<expected-source-id>.lease` describes activity for one process incarnation;
`<expected-source-id>.claim` is a persistent restart claim shared with the
runtime manager. The `owner` file inside that directory is the exclusive
ownership marker. The claim is cleared only after full bootstrap, local
Grafana health and matching identity are confirmed. A failed recovery retains
the claim to prevent restart loops. Inspect the bootstrap reason, main
readiness, source identity and container logs before an operator explicitly
removes that claim directory. Do not remove volumes or reset claims as
part of routine startup.

Validate the exact deployed dashboard profile explicitly. Native deployments
use `--dashboard-profile native`; the adaptive deployment uses:

```powershell
.\.venv-win\Scripts\python.exe -m scripts.ops.observability.validate_live_observability --prometheus-url http://127.0.0.1:9090 --grafana-url http://127.0.0.1:3000 --dashboard-profile adaptive
.\.venv-win\Scripts\python.exe scripts/ops/runtime/docker/verify_report_bind.py --pipeline chembl_assay --require-ops
```

The live validator requires all configured scrape jobs, current `bioetl_*`
samples, nonempty healthy BioETL rules, the six sentinel recording expressions,
working Ops HTTP datasource access and full dashboard model parity. Its
sentinel expression check does not compare every rule expression. Preserve
warnings about stale data or missing observations until their underlying
evidence is recovered; a full dashboard profile does not resolve those alerts.

### Distinguish stale backlog from current work

Check the stage observation time for the same producer, pipeline, run type and
stage. Pushgateway may expose a terminal value long after the producer exits.
A recent scrape alone cannot establish when the producer measured the backlog.

- `BioETLStageLagHigh` requires a 15-minute maximum of at least 300 seconds
  and a matching snapshot less than 15 minutes old. `BioETLIngestionThroughputDegraded`
  also requires a positive ingestion backlog from the same producer. Both
  conditions reject missing, zero, expired and future observation timestamps
  before aggregating across instances. Missing observations do not prove recovery.
- `BioETLStageBacklogActive` requires a positive 15-minute maximum and a
  valid stage observation less than 15 minutes old.
- `BioETLStageBacklogObservationStale` flags positive backlog with a missing,
  zero, future or expired observation timestamp. Both alerts require five
  minutes of continuous evaluation. Compare the observation with the
  matching run report before acting. A newer backfill cannot establish the
  outcome of an incremental run. Preserve the Pushgateway group for diagnosis.

### Check filtered Run Explorer performance

Panel 3010 filters the full ranked catalog before selecting up to 20 rows.
A successful background refresh replaces the per-server index and its cache
of up to 128 row assessments. Filtered requests check the report root and
source identity. They use up to four readers and recheck report file metadata
before reusing a row. Each completed index expires after one minute, matching
the dashboard refresh interval. New launches can take until the next scan to
appear. A failed refresh, a missing match or a larger page falls back to live
reads. Exact
`lookup_run_id` and concrete selections always use live reads.

Measure the first filtered request and a repeat separately. Compare row IDs
and ordering against the live catalog. Verify a known run outside the first
unfiltered page, then use its exact ID to confirm current evidence.

### Publish isolated campaign runs to Run Explorer

Launch each operator campaign attempt through
`python -m scripts.ops run-report-campaign run`. The launcher supports
`pipeline` and `workflow`, and defaults to `publish`. An explicit
`--mode publish` selects the same behavior.

Prepare a data directory with the required inputs beneath the active
`BIOETL_DASHBOARD_DATA_ROOT` mount (default `data`). Related pipelines can
share that directory. Give each attempt a fresh output directory outside the
data directory and the dashboard report tree. Arguments after `--` go to
the selected BioETL command, with the owner, backend and output paths
controlled by the launcher.

```powershell
.\.venv-win\Scripts\python.exe -m scripts.ops run-report-campaign run workflow chembl_assay --data-root data/campaigns/assay-01 --output reports/local/assay-01 -- --limit 1000
```

The launcher requires `filelock` in publish mode. Before ETL it checks the
report-root identity and runs the Run Explorer query through the existing
Grafana and Ops HTTP services. A failed preflight stops the attempt before
ETL. Resolve the preflight error before trying again.

After ETL the launcher publishes committed success or failure reports, status revisions
and evidence locators into `run-reports` under the dashboard reports mount.
Keep the attempt's data available to Ops HTTP. Publication preserves the
source reports and the attempt's archive. A failed ETL run returns its original
exit code even when publication succeeds. If a required report is missing, the
publication receipt records the failure.

To keep an approved attempt local, explicitly select `--mode isolated` and
enter `y` or `yes` at the interactive terminal prompt. An unconfirmed
attempt, including piped or noninteractive input, stops before ETL and
before creating the attempt output. The child command's `--yes` option
after `--` applies only to ETL prompts. Confirmed isolated attempts keep
their reports in the attempt output and record `publication_status=not_requested`.

Read `publication.json` in the attempt output for execution status, publication
status and missing run IDs. `verified` requires the exact workflow IDs in Ops HTTP
and the exact pipeline IDs in Ops HTTP and Run Explorer. An unverified publication
returns a nonzero exit code even when BioETL succeeded. Use exact Run ID
lookup to verify older runs that have left the recent list. A successful ETL
run can still have `REPORT MISSING`. Check the exact report identity in Ops HTTP
and the exact `run_id` with `AVAILABLE` in the Run Explorer panel 3010.

Composite publication copies the replay files listed in the committed report.
It verifies each SHA-256 before exposing the replay directory. A retry can add
a missing directory to an identical published report. Conflicting files stop
publication. Keep the complete original report directory available for retries.

When a Composite replay report lists more than 256 artifacts, Run Explorer's
recent list and exact lookup show `INCOMPLETE` for saved evidence and current
replay readiness. They still validate the report identity and saved assessment.
The selected-run detail endpoint retains full file verification and can time
out on large inventories. An `AVAILABLE` report confirms visibility only.

To retry publication after a completed ETL attempt, use the
original output directory. The original `publication.json` must record
`mode=publish` and an execution status of `success` or `failed`. The publish
command returns the outcome of publication. Use the same dashboard source,
data alias and report root:

```powershell
.\.venv-win\Scripts\python.exe -m scripts.ops run-report-campaign publish --output reports/local/assay-01
```

The retry uses the saved reports. From a linked Git checkout, pass the absolute
attempt path under its primary checkout and supply the same dashboard credentials
in the process environment. The retry verifies the saved report root, data alias
and runtime source identity before publishing. Preserve isolated or older campaign outputs
outside the retry route for separate verification. When originals are missing,
retain the observed report and execution status for each run.
Identical reports can be published again safely.
An existing report with different bytes is a conflict and must be investigated
before retrying. Existing locator conflicts are checked before reports are
installed. Each run is published separately, so an I/O error or a concurrent
write can leave earlier runs visible. Retry with the same attempt directory
after resolving the error. Use `--ops-url`, `--grafana-url` and `--timeout` for an alternate
local deployment or a slower catalogue. Authenticated Grafana HTTP requests
are limited to loopback addresses. Use HTTPS for Docker service aliases or
other allowed hostnames. Publishing uses the filelock package from the
documented dev or tests extras.

### Distinguish a monitoring incident from a stale stage snapshot

Before recovery, capture the evaluation time and compare each running container's
Compose project, configuration files, image digest and bind sources with the
intended checkout. Compare the Grafana API models with that same revision and
profile. A matching dashboard model does not prove that a recreation will load
the same files. Preserve the report and data mounts, Grafana database and all
named volumes. Keep the instance-only archive `rpfmFFz7z` out of provisioning.

1. Inspect `min_over_time(up[10m])` and `max_over_time(scrape_duration_seconds[10m])`
   per target, including Prometheus itself. Compare rule-group duration with the
   group interval and check CPU, memory and I/O pressure during the same window.
   Simultaneous losses across targets warrant checking Docker Desktop and the
   host before changing recording rules or concurrency limits.
2. Compare `time() - bioetl_stage_snapshot_observed_timestamp_seconds` against
   the 900 s observation window. Match the original series before aggregating by
   pipeline, run type and stage. A retained high lag or positive backlog can
   survive the process. A missing, future or old observation leaves current
   throughput unknown. Never reset the gateway or invent a zero to silence it.
3. Check `/api/v1/alertmanagers` and compare the firing label sets with the
   Alertmanager API at `/api/v2/alerts`. Discover the published host port from
   the running container. Track increases in notification errors and drops.
   The bundled default receiver has no outbound integration. Acceptance by
   Alertmanager alone cannot confirm delivery to a person.
4. After recovery, sample all targets for at least ten minutes. Record timeouts
   as failed observations. Require healthy targets and zero increases in
   evaluation failures, missed iterations, notification errors and drops over
   a fresh ten-minute window. Check the dashboard queries separately.

### CURRENT telemetry missing after a monitoring restart

`1. Trust` answers whether the selected Run ID can be exactly replayed from saved inputs. CURRENT Monitor Readiness, Replay, Ledger, Telemetry and coverage live on Pipeline Diagnostics. They do not change exact-replay readiness. Selected-run Trust can remain OK while those cards report INCOMPLETE, UNKNOWN or CRIT.

Check Pushgateway `/api/v1/metrics` and Prometheus `push_time_seconds` first. An
empty gateway has no retained CLI snapshots. Required coverage includes manifest
writes, ledger appends, both replay-risk types and both integrity-ratio types.
Scrape `up=1` alone does not establish coverage. Missing coverage deliberately
suppresses zero-valued Replay and Ledger cards.

The optional monitoring stack persists snapshots in `pushgateway-data` at
`/pushgateway/metrics.db`, with a 30-second persistence interval. Preserve this
volume during recreation; do not use `down -v` for routine recovery. Abrupt failure
can lose writes since the last flush. Restarting must retain the original
`push_time_seconds`, not make an old observation look newly published.

Enabling persistence cannot recover snapshots already lost. Wait for a genuine
pipeline publication or restore a verified gateway backup. Do not seed zero
counters in a fresh process to claim historical success or replay a pipeline
solely to change dashboard colours. Keep missing evidence visible until recovered.

### Route a missing signal to its source

At the same UTC instant, record the workflow, pipeline, run type, query range
and selected run separately. Use Incident Workspace for the fleet signals below.
The on-call operator checks the source first and escalates to its owner.
The alert names, severity, sustained duration and runbooks for the 17 objectives
are in `configs/quality/observability_slo_alert_contract.yaml`.

| Question | Evidence and operator action |
| --- | --- |
| Did a publication reach the gateway? | Check `push_time_seconds` for the exact grouping key against the query time. Panel 9701 shows the workflow clock. Check `bioetl_workflow_pipeline_expected` and `bioetl_workflow_current_status` separately. A planned workflow without a status remains UNKNOWN. |
| Did a pipeline report progress? | Compare `bioetl_stage_snapshot_observed_timestamp_seconds` in 22012 with the publication clock. Inspect 237, 238 and 240 for lag, backlog and throughput. A retained sample may describe a stopped run. Confirm the last terminal run in Run Explorer. |
| Are business data recent? | Check 7 and `bioetl_data_freshness_seconds` per pipeline and entity. This clock measures successful processing start. Confirm the source watermark separately when deciding whether input data are current. |
| Is the execution healthy? | Check 205 and 220, then 256. Compare runtime errors with the terminal error ratio for the same scope. Check 241 and Data Quality 9473 for losses on a selected run. Verify quarantine and validation outcomes before replay. |
| Can the run be recovered? | Check 132, 133 and 136 for manifest, ledger and read failures. Follow 892 and 130 to Replay Readiness for checkpoint, integrity and replay evidence. A partial counter history cannot confirm safety. |
| Is a provider limiting throughput? | Compare 6 and 259 with rate limiter wait, available tokens, `bioetl_data_source_retries_total` and `bioetl_data_source_retry_exhausted_total` per provider and operation. Confirm backoff duration in the run log before changing limits. |
| Is capacity constraining collection? | Compare 21 and 8810 with container memory and CPU, volume free space, growth of the Prometheus head, rule durations and the notification queue. Check the host separately for Docker incidents and storage exhaustion. |
| Is the measurement trustworthy? | Compare 907 and 9491 with scrape health, source coverage, the DQ enabled flag and the current status for each enabled pipeline. A live endpoint alone cannot establish DQ completeness. Verify Prometheus readiness from outside the process. A stopped server cannot evaluate its own self-scrape alert. |

After a run, require a positive publication timestamp no later than the
evaluation time. The exception series `bioetl_scope_publication_status` and
`bioetl_workflow_publication_scope_status` contain value 3 only for invalid
evidence on observed scopes. Their absence alone cannot establish success.
If a run counter is present only on the process endpoint, check for rehydrated
zero counters and a missing gateway group. Compare source evidence against
the last real run. Age alone never expires a one-off publication. For missing
or future timestamps check the publishing process and clock synchronization.
Keep workflow evidence, stage observation and data freshness checks separate.

### Validation Scope

This checklist validates that operators can:

- scrape or inspect current metrics
- navigate the shipped dashboards and alert-backed signal panels
- correlate logs to the active run
- route from alerts to run-manifest diagnostics and the correct runbook
- confirm production runtime bootstrap did not fall back to NoOp logger,
  metrics, tracing, or audit without an explicit override
- confirm the required control-plane persistence profile is satisfied before the
  runtime is treated as production-ready

For observability design rules, metric naming policy, and adapter implementation
requirements, use:

- [Observability Specification](../../04-reference/contracts/observability.md)
- [Observability Layers](../../02-architecture/observability-layers.md)
- [Monitoring Guide](../01-monitoring-guide.md)
- [SLI/SLO Baseline](../sli-slo-baseline.md)
- [RULES.md](../../00-project/RULES.md)
- [ADR-017](../../02-architecture/decisions/ADR-017-observability-architecture.md)

Compatibility note for operators:

- canonical diagnostics/bootstrap discovery is
  `bioetl.composition.observability_runtime`
- runtime logs emit canonical `timestamp`; downstream tooling may still accept
  `ts`, but `ts` is not the canonical emitted field name
- runtime bootstrap emits `observability_initialized` with
  `logger_type`, `metrics_type`, `tracer_type`, `audit_type`,
  `required_persistence_profile`, and `preflight_status=passed` when production
  observability preflight succeeds

Unified diagnostics discovery now starts here:

```bash
bioetl diagnostics guide
```

Use that command first when the symptom family is unclear, then branch into the
specific operator-facing subcommand:

- `bioetl diagnostics health`
- `bioetl diagnostics run --run-id <run-id>`
- `bioetl diagnostics checkpoint --pipeline <pipeline>`
- `bioetl diagnostics manifest <run-id|manifest-id>`
- `bioetl diagnostics quarantine --pipeline <pipeline>`
- `python -m scripts.engineering.qa report-observability-metric-inventory --json`

### 1. Metrics Endpoint / Scrape Surface

- Confirm the local metrics endpoint responds and exports `bioetl_` metrics.
- Confirm the active run publishes the expected pipeline/runtime series.
- For non-ChEMBL publication drift symptoms, confirm the scrape surface includes
  `bioetl_publication_raw_vocab_unknown_total`.
- If `bioetl_publication_raw_vocab_unknown_total` is non-zero, triage only by
  bounded labels (`pipeline`, `provider`, `field`, `handling`) and then compare
  the affected provider/field against `configs/vocab/publication_controlled.yaml`.
- For postrun incidents, confirm the scrape surface includes:
  - `bioetl_postrun_phase_events_total`
  - `bioetl_postrun_phase_duration_seconds`
- For checkpoint/resume incidents, confirm the scrape surface includes:
  - `bioetl_checkpoint_load_events_total`
  - `bioetl_checkpoint_operator_operations_total`
  - `bioetl_checkpoint_operator_duration_seconds`
  - `bioetl_checkpoint_save_events_total`
  - `bioetl_checkpoint_save_duration_seconds`

```bash
curl http://localhost:8000/metrics | grep bioetl_
# Non-stub health scrape contract (#6731/#6738): must include liveness series.
curl -sS http://localhost:8000/metrics | grep -E 'bioetl_health_server_scrape_up'
# OBS-FILL: trust-anchor samples (not HELP/TYPE only) after health-server rehydrate.
curl -sS http://localhost:8000/metrics | grep -E '^bioetl_pipeline_runs_total\{'
# Exact-run vs current scrape reconciliation (diagnostic; does not fail ready).
curl -sS http://127.0.0.1:8000/health/ready | python -c "import json,sys; print(json.load(sys.stdin)['checks']['current_metrics'])"
# After rebuild/redeploy of the bioetl container, Prom should scrape:
#   bioetl_health_server_scrape_up{job="bioetl"} == 1
# Comment-only body "# BioETL health server scrape endpoint" means a stale process.
```

### 2. Log Correlation Contract

- Confirm structured logs preserve the minimum correlation fields:
  - `run_id`
  - `pipeline`
  - `pipeline_name`
  - `manifest_id` where a manifest has already been created
- Confirm the current incident or validation session can be traced from logs back
  to the active run.
- Detached `bioetl health server` startup stdout/stderr is `logs/ops/bioetl-ops-http-backend-{port}.log` under the repository root, or `<data_root>/ops/` when a data root is passed into the process helper. These files are gitignored (`logs/`).

```bash
cat reports/logs/bioetl.log | jq 'select(.run_id and .pipeline and .pipeline_name)'
```

### 3. Dashboard / Alert Surface

Service ownership for this section is `@bioetl-observability`.

- HTTP identity panels (datasource **BioETL Ops HTTP**): verify main health
  server `up{job="bioetl"}` and `GET http://127.0.0.1:8000/health/live` (Docker
  scrape target `bioetl:8000`). Until healthy, classify HTTP-backed identity and
  processed-record panels as backend unavailable rather than valid-empty.
  BioETL Ops HTTP scrape/alert was removed 2026-07-23.
- In soft bootstrap, all seven stable dashboard UIDs intentionally resolve to a
  static `Full dashboard profile unavailable` notice profile. Confirm
  `/var/lib/grafana/bioetl-bootstrap-status.json` contains
  `dashboard_profile=prometheus_only`; do not treat the notice as a retention,
  replay, identity, or run verdict. Restore the full panels through
  `runtime_manager start|recover --stack monitoring` and require
  `ops_http=ready`, `reason=identity_matched`, `dashboard_profile=full`.
- `BioETLGrafanaRendererUnavailable`: verify
  `up{job="grafana-image-renderer"}`, Grafana `rendererAvailable`, and one
  server-side render probe. Until it clears, mark screenshot evidence as render
  blocked; do not reinterpret interactive Grafana/Prometheus as unavailable.
- `5. Incident Workspace` exposes the owner/runbook route and Prometheus
  `ALERTS` output without duplicating rule thresholds. Historical
  `6. Alerts & SLO` is retired; slot 6 is `6. Run Explorer`.

- Check that the shipped Grafana dashboards load and that the expected filters are
  available for the active pipeline or provider.
- Run the canonical inventory helper before escalating a missing dashboard panel
  as a runtime outage:

```bash
python -m scripts.engineering.qa report-observability-metric-inventory --json
```

- Confirm the inventory output still classifies expected families as
  `direct_live_metrics` or `helper_backed_live_metrics`, not
  `registry_only_metrics` / `dead_metrics`.
- For publication vocabulary drift, confirm
  `bioetl_publication_raw_vocab_unknown_total` remains in the live metric
  inventory and that the provider/field labels map to a reviewed registry entry
  in `configs/vocab/publication_controlled.yaml`.
- Compare the inventory output with
  `grafana/prometheus-rules/bioetl_observability.yml` and the shipped dashboard
  JSON to verify that dashboard vocabulary still matches runtime and rule
  vocabulary.
- Confirm the alert-condition panels in `2. Runtime` reflect the same symptom
  family the operator is investigating.
- For checkpoint or graceful-shutdown symptoms, confirm the checkpoint save
  counter/histogram series reflect the investigated operation and status before
  moving to trace-level debugging.
- Spotlight the new `bioetl-control-plane-v1` aggregated view and confirm
  `BioETLControlPlaneReadFailureRate` is either firing or cleared, depending on
  whether control-plane reads have exceeded the 5% failure ratio limit in the
  last 30 minutes.
- For postrun symptoms, validate bounded `phase`/`status` series for
  `dq_evaluation`, `dq_reports`, `compaction`, `vacuum`, and `final_metadata`
  before switching to trace-first debugging.
- If dashboard data is missing, stop and verify metrics publication before
  troubleshooting alerts.
- Checkpoint incidents: use Control Plane / Runtime boards, ledger/manifest CLI
  (`bioetl diagnostics manifest|dossier`), and local structured logs. Do **not**
  require Grafana Tempo span checks — Tempo is not part of the shipping
  monitoring surface (removed 2026-07-23).

### 4. Alert-to-Diagnostics Route

```bash
bioetl diagnostics guide
bioetl diagnostics manifest <run-id|manifest-id> --format json
bioetl diagnostics dossier --run-id <run-id> --format json
bioetl diagnostics dossier --manifest-id <manifest-id> --format json
```

- Confirm the returned diagnostics payload is sufficient for incident routing:

- `diagnostics.latest_status`

- `diagnostics.latest_event_type`

- `diagnostics.event_family_counts`

- `diagnostics.alert_signals`

- `diagnostics.next_steps`

- If `diagnostics.alert_signals.artifact_linkage_gap=true`, escalation must include artifact/linkage remediation before retry.
- If `diagnostics.artifact_publication_closure` is not `closed`, treat the run
  as not replay-ready; `disabled`, `partial`, and `failed` mean produced
  artifact publication evidence is not complete.
- For critical pipelines requiring `forensic_grade` evidence, confirm the
  dossier reports `status.operational_success=true`. A terminal runtime
  `success` is not sufficient when `status.operational_success_criteria`
  reports missing or degraded dossier evidence.

### 5. Drilldown and Recovery Readiness

- Confirm the operator can move from the current alert or dashboard panel into
  the matching detailed runbook:
  - runtime / fatal pipeline failure -> `pipeline-failure-critical.md`
  - DQ threshold or quarantine symptoms -> `pipeline-failure-dq.md`
  - checkpoint / resume / ledger symptoms -> `run-manifest-inspection.md` or `checkpoint-debugging.md`
- Confirm the current time window, run identifiers, and evidence snippets are
  recorded before retry or resume is attempted.

### 6. Smoke Validation Commands

Use these checks after observability changes or when dashboards seem stale:

```bash
uv run python -m pytest -q tests/integration/test_prometheus_rules_config.py
uv run python -m scripts.docs check-links --links --specs --configs
```

### 6a. Lifecycle Regression Expectations

When observability changes touch pipeline milestones or control-plane flows, tests
must assert emitted signals semantically rather than only verifying wiring or
adapter parity.

- Prefer bounded label assertions for milestone metrics such as checkpoint
  operator `operation/status`, lifecycle `dry_run`, and canonical pipeline
  `phase/status`.
- Cover at least one representative integration surface with the real
  `PipelineObserver` so canonical lifecycle events and phase histograms are
  exercised through `PipelineRunner`, not only through unit seams.
- Keep assertions low-cardinality: use canonical event names and bounded labels,
  not free-form message text.

Targeted regression commands for lifecycle/control-plane observability changes:

```bash
uv run pytest -q tests/unit/application/services/test_checkpoint_service.py
uv run pytest -q tests/unit/application/composite/checkpoint/test_checkpoint_service.py
uv run pytest -q tests/unit/infrastructure/control_plane/test_file_artifact_lifecycle_store.py
uv run pytest -q tests/integration/test_runner_lifecycle.py
```

### 6b. 15-pipeline closure campaign

Use the QA entry point to inventory the exact ChEMBL config/registry universe
before an execution run:

```bash
python -m scripts.engineering.qa run-observability-closure-campaign \
  --audit-root /absolute/fresh/audit-root \
  --tracing-mode both
```

Execution is fail-closed. It requires existing canonical data and log roots,
a fresh audit root, both explicit tracing modes, and one typed JSON evidence
artifact for every external acceptance category:

```bash
python -m scripts.engineering.qa run-observability-closure-campaign \
  --audit-root /absolute/fresh/audit-root \
  --canonical-data-root /absolute/canonical/data \
  --canonical-log-root /absolute/canonical/logs \
  --tracing-mode both \
  --execute \
  --evidence tracing_parity=/absolute/fresh/audit-root/evidence/tracing_parity.json \
  --evidence metric_reconciliation=/absolute/fresh/audit-root/evidence/metric_reconciliation.json \
  --evidence workflow_correlation=/absolute/fresh/audit-root/evidence/workflow_correlation.json \
  --evidence metric_surface=/absolute/fresh/audit-root/evidence/metric_surface.json \
  --evidence dashboard_variables=/absolute/fresh/audit-root/evidence/dashboard_variables.json \
  --evidence zero_evidence=/absolute/fresh/audit-root/evidence/zero_evidence.json \
  --evidence scrape_targets=/absolute/fresh/audit-root/evidence/scrape_targets.json \
  --evidence render_stability=/absolute/fresh/audit-root/evidence/render_stability.json \
  --evidence promtool=/absolute/fresh/audit-root/evidence/promtool.json \
  --evidence online_run=/absolute/fresh/audit-root/evidence/online_run.json
```

Each evidence file is unique, resides below `AUDIT_ROOT/evidence`, and carries
`schema_version: 1`, its matching `evidence_type`, `status: pass`, the exact
campaign `source_revision`, a timezone-aware `generated_at`, and the
category-specific numeric `summary`. The runner hashes each artifact into the
final report. It returns non-zero for missing/malformed/stale evidence, a
timeout or failed/ambiguous pipeline attempt, tracing-mode gaps, registry/config
drift, reused audit state, or any canonical-root mutation. The specialized
Prometheus, dashboard render, workflow and online-run checks remain the
producers of those typed artifacts; this command is their final aggregation
and immutable-root gate.

### 6c. Provider CURRENT and ChEMBL latency

Run `bioetl health check --provider chembl --json` from the writable producer
checkout. The read-only Ops container rehydrates persisted observations; it does
not perform a new provider request on each scrape. Record the complete result and
UTC time for each attempt, including failures. A bounded diagnostic series can
use three attempts with a 30-second gap after each completed attempt. This is not
a persistent monitoring schedule or an ETL backfill.

Compare the persisted `provider_health` observation with these live series:

- `bioetl_provider_health_observed_timestamp_seconds{provider="chembl"}`
- `bioetl_provider_health_status_fresh{provider="chembl"}`
- `bioetl_provider_current_status{provider="chembl"}`
- `bioetl_provider_current_status_info{provider="chembl"}`

The first timestamp must identify the measured observation, not the scrape time.
The fresh health scale is unhealthy=0, degraded=1, healthy=2; CURRENT uses
OK=0, WARN=1, CRIT=2, UNKNOWN=3. Do not compare the numeric scales directly.
Confirm that **Monitor Selected Provider** and **Inspect Status Reason** agree
with the latest observation. Missing, future or older-than-900-second evidence
cannot confirm OK. An old raw healthy value is insufficient. A later degraded
observation must supersede an earlier healthy one.

For slow probes, separate the CLI process duration from its reported
`latency_ms`: startup and persistence are outside the timed provider check.
An additional curl request can measure cumulative DNS, connection, TLS,
first-byte and total times. Subtract adjacent cumulative values to estimate
phase durations. It is a separate request/client, not a trace of the CLI probe.
Keep certificate verification enabled and retain curl failures as evidence.
On Windows, `SEC_E_NO_CREDENTIALS` from Schannel before HTTP is a local client
failure; it does not establish a ChEMBL outage. Check the execution account before
repeating the diagnostic from the normal operator environment.

A slow first byte alone cannot distinguish server processing from the network
path. State that uncertainty until same-client traces or independent network
measurements isolate the cause. Do not increase the existing five-second ChEMBL
probe deadline or the 900-second freshness window to obtain OK. New OK evidence
requires a completed real healthy probe, persistence, rehydration and rule
evaluation; neither a successful scrape nor cached Bronze replay is sufficient.

### 6d. Forensic panel capacity and error rows

The main-container archive reader defaults to
`/app/reports/local/gf14-archive/verified` (inside the reports bind). Override
with process `BIOETL_ARCHIVE_ROOT`; do not pass an empty string or change `.env`.
Successful pipeline runs write a pack there unless `--no-control-plane-archive`.
A missing pack still yields Archive UNKNOWN. Setting the variable alone does
not establish Archive OK.

Archive verification checks the source, archived and restored bytes on each
request, with at most sixteen filesystem readers per archive operation. A
contract-evidence sidecar is included in the archive and checked against its
manifest identity; it cannot replace the full manifest. Keep missing, corrupt or
mismatched evidence visible. Test the actual file count and mounted filesystem
against the twelve-second endpoint budget before accepting a deployment.

Overview CURRENT detail tables for Runtime, Data Quality, Control Plane, Data
Validation, and Workflow use the same evidence-qualified domain verdict as the
six-domain summary, with the selected Pipeline and Run Type. Run ID selects
persisted evidence separately. An unqualified L1 lifecycle zero cannot override
missing coverage in these CURRENT tables. Historical lifecycle tracks and the
explicitly global Provider table retain their distinct scopes.

Expensive forensic endpoints admit at most four simultaneous operations. Opening
several detail groups or refreshing multiple dashboards can exhaust that capacity.
`capacity_exhausted` is an unavailable response; retry the affected panel after
the active requests finish. `deadline_exceeded` means the operation exceeded its
existing twelve-second execution budget. Record both the HTTP status and the
payload contract when diagnosing either result.

For control-plane and Selected Run timeout responses, record `request_id` and
match it to `forensic_deadline_exceeded` or `forensic_capacity_exhausted` in the
service log. `queue_seconds` measures admission; `operation_seconds` measures
execution. `forensic_stage` identifies manifest resolution, ledger reads,
lineage reads, retention planning and archive verification. Stages lasting at
least one second are logged at WARNING; shorter stages at INFO. A later
`forensic_deferred_completion` with the same ID means the underlying work has
finally released its slot, not that the earlier failed response became valid.
An archive verification timeout does not prove archive corruption. Preserve the
original error and the subsequent verification result as separate observations.

Grafana can request `error_as_row=1`, which returns HTTP 200 with a
`forensic_endpoint_error_v1` error envelope and an ERROR table row. HTTP 200 and a
nonempty rows array do not establish successful evidence retrieval. The live
panel auditor reports this envelope as `endpoint_execution_error` and blocks
acceptance for required and optional panels alike. This is distinct from valid
empty evidence and from an invalid query. Keep admission and timeout limits
unchanged; confirm the error reason before retrying individual panels.

Review Selected-Run Trust also requests `error_as_row=1`. For a deadline or
capacity failure, its `trust` object displays `QUERY ERROR` and the stable reason
code. The processing outcome is unknown and the manifest timestamp stays empty:
the error response is not run evidence. A selected run does not need to be
changed to resolve this error. Retention can succeed independently while the
aggregate Trust request times out. A transport failure without an error envelope
still requires opening Grafana's panel error details.

A successful Prometheus query can return `NaN`, `+Inf`, or `-Inf`, including
histogram quantiles without observed increments or a ratio with a zero
denominator. The live panel auditor preserves these responses as
`nonfinite_result` and requires review, even when other samples are finite or the
panel is optional. Check the underlying observations and denominator before
deciding whether the result is expected; it is not a measured zero or a confirmed
nonzero value.

Prometheus `infos` or `warnings` can qualify a finite result, for example when
`histogram_quantile` repairs non-monotonic buckets. The auditor classifies an
otherwise numeric success as `annotated_result` and requires review; the complete
annotation remains in the response evidence. Trace the buckets and their
producer before accepting the quantile. A repaired finite result is not proof
that the original histogram observations were valid.

Expression parity compares PromQL tokens from tracked YAML and the live Rules
API. Layout and comments outside strings are ignored; quoted label values retain
their spaces and hash characters. This check does not prove algebraic equivalence
and does not replace promtool syntax and rule-vector validation. A parity check
skipped because Prometheus is unreachable is not a pass.

### Verify the installed rules against the release receipt

Run the checker from the candidate checkout. Supply the receipt of the actual
deployment and the rule directory from that same revision. For example,

```bash
python -m scripts.ops.observability.check_prometheus_rules_health \
    --release-manifest-stdin --rules-dir "$INSTALLED_RULES_DIR" --json < "$RELEASE_RECEIPT"
```

This strict mode verifies file digests, group membership and cadence, ordered
rule definitions, static labels, alert durations and annotations. Both groups
and rules must have evaluated within the last two intervals. For expressions
that differ lexically, the checker asks the same local Prometheus to format the
tracked expression without evaluating it. An unreachable endpoint cannot pass
this check, even with optional monitoring enabled. A receipt identifies the
intended inputs. Verify the mounted files and deployment SHA separately.

Record the cutover and first samples in UTC. Compare the raw Bronze and
terminal counters with the recorded no-terminal condition at the group's
evaluation timestamp. Compare Replay counters with their source by full label
set, including risk_type. For Incident 130, elapsed wall time alone does not
establish coverage. Check the covered seconds in bioetl_trb_s for every
selected key over the requested interval. Report incomplete history explicitly,
including longer ranges. Never infer zero events from missing observations.
Repeat at the first complete 12-hour window, including an independent scope,
and compare the actual Grafana responses and visible states of panels 242/F,
16, 9101 and 130 before accepting the release.

The live panel auditor follows each target's instant/range flags. Legacy targets
without flags use range queries, matching the inspected shipped Grafana panels.
Range evidence includes every returned matrix sample; an empty instant response
does not establish an empty historical chart. Targets requesting both modes keep
both responses; differing empty/populated results require review. Unsupported
native histogram samples fail shape validation instead of being silently omitted.

The explicit audit range step defaults to 300 seconds and can be set with
`--prometheus-step-seconds` to match the panel's inspected Query options. This
does not reproduce Grafana's viewport-dependent resolution or time alignment.
The auditor's interval and rate-interval macro substitutions remain fixed at five
minutes; changing the range step changes evaluation spacing only. Record these
settings and inspect the rendered panel before claiming browser parity.

### 6e. Sequential capture rule and timeout triage (UX-18)

Parallel screenshot captures against one Grafana overloaded its SQLite
store: HTTP 503, `SQLITE_BUSY` and handler timeouts at 1.908 GiB of a
2 GiB container with `oom_kill` at zero. A sequential rerun passed without
a restart, so the failure was transient contention, not a leak or a dead
endpoint. Do not raise memory, timeout or budget limits to work around it.

`python -m scripts.ops rerender-grafana` serializes captures per Grafana
base URL with a machine-local lock and fails fast with exit 13 when
another capture already targets the same instance. Re-run with
`--allow-concurrent-capture` only on an isolated instance after explicit
coordination. A lock left by a dead process is taken over automatically;
a lock held by a live process is never stolen.

Reproduce the 15.12.2026 signature on an authorized stand only, never on
the working instance without approval. Start with one sequential control
pass over the eight UIDs, then compare against the incident:

- `python -m scripts.ops check-grafana-audit-preflight`
- `python -m scripts.ops rerender-grafana` with one UID at a time
- Record per UID: Grafana version, range, selection, time to first useful
  row, request durations and queue, plus every 5xx, timeout and
  incomplete render with its network response and interface state.
- A successful health check and a correct URL alone do not prove a panel
  rendered. Match container logs and counters against the panel evidence.

Missing data still needed to close the loop: the per-UID 5xx/timeout
table from the authorized stand, cold-open versus repeated measurements,
and the request that tipped the SQLite store over. Keep admission and
timeout budgets unchanged.

### 7. Operator Sign-off

- [ ] Metrics endpoint is reachable
- [ ] Logs preserve correlation fields for the active run
- [ ] Dashboard and alert-condition panels match the investigated symptom family
- [ ] `bioetl diagnostics guide` points to an unambiguous next command
- [ ] `bioetl diagnostics manifest` returns usable diagnostics
- [ ] The next runbook in the incident path is unambiguous

## Compliance

- This runbook MUST be executed within the priority and runtime profile declared in the YAML header.
- Operators SHOULD preserve evidence, commands, and follow-up actions in the Verification and Post-incident sections.

## Verification

- Confirm the triggering condition is cleared or understood with evidence.
- Verify logs, manifests, datasets, or alerts reflect the expected post-procedure state.

### Rehearse a local monitoring release

Use a clean, complete checkout with a locally built app image labelled
with its full Git revision and tagged `bioetl:obs-<first-12-hex>`. Record
the approved release receipt, the rollback image and the source identity.
Confirm there is no competing Docker operation or active ETL campaign.
Use the producer's absolute data and report paths or an approved fixture
pair and a fresh empty log directory outside both roots. Keep Compose
credentials in the managed process environment. Check free memory and
the five local ports in `scripts/ops/observability/docker-compose.monitoring.audit.yml`.

```bash
python -m scripts.ops.observability.start_read_only_audit_stack \
  --data-root "$DATA_ROOT" --reports-root "$REPORT_ROOT" \
  --producer-root "$PRODUCER_ROOT" --log-root "$AUDIT_LOGS" --app-image "$APP_IMAGE"
```

Record the printed project name. The launcher resolves the three base
files independently, replaces shared names, ports and networks, and
creates five project-local state volumes. It passes the resolved plan to
Compose in memory. The log directory is the only writable host bind.
The readiness check on port 18081 verifies the mounted data root, runtime
identity, actual and expected report identity and catalog. Opening a recent
list can succeed even if selecting the very same run returns identity_conflict.
Before switching services, compare two exact selections against the producer.
Use the same pipeline, run type and ID. Compare the evidence state and verdict.
Wait separately for Grafana on 18300 (Native) and
18301 (Adaptive), Prometheus on 18900 and Alertmanager on 18903. Use the
project label to scope every subsequent operation to this rehearsal.
Keep the shared services and their volumes untouched.

Record normalized API model hashes, browser plugin hashes, loaded rule
groups and counters before each restart. Rehearse both cold and repeated
starts. For the static profile check the five operator UIDs, zero queries
and explicit notices. A failed identity or plugin check must prevent
full provisioning. Restore the validated bundle and compare all seven
models, rules and state again. Keep the prior compatible image and the
volume backups together. Abort on any unexpected mount or state loss.
Do not rely on HTTP reload when lifecycle support is disabled. For an
approved in-place rule change, signal only the identified rehearsal
Prometheus process with SIGHUP and verify the loaded rules via its API.
On a fresh SQLite volume allow time for schema migrations. The audit
instances retry locked queries and transactions and disable background
plugin preinstallation. Verify Infinity and both local plugins separately.
If provisioning reports SQLITE_BUSY, preserve the volumes and logs, check
the project labels and start only the failed audit instances sequentially.
Recheck both APIs before claiming recovery. The startup probe covers Ops.
Measure elapsed time to first usable data and check alert receipt across
the transition. A healthy container alone does not prove delivery.

## Rollback

- Revert partial changes made during mitigation, including config overrides, restored checkpoints, or rewritten data, if they worsen the situation.
- Return to the last known good state before attempting an alternate recovery path.

### Проверка и откат Prometheus и Pushgateway

Обновляйте сервисы по одному. В декабре 2026 года целевая серия
[Prometheus 3.13 LTS](https://prometheus.io/docs/introduction/release-cycle/)
поддерживается до 31 июля 2027 года. Версия
[3.13.7](https://github.com/prometheus/prometheus/blob/v3.13.7/CHANGELOG.md)
включает исправления зависимостей и контейнерной сборки. Для
[Pushgateway 1.11.4](https://github.com/prometheus/pushgateway/releases/tag/v1.11.4)
сохраните обычный вариант образа. Сопоставьте тег и digest с Compose.

1. Убедитесь, что кампании завершились и получен допуск на окно обслуживания.
   Подготовьте образы до переключения. На общем хосте проверьте, идут ли
   другие сборки Docker. Зафиксируйте время сборок, задержки опросов и
   давление на память и ввод-вывод по данным Linux PSI. Если при сборке
   пропадают выборки или растут пропуски правил, отложите переключение,
   сохраните проблемное окно и повторите замер после восстановления.
   Учитывайте недостающие выборки отдельно от `up=0`. Для проверки пика
   сравните интервалы одинаковой длительности с сопоставимой нагрузкой.
   Сохраните конфигурацию, идентификаторы образов, имена томов и контрольные
   суммы исходных копий. Для TSDB используйте согласованную резервную копию
   после штатной остановки либо поддерживаемый снимок. Копирование активного
   WAL не даёт гарантии согласованности. При распаковке проверьте жёсткие
   ссылки и права каталога данных. Процессу Prometheus нужно право создать
   файл блокировки. Если архив не содержит запись корня тома, проверьте
   владельца и режим корня отдельно. Исправляйте только тестовую копию.
   В изолированном опыте 28.12.2026 Prometheus 3.13.1 и 3.13.7 прочитали
   отдельные копии одной TSDB. На трёх временных срезах совпали все 21
   ответа, включая метки и значения. Для проверки возврата использовали
   копию версии 3.13.1. Для Pushgateway 1.11.3 и 1.11.4 совпали все 265
   групп, включая время публикации, при обновлении, перезапуске и откате.
2. На изолированных томах проверьте каждую версию и повторный запуск.
   Для Pushgateway сравните группы, все значения и время публикации через
   `GET /api/v1/metrics`. Публикации и удаление данных для этой проверки
   не нужны. Для Prometheus сопоставьте ответы на одинаковых UTC-срезах
   с одинаковыми фильтрами. Сверьте ключи, метки и значения, включая
   старые данные и конец журнала. Проверьте конфигурацию и все векторы
   через `promtool` той же версии. Оцените потребление памяти и CPU.
3. При регрессии остановите обновлённый экземпляр. Запустите предыдущий
   образ с нетронутой копией исходного тома и прежней конфигурацией.
   Не открывайте изменённую базу старым бинарным файлом. Не удаляйте
   новые данные. Отдельно учтите изменения за время после снимка.
4. После согласованного переключения повторите сверку. Убедитесь в доступности
   всех источников и проверьте загрузку и длительность групп, пропуски,
   ошибки и очередь отправки. Отдельно подтвердите полное окно наблюдения.

## Post-incident

- Record timeline, commands executed, evidence reviewed, and follow-up owners.
- Update related alerts, dashboards, or runbooks when operator gaps or ambiguous steps are discovered.

Use the [2026-12-10 Grafana audit baseline](../../03-guides/grafana-dashboard-configuration.md#grafana-dashboard-audit-baseline-2026-12-10) for version, profile, and model comparisons.

### Verify the Incident Workspace selector catalog

Use the rendered dashboard and the response for its active profile when checking
selector availability. The stored dashboard model seeds hidden snapshots with
N/A and the badge with Catalog status pending. Read the live badge after variables
refresh.

1. Compare Ops HTTP with the authorized Grafana data-source proxy for workflow,
   pipeline, run_type, and run_id. Use the same scope, response_shape=options,
   allow_stale=1, and dashboard_snapshot=1 as the saved variable definitions.
2. If the proxy returns HTTP 200, check the Infinity query response separately.
   Verify the catalog state in the result, then open the Run ID selector and
   confirm that choosing a run updates the control and var-run_id in the URL.
3. Treat an Infinity deadline, a stale snapshot, and an empty scope as separate
   observations. For a deadline, capture the live health status and the Grafana
   query error before retrying. Wait for the visible selectors to load after the
   services recover.

On 2026-12-10, the adaptive Incident Workspace v304 returned FRESH after
transient Infinity deadlines. The verified Infinity responses contained 23
pipelines, four run types and 193 selectable run IDs plus the reset entry. A
browser selection updated the control and URL. A separate scoped check returned
the same selected run ID with saved evidence. The original audit did not capture
a live query response for its N/A state. The recheck used the existing healthy
containers and left the dashboard configuration intact.

### Verify the Incident Workspace provider hint

Open Dashboard controls and read Provider after the variables finish refreshing.
In the stored model the initial value is unknown. For a comparison, use a fresh
browser session and check the three states below.

| Pipeline | Workflow | Expected Provider |
| --- | --- | --- |
| chembl_assay | All | chembl |
| All | workflow_chembl_assay | chembl |
| All | All | unknown |

On 2026-12-10, the adaptive Incident Workspace v304 returned all three expected
values through the Prometheus query and displayed them in Dashboard controls.
A separate Prometheus check with different provider prefixes confirmed that the
pipeline prefix takes precedence. Panel 6 (Inspect Provider Alerts) returned
one series for chembl and an empty result for unknown. The provider hint
describes the current telemetry scope. Use the saved report for historical
run identity.

### Verify Incident Workspace panel-duplication pairs (R1-18б)

Compare summary/(Full) and Track/Monitor candidates in the adaptive Incident
Workspace model that matches the live v304 baseline. Read queries from
`options.currentView.queries` for SelectorShell panels and from `targets`
otherwise. Classify each pair as full duplicate, partial query intersection, or
different data under a similar title. Do not edit the live dashboard.

1. Enumerate `(Full)` titles and pair each with its summary counterpart.
2. Enumerate Track/Monitor candidates that share a domain stem or an explicit
   description cross-reference (count vs 30m severity).
3. Compare query expressions or URLs, datasource, transformations, limit or
   pagination, visualization, and panel links.
4. Record one classification per pair. Keep removal or merge proposals in a
   separate list; apply changes only through provisioning after an explicit
   decision.

On 2026-12-10 the adaptive model was checked at Git
`48e70b397aef58a784feee795f08dd2312c1a50c` against the audit baseline for live
v304. Recursive inventory: 103 panels (17 root + 86 nested). Full duplicates:
none. Partial query intersection: 2005/22005, 2010/22010, 9401/18940, and
237/9105. Track/Monitor pairs are complementary count-vs-severity or different
metrics, not duplicates. Evidence:
`reports/observability/grafana/check-14110-incident-panel-dup-20261210.jsonl`.

### Diagnose synchronized dashboard version changes

On 2026-12-10, the five adaptive dashboards alternated between two saved
models during three groups of updates at approximately 06:18–06:19,
06:24, and 06:29 UTC. Comparing the dashboard version API responses with
Git showed that the middle model in each group came from an older checkout.
The alternating models differed in `templating`. The five models recorded
at 06:29:36 UTC matched the adaptive Git models from `b87d56306c9`.

| Dashboard | Version sequence | Normalized SHA-256 prefixes |
| --- | --- | --- |
| Run Explorer | 227 → 228 → 229 | `c452cd0b8f91` → `72bd671d5fd9` → `c452cd0b8f91` |
| Control Plane | 245 → 246 → 247 | `e7335a5d628e` → `f3e147ece990` → `e7335a5d628e` |
| Run Overview | 367 → 368 → 369 | `6aa71e1b5b93` → `4da7bd29a313` → `6aa71e1b5b93` |
| Data Quality | 253 → 254 → 255 | `bb94b827cfda` → `ffad8fb1069e` → `bb94b827cfda` |
| Incident Workspace | 302 → 303 → 304 | `9ba7e48a60dd` → `0f30096602d2` → `9ba7e48a60dd` |

The comparison uses sorted JSON object keys and compact separators. It omits
the root `id`, `version`, `iteration`, and `gnetId` fields. The dashboard
provider's input was a read-only bind mount of the working checkout. Git
reflog records show that checkout changing at 06:24:00 and 06:29:01 UTC and
then returning to the current model. The logs retained from the previous day
show SQLite lock errors during polling. The retained logs contain no successful
write events for the six paired version transitions above.

Monitoring Compose mounts dashboard JSON as bootstrap input. Bootstrap copies
the inputs into Grafana's data volume before selecting a provider, preserving
its file paths and dashboard UIDs. It verifies the input file paths declared by
both provider profiles before replacing the old model directories as complete
sets. If a declared model is missing, restore the matching Git files before
retrying startup. The running provider reads those local copies.
To publish a Git dashboard change, use the normal monitoring deployment from a
clean checkout at the selected revision. Recreate Grafana on first deployment of
the new mount layout. With that layout already installed, restart Grafana to
apply a new snapshot. To roll back a dashboard revision, deploy the previously
accepted Git revision and then check the dashboard models and versions after
provisioning. Preserve the Grafana data volume through deployment and rollback.

### Verify the Incident Workspace run type selector

Open section 9700 and inspect panel 9701, Review Current Workflow Evidence.
The adaptive profile sends five Prometheus queries from the Current view.
Query A reads the workflow input status. Queries B through E report publication
time, age, the 24-hour threshold, and freshness. The selector contract allows
one run type or All.

On 2026-12-10, a browser session against the adaptive dashboard at v304
captured these matchers in every applicable selector of requests A through E.
Each request returned HTTP 200 and each query result reported success.

| Browser scope | Observed PromQL matcher | Workflow rows per query |
| --- | --- | --- |
| All | `run_type=~".*"` | 27 |
| `incremental` | `run_type=~"incremental"` | 22 on both refreshes in a separate session |
| Repeated URL values `incremental` and `backfill` | `run_type=~"incremental"` | 22. Grafana retained one URL value, `incremental`. |

The initial single-scope request in the first browser session returned an
empty successful response with the same `incremental` matcher. The separate
session confirmed 22 data rows in the rendered table. In a controlled check
through the Prometheus datasource at one instant, an explicitly supplied
`run_type=~"(incremental|backfill)"` returned 27 series for each query. The
deployed browser selector uses the single-value contract described above.


### Verify the optional Alertmanager receiver

Keep the default host binding on 127.0.0.1 port 9093. Inspect the effective
Compose configuration and the published port before probing. A local override
can map a different loopback port, for example 19093. Preserve that override,
the corresponding external URL, the named alertmanager-data volume and the
internal Prometheus target alertmanager:9093.

1. Record the image digest, routes, receiver list and silence count. Validate
   the mounted configuration with the candidate image's amtool check-config.
   Back up the notification log and silences. Rehearse recovery on a separate
   volume using a compatible patched build. Keep the receiver list local.
2. Check GET /-/ready and GET /api/v2/status on the effective host port. Match
   versionInfo.version to the approved digest. For GHSA-w5g2-x24w-p3fq use
   0.34.2 or newer. A read with an unrelated Origin must receive no
   Access-Control-Allow-Origin header under the default policy.
3. Match firing entries from Prometheus /api/v1/alerts with the received
   /api/v2/alerts after applying external labels and allowing for handoff
   delay. Exclude pending alerts. Report suppressed entries separately.
   If nothing fires, mark reception unverified and use an isolated test alert
   on the stand. Check changes in prometheus_notifications_errors_total and
   prometheus_notifications_dropped_total across the window.
4. Recheck after restart. The default receiver has no external destination,
   so external delivery is not applicable. If the receiver fails, restore
   the tested patched image and compatible snapshot together. Keep loopback
   access restricted and verify readiness and alert reception again.

### Verify a pinned local release

Use a clean complete checkout of the deployment SHA. The app image must
carry the same full SHA in `org.opencontainers.image.revision`. The Docker
workflow sets this label from the checked-out GitHub SHA and verifies it in
the runnable OCI configuration before scanning.

To avoid a concurrent build on the monitoring host, use the scanned image
from a successful Main Integrity push on main for that exact SHA. Check the
artifact's source run and archive digest before loading it. Verify the
loaded image ID against `bioetl-image-id.txt` and the revision against the
checkout. Reject missing or mismatched evidence. Never relabel an older image.
For a local build, use the same checkout and revision label and complete the
build before measuring stability. Use the same data and report roots as the
producer. Provide required Compose variables through the managed process
environment. Keep the environment and resolved Compose output private.

From the release root, set `APP_IMAGE`, `DATA_ROOT` and `REPORT_ROOT` in the
current shell to the local image reference and approved absolute paths.
Use a fresh receipt file in an existing ignored directory.
Set `PRODUCER_ROOT` to the absolute, physical root used to publish the
reports. This can differ from the immutable release worktree. Both tools
default to the release root if the option is omitted. The identity is
recomputed from that producer and the exact pair of mounts. Check the
existing report attestation even when using an approved fixture. Stop on
a missing or foreign identity. Never rewrite the marker to make a release
match. The checkout still supplies the code, Compose files, configuration
and dashboards. Preserve both identities when rehearsing rollback.

```bash
python -m scripts.ops.runtime.docker.docker_runtime_preflight release \
  --app-image "$APP_IMAGE" --data "$DATA_ROOT" --reports "$REPORT_ROOT" \
  --producer-root "$PRODUCER_ROOT" --profile dashboards-adaptive > reports/local/observability-release.json
python -m scripts.ops.runtime.docker.docker_runtime_preflight release \
  --app-image "$APP_IMAGE" --data "$DATA_ROOT" --reports "$REPORT_ROOT" \
  --producer-root "$PRODUCER_ROOT" --profile dashboards-adaptive --check reports/local/observability-release.json
```

Require both exit codes to be zero before rehearsal. Use `dashboards`
for a Native candidate and keep its receipt separate. The check covers
the three tracked Compose definitions. Compare each deployment override
against the receipt before applying it. Stop on drift. Independently check
the served models, loaded rules, HTTP plugin bytes and report binding after
startup. The receipt cannot establish live readiness.

When checking an existing installation, set `BIOETL_REPO_ROOT` to the
producer root for `verify_report_bind.py` and supply the actual absolute
data and report mounts. Recheck the catalog and selected reports before
accepting the release. If the evidence goes missing, stop the cutover and
restore the rehearsed configuration with the same producer and read-only
mounts.

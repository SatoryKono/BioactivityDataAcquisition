# BioETL Data Quality v2 - Panels Documentation

**Dashboard file:** `grafana/dashboards/bioetl-dq-v2.json`

## Overview

Dashboard `4. Data Quality` assesses the selected Run ID from saved HTTP evidence. Choose an exact Run ID to see its saved evidence. Prometheus CURRENT status and TIME RANGE scores are not panels on this dashboard. Shipped dashboard JSON is the source of truth.

The page answer is `SELECTED RUN`. A TIME RANGE value is not shown here and never proves this run.

Validation score metrics that are not on this page stay on the canonical `0.0-1.0` ratio scale.

Selected-run accounting includes input, accepted, Silver/Gold quarantine, contract exclusions, Gold output and the exact Report link. Gold and Silver percentages use the Bronze count as the denominator; a missing denominator stays N/A.

## Key Panels

Inspect Selected Run Stages joins Quarantined, Excluded, Deduplicated and
Filtered out counters from the exact saved report's per-stage funnel removals
by stage ID. Excluded means contract exclusions. A recorded zero stays zero;
a stage without tracked removals stays UNKNOWN. These columns do not use
current telemetry.

### Review Selected Run Context
- **Type:** Stat
- **Panel ID:** `9400`
- Shows Context, `context_checked_at`, Saved at and Saved age. SELECT RUN remains until an
  exact Run ID is chosen. EXPLICIT keeps the requested Run ID and is the
  selection context, not a success verdict.
- `context_checked_at` is the Grafana query evaluation clock. Saved at is the persisted
  assessment clock. Saved age is elapsed evidence age since Saved at, shown as
  a neutral duration. It is not source freshness, and this panel does not claim
  a source freshness threshold. Uses the same donor frame as Review Selected
  Run Quality, without an extra HTTP request. TIME RANGE telemetry never proves
  this run.

### Review Selected Run Quality
- **Type:** Table
- **Purpose:** Read Data Quality and DQ reason from the saved Data Quality domain.
  Run verdict aggregates all domains. If Provider warns while Data Quality passes,
  this panel shows Data Quality OK and Run verdict WARN. Check the run reason
  and the domain breakdown in panel 9451 to identify the warning.
  Processing shows the ETL outcome. Trust shows the saved trust decision.
  Consult Replay Readiness before replaying a run.
- **Missing evidence:** For a selected run with a successful response but no
  Data Quality domain, show INCOMPLETE. Preserve source failures and selection
  prompts as distinct states.
- **Data sources:** `/ops/observability/selected-run-status` with `run_id`.
- **Empty:** `SOURCE ERROR` when the request fails. `SELECT RUN` is not a successful empty run.

### Inspect Run Identity
- **Type:** Stat
- **Purpose:** Choose a run or open its canonical saved identity.
- **Data sources:** BioETL Ops HTTP through the shared selected-run status panel 9406.
- **Contract:** The action opens Run Explorer before exact selection and Overview panel `Review Run Identity` (9300) for an exact Run ID. The panel link `Open Review Run Identity` keeps the same Overview target. Both retain workflow, pipeline, run type, Run ID and period. Unavailable evidence stays unavailable. Not a Prometheus panel.

### Inspect Processed Records
- **Type:** Table
- **Purpose:** Compare Bronze, Silver and Gold for the selected Run ID. In is the saved stage input. Out and losses are ledger record counts. The percentage uses Bronze output as its denominator.
- **Data sources:** `/ops/observability/processed-records` with `view=balance` for both ledger outcomes and verified report inputs.
- **Contract:** BioETL Ops HTTP (this is not a Prometheus panel). Before a Run ID is selected, this table is empty. UNKNOWN means the value was not recorded. N/A covers a zero Bronze denominator or an inapplicable loss category. Open stage details for the saved stage report. Open recorded losses for ledger exclusions, quarantine, filtering, deduplication and skips.


Panel 9402 routes to Run Explorer before selection and to Overview 9300 for an exact Run ID. Panel 9403 reads ledger outcomes and verified report inputs in one exact-run request. It sends the same workflow and run type as panel 9406. A workflow mismatch blocks the balance for that Run ID. Gold written is publication volume and is independent of the Silver valid count. Panels 9403 and 9473 share the same balance response. For SELECTOR CONFLICT, correct the filters in Run Explorer. For RUN NOT FOUND, verify the Run ID. For MANIFEST MISSING, check the saved manifest. SOURCE TIMEOUT, SOURCE QUEUE and SOURCE ERROR indicate a failed read. Only measured counts can show zero. Missing verified inputs in a partial result show UNKNOWN · PARTIAL.

### Inspect Saved Run Evidence
- **Type:** Row
- **Purpose:** Saved domain and recorded-loss detail for the same Run ID. Canonical run identity stays on Inspect Run Identity.
- **Panels:** `Inspect Selected Run Stages` (saved stage rows for the exact Run ID), `Inspect Selected Run Domains` (domain verdicts of this Run ID; not the page status), `Inspect Recorded Losses` (ledger exclusions, quarantine, filtering, deduplication and skips).
- **Data sources:** `/ops/observability/selected-run-status` with `run_id` for stages and domains.

<!-- BEGIN SHIPPED PANEL INVENTORY -->
## Current shipped panel inventory

Generated from the dashboard JSON. Earlier sections explain panel semantics; this table identifies the panels shipped in the current dashboard.

| ID | Title | Type |
| --- | --- | --- |
| 9400 | Review Selected Run Context | stat |
| 9402 | Inspect Run Identity | stat |
| 9406 | Review Selected Run Quality | table |
| 9403 | Inspect Processed Records | table |
| 9450 | Inspect Saved Run Evidence | row |
| 9460 | Inspect Selected Run Stages | table |
| 9451 | Inspect Selected Run Domains | table |
| 9473 | Inspect Recorded Losses | table |
<!-- END SHIPPED PANEL INVENTORY -->

# BioETL Control Plane v1 - Panels Documentation

**Dashboard file:** `grafana/dashboards/bioetl-control-plane-v1.json`

## Обзор

Dashboard `2. Replay Readiness` is the shipped exact-replay workspace.
Shipped dashboard JSON is the source of truth. This page describes only panels
present in that JSON.

The verdict card `9422` displays the saved exact-replay assessment for the
selected Run ID. Adaptive shows **Loading saved readiness** while it reads the
assessment, then offers **View replay checks**. Native uses the Grafana query
indicator. **Select run** opens Run Explorer when there is no Run ID. A
completed response without an assessment shows unknown. Source failures remain
visible as unavailable.

`9400` (**Review Run Context**) names the first blocker for a blocked assessment
and confirms the required checks for a ready assessment. **Review Exact Replay
Checks** (`9423`) lists the saved checks in order of failed, unknown, passed, and
not applicable. The table displays no check for an empty Run ID. A failed check
blocks replay. A source run needs no parent replay ID, and `9408` distinguishes
inapplicable replay and composite anchors from missing evidence. `9418` keeps
the saved ETL outcome and historical Trust assessment visible as separate values.

Panel `1000` (`Navigate Dashboards`) is the shared navigation band.

## Variable contract

- Panels inherit the shared shell selectors: `workflow`, `pipeline`,
  `run_type`, `run_id`.
- HTTP tables use `BioETL Ops HTTP`. Panels `9400` and `9423` reuse the built-in
  Grafana `-- Dashboard --` datasource. Native also uses it for `9422`. Adaptive
  reads the selected-run endpoint through the Grafana datasource proxy.
- This dashboard ships no Prometheus `expr`.

## Shipped panels

| ID | Title | Type | Datasource | Purpose |
| --- | --- | --- | --- | --- |
| 1000 | Navigate Dashboards | text | Static | Shared navigation band. |
| 9400 | Review Run Context | stat | Grafana `-- Dashboard --` | Next step based on exact replay readiness. |
| 9422 | Review Exact Replay Readiness | stat | Grafana `-- Dashboard --` | Saved exact-replay assessment for the selected Run ID. |
| 9423 | Review Exact Replay Checks | table | Grafana `-- Dashboard --` | One row per readiness check. Fail blocks replay. |
| 9408 | Review Replay Evidence | table | BioETL Ops HTTP | Identity anchors for this run. Presence is not verification. |
| 9418 | Review Selected-Run Trust | table | BioETL Ops HTTP | Saved processing outcome and historical Trust assessment. |
| 9430 | Inspect Manifest / Lineage / Retention | row | Static | Groups manifest, lineage, and retention tables. |
| 9414 | Review Manifest Validation | table | BioETL Ops HTTP | Manifest parse, structure, schema version, and contract compatibility. |
| 9415 | Review Lineage Validation | table | BioETL Ops HTTP | Lineage closure, identity consistency, cycles, and persistence profile. |
| 9416 | Review Retention Compliance | table | BioETL Ops HTTP | Policy, evidence floor, required evidence, snapshot evidence, and archive. |
| 9431 | Inspect Resume / Checkpoint | row | Static | Groups checkpoint tables. |
| 9413 | Review Checkpoint Validation | table | BioETL Ops HTTP | Checkpoint parse, schema, checksum, and required identity anchors. |
| 9406 | Compare Checkpoint Anchors | table | BioETL Ops HTTP | Runtime anchors for this run compared with its checkpoint. |

Value mappings and empty-state copy live in the panel JSON.

<!-- BEGIN SHIPPED PANEL INVENTORY -->
## Current shipped panel inventory

Generated from the dashboard JSON. Earlier sections explain panel semantics; this table identifies the panels shipped in the current dashboard.

| ID | Title | Type |
| --- | --- | --- |
| 9422 | Review Exact Replay Readiness | stat |
| 9400 | Inspect Scope & Evidence | text |
| 9423 | Review Exact Replay Checks | table |
| 9408 | Review Replay Evidence | table |
| 9418 | Review Selected-Run Trust | table |
| 9430 | Inspect Manifest / Lineage / Retention | row |
| 9414 | Review Manifest Validation | table |
| 9415 | Review Lineage Validation | table |
| 9416 | Review Retention Compliance | table |
| 9431 | Inspect Resume / Checkpoint | row |
| 9413 | Review Checkpoint Validation | table |
| 9406 | Compare Checkpoint Anchors | table |
<!-- END SHIPPED PANEL INVENTORY -->

______________________________________________________________________

Version: 1.1.0
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team
  Priority: P2
  Runtime profile: Local-Only single-instance (ADR-010), local filesystem storage, MemoryLock.
Last verified: '2026-12-15'

______________________________________________________________________

# Bounded Pipeline Smoke (`--limit 100`)

## Trigger

- Use this procedure to launch every registered entity pipeline, then every
  composite pack, with a bounded record cap.
- Use it after a runtime/schema/config change that can break extract, transform,
  Gold write, DQ, or run-report persistence.
- Do **not** use this as a full rebuild, backfill, or exact-replay drill.

## ChEMBL recovery after an extract failure

For `circuit_open`, retain the failing page or ID group and the last confirmed
Bronze checkpoint. The eight-attempt budget is an upper bound. Three consecutive
failures open the local guard for 3000 seconds, including on the final attempt.
The report records the local cooldown and the provider's `Retry-After` separately.
Use `probe_delay_seconds` from the time of failure as the earliest opportunity
to check admission. An absent delay does not grant permission to send.

Read `last_http_status` as the latest response headers for this request.
Check `last_attempt_outcome` for the final physical send. For example,
two 504s followed by a broken HTTP exchange can show `504` together with
`remote_protocol_error`. Three complete 504 responses show `504` with
`http_response`. Other categories are `timeout`, `network_error` and
`transport_error`. A locally blocked retry leaves the prior outcome intact.
With zero sends it is null. Older reports omit it, so the final outcome
cannot be inferred from the HTTP status alone.

Allow the client to admit one recovery probe. While it is pending, wait for its
outcome. If it fails, respect the new cooldown. If it succeeds, continue from
confirmed progress with the same input. Keep the pending group intact while
the circuit is open. Only a subsequent `retry_exhausted` with an admitting
guard can trigger the normal filtered batch reduction policy.

For a single ChEMBL ID column, resume the pipeline with the same ordered
input, filter settings, query and total limit. The checkpoint counts unique
output rows confirmed in Bronze. Some IDs return no rows. The client rereads
the groups from the start and verifies the confirmed rows before emitting the
remainder. Allow for these extra HTTP requests. If the input or confirmed
rows changed, or an older checkpoint lacks the filter fingerprint, start a
fresh run in a separate output root. A manual row offset cannot verify a
filtered checkpoint. Workflow resume selects the steps to retry separately
from pipeline checkpoint recovery.

For `chembl_subcellular_fraction`, wait for admission, then restart the
step from the beginning with the same selection and limit. Live assay pages
have no pinned snapshot or guaranteed order. The failed page offset is
diagnostic only. Do not pass it as `--start-offset`, which counts output
fractions. The pipeline uses `full_scan_only`. Each attempt rebuilds the
counts from scratch and publishes them only after the scan window completes
or the fraction quota is reached. A failed scan with zero output says
nothing about the presence of fractions. A successful empty scan found
none within its window.

After an extract failure, compare `records_fetched` and `records_bronze`
with the saved checkpoint. The extract funnel's `unaccounted` count can
include an unwritten batch tail. Check `removed_total`, filter exclusions
and quarantine counts separately. Resume from the confirmed Bronze boundary
and compare the stored keys and content hashes against the source before
declaring any loss. The Silver `_index` restarts with each pipeline run.

## Impact

- Priority: P2.
- Concurrent `bioetl run` against the same data root will fail lock acquisition
  (exit `84`). These smokes **must** be sequential.
- `--limit 100` is a fetch cap, not a Gold-row guarantee. Derived pipelines
  (subcellular fraction, publication terms, target protein classification)
  may scan more upstream records than they emit.

## Preconditions

- Runtime profile: Local-Only single-instance (ADR-010). Do **not** start
  `docker-compose.monitoring.yml` unless an operator explicitly requested
  dashboard work. If Docker Desktop is part of this session (Grafana / Ops HTTP
  / `--ensure-observability-backend`), wait until `docker info` prints a
  Server Version before any `bioetl run` or `workflow run`. A stale pipeline
  lock still fails with exit `84`. If `api.crossref.org` / `api.semanticscholar.org`
  / `eutils.ncbi.nlm.nih.gov` fail `getaddrinfo`, do not retry the provider pack:
  that is DNS (exit 86), not a pipeline contract failure. Semantic Scholar without
  `BIOETL_SEMANTICSCHOLAR_API_KEY` uses at most two HTTP attempts; prefer
  `--enrich-only crossref,openalex,pubmed` for smoke.
- Mixed Windows + WSL checkout: use
  `.\.venv-win\Scripts\python.exe` on Windows, or
  `"${BIOETL_WSL_VENV_DIR:-$HOME/.venvs/bioetl}/bin/python"` on WSL.
- `.env` is present and readable. Do not create, edit, rename, move, or delete
  any `.env` file as part of this runbook.
- Live acceptance children must use `BIOETL_TEST_MODE=false`, including when
  launched from Windows pytest. The RF-022 runner overrides inherited test mode
  in the child environment and records a `runtime_policy` in each case receipt:
  resolved HTTP timeouts, retry delays, rate limits, and control-plane fsync.
  The preflight rejects test mode before launching pipelines. This restores the
  configured production policy; provider budgets and health-probe deadlines are
  unchanged. Older campaigns without this check must not qualify production
  acceptance solely from a successful CLI exit.
  To inspect the same safe settings manually in the prepared child environment,
  run `python -m scripts.ops.observability.green_acceptance --runtime-policy` (entry point:
  `scripts/ops/observability/green_acceptance.py`).
- Confirm the catalog matches the live registry:

  ```powershell
  .\.venv-win\Scripts\python.exe -m bioetl config list-pipelines
  ```

- Required input CSVs exist under `data/input/` for pipelines whose
  `filters.input_filter.enabled` is `true`. Live checkout files:

  | File | Used by |
  | --- | --- |
  | `data/input/cell.csv` | `chembl_cell_line` |
  | `data/input/molecule.csv` | `chembl_compound_record` |
  | `data/input/pubchem_smiles.csv` | `pubchem_compound` |
  | `data/input/target_component.csv` | `chembl_target_component` |
  | `data/input/publication.csv` | `chembl_publication_term` |
  | `data/input/pubmed.csv` | `pubmed_publication` |
  | `data/input/dois.csv` | `crossref_publication`, `openalex_publication`, `semanticscholar_publication` |
  | `data/input/protein.csv` | `uniprot_protein` |
  | `data/input/target.csv` | `uniprot_idmapping` |

- No stale lock. If lock acquisition fails, follow
  [Stale Lock](stale-lock.md) before retrying.

## Procedure

Execute one case at a time in wave order. Use the
[publish launcher](observability-checklist.md#publish-isolated-campaign-runs-to-run-explorer)
for the entity pipelines and the workflow smoke. Prepare a fresh campaign data
directory under the active `BIOETL_DASHBOARD_DATA_ROOT` mount (default `data`)
with the input CSVs listed above. Share that directory across the entity
pipeline waves so target protein classification can read the earlier Gold
tables. Give each attempt a fresh output directory outside the data and
dashboard report trees.

Stop on the first nonzero exit and classify the failure. When ETL succeeded,
retry publication against the same attempt output before continuing. Use the
separate Wave E procedure for the five composite packs.

## Canonical smoke flags

Entity pipeline in an operator campaign:

```powershell
.\.venv-win\Scripts\python.exe -m scripts.ops run-report-campaign `
  run pipeline chembl_target `
  --data-root data/campaigns/bounded-smoke-01 `
  --output reports/local/bounded-smoke-01/chembl_target -- `
  --limit 100 `
  --required-persistence-profile degraded_observable `
  --no-health-server `
  --no-ensure-observability-backend
```

Composite diagnostic run (use `--seed-limit` for the seed record cap):

```powershell
.\.venv-win\Scripts\python.exe -m bioetl run-composite `
  --composite <ENTITY> `
  --seed-limit 100 `
  --required-persistence-profile degraded_observable `
  --no-health-server `
  --no-ensure-observability-backend
```

Why these flags:

- `--limit 100` / `--seed-limit 100` — bounded live smoke, not a full ingest.
- `--required-persistence-profile degraded_observable` — local diagnostic
  opt-down that stays observable without claiming the `replay_ready` evidence
  floor. Required for both `bioetl run` and `bioetl run-composite`: default
  settings stay `replay_ready`, and composite execution is outside the
  strict exact-replay boundary (`replay_ready` / `forensic_grade` fail-close).
  Do **not** combine with `--exact-replay`.

Expected Run Explorer / Trust (panel 9422) columns for this smoke:

| Launch | 9422 Review Exact Replay Readiness | Explorer Replay |
| --- | --- | --- |
| live extract, `degraded_observable`, empty `source_refs.input_snapshots` | INSUFFICIENT (`run_missing_input_snapshots`) | INCOMPLETE |
| same run after Bronze snapshots are attached to the manifest | READY | OK |
| `--use-cached-bronze --exact-replay --replay-of-run-id` + `replay_ready` | READY | OK |
| family outside the exact-replay boundary (`exact_replay_supported=false`) | UNSUPPORTED | N/A |

INCOMPLETE / N/A on Replay during `degraded_observable` smoke is expected. Do not treat it as a failed workflow. See [Run Manifest Inspection](run-manifest-inspection.md) for `replay_capability` and check `exact_replay_family`.

Run Explorer four columns per launch (Saved Evidence / Replay semantics for
new runs are pinned in #11697):

| Launch | Processing | Data Quality | Saved Evidence | Replay |
| --- | --- | --- | --- | --- |
| live extract, `degraded_observable`, empty `source_refs.input_snapshots` | OK | OK | OK when every saved probe and domain is complete; INCOMPLETE names the first gap — never N/A for a new run | INCOMPLETE (`run_missing_input_snapshots`) |
| family outside the exact-replay boundary (`exact_replay_supported=false`) | OK | OK | same as above | N/A (`UNSUPPORTED`) — expected, never ERROR |
| `--use-cached-bronze --exact-replay --replay-of-run-id` + `replay_ready` | OK | OK | OK — `selected_run_snapshot` and `status-revisions/<revision>.json` are published at finalization | OK (`READY`) |
| legacy run written before snapshot publication (`legacy_no_snapshot`) | OK | OK | N/A — nothing verified to score, never upgraded to OK | N/A |

All four columns green requires the `replay_ready` evidence floor: a
published snapshot plus its content-addressed revision, and input snapshots
inside the exact-replay boundary. `degraded_observable` never yields Replay
ERROR; a missing snapshot on a new run stays INCOMPLETE, never N/A, and
legacy N/A is never rewritten to OK.
- `--no-health-server` — sequential smokes must not fight over `:8000`.
- `--no-ensure-observability-backend` — keep the default-off Ops HTTP backend
  off unless Grafana ID panels are in scope.
- `composite publication` without `BIOETL_SEMANTICSCHOLAR_API_KEY`: skip the
  optional Semantic Scholar enricher (`--enrich-only crossref,openalex,pubmed`).
  Unauthenticated title-fallback search hits HTTP 429 with multi-minute backoff
  per missing DOI and can exceed the 7200s enricher timeout. Config already
  marks this enricher `required: false` (high rate limits, ok to skip).

## Replay Readiness with unverified objects (#11710)

A success run with Saved Evidence=OK and Data Quality=OK can still show
Replay Readiness=INCOMPLETE. That is expected, not a pipeline bug, when the
manifest records hashes but the replay objects were never file-verified:

| Signal | Replay Readiness |
| --- | --- |
| `degraded_observable`, hash checks `unknown` (`object_not_verified`) | INCOMPLETE — 9422 INSUFFICIENT: hashes exist, objects not verified |
| `replay_ready` + verified objects + snapshot envelope | OK — 9422 READY |
| family outside the exact-replay boundary | N/A — 9422 UNSUPPORTED |

How to inspect: on 9422 open `unknown_checks`; on the CLI run
`python -m bioetl run-manifest show <run_id> --format json` and read
`replay_capability`, `source_refs`, `code_provenance.*_hash`. See
[Run Manifest Inspection](run-manifest-inspection.md).

## Archive evidence (Saved Evidence column)

Every manifest records `launch_context.archive_policy`. Control Plane check
`retention-compliance.archive` reads it, then hash-verifies the local pack:

| Profile | Archive check | Saved Evidence |
| --- | --- | --- |
| `degraded_observable` + `archive_not_applicable` | OK/N/A | OK — off-host archive is not required |
| `replay_ready` / `forensic_grade` + verified `index.json` | OK (`archive_restore_verified`) | OK |
| Pack checksum mismatch / create fail | ERROR | ERROR — never INCOMPLETE-from-UNKNOWN |
| No policy and no pack | UNKNOWN (`archive_evidence_not_recorded`) | INCOMPLETE until the P0 policy/create fix lands on new runs |

How to inspect: Trust `reasons_text=archive_evidence_not_recorded`; Control
Plane `retention-compliance.archive`. Old runs do not recolor without
`refresh_archived_assessment` — judge new `run_id`s, not historical ones.

Equivalent Bash commands:

```bash
python -m scripts.ops run-report-campaign run pipeline chembl_target \
  --data-root data/campaigns/bounded-smoke-01 \
  --output reports/local/bounded-smoke-01/chembl_target -- \
  --limit 100 --required-persistence-profile degraded_observable \
  --no-health-server --no-ensure-observability-backend

python -m bioetl run-composite --composite publication --seed-limit 100 \
  --required-persistence-profile degraded_observable \
  --no-health-server --no-ensure-observability-backend
```

For ChEMBL inventory only:

```powershell
.\.venv-win\Scripts\python.exe -m bioetl run-all --source chembl --limit 100 --list-only
```

Use the wave order below for a full catalog smoke. The direct `run-all`
command is scoped to one provider and leaves exact Run ID publication
verification to the operator.

## Bounded workflow FK reconciliation (`selected-snapshot`)

`chembl_baseline` and `chembl_core` require explicit opt-in when extracts are
independently limited. `complete-reference` remains the default: independently
limited extracts are rejected, and an unproven reference cannot authorize
deletion. An explicit `reference_cohort` binds a reference producer to the
upstream source keys; `require_closed_cohort` permits that bounded default
workflow only when the selected cohort is closed, without orphan mutation.

`selected-snapshot` compares current rows owned by the selected workflow's
producer run IDs against current rows owned by the reference producer in its
pinned Delta version. A missing key means absent from that bounded snapshot;
it does not prove absence from ChEMBL. `reference_completeness=unproven` stays
unproven. NULL or blank foreign-key components retain the existing semantics:
source rows with such components remain retained. Composite keys use the
existing key normalization.

The behavior matrix separates mutation permission from provider completeness:

| Mode / condition | Mutation outcome | Persisted evidence |
| --- | --- | --- |
| Default `complete-reference`, independently bounded upstream limit/offset without an explicit closed reference cohort | CLI/config rejects destructive workflow execution. | No reconciliation commit; validation error. |
| Default `complete-reference`, explicit `reference_cohort` and `require_closed_cohort` | A closed cohort proceeds without orphan mutation; unmatched source rows fail the closed-cohort guard. | Actual producer scope and pins; cohort closure does not prove provider completeness. |
| `complete-reference`, no limit, nonempty source, reference `unproven` | `blocked`; all scanned rows retained. | `reference_completeness_unproven`, unmatched count; completeness remains `unproven`. |
| `complete-reference`, no limit, proven complete reference | Existing guarded deletion/Gold expiry; `no_op` when no orphans. | Completeness identity and actual mutation counts. |
| Explicit `selected-snapshot`, limited or unlimited producers | Scoped deletion/Gold expiry, including partial or total expiry. | Mode, current-run ownership, producer IDs, pinned table IDs/versions, limits and counts; completeness remains `unproven`. |
| `selected-snapshot`, existing empty pinned reference | All non-null FK rows in the selected source may expire/delete. | Actual `deleted X/X`, retained 0 when every selected row is an orphan; unrelated/history rows preserved. |
| Either mode, nonempty source and missing/corrupt reference | Read error; never interpreted as a valid empty reference. | Failed step; no successful mutation receipt. |
| `selected-snapshot`, empty source | `no_op` only after source/reference pins and identities validate. | Scanned/deleted/retained 0; invalid or missing reference still fails. |
| Either otherwise permitted mode, dry-run with pinned producer evidence | `dry_run_preview` when mutation would occur; no quarantine or commit. | `mutated=false`, `would_mutate=true`, preview counts; a new pipeline preview cannot fabricate producer pins. |
| Resume with unchanged identity and intact pinned evidence | Restore completed producer/transform outputs; never recapture implicit latest. | Original mode/scope/pins and completed mutation evidence. |
| Resume with changed mode, missing legacy pins or incompatible versions | Reject resume before repeating destructive work. | Fingerprint/evidence failure; ambiguous prior commits require explicit repair. |

After each successful pipeline, the workflow records Silver/Gold versions and
producer IDs together with the effective limit and offset. For analytical tables
that omit row-level run IDs, the producer records new/changed current entities
by `entity_id` and `content_hash` across its pre/post snapshots. These persisted
identities scope both reads and mutation predicates; previously unchanged rows
remain outside that producer's mutation scope. Chained transforms
consume the preceding transform's committed version, rather than selecting the
latest table implicitly. An existing empty reference may expire/delete every
selected source row. Missing or corrupt tables, missing row/producer identities and
snapshot drift fail closed. Gold expires current SCD2 rows; historical rows and
other producers remain unchanged. Silver performs an atomic scoped key deletion.
Quarantine must complete before mutation. Source/reference versions are checked
again after quarantine and the source commit uses an optimistic Delta check.
This is a local single-instance contract, not a cross-table distributed
transaction: concurrent external writers must be excluded from these roots.

For this diagnostic procedure, use a separate Git branch **and** separate
data, report and archive roots for each workflow. Use the direct workflow
command below. Load credentials from the existing repository `.env` into
the process without copying or editing `.env` files. On Windows, invoke the
dev interpreter with `PYTHONPATH` pointing at the isolated branch's
`src` directory.
For example, after preparing immutable Bronze batches under the isolated
`data/output/bronze/chembl/<entity>/<date>/` directories:

```powershell
$env:PYTHONPATH = '<isolated-checkout>/src'
$env:BIOETL_DATA_DIR = '<isolated-runtime>/chembl_baseline/data'
$env:BIOETL_REPORT_ROOT = '<isolated-runtime>/chembl_baseline/reports'
$env:BIOETL_ARCHIVE_ROOT = '<isolated-runtime>/chembl_baseline/archive'
& '<dev-venv>/Scripts/python.exe' -m bioetl workflow run chembl_baseline `
  --limit 1000 --reconciliation-mode selected-snapshot --use-cached-bronze
```

Repeat for `chembl_core` with three different roots. Default `replay_ready`
requires immutable Bronze inputs; `--use-cached-bronze` reads those inputs while
preserving that evidence floor. Do not lower the profile, disable digest
validation or fabricate completeness to obtain a passing assessment. Save input
hashes and source commit/tree identity before running. Record exact commands,
effective config, exit codes, workflow/child run IDs, input/post-commit Delta
versions, scanned/retained/deleted counts, and the immutable transform artifact,
report revision and archive integrity results. UI acceptance uses Saved Evidence,
Replay Readiness and Overview for the same run IDs; backend success alone does
not satisfy that acceptance.

`--dry-run` never writes quarantine or commits a reconciliation. Pipeline
preview steps do not produce persisted rows, so a new dry-run workflow cannot
stand in for a persisted producer snapshot. Missing snapshots fail closed.
Resume restores completed producers' pinned versions and transform descendants
from durable step evidence. A changed mode/scope changes the execution
fingerprint; missing legacy snapshots and incompatible versions reject resume.
Completed producers retain their original identity, counts and pinned snapshots
in a versioned receipt. A downstream reference cohort may follow an exact
workflow-owned FK descendant: each source mutation must preserve producer
membership and table identity, advance the recorded pin by one version, and
reconcile the previous scoped count with retained, expired and quarantined rows.
Reference-only transforms, no-op results and dry runs cannot replace that count.
Resume requires this producer receipt for explicit reference cohorts in both
reconciliation modes; external snapshot drift still fails closed.
An uncertain post-commit outcome records destructive commit evidence and requires
explicit repair. Old reports lacking a mode remain legacy evidence; readers must
not infer opt-in or reference completeness from absent fields.

Before mutation, preserve all input Delta versions and avoid VACUUM. To roll
back a failed isolated series, disable opt-in, inspect its immutable evidence,
and restore each affected table to its saved version with `DeltaTable.restore`.
Restore creates a new Delta commit; verify current/physical counts and historical
rows against the saved input version, and retain both failed-run and rollback
evidence. Never restore shared production roots from this smoke. These workflows
do not establish strict replay support for composites or validate the separate
100000-run campaign.

## Execution order

Run **one** command at a time. Stop on the first non-zero exit, classify, fix,
then resume from the failed name (do not restart already-green pipelines unless
the fix invalidates their Gold).

### Wave A — small / independent ChEMBL

| # | Pipeline | Notes |
| --- | --- | --- |
| 1 | `chembl_protein_class` | Hierarchy; no input CSV. Prerequisite for wave C TPC. |
| 2 | `chembl_tissue` | API scan. |
| 3 | `chembl_cell_line` | Input filter: `data/input/cell.csv`. |
| 4 | `chembl_target` | Prerequisite for TPC and UniProt mapping. |
| 5 | `chembl_molecule` | Prerequisite for compound_record / PubChem. |
| 6 | `chembl_publication` | Seed for composite publication and term/similarity. |

### Wave B — core ChEMBL entities

| # | Pipeline | Notes |
| --- | --- | --- |
| 7 | `chembl_assay` | API scan. |
| 8 | `chembl_activity` | Curated `extraction_params` (IC50/Ki, nM). |
| 9 | `chembl_assay_parameters` | Nested on assays; `--limit` scales upstream. |
| 10 | `chembl_compound_record` | Input filter: `data/input/molecule.csv`. |
| 11 | `chembl_target_component` | Input filter: `data/input/target_component.csv`. Prerequisite for TPC. |

### Wave C — derived ChEMBL

| # | Pipeline | Notes |
| --- | --- | --- |
| 12 | `chembl_publication_similarity` | API scan from documents. |
| 13 | `chembl_publication_term` | Input filter: `data/input/publication.csv`. `/document_term` is retired. Live `/document` has no `mesh_terms`/`keywords`; terms are enriched from PubMed `efetch` via `pubmed_id`. `--limit N` caps the CSV ID window to N publications (not `N * 50`) so the 180s derived-scan I/O budget is not exhausted. Cached-bronze still fail-closes when a prior run wrote 0 batch files. |
| 14 | `chembl_subcellular_fraction` | Derived from assays; sparse. Upstream scan uses `ASSAY_LIMIT_MULTIPLIER=200`, capped at 50_000 source rows. A `--limit` window that hits that cap returns the unique fractions found and does not raise `derived_scan_budget_exceeded`. Hang timeout is per upstream `anext`, not a 180s sum across pages. |
| 15 | `chembl_target_protein_classification` | Local Gold snapshots of `chembl_target`, `chembl_target_component`, `chembl_protein_class`. Fail-closed if those snapshots are missing. |

### Wave D — enrichers (standalone CSV, not composite)

| # | Pipeline | Notes |
| --- | --- | --- |
| 16 | `pubmed_publication` | `data/input/pubmed.csv` (`pubmed_id` → `pmid`). |
| 17 | `crossref_publication` | `data/input/dois.csv`. |
| 18 | `openalex_publication` | `data/input/dois.csv`. |
| 19 | `semanticscholar_publication` | `data/input/dois.csv`. Tight provider QPS; expect longer wall time. |
| 20 | `pubchem_compound` | `data/input/pubchem_smiles.csv` (`canonical_smiles` → `smiles`). |
| 21 | `uniprot_protein` | `data/input/protein.csv`. |
| 22 | `uniprot_idmapping` | Input filter: `data/input/target.csv` (`target_chembl_id` → `target_id`). `--limit 100` caps mapped IDs. Prefer after `chembl_target`. |

### Wave E — composite packs

CLI `--composite` takes the **entity** token, not the `composite_` registry name.

| # | `--composite` | Seed | Optional enrichers / dependencies |
| --- | --- | --- | --- |
| 23 | `publication` | `chembl_publication` | CrossRef, OpenAlex, PubMed, Semantic Scholar |
| 24 | `activity` | `chembl_activity` | compound_record and related optional enrichers |
| 25 | `assay` | `chembl_assay` | cell_line, tissue (optional) |
| 26 | `molecule` | `chembl_molecule` | PubChem (optional) |
| 27 | `target` | `chembl_target` | target_component, protein_class, UniProt (optional) |

Do not pass `--pipeline composite_publication` to `bioetl run`. Composite
entity YAML under `configs/entities/composite/` is the merge contract, not a
standalone `bioetl run` target.

## Per-pipeline commands

Prepare `$dataRoot` with the required inputs and choose a fresh
`$outRoot` for the campaign. The launcher creates each attempt directory.

```powershell
$py = ".\.venv-win\Scripts\python.exe"
$dataRoot = "data/campaigns/bounded-smoke-01"
$outRoot = "reports/local/bounded-smoke-01"
$workflowOptions = @(
  "--limit", "100",
  "--required-persistence-profile", "degraded_observable",
  "--no-ensure-observability-backend"
)
$pipelineOptions = $workflowOptions + @("--no-health-server")

function Invoke-PublishedSmoke {
  param([string]$Kind, [string]$Name, [string[]]$RunOptions)

  $attempt = Join-Path $outRoot $Name
  & $py -m scripts.ops run-report-campaign run $Kind $Name `
    --data-root $dataRoot --output $attempt -- @RunOptions
  if ($LASTEXITCODE -ne 0) {
    throw "Smoke stopped at $Name (exit $LASTEXITCODE). Check $attempt/publication.json if present."
  }
}

# Wave A
foreach ($name in @(
  "chembl_protein_class", "chembl_tissue", "chembl_cell_line",
  "chembl_target", "chembl_molecule", "chembl_publication"
)) {
  Invoke-PublishedSmoke pipeline $name $pipelineOptions
}

# Wave B
foreach ($name in @(
  "chembl_assay", "chembl_activity", "chembl_assay_parameters",
  "chembl_compound_record", "chembl_target_component"
)) {
  Invoke-PublishedSmoke pipeline $name $pipelineOptions
}

# Wave C
foreach ($name in @(
  "chembl_publication_similarity", "chembl_publication_term",
  "chembl_subcellular_fraction", "chembl_target_protein_classification"
)) {
  Invoke-PublishedSmoke pipeline $name $pipelineOptions
}

# Keep the limit at 100 for these derived steps.
$referenceOptions = $workflowOptions + @(
  "--only-steps", "run_chembl_subcellular_fraction,run_chembl_publication_term"
)
Invoke-PublishedSmoke workflow chembl_reference_pack $referenceOptions

# Wave D
foreach ($name in @(
  "pubmed_publication", "crossref_publication", "openalex_publication",
  "semanticscholar_publication", "pubchem_compound", "uniprot_protein",
  "uniprot_idmapping"
)) {
  Invoke-PublishedSmoke pipeline $name $pipelineOptions
}
```

### Wave E composite diagnostics

Use the composite CLI and verify its saved parent and child reports. The
campaign launcher currently covers entity pipelines and workflows. Keep the
composite data and report roots separate from the entity campaign.

```powershell
$ccommon = @(
  "--seed-limit", "100",
  "--required-persistence-profile", "degraded_observable",
  "--no-health-server",
  "--no-ensure-observability-backend"
)
& $py -m bioetl run-composite --composite publication @ccommon --enrich-only "crossref,openalex,pubmed"
& $py -m bioetl run-composite --composite activity @ccommon
& $py -m bioetl run-composite --composite assay @ccommon
& $py -m bioetl run-composite --composite molecule @ccommon
& $py -m bioetl run-composite --composite target @ccommon
```

## Failure classification

| Exit | Meaning | Next |
| ---: | --- | --- |
| 0 | Success | Verify report and manifest, then continue to the next name. |
| 1 | Campaign setup or publication error | Read the launcher message and `publication.json` when present. If ETL succeeded, retry publication without rerunning ETL. |
| 82 | Pipeline execution error | Capture `run_id`, logs, then [Pipeline Failure Recovery](pipeline-failure-recovery.md). |
| 83 | DQ threshold | [Pipeline Failure - DQ](pipeline-failure-dq.md). |
| 84 | Lock | [Stale Lock](stale-lock.md). Do not `--resume` until the owner is gone. |
| 86 | Network | Retry the same command after provider health recovers. Do not widen `--limit`. |
| 130 | Interrupted | Re-run the same name without `--resume` for a fresh bounded smoke, or `--resume` only when continuing the same incomplete occurrence. |

Capture before changing code:

```powershell
Get-Content -Path reports\logs\bioetl.log -Tail 80
.\.venv-win\Scripts\python.exe -m bioetl report list --pipeline <NAME> --limit 5
.\.venv-win\Scripts\python.exe -m bioetl run-manifest show <RUN-ID>
```

Canonical application logs are JSON lines at `reports/logs/bioetl.log`.

After a product fix, re-run **only** the failed pipeline (and any later wave
that consumed its Gold) with the same flags. Do not raise tech-debt budgets to
make a smoke pass.

## Verification

For each published entity run:

1. `publication.json` records `execution_status=success`,
   `publication_status=verified` and an empty `missing_reports` list.
1. `bioetl report show --pipeline <NAME> --run-id <RUN-ID>` returns the
   matching report from the shared root. Use `--root` when the active
   dashboard report mount differs from the default.
1. Exact Run ID lookup returns the same run through Ops HTTP and Run
   Explorer. Recent lists are bounded.
1. `bioetl run-manifest show <run_id>` returns the same occurrence.

For each successful composite run:

1. Seed report exists for the seed pipeline `run_id`.
1. Optional enricher reports exist when those enrichers ran (nested
   `PipelineRunner.run()` must persist the same report files as standalone
   `bioetl run`).
1. Parent composite report exists under
   `reports/run-reports/pipeline/composite_<entity>/<run_id>/`.

## Rollback

- Bounded smokes write Silver/Gold for the processed IDs. There is no
  `bioetl rollback`. If a smoke corrupted a table, follow
  [Data Recovery](data-recovery.md) or rebuild that pipeline with an explicit
  `--run-type rebuild --yes` **after** isolating the data root.
- Do not delete `data/**` or `reports/**` without
  [Retention-Sensitive Cleanup](retention-sensitive-cleanup.md).

## Post-incident

- Record pipeline name, `run_id`, exit code, wall time, and whether the
  run-report was `AVAILABLE`.
- If Grafana Run Explorer still shows `REPORT MISSING` after exit `0`, treat it
  as a persistence-path defect, not as a missing ingest.

## Compliance

- This runbook MUST be executed within the priority and runtime profile
  declared in the YAML header (ADR-010 local-only).
- Operators MUST NOT create, edit, rename, move, or delete any `.env` file as
  part of this procedure.
- Operators MUST NOT start `docker-compose.monitoring.yml` unless an operator
  explicitly requested dashboard work.
- Operators SHOULD preserve pipeline name, `run_id`, exit code, and report
  availability in the Verification and Post-incident sections.
- Do not raise tech-debt budgets to make a bounded smoke pass.

## See also

- [Pipeline Catalog](../../04-reference/pipeline-catalog.md)
- [Running Pipelines](../../03-guides/running-pipelines.md)
- [CLI Reference](../../04-reference/cli.md)
- [Run reports](../../04-reference/reports/run-reports.md)
- [Run Manifest Inspection](run-manifest-inspection.md)

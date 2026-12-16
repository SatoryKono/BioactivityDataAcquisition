______________________________________________________________________

Version: 1.0.1
Status: active
Class: published
Owner: BioETL Team
Last verified: '2026-12-16'

______________________________________________________________________
# Requirements Traceability Crosswalk

- snapshot_date: 2026-12-16
- source: `docs/01-requirements/REQUIREMENTS.md` v1.12.9
- canonical_rules_owner: `docs/00-project/RULES.md` v6.1.15
- artifact: `docs/01-requirements/traceability/requirements-traceability-crosswalk.csv`
- row_count: 205
- modality_counts: `180 MUST`, `16 MUST NOT`, `8 SHOULD`, `1 MAY`
- status_counts: `199 confirmed`, `6 updated`, `0 conflict`, `0 follow-up`
- adr_follow_up_open: 1 (ADR-050 wording cleanup; tracked in Follow-up section,
  no row-level `follow-up` status flipped — see note)

## New Rows

- `REQ-ADR-054..066` — one row per ADR-054…ADR-066 (passports, FK
  reconciliation, proof-or-stop, config authority, port registries, cohesion
  budgets, prompt kernel, selected-run assessment, assay replay,
  generated-artifact exclusion, toolkit extraction, target subclass
  projection). All `MUST`, all `confirmed` (#14469).
- `REQ-ARCH-011/012/013/030/031/040/041`, `REQ-AUDIT-001/002`, `REQ-CONF-001`,
  `REQ-ERR-015`, `REQ-OBS-010`, `REQ-VAL-001..008` — invented IDs from RULES,
  ADR-033, and `src/bioetl/` now have canonical CSV rows (#9803).
- `REQ-DASH-001..004` — density, typography, area-fill presentation, and
  scalar information density (`DASH-DENSITY-002`) delegated by `RULES.md`
  §3.2.3 to the scoped dashboard contract.
- `REQ-GOV-001..012` — testable projections for the 18 Qodo-reconciled
  change-set gates in `RULES.md` §4.5.

## Updated Rows

- 59 `executable_surface` cells retargeted from stale/nonexistent paths to
  live checkout files (`REQ-ARCH-041`, #9940). Catalog IDs and counts unchanged.
- `REQ-CB-004` — canonical Prometheus metric naming synchronized
- `REQ-OBS-001` — `run_id` correlation wording synchronized with Prometheus label guardrail
- `REQ-DQ-001` — canonical `bioetl_*` Prometheus naming synchronized
- `REQ-DQ-002` — `bioetl_dq_validation_score` naming synchronized
- `REQ-DQ-003` — `bioetl_data_freshness_seconds` naming synchronized
- `REQ-HEALTH-003` — `bioetl_provider_health_status` naming synchronized
- `REQ-CLEANUP-002/003` — `executable_surface` retargeted from
  `cleanup_service` to `PipelineService.aclose` / adapter `aclose`
  idempotency checks (`#14205`). Catalog IDs and counts unchanged.
  Gap note: `REQ-CLEANUP-002` cites an adapter-level double-`aclose`
  exemplar (`StorageBundle`); it does not prove idempotency of every
  adapter or of a second call on `PipelineService.aclose` itself.

## Follow-up

- ADR-050 keeps one open follow-up item: metrics, dashboards, and CLI wording
  still imply broader Silver reject semantics (Remaining Cleanup Criteria §5
  and Consequences/Negative). Live wording anchors: metric
  `bioetl_silver_filter_rejections_total`
  (`src/bioetl/application/observability/pipeline_metrics.py`), dashboard
  copy, and quarantine CLI help (`FILTERED_OUT_SILVER selects Silver
  structural ...`). No CSV row carries a row-level `follow-up` status for
  this: the open item is wording-level and tracked here at ADR granularity
  until the wording lands; flipping behavior rows would misrepresent their
  green gates. Close this item by landing the wording, then reference it
  here (#14469).

## Resolution Notes

- The crosswalk now covers all 205 active requirements, including the 20
  previously invented RULES/ADR-033/`src/` identifiers, the four
  dashboard presentation requirements, 12 cross-cutting governance
  requirements, and the 13 ADR-054…ADR-066 rows.
- No active `CONTRIBUTING.md` conflict required remediation in current `main`.
- The historical `.codex/agents/CODEX-RUNTIME.md` missing-file defect remains resolved and was not reopened.

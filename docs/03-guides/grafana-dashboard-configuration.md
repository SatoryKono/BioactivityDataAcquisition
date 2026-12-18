______________________________________________________________________

Version: 1.2.0
Status: active
Class: published
Owner: BioETL Team
Last verified: '2026-11-03'

______________________________________________________________________

# Grafana Dashboard Configuration Guide

**Issue:** #6552
**Boundary:** Monitoring/Grafana is **optional** (ADR-010). Default BioETL is Local-Only.

## Source of truth

| Artifact | Role |
| --- | --- |
| `grafana/dashboards/*.json` | Shipped dashboards (edit carefully) |
| `docs/03-guides/dashboards/**` | Human inventory, panels, checklists |
| Skill `observability-dashboard` | Agent edit, render, and debug workflow |

## Setup (when enabled)

1. Provision Grafana with a Prometheus datasource matching label conventions.
2. Import/load shipped JSON dashboards — prefer repo files over ad-hoc exports.
3. Verify variables (`pipeline`, `provider`, …) resolve.
4. Confirm panels that require recording rules have rules deployed.

## Shipped dashboard set (five JSON)

Provisioned under `grafana/dashboards/` (no `*-preview.json`, no retired
boards 3/4):

| File | UID | Title |
| --- | --- | --- |
| `bioetl-control-plane-v1.json` | `bioetl-control-plane-v1` | Replay Readiness |
| `bioetl-overview-v2.json` | `bioetl-overview-v2` | Run Overview |
| `bioetl-dq-v2.json` | `bioetl-dq-v2` | Data Quality |
| `bioetl-incident-v1.json` | `bioetl-incident-v1` | Incident Workspace |
| `bioetl-run-explorer-v1.json` | `bioetl-run-explorer-v1` | Run Explorer |

Each board carries navigation panel `id=1000` (`Navigate Dashboards`): five
short chips in two rows; the current board is a `<span class="bioetl-nav-current">`,
not a link. Runtime / Provider Health JSON were retired; their evidence lives on
Overview / Incident.

See [dashboard-guide.md](dashboard-guide.md) and `dashboards/README.md`.

## Customization rules

1. Prefer extending existing panels over cloning entire dashboards.
2. Keep PromQL aligned with real metric names (use metric discovery skill).
3. Update panel markdown docs in the same change as JSON.
4. Avoid high-cardinality label explosions.

## Verification

- Dashboard JSON validates in Grafana UI
- Render preflight/skill when screenshots required
- No dependency on removed Loki/Tempo/Quarantine Explorer UI surfaces

## Reproducible acceptance captures

For regression acceptance, use a fresh output directory and one explicit
occurrence ID with fixed UTC Unix-millisecond boundaries:

```bash
python -m scripts.ops.observability.grafana.rerender_grafana_screenshots \
  --fallback playwright --width 1366 --height 768 \
  --capture-surface viewport --no-expand-collapsed-rows \
  --range-from 1788782400000 --range-to 1788804000000 \
  --occurrence-id acceptance-20260907-1366-dark \
  --output-dir reports/observability/grafana/acceptance-20260907-1366-dark
```

Supply credentials through the existing repository environment. Both fixed
boundaries are required, and the end must follow the start. Omit them to retain
the interactive `--range-hours` behavior. Repeat full expanded captures in a
different directory; their image height does not prove first-viewport fit.

Explicit occurrences refuse existing PNG/manifest output before capture. Use
the named `render-manifest--…--<capture_id>.json` in reviewer bundles; the
mutable `render-manifest.json` is a navigation pointer. Preserve the whole
capture directory. Preflight compares source digests to the selected checkout,
so validating older evidence requires its matching source checkout.

Failed captures retain available screenshots and measurements and keep a
nonzero exit status. A partial manifest is evidence of the failure, never a
passing render. DOM text contrast measurements include computed foreground,
composited background, font classification, and unrounded ratio; gradients,
filters, canvas graphics, hidden/virtualized content, and unobserved states
need separate evidence. The collector does not certify overall accessibility.

## Related

- [metrics-monitoring.md](metrics-monitoring.md)
- [monitoring-alerts tutorial](tutorials/monitoring-alerts-setup.md)

## Grafana dashboard audit baseline 2026-12-10

The baseline for issue #14117 was captured on Grafana 13.2.3 at 2026-12-10T12:04:57Z (UTC) against Git
`904c349aaf5e0da73939276ec41224da2de117a5`. Two consecutive API reads returned
identical dashboard objects and update timestamps for all eight UIDs.
Panel counts include root and nested panels, including rows.

| Dashboard UID | Version | Updated (UTC) | Updated by | Panels | Export bytes | Git comparison |
| --- | ---: | --- | --- | ---: | ---: | --- |
| bioetl-run-explorer-v1 | 229 | 2026-12-10T06:29:36Z | Anonymous | 3 | 47874 | Matches adaptive |
| bioetl-control-plane-v1 | 247 | 2026-12-10T06:29:36Z | Anonymous | 13 | 81509 | Matches adaptive |
| bioetl-overview-v2 | 369 | 2026-12-10T06:29:36Z | Anonymous | 14 | 94073 | Matches adaptive |
| bioetl-dq-v2 | 255 | 2026-12-10T06:29:36Z | Anonymous | 10 | 61739 | Matches adaptive |
| bioetl-incident-v1 | 304 | 2026-12-10T06:29:36Z | Anonymous | 103 | 288148 | Matches adaptive |
| isFoa0z7k | 5 | 2026-12-09T15:32:18Z | admin | 13 | 19769 | Manual, no model in Git |
| UDdpyzz7z | 4 | 2026-12-09T16:12:28Z | admin | 15 | 33086 | Manual, no model in Git |
| rpfmFFz7z | 5 | 2026-12-09T18:51:34Z | admin | 13 | 13434 | Manual, no model in Git |

The five provisioned models match their adaptive Git files after
normalization. Compared with the standard profile, dashboards 1–4 differ in
panels, and dashboard 5 differs in panels and templating. Manual dashboards
6–8 have no corresponding Git projection at this revision.

The complete Incident Workspace export is one 288,148-byte response
containing 17 root panels and 86 nested panels. The legacy Prometheus export
contains 13 panels, of which IDs 3, 6 and 7 have an UNSUPPORTED title.
These counts apply to the captured exports and supersede the mixed-slice counts
for this baseline.

| Dashboard UID | Raw export SHA-256 | Normalized model SHA-256 | Adaptive Git file SHA-256 |
| --- | --- | --- | --- |
| bioetl-run-explorer-v1 | 5a0c6eb55e183e1e0b1b445b83457e9fd63ccbf0a60e772e5b330e4a216a8daf | 270de0479d57f303657776beffc5c04c4deafec45eeac63ab6aeaca8a67d76d5 | e963577a8c5657c26e7b54160389b5f522d6a6d9d634104ed0949e2e33b1ae57 |
| bioetl-control-plane-v1 | c5929d7fa8f2a4c3202301a4e39ad423297d1e9cf4a19e9535cd632ebf2f549b | f099cc6a0e2e4bb98032846b32dd2316e787f3f13f0e853686d306715c8d3622 | 5a2a5f9842f9b9f7464dbe3cd478859ad68f6196687e87a91dea8de664bc390d |
| bioetl-overview-v2 | fb49590f76e5addebab6ddd198f97dde19d1eb30b02448171bbeabad675434f4 | 5d4e32db273337e0e1093ce99fbc701cb8cbdedc922e814116c0fbbbb4c53b73 | 6957ef5c0a6bfaf5aaa5a529ac505904da7b84ef275efe5bbf3512d0d499aba6 |
| bioetl-dq-v2 | 87674535f67567b423e39a0d850b0f9079c3b5010f2c8ae0680606e4cba2d14f | 80ccd906c7cfe6e2de30c1c6aa6b33c0e4967b460cfda30da10230e69bddde8c | 51d9c5c48445f93794cf88de2d1a4954cea6d58e496003188e83c2138a835386 |
| bioetl-incident-v1 | 4126c90f3f99a203fe4a001bab9975bd85a0f0ef5126c68bff2c3c8bd29540b1 | 0f45cb0e971de7925eb4b264dec01a7a7017d8c12ecd49d0f2501ec10334d353 | 1037c646a7da99713608f25df127d108a6d607549016828051fdbeca696de218 |
| isFoa0z7k | 4e1b65b2eed8e634553cde0a7844916b00905e053da31ddb8bbd2b3a6ea5c6d2 | a75f14b58fc5b800acb6ff32b9ba30ad103defb50eb95d6987b55f53bef275d2 | — |
| UDdpyzz7z | 0c5b1d1d7c6812bba82b4e0750ee32f496a5f59418b2ea8d5915af5de434f4f4 | 662fdb2981fa26d0b33f66bc122074944cd0dbf83514de898792ad87e5e730ba | — |
| rpfmFFz7z | 34734fb02b85a6de35ab5eb02781e157e3e33989262c42fed3f1008ff5cda0f0 | 8067460e1b98054aecf76af6c7a0be54b824fd470e199700bdbcbf73f1c206bb | — |

Raw hashes cover exactly the API response bytes. The normalized hash covers
the dashboard object with top-level id, version, iteration and gnetId removed.
The current and options fields of query and datasource variables are excluded.
The remaining object is serialized as compact UTF-8 JSON with sorted keys.
The Git hash covers the file bytes at the recorded revision.

Full exports and the relative-path manifest are retained in the audit
worktree under reports/local/grafana-audit-14117/20261210T120457799793Z/.
Use this baseline for subsequent version and model comparisons. Keep raw
exports in the local evidence directory.

### R1-11 / #14108 — Home dashboard on login

Owner decision (GD-39): Grafana root / Home opens **№ 1 Run Explorer**
(`bioetl-run-explorer-v1`), not № 5 Incident Workspace.

| Surface | Value |
| --- | --- |
| Governed config | `docker-compose.monitoring.yml` → `GF_USERS_HOME_PAGE=/d/bioetl-run-explorer-v1` |
| Org/user prefs | Left unset; classic Grafana file provisioning has no `homeDashboardUID` |
| Locking test | `tests/integration/test_grafana_dashboard_provisioning.py::test_grafana_home_opens_the_provisioned_run_explorer` |

Incident remains the alert/suspect hop. Do not re-point instance home to
`bioetl-incident-v1` without a new owner decision.

### R1-12 / #14107 — `selected_run_id` / `selected_pipeline` on № 2 and № 5

Title numbering for the five provisioned boards: № 1 Run Explorer, № 2 Replay
Readiness (`bioetl-control-plane-v1`), № 3 Run Overview, № 4 Data Quality,
№ 5 Incident Workspace (`bioetl-incident-v1`). Live versions in the
2026-12-10T06:29:36Z slice were 229 / 247 / 369 / 255 / 304.

| Board | Decision | Basis |
| --- | --- | --- |
| № 2 Replay Readiness | не требуется | No Grafana `${selected_run_id}` / `${selected_pipeline}` consumers in panels, links, or drilldowns. The string `selected_run_id` in checkpoint JSONata is an HTTP response field, not a template variable. Cross-dashboard handoffs pass only visible `workflow` / `pipeline` / `run_type` / `run_id`. Phase 4.5 / `apply_phase4_dead_vars` keeps the pair dead on this UID. |
| № 5 Incident Workspace | не требуется | Zero references to the pair. Handoffs from № 1 / № 3 / № 4 use the same visible queryparams only. `selected_*` on № 3 / № 4 use `skipUrlSync=true`, so they are not URL-propagated. Phase 4.5 already dropped the unused pair. |

Do not reintroduce the pair on № 2 or № 5 without a new consumer contract.
Overview and Data Quality keep the hidden A2 resolves for artifact URLs.

### R1-19 / #14109 — Understand Run Scope / Reset filters on № 1

Panel `1` on `bioetl-run-explorer-v1` is the HTML scope banner
**Understand Run Scope**. Its visible control is the in-panel link
**Reset filters** (catalog reset to `var-workflow=.*`, `var-pipeline=.*`,
`var-run_type=.*`, `var-run_id=-`, empty `lookup_run_id`, keep
`${__url_time_range}`). There is no separate Grafana chrome button with that
label; the instruction and the UI element are the same anchor. Placement is
below panel `3010` (operator scrolls past the twenty-run catalog). Copy and
href semantics are locked by
`tests/integration/test_dashboard_selection_actions.py::test_run_explorer_has_explicit_header_reset`
and the provenance readability contract. Live dual-session UI render on a
monitoring host remains an ops follow-up when Docker/Grafana are unavailable
in the verifying environment (historical click PASS recorded 2026-11-11 in
`grafana/README.md`).

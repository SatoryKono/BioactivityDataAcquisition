______________________________________________________________________

Version: 1.0.0
Status: active
Class: published
Owner: BioETL Team
Last verified: '2026-09-08'

______________________________________________________________________

# Regression acceptance (#10185 / #10171)

Owner lane: dashboard operations. Type: operator guide. Retirement criterion:
superseded acceptance contract. This guide implements the current issue gates;
it does not redefine dashboard requirements or waive unavailable measurements.

The ordinary audit cycle reports semantic/render evidence only. Full RF-005
acceptance is a separate offline verification mode in the same command:

```bash
python -m scripts.ops run-grafana-audit-cycle \
  --acceptance-input reports/audit/grafana/CAPTURE/acceptance-input.json \
  --gate-output reports/audit/grafana/NEW-CAPTURE/release-gate.json
```

The output must be new. Final candidate must match checkout HEAD. Evidence from
before a squash or a changed runtime must be remeasured/rebound, not relabelled.
The verifier is
[`regression_acceptance.py`](../../../scripts/ops/observability/grafana/regression_acceptance.py).
Its receipts are reviewed assertions backed by hashed files; it is not a human
observer, a cryptographic reviewer signature, or an independent scientific reference.

## Input contract

`acceptance-input.json` contains full, distinct `baseline_ref` / `candidate_ref`,
`occurrence_id`, `time_range` (`from`/`to` in Unix milliseconds, `timezone=UTC`),
an explicit `variable_matrix`, `viewports` including 1366×768 and 900×768,
`baseline` and `artifacts`. Every descriptor is `{path, sha256}`, relative to the
bundle directory. Paths outside the bundle, absent files and hash mismatches fail.

The capture matrix (`python -m scripts.ops render-grafana-matrix`) and
`capture_acceptance.matrix_coverage` require the narrow first-screen profiles
`900x768-dark` and `900x768-light` (viewport capture only, both themes) in
addition to the existing 1366×768 / 1440×900 / 1920×1080 full and 1366×768
viewport/zoom groups. At 900×768 the assembler rejects a missing theme, a
missing shipped UID among the five portfolio dashboards, or page-level
horizontal overflow when `layoutGeometry` is present. Pass
`--dashboard-profile native|adaptive` through the matrix (default `native`).

The immutable baseline records `baseline_ref`, `approved_by`, `findings` and
`required_measurements`. Include F01–F20, all 28 G/T/O/R/P/D/I/E observations and
any additional applicable P0/P1 findings. Every finding preserves `id`, `severity`,
`acceptance_test`, `expected`, `comparison` and `tolerance` from the agreed baseline.
Unavailable original evidence is CANNOT_VERIFY; CLOSED child issues are not retests.

Artifact names are `provenance`, `layout`, `lineage`, `integrity`, `text_contrast`,
`graphics_contrast`, `color_only`, `semantic_parity`, `regression_search`,
`windows_full_profile`, `operator`, `findings`, and `new_regressions`.
Each artifact repeats candidate/occurrence/window/matrix/viewports and the five
portfolio `dashboard_uids` from `performance-budgets.yaml` `primary_uids`.
Each measurement inventory is `{checks: [...]}` with exact IDs and agreed
comparison/expected/tolerance. Candidate measurement rows add `actual`,
`reference` and `evidence` descriptors pointing to JSON evidence (which may index
screenshots or raw responses). The verifier calculates `eq`/`ge`/`le`; a claimed
PASS cannot substitute for measured values. Ordered comparisons allow no tolerance.
An empty inventory is NA only with baseline `na_reason` and `approved_by`, repeated
by the receipt; its percentage remains null. Missing measurements cannot use NA.

Finding receipts additionally contain `disposition`, `before` and `after` evidence
descriptors. Unproven FIXED, PARTIAL, NOT_FIXED and CANNOT_VERIFY block completion.
New-regression evidence includes `findings`, `reviewer` and `search_evidence`;
any new P0/P1 blocks release. Preserve secondary findings with their disposition.

Operator receipts follow [the operator protocol](usability-baseline-protocol.md).
The default `operator_acceptance_mode=HUMAN_USABILITY` retains human first attempts
and the human insight target. On 2026-09-08 the task owner explicitly accepted
AI-only scenario checks for #10167 and the operator component of #10185/#10171:
“Принять только AI-проверку сценариев”. This revision does not waive other gates.

For this scope set `operator_acceptance_mode=AI_SCENARIOS` and provide an
`operator_scope_decision` hashed descriptor. Its JSON must contain the exact
`candidate_ref`, `acceptance_mode=AI_SCENARIOS`, `human_usability_status=NOT_MEASURED`,
`task_count=21`, and nonempty `approved_by`, `approved_at`, `reason` fields recording
the owner decision. The operator receipt repeats `human_usability_status=NOT_MEASURED`.
All observations must be `AI_AGENT`, with null `first_correct_seconds`; human N is
zero. Every task needs a successful first recorded attempt, measured `elapsed_seconds`,
reviewer, answer, hashed answer-key and observation evidence, path, clicks,
interactions, diagnostic depth, back-navigation and context-loss count/disposition.
Tasks with `navigation_scenario: true` in
[operator-task-protocol.json](contracts/operator-task-protocol.json) additionally
require `destination_verified=true` and `return_verified=true` (do not infer this
from a `:Q3` suffix alone). The verifier loads the exact 21 `task_id` set from that
protocol and rejects retired UIDs / invalid `not_applicable` replacements.
Page-goal approval and the primary role remain required. AI elapsed time includes
tool/model latency and is descriptive; it cannot satisfy a human insight target.

## Rev.04 frame verification

Run the capture and verification commands in the rev.04 fixture README with
the pinned Chromium binary. Three complete sessions each produce 31 viewport
frames and seven full-page frames. The verifier requires a matching SHA-256
manifest, distinct capture sessions for the candidate commit, and zero RGBA
differences in all 114 comparisons. Keep the per-run reports, complete images
and difference frames in the evidence bundle. Missing reference frames and
invalid reference hashes block verification.

The offline fixture uses its embedded data and fonts. Its successful replay
establishes reference reproducibility. Native and Adaptive Viewer checks
cover live data, navigation, zoom and rollback in separate receipts. Changes
to the reviewed pictures require an explicit reference revision.

## Collection and publication

For matched captures pass paired `--range-from` / `--range-to` to the ordinary
audit cycle and `--no-render-filled-only`. Fixed values reach Prometheus evaluation,
dashboard macros and renderer URLs. Keep exact requests and raw responses alongside
independent reference/tolerance/classification receipts. Current-state Ops endpoints
that cannot replay an old window must be recorded as such, never as historical data.

The protected host workflow can verify a pre-staged immutable bundle under
`RUNNER_TEMP/bioetl-dashboard-acceptance/CAPTURE/acceptance-input.json` with its
`regression_acceptance` and `acceptance_capture` dispatch inputs. Evidence stays
outside the checkout so adding evidence does not change the candidate SHA it
attests. The capture ID permits only letters, digits, underscores and dashes;
the verifier checks that its candidate matches the clean checkout HEAD.
The workflow uploads that directory and the gate with
the existing seven-day retention. Check the resulting artifact URL and accessibility;
a local directory is not a published attachment. Keep all screenshots and original
audit sources referenced by receipt indexes in the uploaded directory.

For RF-006 retain a separate backlog retest register, Windows full-profile receipt
and dated closeout. Confirm check/main readiness, source identity, report bind,
expected Prometheus targets, original variable/error/narrow-width scenarios and
expanded lower groups. Query health is not historical telemetry completeness.
Do not reimplement closed children; repair only reproduced residual defects.

## Rev.04 viewport and row acceptance

Use the original rev.04 HTML and manifest under `tests/fixtures/grafana/rev04/`
for the application's physical layout. At 1366×768 and 100%, the Incident
Workspace sidebar is 203 px wide, the content begins at (221, 164), and the
ranked suspects and active alerts end at y=427 and y=619 respectively.
Record the compact navigation, single-column grid, and context wrapping
around 1170 px, 1050 px, and 880 px, including the pixel on either side.

Measure 1366×768, 1440×900, 1920×1080 and 2560×1440 in both themes at native
Chromium zoom of 100%, 125%, 150%, and 200%. Observe the actual content
viewport and browser zoom factor. Full viewport PNGs retain physical screen
dimensions. In the layout receipt identify which tests used populated
synthetic frames and which also verified live datasource responses.

Verify the provisioned Native layout against `contracts/layout-budgets.yaml`.
At 1366×768 and 100%, Overview panel 9002 displays all six domain rows in the
first window. Scroll to the lower Overview panel 9300 to verify its five
identity rows. The row limit and the first-window geometry stay separate.

## Active dashboards and service panels

Provision a Native and an Adaptive instance from the same clean revision
on distinct local URLs. Keep both isolated from the shared Grafana.
Set the same absolute time range and variables for each profile. Use an
empty output directory for every run.

```bash
python -m scripts.ops render-grafana-matrix \
  --matrix active --dashboard-profile both \
  --base-url "$NATIVE_URL" --adaptive-base-url "$ADAPTIVE_URL" \
  --range-from "$FROM_MS" --range-to "$TO_MS" --output-dir "$OUTPUT"
```

The active matrix captures seven models at 1366×768 in both themes at
100% and 200% actual tab zoom (56 captures). Use `--matrix active-extended`
for all four zoom levels across 1366×768, 1440×900, 1920×1080, 2560×1440
and 3840×2160 (560 captures). It verifies immutable files, the model
before, during and after each capture, and visible tiles for every child
panel. Inspect `capture_errors` and `covered_uids` in the matrix manifest.
A successful capture still needs separate layout and accessibility review.
The timing pilot covers selected panels only. RF-005 and operator header
v3 continue to use the five operator UIDs.

## Operator header v3 acceptance (#14704)

The integrated matrix is 320 base combinations: five shipped boards × Native
and Adaptive × dashboard-area widths 1280/1440/1920/2560 × browser zoom
100/125/150/200 × dark/light. Capture heights are 800/900/1080/1440. Each cell
records the actual CSS viewport, panel bounds, screenshot hash, overflow and
keyboard-focus evidence. Missing cells, missing measurements or a claimed PASS
without those fields fail closed.

```bash
python -m scripts.ops render-grafana-matrix \
  --matrix operator-header-v3 --dashboard-profile both \
  --base-url "$NATIVE_URL" --adaptive-base-url "$ADAPTIVE_URL" \
  --range-from <unix-ms> --range-to <unix-ms>
```

The v3 runner requests native Chromium tab zoom for every cell, including
100%. Record the measured integer CSS size (1707 × 960 at 2560 × 1440 and
150%) and the original physical PNG size. The navigation focus probe must
find a visible indicator inside the navigation panel. Keep client-side
model substitutions and synthetic data separate from deployed evidence.
Record `live_grafana` as `PASS`, `FAIL`, or `BLOCKED` with a reason for a
blocked check. Each unique combination needs a SHA-256 screenshot digest
and a successful focus measurement (`true` or an object with `status` set
to `PASS`). A complete list alone cannot establish live acceptance.

Dynamic cases sit beside the 320 base cells: available/stale/unavailable
catalog, Retry, no selection, long Run ID/Reason/label, existing verdicts,
source failure states, expanded/collapsed groups, and navigation/action URLs.
Prometheus-only notices and service dashboards stay outside this matrix and
must remain unchanged. Live Grafana evidence names the commit, Grafana and
plugin versions, profile and viewport. Blocked live checks stay `CANNOT_VERIFY`
and do not count as epic acceptance.

### Base matrix on the isolated Grafana 13.2.3 instances (#14879)

The [2026-12-20 receipt](evidence/operator-header-v3-14879.json) covers five
boards in each provisioned profile. Each board has 32 measurements per
profile. The browser recorder used the native zoom and navigation helpers.
It loaded each board once per theme and reused that page across viewport
sizes. Two additional CLI samples checked Run Overview. The screenshots
and raw query responses stay outside the repository.

On narrow screens, moving keyboard focus to navigation scrolls the status
table out of view. For each Overview cell the paired capture records all
five labels before focusing navigation. The main capture checks focus
and the bounds of the table cells after scrolling.

The refresh comparison used the same provisioned instances at 1440 × 900.
Only the browser response for the compact chrome module varied. Each pair
lists baseline first. The single observations include time spent waiting
for panels to settle. They cannot establish a latency trend. The base
matrix excludes dynamic scenario acceptance and production deployment.

To recheck completeness from the repository root, run

```bash
python -c "import json, pathlib; from scripts.ops.observability.grafana.regression_acceptance import evaluate_operator_header_acceptance as check; print(check(json.loads(pathlib.Path('docs/03-guides/dashboards/evidence/operator-header-v3-14879.json').read_bytes())))"
```

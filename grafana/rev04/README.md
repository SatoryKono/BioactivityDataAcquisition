# BioETL Grafana rev.04 · optional read-only pilot

This directory is **not provisioned** by the monitoring stack. The native and
adaptive dashboards remain authoritative. Use a disposable Grafana installation
with the normal dashboard provider. Do not edit a running deployment.

## Review

1. Check the Grafana build and active dashboard profile. The local checks used
   Grafana 13.2.3 (90ffed056f08) and Chromium 138.0.7204.0.
2. On a test stack, mount only index.html, workspace.css, Inter-400.woff,
   Inter-700.woff, OFL.txt, incident.mjs, views.mjs, services.mjs and data.mjs
   as a read-only directory under the Grafana static root at public/bioetl-rev04/.
   Anyone with the static URL can read these files. They contain no credentials,
   saved reports, backend addresses or demo responses. Keep the normal Grafana
   permission model for dashboard reads and data queries. Use the same origin.
3. Sign in as Viewer and open /public/bioetl-rev04/index.html?screen=5.
   Screen numbers 1–7 follow the dashboard menu. Select a run in the catalog
   for saved reports. For a deep link, pass var-workflow, var-pipeline,
   var-run_type and var-run_id separately. For example, use
   `?screen=1&var-workflow=%24__all&var-pipeline=%24__all&var-run_type=%24__all&var-run_id=-`.
   Time bounds support epoch milliseconds, now and relative s/m/h/d values.
4. The client reads the installed dashboard model and sends the allowed panel
   queries to Grafana. It does not call BioETL directly. Supply the existing
   prometheus and bioetl-ops-http data sources. An unavailable backend must
   be visible as an error. Check Retry in the network tab.
5. Inspect both themes, keyboard focus, the complete UUID, all four incident
   actions and Back. The two historical and saved drill-downs use native
   panels 2006 and 2101. Full lists are derived from the same responses as the
   summary. For existing panel details see routes.csv. Rows without viewPanel
   are containers. Use their numeric ID to identify the expandable section.
6. Unmount the directory. Confirm the static URL is gone and all seven original
   UIDs are still readable. No data migration or datasource edits are required.

## Tests and limitations

Run `node --test data.test.mjs` with Node 24. Regenerate the routing manifest
with `python ../../tests/fixtures/grafana/rev04/routes.py ../dashboards ../dashboards-adaptive` from this directory
and compare stdout with routes.csv. Do not replace a reference automatically.

For the repeatability and failure-state review, the fixture in
`tests/fixtures/grafana/rev04/scenarios/rev04.json` fixes the browser clock,
the locale, the selected ID and the report timestamp. Run `rev04_ops.py PORT`
from that directory and bind the disposable Infinity datasource to
`http://127.0.0.1:PORT`. Use the installed Native or Adaptive dashboard
models and a Viewer account. Run `node rev04-browser.cjs OUTPUT PROFILE`
with Playwright available and `V02_GRAFANA_URL`, `V02_GRAFANA_USER`,
`V02_GRAFANA_PASSWORD`, `V02_CHROMIUM` and `V06_FIXTURE_URL` set only
for that session. Set the two URLs to separate loopback ports. The browser
checks save screenshots and a JSON receipt containing statuses, timings and
the query count. Repeat for each profile. Mount the pilot files from step 2
only. The fixture HTTP server and browser checks remain in the test tree.

On Replay Readiness, the catalog assessment comes from the exact-ID lookup in
Run Explorer. The saved processing status, Trust and Run verdict come from the
selected-run response that supplies the exact replay checks. A missed checkpoint
can block replay while Trust remains OK. Inspect Trust focuses the saved
assessment and leaves the run selected.

In Run Overview, A is the selected run, and the comparison controls request B
independently. Compare only verified saved reports for the same pipeline,
report schema, run type and completed-run duration. The comparison uses
stage output counts in records. It matches stage IDs and displays a delta
only for a stage with both counts. Closing the comparison clears B and leaves
A selected.

In Data Quality, Silver stage output and ledger output remain visible separately.
The difference is available when both counts identify the selected run and
match on pipeline, time interval, unit and record population. The global alert links carry the period without the selected UUID.

Use installed Grafana data sources for the pilot. Production content, state
labels, navigation and graphs require separate visual acceptance against the
reviewed fixtures. Release approval is separate.


## Acceptance and rollback

Use a disposable Grafana installation for each full profile. Bind its Ops HTTP
and Prometheus datasources to reachable read-only sources for the seven-screen
matrix. Use the fixture server for fault, timeout and recovery scenarios.
Check out the candidate commit before collecting Viewer evidence. The receipt
records the commit, Grafana version, and expected and observed SHA-256 values
for every provisioned model and each pilot asset. It checks them before and
after the viewport or rollback run. Dashboard normalization discards only root
database `id` and provisioning `version`. A model or asset mismatch fails
the command. Keep the Native and Adaptive models available at their original
UIDs.

Run `rev04-acceptance.cjs PROFILE [smoke|rollback]` from the fixture directory
with the pilot URL and Viewer settings described above. The harness prints
the path of its new evidence directory under the system temporary directory.
It reads candidate objects with the system Git installation
(`/usr/bin/git` or Git for Windows under `C:/Program Files/Git`). Pass `V09_RUN_ID`,
`V09_PIPELINE`, `V09_WORKFLOW`, `V09_RUN_TYPE` and `V09_NOW` for a verified
saved run with Data Quality OK and Run verdict WARN. The matrix produces 224
viewport records per profile across the seven screens, two themes,
four viewport sizes and four genuine browser zoom levels. It saves
heights, physical PNG dimensions, response codes and image SHA-256.
The optional `smoke` argument limits the same test to the smallest viewport at 100%.

For rollback, remove the disposable static mount and run the same command
with the optional `rollback` argument. Require 404 for every pilot asset and
a successful Viewer navigation to each of the seven original dashboards. Restore the mount on the disposable stack and verify that the
pilot opens again. This procedure uses a staged candidate. The owner
records a separate publication decision after reviewing the evidence.

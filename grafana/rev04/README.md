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

The pilot is an independent implementation. It has no offline fallback. Never
use the prototype or serve tests/fixtures from this mount. Report comparisons
are deliberately unavailable without matching schema, interval and units.
Production content, state labels, navigation and graphs require separate visual
acceptance against the reviewed fixtures. The pilot is not release approval.

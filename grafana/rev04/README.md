# Incident Workspace pilot

Opt in on an isolated Grafana 13.2.3 installation by placing index.html,
workspace.css, incident.mjs, data.mjs, the two Inter font files and OFL.txt
under the Grafana public/bioetl-rev04/ directory. Serve the page from the
same origin as the instance. The source contains no credentials or fixture
responses, and the default monitoring stack does not mount this directory.

Sign in as a Viewer and open /public/bioetl-rev04/index.html?screen=5.
Native and Adaptive both use the installed Incident Workspace model. The
summary reads only panel 9401 and the two shared donors, 2010 and 2005. The
expanded lists reuse their results. Alert history and selected-run evidence
open the native panels 2006 and 2101 with the available context. The other
menu items go directly to the existing Grafana dashboards.

Remove the pilot directory from the isolated Grafana public path to roll
back. The seven installed native routes and their provisioning stay in place.
Use the reference PNGs and capture metadata in tests/fixtures/grafana/rev04/
for comparison. The byte-for-byte fixture and its offline data stay outside
the Grafana server.

Run `node --test grafana/rev04/data.test.mjs` to verify the request and native
route contracts. Compare the pilot at 1366×768 and repeat the action test
with native browser zoom at 200%. Verify both dashboard profiles and keep
test data and screenshots independent of deployment approval.

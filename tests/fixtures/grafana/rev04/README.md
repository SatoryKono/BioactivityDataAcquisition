# Grafana rev.04 visual contract

The HTML is a local test fixture with embedded Inter and its OFL notice.
Never serve it as a production route or use its data to answer live queries.
The Viewer role in capture.json is the target role for Grafana. The offline
sample itself does not authenticate. Keep DEMO and Offline in fixture mode.
A production view with different labels requires a separately reviewed baseline.

Use capture.json for navigation. Start each frame from a clean context with
100% zoom. Append the route to the HTML filename, toggle Light once for light
frames, wait for document.fonts.ready and stable content, move the cursor to
(0, 0), and disable animation. Capture the entire viewport or full page as
specified. Never crop or mask differences. The 14 default frames, 17 states
and seven long pages have immutable hashes in manifest.json. Review any
replacement alongside the prior image and its reason in a pull request.

From this directory, using Python 3 and Pillow, run
`python compare_png.py reference candidate` for each of three independent
captures. Require 38 PASS results per run with zero RGBA differences.
A self-comparison only checks the harness. Verify live selection, permissions,
navigation and error recovery independently. The native dashboards remain
the rollback path. No plugin or provisioner loads this directory.

# Grafana rev.04 visual contract

The HTML is a local test fixture with embedded Inter and its OFL notice.
Never serve it as a production route or use its data to answer live queries.
The Viewer role in capture.json is the target role for Grafana. The offline
sample itself does not authenticate. Keep DEMO and Offline in fixture mode.
A production view with different labels requires a separately reviewed baseline.

Use capture.json for navigation. Start each pass in a fresh context at
100% zoom. Append the route to the HTML filename. For light frames, activate
the theme control without scrolling away from the routed section. Wait for
document.fonts.ready and stable content, move the cursor to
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

Reproduction note: use one fresh browser per complete run. In manifest order,
navigate the same tab via about:blank before every viewport frame. Wait for
fonts before selecting the theme and again before capture. Take each full
page immediately after its matching dark viewport, without reloading.
A browser restart per individual image changes glyph rasterization in this
Chromium build. Run three independent browser sessions and retain failures.

Use Node with Playwright and the pinned Chromium headless shell. Run
`node capture_triplet.cjs BROWSER NEW_CAPTURE_DIR` from this directory.
The launcher reads the commit with `/usr/bin/git` on Unix or
`C:/Program Files/Git/cmd/git.exe` on Windows. For a custom Git installation
or a container without Git, first run
`git diff --exit-code HEAD -- tests/fixtures/grafana/rev04`
on the host and pass the full `git rev-parse HEAD`
value as the third argument. Mount the verified fixtures read-only. The receipt
records whether the host supplied the commit. Chromium uses DejaVu Sans Mono
for the generic fixed font alongside embedded Inter. On Linux the runner
checks and records the font file SHA-256. The browser and font lookup use
`fontconfig-rev04.conf` to request grayscale antialiasing and slight hinting.
The launcher passes this configuration to the child processes only. The
verifier checks its SHA-256 for every offline Linux session. The qualified
environment is Debian
GNU/Linux 13 (trixie) amd64 with Chrome for Testing 138.0.7204.0 and
DejaVu Sans Mono 2.37. Keep scrollbars hidden and GPU rendering disabled
for the reference replay.

The runner renders each of the three passes from a fresh browser process,
with the fixed fixture clock, 1366×768 viewport, DPR 1 and 100% zoom.
Each capture receipt records the Git SHA, browser version and binary hash,
OS release, architecture, role, route, theme and SHA-256 of every frame.
The outline in capture.json preserves the reviewed order for viewport and
full-page pairs.

Run `python verify_triplet.py CAPTURE_DIR/capture-1 CAPTURE_DIR/capture-2 CAPTURE_DIR/capture-3 --output EVIDENCE --commit SHA --profile offline-reference`.
Supply a new evidence directory. The gate checks the capture receipts and
requires 114 identical complete RGBA frames. JSON reports record the differing
pixel count and half-open bounding box. Full-size difference PNGs mark changed
pixels in white. Retain the independent capture directories and the reviewed
reference images with the reports.

The offline-reference profile renders the approved mockup with its embedded
data and fonts. Its intended role is Viewer and it has no authenticated user.
Run the Native and Adaptive live tests separately. A matching mockup replay
establishes reproducibility of the fixture. Live application acceptance uses
an authenticated session and its own reviewed baseline.

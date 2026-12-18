# Header v3 pixel parity gate

Tracking: #14698, #14703, #14704. This branch does not yet establish visual parity.

The approved chat mockups are SVG illustrations, not captured Grafana pixels.
Freeze independent reference PNGs for the five operator dashboards before comparing.
Use the same fixture values, browser build, fonts, device pixel ratio, CSS viewport,
zoom, theme and crop rectangle for the reference and actual capture. Record these
parameters and Grafana/plugin versions alongside the manifest. Never replace a
reference with an actual capture to make the test pass.

The strict comparator accepts a JSON manifest with a captures array. Each entry
contains dashboard (run-explorer, replay-readiness, run-overview, data-quality,
incident-workspace), profile (native/adaptive), theme (dark/light), width
(1280/1440/1920/2560), zoom (100/125/150/200), reference and actual (relative PNG
paths). All 320 cases are required. No resize, masking or tolerance is allowed.
Dynamic state coverage and functional acceptance remain separate gates.

Run from repository root:

```bash
python -m scripts.ops.observability.grafana.compare_header_pixels manifest.json
```

Current blockers: no authorized live/test Grafana instance or Docker runtime in
the editing environment; no frozen filled-reference PNG matrix. Do not close
the epic based on this comparator alone. Preserve data semantics and canonical
generation; do not hardcode fixture values into shipped dashboards.

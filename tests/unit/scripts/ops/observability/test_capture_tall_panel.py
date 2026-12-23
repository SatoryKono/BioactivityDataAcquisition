"""Tall native-zoom panel capture must follow the document scroller."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from scripts.ops.observability.grafana import rerender_grafana_screenshots as rerender

pytestmark = pytest.mark.unit

_CAPTURE = (
    Path(__file__).resolve().parents[5]
    / "scripts/ops/observability/grafana/capture_tall_panel.cjs"
)


def test_tall_panel_capture_uses_viewport_when_document_element_scrolls(tmp_path):
    node = rerender._resolve_node_executable()
    if node is None:
        pytest.skip("Node.js is unavailable")
    env = os.environ.copy()
    rerender._apply_playwright_runtime_env(env)
    probe = subprocess.run(
        [node, "-e", "require.resolve('playwright')"],
        capture_output=True,
        env=env,
        timeout=15,
        check=False,
    )
    if probe.returncode:
        pytest.skip("Playwright runtime is unavailable")
    page = tmp_path / "tall.html"
    page.write_text(
        """<!doctype html>
<html><head><style>
  html, body { margin: 0; }
  body { overflow: auto; }
  #panel { width: 400px; height: 1132px; background: #123; color: #fff; }
</style></head>
<body><div id="panel" data-viz-panel-key="panel-3010">catalog</div></body></html>
""",
        encoding="utf-8",
    )
    output = tmp_path / "panel.png"
    program = r"""
const { chromium } = require('playwright');
const { captureTallPanel } = require(process.argv[1]);
const pagePath = process.argv[2];
const output = process.argv[3];
(async () => {
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 900, height: 768 } });
  const page = await context.newPage();
  await page.goto('file://' + pagePath);
  await page.evaluate(() => {
    document.documentElement.scrollTop = 438;
    document.body.scrollTop = 0;
  });
  const element = page.locator('#panel');
  const bytes = await captureTallPanel(page, element, { path: output, timeout: 15000 },
    async (_page, options) => {
      const clip = options.clip;
      if (!clip || clip.height <= 0) throw new Error('empty clip');
      return page.screenshot({ path: options.path, clip, animations: 'disabled' });
    });
  if (!bytes.viewportTiles || bytes.viewportTiles.length < 2) {
    throw new Error('tall panel was not captured in visible tiles');
  }
  await browser.close();
})().catch((error) => { console.error(error); process.exit(1); });
"""
    result = subprocess.run(
        [node, "-e", program, str(_CAPTURE), str(page), str(output)],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert output.is_file() and output.stat().st_size > 0

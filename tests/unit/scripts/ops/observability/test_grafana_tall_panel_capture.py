"""Tall Grafana panels must capture when the document root scrolls."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from scripts.ops.observability.grafana import rerender_grafana_screenshots as rerender

pytestmark = pytest.mark.unit

_HELPER = Path("scripts/ops/observability/grafana/capture_tall_panel.cjs").resolve()


@pytest.fixture(scope="module")
def browser_runtime() -> tuple[str, dict[str, str]]:
    node = rerender._resolve_node_executable()
    if node is None:
        pytest.skip("Tall-panel capture requires Node.js")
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
        pytest.skip("Tall-panel capture requires the optional Playwright runtime")
    return str(node), env


def test_tall_panel_capture_uses_document_scroll_and_ignores_sticky_footer(
    browser_runtime: tuple[str, dict[str, str]], tmp_path: Path
) -> None:
    """BODY overflow with HTML scrolling must not collapse a tall panel tile."""
    node, env = browser_runtime
    program = r"""
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const {captureTallPanel} = require(process.argv[1]);
const out = process.argv[2];

(async () => {
  const executablePath = process.env.PLAYWRIGHT_EXECUTABLE_PATH || undefined;
  const browser = await chromium.launch({headless: true, executablePath});
  try {
    const context = await browser.newContext({viewport: {width: 1366, height: 768}});
    const page = await context.newPage();
    await page.goto(
      'data:text/html;charset=utf-8,' + encodeURIComponent(`<!DOCTYPE html>
      <html><head><style>
        html, body { margin: 0; height: 100%; }
        body { overflow: auto; }
        .chrome { position: sticky; top: 0; height: 40px; width: 100%; background: #111; }
        .spacer { height: 220px; }
        #panel { height: 1132px; width: 1200px; background: linear-gradient(#246, #8ad); }
        .footer { position: sticky; bottom: 0; height: 30px; width: 100%; background: #ddd; }
      </style></head><body>
        <div class="chrome">chrome</div>
        <div class="spacer"></div>
        <div id="panel" data-viz-panel-key="panel-3010"></div>
        <div class="footer">Powered by</div>
      </body></html>`)
    );
    const panel = page.locator('#panel');
    await panel.evaluate(el => el.scrollIntoView({block: 'center', inline: 'nearest'}));
    const metrics = await page.evaluate(() => {
      const root = document.scrollingElement;
      return {
        bodyOverflow: getComputedStyle(document.body).overflowY,
        rootTag: root && root.tagName,
        rootScrolls: Boolean(root && root.scrollHeight > root.clientHeight + 2),
        bodyScrollTop: document.body.scrollTop,
        rootScrollTop: root ? root.scrollTop : 0,
      };
    });
    assert.equal(metrics.bodyOverflow, 'auto');
    assert.equal(metrics.rootTag, 'HTML');
    assert.equal(metrics.rootScrolls, true);
    assert.equal(metrics.bodyScrollTop, 0);
    assert.ok(metrics.rootScrollTop > 0);
    const bytes = await captureTallPanel(page, panel, {path: out}, async (page, options) =>
      page.screenshot({path: options.path, clip: options.clip, animations: 'disabled'})
    );
    const box = await panel.boundingBox();
    assert.ok(box);
    assert.equal(bytes.readUInt32BE(16), Math.round(box.width));
    assert.equal(bytes.readUInt32BE(20), Math.round(box.height));
    assert.ok(bytes.viewportTiles.length >= 2);
    const covered = bytes.viewportTiles.at(-1).offset + bytes.viewportTiles.at(-1).cssHeight;
    assert.ok(covered >= box.height - 1);
    console.log(JSON.stringify({
      width: bytes.readUInt32BE(16),
      height: bytes.readUInt32BE(20),
      tiles: bytes.viewportTiles.length,
      rootTag: metrics.rootTag,
      bodyScrollTop: metrics.bodyScrollTop,
      rootScrollTop: metrics.rootScrollTop,
    }));
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exit(1);
});
"""
    result = subprocess.run(
        [node, "-e", program, str(_HELPER), str(tmp_path / "panel-3010.png")],
        check=False,
        capture_output=True,
        text=True,
        cwd=Path.cwd(),
        timeout=60,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    proof = json.loads(result.stdout.strip().splitlines()[-1])
    assert proof["height"] == 1132
    assert proof["tiles"] >= 2
    assert (tmp_path / "panel-3010.png").is_file()

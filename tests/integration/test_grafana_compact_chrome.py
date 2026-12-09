"""Exercise the compact navigation stylesheet against Grafana's layout hooks."""

import os
import subprocess
from pathlib import Path

import pytest

from scripts.ops.observability.grafana import rerender_grafana_screenshots as rerender

pytestmark = pytest.mark.integration


_PLUGIN = Path("grafana/plugins/bioetl-compactchrome-app/module.js")


def test_open_navigation_keeps_the_dashboard_in_the_compact_viewport() -> None:
    node = rerender._resolve_node_executable()
    if node is None:
        pytest.skip("Browser integration requires Node.js")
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
        pytest.skip("Browser integration requires the optional Playwright runtime")

    program = """
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {chromium} = require('playwright');
const source = readFileSync(process.argv[1], 'utf8');

(async () => {
  const executablePath = process.env.PLAYWRIGHT_EXECUTABLE_PATH || undefined;
  const browser = await chromium.launch({headless: true, executablePath});
  try {
    const menuId = 'data-testid navigation mega-menu';
    const page = await browser.newPage({viewport: {width: 640, height: 360}});
    await page.setContent(`
      <style>
        body { margin: 0; }
        main { width: 100%; }
        nav { position: fixed; inset: 48px 0 0; }
      </style>
      <main id="pageContent"><h2>Selected run</h2></main>
      <nav data-testid="${menuId}">Navigation</nav>
    `);
    await page.addScriptTag({content: [
      '(function (define) {', source, '})((deps, factory) => {',
      'const locationService = {',
      "  getLocation: () => ({pathname: '/d/bioetl-overview-v2/run'}),",
      '  getLocationObservable: () => ({subscribe: set => { window.navigate = set; }}),',
      '};',
      'factory({AppPlugin: class {}}, {locationService}).plugin.init();',
      '});',
    ].join(String.fromCharCode(10))});

    const menu = page.getByTestId(menuId);
    const answer = page.locator('#pageContent');
    const menuBox = await menu.boundingBox();
    const pageBox = await answer.boundingBox();
    assert.equal(menuBox.x + menuBox.width, 640);
    assert.ok(menuBox.width < 320);
    assert.equal(pageBox.x + pageBox.width, menuBox.x);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 640);

    await menu.evaluate(element => element.remove());
    assert.equal((await answer.boundingBox()).width, 640);

    await page.evaluate(() => window.navigate({pathname: '/d/bioetl-overview-v2-copy'}));
    assert.equal(await page.locator('html.bioetl-compact-dashboard').count(), 0);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    completed = subprocess.run(
        [node, "-e", program, str(_PLUGIN.resolve())],
        capture_output=True,
        env=env,
        timeout=60,
        check=False,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr

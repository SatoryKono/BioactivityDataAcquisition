"""Exercise the compact navigation stylesheet against Grafana's layout hooks."""

import os
import subprocess
from pathlib import Path

import pytest

from scripts.ops.observability.grafana import rerender_grafana_screenshots as rerender

pytestmark = pytest.mark.integration


_PLUGIN = Path("grafana/plugins/bioetl-compactchrome-app/module.js")


@pytest.fixture(scope="module")
def browser_runtime() -> tuple[str, dict[str, str]]:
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
    return str(node), env


def test_open_navigation_keeps_the_dashboard_in_the_compact_viewport(browser_runtime):
    node, env = browser_runtime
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

    const models = readFileSync("grafana/dashboards/bioetl-run-explorer-v1.json", "utf8");
    const nav = JSON.parse(models).panels.find(panel => panel.id === 1000).options.content;
    const redraw = () => page.evaluate(html => {
      const box = document.createElement("div");
      box.innerHTML = html;
      for (const el of box.querySelectorAll("*")) {
        for (const attr of ["role", "aria-label", "aria-current", "title"]) {
          if (el.matches("span.bioetl-nav-current") || attr !== "title") {
            el.removeAttribute(attr);
          }
        }
      }
      document.getElementById("pageContent").replaceChildren(box);
    }, nav);
    for (let draw = 0; draw < 2; draw++) {
      await redraw();
      const bus = page.getByRole("navigation", { name: "BioETL dashboards" });
      const current = bus.locator('[aria-current="page"]');
      // WAI-ARIA 1.2: span.bioetl-nav-current has implicit role generic (Naming Prohibited).
      assert.equal(await current.getAttribute("aria-label"), null);
      assert.equal(await current.getAttribute("title"), "1. Run Explorer");
      assert.equal(await current.getAttribute("role"), null);
      assert.equal(await current.getAttribute("href"), null);
      assert.deepEqual(await bus.locator("a.bioetl-nav-link").evaluateAll(
        links => links.map(link => link.getAttribute("aria-label"))
      ), ["2. Replay Readiness", "3. Run Overview", "4. Data Quality", "5. Incident Workspace"]);
      // Decorative ::before markers must not leak into the accessibility tree.
      const session = await page.context().newCDPSession(page);
      const {nodes} = await session.send("Accessibility.getFullAXTree");
      await session.detach();
      assert.ok(nodes.some(n => n.role?.value === "link" && n.name?.value === "2. Replay Readiness"),
        "navigation links missing from Chromium accessibility tree");
      const a11yTree = JSON.stringify(nodes);
      assert.ok(!a11yTree.includes("●"), "decorative current dot leaked to a11y tree");
      assert.ok(!a11yTree.includes("↺"), "decorative reset glyph leaked to a11y tree");

      const statusEl = bus.getByRole("status");
      assert.equal(await statusEl.count(), 1);
      assert.ok((await statusEl.getAttribute("aria-label") || "").length > 0);
      assert.equal(await bus.getByRole("link", {name:"Retry catalog"}).count(), 1);
      // Verify live catalog state classification, CHECK UNAVAILABLE, and aria-label sync
      for (const [sample, title, expectedState, expectedAria] of [
        ["FRESH", "Catalog fresh", "fresh", "Catalog fresh"],
        ["STALE · 2026-12-15 10:12 UTC", "Catalog stale since 2026-12-15 10:12 UTC", "stale", "Catalog stale since 2026-12-15 10:12 UTC"],
        ["UNAVAILABLE", "Catalog unavailable", "error", "Catalog unavailable"],
        ["CHECK UNAVAILABLE", "${selector_catalog_availability:raw}", "error", "CHECK UNAVAILABLE"],
        ["N/A", "", "neutral", "N/A"],
      ]) {
        await statusEl.evaluate((el, payload) => {
          el.textContent = payload.sample;
          if (payload.title) el.setAttribute("title", payload.title);
          else el.removeAttribute("title");
        }, {sample, title});
        assert.equal(await statusEl.getAttribute("data-catalog-state"), expectedState, sample);
        assert.equal(await statusEl.getAttribute("aria-label"), expectedAria, sample);
      }
      assert.ok(["light", "dark"].includes(
        await page.evaluate(() => document.documentElement.dataset.bioetlTheme || "")
      ));
    }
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

    // Grafana gives panel 9603 a single 36px row even for the nested status table.
    const readback = await page.evaluate(() => {
      const rows = [
        [["Processing", "SELECT RUN"], ["Parent workflow", "UNKNOWN"]],
        [["Trust", "SELECT RUN"], ["Overall verdict", "SELECT RUN"]],
        [["Reason", "Choose a Run ID"]],
      ];
      const panel = document.createElement("div");
      panel.dataset.vizPanelKey = "panel-9603";
      const body = rows.map(row => "<tr>" + row.map(([label, value]) =>
        '<td colspan="' + (row.length === 1 ? 2 : 1) + '"><strong>' + label +
        '</strong><br>' + value + '</td>').join("") + "</tr>").join("");
      panel.innerHTML = '<div role="grid" style="display:grid;grid-template-rows:0 36px;width:482px;height:94px;font:14px/22px Arial">' +
        '<div role="gridcell" style="grid-row:2;display:flex;align-items:center;overflow:clip">' +
        '<a><div class="markdown-container"><table><tbody>' + body + '</tbody></table></div></a></div></div>';
      document.body.append(panel);
      const box = panel.querySelector('[role="gridcell"]');
      const bounds = box.getBoundingClientRect();
      const visible = [...panel.querySelectorAll('td')].filter(td => {
        const r = td.getBoundingClientRect();
        return r.top >= bounds.top && r.bottom <= bounds.bottom &&
          r.left >= bounds.left && r.right <= bounds.right;
      }).length;
      panel.dataset.vizPanelKey = "panel-9602";
      const unrelatedHeight = box.getBoundingClientRect().height;
      panel.remove();
      return {visible, unrelatedHeight};
    });
    assert.deepEqual(readback, {visible: 5, unrelatedHeight: 36});

    await page.evaluate(() => window.navigate({pathname: '/d/bioetl-overview-v2-copy'}));
    assert.equal(await page.locator('html.bioetl-compact-dashboard').count(), 0);
    await redraw();
    assert.equal(await page.locator('.bioetl-nav [aria-current]').count(), 0);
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


def test_catalog_text_and_keyboard_retry_fit_each_clip_ancestor(browser_runtime):
    """#14370: exercise the live capture gate at all scales, themes, and with compactchrome plugin."""
    node, env = browser_runtime
    program = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const {chromium} = require("playwright");
const renderer = require("./scripts/ops/observability/grafana/rerender_grafana_screenshots.cjs");
const pluginSource = fs.readFileSync(process.argv[1], "utf8");
const models = ["dashboards", "dashboards-adaptive"].flatMap(profile =>
  fs.readdirSync("grafana/" + profile).filter(name => /^bioetl-.*\.json$/.test(name))
    .map(name => JSON.parse(fs.readFileSync("grafana/" + profile + "/" + name, "utf8"))));
assert.equal(models.length, 10);
const expectedCatalogStates = [
  ["FRESH", "fresh"],
  ["N/A", "neutral"],
  ["UNAVAILABLE", "error"],
  ["CHECK UNAVAILABLE", "error"],
  ["STALE · 2026-12-15 10:12 UTC", "stale"],
];
(async () => {
  const browser = await chromium.launch({headless:true,
    executablePath:process.env.PLAYWRIGHT_EXECUTABLE_PATH || undefined});
  try {
    for (const colorScheme of ["light", "dark"]) for (const dashboardWidth of [1280, 1366, 1440, 1920, 2560]) for (const zoom of [100, 125, 150, 200]) {
      const viewport = renderer.layoutViewportForZoom({width:dashboardWidth, height:768}, zoom);
      const page = await browser.newPage({viewport, deviceScaleFactor:zoom/100, colorScheme});
      // Panel 1000 content box with the standard Grafana chrome and menu.
      // Unified Top Command Rail v4 spans all 24 columns at h=2 (54px content box):
      // single row on desktop (100% zoom), clean two-row wrap at 200% zoom.
      // 1366 keeps the historical 930/567 probe; other widths scale that ratio.
      const width = zoom === 100
        ? Math.round(viewport.width * 930 / 1366)
        : Math.round(viewport.width * 567 / 683);
      const bodyClass = colorScheme === "light" ? "theme-light" : "theme-dark";
      await page.setContent('<style>html{color-scheme:light dark}body{margin:0}</style>' +
        '<div data-panelid="1000" style="height:54px;width:' + width + 'px;overflow:hidden"></div>' +
        '<div style="position:absolute;top:0;left:' + (width-100) +
        'px;width:100px;height:25px;background:gray">Toolbar</div>');
      await page.evaluate(cls => { document.body.className = cls; }, bodyClass);
      await page.addScriptTag({content: [
        '(function (define) {', pluginSource, '})((deps, factory) => {',
        'const locationService = {',
        "  getLocation: () => ({pathname: '/d/bioetl-overview-v2/3-run-overview'}),",
        '  getLocationObservable: () => ({subscribe: () => {}}),',
        '};',
        'factory({AppPlugin: class {}}, {locationService}).plugin.init();',
        '});',
      ].join(String.fromCharCode(10))});
      assert.equal(
        await page.evaluate(() => document.documentElement.dataset.bioetlTheme),
        colorScheme,
      );
      await page.evaluate(
        "globalThis.__bioetlProbeEllipsis=(" + renderer.probeEllipsis + ");" +
        "globalThis.__bioetlValidateNav=(" + renderer.navigationValidationFromDom + ");"
      );
      for (const model of models) {
        const {navigationHtml:html} = renderer.dashboardEntryFromPayload(model);
        const stateChecks = await page.evaluate(async ({html, states}) => {
          const panel = document.querySelector("[data-panelid]");
          panel.innerHTML = html;
          // Grafana drops these declarations on the shipped text panel.
          // Chromium serializes flex:1 1 0 as "1 1 0px", so match prefix.
          for (const el of panel.querySelectorAll("[style]")) {
            el.style.removeProperty("white-space");
            el.style.removeProperty("overflow");
            if (el.style.flex && el.style.flex.startsWith("1 1 0")) el.style.removeProperty("flex");
          }
          for (const el of panel.querySelectorAll("*")) {
            for (const attr of ["role", "aria-label", "aria-current"]) el.removeAttribute(attr);
          }
          await Promise.resolve();
          const statusEl = panel.querySelector(".bioetl-run-catalog-status");
          const retry = panel.querySelector(".bioetl-run-catalog-retry");
          const out = [];
          for (const [state, expectedCatalogState] of states) {
            statusEl.textContent = state;
            statusEl.setAttribute("title", state);
            await Promise.resolve();
            retry.focus();
            const anchorsClickable = Array.from(panel.querySelectorAll(".bioetl-nav a")).every(el => {
              const r = el.getBoundingClientRect();
              return [r.left + 2, r.right - 2].every(x =>
                document.elementFromPoint(x, r.top + r.height / 2) === el);
            });
            const result = globalThis.__bioetlValidateNav({expectedNavigationHtml: html});
            out.push({
              state,
              expectedCatalogState,
              actualCatalogState: statusEl.getAttribute("data-catalog-state"),
              actualAriaLabel: statusEl.getAttribute("aria-label"),
              anchorsClickable,
              result,
            });
          }
          return out;
        }, {html, states: expectedCatalogStates});
        for (const item of stateChecks) {
          const context = JSON.stringify({
            uid: model.uid, colorScheme, dashboardWidth, zoom, ...item,
          });
          assert.equal(item.actualCatalogState, item.expectedCatalogState, context);
          assert.equal(item.actualAriaLabel, item.state, context);
          assert.equal(item.anchorsClickable, true, context);
          assert.equal(item.result.catalogVisible, true, context);
          assert.equal(item.result.status, "ok", context);
        }
        const retry = page.locator(".bioetl-run-catalog-retry");
        await page.locator("a.bioetl-nav-link").last().focus();
        await page.keyboard.press("Tab");
        assert.ok(await retry.evaluate(el => el === document.activeElement));
        // Verify :focus-visible outline uses the adaptive theme token, not hardcoded #0284c7.
        const focusStyle = await retry.evaluate(el => {
          const cs = getComputedStyle(el);
          return {outlineColor: cs.outlineColor, outlineStyle: cs.outlineStyle};
        });
        assert.equal(focusStyle.outlineStyle, "solid");
        assert.equal(
          focusStyle.outlineColor,
          colorScheme === "light" ? "rgb(15, 23, 42)" : "rgb(56, 189, 248)",
          JSON.stringify({colorScheme, focusStyle}),
        );
        await retry.evaluate(el => {
          window.activated = null;
          el.addEventListener("click", e => {
            e.preventDefault(); window.activated = el.getAttribute("href");
          }, {once:true});
        });
        await page.keyboard.press("Enter");
        assert.equal(await page.evaluate(() => window.activated), await retry.getAttribute("href"));
        // The outer scroll measurements still pass when a nested box clips Retry.
        const clipped = await page.evaluate(expectedNavigationHtml => {
          const el = document.querySelector(".bioetl-run-catalog-retry");
          const clip = document.createElement("span");
          clip.style.cssText = "height:8px;overflow:hidden;align-self:center";
          el.replaceWith(clip);
          clip.append(el);
          return globalThis.__bioetlValidateNav({expectedNavigationHtml});
        }, html);
        assert.equal(clipped.busFits, true);
        assert.equal(clipped.catalogVisible, false);
        assert.equal(clipped.status, "error");
      }
      await page.close();
    }
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    completed = subprocess.run(
        [node, "-e", program, str(_PLUGIN.resolve())],
        capture_output=True,
        env=env,
        timeout=180,
        check=False,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr


def test_native_period_clock_wraps_without_covering_panel_action(browser_runtime):
    node, env = browser_runtime
    program = """
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {chromium} = require('playwright');
const source = readFileSync(process.argv[1], 'utf8');
(async () => {
  const browser = await chromium.launch({
    headless: true, executablePath: process.env.PLAYWRIGHT_EXECUTABLE_PATH || undefined,
  });
  try {
    for (const colorScheme of ['light','dark']) {
      const page = await browser.newPage({colorScheme});
      await page.setContent('<style>section{display:flex;width:290px;align-items:flex-start;gap:6px}'
        + 'h2{font:14px Arial;min-width:0;margin:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}'
        + 'a{flex:none}</style>'
        + '<section data-testid="Panel header"><h2 title="Monitor Telemetry · Period End · 2026-12-14 22:00 UTC+03:00">'
        + 'Monitor Telemetry · Period End · 2026-12-14 22:00 UTC+03:00</h2><a href="#evidence">Open evidence</a></section>');
      await page.addScriptTag({content: [
        '(function (define) {', source, '})((deps,factory)=>{',
        'factory({AppPlugin: class {}}, {locationService: {',
        'getLocation:()=>({pathname:"/d/bioetl-incident-v1/5-incident-workspace"}),',
        'getLocationObservable:()=>({subscribe:()=>{}})}}).plugin.init();',
        '});',
      ].join(String.fromCharCode(10))});
      const coords = await page.locator('h2').evaluate(el=>{
        const r=el.getBoundingClientRect(), range=document.createRange();
        range.selectNodeContents(el);
        return {height:r.height, right:r.right,text:[...range.getClientRects()].every(x=>x.right<=r.right+1)};
      });
      assert.ok(coords.height >= 30);
      assert.ok(coords.text);
      const link = page.getByRole('link', {name:'Open evidence'});
      assert.ok(coords.right <= (await link.boundingBox()).x);
      await link.focus();
      await page.keyboard.press('Enter');
      assert.match(page.url(), /#evidence$/);
      await page.close();
    }
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    completed = subprocess.run(
        [node, "-e", program, str(_PLUGIN.resolve())],
        env=env,
        capture_output=True,
        timeout=60,
        check=False,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr


def test_native_grid_keyboard_run_and_alert_links(browser_runtime):
    """Grafana 13 focuses the grid cell, skipping the link nested inside it."""
    node, env = browser_runtime
    program = """
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {chromium} = require('playwright');
const source = readFileSync(process.argv[1], 'utf8');
(async () => {
  const browser = await chromium.launch({
    headless: true, executablePath: process.env.PLAYWRIGHT_EXECUTABLE_PATH || undefined,
  });
  try {
    const page = await browser.newPage();
    const pathname = '/d/bioetl-run-explorer-v1/1-run-explorer';
    await page.route('**/*', route => route.fulfill({contentType:'text/html', body:'<main></main>'}));
    await page.goto('https://grafana.test' + pathname);
    await page.addScriptTag({content: [
      '(function (define) {', source, '})((deps, factory) => {',
      'const locationService = {',
      '  getLocation: () => location,',
      '  getLocationObservable: () => ({subscribe: set => { window.navigate = set; }}),',
      '};',
      'factory({AppPlugin: class {}}, {locationService}).plugin.init();',
      '});',
    ].join(String.fromCharCode(10))});
    await page.evaluate(() => {
      window.visits = [];
      document.addEventListener('click', event => {
        event.preventDefault();
        window.visits.push(event.target.getAttribute('href'));
      });
    });
    const overview = '/d/bioetl-overview-v2/3-run-overview';
    const replay = '/d/bioetl-control-plane-v1/2-replay-readiness';
    const params = '?var-workflow=A&var-pipeline=B&var-run_type=full&var-run_id=a%2Bb&from=1&to=2';
    const redraw = (url, extra = '', panel = '3010') => page.locator('main').evaluate(
      (main, [url, extra, panel]) => {
        main.innerHTML = `<section data-viz-panel-key="panel-${panel}"><div role="grid">
          <div role="gridcell" aria-readonly="true" tabindex="0">
            <div><a href="${url}">Open</a>${extra}</div>
          </div></div></section>`;
      }, [url, extra, panel]);
    const visits = () => page.evaluate(() => window.visits);
    const cell = page.getByRole('gridcell');

    await redraw(overview + params);
    await page.keyboard.press('Tab');
    assert.ok(await cell.evaluate(el => el === document.activeElement));
    for (const key of ['Shift+Enter', 'Control+Enter', 'Alt+Enter', 'Meta+Enter', 'Space']) {
      await page.keyboard.press(key);
    }
    await cell.evaluate(el => el.addEventListener('keydown', e => e.preventDefault(), {once:true}));
    await page.keyboard.press('Enter');
    assert.deepEqual(await visits(), []);
    await page.keyboard.press('Enter');
    assert.deepEqual(await visits(), [overview + params]);

    for (const args of [
      [overview + params, '<button>Menu</button>'],
      [overview + params, '<a href="#two">Two</a>'],
      [overview + params, '', '9400'],
      ['https://other.test' + overview + params],
      ['/d/bioetl-incident-v1/5-incident-workspace' + params],
      [overview], [overview + '?var-run_id=-'], [overview + params + '&var-run_id=b'],
    ]) {
      await redraw(...args);
      await cell.press('Enter');
    }
    await redraw(replay + params);
    await cell.evaluate(el => el.setAttribute('aria-disabled', 'true'));
    await cell.press('Enter');
    await cell.evaluate(el => el.removeAttribute('aria-disabled'));
    await cell.dispatchEvent('keydown', {key:'Enter', repeat:true});
    await cell.dispatchEvent('keydown', {key:'Enter', isComposing:true});
    await page.evaluate(() => window.navigate({pathname:'/d/bioetl-incident-v1/5-incident-workspace'}));
    await cell.press('Enter');
    assert.deepEqual(await visits(), [overview + params]);
    await page.evaluate(pathname => window.navigate({pathname}), pathname);
    await cell.press('Enter');
    await page.getByRole('link').press('Enter');
    assert.deepEqual(await visits(), [overview + params, replay + params, replay + params]);

    // A menu in the alert column must keep Grafana's row-specific link.
    const incident = '/d/bioetl-incident-v1/5-incident-workspace';
    const history = incident + '?viewPanel=2006&var-alert_history=Stale%3Bsample%3Bv2';
    await page.evaluate(({incident,history}) => {
      window.navigate({pathname:incident});
      document.querySelector('main').innerHTML = `
        <a href="${incident}?viewPanel=2006&var-alert_history=-">History header</a>
        <section data-viz-panel-key="panel-22005"><div role="grid">
          <div role="gridcell" aria-colindex="3" tabindex="0">
            <a aria-haspopup="menu">Stale</a><button>Inspect</button>
          </div>
        </div></section>`;
      document.querySelector('[aria-haspopup]').addEventListener('click', () => {
        const menu = document.createElement('div');
        menu.dataset.testid = 'data-testid Data links actions tooltip wrapper';
        menu.innerHTML = `<a href="${history}">Open alert history</a>`;
        document.body.appendChild(menu);
        document.addEventListener('keydown', e => {
          if (e.key === 'Escape') menu.remove();
        }, {once:true});
      });
    }, {incident, history});
    const rowLink = page.getByRole('link', {name:'Open alert history'});
    await cell.press('Enter');
    await rowLink.waitFor({timeout:3000});
    await page.waitForFunction(() => document.activeElement.textContent === 'Open alert history',
      null, {timeout:3000});
    assert.equal(await rowLink.getAttribute('href'), history);
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => document.activeElement.getAttribute('role') === 'gridcell',
      null, {timeout:3000});
    await cell.press('Enter');
    await page.waitForFunction(() => document.activeElement.textContent === 'Open alert history',
      null, {timeout:3000});
    await page.keyboard.press('Enter');
    assert.equal((await visits()).at(-1), history);
  } finally { await browser.close(); }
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


def test_scope_banner_defines_adaptive_light_and_dark_css_tokens() -> None:
    """DASH-AUD-006 / Workspace v5: scope banners adapt border/bg across Light and Dark."""
    source = _PLUGIN.read_text(encoding="utf-8")
    assert "--bioetl-scope-border: #475569;" in source
    assert "--bioetl-scope-bg: rgba(15, 23, 42, 0.04);" in source
    assert "--bioetl-scope-border: #94a3b8;" in source
    assert "--bioetl-scope-bg: rgba(148, 163, 184, 0.08);" in source
    assert "var(--bioetl-scope-border)" in source
    assert "var(--bioetl-scope-bg)" in source

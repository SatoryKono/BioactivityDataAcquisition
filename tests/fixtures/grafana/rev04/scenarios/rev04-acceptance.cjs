const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('playwright');
const {
  candidateSources, hash, verifyPilotAssets, verifyProvisionedModels,
} = require('./rev04-source-evidence.cjs');
const { createNativeZoomContext, capturePageScreenshot } = require(
  '../../../../../scripts/ops/observability/grafana/native_browser_zoom.cjs',
);

const screens = [
  ['bioetl-run-explorer-v1', 'Run Explorer', 'Latest 20 launches'],
  ['bioetl-control-plane-v1', 'Replay Readiness', 'Exact replay'],
  ['bioetl-overview-v2', 'Run Overview', 'Selected run'],
  ['bioetl-dq-v2', 'Data Quality', 'Quality and execution'],
  ['bioetl-incident-v1', 'Incident Workspace', 'Ranked suspects'],
  ['isFoa0z7k', 'Grafana Metrics', 'Grafana health'],
  ['UDdpyzz7z', 'Prometheus Stats', 'Scrape health'],
];
const viewportModes = [[1366, 768], [1440, 900], [1920, 1080], [2560, 1440]];
const zoomModes = [100, 125, 150, 200];
const profile = process.argv[2];
const mode = process.argv[3];
const smoke = mode === 'smoke';
assert.ok(process.argv.length <= 4 && [undefined, 'smoke', 'rollback'].includes(mode),
  'Use PROFILE [smoke|rollback]');
const sources = candidateSources(path.resolve(__dirname, '../../../../..'), profile, screens.map(([uid]) => uid));
const grafana = new URL(process.env.V02_GRAFANA_URL);
assert.equal(grafana.hostname, '127.0.0.1', 'Use a disposable Grafana instance');
const clock = new Date(process.env.V09_NOW);
const selected = process.env.V09_RUN_ID;
assert.ok(Number.isFinite(clock.valueOf()));
assert.match(selected, /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/);

function pilotURL(screen, theme) {
  const url = new URL('/public/bioetl-rev04/index.html', grafana);
  url.search = new URLSearchParams({
    screen, theme, timezone: 'Asia/Baghdad',
    from: String(+clock - 1800000), to: String(+clock),
    'var-workflow': screen === 1 ? '$__all' : process.env.V09_WORKFLOW,
    'var-pipeline': screen === 1 ? '$__all' : process.env.V09_PIPELINE,
    'var-run_type': screen === 1 ? '$__all' : process.env.V09_RUN_TYPE,
    'var-run_id': screen === 1 ? '-' : selected,
  });
  return url;
}


async function main() {
  const output = fs.mkdtempSync(path.join(fs.realpathSync(os.tmpdir()), 'bioetl-rev04-'));
  console.log('V09 evidence directory: ' + output);
  const render = await createNativeZoomContext(chromium, {
    executablePath: process.env.V02_CHROMIUM, locale: 'en-US', timezoneId: 'Asia/Baghdad',
  });
  const report = {
    candidate: sources.commit, profile, selected, clock: clock.toISOString(),
    models: [], modelsAfter: [], assets: [], assetsAfter: [], checks: [],
  };
  try {
    const login = await render.context.request.post(new URL('/login', grafana).href, {
      data: { user: process.env.V02_GRAFANA_USER, password: process.env.V02_GRAFANA_PASSWORD },
    });
    assert.ok(login.ok());
    const request = (route) => render.context.request.get(new URL(route, grafana).href);
    const viewer = await request('/api/user/orgs');
    assert.ok(viewer.ok());
    const org = (await viewer.json()).find(({ orgId }) => orgId === 1);
    assert.equal(org?.role, 'Viewer');
    report.role = org.role;
    const health = await request('/api/health');
    report.grafana = (await health.json()).version;
    assert.equal(report.grafana, '13.2.3');
    const admin = await request('/api/admin/settings');
    assert.equal(admin.status(), 403, 'Viewer administrative permissions');
    for (const asset of ['capture.json', 'rev04.json', 'rev04_ops.py', 'BioETL_Grafana_rev04.html']) {
      const missing = await request('/public/bioetl-rev04/' + asset);
      assert.equal(missing.status(), 404, 'Fixture assets are outside the pilot mount');
    }
    const mounted = mode !== 'rollback';
    await verifyProvisionedModels(request, sources.models, report.models);
    await verifyPilotAssets(request, sources.assets, mounted, report.assets);

    const page = await render.context.newPage();
    if (!mounted) {
      report.routes = [];
      for (const { uid, route } of report.models) {
        const response = await page.goto(new URL(route, grafana).href, { waitUntil: 'domcontentloaded' });
        assert.ok(response?.ok(), uid);
        await page.locator('[data-viz-panel-key]').first().waitFor({ state: 'attached', timeout: 20000 });
        assert.match(new URL(page.url()).pathname, new RegExp('/d/' + uid + '/'));
        report.routes.push({ uid, status: response.status() });
      }
      await verifyProvisionedModels(request, sources.models, report.modelsAfter);
      await verifyPilotAssets(request, sources.assets, mounted, report.assetsAfter);
      return;
    }
    await page.clock.setFixedTime(clock);
    let queries = [];
    page.on('response', (response) => {
      if (new URL(response.url()).pathname === '/api/ds/query') queries.push(response.status());
    });
    for (const [index, [uid, name, answer]] of screens.entries()) {
      const screen = index + 1;
      for (const [width, height] of smoke ? viewportModes.slice(0, 1) : viewportModes) {
        for (const zoom of smoke ? [100] : zoomModes) {
          for (const theme of ['dark', 'light']) {
            const cell = { uid, screen, width, height, zoom, theme };
            report.checks.push(cell);
            try {
              queries = [];
              const start = performance.now();
              await page.goto(pilotURL(screen, theme).href, { waitUntil: 'domcontentloaded' });
              await page.getByRole('heading', { name, exact: true }).waitFor();
              const key = page.getByRole('heading', { name: answer, exact: true });
              const failed = page.getByRole('heading', { name: 'Data unavailable', exact: true });
              await key.or(failed).first().waitFor({ timeout: 20000 });
              assert.equal(await failed.count(), 0, 'Data unavailable');
              // Incident renders its heading before the queries have settled.
              if (screen === 5) await page.waitForFunction(() => {
                const label = document.querySelector('#scope').textContent;
                return !label.startsWith('Checking ');
              }, null, { timeout: 15000 });
              await page.evaluate(() => document.fonts.ready);
              cell.firstAnswerMs = Math.round(performance.now() - start);
              cell.http = [...queries];
              assert.ok(queries.length && queries.every((status) => status === 200));
              page.nativeZoomEvidence = await render.setZoom(page, { width, height }, zoom);
              cell.measuredZoom = page.nativeZoomEvidence;
              const layout = await page.evaluate((heading) => {
                const node = [...document.querySelectorAll('h2')].find((h) => h.textContent === heading);
                const box = (node.closest('.panel') ?? node).getBoundingClientRect();
                return {
                  innerWidth, innerHeight, scrollWidth: document.documentElement.scrollWidth,
                  light: document.body.classList.contains('light'),
                  heading: [box.x, box.y, box.right, box.bottom],
                  errors: /Data unavailable|Report unavailable|Source timed out/.test(
                    document.querySelector('main').innerText,
                  ),
                };
              }, answer);
              cell.layout = layout;
              assert.equal(layout.light, theme === 'light');
              assert.ok(!layout.errors);
              assert.ok(layout.scrollWidth <= layout.innerWidth + 1, 'Page overflows horizontally');
              assert.ok(layout.heading[0] >= 0 && layout.heading[2] <= layout.innerWidth + 1);
              if (zoom === 100) {
                assert.ok(layout.heading[1] < layout.innerHeight, 'Canonical answer begins below the fold');
                if ([2, 3, 4, 5].includes(screen))
                  assert.ok(layout.heading[3] <= layout.innerHeight, 'Canonical answer exceeds first viewport');
              }
              if (screen === 4) {
                const status = await page.getByRole('heading', { name: answer, exact: true })
                  .locator('xpath=../..').innerText();
                assert.match(status, /DATA QUALITY\s+OK\s+RUN VERDICT\s+WARN/i);
              }
              const filename = [screen, theme, width, height, zoom].join('-') + '.png';
              const file = path.join(output, 'viewport', filename);
              fs.mkdirSync(path.dirname(file), { recursive: true });
              const png = await capturePageScreenshot(page, { path: file });
              assert.equal(png.readUInt32BE(16), width);
              assert.equal(png.readUInt32BE(20), height);
              cell.screenshot = { path: 'viewport/' + filename, sha256: hash(png) };
              cell.status = 'PASS';
            } catch (error) {
              cell.status = 'FAIL';
              cell.error = error.message;
              cell.http = [...queries];
              cell.content = (await page.locator('main').innerText({ timeout: 3000 }).catch(() => '')).slice(0, 300);
            }
          }
        }
      }
    }
    assert.equal(report.checks.length, smoke ? 14 : 224);
    assert.ok(report.checks.every((cell) => cell.status === 'PASS'), 'The viewport matrix has failures');
    if (!smoke) {
      await page.goto(pilotURL(1, 'dark').href, { waitUntil: 'domcontentloaded' });
      await render.setZoom(page, { width: 1366, height: 768 }, 200);
      const row = page.getByRole('row').filter({
        has: page.getByRole('button', { name: selected.slice(0, 8) + '…' + selected.slice(-4) }),
      });
      await row.getByRole('link', { name: 'Overview →', exact: true }).focus();
      await page.keyboard.press('Enter');
      await page.getByRole('heading', { name: 'Selected run', exact: true }).waitFor({ timeout: 20000 });
      const destination = new URL(page.url());
      assert.equal(destination.searchParams.get('var-run_id'), selected);
      assert.equal(destination.searchParams.get('from'), String(+clock - 1800000));
      assert.equal(destination.searchParams.get('to'), String(+clock));
      await page.goBack({ waitUntil: 'domcontentloaded' });
      await row.waitFor({ timeout: 20000 });
      report.navigation = { selected, destination: 'Run Overview', returnedToRunExplorer: true };
    }
    await verifyProvisionedModels(request, sources.models, report.modelsAfter);
    await verifyPilotAssets(request, sources.assets, mounted, report.assetsAfter);
  } finally {
    fs.writeFileSync(path.join(output, mode === 'rollback' ? 'rollback.json' : 'pilot-matrix.json'),
      JSON.stringify(report, null, 2) + '\n');
    await render.close();
  }
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});

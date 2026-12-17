const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');
const fixture = require('./rev04.json');

function localRoot(value) {
  const url = new URL(value);
  assert.equal(url.hostname, '127.0.0.1', 'This check uses disposable loopback services');
  return url;
}

const grafana = localRoot(process.env.V02_GRAFANA_URL);
const ops = localRoot(process.env.V06_FIXTURE_URL);
const directory = process.argv[2];
const run = fixture.run;

async function control(endpoint, parameters = {}) {
  const url = new URL('/fixture/' + endpoint, ops);
  url.search = new URLSearchParams(parameters);
  const response = await fetch(url);
  assert.ok(response.ok);
  return response.json();
}

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.V02_CHROMIUM, headless: true });
  const context = await browser.newContext({
    viewport: { width: 1366, height: 768 },
    locale: fixture.locale,
  });
  const evidence = { browser: browser.version(), profile: process.argv[3], openings: [], scenarios: {} };
  const comparisonResponses = [];
  try {
    const login = await context.request.post(new URL('/login', grafana).href, {
      data: { user: process.env.V02_GRAFANA_USER, password: process.env.V02_GRAFANA_PASSWORD },
    });
    assert.ok(login.ok(), 'Grafana sign-in');
    const viewer = await context.request.get(new URL('/api/user/orgs', grafana).href);
    assert.ok(viewer.ok());
    assert.equal((await viewer.json()).find(({ orgId }) => orgId === 1)?.role, 'Viewer');
    const page = await context.newPage();
    await page.clock.setFixedTime(new Date(fixture.now));
    let queries = [];
    page.on('response', (response) => {
      if (new URL(response.url()).pathname === '/api/ds/query') {
        const targets = response.request().postDataJSON().queries;
        queries.push({ http: response.status(), urls: targets.map((target) => target.url) });
        if (targets.some(({ url }) => url?.startsWith('/ops/observability/pipeline-run-report?')))
          comparisonResponses.push(response.json().catch(() => ({})));
      }
    });

    function pilot(screen, filters = {}) {
      const url = new URL('/public/bioetl-rev04/index.html', grafana);
      url.search = new URLSearchParams({
        screen,
        timezone: 'Asia/Baghdad',
        'var-workflow': run.workflow,
        'var-pipeline': run.pipeline,
        'var-run_type': run.run_type,
        'var-run_id': run.run_id,
        ...filters,
      });
      return url.href;
    }

    const text = (value) => page.getByText(value, { exact: typeof value === 'string' }).first();
    const title = (value) => page.getByRole('heading', { name: value, exact: true });
    const ready = (label) => title(label).waitFor({ timeout: 20000 });
    const capture = (key) => page.screenshot({ path: path.join(directory, fixture.reference_states[key]) });
    async function start(caseName, screen, filters = {}, age = 8) {
      queries = [];
      await control('state', { case: caseName, age });
      await page.goto(pilot(screen, filters), { waitUntil: 'domcontentloaded' });
    }
    const selectedEvents = (events) =>
      events.filter(({ path }) => path === '/ops/observability/selected-run-status');

    for (const [screen, panel, heading] of [
      [3, 9002, 'Selected run'],
      [4, 9406, 'Quality and execution'],
      [2, 9418, 'Exact replay'],
    ]) {
      const scopes = screen === 2 ? ['selected'] : ['selected', 'All'];
      for (const scope of scopes) {
        const filters = scope === 'All'
          ? { 'var-workflow': '$__all', 'var-pipeline': '$__all', 'var-run_type': '$__all' }
          : {};
        for (let opening = 1; opening <= 10; opening++) {
          const started = performance.now();
          await start('healthy', screen, filters);
          await ready(heading);
          if (screen === 2) await text(/READY ·/).waitFor();
          const events = selectedEvents(await control('events'));
          assert.equal(events.length, 1, 'One donor request for each opening');
          assert.equal(events[0].query.run_id, run.run_id);
          assert.equal(events[0].query.require_exact_run, '1');
          assert.equal(events[0].query.pipeline, scope === 'All' ? '.*' : run.pipeline);
          assert.equal(events[0].status, 200);
          assert.ok(queries.length >= 2);
          assert.ok(queries.every(({ http }) => http === 200), JSON.stringify(queries));
          evidence.openings.push({
            panel, scope, opening, duration_ms: Math.round(performance.now() - started),
            request: events[0], queries,
          });
        }
      }
    }

    for (const [screen, heading] of [[3, 'Selected run'], [4, 'Quality and execution']]) {
      await start('healthy', screen, { 'var-run_id': '-' });
      await ready('Choose a run');
      assert.equal((await title(heading).count()), 0);
      assert.equal(selectedEvents(await control('events')).length, 0);
      await start('healthy', screen, { 'var-pipeline': 'chembl_activity' });
      await text('Selected run unavailable in this scope').waitFor();
      assert.equal(selectedEvents(await control('events'))[0].query.run_id, run.run_id);
    }

    await start('backend_error', 1);
    await ready('Data unavailable');
    await text('Source unavailable · HTTP 503').waitFor();
    await capture('backend_error');
    evidence.scenarios.backend_error = { events: await control('events'), queries };
    assert.ok(evidence.scenarios.backend_error.events.some(({ status }) => status === 503));

    // Change the response while the document and its selected context remain in place.
    await control('state', { case: 'empty' });
    await page.getByRole('button', { name: 'Retry', exact: true }).click();
    await text('0 launches · No matches').waitFor();
    assert.ok((await control('events')).some(({ path }) => path.endsWith('/pipeline-run-reports')));
    await capture('empty');
    evidence.scenarios.empty = { events: await control('events'), queries };

    await start('loading', 1);
    await text('Loading…').waitFor();
    await capture('loading');
    await text('0 launches · No matches').waitFor();
    evidence.scenarios.loading = { events: await control('events'), queries };

    await start('timeout', 1);
    await text('Source timed out').waitFor({ timeout: 23000 });
    await capture('timeout');
    await control('state', { case: 'empty' });
    await page.getByRole('button', { name: 'Retry', exact: true }).click();
    await text('0 launches · No matches').waitFor();
    evidence.scenarios.timeout = { events: await control('events'), queries };

    await start('healthy', 4);
    await ready('Processed records');
    await text('Silver comparison unavailable · Check run, record scope, and source counts.').waitFor();
    assert.equal(await text('Silver · stage out − ledger valid =').count(), 0);
    const ledger = page.getByRole('row').filter({ has: page.getByRole('cell', { name: 'Silver', exact: true }) });
    assert.equal(await ledger.getByRole('cell', { name: '0', exact: true }).count(), 1);
    evidence.scenarios.zero = await ledger.innerText();

    await start('catalog_error', 3);
    await text('Catalog · UNAVAILABLE').waitFor();
    await ready('Selected run');
    await text(/4 h 22 min old/).waitFor();
    evidence.scenarios.catalogError = { events: await control('events'), queries };

    const catalogBoundaries = ['FRESH', 'STALE', 'STALE', 'UNAVAILABLE'];
    for (const [index, age] of fixture.catalog_ages_seconds.entries()) {
      await start('healthy', 3, {}, age);
      await text(new RegExp('Catalog · ' + catalogBoundaries[index])).waitFor();
    }
    evidence.scenarios.boundaries = Object.fromEntries(
      fixture.catalog_ages_seconds.map((age, index) => [age, catalogBoundaries[index]]),
    );

    for (const zone of fixture.zones) {
      await start('old', 3, { timezone: zone });
      const utc = zone === 'UTC';
      await text(new RegExp(utc ? '2026-12-16 22:57 UTC' : '2026-12-17 01:57 UTC')).waitFor();
      await text(new RegExp((utc ? '2026-12-16 18:43 UTC' : '2026-12-16 21:43 UTC') + '.*4 h 22 min old')).waitFor();
      if (!utc) await capture('old');
    }
    await start('unknown', 3);
    await text(/Catalog · UNKNOWN/).waitFor();
    await text('Saved report · Unknown · Age unknown').waitFor();
    await capture('unknown');
    evidence.scenarios.freshness = { zones: fixture.zones, savedTime: run.evaluation_at };

    const replay = pilot(2);
    const domain = new URL('/public/bioetl-rev04/incident.mjs', grafana);
    const missing = (route) => route.fulfill({ status: 404, body: 'Isolated asset missing' });
    await page.route(domain.href, missing);
    await page.goto(replay, { waitUntil: 'load' });
    await text('Dashboard resources could not load. Reload the page to retry.').waitFor();
    await page.unroute(domain.href, missing);
    await control('state', { case: 'healthy' });
    await page.getByRole('link', { name: 'Retry', exact: true }).click();
    await ready('Exact replay');
    assert.equal(selectedEvents(await control('events'))[0].query.run_id, run.run_id);
    evidence.scenarios.assetFailure = '404 module, retry loaded Replay and sent the donor query';

    const screenshot = (name) => page.screenshot({ path: path.join(directory, name) });
    async function compareWith(id, pipeline = run.pipeline) {
      await page.getByRole('textbox', { name: 'Second run UUID' }).fill(id);
      await page.getByRole('textbox', { name: 'Pipeline for run B' }).fill(pipeline);
      await page.getByRole('button', { name: 'Compare', exact: true }).click();
    }

    await start('healthy', 2);
    await ready('Exact replay');
    await text(/READY ·/).waitFor();
    await text('Catalog verdict').waitFor();
    await screenshot('02_Replay_Readiness_Dark.png');

    await start('blocked', 2);
    await text(/BLOCKED · First blocker: checkpoint missing/).waitFor();
    await screenshot('14_Blocked.png');
    await page.getByRole('link', { name: 'Inspect Trust ↓' }).click();
    assert.equal(await page.locator('#trust').evaluate((el) => document.activeElement === el), true);
    const trust = page.locator('#trust');
    assert.match(await trust.innerText(), /Processing\s+SUCCESS[\s\S]+Trust\s+OK[\s\S]+Run verdict\s+WARN/i);
    await screenshot('18_Trust.png');
    const replayEvents = await control('events');
    assert.equal(selectedEvents(replayEvents).length, 1);
    assert.ok(replayEvents.some(({ query, path }) =>
      path.endsWith('/pipeline-run-reports') && query.lookup_run_id === run.run_id));
    assert.ok(replayEvents.every(({ path }) => !path.includes('start-replay')));

    await start('healthy', 3);
    await ready('Selected run');
    await screenshot('03_Run_Overview_Dark.png');
    const aUrl = page.url();
    const links = await page.locator('a[href*="viewPanel="]').evaluateAll((nodes) => nodes.map((a) => a.href));
    const byPanel = new Map(links.map((href) => {
      const url = new URL(href);
      return [url.searchParams.get('viewPanel'), url];
    }));
    for (const id of ['9605', '9606', '2005']) {
      const destination = byPanel.get(id);
      assert.equal(destination.searchParams.get('var-run_id'), null);
      assert.equal(destination.searchParams.get('timezone'), 'Asia/Baghdad');
    }
    for (const id of ['9002', '9480', '9481', '9482', '9483'])
      assert.equal(byPanel.get(id).searchParams.get('var-run_id'), run.run_id);

    await page.getByText('Compare A / B', { exact: true }).click();
    const comparison = fixture.comparison;
    await compareWith(comparison.run_b);
    const delta = String(comparison.out_a - comparison.out_b);
    await page.getByRole('cell', { name: delta, exact: true }).waitFor();
    await screenshot('15_Compare.png');
    const outcomes = {};
    for (const [id, pipeline, message] of [
      [comparison.schema_mismatch, run.pipeline, 'Comparison unavailable · Report schema differs'],
      [comparison.interval_mismatch, run.pipeline, 'Comparison unavailable · Run interval differs'],
      [comparison.pipeline_mismatch, 'chembl_activity', 'Comparison unavailable · Pipeline differs'],
      [comparison.missing, run.pipeline, 'Run B · Saved report missing'],
    ]) {
      await compareWith(id, pipeline);
      await text(message).waitFor();
      assert.equal(await page.getByRole('cell', { name: delta, exact: true }).count(), 0);
      assert.equal(page.url(), aUrl);
      outcomes[id] = message;
    }
    const comparisonEvents = (await control('events')).filter(({ path }) => path.endsWith('/pipeline-run-report'));
    assert.equal(comparisonEvents.length, 10);
    assert.equal(comparisonEvents.filter(({ query }) => query.run_id === run.run_id).length, 5);
    await page.getByText('Compare A / B', { exact: true }).click();
    await ready('Selected run');
    assert.equal(page.url(), aUrl);
    assert.equal(await page.getByRole('textbox', { name: 'Second run UUID' }).isVisible(), false);
    await page.getByText('Compare A / B', { exact: true }).click();
    assert.equal(await page.getByRole('textbox', { name: 'Second run UUID' }).inputValue(), '');

    const prom = page.waitForResponse((response) =>
      new URL(response.url()).pathname === '/api/ds/query' &&
      (response.request().postDataJSON()?.queries ?? []).some(({ datasource, expr }) =>
        datasource?.uid === 'prometheus' && expr?.includes('BioETL.*') && expr.includes('ALERTS')),
      { timeout: 30000 },
    );
    await page.getByRole('link', { name: 'Review Fleet Alerts', exact: true }).click();
    const actual = await prom;
    assert.ok(actual.ok());
    const fleet = actual.request().postDataJSON().queries.filter(({ datasource }) => datasource?.uid === 'prometheus');
    assert.ok(fleet.every(({ expr }) => !/run_id/.test(expr) && !expr.includes(run.run_id)));
    evidence.scenarios.replay = { replayEvents, outcomes, comparisonEvents, fleet: fleet.map(({ expr }) => expr) };

  } catch (error) {
    evidence.error = error.stack;
    evidence.comparisonResponses = await Promise.all(comparisonResponses);
    evidence.ops = await control('events');
    const page = context.pages().at(-1);
    if (page) {
      evidence.page = await page.locator('body').innerText().catch(() => null);
      await page.screenshot({ path: path.join(directory, 'failure.png') }).catch(() => {});
    }
    throw error;
  } finally {
    fs.writeFileSync(path.join(directory, 'v06.json'), JSON.stringify(evidence, null, 2));
    await browser.close();
  }
}
main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});

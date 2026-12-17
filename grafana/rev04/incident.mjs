import { native, query, rank, reportError, samples, uid } from './data.mjs';

import { button, copyID, el, panel, reports, route, urlLink } from './views.mjs';
import { services } from './services.mjs';

document.querySelector('#p5').hidden = false;
document.querySelector('#resource-help').remove();

const root = new URL('../../', location.href);
const params = new URLSearchParams(location.search);
if (!params.has('from')) params.set('from', 'now-5m');
if (!params.has('to')) params.set('to', 'now');
const screen = /^[1-7]$/.test(params.get('screen')) ? Number(params.get('screen')) : 5;
const $ = (selector) => document.querySelector(selector);
const link = (text, href) => Object.assign(document.createElement('a'), { textContent: text, href });
const back = () =>
  history.replaceState(
    {
      y: scrollY,
      expanded: [...document.querySelectorAll('details[open]')].map((el) => el.id),
    },
    '',
  );
const original = history.state;
const display = (id) => {
  const section = document.getElementById(id);
  if (!section?.matches('details')) return;
  section.open = true;
  section.querySelector('summary').focus();
  section.scrollIntoView();
};
for (const a of document.querySelectorAll('[data-route]')) {
  const [page, section] = a.dataset.route.split('/');
  if (section === 'signals' || section === 'allalerts') {
    a.href = '#' + section;
    a.onclick = (event) => {
      event.preventDefault();
      back();
      history.pushState(null, '', a.href);
      display(section);
    };
  } else {
    const panel = { history: 2006, selected: 2101 }[section];
    a.href = panel ? native(root, page, params, panel) : route(page, params);
    if (panel) a.textContent = a.textContent.replace('↓', '→');
  }
}
if (screen === 5) {
  const selectedRun = copyID(params.get('var-run_id'));
  if (selectedRun instanceof HTMLButtonElement) {
    selectedRun.setAttribute('aria-label', 'Copy selected run ID');
    $('[data-route="5/selected"]').after(selectedRun);
  }
}
document.addEventListener('click', (event) => {
  const anchor = event.target.closest('a');
  if (anchor && (anchor.pathname !== location.pathname || anchor.search !== location.search)) back();
});
$('select').onchange = (event) => location.assign(route(event.target.value, params));
$('.right.muted').replaceWith(
  Object.assign(link('Open native dashboard →', native(root, 5, params)), { className: 'right' }),
);
function theme(light) {
  document.body.classList.toggle('light', light);
  $('#theme').textContent = light ? '☾　Dark' : '☼　Light';
}
theme(params.get('theme') === 'light');
$('#theme').onclick = () => {
  const light = !document.body.classList.contains('light');
  theme(light);
  params.set('theme', light ? 'light' : 'dark');
  for (const a of document.querySelectorAll('a[href]')) {
    const destination = new URL(a.href);
    if (destination.pathname === location.pathname) {
      destination.searchParams.set('theme', params.get('theme'));
      a.href = destination.href;
    }
  }
  const current = new URL(location.href);
  current.searchParams.set('theme', light ? 'light' : 'dark');
  history.replaceState(history.state, '', current);
};
function restore(state) {
  if (!state?.expanded) return display(location.hash.slice(1));
  for (const el of document.querySelectorAll('details')) el.open = state.expanded.includes(el.id);
  scrollTo(0, state.y);
}
addEventListener('popstate', (event) => restore(event.state));
const bodies = [...document.querySelectorAll('tbody')];
function fill(body, rows, message = 'No samples returned') {
  body.replaceChildren();
  for (const values of rows) {
    const tr = body.insertRow();
    for (const value of values)
      tr.insertCell().append(value instanceof Node ? value.cloneNode(true) : (value ?? '—'));
  }
  if (!rows.length) {
    const cell = body.insertRow().insertCell();
    cell.colSpan = 5;
    cell.textContent = message;
  }
}
function badge(text, color) {
  return Object.assign(document.createElement('span'), {
    className: 'pill ' + color,
    textContent: text,
  });
}
async function api(path, options) {
  const signal = AbortSignal.timeout(15000);
  try {
    const response = await fetch(new URL(path, root), {
      credentials: 'same-origin',
      ...options,
      signal,
    });
    if (!response.ok) {
      const payload = await response.json().catch(() => null);
      const detail = Object.values(payload?.results ?? {}).map(({ error }) => error).join(' ');
      throw reportError(response.status, detail);
    }
    return await response.json();
  } catch (error) {
    if (signal.aborted) throw new Error('Source timed out');
    throw error;
  }
}
function instant(text, now) {
  if (text === 'now') return now;
  if (/^\d{13}$/.test(text)) return Number(text);
  const m = /^now-(\d+)([smhd])$/.exec(text);
  if (!m) throw new Error('Unsupported time range');
  return now - Number(m[1]) * { s: 1000, m: 60000, h: 3600000, d: 86400000 }[m[2]];
}
async function load() {
  const now = Date.now();
  const from = params.get('from') || 'now-5m',
    to = params.get('to') || 'now';
  $('.headline>.muted').textContent =
    new Date(now).toISOString().slice(0, 16).replace('T', ' ') + ' UTC';
  $('.context').textContent = 'Window　' + from + ' → ' + to + '　 ·　Global ranking and alerts';
  $('#scope').textContent = 'Checking scope…';
  $('#status').textContent = 'Unknown';
  $('#status').className = 'muted';
  bodies.forEach((body) => fill(body, [], 'Loading…'));
  try {
    const start = instant(from, now),
      end = instant(to, now);
    if (!(start < end)) throw new Error('Invalid period');
    const { dashboard } = await api('api/dashboards/uid/' + uid);
    const read = async (id) => {
      const panel = dashboard.panels.find((p) => p.id === id);
      const targets = panel.targets?.length ? panel.targets : panel.options.currentView.queries;
      const queries = targets.map((target) => query(target, params));
      const { results } = await api('api/ds/query', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ queries, from: String(start), to: String(end) }),
      });
      return queries.map((q) => samples(results[q.refId]));
    };
    const [[scope], [suspects], [alerts, clocks]] = await Promise.all([
      read(9401),
      read(2010),
      read(2005),
    ]);
    const first = scope[0];
    $('#scope').textContent = first ? [first.workflow, first.input].join(' / ') : 'No scope sample';
    $('#status').textContent = ['OK', 'UNKNOWN', 'WARN', 'CRIT'][first?.value] ?? 'UNKNOWN';
    $('#status').className = ['ok', 'muted', 'warn', 'bad'][first?.value] ?? 'muted';
    const ranked = rank(suspects).map((r, i) => {
      const pick = native(root, 1, params);
      pick.searchParams.set('var-workflow', '$__all');
      pick.searchParams.set('var-run_type', r.run_type || '$__all');
      if (r.pipeline && r.pipeline !== 'unknown') pick.searchParams.set('var-pipeline', r.pipeline);
      pick.searchParams.set('var-run_id', '-');
      pick.searchParams.delete('var-lookup_run_id');
      const stale = /stale/i.test(r.freshness ?? '');
      return [
        String(i + 1),
        r.object || r.pipeline,
        r.signal,
        badge(
          stale ? '◷ Stale · unverified' : r.freshness || '? Not verified',
          stale ? 'warn' : 'muted',
        ),
        link('Choose run →', pick),
      ];
    });
    const times = new Map(clocks.map((c) => [c.alert_clock_key, c.value]));
    const active = alerts
      .sort((a, b) => b.value - a.value)
      .map((r) => {
        const epoch = times.get(r.alert_clock_key);
        const since =
          epoch > 0 && epoch <= end
            ? new Date(epoch).toISOString().slice(0, 16).replace('T', ' ')
            : 'Unknown';
        const firing = r.alertstate === 'firing';
        const drill = native(root, 5, params, 2006);
        if (r.history_key) drill.searchParams.set('var-alert_history', r.history_key);
        return [
          badge(r.severity || 'Unknown', r.severity === 'critical' ? 'bad' : 'warn'),
          badge(r.alertstate?.toUpperCase() || 'UNKNOWN', firing ? 'bad' : 'muted'),
          link(r.alertname || 'Alert', drill),
          r.pipeline || r.scope_object,
          since,
        ];
      });
    [ranked.slice(0, 3), active.slice(0, 3), ranked, active].forEach((rows, i) => fill(bodies[i], rows));
  } catch (error) {
    $('#scope').textContent = 'Data unavailable';
    bodies.forEach((body) => fill(body, [], 'Unable to verify · ' + error.message));
  }
  const retry = Object.assign(document.createElement('button'), {
    className: 'btn',
    textContent: 'Refresh / Retry',
    onclick: load,
  });
  $('.context').append(retry);
}
async function show() {
  $('select').value = String(screen);
  for (const a of document.querySelectorAll('nav a'))
    a.classList.toggle('on', a.dataset.route === String(screen));
  const title = $('select').selectedOptions[0].textContent;
  document.title = 'BioETL · ' + title;
  const main = $('article');
  const filter = (key) => {
    const value = params.get('var-' + key);
    return !value || ['.*', '$__all', '__all'].includes(value) ? 'All' : value;
  };
  const scope =
    screen > 5
      ? el('span', '', 'Window　', params.get('from'), ' → ', params.get('to'))
      : el(
          'span',
          '',
          'Workflow　',
          el('b', '', filter('workflow')),
          '　 Pipeline　',
          el('b', '', filter('pipeline')),
          '　 Run type　',
          el('b', '', filter('run_type')),
        );
  const context = el('div', 'context space', scope);
  if (screen <= 4) context.append(el('span', 'line', 'Run ID　', copyID(params.get('var-run_id'))));
  context.append(urlLink('Native dashboard →', native(root, screen, params)));
  const slot = el('section', '', 'Loading…');
  slot.setAttribute('aria-live', 'polite');
  main.replaceChildren(
    el(
      'div',
      'space headline',
      el(
        'div',
        'line',
        el('h1', '', title),
        badge(screen === 1 ? 'CATALOG' : screen > 5 ? 'SERVICE' : 'SAVED', 'blue'),
      ),
      el('span', 'muted', new Date().toISOString().slice(0, 16).replace('T', ' ') + ' UTC'),
    ),
    context,
    slot,
  );
  const now = Date.now();
  try {
    const uid = native(root, screen, params).pathname.split('/').at(-2);
    const { dashboard: model } = await api('api/dashboards/uid/' + uid);
    const start = instant(params.get('from'), now),
      end = instant(params.get('to'), now);
    if (!(start < end)) throw new Error('Invalid time range');
    const nodes = await (screen > 5 ? services : reports)({
      model,
      api,
      screen,
      params,
      root,
      start,
      end,
    });
    slot.replaceChildren(...nodes);
    slot.querySelectorAll('.scroll').forEach((node) => (node.tabIndex = 0));
    context.append(button('Refresh', show));
  } catch (error) {
    slot.replaceChildren(
      panel('Data unavailable', el('div', 'pad', el('span', '', error.message), '　', button('Retry', show))),
    );
  }
}
if (screen === 5) await load();
else await show();
restore(original);

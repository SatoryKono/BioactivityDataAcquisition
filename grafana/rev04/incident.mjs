import { identities, native, query, rank, samples, uid } from './data.mjs';

function el(tag, cls, ...children) {
  const node = document.createElement(tag);
  node.className = cls;
  for (const child of children) node.append(child ?? 'Unknown');
  return node;
}
const button = (caption, onclick) => Object.assign(el('button', 'btn', caption), { onclick });

function copyID(id) {
  if (!identities.test(id)) return 'Not selected';
  return button(id.slice(0, 8) + '…' + id.slice(-4), () => {
    const field = Object.assign(el('input', ''), { readOnly: true, value: id, size: 38 });
    field.setAttribute('aria-label', 'Full run ID');
    const dialog = el(
      'dialog',
      '',
      el('h2', '', 'Run ID'),
      field,
      button('Copy', async (event) => {
        try {
          await navigator.clipboard.writeText(id);
          event.target.textContent = 'Copied';
        } catch {
          field.select();
          event.target.textContent = 'Ctrl+C';
        }
      }),
      button('Close', () => dialog.close()),
    );
    dialog.setAttribute('aria-label', 'Selected run ID');
    dialog.onclose = () => dialog.remove();
    document.body.append(dialog);
    dialog.showModal();
    field.select();
  });
}

const root = new URL('../../', location.href);
const params = new URLSearchParams(location.search);
if (!params.has('from')) params.set('from', 'now-5m');
if (!params.has('to')) params.set('to', 'now');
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
const syncScrollTargets = (root = document) => {
  for (const region of root.querySelectorAll('.scroll')) {
    const overflow = region.scrollWidth > region.clientWidth || region.scrollHeight > region.clientHeight;
    if (overflow) region.tabIndex = 0;
    else region.removeAttribute('tabindex');
  }
};
addEventListener('resize', () => syncScrollTargets());
document.addEventListener('toggle', (event) => {
  if (event.target.matches('details') && event.target.open) syncScrollTargets(event.target);
}, true);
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
    a.href = page === '5' && !panel ? new URL(location.pathname + location.search, root)
      : native(root, Number(page), params, panel);
    if (panel) a.textContent = a.textContent.replace('↓', '→');
  }
}
const selectedRun = copyID(params.get('var-run_id'));
if (selectedRun instanceof HTMLButtonElement) {
  selectedRun.setAttribute('aria-label', 'Copy selected run ID');
  $('[data-route="5/selected"]').after(selectedRun);
}
document.addEventListener('click', (event) => {
  const anchor = event.target.closest('a');
  if (anchor && (anchor.pathname !== location.pathname || anchor.search !== location.search)) back();
});
$('select').onchange = (event) => {
  const page = Number(event.target.value);
  if (page !== 5) location.assign(native(root, page, params));
};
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
    if (destination.pathname.startsWith(new URL('d/', root).pathname)) {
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
  const response = await fetch(new URL(path, root), {
    credentials: 'same-origin',
    signal: AbortSignal.timeout(15000),
    ...options,
  });
  if (!response.ok) throw new Error('HTTP ' + response.status);
  return response.json();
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
  $('.context').textContent = 'Loading the selected window…';
  $('#scope').textContent = 'Checking scope…';
  $('#status').textContent = 'Unknown';
  $('#status').className = 'muted';
  bodies.forEach((body) => fill(body, [], 'Loading…'));
  try {
    const start = instant(from, now),
      end = instant(to, now);
    if (!Number.isFinite(start) || !Number.isFinite(end) || start >= end) {
      throw new Error('Invalid period');
    }
    const utc = (instantMs) => new Date(instantMs).toISOString().slice(0, 16).replace('T', ' ');
    $('.context').textContent = 'Window　' + utc(start) + ' → ' + utc(end) +
      ' UTC　 ·　Global ranking and alerts';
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
  syncScrollTargets();
}

await load();
restore(original);

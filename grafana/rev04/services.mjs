import { el, panel, stats, table } from './views.mjs';

function plot(name, series, unit) {
  const values = series.flatMap((s) => s.points.map((p) => p[1])).filter(Number.isFinite);
  if (!values.length) return panel(name, el('div', 'pad', 'No samples · ' + unit));
  const max = values.reduce((m, n) => Math.max(m, n), 0) || 1;
  const times = series.flatMap((s) => s.points.map((p) => p[0]));
  const first = times.reduce((a, b) => Math.min(a, b));
  const last = times.reduce((a, b) => Math.max(a, b));
  const graph = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  graph.setAttribute('viewBox', '0 0 480 150');
  graph.setAttribute('role', 'img');
  graph.setAttribute('aria-label', name + ' · ' + unit);
  function add(tag, attrs, text) {
    const node = document.createElementNS(graph.namespaceURI, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, String(value));
    if (text) node.textContent = text;
    graph.append(node);
  }
  const number = (value) => Number(value.toPrecision(3)).toString();
  for (let i = 0; i <= 3; i++) {
    const y = 12 + 36 * i;
    add('path', { d: 'M54 ' + y + 'H475', stroke: 'var(--grid)' });
    add('text', { x: 1, y: y + 4 }, number((max * (3 - i)) / 3));
  }
  const legend = el('div', 'legend');
  for (const [i, s] of series.entries()) {
    const stroke =
      'hsl(' +
      ((207 + i * 137) % 360) +
      ' 68% ' +
      (document.body.classList.contains('light') ? 35 : 67) +
      '%)';
    let path = '',
      move = true;
    for (const [time, value] of s.points) {
      if (!Number.isFinite(value)) {
        move = true;
        continue;
      }
      const x = 54 + ((time - first) * 420) / Math.max(1, last - first),
        y = 120 - (108 * value) / max;
      path += (move ? 'M' : 'L') + x + ' ' + y;
      if (move) add('circle', { cx: x, cy: y, r: 2, fill: stroke });
      move = false;
    }
    add('path', { d: path, stroke, fill: 'none', 'stroke-width': 2 });
    const symbol = el('i', '');
    symbol.style.background = stroke;
    const v = s.points.at(-1)?.[1];
    legend.append(el('span', '', symbol, s.name + ' · ' + (Number.isFinite(v) ? number(v) : '—')));
  }
  for (const [x, time] of [
    [54, first],
    [413, last],
  ])
    add('text', { x, y: 143 }, new Date(time).toISOString().slice(11, 16));
  legend.append(el('span', 'right', unit + ' · UTC'));
  return panel(name, el('div', 'chart', graph, legend));
}

function seriesFrom(result, target) {
  if (!result?.frames || result.error || result.status >= 400) throw new Error('Service query failed');
  return result.frames.flatMap(({ schema, data }) => {
    const time = schema.fields.findIndex((f) => f.type === 'time');
    return schema.fields.flatMap((field, i) => {
      if (field.type !== 'number') return [];
      const labels = field.labels || {};
      const name =
        target.legendFormat?.replace(/\{\{(\w+)\}\}/g, (_, key) => labels[key] || key) ||
        labels.instance ||
        field.name;
      const points = data.values[i].map((v, j) => [data.values[time]?.[j] ?? 0, v]);
      return [{ labels, name, points, value: points.at(-1)?.[1] }];
    });
  });
}

export async function services({ api, model, screen, start, end }) {
  const panels = model.panels.flatMap((p) => [p, ...(p.panels || [])]);
  const read = async (id, instant = false) => {
    const p = panels.find((p) => p.id === id);
    const targets = p.targets?.length ? p.targets : p.options.currentView?.queries;
    if (!targets?.length || targets.some((t) => t.datasource?.uid !== 'prometheus'))
      throw new Error('Unsupported service source');
    const queries = targets.map(({ expr, refId, datasource }) => ({
      expr: expr.replaceAll('$__range', Math.ceil((end - start) / 1000) + 's'),
      refId,
      datasource,
      instant,
      range: !instant,
      format: 'time_series',
      maxDataPoints: 300,
      intervalMs: Math.max(15000, Math.ceil((end - start) / 300)),
    }));
    const result = await api('api/ds/query', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ queries, from: String(start), to: String(end) }),
    });
    return Object.fromEntries(targets.map((t) => [t.refId, seriesFrom(result.results[t.refId], t)]));
  };
  const grid = (...nodes) => el('div', 'grid', ...nodes);
  if (screen === 6) {
    const [health, up, http, channels, codes, handlers] = await Promise.all([
      read(40, true),
      read(4, true),
      read(15),
      read(11),
      read(41),
      read(12, true),
    ]);
    const last = (list) => list[0]?.value;
    return [
      panel(
        'Grafana health',
        stats([
          ['Instances up', last(health.A)],
          ['HTTP requests/s', last(health.B)],
          [
            'HTTP 5xx %',
            last(health.C) != null && Number.isFinite(last(health.C))
              ? Number(last(health.C)).toFixed(1) + '%'
              : last(health.C),
          ],
        ]),
      ),
      grid(
        plot('HTTP status classes', Object.values(http).flat(), 'req/s'),
        plot('Monitor Requests by Channel', Object.values(channels).flat(), 'req/s'),
      ),
      grid(
        panel(
          'Top HTTP handlers',
          table(
            ['Handler', 'Requests'],
            handlers.A.map((s) => [s.labels.handler || s.name, s.value]),
          ),
        ),
        panel(
          'Target availability by instance',
          table(
            ['Target', 'Last scrape'],
            up.A.map((s) => [
              s.labels.instance,
              s.value === 1 ? 'UP' : s.value === 0 ? 'DOWN' : 'Unknown',
            ]),
          ),
          el('div', 'note', 'An absent series is unknown. Only reported targets are listed.'),
        ),
      ),
      plot('HTTP response codes', Object.values(codes).flat(), 'req/s'),
    ];
  }
  const [health, latency, resources, files] = await Promise.all([
    read(40, true),
    read(14),
    read(29),
    panels.some((p) => p.id === 42) ? read(42) : null,
  ]);
  const jobs = [
    ...new Set(
      Object.values(health)
        .flat()
        .map((s) => s.labels.job),
    ),
  ].sort();
  const lookup = (ref, job) => health[ref].find((s) => s.labels.job === job)?.value;
  const missing = jobs.filter((job) => !(lookup('D', job) > 0));
  const rows = jobs.map((job) => [
    job,
    ['UP', 'EMPTY GROUP', 'SLOW', 'MISSING DATA', 'DOWN'][lookup('A', job)] || 'Unknown',
    lookup('B', job),
    lookup('E', job),
    lookup('C', job),
    lookup('D', job),
  ]);
  return [
    grid(
      panel('Scrape health', table(['Job', 'State', 'Targets', 'Up', 'p95 · s', 'Timeout · s'], rows)),
      plot('Scrape p95 and timeout', [...latency.A, ...latency.B], 's'),
    ),
    el(
      'div',
      'notice',
      missing.length
        ? 'Timeout unavailable for ' +
            missing.join(', ') +
            '. Verify scrape_timeout_seconds and configuration reload.'
        : 'Availability and measurement coverage are independent.',
    ),
    grid(
      plot('Active appenders', resources.A, 'count'),
      plot('Open file descriptors', (files || resources).B, 'count'),
    ),
    plot('Scrape duration relative to timeout', [...latency.C, ...latency.D], '%'),
  ];
}

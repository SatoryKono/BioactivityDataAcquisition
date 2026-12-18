export const uid = 'bioetl-incident-v1';
const dashboards = [
  'bioetl-run-explorer-v1',
  'bioetl-control-plane-v1',
  'bioetl-overview-v2',
  'bioetl-dq-v2',
  uid,
  'isFoa0z7k',
  'UDdpyzz7z',
];

export function native(root, page, search, panel) {
  const path = new URL('d/' + dashboards[page - 1] + '/', root);
  for (const key of [
    'from',
    'to',
    'timezone',
    'var-workflow',
    'var-pipeline',
    'var-run_type',
    'var-run_id',
    'var-alert_history',
    'var-provider',
    'var-lookup_run_id',
  ]) {
    if (search.has(key)) path.searchParams.set(key, search.get(key));
  }
  if (panel) path.searchParams.set('viewPanel', String(panel));
  return path;
}

export function query(target, selection) {
  if (target.datasource?.uid !== 'prometheus' || !target.instant) {
    throw new Error('Unsupported source');
  }
  // Substitute only three label matchers. Never interpolate run_id or user-supplied regex.
  const expr = target.expr
    .replace(/\$(workflow|pipeline|run_type)\b/g, (_, key) => {
      const value = selection.get('var-' + key);
      if (!value || ['$__all', '__all', '.*'].includes(value)) return '.*';
      if (!/^[a-zA-Z0-9_.-]+$/.test(value)) throw new Error('Unsupported filter');
      return value.replaceAll('.', '[.]');
    })
    .replaceAll('$$__all', '$__all');
  return {
    refId: target.refId,
    datasource: target.datasource,
    expr,
    instant: true,
    range: false,
    format: 'time_series',
    intervalMs: 15000,
    maxDataPoints: 1,
  };
}

export function samples(result) {
  if (!result || result.error || result.status >= 400 || !Array.isArray(result.frames)) {
    throw new Error('Query failed');
  }
  return result.frames.flatMap(({ schema, data }) => {
    const index = schema.fields.findIndex((field) => field.type === 'number');
    if (index < 0 || !data.values[index]?.length) return [];
    const value = data.values[index].at(-1);
    if (!Number.isFinite(value)) return [];
    return [{ ...schema.fields[index].labels, value }];
  });
}

export function rank(rows) {
  return rows
    .filter((row) => row.value > 0 || row.signal === 'telemetry_gap')
    .sort(
      (a, b) =>
        b.value - a.value ||
        String(a.object).localeCompare(String(b.object)) ||
        String(a.signal).localeCompare(String(b.signal)) ||
        String(a.domain).localeCompare(String(b.domain)),
    );
}

export const identities = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;

export function opsQuery(target, selection) {
  if (
    target.datasource?.uid !== 'bioetl-ops-http' ||
    target.parser !== 'backend' ||
    !(
      target.url.startsWith('/ops/observability/') ||
      target.url.startsWith('/ops/control-plane/filter-options?dimension=run_id&')
    )
  )
    throw new Error('Unsupported report source');
  const interpolate = (value) => value.replace(/\$\{([a-z_]+)(?::[a-z]+)?\}/g, (_, key) => {
    if (key === '__timezone') return 'UTC';
    if (!['run_type', 'pipeline', 'workflow', 'run_id', 'lookup_run_id'].includes(key))
      throw new Error('Unexpected selector');
    const v = selection.get('var-' + key) ?? { run_id: '-', lookup_run_id: '' }[key] ?? '.*';
    if (['$__all', '__all', '.*'].includes(v) && !key.endsWith('_id')) return '.*';
    if (key.endsWith('_id')) {
      if (v !== (key === 'run_id' ? '-' : '') && !identities.test(v))
        throw new Error('Invalid run identifier');
    } else if (!/^[a-zA-Z0-9_.-]+(?:,[a-zA-Z0-9_.-]+)*$/.test(v)) throw new Error('Malformed filter');
    return encodeURIComponent(v);
  });
  const url = interpolate(target.url);
  if (url.includes('$')) throw new Error('Unbound selector');
  const rootSelector = target.root_selector;
  return rootSelector
    ? { ...target, url, root_selector: interpolate(rootSelector) }
    : { ...target, url };
}

export function reportError(status, detail) {
  const message = String(detail ?? '');
  if (status === 504 || /timeout|timed out|deadline exceeded/i.test(message))
    return new Error('Source timed out');
  if (status === 503 || /\b503\b/.test(message)) return new Error('Source unavailable · HTTP 503');
  return new Error(status >= 400 ? 'Report unavailable · HTTP ' + status : 'Report unavailable');
}

export function records(result) {
  if (result?.error || result?.status >= 400) throw reportError(result.status, result.error);
  if (!Array.isArray(result?.frames)) throw new Error('Report response unavailable');
  return result.frames.flatMap(({ schema, data }) => {
    const names = schema.fields.map((f) => f.name);
    if (new Set(names).size !== names.length || names.length !== data.values.length)
      throw new Error('Inconsistent frame');
    const size = data.values[0]?.length ?? 0;
    if (!data.values.every((c) => c.length === size)) throw new Error('Unequal column lengths');
    return Array.from({ length: size }, (_, index) =>
      Object.fromEntries(names.map((key, i) => [key, data.values[i][index]])),
    );
  });
}

export function catalog(rows) {
  if (rows.length === 1 && rows[0].pipeline_label === 'VALID EMPTY') return [];
  if (rows.some((r) => !identities.test(r.run_id))) throw new Error('Catalog identity unavailable');
  if (rows.length > 20 || new Set(rows.map((r) => r.run_id)).size !== rows.length)
    throw new Error('Catalog length or identity violation');
  return [...rows].sort((a, b) => Date.parse(b.started_at) - Date.parse(a.started_at));
}

function recordCount(value) {
  const text = String(value).trim();
  if (!/^\d+$|^\d{1,3}(?:[ \u00A0\u202F]\d{3})+$/.test(text)) return null;
  const count = Number(text.replace(/[ \u00A0\u202F]/g, ''));
  return Number.isSafeInteger(count) ? count : null;
}

export function difference(out, valid) {
  const total = recordCount(out);
  const expected = recordCount(valid);
  return total === null || expected === null ? null : total - expected;
}

export function comparisonProblem(a, b) {
  if (!a || !b || !a.run_id || !b.run_id) return 'A saved report is unavailable';
  if (a.run_id === b.run_id) return 'Choose a different run for B';
  for (const [key, label] of [
    ['pipeline', 'Pipeline'],
    ['schema_version', 'Report schema'],
    ['interval', 'Run interval'],
    ['unit', 'Unit'],
  ]) {
    if (a[key] == null || b[key] == null || a[key] === '' || b[key] === '')
      return label + ' unavailable';
    if (a[key] !== b[key]) return label + ' differs';
  }
  return null;
}

export function comparisonReport(row, id, pipeline) {
  if (!row?.run_id) throw new Error('Saved report missing');
  if (row.run_id !== id || row.pipeline !== pipeline)
    throw new Error('Saved report identity mismatch');
  const duration = Date.parse(row.completed_at) - Date.parse(row.started_at);
  const interval = row.run_type && duration > 0 ? row.run_type + ' · ' + duration + ' ms' : null;
  const stages = row.stages ? JSON.parse(row.stages) : [];
  if (!Array.isArray(stages) || stages.some((stage) => !stage.stage_id) ||
      new Set(stages.map((stage) => stage.stage_id)).size !== stages.length)
    throw new Error('Saved report stage IDs unavailable or duplicated');
  return { ...row, interval, stages };
}

export function reportClock(input, zone = 'UTC') {
  if (!input || !Number.isFinite(Date.parse(input))) return 'Unknown';
  const time = new Date(input);
  const fields = Object.fromEntries(
    new Intl.DateTimeFormat('en-GB', {
      timeZone: zone,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
      timeZoneName: 'longOffset',
    })
      .formatToParts(time)
      .map(({ type, value }) => [type, value]),
  );
  return (
    fields.year +
    '-' +
    fields.month +
    '-' +
    fields.day +
    ' ' +
    fields.hour +
    ':' +
    fields.minute +
    ' ' +
    fields.timeZoneName.replace('GMT', 'UTC').replace('UTC+00:00', 'UTC')
  );
}

export function reconcileSilver(stages, balance, selected) {
  const expected = typeof selected === 'string' ? null : selected;
  const runId = typeof selected === 'string' ? selected : selected?.run_id;
  const reports = stages.filter((s) => s.stage_id?.toLowerCase() === 'silver');
  const ledger = balance.filter((row) => row.parameter === '02 Silver');
  if (reports.length !== 1 || ledger.length !== 1 || !identities.test(runId)) return null;
  const [a] = reports;
  const [b] = ledger;
  // run_id must match selected on both sides when present
  if (a.run_id !== runId) return null;
  if (b.run_id !== undefined && b.run_id !== runId) return null;
  if (expected) {
    for (const key of ['pipeline', 'interval', 'unit', 'population']) {
      const expVal = expected[key];
      if (typeof expVal !== 'string' || !expVal.trim() || /^(?:UNKNOWN(?:\s*·.*)?|N\/A|-)$/i.test(expVal.trim())) return null;
      if (a[key] !== expVal) return null;
      if (b[key] !== undefined && b[key] !== expVal) return null;
    }
  }
  for (const key of ['pipeline', 'interval', 'unit', 'population']) {
    const value = a[key];
    if (typeof value !== 'string' || !value.trim() || /^(?:UNKNOWN(?:\s*·.*)?|N\/A|-)$/i.test(value.trim())) return null;
    if (!expected && value !== b[key]) return null;
  }
  return difference(a.records_out, b.value);
}

export function bronzeShare(value, base) {
  const count = recordCount(base);
  if (count === null) return 'Unknown';
  if (count === 0) return 'N/A';
  const percent = String(value).trim().replace(/%$/, '');
  if (!/^\d+(\.\d+)?$/.test(percent) || Number(percent) > 100) return 'Unknown';
  return Number(percent);
}

/** Format panel 40/C HTTP 5xx share for rev.04 screen 6 (#14602).
 * Native/Adaptive emit 0..100 with unit percent; empty denominator is N/A. */
export function formatHttp5xxPercent(value) {
  if (value == null || value === '') return 'N/A';
  const number = typeof value === 'number' ? value : Number(value);
  if (!Number.isFinite(number)) return 'N/A';
  return number.toFixed(1) + '%';
}

export function savedAge(input, now) {
  const elapsed = Math.floor((now - Date.parse(input)) / 60000);
  if (!Number.isFinite(elapsed) || elapsed < 0) return 'Age unknown';
  const hours = Math.floor(elapsed / 60);
  return hours ? hours + ' h ' + (elapsed % 60) + ' min old' : elapsed + ' min old';
}

export function selectedContext(rows, screen, selected) {
  const trust = screen === 2 && rows.find((row) => row._bioetl_frame === 'trust');
  const context = rows.find((row) => row._bioetl_frame === 'selection_context');
  if (trust && trust.run_id !== selected) throw new Error('Trust report identity mismatch');
  const record = context || trust;
  if (!record || record.run_id !== selected || !identities.test(selected))
    throw new Error('Selected report identity could not be verified');
  if (['SELECT RUN', 'NO RUNS'].includes(record.verdict || record.trust_status))
    throw new Error('Selected run unavailable in this scope');
  // The selection context can echo the requested UUID. Require report evidence as well.
  const evidence = screen === 2 ? [trust] : rows.filter((row) => row._bioetl_frame === 'domains');
  if (!evidence.length || !evidence.every((row) => row?.run_id === selected))
    throw new Error('Selected report identity could not be verified');
  return record;
}

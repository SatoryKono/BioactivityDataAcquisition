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
  const keys = ['from', 'to', 'timezone', 'theme'];
  if (page <= 5) keys.push('var-workflow', 'var-pipeline', 'var-run_type', 'var-run_id');
  if (page === 1) keys.push('var-lookup_run_id');
  if (page === 5) keys.push('var-alert_history', 'var-provider');
  for (const key of keys) {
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

import { strict as assert } from 'node:assert';
import test from 'node:test';
import { native, rank, query, samples } from './data.mjs';

const root = new URL('https://example.invalid/grafana/');
const filters = new URLSearchParams(
  'var-workflow=%24__all&var-pipeline=chembl.activity&var-run_id=-&from=now-5m&to=now&unknown=1',
);

test('preserve context, resolve a panel below a subpath and drop unknown keys', () => {
  const history = native(root, 5, filters, 2006);
  assert.equal(history.pathname, '/grafana/d/bioetl-incident-v1/');
  assert.equal(history.searchParams.get('viewPanel'), '2006');
  assert.equal(history.searchParams.get('var-run_id'), '-');
  assert.equal(history.searchParams.get('from'), 'now-5m');
  assert.equal(history.searchParams.has('unknown'), false);
});

test('only allow literal scope and never send run identity to Prometheus', () => {
  const target = {
    refId: 'A',
    expr: 'metric{workflow=~"$workflow",pipeline=~"$pipeline"}',
    datasource: { uid: 'prometheus' },
    instant: true,
  };
  assert.equal(query(target, filters).expr, 'metric{workflow=~".*",pipeline=~"chembl[.]activity"}');
  assert.throws(() => query(target, new URLSearchParams('var-workflow=__allvar−pipeline=__all')));
  assert.throws(() => query({ ...target, instant: false }, filters));
});

test('distinguish zero, empty and error responses', () => {
  const frame = {
    schema: { fields: [{ type: 'time' }, { type: 'number', labels: { signal: 'telemetry_gap' } }] },
    data: { values: [[1], [0]] },
  };
  assert.deepEqual(samples({ frames: [frame] }), [{ signal: 'telemetry_gap', value: 0 }]);
  assert.deepEqual(samples({ frames: [] }), []);
  assert.throws(() => samples({ error: 'unavailable', frames: [] }));
});

test('keep telemetry gaps and rank positive evidence without treating null as healthy', () => {
  assert.deepEqual(
    rank([{ value: 0, signal: 'telemetry_gap' }, { value: 0 }, { value: 1 }, { value: 3 }]).map(
      (r) => r.value,
    ),
    [3, 1, 0],
  );
});

import {
  catalog,
  opsQuery,
  records,
  difference,
  comparisonProblem,
  comparisonReport,
  formatHttp5xxPercent,
} from './data.mjs';

test('0, 1 and 20 launches are valid; reject duplicates and 21 records', () => {
  const rows = Array.from({ length: 21 }, (_, i) => ({
    run_id: '00000000-0000-4000-8000-' + String(i).padStart(12, '0'),
    started_at: new Date(i * 1000).toISOString(),
  }));
  for (const n of [0, 1, 20]) assert.equal(catalog(rows.slice(0, n)).length, n);
  assert.equal(catalog(rows.slice(0, 20))[0], rows[19]);
  assert.throws(() => catalog(rows));
  assert.throws(() => catalog([rows[1], rows[1]]));
  assert.deepEqual(catalog([{ pipeline_label: 'VALID EMPTY' }]), []);
});

test('report substitution is fail-closed on collapsed selectors', () => {
  const t = {
    parser: 'backend',
    datasource: { uid: 'bioetl-ops-http' },
    url: '/ops/observability/pipeline-run-reports?workflow=${workflow:percentencode}&pipeline=${pipeline:percentencode}&run_id=${run_id:percentencode}',
  };
  assert.equal(
    opsQuery(t, filters).url,
    '/ops/observability/pipeline-run-reports?workflow=.*&pipeline=chembl.activity&run_id=-',
  );
  assert.throws(() => opsQuery(t, new URLSearchParams('var-workflow=__allvar−pipeline=__all')));
  assert.throws(() =>
    records({
      frames: [{ schema: { fields: [{ name: 'x' }, { name: 'y' }] }, data: { values: [[1], []] } }],
    }),
  );
});

test('do not infer losses or compare missing schema, interval or unit', () => {
  assert.equal(difference('1000', 860), 140);
  for (const n of [undefined, null, '', false, 'N/A', 'UNKNOWN'])
    assert.equal(difference(1000, n), null);
  const a = { pipeline: 'p', run_id: 'a', interval: '5m', schema_version: '1', unit: 'record' };
  const b = { ...a, run_id: 'b' };
  assert.equal(comparisonProblem(a, b), null);
  for (const key of ['pipeline', 'unit', 'interval', 'schema_version'])
    assert.match(comparisonProblem(a, { ...b, [key]: null }), /unavailable$/);
});

import { reportClock } from './data.mjs';
test('the same instant crosses midnight at UTC+03', () => {
  assert.equal(reportClock('2026-12-16T22:05:00Z'), '2026-12-16 22:05 UTC');
  assert.equal(reportClock('2026-12-16T22:05:00Z', 'Asia/Baghdad'), '2026-12-17 01:05 UTC+03:00');
  assert.equal(reportClock(null), 'Unknown');
});

import { bronzeShare, reconcileSilver } from './data.mjs';
test('compare Silver only when both sources identify the same record scope', () => {
  const run = 'b523d492-1234-4234-8123-123456781111';
  const scope = { run_id: run, pipeline: 'chembl_activity', unit: 'records',
    population: 'retained Silver rows', interval: 'whole run' };
  const stage = { stage_id: 'silver', records_out: 1000 };
  const ledger = { parameter: '02 Silver', value: '860' };
  const a = { ...stage, ...scope };
  const b = { ...ledger, ...scope };
  assert.equal(reconcileSilver([a], [b], run), 140);
  assert.equal(reconcileSilver([stage], [ledger], run), null);
  for (const key of Object.keys(scope)) {
    assert.equal(reconcileSilver([a], [{ ...b, [key]: 'other' }], run), null, key);
    assert.equal(reconcileSilver([a], [{ ...b, [key]: undefined }], run), null, key);
    assert.equal(reconcileSilver([{ ...a, [key]: '' }], [{ ...b, [key]: '' }], run), null, key);
  }
  assert.equal(reconcileSilver([{ ...a, population: 'UNKNOWN' }], [{ ...b, population: 'UNKNOWN' }], run), null);
  assert.equal(reconcileSilver([a, a], [b], run), null);
  assert.equal(reconcileSilver([a], [b, b], run), null);
  assert.equal(reconcileSilver([a], [{ ...b, value: null }], run), null);
  assert.equal(reconcileSilver([{ ...a, records_out: 860 }], [b], run), 0);
});

test('distinguish a zero Bronze denominator from missing accounting values', () => {
  assert.equal(bronzeShare('86.0', '1000'), 86);
  assert.equal(bronzeShare(0, '0'), 'N/A');
  assert.equal(bronzeShare(0, null), 'Unknown');
  assert.equal(bronzeShare(null, 1000), 'Unknown');
});

import { selectedContext } from './data.mjs';
test('9418 binds to saved trust without relying on an Overview frame', () => {
  const run = 'b523d492-1234-4234-8123-123456781111';
  const trust = { _bioetl_frame: 'trust', run_id: run, trust_status: 'OK' };
  assert.equal(selectedContext([trust], 2, run).trust_status, 'OK');
  assert.throws(() => selectedContext([trust], 3, run));
  assert.throws(() => selectedContext([trust], 2, run.slice(0, -1) + '2'));
  assert.throws(() => selectedContext([], 2, run));
});

test('resolve target selectors in both the URL and the backend frame expression', () => {
  const target = {
    datasource: { uid: 'bioetl-ops-http' },
    parser: 'backend',
    url: '/ops/observability/selected-run-status?pipeline=${pipeline:percentencode}',
    root_selector: '$requested := "${pipeline:percentencode}"; $requested',
  };
  const resolved = opsQuery(target, filters);
  assert.match(resolved.url, /pipeline=chembl\.activity$/);
  assert.equal(resolved.root_selector, '$requested := "chembl.activity"; $requested');
  assert.match(target.root_selector, /\$\{pipeline:percentencode\}/);
});

test('require report data that attests to the selected UUID', () => {
  const run = 'b523d492-1234-4234-8123-123456781111';
  const context = { _bioetl_frame: 'selection_context', run_id: run };
  const row = { _bioetl_frame: 'domains', run_id: run };
  assert.equal(selectedContext([context, row], 3, run), context);
  assert.equal(selectedContext([context, row], 4, run), context);
  assert.throws(() => selectedContext([context], 3, run), /could not be verified/);
  assert.throws(() => selectedContext([context, { ...row, run_id: null }], 4, run));
  assert.throws(
    () => selectedContext([{ ...context, verdict: 'NO RUNS' }], 3, run),
    /unavailable in this scope/,
  );
});

import { reportError, savedAge } from './data.mjs';
test('separate timed-out requests, HTTP 503, and unknown saved-report age', () => {
  assert.match(reportError(500, 'client timeout exceeded').message, /timed out/);
  assert.match(reportError(500, 'error from upstream: 503').message, /HTTP 503/);
  assert.match(reportError(500, 'internal details').message, /HTTP 500$/);
  const now = Date.parse('2026-12-16T23:05:00Z');
  assert.equal(savedAge('2026-12-16T18:43:00Z', now), '4 h 22 min old');
  assert.equal(savedAge(null, now), 'Age unknown');
  assert.equal(savedAge('2026-12-16T23:05:01Z', now), 'Age unknown');
});


test('compare counts only from two verified reports with the same schema and run interval', () => {
  const row = {
    run_id: 'run-a', pipeline: 'pipeline-a', schema_version: 'pipeline_run_report_v2',
    started_at: '2026-12-16T18:39:00Z', completed_at: '2026-12-16T18:42:00Z',
    run_type: 'backfill', unit: 'records', stages: '[{"stage_id":"silver","records_out":0}]',
  };
  const a = comparisonReport(row, 'run-a', 'pipeline-a');
  const b = comparisonReport({ ...row, run_id: 'run-b' }, 'run-b', 'pipeline-a');
  assert.equal(a.stages[0].records_out, 0);
  assert.equal(comparisonProblem(a, b), null);
  assert.equal(comparisonProblem(a, { ...b, schema_version: 'pipeline_run_report_v1' }), 'Report schema differs');
  assert.equal(comparisonProblem(a, { ...b, interval: 'other duration' }), 'Run interval differs');
  assert.equal(comparisonProblem(a, { ...b, unit: 'bytes' }), 'Unit differs');
  assert.equal(comparisonProblem(a, { ...b, pipeline: 'another pipeline' }), 'Pipeline differs');
  assert.throws(() => comparisonReport(row, 'run-b', 'pipeline-a'), /identity mismatch/);
  assert.throws(() => comparisonReport(null, 'run-a', 'pipeline-a'), /missing/);
});

test('use grouped counts and percentages returned by the live balance panel', () => {
  assert.equal(difference('1 000', '  860'), 140);
  assert.equal(difference('1\u202f000', ' 0 '), 1000);
  assert.equal(difference('10 00', '860'), null);
  assert.equal(difference('9 007 199 254 740 992', 1), null);
  assert.equal(bronzeShare('86.0%', '1 000'), 86);
  assert.equal(bronzeShare('100.1%', '1 000'), 'Unknown');
});

test('HTTP 5xx percent keeps 0..100 with a percent mark and marks empty traffic', () => {
  assert.equal(formatHttp5xxPercent(0), '0.0%');
  assert.equal(formatHttp5xxPercent(2.5), '2.5%');
  assert.equal(formatHttp5xxPercent(3), '3.0%');
  assert.equal(formatHttp5xxPercent(100), '100.0%');
  assert.equal(formatHttp5xxPercent('2.5'), '2.5%');
  assert.equal(formatHttp5xxPercent(null), 'N/A');
  assert.equal(formatHttp5xxPercent(undefined), 'N/A');
  assert.equal(formatHttp5xxPercent(''), 'N/A');
  assert.equal(formatHttp5xxPercent(Number.NaN), 'N/A');
  assert.equal(formatHttp5xxPercent(Number.POSITIVE_INFINITY), 'N/A');
});

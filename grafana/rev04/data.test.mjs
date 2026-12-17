import assert from 'node:assert/strict';
import { test } from 'node:test';
import { native, query, rank, samples } from './data.mjs';

test('native drill-down preserves the allowed time and selected-run context', () => {
  const root = new URL('http://localhost:3000/grafana/');
  const params = new URLSearchParams({
    from: 'now-12h',
    to: 'now',
    theme: 'light',
    'var-run_id': 'd9d95353-b3e0-5ff7-b55f-08eca2633ead',
    'var-alert_history': 'provider alert',
    unknown: 'discard',
  });
  const target = native(root, 5, params, 2101);
  assert.equal(target.pathname, '/grafana/d/bioetl-incident-v1/');
  assert.equal(target.searchParams.get('viewPanel'), '2101');
  assert.equal(target.searchParams.get('var-run_id'), params.get('var-run_id'));
  assert.equal(target.searchParams.get('var-alert_history'), 'provider alert');
  assert.equal(target.searchParams.get('theme'), 'light');
  assert.equal(target.searchParams.get('from'), 'now-12h');
  assert.equal(target.searchParams.has('unknown'), false);
  assert.equal(native(root, 7, params).searchParams.has('var-run_id'), false);
});

test('incident queries retain scope and omit selected-run identity from Prometheus', () => {
  const params = new URLSearchParams({
    'var-pipeline': 'chembl.publication',
    'var-workflow': '$__all',
    'var-run_id': 'd9d95353-b3e0-5ff7-b55f-08eca2633ead',
  });
  const target = {
    refId: 'A',
    datasource: { uid: 'prometheus', type: 'prometheus' },
    expr: 'priority{workflow=~"$workflow",pipeline=~"$pipeline"}',
    instant: true,
  };
  assert.equal(query(target, params).expr, 'priority{workflow=~".*",pipeline=~"chembl[.]publication"}');
  assert.throws(() => query({ ...target, instant: false }, params), /Unsupported source/);
});

test('empty and error responses never become zero severity', () => {
  assert.deepEqual(samples({ frames: [] }), []);
  assert.throws(() => samples({ status: 503, frames: [] }), /Query failed/);
  assert.deepEqual(rank([
    { signal: 'no evidence', value: 0 },
    { signal: 'telemetry_gap', value: 0 },
    { signal: 'provider health', value: 3 },
  ]).map((row) => row.signal), ['provider health', 'telemetry_gap']);
});

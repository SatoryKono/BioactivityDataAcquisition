const assert = require('node:assert/strict');
const test = require('node:test');
const path = require('node:path');
const {
  candidateSources, dashboardHash, hash, verifyPilotAssets, verifyProvisionedModels,
} = require('./rev04-source-evidence.cjs');

const repo = path.resolve(__dirname, '../../../../..');
const uid = 'bioetl-dq-v2';
const service = 'isFoa0z7k';
const model = { id: null, version: 1, uid, panels: [{ id: 40, targets: [{ expr: 'up' }] }] };
const viewer = { provisioned: true, canSave: false, url: '/d/' + uid + '/' };

function response(status, content) {
  return {
    status: () => status,
    ok: () => status >= 200 && status < 300,
    json: async () => content,
    body: async () => Buffer.from(content),
  };
}

test('bind profiles and pilot assets to immutable objects in the candidate commit', () => {
  const native = candidateSources(repo, 'Native', [uid, service]);
  const adaptive = candidateSources(repo, 'Adaptive', [uid, service]);
  assert.match(native.commit, /^[a-f0-9]{40}$/);
  assert.equal(native.commit, adaptive.commit);
  assert.equal(native.models[0].file, 'grafana/dashboards/' + uid + '.json');
  assert.equal(adaptive.models[0].file, 'grafana/dashboards-adaptive/' + uid + '.json');
  assert.notEqual(native.models[0].sha256, adaptive.models[0].sha256);
  assert.equal(native.models[1].sha256, adaptive.models[1].sha256);
  assert.equal(native.assets.length, 9);
  assert.deepEqual(native.assets, adaptive.assets);
  assert.throws(() => candidateSources(repo, 'fallback', [uid]), /Expected Native or Adaptive/);
});

test('hash reordered keys identically without folding distinct Unicode keys', () => {
  const expected = { panels: [{ A: 1, a: 2, 'e\u0301': 3, '\u00e9': 4 }] };
  const reordered = { panels: [{ '\u00e9': 4, 'e\u0301': 3, a: 2, A: 1 }] };
  assert.equal(dashboardHash(reordered), hash(JSON.stringify(expected)));
  assert.equal(dashboardHash(expected), dashboardHash(reordered));
});

test('ignore only revision and database identity at the dashboard root', () => {
  const reordered = { panels: [{ targets: [{ expr: 'up' }], id: 40 }], version: 500, id: 2, uid };
  assert.equal(dashboardHash(reordered), dashboardHash(model));
  assert.notEqual(dashboardHash({ ...model, panels: [{ ...model.panels[0], id: 41 }] }), dashboardHash(model));
});

test('reject query drift and writable dashboards even when the UID is correct', async () => {
  const sources = [{ uid, file: 'dashboard.json', sha256: dashboardHash(model) }];
  const pass = await verifyProvisionedModels(async (url) => {
    assert.equal(url, '/api/dashboards/uid/' + uid);
    return response(200, { dashboard: { ...model, id: 42 }, meta: viewer });
  }, sources);
  assert.equal(pass[0].actualSha256, sources[0].sha256);
  const drift = { ...model, panels: [{ id: 40, targets: [{ expr: 'rate(up[5m])' }] }] };
  const evidence = [];
  await assert.rejects(
    verifyProvisionedModels(async () => response(200, { dashboard: drift, meta: viewer }), sources, evidence),
    /normalized dashboard differs/,
  );
  assert.notEqual(evidence[0].actualSha256, sources[0].sha256);
  await assert.rejects(
    verifyProvisionedModels(async () => response(200, { dashboard: model, meta: { ...viewer, canSave: true } }), sources),
    /read-only for Viewer/,
  );
});

test('detect stale mounted bytes and partial removal during rollback', async () => {
  const sources = [{ name: 'index.html', sha256: hash('approved') }];
  await verifyPilotAssets(async () => response(200, 'approved'), sources, true);
  await assert.rejects(verifyPilotAssets(async () => response(200, 'old'), sources, true), /differs from the candidate/);
  await assert.rejects(verifyPilotAssets(async () => response(404, ''), sources, true), /did not load/);
  await verifyPilotAssets(async () => response(404, ''), sources, false);
  await assert.rejects(verifyPilotAssets(async () => response(200, 'approved'), sources, false), /still present/);
});

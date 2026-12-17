const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const { createHash } = require('node:crypto');

const assets = [
  'index.html', 'workspace.css', 'Inter-400.woff', 'Inter-700.woff', 'OFL.txt',
  'incident.mjs', 'views.mjs', 'services.mjs', 'data.mjs',
];
const modelFiles = {
  isFoa0z7k: 'service/grafana-metrics.json',
  UDdpyzz7z: 'service/prometheus-2-0-stats.json',
};

const hash = (bytes) => createHash('sha256').update(bytes).digest('hex');

// Preserve the original UTF-16 ordering even for keys that collate as equal.
function compareKeys(a, b) {
  if (a === b) return 0;
  return a < b ? -1 : 1;
}

function sortedJSON(value) {
  if (Array.isArray(value)) return value.map(sortedJSON);
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.keys(value).sort(compareKeys).map((key) => [key, sortedJSON(value[key])]));
  }
  return value;
}

function dashboardHash({ id: _id, version: _version, ...model }) {
  // Match capture_provenance.normalized_model: only discard root id and version.
  return hash(JSON.stringify(sortedJSON(model)));
}

function candidateSources(repo, profile, uids) {
  const selected = profile?.toLowerCase();
  assert.ok(['native', 'canonical', 'adaptive'].includes(selected), 'Expected Native or Adaptive profile');
  const directory = selected === 'adaptive' ? 'dashboards-adaptive' : 'dashboards';
  const executable = process.platform === 'win32' ? 'C:/Program Files/Git/cmd/git.exe' : '/usr/bin/git';
  const git = (args) => execFileSync(executable, ['-C', repo, ...args], { maxBuffer: 4 * 1024 * 1024 });
  const commit = git(['rev-parse', 'HEAD']).toString().trim();
  const read = (file) => git(['show', commit + ':' + file]);
  return {
    commit,
    models: uids.map((uid) => {
      const file = 'grafana/' + directory + '/' + (modelFiles[uid] ?? uid + '.json');
      const model = JSON.parse(read(file));
      assert.equal(model.uid, uid, file);
      return { uid, file, sha256: dashboardHash(model) };
    }),
    assets: assets.map((name) => ({ name, sha256: hash(read('grafana/rev04/' + name)) })),
  };
}

async function verifyProvisionedModels(request, sources, evidence = []) {
  for (const { uid, file, sha256 } of sources) {
    const response = await request('/api/dashboards/uid/' + uid);
    assert.ok(response.ok(), uid + ': dashboard request failed');
    const { dashboard, meta } = await response.json();
    assert.equal(dashboard.uid, uid);
    assert.equal(meta.provisioned, true, uid + ': dashboard is not provisioned');
    assert.equal(meta.canSave, false, uid + ': provisioned dashboard is read-only for Viewer');
    const actualSha256 = dashboardHash(dashboard);
    evidence.push({
      uid, file, sha256, actualSha256, route: meta.url,
      rootPanels: dashboard.panels.length, canSave: meta.canSave,
    });
    assert.equal(actualSha256, sha256, uid + ': normalized dashboard differs from ' + file);
  }
  return evidence;
}

async function verifyPilotAssets(request, sources, mounted, evidence = []) {
  for (const { name, sha256 } of sources) {
    const response = await request('/public/bioetl-rev04/' + name);
    const status = response.status();
    const actualSha256 = mounted && response.ok() ? hash(await response.body()) : null;
    evidence.push({ name, status, sha256, actualSha256 });
    if (!mounted) {
      assert.equal(status, 404, name + ': pilot asset still present after removal');
      continue;
    }
    assert.equal(status, 200, name + ': candidate asset did not load');
    assert.equal(actualSha256, sha256, name + ': pilot asset differs from the candidate');
  }
  return evidence;
}

module.exports = { candidateSources, dashboardHash, hash, verifyPilotAssets, verifyProvisionedModels };
